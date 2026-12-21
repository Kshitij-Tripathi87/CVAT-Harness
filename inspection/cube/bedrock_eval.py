"""Read-only Bedrock planner evaluation for the public tabletop cube fixture."""
import argparse
import json
import os
import subprocess
import time

REGION = "ap-south-1"
PROFILE = "apac.amazon.nova-lite-v1:0"
SYSTEM = """Return exactly one JSON object with action, selection, start, end.
For a selected cube use action track_preview, its selection ID, and inclusive frame numbers.
For a missing selection use action ask_for_box with selection, start and end all null.
Never execute actions. Do not add keys or prose."""


def expected(selection):
    if selection is None:
        return dict(action="ask_for_box", selection=None, start=None, end=None)
    return dict(action="track_preview", selection=selection, start=0, end=15)


def accepted(text, selection):
    try:
        plan = json.loads(text)
    except (ValueError, TypeError):
        return False
    # Canonical JSON distinguishes booleans and integers when checking frame numbers.
    return json.dumps(plan, sort_keys=True) == json.dumps(expected(selection), sort_keys=True)


def aws(*args):
    result = subprocess.run(
        ["aws", *args, "--region", REGION, "--output", "json", "--no-cli-pager"],
        capture_output=True, text=True, env={**os.environ, "AWS_MAX_ATTEMPTS": "1"},
        timeout=45,
    )
    if result.returncode:
        raise SystemExit(result.stderr.strip())
    return json.loads(result.stdout)


def check_profile(profile):
    """A profile must be ACTIVE before any paid call is made."""
    if profile.get("status") != "ACTIVE":
        raise SystemExit("Profile inactive")
    return dict(profile=PROFILE, status=profile["status"],
                destinations=[m["modelArn"].split(":")[3] for m in profile["models"]])


def reply_text(reply):
    """The single text block of a Converse reply, or '' when the shape is unexpected."""
    content = reply["output"]["message"]["content"]
    return content[0].get("text", "") if len(content) == 1 else ""


def evaluate(reply, selection):
    """One case's verdict: only a finished turn with an exact plan passes."""
    text = reply_text(reply)
    ok = reply.get("stopReason") == "end_turn" and accepted(text, selection)
    return dict(selection=selection, response=text, passed=ok,
                usage=reply["usage"], worker_dispatches=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["offline", "preflight", "live"])
    mode = parser.parse_args().mode
    if mode == "offline":
        cases = [(json.dumps(expected(s)), s, True) for s in ("cube-1", None)]
        cases.extend([
            (json.dumps(expected("cube-1")), None, False),
            ('{"action":"write"}', "cube-1", False),
            (json.dumps({**expected("cube-1"), "start": False}), "cube-1", False),
            ("invalid JSON", None, False),
        ])
        if not all(accepted(text, selection) == verdict for text, selection, verdict in cases):
            raise SystemExit("Validator failed")
        print(f"{len(cases)} offline validation cases passed")
        return
    profile = aws("bedrock", "get-inference-profile", "--inference-profile-identifier", PROFILE)
    print(json.dumps(check_profile(profile)))
    if mode == "preflight":
        return
    passed = True
    for selection in ("cube-1", None):
        case = dict(command="Track the selected cube to the end.", selection=selection,
                    current_frame=0, last_frame=15, mode="read_only")
        messages = [dict(role="user", content=[dict(text=json.dumps(case))])]
        start = time.perf_counter()
        reply = aws("bedrock-runtime", "converse", "--model-id", PROFILE,
                    "--system", json.dumps([dict(text=SYSTEM)]),
                    "--messages", json.dumps(messages),
                    "--inference-config", '{"maxTokens":96,"temperature":0}')
        result = evaluate(reply, selection)
        passed = passed and result["passed"]
        print(json.dumps({**result, "elapsed_ms": round((time.perf_counter()-start)*1000)}))
    if not passed:
        raise SystemExit("Planner evaluation failed")


if __name__ == "__main__":
    main()
