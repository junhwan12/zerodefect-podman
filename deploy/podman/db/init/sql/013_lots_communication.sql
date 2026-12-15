-- Lot과 현장 소통. inference DB의 001~012 적용 후 소유 역할(현재 mlflow)로 실행.
BEGIN;
CREATE TABLE production_lots (
    id uuid PRIMARY KEY,
    code text NOT NULL UNIQUE CHECK (length(btrim(code)) BETWEEN 1 AND 80),
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 160),
    target_count integer NOT NULL CHECK (target_count BETWEEN 1 AND 100000000),
    owner_id bigint NOT NULL REFERENCES users(id),
    state text NOT NULL DEFAULT 'OPEN' CHECK (state IN ('OPEN','CLOSED')),
    shipment text NOT NULL DEFAULT 'PENDING' CHECK (shipment IN ('PENDING','HOLD','REJECTED','RELEASED')),
    revision bigint NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE lot_memberships (
    lot_id uuid NOT NULL REFERENCES production_lots(id),
    user_id bigint NOT NULL REFERENCES users(id),
    role text NOT NULL CHECK (role IN ('MANAGER','OPERATOR')),
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (lot_id,user_id)
);
CREATE INDEX lot_memberships_user_idx ON lot_memberships(user_id,lot_id) WHERE active;
ALTER TABLE inference_requests ADD COLUMN lot_id uuid REFERENCES production_lots(id);
ALTER TABLE inference_review_queue ADD COLUMN lot_id uuid REFERENCES production_lots(id);
CREATE INDEX inference_requests_lot_idx ON inference_requests(lot_id,created_at DESC);
CREATE INDEX inference_review_queue_lot_idx ON inference_review_queue(lot_id,created_at DESC);
CREATE TABLE lot_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lot_id uuid NOT NULL REFERENCES production_lots(id),
    actor_id bigint NOT NULL REFERENCES users(id),
    action text NOT NULL CHECK (action IN ('CREATE','MEMBER','STATE','SHIPMENT')),
    reason text NOT NULL DEFAULT '' CHECK(length(reason)<=1000),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(detail)='object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX lot_events_lot_idx ON lot_events(lot_id,id DESC);
CREATE TRIGGER lot_events_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON lot_events
    FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation();
CREATE TABLE field_threads (
    id uuid PRIMARY KEY,
    lot_id uuid NOT NULL REFERENCES production_lots(id),
    author_id bigint NOT NULL REFERENCES users(id),
    category text NOT NULL CHECK(category IN ('NOTE','HANDOVER','REVIEW')),
    title text NOT NULL CHECK(length(btrim(title)) BETWEEN 1 AND 160),
    request_id uuid,
    resolved boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX field_threads_lot_idx ON field_threads(lot_id,updated_at DESC,id);
CREATE TABLE field_messages (
    id uuid PRIMARY KEY,
    thread_id uuid NOT NULL REFERENCES field_threads(id),
    author_id bigint NOT NULL REFERENCES users(id),
    body text NOT NULL CHECK(length(btrim(body)) BETWEEN 1 AND 4000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX field_messages_thread_idx ON field_messages(thread_id,created_at,id);
REVOKE ALL ON production_lots,lot_memberships,lot_events,field_threads,field_messages FROM PUBLIC;
CREATE TABLE lot_feature_schema_version (version integer PRIMARY KEY CHECK(version=13));
INSERT INTO lot_feature_schema_version(version) VALUES(13);
REVOKE ALL ON lot_feature_schema_version FROM PUBLIC;
COMMIT;
