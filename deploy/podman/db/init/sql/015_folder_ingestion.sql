BEGIN;
CREATE TABLE folder_sources (
 id uuid PRIMARY KEY, lot_id uuid NOT NULL REFERENCES production_lots(id),
 line_id bigint NOT NULL REFERENCES production_lines(id),
 user_id bigint NOT NULL REFERENCES users(id), enabled boolean NOT NULL DEFAULT true,
 created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(lot_id,user_id,line_id)
);
CREATE TABLE folder_jobs (
 id uuid PRIMARY KEY, source_id uuid NOT NULL REFERENCES folder_sources(id),
 filename text NOT NULL, content_sha256 text NOT NULL CHECK(length(content_sha256)=64),
 status text NOT NULL CHECK(status IN ('COMPLETED','REVIEW','FAILED')),
 attempts integer NOT NULL DEFAULT 1, error text, response jsonb,
 next_retry_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_id,filename,content_sha256)
);
CREATE INDEX ON folder_jobs(source_id,updated_at DESC);
REVOKE ALL ON folder_sources,folder_jobs FROM PUBLIC;
CREATE TABLE folder_ingestion_schema_version(version integer PRIMARY KEY CHECK(version=15));
INSERT INTO folder_ingestion_schema_version VALUES(15);
REVOKE ALL ON folder_ingestion_schema_version FROM PUBLIC;
COMMIT;
