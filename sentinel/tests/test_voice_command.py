import pytest

from sentinel.ui.voice_command import ResolvedCommand, VoiceSession, VoiceStateError


def cmd(action="suggest", **kw):
    base = dict(action=action, task_id=3, frame_start=0, frame_end=200, labels=("person",), transcript="find people here")
    return ResolvedCommand(**{**base, **kw})


def _cmd_with_context(context):
    return cmd(context=context)


def armed(**kw):
    v = VoiceSession(**kw)
    v.configure_wake_phrase("hey harness")
    return v


def test_happy_path():
    v = armed()
    v.heard_wake_word()
    assert v.state == "LISTENING"
    v.heard_speech("find people in the next 200 frames")
    assert v.transcribe() == "find people in the next 200 frames"
    v.resolve(cmd())
    assert v.state == "INTERPRETING" and v.pending is not None
    out = v.confirm()
    assert v.state == "WORKING" and out.action == "suggest"
    v.finish("12 proposals staged for review")
    assert v.state == "REVIEW" and "12 proposals" in v.last_result
    v.verify(None, readback={"reconciled": True, "reason": ""})
    assert v.state == "VERIFIED"


def test_wake_again_interrupts_and_clears():
    v = armed()
    v.heard_wake_word()
    v.heard_speech("find vehicles")
    v.transcribe()
    v.resolve(cmd())
    v.confirm()
    v.heard_wake_word()  # interrupt while working
    assert v.state == "LISTENING"
    assert v.pending is None and v.transcript == ""


def test_stop_word_and_stop_control():
    v = armed()
    v.heard_wake_word()
    v.heard_speech("find vehicles")
    v.heard_speech("stop")
    assert v.state == "ARMED" and v.transcript == ""
    v.heard_wake_word()
    v.stop()
    assert v.state == "ARMED"


def test_speech_requires_listening():
    with pytest.raises(VoiceStateError):
        VoiceSession().heard_speech("hello")


def test_cannot_confirm_without_resolution():
    v = armed()
    v.heard_wake_word()
    with pytest.raises(VoiceStateError):
        v.confirm()


def test_reject_returns_to_ready():
    v = armed()
    v.heard_wake_word()
    v.transcribe()
    v.resolve(cmd())
    v.reject()
    assert v.state == "ARMED" and v.pending is None


def test_voice_never_approves_a_write():
    v = armed()
    v.heard_wake_word()
    w = cmd(action="write_request")
    verdict = v.request_write(w)
    assert verdict.startswith("WRITE_PENDING_APPROVAL")
    assert v.state == "LISTENING"  # nothing was committed by voice


def test_history_is_recorded():
    v = armed()
    v.heard_wake_word()
    v.stop()
    assert v.history == [("ARMED", "wake"), ("LISTENING", "stop")]


def test_disabled_voice_captures_nothing():
    v = armed()
    v.set_enabled(False)
    assert v.state == "OFF"
    v.heard_wake_word()  # ignored: stays OFF
    assert v.state == "OFF"
    with pytest.raises(VoiceStateError):
        v.heard_speech("hello")
    v.set_enabled(True)
    assert v.state == "ARMED"


def test_verify_requires_review_and_readback():
    v = armed()
    with pytest.raises(VoiceStateError):
        v.verify(True)
    v.heard_wake_word()
    v.transcribe()
    v.resolve(cmd())
    v.confirm()
    v.finish("done")
    with pytest.raises(VoiceStateError):  # no readback evidence: cannot claim verified
        v.verify(True)
    v.verify(None, readback={"reconciled": False, "reason": "readback mismatch: ['o1']"})
    assert v.state == "FAILED"


def test_verify_reconciliation_and_mismatched_claims():
    v = armed()
    v.heard_wake_word()
    v.transcribe()
    v.resolve(cmd())
    v.confirm()
    v.finish("done")
    with pytest.raises(VoiceStateError):  # a claim that disagrees with evidence
        v.verify(True, readback={"reconciled": False, "reason": "readback mismatch"})
    v.verify(None, readback={"reconciled": False, "reason": "write outcome unknown: TimeoutError"})
    assert v.state == "FAILED" and v.reconciliation_required  # distinct from plain failure


def test_cancel_only_from_active_states():
    v = armed()
    with pytest.raises(VoiceStateError):
        v.cancel()
    v.heard_wake_word()
    v.transcribe()
    v.resolve(cmd())
    v.cancel()
    assert v.state == "CANCELLED"


def snapshot(annotation_revision="a" * 64, task_id=1):
    from sentinel.core.schemas import ContextSnapshot

    return ContextSnapshot(task_id=task_id, frame_idx=10, selection=["shape_7"],
                           ontology_revision="onto-v1", annotation_revision=annotation_revision)


def test_task_change_invalidates_pending_context():
    v = armed()
    v.heard_wake_word()
    v.transcribe()
    v.resolve(_cmd_with_context(snapshot()))
    assert not v.context_changed(snapshot())  # same context: nothing to invalidate
    assert v.context_changed(snapshot(annotation_revision="b" * 64))  # a human edited
    assert v.state == "CANCELLED" and v.pending is None
    with pytest.raises(VoiceStateError):  # nothing to confirm against stale context
        v.confirm()


def test_switching_task_invalidates_even_while_working():
    v = armed()
    v.heard_wake_word()
    base = _cmd_with_context(snapshot())
    v.transcribe()
    v.resolve(base)
    v.confirm()
    assert v.state == "WORKING"
    assert v.context_changed(snapshot(task_id=2))
    assert v.state == "CANCELLED"


def test_no_context_means_nothing_to_invalidate():
    v = armed()
    v.heard_wake_word()
    v.transcribe()
    v.resolve(cmd())
    assert not v.context_changed(snapshot())


# P1 addendum: no default wake phrase ---------------------------------------
def test_no_default_wake_phrase():
    v = VoiceSession()
    with pytest.raises(VoiceStateError, match="no wake phrase configured"):
        v.heard_wake_word()
    with pytest.raises(ValueError):
        v.configure_wake_phrase("  ")
    v.configure_wake_phrase("hello harness")
    assert v.wake_word == "hello harness"


# P1 addendum: mute / lock stops capture ------------------------------------
def test_mute_stops_capture_and_discards():
    v = armed()
    v.heard_wake_word()
    v.heard_speech("tighten this boundary")
    v.mute()
    assert v.state == "ARMED" and v.transcript == "" and v.pending is None
    assert not v.heard_wake_word()  # muted: cannot reactivate
    v.unmute()
    assert v.heard_wake_word()


# P1 addendum: wake re-trigger suppressed during speech output ---------------
def test_wake_suppressed_while_app_is_speaking():
    v = armed()
    v.set_speaking(True)
    assert not v.heard_wake_word()
    assert v.state == "ARMED"
    v.set_speaking(False)
    assert v.heard_wake_word()


# P1 addendum: pre-wake audio is never uploaded ------------------------------
def test_unseparable_pre_roll_asks_user_to_repeat():
    v = armed()
    assert v.heard_wake_word(pre_roll_separable=False)
    assert v.needs_repeat  # pre-wake audio dropped; the user repeats after the cue
    v.heard_speech("tighten this boundary")
    assert v.needs_repeat  # until the command is finalized
    assert v.transcribe() == "tighten this boundary"


# P1 addendum: only a final transcript resolves ------------------------------
def test_partial_transcript_never_resolves():
    v = armed()
    v.heard_wake_word()
    with pytest.raises(VoiceStateError, match="final transcript"):
        v.resolve(cmd())  # still LISTENING, never a launch
    assert v.pending is None