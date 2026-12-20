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
        "sentinel.vlm.provider.LocalVlm._open",
        lambda self, req, timeout: _Resp({"choices": [{"message": {"content": json.dumps(good)}}]}),
    )
    v = LocalVlm().complete_json("sys", "user", VlmVerdict)
    assert isinstance(v, VlmVerdict) and v.decision == "ACCEPT"


def test_invalid_json_raises_after_retries(monkeypatch):
    calls = []

    def fake(self, req, timeout):
        calls.append(1)
        return _Resp({"choices": [{"message": {"content": "not json at all"}}]})

    monkeypatch.setattr("sentinel.vlm.provider.LocalVlm._open", fake)
    with pytest.raises(VlmError):
        LocalVlm(VlmConfig(max_retries=1)).complete_json("sys", "user", VlmVerdict)
    assert len(calls) == 2  # one attempt + one retry


def test_endpoint_down_fails_without_retry(monkeypatch):
    import urllib.error

    calls = []

    def fake(self, req, timeout):
        calls.append(1)
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("sentinel.vlm.provider.LocalVlm._open", fake)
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
@pytest.mark.parametrize("endpoint", [
    "http://localhost.evil.example/v1/chat/completions",
    "http://127.0.0.10/v1/chat/completions",
    "http://localhost@evil.example/v1/chat/completions",
    "http://localhost:11434/v1/chat/completions?x=1",
    "http://localhost:11434/v1/other",
])
def test_url_prefix_bypass_rejected(endpoint):
    with pytest.raises(ValueError):
        VlmConfig(endpoint=endpoint)


def test_remote_requires_exact_allowlist_and_digest(monkeypatch):
    endpoint = "https://gpu.internal:8443/v1/chat/completions"
    with pytest.raises(ValueError):
        VlmConfig(endpoint=endpoint, approved_internal_endpoints=(endpoint,))
    config = VlmConfig(endpoint=endpoint, approved_internal_endpoints=(endpoint,),
                       expected_model_sha256="a"*64)
    client = LocalVlm(config)
    monkeypatch.setattr(client, "_open", lambda url, timeout: _Resp({"data": [{"id": config.model, "sha256": "b"*64}]}))
    assert not client.available()
    with pytest.raises(VlmError, match="identity unavailable"):
        client.complete_json("sys", "user", VlmVerdict)
    monkeypatch.setattr(client, "_open", lambda url, timeout: _Resp({"data": [{"id": config.model, "sha256": "a"*64}]}))
    assert client.available()


def test_no_redirect_handler():
    import urllib.error
    from sentinel.vlm.provider import _NoRedirect
    with pytest.raises(urllib.error.URLError, match="prohibited"):
        _NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.com")
