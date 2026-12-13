"""Independent sweep for English text the slot rules do not cover.

It does not use the slot walker: it looks for runs of English words in every
decompressed chunk, every NBT data file and every string literal of the
datapacks, then reports the runs that no extracted unit contains. Used on the
pristine map (`drl audit`) to find missing rules, and on a built map
(`drl check english`) to find English left behind.
"""
from __future__ import annotations

import os
import re
import zipfile
from collections import Counter, defaultdict

from . import region as R
from . import world as W
from .rewrite import MARK_RE

# two or more Latin words with at least one space between them
RUN_B = re.compile(rb"[A-Za-z][A-Za-z']*(?:[,.!?;:\-]?[ ]{1,2}[\"(]?[A-Za-z][A-Za-z']*){1,}")
RUN_S = re.compile(r"[A-Za-z][A-Za-z']*(?:[,.!?;:\-]?[ ]{1,2}[\"(]?[A-Za-z][A-Za-z']*){1,}")
QUOTED = re.compile(r"\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'")
# fullwidth and small-caps Latin count as Latin
_FOLD = {**{chr(0xFF21 + i): chr(0x41 + i) for i in range(26)}, **{chr(0xFF41 + i): chr(0x61 + i) for i in range(26)},
         "　": " ", "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i",
         "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
         "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z", "ѕ": "s"}
_FOLD_T = str.maketrans(_FOLD)


def fold(s: str) -> str:
    return s.translate(_FOLD_T)


def covered_text(units):
    """One big string holding every extracted unit's visible text (folded)."""
    parts = []
    for u in units:
        src = u["src"]
        items = src if isinstance(src, list) else [src]
        for x in items:
            if x:
                parts.extend(MARK_RE.split(x)[::2] if "‹" in x else [x])
    return "\x00".join(fold(p) for p in parts)


SEED = re.compile(rb"[A-Za-z'][,.!?;:\-]?[ ]{1,2}[\"(]?[A-Za-z]")
TEXTB = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz' ,.!?;:-\"(")


def _chunk_runs(data):
    """English runs in raw bytes: cheap seed search, full pattern only around seeds."""
    out = set()
    last = -1
    n = len(data)
    for m in SEED.finditer(data):
        if m.start() < last:
            continue
        s = m.start()
        while s > 0 and data[s - 1] in TEXTB and m.start() - s < 2000:
            s -= 1
        e = m.end()
        while e < n and data[e] in TEXTB and e - m.end() < 2000:
            e += 1
        last = e
        for r in RUN_B.finditer(data, s, e):
            out.add(r.group(0))
    return out


_SWEEP_WORLD = None


def _sweep_init(layers):
    global _SWEEP_WORLD
    _SWEEP_WORLD = layers


def _sweep_job(job):
    dim, kind, rel = job
    reg = R.Region(W.layered(_SWEEP_WORLD, rel))
    found = defaultdict(set)
    for i, off, _c in reg.entries():
        got = reg.chunk(i, off)
        if got is None:
            continue
        for run in _chunk_runs(got[1]):
            try:
                found[run.decode("utf-8")].add(f"{dim}:{rel}#{i}")
            except UnicodeDecodeError:
                pass
    return {k: sorted(v)[:3] for k, v in found.items()}


def sweep_world_layered(layers, procs=None):
    return sweep_world(layers[-1], procs, layers=layers)


def sweep_world(world, procs=None, layers=None):
    layers = layers or [world]
    runs = defaultdict(list)
    jobs = W.region_jobs(world)
    with W.pool(procs, _sweep_init, (layers,)) as pool:
        for res in pool.imap(_sweep_job, jobs, chunksize=4):
            for k, v in res.items():
                if len(runs[k]) < 3:
                    runs[k].extend(v[:3 - len(runs[k])])
    for rel, _role in W.nbt_files(world):
        path = W.layered(layers, rel)
        raw = open(path, "rb").read()
        if raw[:2] == b"\x1f\x8b":
            import gzip
            raw = gzip.decompress(raw)
        for run in _chunk_runs(raw):
            try:
                runs[run.decode("utf-8")].append(f"file:{rel}")
            except UnicodeDecodeError:
                pass
    return runs


def sweep_datapacks(pack_paths):
    """English runs inside string literals and plain-text commands of every pack."""
    runs = defaultdict(list)
    for pack, zp in pack_paths:
        with zipfile.ZipFile(zp) as zf:
            for info in zf.infolist():
                n = info.filename
                if info.is_dir() or not (n.endswith(".mcfunction") or n.endswith(".json")):
                    continue
                text = zf.read(info).decode("utf-8", "replace")
                for ln, line in enumerate(text.split("\n"), 1):
                    st = line.strip()
                    if not st or st.startswith("#"):
                        continue
                    pieces = [m.group(1) if m.group(1) is not None else m.group(2) for m in QUOTED.finditer(line)]
                    head = st.split(" run ")[-1]
                    if head.split(" ", 1)[0] in ("say", "me", "tell", "msg", "w", "teammsg", "tm"):
                        pieces.append(head)
                    for pc in pieces:
                        for m in RUN_S.finditer(fold(pc.replace("\\\"", '"').replace("\\'", "'"))):
                            if len(runs[m.group(0)]) < 3:
                                runs[m.group(0)].append(f"dp:{pack}/{n}:{ln}")
    return runs


_WORD = re.compile(r"[A-Za-z']+")
_VOWEL = re.compile(r"[aeiouyAEIOUY]")


COMMAND_WORDS = frozenset("""execute run as at in if unless store result score scoreboard players set add remove
operation tag tp teleport setblock fill clone function schedule data modify merge get value from storage entity block
summon kill give clear item replace with effect particle playsound stopsound title tellraw say trigger enable reset
bossbar team forceload overworld nether end minecraft positioned rotated facing anchored align eyes feet matches
weather thunder rain clear time gamerule difficulty enchant xp experience spreadplayers advancement grant revoke
recipe loot spawn insert prepend append true false keep destroy hollow outline masked normal force move
attribute base modifier damage ride mount dismount spectate gamemode survival adventure creative spectator
predicate objectives list display sidebar dummy dimension biome structure locate placefeature jfr perf
ambient master music record hostile neutral player voice block msg tell me teammsg tm dust""".split())


def looks_english(run: str, vocab=None) -> bool:
    words = [w.lower() for w in _WORD.findall(run)
             if len(w) >= 3 and _VOWEL.search(w) and len(set(w.lower())) > 1]
    words = [w for w in words if w not in COMMAND_WORDS]
    if vocab is not None:
        words = [w for w in words if w.strip("'") in vocab]
    return len(words) >= 2


def _tails(run: str):
    """The run, and the run after each leading command word or stray length byte."""
    out = [run, run[1:]]
    words = run.split(" ")
    for i, w in enumerate(words[:-1]):
        lw = w.lower()
        if lw in COMMAND_WORDS or lw[1:] in COMMAND_WORDS or i == 0 and len(w) <= 1:
            out.append(" ".join(words[i + 1:]))
        elif i > 0 and words[i - 1].lower() in ("tell", "msg", "w") :
            out.append(" ".join(words[i + 1:]))
        else:
            break
    return [t.strip() for t in out if t.strip()]


def vocabulary(cov: str):
    return {w.lower().strip("'") for w in _WORD.findall(cov) if len(w) >= 2}


def uncovered(runs, cov: str, allow=None):
    """Runs no unit contains. Exact run matches first; substring search only for the rest."""
    cov_runs = {m.group(0) for m in RUN_S.finditer(cov)}
    vocab = vocabulary(cov)
    out = {}
    rest = []
    for run, where in runs.items():
        if not looks_english(fold(run), vocab):
            continue
        f = fold(run)
        tails = _tails(f)
        if any(t in cov_runs for t in tails):
            continue
        rest.append((run, tails, where))
    for run, tails, where in rest:
        if any(t in cov for t in tails):
            continue
        if allow and any((r is None or r.search(run)) and (w is None or any(w.search(x) for x in where))
                         for r, w in allow):
            continue
        out[run] = where
    return out


def load_allow(path=None):
    import json

    from . import paths
    with open(path or os.path.join(paths.L10N, "allowlist.json"), encoding="utf-8") as f:
        data = json.load(f)
    return [(re.compile(e["run"]) if "run" in e else None, re.compile(e["where"]) if "where" in e else None)
            for e in data["sweep"]]


def classify(where_list):
    c = Counter()
    for w in where_list:
        c[w.split(":", 1)[0] if not w.startswith("dp:") else "/".join(w.split("/")[:4])] += 1
    return c
