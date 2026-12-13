"""`drl review <answer files>`: a GPT reviewer reads source and Russian side by side.

The review goes to <batch>.review.md next to the answer; a translator then
applies what holds up (see prompts/fix_review.md). ask-model runs in the
background per batch, in read-only mode.
"""
from __future__ import annotations

import json
import os
import subprocess

from . import batches as BT
from . import paths

PROMPT = """You review a Russian translation of player-facing text from the Minecraft adventure map
"Drehmal: APOTHEOSIS" (fantasy; gods called Aspects, the fallen Avsohm empire, ancient languages).
The reader is a Russian player who does not read English. The translation follows a style guide:
characters and hints address the player with «ты»; invented names are transliterated by fixed rules
and the glossary below is binding; ordinary English names are translated; «ёлочки», em dash, «ё».
Marks like ‹1› separate differently coloured pieces and must stay; § codes, %s and numbers stay.
Sign lines must be short (game limit), lore lines keep their count.

Report only real problems, most important first, one per line, in this form:
<id> | <severity: error / style> | <what is wrong, in Russian> | <suggested Russian>
Errors: wrong meaning, missed or added content, wrong glossary term, broken grammar, wrong person
or gender, untranslated English, inconsistency between lines of one text. Style: clumsy or
calque-like Russian that a native editor would rewrite. Do not report matters of taste, line
breaking, or anything that is correct. If everything is fine, reply "OK".

Glossary (English → Russian):
{glossary}

Lines (id | English | Russian):
{lines}
"""


def _flat(v):
    if v is None:
        return "∅"
    if isinstance(v, list):
        return " / ".join(_flat(x) for x in v)
    return v.replace("\n", "⏎")


def review_text(batch_path):
    with open(batch_path, encoding="utf-8") as f:
        batch = json.load(f)
    ans_path = batch_path[:-5] + ".ru.json"
    with open(ans_path, encoding="utf-8") as f:
        ans = json.load(f)
    lines = []
    for it in batch["items"]:
        if it["t"] == "item":
            if it["name"]:
                i = it["name"]["id"]
                lines.append(f"{i} | {_flat(it['name']['src'])} | {_flat(ans.get(i))}")
            for p in it["paragraphs"]:
                for x in p:
                    if "id" in x:
                        lines.append(f"{x['id']} | {_flat(x['src'])} | {_flat(ans.get(x['id']))}")
            lines.append("—")
        elif it["t"] == "wbook":
            for pg in it["pages"]:
                lines.append(f"{pg['id']} | {_flat(pg['src'])} | {_flat(ans.get(pg['id']))}")
            lines.append("—")
        else:
            lines.append(f"{it['id']} | {_flat(it['src'])} | {_flat(ans.get(it['id']))}")
    gl = "\n".join(f"{k} → {v}" for k, v in batch.get("glossary", {}).items())
    return PROMPT.format(glossary=gl or "(none in this batch)", lines="\n".join(lines))


def start_review(answer_path):
    """Run ask-model gpt in the background; returns the Popen and the output path."""
    batch_path = answer_path[:-8] + ".json"
    out = answer_path[:-8] + ".review.md"
    text = review_text(batch_path)
    f = open(out, "w", encoding="utf-8")
    name = os.path.basename(batch_path)[:-5]
    proc = subprocess.Popen(["ask-model", "gpt", "--readonly", "--title", f"drl review {name}", "-"],
                            cwd=paths.ROOT, stdin=subprocess.PIPE, stdout=f, stderr=subprocess.DEVNULL, text=True,
                            encoding="utf-8")
    proc.stdin.write(text)
    proc.stdin.close()
    return proc, out


def run_reviews(answer_paths, parallel=4, log=print):
    """Review several batches, `parallel` at a time; waits for all."""
    pending = list(answer_paths)
    running = []
    results = {}
    while pending or running:
        while pending and len(running) < parallel:
            p = pending.pop(0)
            proc, out = start_review(p)
            running.append((proc, out))
        proc, out = running.pop(0)
        code = proc.wait()
        results[out] = code
        log(f"{os.path.basename(out)}: exit {code}")
    return results


def todo(batch_path):
    """Write <batch>.todo.md: GPT findings plus check warnings (glossary, names) for the batch's ids.

    Returns the number of entries. The fix agent works from this file
    (prompts/fix_review.md).
    """
    from . import checks as C
    with open(batch_path, encoding="utf-8") as f:
        batch = json.load(f)
    ids = set()
    for it in batch["items"]:
        ids.update(BT.item_ids(it))
    lines = []
    rev = batch_path[:-5] + ".review.md"
    if os.path.exists(rev):
        with open(rev, encoding="utf-8") as f:
            found = [x.strip() for x in f if x.count("|") >= 3]
        if found:
            lines += ["## Reviewer (GPT) findings", ""] + [f"- {x}" for x in found] + [""]
    warn = [w for w in C.check_glossary() + C.check_names_in_text() if w["id"] in ids]
    if warn:
        lines += ["## Term checks", "",
                  "Each line: the English has the term, the Russian lacks the decided form. "
                  "Use the decided form unless the sentence really says something else (then leave it).", ""]
        lines += [f"- {w['id']} | {w['en']} → {w['ru']}" for w in warn] + [""]
    out = batch_path[:-5] + ".todo.md"
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return len([x for x in lines if x.startswith("- ")])


__all__ = ["review_text", "start_review", "run_reviews", "todo", "BT"]
