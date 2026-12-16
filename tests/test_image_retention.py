import os
from uuid import uuid4

import psycopg
import pytest

from image_retention import copy_root, store_copy, sweep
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
