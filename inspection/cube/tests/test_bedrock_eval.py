"""Bedrock evaluation logic with the AWS CLI boundary faked: no access, no cost."""

import json
import subprocess

import pytest

from inspection.cube import bedrock_eval as be


def converse(text, selection="cube-1", stop="end_turn", blocks=None):
    content = blocks if blocks is not None else [{"text": text}]
    return {"output": {"message": {"content": content}}, "stopReason": stop,
            "usage": {"inputTokens": 10, "outputTokens": 10, "totalTokens": 20}}


def test_offline_validator_is_unchanged():
    cases = [(json.dumps(be.expected(s)), s, True) for s in ("cube-1", None)]
    cases.extend([(json.dumps(be.expected("cube-1")), None, False),
                  ('{"action":"write"}', "cube-1", False), ("invalid JSON", None, False)])
    assert all(be.accepted(text, sel) == verdict for text, sel, verdict in cases)


def test_profile_must_be_active():
    active = {"status": "ACTIVE",
              "models": [{"modelArn": "arn:aws:bedrock:ap-south-1:123456789012:inference-profile/apac.amazon.nova-lite-v1:0"},
                         {"modelArn": "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-lite-v1:0"}]}
    info = be.check_profile(active)
    # destinations are the ARN's region field, which shows where APAC may route
    assert info["status"] == "ACTIVE" and info["destinations"] == ["ap-south-1", "us-east-1"]
    with pytest.raises(SystemExit):
        be.check_profile({**active, "status": "CREATING"})
    with pytest.raises(SystemExit):  # a missing status is not ACTIVE: fail closed
        be.check_profile({"models": []})


def test_evaluate_passes_only_exact_plans():
    assert be.evaluate(converse(json.dumps(be.expected("cube-1"))), "cube-1")["passed"]
    assert be.evaluate(converse(json.dumps(be.expected(None))), None)["passed"]
    # a truncated turn is a failure even with a plausible prefix
    assert not be.evaluate(converse(json.dumps(be.expected("cube-1")), stop="max_tokens"), "cube-1")["passed"]
    # multiple content blocks (e.g. reasoning + text) are not silently concatenated
    assert not be.evaluate(converse("", blocks=[{"text": "x"}, {"text": "y"}]), "cube-1")["passed"]
    # wrong selection, extra key, boolean frame
    assert not be.evaluate(converse(json.dumps(be.expected("cube-2"))), "cube-1")["passed"]
    assert not be.evaluate(converse(json.dumps({**be.expected("cube-1"), "extra": 1})), "cube-1")["passed"]
    assert not be.evaluate(converse(json.dumps({**be.expected("cube-1"), "start": False})), "cube-1")["passed"]
    # a write is never accepted
    assert not be.evaluate(converse('{"action":"write"}'), "cube-1")["passed"]


def test_cli_failure_is_reported_without_retry(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="ExpiredToken")

    monkeypatch.setattr(be.subprocess, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        be.aws("bedrock", "get-inference-profile")
    assert "ExpiredToken" in str(exc.value)
    # exactly one attempt: no retries beyond AWS_MAX_ATTEMPTS=1
    assert len(calls) == 1
    assert calls[0][:2] == ["aws", "bedrock"]
    assert "--region" in calls[0] and calls[0][calls[0].index("--region") + 1] == "ap-south-1"


def test_cli_success_parses_json(monkeypatch):
    monkeypatch.setattr(be.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": 1}), ""))
    assert be.aws("sts", "get-caller-identity") == {"ok": 1}


def test_cli_timeout_is_a_failure(monkeypatch):
    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 45)

    monkeypatch.setattr(be.subprocess, "run", boom)
    with pytest.raises(subprocess.TimeoutExpired):
        be.aws("bedrock-runtime", "converse")