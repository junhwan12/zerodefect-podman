BEGIN;

ALTER TABLE inspection_jobs
    ADD COLUMN execution_mode text NOT NULL DEFAULT 'sync',
    ADD COLUMN status text,
    ADD COLUMN image_path text,
    ADD COLUMN attempt_count integer NOT NULL DEFAULT 0,
    ADD COLUMN max_attempts integer NOT NULL DEFAULT 3,
    ADD COLUMN started_at timestamptz,
    ADD COLUMN next_retry_at timestamptz,
    ADD COLUMN last_error text,
    ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN lease_until timestamptz,
    ADD COLUMN claim_token uuid;

ALTER TABLE inspection_jobs
    ADD CONSTRAINT inspection_jobs_mode_chk
        CHECK (execution_mode IN ('sync', 'async')),
    ADD CONSTRAINT inspection_jobs_status_chk
        CHECK (
            (execution_mode = 'sync' AND status IS NULL)
            OR
            (execution_mode = 'async' AND status IS NOT NULL
             AND status IN ('PENDING', 'QUEUED', 'RUNNING',
                            'COMPLETED', 'RETRY_WAIT', 'FAILED'))
        ),
    ADD CONSTRAINT inspection_jobs_attempt_chk
        CHECK (max_attempts >= 1 AND attempt_count BETWEEN 0 AND max_attempts),
    ADD CONSTRAINT inspection_jobs_image_chk
        CHECK (execution_mode = 'sync'
               OR (image_path IS NOT NULL AND btrim(image_path) <> '')),
    ADD CONSTRAINT inspection_jobs_result_chk
        CHECK (execution_mode = 'sync'
               OR ((status = 'COMPLETED') = (response IS NOT NULL)));

ALTER TABLE inspection_jobs
    ADD CONSTRAINT inspection_jobs_lease_chk
        CHECK (
            (COALESCE(status = 'RUNNING', false) = (lease_until IS NOT NULL))
            AND
            (COALESCE(status = 'RUNNING', false) = (claim_token IS NOT NULL))
        ),
    ADD CONSTRAINT inspection_jobs_retry_chk
        CHECK (
            COALESCE(status = 'RETRY_WAIT', false)
            = (next_retry_at IS NOT NULL)
        );

CREATE INDEX inspection_jobs_status_idx
    ON inspection_jobs (status, created_at)
    WHERE execution_mode = 'async';

CREATE INDEX inspection_jobs_lease_idx
    ON inspection_jobs (lease_until)
    WHERE status = 'RUNNING';

CREATE INDEX inspection_jobs_retry_idx
    ON inspection_jobs (next_retry_at)
    WHERE status = 'RETRY_WAIT';

COMMIT;
