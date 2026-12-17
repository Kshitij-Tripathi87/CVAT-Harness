"""One transaction per request. The application role cannot update or delete."""
import os
from contextlib import contextmanager


class Conflict(Exception):
    pass


class Unavailable(Exception):
    pass


@contextmanager
def connection():
    import psycopg
    try:
        with psycopg.connect(
            host=os.getenv("PGHOST", "postgres"), dbname="harness", user="planner",
            password=os.environ["PLANNER_PASSWORD"], connect_timeout=3,
            options="-c statement_timeout=5000",
        ) as db:
            yield db
    except (psycopg.Error, KeyError) as exc:
        raise Unavailable from exc


class Store:
    def ready(self):
        with connection() as db:
            return db.execute(
                "SELECT EXISTS (SELECT FROM pg_extension WHERE extname='vector') "
                "AND to_regclass('public.plans') IS NOT NULL"
            ).fetchone()[0]

    def create(self, key, manifest):
        from psycopg.types.json import Jsonb
        org, project = manifest["inputs"]["scope"]
        with connection() as db:
            row = db.execute(
                "INSERT INTO plans (org, project, request_key, id, manifest) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (org,project,request_key) "
                "DO NOTHING RETURNING manifest",
                (org, project, key, manifest["id"], Jsonb(manifest)),
            ).fetchone()
            if row is None:
                # A separate READ COMMITTED statement sees the concurrent winner.
                row = db.execute(
                    "SELECT manifest FROM plans WHERE org=%s AND project=%s AND request_key=%s",
                    (org, project, key),
                ).fetchone()
                if row is None:
                    raise Unavailable
                if row[0]["input_sha256"] != manifest["input_sha256"]:
                    raise Conflict
            return row[0]

    def get(self, profile, run_id):
        with connection() as db:
            row = db.execute(
                "SELECT manifest FROM plans WHERE org=%s AND project=%s AND id=%s",
                (profile.organization, profile.project, run_id),
            ).fetchone()
            return row[0] if row else None
