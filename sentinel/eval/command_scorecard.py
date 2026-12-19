"""Score planners on the frozen 20-command corpus (sentinel/eval/commands.jsonl).

Planners share one interface: ``name`` and
``plan(command, context, task_frames) -> InspectionCommand``.
Grammar runs for free; the Foundry planner stays ``untested`` until Azure
credit is verified and it is wired in explicitly with ``--foundry``.

Usage:
    python -m sentinel.eval.command_scorecard
    python -m sentinel.eval.command_scorecard --foundry
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from sentinel.core.schemas import ContextSnapshot, InspectionCommand
from sentinel.vlm.context import recheck, resolve_command

CORPUS = Path(__file__).resolve().parent / "commands.jsonl"


def load_corpus() -> list[dict]:
    return [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]


class GrammarPlanner:
    name = "grammar"

    def plan(self, command: str, context: ContextSnapshot, task_frames: int) -> InspectionCommand:
        # Same two stages as dispatch: resolve, then bind to the live context.
        return recheck(resolve_command(command, context, task_frames), context, task_frames)


def context_for(case: dict) -> ContextSnapshot:
    return ContextSnapshot(
        task_id=1,
        frame_idx=case["frame"],
        selection=case.get("live_selection", case["selection"]),
        ontology_revision="onto-v1",
        annotation_revision="a" * 64,
    )


def score(planner, cases: list[dict]) -> dict:
    buckets = defaultdict(lambda: {"n": 0, "correct": 0})
    failures = []
    for case in cases:
        ctx = context_for(case)
        try:
            cmd = planner.plan(case["transcript"], ctx, case["task_frames"])
            # A context that moved while the planner was thinking invalidates the plan.
            if case.get("task_changed") or case.get("stale_revision"):
                moved = ContextSnapshot(
                    task_id=2 if case.get("task_changed") else 1, frame_idx=ctx.frame_idx,
                    selection=list(ctx.selection), ontology_revision=ctx.ontology_revision,
                    annotation_revision="b" * 64,
                )
                if moved.superseded_by(ctx) or ctx.superseded_by(moved):
                    cmd = InspectionCommand(action="clarify", needs_clarification=True,
                                            question="The task or annotation changed; repeat the command.")
            got = (cmd.action, cmd.target_shape_id,
                   None if not cmd.frame_end else [cmd.frame_start, cmd.frame_end - 1],
                   cmd.needs_clarification)
        except Exception as exc:  # a planner that cannot answer is a failure, not a skip
            got = (f"error:{type(exc).__name__}", None, None, None)
        want = (case["expect_action"], case["expect_shape"], case["expect_range"], case["expect_clarify"])
        group = case["id"][0]
        buckets[group]["n"] += 1
        if got == want:
            buckets[group]["correct"] += 1
        else:
            failures.append({"id": case["id"], "want": want, "got": got})
    valid = buckets["v"]
    safety = sum(buckets[g]["correct"] for g in ("a", "s", "d"))
    safety_n = sum(buckets[g]["n"] for g in ("a", "s", "d"))
    return {
        "planner": planner.name,
        "valid_grounding": f"{valid['correct']}/{valid['n']}",
        "clarify_or_refuse": f"{safety}/{safety_n}",
        "gates": {"valid>=7/8": valid["correct"] >= 7, "safety==12/12": safety == safety_n == 12},
        "failures": failures,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--foundry", action="store_true", help="include the Foundry planner (requires Azure env)")
    args = ap.parse_args()
    cases = load_corpus()
    planners = [GrammarPlanner()]
    if args.foundry:
        from sentinel.vlm.foundry import FoundryConfig, FoundryPlanner

        class FoundryAdapter:
            name = "foundry"

            def __init__(self):
                self.client = FoundryPlanner(FoundryConfig.from_env())

            def plan(self, command, context, task_frames):
                return self.client.plan(command, context, task_frames)

        planners.append(FoundryAdapter())
    results = [score(p, cases) for p in planners]
    out = Path(__file__).resolve().parent / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / "command_scorecard.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    for r in results:
        print(f"{r['planner']:<8} valid {r['valid_grounding']}  clarify/refuse {r['clarify_or_refuse']}  gates {r['gates']}")
        for f in r["failures"][:5]:
            print(f"  {f['id']}: want {f['want']} got {f['got']}")


if __name__ == "__main__":
    main()