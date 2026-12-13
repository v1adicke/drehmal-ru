"""Downloads (resume, hash mismatch, fallback address), local archives, safe extraction."""
import hashlib
import http.server
import io
import os
import threading
import zipfile

import pytest

from drl import inputs as IN

DATA = os.urandom(300_000)
SHA = hashlib.sha256(DATA).hexdigest()


class Handler(http.server.BaseHTTPRequestHandler):
    drops = 0  # how many more responses to cut off half-way

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/missing":
            self.send_error(404)
            return
        body = DATA if self.path != "/other" else DATA[::-1]
        start = 0
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
        else:
            self.send_response(200)
        rest = body[start:]
        self.send_header("Content-Length", str(len(rest)))
        self.end_headers()
        if Handler.drops > 0:
            Handler.drops -= 1
            self.wfile.write(rest[: len(rest) // 2])
            self.wfile.flush()
            self.connection.close()
            return
        self.wfile.write(rest)


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_download_resumes_after_a_cut(server, tmp_path):
    Handler.drops = 2
    dest = tmp_path / "f.zip"
    IN.download(f"{server}/f", str(dest), len(DATA), SHA, log=lambda *_: None, backoff=0)
    assert dest.read_bytes() == DATA and not (tmp_path / "f.zip.part").exists()
    assert Handler.drops == 0


def test_hash_mismatch_is_refused_and_removed(server, tmp_path):
    dest = tmp_path / "g.zip"
    with pytest.raises(IN.InputError):
        IN.download(f"{server}/other", str(dest), len(DATA), SHA, log=lambda *_: None, backoff=0)
    assert not dest.exists() and not (tmp_path / "g.zip.part").exists()


def test_download_reports_progress_as_the_player_draws_it(server, tmp_path):
    from drl import player as P
    out = io.StringIO()
    bar = P.UI(True, out=out).progress("f", len(DATA))  # callback(done), as extract() calls it
    IN.download(f"{server}/h", str(tmp_path / "f.bin"), len(DATA), SHA, log=lambda *_: None, progress=bar)
    assert "f: 100%" in out.getvalue()


def test_next_address_when_one_is_gone(server, tmp_path):
    dest = tmp_path / "h.zip"
    IN.download([f"{server}/missing", f"{server}/h"], str(dest), len(DATA), SHA, log=lambda *_: None, backoff=0)
    assert dest.read_bytes() == DATA


def test_local_archive_is_used_by_hash(tmp_path):
    (tmp_path / "resources.zip").write_bytes(DATA)
    (tmp_path / "shard_1.zip").write_bytes(b"not it")
    entry = {"name": "Drehmal Resource Pack v2.2.2f.zip", "size": len(DATA), "sha256": SHA}
    assert IN.find_local([str(tmp_path)], IN.pack_names(entry), len(DATA), SHA) == str(tmp_path / "resources.zip")
    assert IN.find_local([str(tmp_path)], ["shard_1.zip"], len(DATA), SHA) is None


@pytest.mark.parametrize("bad", ["../evil.txt", "region/../../evil.txt", "/abs.txt", "C:/x.txt", "a\\..\\..\\b"])
def test_extract_refuses_names_outside(tmp_path, bad):
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("region/r.0.0.mca", b"ok")
        zf.writestr(bad, b"evil")
    out = tmp_path / "out"
    with pytest.raises(IN.InputError):
        IN.extract(str(z), str(out))
    assert not (out / "region" / "r.0.0.mca").exists()  # nothing is written when one name is bad


def test_extract_writes_members(tmp_path):
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("level.dat", b"L")
        zf.writestr("region/r.0.0.mca", b"R")
        zf.writestr("datapacks/bern.zip", b"B")
    out = tmp_path / "out"
    assert IN.extract(str(z), str(out)) == 3
    assert (out / "region" / "r.0.0.mca").read_bytes() == b"R"
    assert IN.extract(str(z), str(tmp_path / "only"), only={"datapacks/bern.zip"}) == 1
    assert sorted(os.listdir(tmp_path / "only")) == ["datapacks"]
