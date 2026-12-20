"""Two ordinary CVAT accounts, fresh job, sealed loopback ingress, actual HTTP writes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from threading import Event

from cvat_sdk import make_client
from cvat_sdk.api_client.exceptions import ApiException
from PIL import Image

from sentinel.bridge.adapters import CommunityAdapter, RevisionConflict
from sentinel.core.confirmation import Principal
from sentinel.core.ledger import Ledger
from sentinel.core.schemas import CvatTarget
from sentinel.core.writeback import MutationService

HOST = "http://127.0.0.1:8080"


@contextmanager
def shared_ingress(job_id, reviewer, editor):
    """Only the proxy publishes a port. Replace its ingress after provisioning, before the race."""
    def docker(*args):
        subprocess.run(["docker", *args], check=True, stdout=subprocess.DEVNULL, timeout=60)

    config = Path("deploy/nginx.conf")
    original = config.read_bytes()
    name = "harness-review-" + secrets.token_hex(5)
    docker("run", "-d", "--name", name, "--network", "cvat-harness_sandbox", "--read-only",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "-e", f"REVIEW_JOB_ID={job_id}", "-e", f"REVIEW_USER_ID={reviewer}", "-e", f"EDITOR_USER_ID={editor}",
           "cvat-harness:" + os.environ["VERSION"], "python", "-m", "uvicorn",
           "spikes.shared_job_gate:app", "--host", "0.0.0.0", "--port", "8914", "--no-access-log", "--workers", "1")
    try:
        # Restart closes any outstanding keep-alive connection to the provisioning ingress.
        config.write_text(f"""
server {{
 listen 8080;
 access_log off;
 client_max_body_size 1m;
 proxy_set_header Host $http_host;
 proxy_read_timeout 15s;
 location = /api/jobs/{job_id}/annotations {{
   proxy_pass http://{name}:8914/api/editor/jobs/{job_id}/annotations;
 }}
 location = /api/review/jobs/{job_id}/annotations {{
   proxy_pass http://{name}:8914;
 }}
 location / {{
   limit_except GET {{ deny all; }}
   proxy_pass http://cvat-server:8080;
 }}
}}
""")
        docker("compose", "restart", "local")
        yield
    finally:
        config.write_bytes(original)
        try:
            docker("compose", "restart", "local")
        finally:
            docker("rm", "-f", name)


def request(client, path, method="GET", *, action=None, body=None, revision=None):
    headers = {"Content-Type": "application/json"}
    if revision is not None:
        headers["X-Review-Revision"] = revision
    _, response = client.api_client.call_api(
        path, method, query_params=[("action", action)] if action else [], header_params=headers,
        body=body, auth_settings=["basicAuth", "csrfAuth", "csrfHeaderAuth", "sessionAuth", "tokenAuth"],
        _parse_response=False, _request_timeout=15)
    return json.loads(response.data or b"null")


def qualify(a, b, directory):
    reviewer = a.users.retrieve_current_user()
    editor = b.users.retrieve_current_user()
    assert reviewer.id != editor.id and not reviewer.is_superuser and not editor.is_superuser
    marker = "shared-review-" + secrets.token_hex(8)
    image = directory / "frame.png"
    Image.new("RGB", (32, 32), "white").save(image)
    project = a.projects.create({"name": marker, "labels": [{"name": "part"}]})
    task = a.tasks.create_from_data(spec={"name": marker, "project_id": project.id}, resources=[str(image)])
    job, = task.get_jobs()
    with make_client(HOST, credentials=("setup_ci", os.environ.pop("SETUP_CI_PASSWORD"))) as setup:
        setup.jobs.retrieve(job.id).update({"assignee": editor.id})
    assert a.jobs.retrieve(job.id).assignee.id == editor.id
    assert b.jobs.retrieve(job.id).task_id == task.id
    target = CvatTarget(edition="community", server_url=HOST, task_id=task.id, project_id=project.id)
    path = f"/api/jobs/{job.id}/annotations"
    conditional = f"/api/review/jobs/{job.id}/annotations"
    label = task.get_labels()[0].id
    entered, release = Event(), Event()
    statuses = []

    class SharedJob(CommunityAdapter):
        def preflight(self):
            return replace(super().preflight(), writable=True)

        def read_annotations(self):
            return request(a, path)

        def send(self, action, shapes, revision):
            try:
                return request(a, conditional, "PATCH", action=action, body={"shapes": shapes}, revision=revision)
            except ApiException as exc:
                if exc.status == 412:
                    statuses.append(412)
                    raise RevisionConflict("review revision changed at dispatch") from exc
                raise

        def write_shapes_if_revision(self, shapes, revision):
            return [s["id"] for s in self.send("create", shapes, revision)["shapes"]]

        def delete_shapes_if_revision(self, ids, revision):
            shapes = [s for s in self.read_annotations()["shapes"] if s["id"] in ids]
            entered.set()
            if not release.wait(15):
                raise TimeoutError("editor did not complete")
            self.send("delete", shapes, revision)

    def confirm(review):
        svc.confirm_verbal(review.review_id, review.confirmation_digest, "confirm " + review.challenge)
        svc.confirm_screen(review.review_id, review.confirmation_digest)
        return review.review_id

    def edit(shape, points):
        request(b, path, "PATCH", action="update", body={"shapes": [{**shape, "points": points}]})
        shape_after, = request(b, path)["shapes"]
        assert shape_after["id"] == shape["id"] and shape_after["points"] == points
        return shape_after

    with shared_ingress(job.id, reviewer.id, editor.id):
        # Fresh proxy process may need a moment before accepting TCP connections.
        import time
        for attempt in range(40):
            try:
                if request(a, path)["shapes"] == []:
                    break
            except Exception:
                if attempt == 39:
                    raise
            time.sleep(0.25)
        else:
            raise AssertionError("job did not start empty")
        # Verify the public task annotation route cannot bypass job serialization.
        try:
            request(a, f"/api/tasks/{task.id}/annotations", "PATCH", action="create", body={"shapes": []})
        except ApiException as exc:
            assert exc.status == 403
        else:
            raise AssertionError("unguarded task PATCH reachable")

        ledger = Ledger(directory / "shared.sqlite3")
        try:
            adapter = SharedJob(a, target)
            svc = MutationService(adapter, ledger, marker, principal=Principal(str(reviewer.id), marker))
            item = {"object_id": "owned", "frame_idx": 0, "label_id": label, "bbox_xyxy": [1, 1, 8, 8]}
            ledger.stage(marker, item)
            result = svc.commit(confirm(svc.prepare_create([item])))
            assert result.reconciled and result.written == 1, result.reason
            original, = request(b, path)["shapes"]

            # Ordinary stale approval caught by client preflight.
            second = {**item, "object_id": "pending"}
            ledger.stage(marker, second)
            stale = confirm(svc.prepare_create([second]))
            # An unrelated human addition would invalidate the approval too. Change the
            # owned geometry here to test exact readback on both accounts.
            edit(original, [2, 2, 10, 10])
            prior = request(b, path)
            result = svc.commit(stale)
            assert not result.reconciled and "stale revision" in result.reason, result.reason
            assert request(a, path) == prior and request(b, path) == prior
            # A fresh owned object for the late-edit undo race.
            fresh = {**item, "object_id": "race"}
            ledger.stage(marker, fresh)
            result = svc.commit(confirm(svc.prepare_create([fresh])))
            assert result.reconciled, result.reason
            shape, = [s for s in request(b, path)["shapes"] if s["id"] != original["id"]]
            approval = confirm(svc.prepare_undo(["race"]))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(svc.undo, approval)
                try:
                    assert entered.wait(15), "agent never reached dispatch after its durable claim"
                    request(b, path, "PATCH", action="update", body={"shapes": [{**shape, "points": [3, 3, 14, 14]}]})
                    committed = request(b, path)
                    edited, = [s for s in committed["shapes"] if s["id"] == shape["id"]]
                    assert edited["points"] == [3, 3, 14, 14]
                finally:
                    release.set()
                undo = pending.result(timeout=20)
            assert statuses == [412] and undo.unresolved and not undo.deleted, undo
            assert request(a, path) == committed == request(b, path)
            assert svc.journal.inspect(svc.scope, marker, svc.principal, approval)["state"] == "conflict"
            print(json.dumps({"job": job.id, "accounts": [reviewer.id, editor.id], "shape_id": shape["id"],
                              "stale_create_refused": True, "late_undo_http": 412, "human_edit_preserved": True,
                              "both_readbacks_equal": True, "task_write_bypass_denied": True}), flush=True)
        finally:
            ledger.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory, make_client(
        HOST, credentials=("review_ci", os.environ["REVIEW_CI_PASSWORD"])
    ) as a, make_client(HOST, credentials=("editor_ci", os.environ["EDITOR_CI_PASSWORD"])) as b:
        qualify(a, b, Path(directory))
