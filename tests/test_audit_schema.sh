#!/usr/bin/env bash
# Isolated PostgreSQL upgrade test; never connects to the running DEV DB.
set -euo pipefail
cd "$(dirname "$0")/.."
pg=""
cleanup() {
  rc=$?
  trap - EXIT
  if [ -n "$pg" ]; then
    if [ "$rc" -ne 0 ]; then podman logs --tail 20 "$pg" >&2 || true; fi
    podman rm -f "$pg" || { echo 'Test container cleanup failed' >&2; rc=1; }
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
podman image exists postgres:16
pg=$(podman run -d --pull=never --network none \
  --label zerodefect.test=a07-audit \
  --tmpfs /var/lib/postgresql/data:rw,size=256m \
  -e POSTGRES_PASSWORD=a07-isolated-test postgres:16)
for i in $(seq 1 60); do
  if podman exec "$pg" pg_isready -h 127.0.0.1 >/dev/null 2>&1; then break; fi
  sleep 1
done
podman exec "$pg" pg_isready -h 127.0.0.1
podman exec "$pg" psql -X -U postgres -v ON_ERROR_STOP=1 -c 'CREATE ROLE mlflow LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;'
podman exec "$pg" createdb -U postgres -O mlflow inference
psql_test() { podman exec -i "$pg" psql -X -U postgres -d inference -v ON_ERROR_STOP=1 "$@"; }
apply_as_owner() { { printf 'SET ROLE mlflow;\n'; cat "$1"; } | psql_test; }
for n in 001 002 004 005 006 007 008 009 010 011; do
  apply_as_owner deploy/podman/db/init/sql/${n}_*.sql
done
psql_test < deploy/podman/db/init/sql/003_grafana_reader.sql
apply_as_owner deploy/podman/db/init/sql/012_audit_logs.sql
psql_test <<'SQL'
SET ROLE mlflow;
DO $$
DECLARE a bigint; u bigint; v bigint; event_id bigint;
BEGIN
 INSERT INTO users(email,password_hash,role) VALUES ('actor@example.invalid','fixture-only','admin') RETURNING id INTO u;
 INSERT INTO users(email,password_hash,role) VALUES ('target@example.invalid','fixture-only','worker') RETURNING id INTO v;
 INSERT INTO organizations(code,name) VALUES ('a','Tenant A') RETURNING id INTO a;
 INSERT INTO organization_memberships(organization_id,user_id,role) VALUES(a,v,'USER');
 UPDATE organization_memberships SET role='MANAGER' WHERE organization_id=a AND user_id=v;
 INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id,old_role,new_role)
 VALUES(u,a,'membership.role_change','user',v::text,'USER','MANAGER') RETURNING id INTO event_id;
 IF NOT EXISTS (SELECT 1 FROM audit_logs WHERE id=event_id AND organization_id=a AND old_role='USER' AND new_role='MANAGER') THEN
   RAISE EXCEPTION 'Missing audit event';
 END IF;
 RAISE NOTICE 'Scoped audit insertion: PASS';
 BEGIN
   UPDATE organization_memberships SET role='USER' WHERE organization_id=a AND user_id=v;
   INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id,old_role,new_role)
   VALUES(u,a,'membership.role_change','user',v::text,'MANAGER','USER');
   RAISE EXCEPTION USING ERRCODE='P1234', MESSAGE='simulated rollback';
 EXCEPTION WHEN SQLSTATE 'P1234' THEN NULL; END;
 IF (SELECT count(*) FROM audit_logs) <> 1 OR
    (SELECT role FROM organization_memberships WHERE organization_id=a AND user_id=v) <> 'MANAGER' THEN
   RAISE EXCEPTION 'Atomic rollback failed';
 END IF;
 RAISE NOTICE 'Mutation and audit rollback together: PASS';
 BEGIN
   UPDATE audit_logs SET new_role='USER' WHERE id=event_id;
   RAISE EXCEPTION 'Audit update allowed';
 EXCEPTION WHEN SQLSTATE '55000' THEN NULL; END;
 BEGIN
   DELETE FROM audit_logs WHERE id=event_id;
   RAISE EXCEPTION 'Audit delete allowed';
 EXCEPTION WHEN SQLSTATE '55000' THEN NULL; END;
 BEGIN
   TRUNCATE audit_logs;
   RAISE EXCEPTION 'Audit truncate allowed';
 EXCEPTION WHEN SQLSTATE '55000' THEN NULL; END;
 RAISE NOTICE 'Ordinary audit UPDATE/DELETE/TRUNCATE blocked: PASS';
 BEGIN
   INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id)
   VALUES(-1,a,'membership.role_change','user',v::text);
   RAISE EXCEPTION 'Missing actor accepted';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 BEGIN
   INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id,new_role)
   VALUES(u,a,'membership.role_change','user',v::text,'UNKNOWN');
   RAISE EXCEPTION 'Invalid role accepted';
 EXCEPTION WHEN check_violation THEN NULL; END;
 IF has_table_privilege('grafana_reader','audit_logs','SELECT') THEN
   RAISE EXCEPTION 'Grafana audit access granted';
 END IF;
 RAISE NOTICE 'Audit constraints / no Grafana grant: PASS';
END $$;
SQL
printf '%s\n' 'A-07-04-01 AUDIT SCHEMA: PASS'
