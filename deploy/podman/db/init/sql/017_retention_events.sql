BEGIN;
CREATE TABLE IF NOT EXISTS image_retention_events (
    kind text NOT NULL CHECK (kind IN ('copy','input')),
    identity uuid NOT NULL,
    request_id uuid NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    bytes bigint NOT NULL CHECK (bytes > 0),
    expired_at timestamptz NOT NULL,
    removed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (kind,identity)
);
REVOKE ALL ON image_retention_events FROM PUBLIC;
COMMIT;
