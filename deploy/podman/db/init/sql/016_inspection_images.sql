-- Review requests exist before inference_requests, so request_id has no FK.
CREATE TABLE inspection_images (
    request_id uuid PRIMARY KEY,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    retraining_target boolean NOT NULL DEFAULT false,
    deleted_at timestamptz,
    CHECK (deleted_at IS NULL OR NOT retraining_target)
);
REVOKE ALL ON inspection_images FROM PUBLIC;
