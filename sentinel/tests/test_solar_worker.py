from io import BytesIO
import sqlite3
from types import SimpleNamespace
from zipfile import ZipFile

from PIL import Image
import pytest
from safetensors.torch import save_file

from sentinel.agent.solar_worker import LABELS, digest, features, run, Tagger, status


def test_partial_job_is_idempotent_and_scope_bound(tmp_path):
    archive = tmp_path / "sample.zip"
    image = Image.new("L", (24, 40))
    buf = BytesIO()
    image.save(buf, "JPEG")
    with ZipFile(archive, "w") as z:
        z.writestr("InfraredSolarModules/images/0.jpg", buf.getvalue())
        z.writestr("InfraredSolarModules/images/1.jpg", b"unreadable")
    checkpoint = tmp_path / "model.safetensors"
    save_file(Tagger(len(features(image)), len(LABELS)).state_dict(), str(checkpoint))
    args = SimpleNamespace(
        archive=archive,
        checkpoint=checkpoint,
        journal=tmp_path / "run.db",
        sha256=digest(checkpoint),
        limit=2,
    )
    run(args)
    run(args)
    with sqlite3.connect(args.journal) as db:
        assert status(db) == dict(
            state="partial", total=2, counts={"proposed": 1, "unreadable": 1}
        )
        assert (
            db.execute("SELECT suggestion FROM frames WHERE id=0").fetchone()[0]
            in LABELS
        )
        assert db.execute("SELECT suggestion FROM frames WHERE id=1").fetchone() == (
            None,
        )
    args.limit = 1
    with pytest.raises(ValueError, match="different dataset"):
        run(args)
