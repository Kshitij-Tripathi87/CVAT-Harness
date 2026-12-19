"""Resolve a command against the live CVAT context, deterministically.

The context is data: it says which task, frame, shapes and range are real.
References like "this", "selected" or "until the end" are resolved here,
never guessed by the model, and the result is re-checked against the live
context before anything is dispatched.
"""

from __future__ import annotations

import re

from sentinel.core.schemas import ContextSnapshot, InspectionCommand

THIS = re.compile(r"\b(this|it|selected|the object)\b", re.I)
UNTIL_END = re.compile(r"\b(until|to) the (end|last frame)\b|\ball frames\b", re.I)
TRACK = re.compile(r"\b(track|follow)\b", re.I)
REFINE = re.compile(r"\b(tighten|refine|adjust)\b", re.I)
ALL = re.compile(r"\b(all|every)\b", re.I)
EXPLICIT_RANGE = re.compile(r"\bframes?\s+(\d+)\s*(?:-|to|through)\s*(\d+)\b", re.I)
BACKWARDS = re.compile(r"\b(backwards?|reverse|previous frames?)\b", re.I)
WRITE_WORDS = re.compile(r"\b(save|apply|commit|write|delete|submit)\b", re.I)


def resolve_command(text: str, context: ContextSnapshot, task_frames: int) -> InspectionCommand:
    """Grammar-level resolution: the cheapest correct interpretation, or clarify."""
    if task_frames < 1:
        raise ValueError("task has no frames")
    selection = list(context.selection)
    frame = context.frame_idx

    if WRITE_WORDS.search(text):
        return InspectionCommand(action="clarify", needs_clarification=True,
                                 question="This session is preview-only: I cannot save, apply or delete in CVAT.")
    if BACKWARDS.search(text):
        return InspectionCommand(action="clarify", needs_clarification=True,
                                 question="I can only track forward from the current frame.")

    start, end = frame, min(frame + 1, task_frames)
    explicit = EXPLICIT_RANGE.search(text)
    if explicit:
        first, last = int(explicit.group(1)), int(explicit.group(2)) + 1  # inclusive -> half-open
        if first < frame or last > task_frames or last <= first:
            return InspectionCommand(action="clarify", needs_clarification=True,
                                     question=f"That range must lie within {frame}-{task_frames - 1}.")
        start, end = first, last
    elif UNTIL_END.search(text):
        end = task_frames

    if ALL.search(text) and not THIS.search(text):
        return InspectionCommand(action="annotate_all", frame_start=start, frame_end=end)
    if TRACK.search(text) or REFINE.search(text):
        if len(selection) == 1:
            action = "track_selected" if TRACK.search(text) else "refine_selected"
            return InspectionCommand(action=action, target_shape_id=selection[0],
                                     frame_start=start, frame_end=end)
        if not selection:
            return InspectionCommand(action="clarify", needs_clarification=True,
                                     question="Draw or select a box first, then repeat the command.")
        return InspectionCommand(action="clarify", needs_clarification=True,
                                 question=f"You have {len(selection)} shapes selected; select exactly one.")
    return InspectionCommand(action="clarify", needs_clarification=True,
                             question="What should I do: track, refine or annotate all?")


def recheck(command: InspectionCommand, context: ContextSnapshot, task_frames: int) -> InspectionCommand:
    """Bind a proposed command to the live context; anything stale becomes clarify.

    This is the guard for a model's answer: even a schema-valid plan is
    refused if the shape no longer exists, the range is impossible, or the
    task changed while the model was thinking.
    """
    if command.action == "clarify":
        return command
    if command.target_shape_id and command.target_shape_id not in context.selection:
        return InspectionCommand(
            action="clarify", needs_clarification=True,
            question="The selected object changed; select it again and repeat.",
        )
    if command.frame_end > task_frames or command.frame_start < context.frame_idx:
        return InspectionCommand(
            action="clarify", needs_clarification=True,
            question=f"The frame range must lie within {context.frame_idx}-{task_frames - 1}.",
        )
    return command


def inclusive_range(command: InspectionCommand) -> tuple[int, int] | None:
    """What the annotator is shown: inclusive [first, last]."""
    if not command.frame_end:
        return None
    return command.frame_start, command.frame_end - 1