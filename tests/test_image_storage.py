import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from image_storage import (
    save_image, read_image,
    image_relative_path, ImageIntegrityError,
)


class ImageStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.job = uuid4()
        self.data = b"inspection-test"

    def test_save_read(self):
        path, digest = save_image(self.root, self.job, self.data)
        self.assertTrue((self.root / path).is_file())
        self.assertEqual(
            read_image(self.root, self.job, digest, 1024),
            self.data,
        )

    def test_duplicate(self):
        first = save_image(self.root, self.job, self.data)
        self.assertEqual(
            first, save_image(self.root, self.job, self.data)
        )

    def test_corrupted_image(self):
        path, digest = save_image(self.root, self.job, self.data)
        (self.root / path).write_bytes(b"corrupted")
        with self.assertRaises(ImageIntegrityError):
            read_image(self.root, self.job, digest, 1024)

    def test_invalid_job_id(self):
        with self.assertRaises(ValueError):
            image_relative_path("../../escape", "a" * 64)

    def test_invalid_hash(self):
        with self.assertRaises(ValueError):
            image_relative_path(self.job, "../invalid")

    def test_size_limit(self):
        _, digest = save_image(self.root, self.job, self.data)
        with self.assertRaises(ImageIntegrityError):
            read_image(self.root, self.job, digest, 1)

    def test_write_failure(self):
        with patch("image_storage.os.replace",
                   side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                save_image(self.root, self.job, self.data)

        self.assertEqual(list((self.root / "images").iterdir()), [])

    def test_concurrent_save(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: save_image(
                    self.root, self.job, self.data
                ),
                range(16),
            ))

        self.assertEqual(len(set(results)), 1)
        self.assertEqual(
            len(list((self.root / "images").iterdir())), 1
        )
        self.assertEqual(
            read_image(self.root, self.job, results[0][1], 1024),
            self.data,
        )

    def test_different_content(self):
        first = save_image(self.root, self.job, b"first")
        second = save_image(self.root, self.job, b"second")
        self.assertNotEqual(first[0], second[0])

    def test_symlink_directory(self):
        (self.root / "images").symlink_to("/tmp")
        with self.assertRaises(ValueError):
            save_image(self.root, self.job, self.data)
