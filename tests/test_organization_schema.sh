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
  --label zerodefect.test=a07-organization \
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
for n in 001 002 004 005 006 007 008 009 010; do
  apply_as_owner deploy/podman/db/init/sql/${n}_*.sql
done
psql_test < deploy/podman/db/init/sql/003_grafana_reader.sql
psql_test <<'SQL'
SET ROLE mlflow;
INSERT INTO users (email,password_hash,role) VALUES
 ('old-admin@example.invalid','fixture-only','admin'),
 ('old-worker@example.invalid','fixture-only','worker');
INSERT INTO inference_requests (id,user_id,filename,model_choice,prediction)
 SELECT '00000000-0000-4000-8000-000000000001',id,'legacy.png','champion','normal'
 FROM users WHERE role='worker';
INSERT INTO inspection_jobs (job_id,user_id,filename,content_sha256,model_choice)
 SELECT '00000000-0000-4000-8000-000000000002',id,'legacy.png',repeat('a',64),'champion'
 FROM users WHERE role='worker';
SQL
apply_as_owner deploy/podman/db/init/sql/011_organization_foundation.sql
psql_test <<'SQL'
SET ROLE mlflow;
DO $$
DECLARE
 a bigint; b bigint; ua bigint; ub bigint; ta bigint; tb bigint; la bigint; lb bigint;
BEGIN
 SELECT id INTO STRICT ua FROM users WHERE role='admin';
 SELECT id INTO STRICT ub FROM users WHERE role='worker';
 IF (SELECT count(*) FROM users) <> 2 OR
    NOT EXISTS (SELECT 1 FROM inference_requests WHERE user_id=ub AND filename='legacy.png') OR
    NOT EXISTS (SELECT 1 FROM inspection_jobs WHERE user_id=ub AND filename='legacy.png' AND execution_mode='sync') OR
    EXISTS (SELECT 1 FROM platform_admins) OR EXISTS (SELECT 1 FROM organization_memberships) THEN
    RAISE EXCEPTION 'Legacy preservation or no-auto-elevation failed';
 END IF;
 RAISE NOTICE 'Legacy preservation / no automatic promotion: PASS';
 INSERT INTO organizations(code,name) VALUES ('a','Tenant A') RETURNING id INTO a;
 INSERT INTO organizations(code,name) VALUES ('b','Tenant B') RETURNING id INTO b;
 INSERT INTO organization_memberships(organization_id,user_id,role) VALUES (a,ua,'MANAGER'),(b,ub,'USER');
 INSERT INTO teams(organization_id,code,name) VALUES (a,'quality','Quality A') RETURNING id INTO ta;
 INSERT INTO teams(organization_id,code,name) VALUES (b,'quality','Quality B') RETURNING id INTO tb;
 INSERT INTO production_lines(organization_id,code,name) VALUES (a,'line1','Line A') RETURNING id INTO la;
 INSERT INTO production_lines(organization_id,code,name) VALUES (b,'line1','Line B') RETURNING id INTO lb;
 INSERT INTO team_memberships(organization_id,team_id,user_id) VALUES (a,ta,ua),(b,tb,ub);
 INSERT INTO line_memberships(organization_id,line_id,user_id) VALUES (a,la,ua),(b,lb,ub);
 RAISE NOTICE 'Valid memberships / scoped codes: PASS';
 BEGIN
   INSERT INTO team_memberships(organization_id,team_id,user_id) VALUES (a,tb,ua);
   RAISE EXCEPTION 'Cross-tenant team allowed';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 BEGIN
   INSERT INTO line_memberships(organization_id,line_id,user_id) VALUES (a,lb,ua);
   RAISE EXCEPTION 'Cross-tenant line allowed';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 BEGIN
   INSERT INTO team_memberships(organization_id,team_id,user_id) VALUES (a,ta,ub);
   RAISE EXCEPTION 'Non-member allowed';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 BEGIN
   INSERT INTO line_memberships(organization_id,line_id,user_id) VALUES (a,la,ub);
   RAISE EXCEPTION 'Non-member allowed';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 RAISE NOTICE 'Cross-tenant links / missing membership rejected: PASS';
 BEGIN
   INSERT INTO organization_memberships(organization_id,user_id,role) VALUES (a,ub,'SUPER_ADMIN');
   RAISE EXCEPTION 'Invalid tenant role allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN
   INSERT INTO teams(organization_id,code,name) VALUES (a,'quality','Duplicate');
   RAISE EXCEPTION 'Duplicate scoped code allowed';
 EXCEPTION WHEN unique_violation THEN NULL; END;
 RAISE NOTICE 'Role / scoped uniqueness constraints: PASS';
 INSERT INTO organization_memberships(organization_id,user_id,role) VALUES (a,ub,'USER');
 INSERT INTO line_memberships(organization_id,line_id,user_id) VALUES (a,la,ub);
 RAISE NOTICE 'Explicit multi-organization membership: PASS';
 IF has_table_privilege('grafana_reader','organizations','SELECT') OR
    has_table_privilege('grafana_reader','organization_memberships','SELECT') OR
    has_table_privilege('grafana_reader','platform_admins','SELECT') OR
    has_table_privilege('grafana_reader','teams','SELECT') OR
    has_table_privilege('grafana_reader','production_lines','SELECT') OR
    has_table_privilege('grafana_reader','team_memberships','SELECT') OR
    has_table_privilege('grafana_reader','line_memberships','SELECT') THEN
   RAISE EXCEPTION 'Unexpected Grafana grant';
 END IF;
 RAISE NOTICE 'No new Grafana table grants: PASS';
END $$;
SQL
printf '%s\n' 'A-07-02 ORGANIZATION SCHEMA: PASS'
