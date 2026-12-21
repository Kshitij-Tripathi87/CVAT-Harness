"""Bounded tool-calling agent loop.

`plan -> validate -> dispatch -> observe -> verify` repeated at most
``max_steps`` times. The planner (an LLM or a deterministic resolver) only
proposes; the loop enforces everything else:

- unknown tools, human-only tools and malformed arguments are refused
  (through the registry) and fed back to the planner as an observation;
- a stale context (task/frame/revision moved) ends the loop instead of
  retargeting the old plan;
- a tool error is an observation, not a crash, and counts against the retry
  budget per tool;
- the loop stops on a proposed ``finish``, on no progress, on budget
  exhaustion or on denial, and always returns a recorded reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel, Field

from sentinel.agent.tools import ToolDenied, ToolError, ToolOutput, ToolRegistry
from sentinel.core.schemas import ContextSnapshot


class ProposedCall(BaseModel):
    """One planner step: a tool call or a finish."""

    tool: str | None = Field(default=None, max_length=64)
    args: dict = Field(default_factory=dict)
    finish: bool = False
    summary: str = Field(default="", max_length=512)


class Planner(Protocol):
    name: str

    def next(self, goal: str, context: ContextSnapshot,
             observations: list["Observation"]) -> ProposedCall: ...


@dataclass
class Observation:
    step: int
    tool: str
    ok: bool
    output: dict = field(default_factory=dict)
    error: str = ""


@dataclass
class LoopResult:
    status: str  # "finished" | "budget" | "no_progress" | "stale_context" | "denied"
    reason: str
    observations: list[Observation] = field(default_factory=list)
    steps: int = 0

    @property
    def outputs(self) -> list[dict]:
        return [o.output for o in self.observations if o.ok]


def run_loop(
    *,
    goal: str,
    planner: Planner,
    registry: ToolRegistry,
    context: ContextSnapshot,
    live_context: callable,
    max_steps: int = 8,
    max_failures_per_tool: int = 2,
) -> LoopResult:
    """Execute a bounded plan. ``live_context()`` returns the current snapshot."""
    if max_steps < 1:
        raise ValueError("max_steps must be positive")
    observations: list[Observation] = []
    failures: dict[str, int] = {}
    for step in range(max_steps):
        current = live_context()
        if context.superseded_by(current):
            return LoopResult("stale_context", "the task, frame or annotation changed", observations, step)
        proposed = planner.next(goal, current, observations)
        if proposed.finish:
            return LoopResult("finished", proposed.summary or "planner finished", observations, step)
        if not proposed.tool:
            return LoopResult("no_progress", "planner proposed neither a tool nor a finish", observations, step)
        try:
            out: ToolOutput = registry.dispatch(proposed.tool, proposed.args, current)
            observations.append(Observation(step, proposed.tool, True, out.model_dump()))
        except ToolDenied as exc:
            observations.append(Observation(step, proposed.tool, False, error=str(exc)))
            return LoopResult("denied", str(exc), observations, step)
        except ToolError as exc:
            failures[proposed.tool] = failures.get(proposed.tool, 0) + 1
            observations.append(Observation(step, proposed.tool, False, error=str(exc)))
            if failures[proposed.tool] >= max_failures_per_tool:
                return LoopResult("no_progress",
                                  f"{proposed.tool} failed {failures[proposed.tool]} times: {exc}",
                                  observations, step)
    return LoopResult("budget", f"reached {max_steps} steps without finishing", observations, max_steps)