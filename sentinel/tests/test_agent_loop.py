"""The bounded loop enforces what the planner proposes but cannot decide."""

import pytest
from pydantic import Field

from sentinel.agent.loop import Observation, ProposedCall, run_loop
from sentinel.agent.tools import Tool, ToolDenied, ToolError, ToolInput, ToolOutput, ToolRegistry
from sentinel.core.schemas import ContextSnapshot


def ctx(selection=("shape_7",), revision="a" * 64, task=1):
    return ContextSnapshot(task_id=task, frame_idx=0, selection=list(selection),
                           ontology_revision="o", annotation_revision=revision)


class CountArgs(ToolInput):
    n: int = Field(ge=1, le=5)


class CountOut(ToolOutput):
    counted: int


def registry(fail_times=None):
    reg = ToolRegistry()
    calls = {"n": 0}

    def count(args, context):
        calls["n"] += 1
        remaining = (fail_times or {}).get("count")
        if remaining is not None and calls["n"] <= remaining:
            raise ToolError("temporary failure")
        return CountOut(counted=args.n)

    reg.register(Tool("count", "count objects", CountArgs, CountOut, "read", count))
    reg.register(Tool("needs_box", "inspect selected", ToolInput, CountOut, "inference",
                      lambda a, c: CountOut(counted=len(c.selection)), requires_selection=True))
    reg.register(Tool("approve", "human approval", ToolInput, CountOut, "human_only",
                      lambda a, c: CountOut(counted=0)))
    reg.register(Tool("write_it", "CVAT mutation", ToolInput, CountOut, "write",
                      lambda a, c: CountOut(counted=0)))
    return reg, calls


class Scripted:
    name = "scripted"

    def __init__(self, calls):
        self._calls = list(calls)
        self.seen: list[list[Observation]] = []

    def next(self, goal, context, observations):
        self.seen.append(list(observations))
        return self._calls.pop(0) if self._calls else ProposedCall(finish=True, summary="out of script")


def call(tool, **args):
    return ProposedCall(tool=tool, args=args)


FINISH = ProposedCall(finish=True, summary="done")


def test_multi_step_loop_feeds_observations_back():
    reg, _ = registry()
    plan = Scripted([call("count", n=2), call("count", n=3), FINISH])
    result = run_loop(goal="count", planner=plan, registry=reg, context=ctx(), live_context=lambda: ctx())
    assert result.status == "finished" and result.steps == 2
    assert [o.output["counted"] for o in result.observations] == [2, 3]
    # step 2's planner saw step 1's observation
    assert plan.seen[1][0].output == {"counted": 2}


def test_unregistered_tool_is_denied():
    reg, _ = registry()
    result = run_loop(goal="x", planner=Scripted([call("rm_rf")]), registry=reg,
                      context=ctx(), live_context=lambda: ctx())
    assert result.status == "denied" and "not registered" in result.reason


@pytest.mark.parametrize("forbidden", ["approve", "write_it"])
def test_planner_can_never_invoke_human_only_or_write_tools(forbidden):
    reg, _ = registry()
    result = run_loop(goal="x", planner=Scripted([call(forbidden)]), registry=reg,
                      context=ctx(), live_context=lambda: ctx())
    assert result.status == "denied"
    assert "only a human" in result.reason


def test_invalid_arguments_are_an_observation_not_a_crash():
    reg, _ = registry()
    plan = Scripted([call("count", n=99), FINISH])
    result = run_loop(goal="x", planner=plan, registry=reg, context=ctx(), live_context=lambda: ctx())
    assert result.status == "finished"
    assert not result.observations[0].ok and "rejected its arguments" in result.observations[0].error


def test_stale_context_ends_the_loop():
    reg, _ = registry()
    start = ctx()
    moved = {"now": start}

    def live():
        return moved["now"]

    class MovingPlanner(Scripted):
        def next(self, goal, context, observations):
            moved["now"] = ctx(revision="b" * 64)  # a human edits while the agent works
            return super().next(goal, context, observations)

    plan = MovingPlanner([call("count", n=1), call("count", n=1)])
    result = run_loop(goal="x", planner=plan, registry=reg, context=start, live_context=live)
    assert result.status == "stale_context"
    assert result.observations[0].ok  # first step ran; nothing was retargeted after


def test_repeated_failure_stops_the_loop():
    reg, _ = registry(fail_times={"count": 99})
    result = run_loop(goal="x", planner=Scripted([call("count", n=1)] * 5), registry=reg,
                      context=ctx(), live_context=lambda: ctx(), max_failures_per_tool=2)
    assert result.status == "no_progress" and "failed 2 times" in result.reason
    assert len(result.observations) == 2


def test_transient_failure_then_recovery():
    reg, _ = registry(fail_times={"count": 1})
    result = run_loop(goal="x", planner=Scripted([call("count", n=1), call("count", n=1), FINISH]),
                      registry=reg, context=ctx(), live_context=lambda: ctx())
    assert result.status == "finished"
    assert [o.ok for o in result.observations] == [False, True]


def test_budget_is_enforced():
    reg, _ = registry()
    result = run_loop(goal="x", planner=Scripted([call("count", n=1)] * 10), registry=reg,
                      context=ctx(), live_context=lambda: ctx(), max_steps=3)
    assert result.status == "budget" and result.steps == 3


def test_selection_required_tool_without_selection():
    reg, _ = registry()
    result = run_loop(goal="x", planner=Scripted([call("needs_box")]), registry=reg,
                      context=ctx(selection=()), live_context=lambda: ctx(selection=()))
    assert not result.observations[0].ok
    assert "draw or select a box" in result.observations[0].error


def test_planner_tools_exclude_human_and_write():
    reg, _ = registry()
    assert [t.name for t in reg.planner_tools()] == ["count", "needs_box"]
    assert reg.names() == ["approve", "count", "needs_box", "write_it"]


def test_duplicate_tool_and_bad_timeout_rejected():
    reg, _ = registry()
    with pytest.raises(ValueError, match="duplicate"):
        reg.register(Tool("count", "d", ToolInput, CountOut, "read", lambda a, c: CountOut(counted=0)))
    with pytest.raises(ValueError, match="timeout"):
        reg.register(Tool("slow", "d", ToolInput, CountOut, "read", lambda a, c: CountOut(counted=0), timeout_s=0))