#!/usr/bin/env bash
# Isolated PostgreSQL + actual API image; no live service or DB changes.
set -euo pipefail
cd "$(dirname "$0")/.."
image=${1:-localhost/ksdd2/api:a07-admin}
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
  --label zerodefect.test=a07-admin \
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
  --label zerodefect.test=a07-admin \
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
    for path in ('/admin/accounts','/admin/organizations'):
        expect('GET',path,401)
        for uid in (legacy,worker): expect('GET',path,403,uid)
    for uid,code in ((None,401),(legacy,403),(worker,403)):
        expect('POST','/admin/organizations',code,uid,json={'code':'denied','name':'Denied'})
    print('Session / platform permission / legacy denial: PASS',flush=True)
    r=expect('GET','/admin/accounts?limit=1',200,admin)
    assert r.headers['Cache-Control']=='no-store'
    page=r.json(); assert len(page['items'])==1 and page['next_after_id']==admin
    assert set(page['items'][0])=={'id','email','created_at','platform_admin'}
    assert page['items'][0]['platform_admin'] is True
    assert len(expect('GET',f'/admin/accounts?after_id={admin}',200,admin).json()['items'])==2
    print('Account projection / pagination: PASS',flush=True)
    expect('POST','/admin/organizations',422,admin,json={'code':' ','name':'Blank'})
    org=expect('POST','/admin/organizations',201,admin,json={'code':'a','name':'Tenant A'}).json()
    expect('POST','/admin/organizations',409,admin,json={'code':'a','name':'Duplicate'})
    assert expect('GET','/admin/organizations',200,admin).json()['items'][0]['id']==org['id']
    with db.connect_db() as conn:
        row=conn.execute('SELECT actor_user_id,organization_id,action,target_id,request_id::text,new_active FROM audit_logs').fetchall()
        assert row==[(admin,org['id'],'organization.create',str(org['id']),org['request_id'],True)],row
        conn.execute("ALTER TABLE audit_logs ADD CONSTRAINT fixture_reject_create CHECK (action <> 'organization.create') NOT VALID")
        conn.commit()
    print('Organization creation / audit / duplicate rejection: PASS',flush=True)
    expect('POST','/admin/organizations',500,admin,json={'code':'rollback','name':'Rollback'})
    with db.connect_db() as conn:
        assert conn.execute("SELECT count(*) FROM organizations WHERE code='rollback'").fetchone()[0]==0
        assert conn.execute('SELECT count(*) FROM audit_logs').fetchone()[0]==1
        conn.execute('ALTER TABLE audit_logs DROP CONSTRAINT fixture_reject_create')
        conn.execute('UPDATE platform_admins SET is_active=false WHERE user_id=%s',(admin,))
        conn.commit()
    print('Audit failure / organization rollback: PASS',flush=True)
    expect('GET','/admin/accounts',403,admin)
    expect('POST','/admin/organizations',403,admin,json={'code':'revoked','name':'Revoked'})
    print('Same-session platform revocation: PASS',flush=True)
    print('A-07-04-02 ADMIN API INTEGRATION: PASS',flush=True)
finally:
    server.terminate()
    try: server.wait(timeout=10)
    except subprocess.TimeoutExpired: server.kill(); server.wait()
PY
