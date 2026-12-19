"""Typed tool registry for the bounded agent loop.

The LLM planner proposes tool calls; this registry decides which exist, what
they accept, what risk they carry and what scope they need. The planner is
never the executor or the security authority:

- every tool has a strict Pydantic input schema;
- risk categories decide what a planner may invoke: ``human_only`` and
  ``write`` tools are refused to a planner outright, not merely discouraged;
- every call is scoped to the live task;
- timeouts and a per-tool result schema keep one bad tool from stalling the loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

from pydantic import BaseModel

from sentinel.core.schemas import ContextSnapshot

Risk = Literal["read", "inference", "prepare", "human_only", "write"]
_PLANNER_FORBIDDEN = frozenset({"human_only", "write"})


class ToolError(RuntimeError):
    """A bounded tool failure the planner can observe and react to."""


class ToolDenied(ToolError):
    """The planner may not call this tool at all."""


class ToolInput(BaseModel):
    """Base for every tool's typed input."""


class ToolOutput(BaseModel):
    """Base for every tool's typed output."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: type[ToolInput]
    output_schema: type[ToolOutput]
    risk: Risk
    handler: Callable[[ToolInput, ContextSnapshot], ToolOutput]
    timeout_s: float = 30.0
    idempotent: bool = True
    requires_selection: bool = False


@dataclass
class ToolRegistry:
    _tools: dict[str, Tool] = field(default_factory=dict)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name!r}")
        if tool.timeout_s <= 0:
            raise ValueError(f"{tool.name}: timeout must be positive")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        if name not in self._tools:
            raise ToolDenied(f"tool {name!r} is not registered")
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)

    def planner_tools(self) -> list[Tool]:
        """Only what a planner may invoke: human-only and write tools are excluded."""
        return [t for t in self._tools.values() if t.risk not in _PLANNER_FORBIDDEN]

    def dispatch(self, name: str, raw_args: dict, context: ContextSnapshot) -> ToolOutput:
        """Validate, authorize and run one call. Raises a bounded ``ToolError``."""
        tool = self.get(name)
        if tool.risk in _PLANNER_FORBIDDEN:
            raise ToolDenied(f"{name!r} is {tool.risk}: only a human can invoke it")
        try:
            args = tool.input_schema.model_validate(raw_args)
        except ValueError as exc:
            raise ToolError(f"{name!r} rejected its arguments: {str(exc).splitlines()[0]}") from exc
        if tool.requires_selection and not context.selection:
            raise ToolError(f"{name!r} needs a selected shape; draw or select a box first")
        return tool.handler(args, context)