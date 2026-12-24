"""Process locks on dedicated lock files opened in binary append mode."""

import errno
import os
import time
from contextlib import contextmanager

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def acquire_lock(file, *, blocking=True):
    """Hold the lock until release or close. A busy nonblocking lock raises BlockingIOError."""
    if os.name != "nt":
        fcntl.flock(file, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return

    # Windows permits locking a range beyond EOF, including on an empty file.
    # LK_LOCK gives up after ten retries. Poll LK_NBLCK for flock-like waits.
    file.seek(0)
    while True:
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            if not blocking:
                raise BlockingIOError(errno.EAGAIN, "File is locked") from exc
            time.sleep(0.05)


def release_lock(file):
    if os.name == "nt":
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(file, fcntl.LOCK_UN)


@contextmanager
def exclusive_lock(file):
    acquire_lock(file)
    try:
        yield
    finally:
        release_lock(file)
