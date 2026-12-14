-- Apply explicitly to the EXISTING database before deploying the new API.
-- The init directory is not rerun automatically on an existing PostgreSQL PVC.
BEGIN;
CREATE TABLE inspection_jobs (
    job_id uuid PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES users(id),
    filename text NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    model_choice text NOT NULL CHECK (model_choice = 'champion'),
    response jsonb CHECK (response IS NULL OR jsonb_typeof(response) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    CHECK ((response IS NULL) = (completed_at IS NULL))
);
CREATE INDEX inspection_jobs_created_at_idx ON inspection_jobs (created_at);
COMMIT;
