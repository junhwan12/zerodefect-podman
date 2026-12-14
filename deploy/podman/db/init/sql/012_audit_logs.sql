-- Audit records for successful account/organization management mutations.
-- Write in the same transaction as the mutation. No arbitrary request bodies.
BEGIN;
CREATE TABLE audit_logs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_user_id bigint NOT NULL REFERENCES users(id),
    organization_id bigint REFERENCES organizations(id),
    action text NOT NULL CHECK (action ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$' AND length(action) <= 80),
    target_type text NOT NULL CHECK (target_type ~ '^[a-z][a-z0-9_]*$' AND length(target_type) <= 40),
    target_id text NOT NULL CHECK (target_id ~ '^[0-9]+$|^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' AND length(target_id) <= 36),
    request_id uuid,
    old_role text CHECK (old_role IN ('USER','MANAGER','SUPER_ADMIN','admin','worker')),
    new_role text CHECK (new_role IN ('USER','MANAGER','SUPER_ADMIN','admin','worker')),
    old_active boolean,
    new_active boolean
);
COMMENT ON COLUMN audit_logs.organization_id IS 'NULL for platform-wide events only; API must set scope from trusted data.';
CREATE INDEX audit_logs_org_created_idx ON audit_logs (organization_id, created_at DESC, id DESC);
CREATE INDEX audit_logs_actor_created_idx ON audit_logs (actor_user_id, created_at DESC, id DESC);
CREATE INDEX audit_logs_target_idx ON audit_logs (target_type, target_id, id DESC);
-- Protect against accidental or ordinary DML mutation; owners can alter/drop triggers.
CREATE FUNCTION reject_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only' USING ERRCODE = '55000';
END;
$$;
CREATE TRIGGER audit_logs_no_update_delete BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation();
CREATE TRIGGER audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation();
REVOKE ALL ON audit_logs FROM PUBLIC;
GRANT SELECT, INSERT ON audit_logs TO mlflow;
COMMIT;
