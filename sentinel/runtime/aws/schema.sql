-- PostgreSQL schema for the CVAT-Harness durable worker stage ledger.
-- Apply through the deployment migration job, not automatically at API startup.

CREATE TABLE IF NOT EXISTS harness_stage_jobs (
    job_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    input_digest VARCHAR(64) NOT NULL,
    organization_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    required_capabilities JSONB NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK (
        state IN ('queued','running','retry_wait','succeeded','failed','cancelled','quarantined')
    ),
    available_at DOUBLE PRECISION NOT NULL,
    lease_owner TEXT,
    lease_expires_at DOUBLE PRECISION,
    fencing_token BIGINT NOT NULL DEFAULT 0,
    output_json JSONB,
    output_sha256 VARCHAR(64),
    error_code TEXT,
    error_message TEXT,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_harness_stage_claim
    ON harness_stage_jobs(state, available_at, priority DESC, created_at ASC);

CREATE INDEX IF NOT EXISTS ix_harness_stage_run
    ON harness_stage_jobs(organization_id, project_id, run_id, stage, state);

CREATE TABLE IF NOT EXISTS harness_stage_events (
    event_id BIGSERIAL PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES harness_stage_jobs(job_id),
    event_type TEXT NOT NULL,
    fencing_token BIGINT NOT NULL,
    worker_id TEXT,
    detail_json JSONB NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_harness_stage_events_job
    ON harness_stage_events(job_id, event_id);

CREATE TABLE IF NOT EXISTS harness_outbox (
    outbox_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES harness_stage_jobs(job_id),
    queue_name TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    available_at DOUBLE PRECISION NOT NULL,
    published_at DOUBLE PRECISION,
    publish_attempts INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT
);

CREATE INDEX IF NOT EXISTS ix_harness_outbox_pending
    ON harness_outbox(queue_name, available_at, created_at)
    WHERE published_at IS NULL;
