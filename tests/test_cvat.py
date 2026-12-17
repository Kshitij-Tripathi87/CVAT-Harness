from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import Mock

from harness.cvat_read import ImageTask, Target
from spikes.roundtrip import roundtrip

SCOPE = Target(project_id=7, task_id=4)
SHAPE = {"type": "mask", "points": [0, 1, 1, 1, 1, 1], "source": "auto",
         "frame": 0, "label_id": 99}


class ReadAdapter(TestCase):
    def setUp(self):
        self.client = Mock()
        self.task = self.client.tasks.retrieve.return_value
        self.task.id, self.task.project_id, self.task.organization = 4, 7, None
        self.task.mode, self.task.size = "annotation", 1
        self.task.get_meta.return_value = Obj(start_frame=0, stop_frame=0, frame_filter="",
                                              size=1, frames=[Obj(width=2, height=2)], deleted_frames=[])
        self.task.get_labels.return_value = [Obj(id=99, name="washer")]
        self.data = dict(tags=[], tracks=[], shapes=[dict(SHAPE, id=9)])
        self.task.get_annotations.return_value.to_dict.return_value = self.data

    def test_scoped_read(self):
        report = ImageTask(self.client, SCOPE).inventory()
        self.assertEqual(report["shapes"], 1)
        self.assertFalse(report["writable"])
        self.task.update_annotations.assert_not_called()

    def test_cross_scope(self):
        for scope in (Target(task_id=4, project_id=8), Target(task_id=4, project_id=7, organization_id=1)):
            with self.assertRaises(ValueError):
                ImageTask(self.client, scope)
        self.task.get_annotations.assert_not_called()

    def test_offset(self):
        self.task.get_meta.return_value.start_frame = 1
        with self.assertRaises(ValueError):
            ImageTask(self.client, SCOPE)

    def test_malformed_or_unsupported(self):
        reader = ImageTask(self.client, SCOPE)
        for change in ({"id": -1}, {"frame": 1}, {"label_id": 8}, {"type": "ellipse"},
                       {"points": [0, 100, 1, 1, 1, 1]}, {"rotation": 90}):
            self.data["shapes"] = [dict(SHAPE, id=5) | change]
            with self.assertRaises(ValueError):
                reader.inventory()
        self.data["tracks"] = [{"id": 1}]
        self.data["shapes"] = []
        with self.assertRaises(ValueError):
            reader.inventory()


class Mutation(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "ledger.sqlite3"
        self.current = dict(tracks=[], tags=[], shapes=[])
        self.created = 0
        self.deleted = []

    def read(self):
        return deepcopy(self.current)

    def create(self, candidates):
        self.created += 1
        self.current["shapes"] = [dict(candidates[0], id=121)]
        return deepcopy(self.current["shapes"])

    def remove(self, shapes):
        self.deleted.extend(row["id"] for row in shapes)
        self.current["shapes"] = []

    def execute(self, read=None, create=None, remove=None):
        return roundtrip(self.path, SCOPE, [SHAPE], read or self.read, create or self.create,
                         remove or self.remove)

    def states(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [row[0] for row in db.execute("SELECT state FROM events ORDER BY seq")]

    def test_verified_rollback(self):
        self.assertTrue(self.execute()["rollback_verified"])
        self.assertEqual(self.states(), ["create_intent", "verified", "rollback_intent", "rolled_back"])
        self.assertEqual(self.deleted, [121])

    def test_protect_existing(self):
        self.current["tags"] = [{"id": 99}]
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.created, 0)

    def test_lost_create_response(self):
        def lost(shapes):
            self.create(shapes)
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            self.execute(create=lost)
        self.assertEqual(self.states(), ["create_intent", "quarantined"])
        with self.assertRaises(FileExistsError):
            self.execute()
        self.assertEqual(self.created, 1)
        self.assertFalse(self.deleted)

    def test_intervening_edit(self):
        def edited():
            report = self.read()
            if self.current["shapes"]:
                self.current["shapes"][0]["attributes"] = [{"spec_id": 1, "value": "edited"}]
            return report
        with self.assertRaises(ValueError):
            self.execute(read=edited)
        self.assertFalse(self.deleted)
        self.assertEqual(self.states()[-1], "quarantined")

    def test_changed_readback(self):
        def wrong(shapes):
            returned = self.create(shapes)
            self.current["shapes"][0]["frame"] = 1
            return returned
        with self.assertRaises(ValueError):
            self.execute(create=wrong)
        self.assertFalse(self.deleted)

    def test_failed_rollback(self):
        with self.assertRaises(ValueError):
            self.execute(remove=lambda _: None)
        self.assertEqual(self.states()[-2:], ["rollback_intent", "quarantined"])
