"""Headless datapack check on a vanilla 1.20.1 server.

The server loads the map's level.dat with a set of datapacks and stops as
soon as it is up. Warnings and errors logged while it loads are compared
with a run of the original packs (the baseline): a translation must not add
any. Runs live under server/ (git-ignored); only the log is kept.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

from . import paths

EULA_URL = "https://aka.ms/MinecraftEULA"


def server_dir():
    return paths.p("server")


PACKS = ("bern", "emis", "hi_drehmal", "mael")

PROPERTIES = """\
online-mode=false
server-ip=127.0.0.1
server-port=25591
spawn-protection=0
max-players=1
view-distance=2
simulation-distance=2
sync-chunk-writes=false
enable-command-block=true
"""

LINE = re.compile(r"^\[[0-9:]+\] \[([^\]/]+)/(\w+)\]: (.*)$")
DONE = re.compile(r"\]: Done \(")


def eula_accepted(server):
    path = os.path.join(server, "eula.txt")
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        return any(line.strip() == "eula=true" for line in f)


def _prepare(tag, pack_dir, accept_eula=False):
    server = server_dir()
    os.makedirs(server, exist_ok=True)
    if not eula_accepted(server):
        if not accept_eula:
            raise SystemExit(f"the server check runs Mojang's server, which needs its EULA ({EULA_URL}) "
                             f"accepted: read it, then pass --accept-eula")
        with open(os.path.join(server, "eula.txt"), "w", encoding="utf-8") as f:
            f.write("eula=true\n")  # accepted by the maintainer with --accept-eula
    with open(os.path.join(server, "server.properties"), "w", encoding="utf-8") as f:
        f.write(PROPERTIES)
    world = os.path.join(server, "worlds", tag)
    if os.path.isdir(world):
        shutil.rmtree(world)
    os.makedirs(os.path.join(world, "datapacks"))
    shutil.copy2(os.path.join(paths.WORLD, "level.dat"), world)
    for pack in PACKS:
        shutil.copy2(os.path.join(pack_dir, f"{pack}.zip"), os.path.join(world, "datapacks"))
    return world


def run(tag, pack_dir, timeout=900, log=print, accept_eula=False):
    """Start the server on a copy of level.dat with the packs in pack_dir; return the log lines."""
    java = paths.require("JAVA", "Java 21 (java)")
    world = _prepare(tag, pack_dir, accept_eula)
    server = server_dir()
    cmd = [java, "-Xms512M", "-Xmx2G", "-jar", os.path.join(server, "server.jar"), "--nogui",
           "--universe", "worlds", "--world", tag]
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=server, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    lines = []
    stopped = False
    try:
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))
            if not stopped and DONE.search(line):
                log(f"server up in {time.time() - t0:.0f}s, stopping")
                proc.stdin.write("stop\n")
                proc.stdin.flush()
                stopped = True
            if time.time() - t0 > timeout:
                log("timeout, killing the server")
                proc.kill()
                break
        proc.wait(timeout=120)
    finally:
        if proc.poll() is None:
            proc.kill()
    shutil.rmtree(world, ignore_errors=True)
    return lines, stopped


def problems(lines):
    """Warnings and errors with their continuation lines, timestamps dropped."""
    out = []
    cur = None
    for line in lines:
        m = LINE.match(line)
        if m:
            if cur:
                out.append(cur)
                cur = None
            if m.group(2) in ("WARN", "ERROR"):
                cur = f"{m.group(2)} {m.group(3)}"
        elif cur is not None and line.strip():
            if len(cur) < 4000:
                cur += "\n" + line
    if cur:
        out.append(cur)
    return out


# noise that differs between runs and says nothing about the packs
NOISE = re.compile(r"Can't keep up|Ambiguity between arguments|Missing data pack fabric|"
                   r"\*\*\*\* SERVER IS RUNNING IN OFFLINE")


def norm(problem):
    return re.sub(r"\d+ms|\d+ ticks", "#", problem.split("\n")[0])


def check(variant, log=print, accept_eula=False):
    """Run the baseline (once, cached) and the built packs; return new problems."""
    base_log = os.path.join(server_dir(), "baseline.log")
    if not os.path.exists(base_log):
        lines, ok = run("baseline", paths.DATAPACK_DIR, log=log, accept_eula=accept_eula)
        if not ok:
            raise RuntimeError("baseline server did not come up; see server/baseline.log")
        with open(base_log, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    with open(base_log, encoding="utf-8") as f:
        base = problems(f.read().splitlines())
    lines, ok = run(variant, os.path.join(paths.BUILD, variant, "datapacks"), log=log, accept_eula=accept_eula)
    out_log = os.path.join(paths.BUILD, variant, "server.log")
    with open(out_log, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    got = problems(lines)
    base_n = {norm(x) for x in base}
    new = [x for x in got if norm(x) not in base_n and not NOISE.search(x)]
    gone = sorted(base_n - {norm(x) for x in got})
    packs = [ln for ln in lines if "data pack" in ln.lower() or "datapack" in ln.lower()]
    return {"up": ok, "baseline_problems": len(base), "problems": len(got),
            "new": new, "gone": gone, "pack_lines": packs}
