#!/usr/bin/env bash
# Isolated PostgreSQL + actual API image; no live service or DB changes.
set -euo pipefail
cd "$(dirname "$0")/.."
image=${1:-localhost/ksdd2/api:a07-authz}
podman image exists "$image"
podman image exists postgres:16
pg=""
cleanup() {
  rc=$?
  trap - EXIT
  if [ -n "$pg" ]; then
    if [ "$rc" -ne 0 ]; then podman logs --tail 20 "$pg" >&2 || true; fi
    podman rm -f "$pg" || rc=1
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
pg=$(podman run -d --pull=never --network none \
  --label zerodefect.test=a07-authz \
  --tmpfs /var/lib/postgresql/data:rw,size=256m \
  -e POSTGRES_PASSWORD=a07-fixture-only postgres:16)
for i in $(seq 1 60); do
  if podman exec "$pg" pg_isready -h 127.0.0.1 >/dev/null 2>&1; then break; fi
  sleep 1
done
podman exec "$pg" pg_isready -h 127.0.0.1
podman exec "$pg" psql -X -U postgres -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE mlflow LOGIN PASSWORD 'a07-fixture-only' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;"
podman exec "$pg" createdb -U postgres -O mlflow inference
for n in 001 002 004 005 006 007 008 009 010 011; do
  { printf 'SET ROLE mlflow;\n'; cat deploy/podman/db/init/sql/${n}_*.sql; } | \
    podman exec -i "$pg" psql -X -U postgres -d inference -v ON_ERROR_STOP=1
done
podman run --rm -i --pull=never --network "container:$pg" \
  --label zerodefect.test=a07-authz \
  -e INFERENCE_DB_HOST=127.0.0.1 -e INFERENCE_DB_PORT=5432 \
  -e INFERENCE_DB_NAME=inference -e INFERENCE_DB_USER=mlflow \
  -e INFERENCE_DB_PASSWORD=a07-fixture-only \
  "$image" python - <<'PY'
from dataclasses import replace
from auth import hash_password, authenticate_user, create_session, get_session_user, revoke_session
from authorization import Resource, Scope, allows, load_scope
import db

with db.connect_db() as conn:
    def insert(query, params):
        return conn.execute(query, params).fetchone()[0]
    def change(query, params):
        conn.execute(query, params)
        conn.commit()
    def user(name, role):
        return insert('INSERT INTO users(email,password_hash,role) VALUES (%s,%s,%s) RETURNING id',
                      (name+'@example.invalid', pw_hash, role))
    def membership(org, uid, role):
        conn.execute('INSERT INTO organization_memberships(organization_id,user_id,role) VALUES (%s,%s,%s)', (org,uid,role))
    def assign(org, uid, team, line):
        conn.execute('INSERT INTO team_memberships(organization_id,team_id,user_id) VALUES (%s,%s,%s)', (org,team,uid))
        conn.execute('INSERT INTO line_memberships(organization_id,line_id,user_id) VALUES (%s,%s,%s)', (org,line,uid))
    password='isolated-test-password-only'
    pw_hash=hash_password(password)
    owner=user('owner','worker')
    manager=user('manager','worker')
    foreign=user('foreign','worker')
    legacy=user('legacy','admin')
    platform=user('platform','worker')
    a=insert('INSERT INTO organizations(code,name) VALUES (%s,%s) RETURNING id', ('a','Tenant A'))
    b=insert('INSERT INTO organizations(code,name) VALUES (%s,%s) RETURNING id', ('b','Tenant B'))
    team=insert('INSERT INTO teams(organization_id,code,name) VALUES (%s,%s,%s) RETURNING id', (a,'t','Team'))
    line=insert('INSERT INTO production_lines(organization_id,code,name) VALUES (%s,%s,%s) RETURNING id', (a,'l','Line'))
    for uid,role in ((owner,'USER'),(manager,'MANAGER')):
        membership(a,uid,role)
        assign(a,uid,team,line)
    membership(b,foreign,'MANAGER')
    conn.execute('INSERT INTO platform_admins(user_id) VALUES (%s)', (platform,))
    conn.commit()
    assert authenticate_user(conn,'owner@example.invalid',password)==owner
    assert authenticate_user(conn,'owner@example.invalid','wrong') is None
    token=create_session(conn, owner)
    assert get_session_user(conn,token)==(owner,'worker')
    revoke_session(conn,token)
    assert get_session_user(conn,token) is None
    print('Existing password/session/revoke: PASS')
    r=Resource(a,owner,team,line)
    s=load_scope(conn,manager,a)
    assert s==Scope(manager,a,'MANAGER',False,frozenset({team}),frozenset({line}))
    assert allows(s,'inspection.read',r)
    assert allows(load_scope(conn,owner,a),'chat.read',r)
    assert not allows(s,'chat.read',r)
    assert not allows(load_scope(conn,foreign,a),'chat.read',replace(r,visibility='ORGANIZATION'))
    assert not allows(load_scope(conn,foreign,b),'inspection.read',r)
    assert not allows(load_scope(conn,legacy,a),'platform.manage')
    assert not allows(load_scope(conn,legacy,a),'inspection.read',r)
    assert allows(load_scope(conn,platform,a),'platform.manage')
    assert not allows(load_scope(conn,platform,a),'chat.read',r)
    assert load_scope(conn,999999,a)==Scope(999999)
    print('Real scope / tenant boundary / legacy and platform separation: PASS')
    change('UPDATE line_memberships SET is_active=false WHERE organization_id=%s AND user_id=%s',(a,manager))
    assert line not in load_scope(conn,manager,a).line_ids
    assert not allows(load_scope(conn,manager,a),'inspection.read',r)
    change('UPDATE line_memberships SET is_active=true WHERE organization_id=%s AND user_id=%s',(a,manager))
    change('UPDATE production_lines SET is_active=false WHERE id=%s',(line,))
    assert line not in load_scope(conn,manager,a).line_ids
    change('UPDATE production_lines SET is_active=true WHERE id=%s',(line,))
    change('UPDATE team_memberships SET is_active=false WHERE organization_id=%s AND user_id=%s',(a,manager))
    assert team not in load_scope(conn,manager,a).team_ids
    assert not allows(load_scope(conn,manager,a),'inspection.read',r)
    change('UPDATE team_memberships SET is_active=true WHERE organization_id=%s AND user_id=%s',(a,manager))
    change('UPDATE teams SET is_active=false WHERE id=%s',(team,))
    assert team not in load_scope(conn,manager,a).team_ids
    change('UPDATE teams SET is_active=true WHERE id=%s',(team,))
    assert allows(load_scope(conn,manager,a),'inspection.read',r)
    print('Inactive assignments / teams / lines excluded: PASS')
    change('UPDATE organization_memberships SET is_active=false WHERE organization_id=%s AND user_id=%s',(a,manager))
    assert load_scope(conn,manager,a)==Scope(manager)
    change('UPDATE organization_memberships SET is_active=true WHERE organization_id=%s AND user_id=%s',(a,manager))
    change('UPDATE organizations SET is_active=false WHERE id=%s',(a,))
    assert load_scope(conn,manager,a)==Scope(manager)
    assert not allows(load_scope(conn,owner,a),'chat.read',r)
    change('UPDATE organizations SET is_active=true WHERE id=%s',(a,))
    change('UPDATE organization_memberships SET role=%s WHERE organization_id=%s AND user_id=%s',('USER',a,manager))
    assert not allows(load_scope(conn,manager,a),'inspection.read',r)
    change('UPDATE platform_admins SET is_active=false WHERE user_id=%s',(platform,))
    assert not allows(load_scope(conn,platform),'platform.manage')
    print('Organization/membership deactivation / role and platform revocation: PASS')
print('A-07-03 AUTHORIZATION DB INTEGRATION: PASS')
PY
