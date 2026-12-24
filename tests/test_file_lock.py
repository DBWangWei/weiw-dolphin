import multiprocessing
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from file_lock import acquire_lock, exclusive_lock, release_lock


def can_acquire(path):
    with path.open("a+b") as file:
        try:
            acquire_lock(file, blocking=False)
        except BlockingIOError:
            return False
        release_lock(file)
        return True


class FileLockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "工作台 reader.lock"

    def test_contention_and_explicit_release(self):
        # Existing lock files need not be empty. Always lock the first byte.
        self.path.write_bytes(b"old")
        with self.path.open("a+b") as file:
            acquire_lock(file, blocking=False)
            self.assertFalse(can_acquire(self.path))
            file.seek(1)
            release_lock(file)
            self.assertTrue(can_acquire(self.path))
        self.assertEqual(self.path.read_bytes(), b"old")

    def test_exception_releases_lock_before_close(self):
        with self.path.open("a+b") as file:
            with self.assertRaises(ValueError):
                with exclusive_lock(file):
                    raise ValueError()
            self.assertTrue(can_acquire(self.path))

    def test_another_process_cannot_acquire_until_close(self):
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            with self.path.open("a+b") as file:
                acquire_lock(file)
                self.assertFalse(pool.submit(can_acquire, self.path).result(timeout=10))
            self.assertTrue(pool.submit(can_acquire, self.path).result(timeout=10))
