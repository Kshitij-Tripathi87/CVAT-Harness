"""Resumable offline inspection worker for the public InfraredSolarModules archive."""

import argparse
from contextlib import closing
from hashlib import file_digest, sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile

from PIL import Image
import torch
from safetensors.torch import load_file

from spikes.solar_multiclass import Tagger, features


LABELS = (
    "Cell",
    "Cell-Multi",
    "Cracking",
    "Diode",
    "Diode-Multi",
    "Hot-Spot",
    "Hot-Spot-Multi",
    "No-Anomaly",
    "Offline-Module",
    "Shadowing",
    "Soiling",
    "Vegetation",
)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def status(db):
    total = db.execute("SELECT count(*) FROM frames").fetchone()[0]
    counts = dict(db.execute("SELECT state,count(*) FROM frames GROUP BY state"))
    state = (
        "scanning"
        if counts.get("pending")
        else "classifying"
        if counts.get("scanned")
        else "partial"
        if counts.get("unreadable")
        else "review_ready"
    )
    return dict(state=state, total=total, counts=counts)


def initialize(db, scope, names):
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS scope (id INTEGER PRIMARY KEY CHECK(id=1), spec TEXT)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS frames (id INTEGER PRIMARY KEY, name TEXT UNIQUE,
                   state TEXT NOT NULL, image_sha TEXT, suggestion TEXT, error TEXT)""")
        prior = db.execute("SELECT spec FROM scope WHERE id=1").fetchone()
        if prior is None:
            db.execute("INSERT INTO scope VALUES (1,?)", (scope,))
            db.executemany(
                "INSERT INTO frames(id,name,state) VALUES (?,?,'pending')",
                enumerate(names),
            )
        elif prior[0] != scope:
            raise ValueError(
                "This journal belongs to a different dataset, checkpoint or frame selection"
            )


def run(args):
    torch.set_num_threads(1)
    if args.limit < 1 or digest(args.checkpoint) != args.sha256:
        raise ValueError("Invalid frame limit or checkpoint digest")
    scope = json.dumps([1, digest(args.archive), args.sha256, args.limit, LABELS])
    model = Tagger(len(features(Image.new("L", (24, 40)))), len(LABELS))
    model.load_state_dict(load_file(str(args.checkpoint)))
    model.eval()
    with (
        ZipFile(args.archive) as source,
        closing(sqlite3.connect(args.journal, timeout=30)) as db,
    ):
        names = sorted(
            n
            for n in source.namelist()
            if n.startswith("InfraredSolarModules/images/")
            and n.lower().endswith(".jpg")
        )[: args.limit]
        if len(names) != args.limit:
            raise ValueError("Archive contains fewer images than requested")
        db.execute("PRAGMA journal_mode=WAL")
        initialize(db, scope, names)
        # Taking the write lock before selecting work makes the scan barrier and commits atomic.
        for stage in ("pending", "scanned"):
            while True:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute(
                        "SELECT id,name,image_sha FROM frames WHERE state=? ORDER BY id LIMIT 1",
                        (stage,),
                    ).fetchone()
                    if row is None:
                        break
                    index, name, expected = row
                    raw = source.read(name)
                    checksum = sha256(raw).hexdigest()
                    if expected and expected != checksum:
                        raise ValueError("Frame changed between passes")
                    try:
                        with Image.open(BytesIO(raw)) as image:
                            image.load()
                            vector = features(image) if stage == "scanned" else None
                    except (OSError, ValueError) as exc:
                        db.execute(
                            "UPDATE frames SET state='unreadable',error=? WHERE id=?",
                            (type(exc).__name__, index),
                        )
                        continue
                    if stage == "pending":
                        db.execute(
                            "UPDATE frames SET state='scanned',image_sha=? WHERE id=?",
                            (checksum, index),
                        )
                    else:
                        with torch.inference_mode():
                            label = LABELS[
                                int(model(torch.from_numpy(vector)[None]).argmax())
                            ]
                        db.execute(
                            "UPDATE frames SET state='proposed',suggestion=? WHERE id=?",
                            (label, index),
                        )
                if (index + 1) % 250 == 0:
                    print(json.dumps(status(db)), flush=True)
        print(json.dumps(status(db)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("run")
    for name in ("archive", "checkpoint", "journal"):
        start.add_argument(name, type=Path)
    start.add_argument("--sha256", required=True)
    start.add_argument("--limit", type=int, default=2400)
    commands.add_parser("status").add_argument("journal", type=Path)
    args = parser.parse_args()
    if args.action == "run":
        run(args)
    else:
        with closing(
            sqlite3.connect(args.journal.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            print(json.dumps(status(db)))
