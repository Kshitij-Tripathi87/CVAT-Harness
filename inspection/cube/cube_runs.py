"""Durable execution of the read-only, 16-frame printed-cube inspection."""

import json
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager


class CubeRuns:
    def __init__(self, database, workers):
        self.database = database
        self.workers = workers
        self.quit = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS cube_submissions (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, spec TEXT NOT NULL,
                state TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
                results TEXT NOT NULL DEFAULT '[]', UNIQUE(owner,spec))""")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def submit(self, owner, worker, seed):
        spec = json.dumps(dict(job=worker.job.key, seed=seed, source=worker.scope,
                               command=worker.job.command, start=0, end=16,
                               model="cube-template-v1"), sort_keys=True)
        with self.connection() as db:
            cur = db.execute("INSERT OR IGNORE INTO cube_submissions(id,owner,spec,state) VALUES(?,?,?,'running')",
                             (uuid.uuid4().hex, owner, spec))
            row = db.execute("SELECT id FROM cube_submissions WHERE owner=? AND spec=?", (owner, spec)).fetchone()
            created = cur.rowcount == 1
        self.wake.set()
        return row["id"], created

    def status(self, owner, run_id):
        with self.connection() as db:
            row = db.execute("SELECT state,results,spec FROM cube_submissions WHERE owner=? AND id=?",
                             (owner, run_id)).fetchone()
        if row is None:
            raise KeyError(run_id)
        results = json.loads(row["results"])
        return dict(run_id=run_id, status=row["state"], processed=len(results), total=16,
                    results=results, spec=json.loads(row["spec"]),
                    review=sum(r["box"] is None for r in results))

    def control(self, owner, run_id, action):
        if action == "cancel":
            with self.connection() as db:
                db.execute("""UPDATE cube_submissions SET state='cancelled',generation=generation+1
                              WHERE owner=? AND id=? AND state IN ('paused','running')""", (owner, run_id))
            return self.status(owner, run_id)
        before, after = ("paused", "running") if action == "resume" else ("running", "paused")
        with self.connection() as db:
            db.execute("""UPDATE cube_submissions SET state=?, generation=generation+1
                          WHERE owner=? AND id=? AND state=?""", (after, owner, run_id, before))
        self.wake.set()
        return self.status(owner, run_id)

    def start(self):
        self.thread = threading.Thread(target=self.work, daemon=True)
        self.thread.start()

    def stop(self):
        self.quit.set()
        self.wake.set()
        self.thread.join()

    def work(self):
        while not self.quit.is_set():
            self.wake.clear()
            with self.connection() as db:
                rows = db.execute("SELECT * FROM cube_submissions WHERE state='running' ORDER BY rowid").fetchall()
            if not rows:
                self.wake.wait(1)
            for row in rows:
                if self.quit.is_set():
                    return
                self.advance(row)

    def advance(self, row):
        spec = json.loads(row["spec"])
        results = json.loads(row["results"])
        try:
            worker = self.workers[spec["job"]]
            if spec["source"] != worker.scope:
                raise ValueError("source changed")
            result = worker.run_frame(len(results), spec["seed"])
            results.append(result)
            state = "prepared" if len(results) == spec["end"] else "running"
        except Exception:
            # Persist a terminal outcome so one failed run cannot stop the queue.
            state = "failed"
        with self.connection() as db:
            # A pause, restart or second worker invalidates the stale calculation.
            db.execute("""UPDATE cube_submissions SET results=?,state=?,generation=generation+1
                          WHERE id=? AND generation=? AND state='running'""",
                       (json.dumps(results), state, row["id"], row["generation"]))
