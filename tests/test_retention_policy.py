import os
from uuid import uuid4

import psycopg
import pytest

from retention_policy import copy_root, store_copy, sweep
from image_storage import image_relative_path, ImageIntegrityError


def test_reject_input_overlap(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setenv("FOLDER_INPUT_ROOT", str(source))
    for root in (tmp_path, source, source / "copies"):
        root.mkdir(exist_ok=True)
        monkeypatch.setenv("INSPECTION_IMAGE_ROOT", str(root))
        with pytest.raises(ValueError):
            copy_root()


@pytest.fixture
def database(tmp_path, monkeypatch):
    dsn = os.getenv("LOT_TEST_DSN")
    if not dsn:
        pytest.skip("Requires disposable LOT_TEST_DSN")
    monkeypatch.setenv("INSPECTION_IMAGE_ROOT", str(tmp_path))
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SHOW application_name").fetchone()[0] == "zerodefect-lot-test"
        try:
            yield conn
        finally:
            conn.rollback()


def add(conn, minutes, prediction="normal", status="not_required"):
    key = uuid4()
    store_copy(None, conn, key, b"copy")
    digest, saved = conn.execute(
        "UPDATE inspection_images SET saved_at=now()-%s*interval '1 minute' "
        "WHERE request_id=%s RETURNING content_sha256,saved_at", (minutes, key)
    ).fetchone()
    if prediction:
        conn.execute("INSERT INTO inference_requests(id,filename,model_choice,prediction,"
                     "review_status,created_at,user_id) VALUES(%s,'10021.png','champion',%s,%s,%s,1)",
                     (key, prediction, status, saved))
    return key, copy_root() / image_relative_path(key, digest)


def test_dry_run_then_expiry(database, tmp_path, monkeypatch):
    conn = database
    source = tmp_path.parent / (tmp_path.name + "-input")
    source.mkdir()
    original = source / "10021.png"
    original.write_bytes(b"copy")
    monkeypatch.setenv("FOLDER_INPUT_ROOT", str(source))
    normal, first = add(conn, 10)
    defect, second = add(conn, 120, "defect")
    young = [add(conn, 9), add(conn, 119, "defect")]
    plan = sweep(conn)
    assert set(plan) == {normal, defect}
    assert first.exists() and second.exists()
    assert set(sweep(conn, plan + [k for k, _ in young])) == set(plan)
    assert not first.exists() and not second.exists()
    assert all(p.exists() for _, p in young)
    assert original.read_bytes() == b"copy"
    assert sweep(conn, plan) == []
    assert conn.execute("SELECT count(*) FROM inference_requests WHERE id=ANY(%s)", (plan,)).fetchone()[0] == 2


def test_holds_and_recheck(database):
    conn = database
    training = add(conn, 180)
    plan = sweep(conn)
    assert training[0] in plan
    conn.execute("UPDATE inspection_images SET retraining_target=true WHERE request_id=%s", (training[0],))
    queued = add(conn, 180)
    conn.execute("INSERT INTO inference_review_queue(request_id,user_id,payload) VALUES(%s,1,'{}')",
                 (queued[0],))
    protected = [training, queued, add(conn, 180, None), add(conn, 180, status="pending"),
                 add(conn, 180, status="cancelled")]
    assert sweep(conn) == []
    assert sweep(conn, [k for k, _ in protected]) == []
    assert all(p.exists() for _, p in protected)


def test_review_clock_and_integrity(database):
    conn = database
    key, path = add(conn, 190, "defect")
    conn.execute("UPDATE inference_requests SET review_status='finalized', reviewed_label='normal',"
                 "reviewed_at=now() WHERE id=%s", (key,))
    assert key not in sweep(conn)
    conn.execute("UPDATE inference_requests SET reviewed_at=now()-interval '11 minutes' WHERE id=%s", (key,))
    assert key in sweep(conn)
    path.write_bytes(b"corrupt")
    with pytest.raises(ImageIntegrityError):
        sweep(conn, [key])
    assert path.exists()


def test_substituted_symlink_never_unlinks_source(database, tmp_path):
    conn = database
    key, path = add(conn, 180)
    original = tmp_path / "10021.png"
    original.write_bytes(b"copy")
    path.unlink()
    path.symlink_to(original)
    with pytest.raises(OSError):
        sweep(conn, [key])
    assert path.is_symlink() and original.read_bytes() == b"copy"

from retention_policy import report, apply_one, decision
from datetime import datetime, timezone, timedelta
from psycopg.types.json import Jsonb


@pytest.fixture
def linked(database, monkeypatch, tmp_path):
    c = database
    root = tmp_path.parent / (tmp_path.name + '-nfs')
    monkeypatch.setenv("FOLDER_INPUT_ROOT", str(root))
    src, lot, job = uuid4(), uuid4(), uuid4()
    path = root / str(src) / '10021.png'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'copy')
    key, copy = add(c, 11)
    org = c.execute("INSERT INTO organizations(code,name) VALUES(%s,'test') RETURNING id",(str(src),)).fetchone()[0]
    line = c.execute("INSERT INTO production_lines(organization_id,code,name) VALUES(%s,%s,'test') RETURNING id",(org,str(src))).fetchone()[0]
    c.execute("INSERT INTO production_lots(id,code,name,target_count,owner_id,line_id) VALUES(%s,%s,'test',1,1,%s)", (lot,str(lot),line))
    c.execute("UPDATE inference_requests SET lot_id=%s WHERE id=%s", (lot,key))
    c.execute("INSERT INTO folder_sources(id,lot_id,line_id,user_id) VALUES(%s,%s,%s,1)",(src,lot,line))
    c.execute("""INSERT INTO folder_jobs(id,source_id,filename,content_sha256,status,response)
              SELECT %s,%s,'10021.png',content_sha256,'COMPLETED',%s FROM inspection_images WHERE request_id=%s""",
              (job,src,Jsonb(dict(id=str(key),filename=path.name,lot_id=str(lot))),key))
    c.execute("UPDATE folder_jobs SET updated_at=now()-interval '11 minutes' WHERE id=%s", (job,))
    return c, job, key, path, copy


def test_independent_source_then_copy(linked):
    c, job, key, path, copy = linked
    assert report(c)['input']['bytes'] == 4
    assert path.exists() and not apply_one(c,'copy',key)
    assert apply_one(c,'input',job)
    assert not path.exists() and copy.exists()
    assert apply_one(c,'copy',key)
    assert c.execute('SELECT count(*) FROM image_retention_events WHERE request_id=%s',(key,)).fetchone()[0]==2
    assert c.execute('SELECT 1 FROM folder_jobs WHERE id=%s',(job,)).fetchone()


def test_shared_hold_retry_and_mismatch(linked):
    c,job,key,path,copy=linked
    other,_=add(c,15)
    c.execute('UPDATE inspection_images SET retraining_target=true WHERE request_id=%s',(other,))
    assert not apply_one(c,'input',job)
    c.execute('UPDATE inspection_images SET retraining_target=false WHERE request_id=%s',(other,))
    c.execute("UPDATE folder_jobs SET status='FAILED',next_retry_at=now() WHERE id=%s",(job,))
    assert not apply_one(c,'input',job)
    c.execute("UPDATE folder_jobs SET status='COMPLETED',next_retry_at=null,filename='../10021.png' WHERE id=%s",(job,))
    assert not apply_one(c,'input',job)
    assert path.exists() and copy.exists()


def test_links_and_replaced_content(linked):
    c,job,key,path,copy=linked
    os.link(path,path.parent/'shared.png')
    assert not report(c)['input']['count']
    path.unlink()
    path.symlink_to(copy)
    assert not report(c)['input']['count']
    path.unlink()
    path.write_bytes(b'changed')
    assert not report(c)['input']['count']
    assert path.exists() and copy.exists()


def test_database_failure_preserves_both(linked):
    c,job,key,path,copy=linked
    class Offline:
        autocommit = False
        def execute(self,*args):
            raise psycopg.OperationalError()
    for kind,identity in [('input',job),('copy',key)]:
        with pytest.raises(psycopg.OperationalError):
            apply_one(Offline(),kind,identity)
    assert path.exists() and copy.exists()


def test_terminal_failure():
    now=datetime.now(timezone.utc)
    key=uuid4()
    row=dict(retraining_target=False,queued=False,review_status=None,request_id=key,result_id=None)
    job=dict(id=key,status='FAILED',attempts=5,next_retry_at=None,failure_copy=str(key),updated_at=now)
    assert decision(row,job,now+timedelta(hours=23))[0]=='not_expired'
    assert decision(row,job,now+timedelta(hours=24))[0]=='eligible'
    job['next_retry_at']=now
    assert decision(row,job,now+timedelta(hours=25))[0]=='retry'


def test_in_progress_lock(linked):
    c,job,key,path,copy=linked
    src,name,digest=c.execute("SELECT source_id,filename,content_sha256 FROM folder_jobs WHERE id=%s",(job,)).fetchone()
    with psycopg.connect(os.environ['LOT_TEST_DSN']) as worker:
        worker.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"{src}:{name}:{digest}",))
        assert report(c)['input']['held']['processing'] >= 1
        assert not apply_one(c,'input',job)
    assert path.exists() and copy.exists()


def test_terminal_job_needs_verified_failure_copy(linked):
    c,job,key,path,copy=linked
    c.execute("""UPDATE folder_jobs SET status='FAILED',attempts=5,next_retry_at=NULL,
              updated_at=now()-interval '25 hours',response=NULL WHERE id=%s""",(job,))
    assert not apply_one(c,'input',job)
    store_copy(None,c,job,b'copy')
    c.execute("UPDATE folder_jobs SET response=jsonb_build_object('failure_copy_id',id) WHERE id=%s",(job,))
    assert apply_one(c,'input',job)
    assert apply_one(c,'copy',job)
    assert copy.exists()


def test_failed_audit_insert_restores_file(linked):
    c,job,key,path,copy=linked
    class Interrupted:
        autocommit = False
        def cursor(self, **kw): return c.cursor(**kw)
        def execute(self, sql, *args):
            if 'INSERT INTO image_retention_events' in sql:
                raise psycopg.OperationalError()
            return c.execute(sql,*args)
    with pytest.raises(psycopg.OperationalError):
        apply_one(Interrupted(),'input',job)
    assert path.read_bytes()==b'copy' and copy.exists()
