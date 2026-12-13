"""drl.lock against Java's FileChannel.tryLock, the lock Minecraft takes on session.lock.

Needs a JDK (single-file source launch uses jdk.compiler); skipped without one.
"""
import os
import shutil
import subprocess

import pytest

from drl import apply as A
from drl import lock as L

SRC = """
import java.nio.channels.*;
import java.nio.file.*;

public class Hold {
    public static void main(String[] a) throws Exception {
        FileChannel ch = FileChannel.open(Path.of(a[0]), StandardOpenOption.CREATE, StandardOpenOption.WRITE);
        FileLock l = ch.tryLock();
        System.out.println(l != null ? "locked" : "busy");
        System.out.flush();
        if (l != null && a.length > 1) Thread.sleep(30000);
    }
}
"""


def _java():
    java = os.environ.get("JAVA") or shutil.which("java")
    if not java:
        return None
    try:
        mods = subprocess.run([java, "--list-modules"], capture_output=True, text=True, encoding="utf-8", timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return java if "jdk.compiler" in mods else None


JAVA = _java()
pytestmark = pytest.mark.skipif(JAVA is None, reason="needs a JDK (java with jdk.compiler)")


def test_java_lock_is_seen(tmp_path):
    src = tmp_path / "Hold.java"
    src.write_text(SRC, encoding="utf-8")
    lock = tmp_path / "session.lock"
    lock.write_bytes("☃".encode("utf-8"))
    p = subprocess.Popen([JAVA, str(src), str(lock), "hold"], stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert p.stdout.readline().strip() == "locked"
        assert L.is_held(str(lock))
        with pytest.raises(A.WorldOpen):
            A.check_closed(str(tmp_path))
    finally:
        p.kill()
        p.wait()
    assert not L.is_held(str(lock))


def test_our_lock_stops_java(tmp_path):
    src = tmp_path / "Hold.java"
    src.write_text(SRC, encoding="utf-8")
    lock = tmp_path / "session.lock"
    lock.write_bytes("☃".encode("utf-8"))
    with open(lock, "a+b") as f:
        L.try_lock(f)
        out = subprocess.run([JAVA, str(src), str(lock)], capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
        L.unlock(f)
    assert out.strip() == "busy"
