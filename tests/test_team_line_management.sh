#!/usr/bin/env bash
# Isolated PostgreSQL + actual API image; no live service or DB changes.
set -euo pipefail
cd "$(dirname "$0")/.."
image=${1:-localhost/ksdd2/api:a07-team-line}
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
  --label zerodefect.test=a07-team-line \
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
  --label zerodefect.test=a07-team-line \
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
    for segment, table, action in (("teams", "teams", "team.create"),
                                    ("lines", "production_lines", "production_line.create")):
        path=f'/admin/organizations/{a}/{segment}'
        other=f'/admin/organizations/{b}/{segment}'
        payload={'code':'unit-1','name':'Unit One'}
        for uid,code in ((None,401),(legacy,403),(worker,403)):
            expect('GET',path,code,uid)
            expect('POST',path,code,uid,json=payload)
        expect('GET',f'/admin/organizations/9223372036854775807/{segment}',404,admin)
        expect('POST',f'/admin/organizations/9223372036854775807/{segment}',404,admin,json=payload)
        expect('POST',path,422,admin,json={'code':' ','name':'valid'})
        first=expect('POST',path,201,admin,json=payload).json()
        second=expect('POST',path,201,admin,json={'code':'unit-2','name':'Unit Two'}).json()
        another=expect('POST',other,201,admin,json=payload).json()
        expect('POST',path,409,admin,json=payload)
        assert first['organization_id']==a and another['organization_id']==b
        page1=expect('GET',path+'?limit=1',200,admin).json()
        assert [r['id'] for r in page1['items']]==[first['id']]
        assert page1['next_after_id']==first['id']
        page2=expect('GET',path+'?limit=1&after_id='+str(first['id']),200,admin).json()
        assert [r['id'] for r in page2['items']]==[second['id']] and page2['next_after_id'] is None
        assert [r['id'] for r in expect('GET',other,200,admin).json()['items']]==[another['id']]
        with db.connect_db() as conn:
            rows=conn.execute("SELECT organization_id,target_id,request_id::text,new_active FROM audit_logs WHERE action=%s ORDER BY id",(action,)).fetchall()
            assert rows==[(r['organization_id'],str(r['id']),r['request_id'],True) for r in (first,second,another)],rows
            conn.execute("ALTER TABLE audit_logs ADD CONSTRAINT fixture_reject_resource CHECK (action NOT IN ('team.create','production_line.create')) NOT VALID")
            conn.commit()
        expect('POST',path,500,admin,json={'code':'rollback','name':'Rollback'})
        with db.connect_db() as conn:
            assert conn.execute(f"SELECT count(*) FROM {table} WHERE organization_id=%s AND code='rollback'",(a,)).fetchone()[0]==0
            assert conn.execute('SELECT count(*) FROM audit_logs WHERE action=%s',(action,)).fetchone()[0]==3
            conn.execute('ALTER TABLE audit_logs DROP CONSTRAINT fixture_reject_resource')
            conn.commit()
        print(segment+' platform / scope / pagination / audit rollback: PASS',flush=True)
    with db.connect_db() as conn:
        conn.execute('UPDATE organizations SET is_active=false WHERE id=%s',(b,))
        conn.commit()
    for segment in ('teams','lines'):
        other=f'/admin/organizations/{b}/{segment}'
        expect('GET',other,200,admin)
        expect('POST',other,409,admin,json={'code':'blocked','name':'Blocked'})
    with db.connect_db() as conn:
        conn.execute('UPDATE platform_admins SET is_active=false WHERE user_id=%s',(admin,))
        conn.commit()
    for segment in ('teams','lines'):
        path=f'/admin/organizations/{a}/{segment}'
        expect('GET',path,403,admin)
        expect('POST',path,403,admin,json={'code':'blocked','name':'Blocked'})
    print('Inactive organization / revoked administrator: PASS',flush=True)
    print('A-07-04-03B TEAM LINE API: PASS',flush=True)
finally:
    server.terminate()
    try: server.wait(timeout=10)
    except subprocess.TimeoutExpired: server.kill(); server.wait()
PY
