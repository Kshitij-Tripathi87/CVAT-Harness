\set ON_ERROR_STOP on
\getenv planner_password PLANNER_PASSWORD
CREATE EXTENSION IF NOT EXISTS vector;
CREATE ROLE planner LOGIN PASSWORD :'planner_password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE TABLE plans (
    org text NOT NULL,
    project text NOT NULL,
    request_key text NOT NULL,
    id uuid UNIQUE NOT NULL,
    manifest jsonb NOT NULL,
    PRIMARY KEY (org, project, request_key),
    CHECK (manifest->>'status' = 'planned' AND manifest @> '{"writeback":false,"automatic_acceptance":false,"inference_executed":false}')
);
GRANT USAGE ON SCHEMA public TO planner;
GRANT SELECT, INSERT ON plans TO planner;
