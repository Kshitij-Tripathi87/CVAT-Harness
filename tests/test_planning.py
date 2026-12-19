import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from harness.api import app
from harness.contracts import Profile, Request
from harness.planning import load_profile, plan, windows
from harness.store import Conflict, Store, Unavailable

INPUT = json.loads(Path("tests/sequence.json").read_text())


class Planning(TestCase):
    def test_window_ownership(self):
        for window, overlap in [(128, 16), (200, 25), (8, 0)]:
            profile = load_profile().model_copy(update={"window": window, "overlap": overlap})
            for media in ("images", "sequence"):
                for count in (1, window, window + 1, 3000, 10_000, 100_000):
                    with self.subTest(window=window, media=media, count=count):
                        request = Request(**{**INPUT, "media": media, "frame_count": count})
                        previous = 0
                        for part in windows(profile, request):
                            self.assertEqual(previous, part["owned_start"])
                            context = overlap if previous and media == "sequence" else 0
                            self.assertEqual(previous - context, part["start"])
                            self.assertLess(previous, part["end"])
                            self.assertLessEqual(part["end"] - part["start"], window)
                            previous = part["end"]
                        self.assertEqual(previous, count)

    def test_unsafe_profiles(self):
        for change in ({"overlap": 64}, {"data_directory": "../data"}, {"models": {"a": "bad"}},
                       {"modalities": ["rgb", "rgb"]}, {"cloud": True}):
            with self.assertRaises(ValueError):
                Profile(**{**load_profile().model_dump(), **change})

    def test_reject_unconfigured_modality(self):
        with self.assertRaises(ValueError):
            plan(load_profile().model_copy(update={"modalities": ["thermal"]}), Request(**INPUT))

    def test_stable_plan_and_version_binding(self):
        profile, request = load_profile(), Request(**INPUT)
        one, two = plan(profile, request), plan(profile, request)
        self.assertNotEqual(one["id"], two["id"])
        self.assertEqual(one["input_sha256"], two["input_sha256"])
        self.assertEqual(one["window_count"], 27)
        for key in ("writeback", "source_verified", "automatic_acceptance", "inference_executed"):
            self.assertIs(one[key], False)
        for key in ("project", "organization", "ontology_revision", "memory_revision", "policy_revision"):
            other = plan(profile.model_copy(update={key: "changed"}), request)
            self.assertNotEqual(one["input_sha256"], other["input_sha256"])
        with patch.dict(os.environ, APP_VERSION="next"):
            self.assertNotEqual(one["input_sha256"], plan(profile, request)["input_sha256"])


class TestStore:
    def __init__(self):
        self.rows = {}

    def ready(self):
        return True

    def create(self, key, record):
        scope = tuple(record["inputs"]["scope"])
        saved = self.rows.setdefault((*scope, key), record)
        if saved["input_sha256"] != record["input_sha256"]:
            raise Conflict
        return saved

    def get(self, profile, run_id):
        return next((r for (org, project, _), r in self.rows.items()
                     if r["id"] == str(run_id) and org == profile.organization
                     and project == profile.project), None)


class API(TestCase):
    def setUp(self):
        self.store = TestStore()
        app.dependency_overrides[Store] = lambda: self.store
        self.addCleanup(app.dependency_overrides.clear)
        self.enterContext(patch.dict(os.environ, HARNESS_TOKENS="local:" + "a" * 40 + ",bob:" + "b" * 40))
        self.client = self.enterContext(TestClient(app))
        self.headers = {"Authorization": "Bearer " + "a" * 40, "Idempotency-Key": "unit"}

    def submit(self, **changes):
        return self.client.post("/v1/runs", json={**INPUT, **changes}, headers=self.headers)

    def test_authentication_required(self):
        self.assertEqual(self.client.post("/v1/runs", json=INPUT).status_code, 401)
        with patch.dict(os.environ, HARNESS_TOKENS=""):
            self.assertEqual(self.submit().status_code, 401)
        self.assertFalse(self.store.rows)

    def test_individual_identity_is_required(self):
        # bob is authenticated but not authorized for the local user's configured project.
        bob = {"Authorization": "Bearer " + "b" * 40, "Idempotency-Key": "unit"}
        self.assertEqual(self.client.post("/v1/runs", json=INPUT, headers=bob).status_code, 403)
        self.assertFalse(self.store.rows)
        record = self.submit().json()
        self.assertEqual(self.client.get("/v1/runs/" + record["id"], headers=bob).status_code, 403)
        # a malformed token list grants nothing
        with patch.dict(os.environ, HARNESS_TOKENS="local:short"):
            self.assertEqual(self.submit().status_code, 401)

    def test_fail_closed_and_redaction(self):
        for data in ({"frame_count": True}, {"frame_count": 100001}, {"frame_count": 0},
                     {"mode": "commit"}, {"source_sha256": "invalid"}, {"writeback": True},
                     {"project": "foreign"}, {"endpoint": "private-value"}):
            response = self.submit(**data)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("private-value", response.text)
        self.assertFalse(self.store.rows)

    def test_replay_and_conflict(self):
        record = self.submit().json()
        self.assertEqual(self.submit().json(), record)
        self.assertEqual(self.submit(mode="qa").status_code, 409)
        path = "/v1/runs/" + record["id"]
        self.assertEqual(self.client.get(path, headers=self.headers).json(), record)
        self.assertEqual(self.client.get(path).status_code, 401)
        other = load_profile().model_copy(update={"project": "foreign"})
        with patch("harness.api.load_profile", return_value=other):
            self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)

    def test_unavailable_database(self):
        with patch.object(self.store, "ready", side_effect=Unavailable):
            self.assertEqual(self.client.get("/v1/health").status_code, 503)

    def test_missing_key(self):
        del self.headers["Idempotency-Key"]
        self.assertEqual(self.submit().status_code, 422)
