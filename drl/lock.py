"""File locks that conflict with the one Minecraft holds on a save's session.lock.

While a world is open, Minecraft (DirectoryLock) keeps `<save>/session.lock`
open and holds `FileChannel.tryLock()` on it: an fcntl lock over the whole
file on Linux and macOS, LockFileEx over bytes 0..2^63-1 on Windows. The
same kind of lock is taken here: `fcntl.lockf` over the whole file on POSIX,
`msvcrt.locking` of byte 0 on Windows (any overlapping range conflicts).
Either side then refuses while the other holds it.
"""
from __future__ import annotations

import errno
import os
import sys
import time

BUSY = {errno.EACCES, errno.EAGAIN, getattr(errno, "EDEADLOCK", errno.EDEADLK), errno.EDEADLK}

if sys.platform == "win32":
    import msvcrt

    def _lock(f, block):
        f.seek(0)
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError as ex:
                if not block or ex.errno not in BUSY:
                    raise
                time.sleep(0.2)

    def _unlock(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(f, block):
        fcntl.lockf(f, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))

    def _unlock(f):
        fcntl.lockf(f, fcntl.LOCK_UN)


class Busy(OSError):
    """Another process (Minecraft, another drl) holds the lock."""


def try_lock(f):
    """Lock the open file `f` (binary, readable) at once, or raise Busy."""
    try:
        _lock(f, block=False)
    except OSError as ex:
        if ex.errno in BUSY:
            raise Busy(ex.errno, f"{getattr(f, 'name', 'file')} is locked by another process") from ex
        raise


def lock(f):
    """Lock the open file `f`, waiting for the holder to let go."""
    _lock(f, block=True)


def unlock(f):
    _unlock(f)


def is_held(path):
    """True if another process holds the lock on `path` (False if the file does not exist)."""
    if not os.path.exists(path):
        return False
    with open(path, "rb+") as f:
        try:
            try_lock(f)
        except Busy:
            return True
        unlock(f)
    return False


class Held:
    """`with Held(path):` the lock on `path` (created if missing), waiting for it if `wait`."""

    def __init__(self, path, wait=True):
        self.path = path
        self.wait = wait
        self.f = None

    def __enter__(self):
        self.f = open(self.path, "a+b")
        try:
            (lock if self.wait else try_lock)(self.f)
        except BaseException:
            self.f.close()
            raise
        return self

    def __exit__(self, *_exc):
        f, self.f = self.f, None
        assert f is not None
        try:
            unlock(f)
        finally:
            f.close()
        return False
