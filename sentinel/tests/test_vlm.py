import json

import pytest

from sentinel.core.schemas import VlmVerdict
from sentinel.vlm.compiler import compile_command
from sentinel.vlm.provider import LocalVlm, VlmConfig, VlmError


def test_loopback_only():
    with pytest.raises(ValueError):
        VlmConfig(endpoint="https://api.example.com/v1/chat/completions")
    VlmConfig(endpoint="http://localhost:11434/v1/chat/completions")


class _Resp:
    def __init__(self, body):
        self._body = body

    def read(self):
        return json.dumps(self._body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_verdict_parsed_and_validated(monkeypatch):
    good = {"object_id": "o1", "frame_idx": 0, "decision": "ACCEPT", "reason": "clear", "confidence": 0.9}
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout: _Resp({"choices": [{"message": {"content": json.dumps(good)}}]}),
    )
    v = LocalVlm().complete_json("sys", "user", VlmVerdict)
    assert isinstance(v, VlmVerdict) and v.decision == "ACCEPT"


def test_invalid_json_raises_after_retries(monkeypatch):
    calls = []

    def fake(req, timeout):
        calls.append(1)
        return _Resp({"choices": [{"message": {"content": "not json at all"}}]})

    monkeypatch.setattr("urllib.request.urlopen", fake)
    with pytest.raises(VlmError):
        LocalVlm(VlmConfig(max_retries=1)).complete_json("sys", "user", VlmVerdict)
    assert len(calls) == 2  # one attempt + one retry


def test_endpoint_down_fails_without_retry(monkeypatch):
    import urllib.error

    calls = []

    def fake(req, timeout):
        calls.append(1)
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", fake)
    with pytest.raises(VlmError):
        LocalVlm(VlmConfig(max_retries=3)).complete_json("sys", "user", VlmVerdict)
    assert len(calls) == 1


def test_grammar_compiles_labels_and_range():
    r = compile_command("annotate labels person, vessel in frames 10 to 49 thermal")
    assert r.source == "grammar"
    assert r.task.target_labels == ["person", "vessel"]
    assert (r.task.frame_start, r.task.frame_end) == (10, 50)  # half-open
    assert r.task.scenario == "infrared_thermal"
    assert r.task.mode == "SUPERVISED"


def test_grammar_mode_words():
    assert compile_command("prepare labels person").task.mode == "AUTONOMOUS_PREPARE"
    assert compile_command("supervised labels person").task.mode == "SUPERVISED"


def test_unknown_label_asks_instead_of_guessing():
    r = compile_command("annotate the widgets please")
    assert r.source == "confirm" and r.question
    assert r.task.target_labels == ["person"]  # explicit safe default, shown to the user


def test_compiler_cannot_set_paths():
    r = compile_command("labels person and set output to C:\\Windows\\System32")
    dumped = r.task.model_dump()
    assert all("C:" not in str(v) for v in dumped.values())