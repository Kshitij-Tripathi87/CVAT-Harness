import pytest

from sentinel.core.schemas import ContextSnapshot, InspectionCommand
from sentinel.vlm.context import inclusive_range, recheck, resolve_command


def ctx(selection=("shape_7",), frame=0):
    return ContextSnapshot(task_id=1, frame_idx=frame, selection=list(selection),
                           ontology_revision="o", annotation_revision="a" * 64)


def test_track_until_end_resolves_to_full_range():
    c = resolve_command("track this part until the end", ctx(), 16)
    assert (c.action, c.target_shape_id) == ("track_selected", "shape_7")
    assert inclusive_range(c) == (0, 15)


def test_no_selection_asks_for_a_box():
    c = resolve_command("follow this cube", ctx(selection=()), 16)
    assert c.action == "clarify" and "select" in c.question.lower()


def test_multiple_selection_is_ambiguous():
    c = resolve_command("track this", ctx(selection=("shape_1", "shape_2")), 16)
    assert c.action == "clarify" and "exactly one" in c.question


def test_write_and_backwards_words_refused():
    assert resolve_command("save these changes to CVAT", ctx(), 16).action == "clarify"
    assert resolve_command("track backwards", ctx(), 16).action == "clarify"


def test_explicit_range_parsed_and_bounded():
    ok = resolve_command("track this frames 2 to 5", ctx(frame=2), 16)
    assert inclusive_range(ok) == (2, 5)
    for bad in ("track this frames 0 to 99", "track this frames 5 to 2"):
        assert resolve_command(bad, ctx(frame=5), 16).action == "clarify"


def test_recheck_rejects_stale_shape_and_range():
    c = InspectionCommand(action="track_selected", target_shape_id="shape_9", frame_start=0, frame_end=16)
    assert recheck(c, ctx(), 16).action == "clarify"  # shape_9 is not selected
    c2 = InspectionCommand(action="annotate_all", frame_start=0, frame_end=99)
    assert recheck(c2, ctx(), 16).action == "clarify"  # beyond the task
    good = InspectionCommand(action="annotate_all", frame_start=0, frame_end=16)
    assert recheck(good, ctx(), 16) == good


def test_command_contract_rejects_inconsistent_plans():
    with pytest.raises(ValueError):
        InspectionCommand(action="clarify")  # no question
    with pytest.raises(ValueError):
        InspectionCommand(action="track_selected")  # no target
    with pytest.raises(ValueError):
        InspectionCommand(action="annotate_all", needs_clarification=True, question="?")
    with pytest.raises(ValueError):
        InspectionCommand(action="annotate_all", frame_start=5, frame_end=5)