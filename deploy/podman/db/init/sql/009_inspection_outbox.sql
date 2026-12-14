BEGIN;

CREATE TABLE inspection_outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id uuid NOT NULL REFERENCES inspection_jobs(job_id),
    attempt_no integer NOT NULL CHECK (attempt_no >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    available_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    publish_attempts integer NOT NULL DEFAULT 0
        CHECK (publish_attempts >= 0),
    last_error text,

    UNIQUE (job_id, attempt_no)
);

CREATE INDEX inspection_outbox_pending_idx
    ON inspection_outbox (available_at, id)
    WHERE published_at IS NULL;

COMMIT;
