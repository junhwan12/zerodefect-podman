"""Manage only registered inspection copies. Default CLI mode is a dry run."""
import argparse
import os
from contextlib import nullcontext
from pathlib import Path
from uuid import UUID

from api_config import MAX_FILE_SIZE
from image_storage import image_relative_path, read_image, save_image, storage_root


def copy_root():
    root = storage_root(os.environ["INSPECTION_IMAGE_ROOT"]).resolve()
    source = os.getenv("FOLDER_INPUT_ROOT")
    if source:
        source = Path(source).resolve()
        if root.is_relative_to(source) or source.is_relative_to(root):
            raise ValueError("Image storage must be separate from folder input")
    return root


def store_copy(db, conn, request_id, data):
    root = copy_root()
    with (nullcontext(conn) if conn is not None else db.connect_db()) as tx:
        _, digest = save_image(root, request_id, data)
        tx.execute("INSERT INTO inspection_images(request_id,content_sha256) VALUES (%s,%s)",
                   (request_id, digest))


# Missing results, pending/cancelled reviews and training holds fail closed.
CANDIDATES = """
SELECT i.request_id, i.content_sha256
FROM inspection_images i JOIN inference_requests r ON r.id=i.request_id
WHERE i.deleted_at IS NULL AND NOT i.retraining_target
  AND r.review_status IN ('not_required','finalized')
  AND NOT EXISTS (SELECT 1 FROM inference_review_queue q WHERE q.request_id=i.request_id)
  AND greatest(i.saved_at,r.created_at,r.reviewed_at) <= statement_timestamp() -
      CASE coalesce(r.reviewed_label,r.prediction)
        WHEN 'normal' THEN interval '10 minutes'
        WHEN 'defect' THEN interval '120 minutes'
      END
"""


def sweep(conn, apply_ids=()):
    root = copy_root()
    if not apply_ids:
        return [row[0] for row in conn.execute(CANDIDATES)]
    removed = []
    for identity in sorted(set(apply_ids)):
        row = conn.execute(CANDIDATES + " AND i.request_id=%s FOR UPDATE OF i,r SKIP LOCKED",
                           (identity,)).fetchone()
        if not row:
            continue
        request_id, digest = row
        # Never use a source filename or an arbitrary path from the database.
        name = Path(image_relative_path(request_id, digest)).name
        fd = os.open(root / "images", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                read_image(root, request_id, digest, MAX_FILE_SIZE)
                os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                # Recover after a previous unlink followed by DB rollback.
                if os.path.lexists(root / "images" / name):
                    raise
            os.fsync(fd)
        finally:
            os.close(fd)
        conn.execute("UPDATE inspection_images SET deleted_at=clock_timestamp() WHERE request_id=%s",
                     (request_id,))
        removed.append(request_id)
    return removed


if __name__ == "__main__":
    import db
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", nargs="+", type=UUID, help="IDs from the dry run")
    args = parser.parse_args()
    with db.connect_db() as conn:
        result = sweep(conn, args.apply)
    print("APPLY" if args.apply else "DRY RUN", len(result), *result)
