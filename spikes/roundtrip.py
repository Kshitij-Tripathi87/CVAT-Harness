"""Single-use receipts for the synthetic integration test only. No general writer API."""
from collections import Counter
from contextlib import closing
import json
import sqlite3

from harness.contracts import digest


def canonical(shape):
    if (shape["type"] != "mask" or shape.get("source") != "auto" or shape.get("attributes")
            or shape.get("outside") or shape.get("occluded") or shape.get("rotation")
            or shape.get("group") or shape.get("z_order") or shape.get("elements")):
        raise ValueError("unexpected annotation semantics")
    return (shape["label_id"], shape["frame"], tuple(shape["points"]))


def by_id(shapes):
    result = {s["id"]: canonical(s) for s in shapes}
    if (len(result) != len(shapes) or any(type(k) is not int or k <= 0 for k in result)):
        raise ValueError("missing or duplicate server IDs")
    return result


def require_empty(data):
    if any(data[key] for key in ("tags", "tracks", "shapes")):
        raise ValueError("sandbox task must be empty")


def roundtrip(path, target, candidates, read, create, remove):
    """No replay of a journal, even after a crash. Only delete verified server IDs."""
    if not candidates:
        raise ValueError("empty mutation")
    expected = Counter(map(canonical, candidates))
    if len(expected) != len(candidates):
        raise ValueError("duplicate proposal")
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY, state TEXT, evidence TEXT)")

        def mark(state, **evidence):
            with db:
                db.execute("INSERT INTO events(state, evidence) VALUES (?,?)",
                           (state, json.dumps(evidence, sort_keys=True)))

        before = read()
        require_empty(before)
        if digest(read()) != digest(before):
            raise ValueError("preflight conflict")
        mark("create_intent", target=target.model_dump(), before=digest(before),
             candidates=digest(candidates))
        try:
            receipt = by_id(create(candidates))
            if Counter(receipt.values()) != expected:
                raise ValueError("create response mismatch")
            after = read()
            if after["tags"] or after["tracks"] or by_id(after["shapes"]) != receipt:
                raise ValueError("readback mismatch")
            ids = sorted(receipt)
            mark("verified", ids=ids, after=digest(after))
            if digest(read()) != digest(after):
                raise ValueError("intervening edit")
            mark("rollback_intent", ids=ids)
            remove(after["shapes"])
            final = read()
            require_empty(final)
            mark("rolled_back", final=digest(final))
            return {"verified": len(ids), "rollback_verified": True, "after_sha256": digest(after)}
        except Exception:
            mark("quarantined")
            raise
