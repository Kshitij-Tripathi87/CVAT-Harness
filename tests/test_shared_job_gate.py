import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from spikes import shared_job_gate as gate


def test_compare_and_patch_excludes_editor_until_upstream_commit(monkeypatch):
    started, release, editor_authenticated = Event(), Event(), Event()
    writes = []
    monkeypatch.setenv("REVIEW_USER_ID", "11")
    monkeypatch.setenv("EDITOR_USER_ID", "12")

    def upstream(method, path, headers, body=None):
        actor = headers["actor"]
        if path.endswith("/self"):
            if actor == 12:
                editor_authenticated.set()
            return 200, json.dumps({"id": actor}).encode()
        if method == "GET":
            started.set()
            assert release.wait(5)
            return 200, b"{}"
        writes.append(actor)
        return 200, b"{}"

    monkeypatch.setattr(gate, "upstream", upstream)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(gate.patch, 1, "delete", True, hashlib.sha256(b"{}").hexdigest(), {"actor": 11}, b"{}")
        assert started.wait(5)
        b = pool.submit(gate.patch, 1, "update", False, None, {"actor": 12}, b"{}")
        try:
            assert editor_authenticated.wait(5)
            assert not b.done()
        finally:
            release.set()
        assert a.result().status_code == b.result().status_code == 200
    assert writes == [11, 12]


@pytest.mark.parametrize("failure", [TimeoutError(), 500])
def test_uncertain_dispatch_fences_next_mutation(monkeypatch, failure):
    monkeypatch.setenv("EDITOR_USER_ID", "12")
    monkeypatch.setattr(gate, "fenced", False)
    attempts = []

    def upstream(method, path, headers, body=None):
        if method == "GET":
            return 200, b'{"id":12}'
        attempts.append(1)
        if isinstance(failure, Exception):
            raise failure
        return failure, b""

    monkeypatch.setattr(gate, "upstream", upstream)
    def send():
        return gate.patch(1, "update", False, None, {}, b"{}")

    if isinstance(failure, Exception):
        with pytest.raises(TimeoutError):
            send()
    else:
        assert send().status_code == 500
    assert send().status_code == 503 and len(attempts) == 1
