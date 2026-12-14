#!/usr/bin/env bash
# Isolated PostgreSQL + actual API image; no live service or DB changes.
set -euo pipefail
cd "$(dirname "$0")/.."
image=${1:-localhost/ksdd2/api:a07-membership}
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
  --label zerodefect.test=a07-membership \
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
for n in 001 002 004 005 006 007 008 009 010 011 012; do
  { printf 'SET ROLE mlflow;\n'; cat deploy/podman/db/init/sql/${n}_*.sql; } | \
    podman exec -i "$pg" psql -X -U postgres -d inference -v ON_ERROR_STOP=1
done
podman run --rm -i --pull=never --network "container:$pg" \
  --label zerodefect.test=a07-membership \
  -e INFERENCE_DB_HOST=127.0.0.1 -e INFERENCE_DB_PORT=5432 \
  -e INFERENCE_DB_NAME=inference -e INFERENCE_DB_USER=mlflow \
  -e INFERENCE_DB_PASSWORD=a07-fixture-only \
  "$image" python - <<'PY'
import subprocess
import sys
import time
import requests
import db
from auth import create_session
from authorization import load_scope, allows

with db.connect_db() as conn:
    def user(name, role):
        return conn.execute('INSERT INTO users(email,password_hash,role) VALUES (%s,%s,%s) RETURNING id',
                            (name+'@example.invalid','fixture-only',role)).fetchone()[0]
    admin = user('platform','worker')
    legacy = user('legacy','admin')
    worker = user('worker','worker')
    conn.execute('INSERT INTO platform_admins(user_id) VALUES (%s)',(admin,))
    conn.commit()
    tokens = {uid:create_session(conn,uid) for uid in (admin,legacy,worker)}

server = subprocess.Popen([sys.executable,'-m','uvicorn','main:app','--lifespan','off',
                           '--host','127.0.0.1','--port','18000'])
base = 'http://127.0.0.1:18000'
def call(method, path, uid=None, **kwargs):
    return requests.request(method, base+path, timeout=10,
                            cookies={'defectcatch_session':tokens[uid]} if uid else {}, **kwargs)
def expect(method, path, code, uid=None, **kwargs):
    r=call(method,path,uid,**kwargs)
    assert r.status_code==code,(method,path,r.status_code,r.text[:500])
    return r
try:
    for _ in range(60):
        if server.poll() is not None: raise RuntimeError('API process stopped')
        try:
            if requests.get(base+'/openapi.json',timeout=1).status_code==200: break
        except requests.RequestException: pass
        time.sleep(1)
    else: raise RuntimeError('API not ready')
    a=expect('POST','/admin/organizations',201,admin,json={'code':'a','name':'Tenant A'}).json()['id']
    b=expect('POST','/admin/organizations',201,admin,json={'code':'b','name':'Tenant B'}).json()['id']
    path=f'/admin/organizations/{a}/members/{worker}'
    for uid,code in ((None,401),(legacy,403),(worker,403)):
        expect('PUT',path,code,uid,json={'role':'MANAGER'})
    expect('PUT',path,422,admin,json={'role':'SUPER_ADMIN'})
    expect('PUT',f'/admin/organizations/{a}/members/9223372036854775807',404,admin,json={'role':'USER'})
    expect('PUT',f'/admin/organizations/9223372036854775807/members/{worker}',404,admin,json={'role':'USER'})
    print('Platform-only mutation / validation: PASS',flush=True)
    created=expect('PUT',path,200,admin,json={'role':'USER'}).json()
    assert created['changed'] and created['request_id']
    no_op=expect('PUT',path,200,admin,json={'role':'USER'}).json()
    assert not no_op['changed'] and no_op['request_id'] is None
    updated=expect('PUT',path,200,admin,json={'role':'MANAGER'}).json()
    assert updated['changed'] and updated['request_id']
    with db.connect_db() as conn:
        assert load_scope(conn,worker,a).role=='MANAGER'
        assert load_scope(conn,worker,b).role is None
        assert not allows(load_scope(conn,worker,a),'platform.manage')
        assert conn.execute('SELECT role FROM users WHERE id=%s',(worker,)).fetchone()[0]=='worker'
        rows=conn.execute("SELECT action,old_role,new_role,old_active,new_active,request_id::text FROM audit_logs WHERE target_type='organization_membership' ORDER BY id").fetchall()
        assert rows==[('organization.membership.create',None,'USER',None,True,created['request_id']),('organization.membership.role_change','USER','MANAGER',True,True,updated['request_id'])],rows
        conn.execute("ALTER TABLE audit_logs ADD CONSTRAINT fixture_reject_role CHECK (action <> 'organization.membership.role_change') NOT VALID")
        conn.commit()
    print('Membership creation / role update / idempotency / audit: PASS',flush=True)
    expect('PUT',path,500,admin,json={'role':'USER'})
    with db.connect_db() as conn:
        assert load_scope(conn,worker,a).role=='MANAGER'
        assert conn.execute("SELECT count(*) FROM audit_logs WHERE target_type='organization_membership'").fetchone()[0]==2
        conn.execute('ALTER TABLE audit_logs DROP CONSTRAINT fixture_reject_role')
        conn.commit()
    print('Audit failure rolls back role change: PASS',flush=True)
    expect('PUT',f'/admin/organizations/{b}/members/{worker}',200,admin,json={'role':'USER'})
    with db.connect_db() as conn:
        assert load_scope(conn,worker,a).role=='MANAGER'
        assert load_scope(conn,worker,b).role=='USER'
        conn.execute('UPDATE organization_memberships SET is_active=false WHERE organization_id=%s AND user_id=%s',(a,worker))
        conn.execute('UPDATE organizations SET is_active=false WHERE id=%s',(b,))
        conn.commit()
    expect('PUT',path,409,admin,json={'role':'USER'})
    expect('PUT',f'/admin/organizations/{b}/members/{worker}',409,admin,json={'role':'USER'})
    with db.connect_db() as conn:
        assert load_scope(conn,worker,a).role is None
        assert load_scope(conn,worker,b).role is None
        conn.execute('UPDATE platform_admins SET is_active=false WHERE user_id=%s',(admin,))
        conn.commit()
    expect('PUT',path,403,admin,json={'role':'USER'})
    print('Scoped roles / inactive membership / revoked administrator: PASS',flush=True)
    print('A-07-04-03A MEMBERSHIP API: PASS',flush=True)
finally:
    server.terminate()
    try: server.wait(timeout=10)
    except subprocess.TimeoutExpired: server.kill(); server.wait()
PY
