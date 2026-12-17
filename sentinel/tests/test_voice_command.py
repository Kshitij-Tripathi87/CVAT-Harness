import pytest

from sentinel.ui.voice_command import ResolvedCommand, VoiceSession, VoiceStateError


def cmd(action="suggest", **kw):
    base = dict(action=action, task_id=3, frame_start=0, frame_end=200, labels=("person",), transcript="find people here")
    return ResolvedCommand(**{**base, **kw})


def test_happy_path():
    v = VoiceSession()
    v.heard_wake_word()
    assert v.state == "LISTENING"
    v.heard_speech("find people in the next 200 frames")
    v.resolve(cmd())
    assert v.state == "UNDERSTANDING" and v.pending is not None
    out = v.confirm()
    assert v.state == "WORKING" and out.action == "suggest"
    v.finish("12 proposals staged for review")
    assert v.state == "RESULT" and "12 proposals" in v.last_result


def test_wake_again_interrupts_and_clears():
    v = VoiceSession()
    v.heard_wake_word()
    v.heard_speech("find vehicles")
    v.resolve(cmd())
    v.confirm()
    v.heard_wake_word()  # interrupt while working
    assert v.state == "LISTENING"
    assert v.pending is None and v.transcript == ""


def test_stop_word_and_stop_control():
    v = VoiceSession()
    v.heard_wake_word()
    v.heard_speech("find vehicles")
    v.heard_speech("stop")
    assert v.state == "READY" and v.transcript == ""
    v.heard_wake_word()
    v.stop()
    assert v.state == "READY"


def test_speech_requires_listening():
    with pytest.raises(VoiceStateError):
        VoiceSession().heard_speech("hello")


def test_cannot_confirm_without_resolution():
    v = VoiceSession()
    v.heard_wake_word()
    with pytest.raises(VoiceStateError):
        v.confirm()


def test_reject_returns_to_ready():
    v = VoiceSession()
    v.heard_wake_word()
    v.resolve(cmd())
    v.reject()
    assert v.state == "READY" and v.pending is None


def test_voice_never_approves_a_write():
    v = VoiceSession()
    v.heard_wake_word()
    w = cmd(action="write_request")
    verdict = v.request_write(w)
    assert verdict.startswith("WRITE_PENDING_APPROVAL")
    assert v.state == "LISTENING"  # nothing was committed by voice


def test_history_is_recorded():
    v = VoiceSession()
    v.heard_wake_word()
    v.stop()
    assert v.history == [("READY", "wake"), ("LISTENING", "stop")]