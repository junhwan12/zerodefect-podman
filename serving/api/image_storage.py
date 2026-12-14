"""Shared filesystem storage for inspection images."""

import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path
from uuid import UUID


class ImageIntegrityError(Exception):
    pass


def image_relative_path(job_id, content_hash):
    job_id = UUID(str(job_id))
    if not re.fullmatch(r"[0-9a-f]{64}", content_hash):
        raise ValueError("Invalid SHA-256")

    return f"images/{job_id}-{content_hash}.img"


def storage_root(root):
    path = Path(root)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Storage root must be an existing absolute directory")

    if (path / "images").is_symlink():
        raise ValueError("Image directory must not be a symlink")

    return path


def read_image(root, job_id, content_hash, max_file_size):
    path = storage_root(root) / image_relative_path(job_id, content_hash)

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)

    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ImageIntegrityError("Not a regular file")

        data = source.read(max_file_size + 1)

    if not data or len(data) > max_file_size:
        raise ImageIntegrityError("Invalid image size")

    if hashlib.sha256(data).hexdigest() != content_hash:
        raise ImageIntegrityError("Image checksum mismatch")

    return data


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_image(root, job_id, data):
    if not data:
        raise ValueError("Empty image")

    root = storage_root(root)
    content_hash = hashlib.sha256(data).hexdigest()
    relative_path = image_relative_path(job_id, content_hash)
    target = root / relative_path

    target.parent.mkdir(mode=0o770, exist_ok=True)
    sync_directory(root)

    try:
        read_image(root, job_id, content_hash, len(data))
    except FileNotFoundError:
        pass
    else:
        sync_directory(target.parent)
        return relative_path, content_hash

    fd, temp_path = tempfile.mkstemp(
        prefix=".upload-",
        suffix=".tmp",
        dir=target.parent,
    )

    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())

        os.replace(temp_path, target)
        sync_directory(target.parent)
    finally:
        Path(temp_path).unlink(missing_ok=True)

    return relative_path, content_hash
