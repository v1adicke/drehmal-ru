# Translating a batch of Drehmal: APOTHEOSIS text into Russian

You translate one batch of player-facing text from the Minecraft adventure map "Drehmal: APOTHEOSIS" into Russian. The reader is a Russian player who does not read English: everything they see must be natural, literary Russian that reads as if the map had been written in Russian. Work in the repository root.

## Read first

1. `l10n/style.md` — the style guide (in Russian). It is binding: address, typography, names, screen limits.
2. The batch file you were given (`work/batches/<wave>/<batch>.json`). Its `glossary` lists every glossary term that occurs in the batch with the approved Russian form and what the term is. Those forms are binding; decline them as Russian grammar requires.
3. `l10n/glossary.json`, section `translit`, for invented names that are not in the glossary: transliterate them by those rules; translate names that are ordinary English words (place names like "Highfall" became "Высокопад"). If such a name occurs often, keep your rendering consistent within the batch.

## What the batch contains

`items` is a list. Each item has a type `t`:

- `text` — one string `src` with a `role` (where it appears: `name` of an item or mob, `chat` message, `hover` tooltip, `say`, `title`, `actionbar`, `bossbar`, `lore` line, `adv_title`/`adv_desc` of an advancement, `lang` value, `track` song title, ...). `where` tells where it comes from (a function file and line, or a block position) — consecutive items from the same file are usually one scene or conversation: read them together. A `lang` item may carry `vanilla_en` and `vanilla_ru`: the official Minecraft text for the same key; the map changed the English, so adapt the official Russian wording to the map's English (keep official Minecraft terms).
- `item` — an item card: its `name` (translate it; it may be null) and its description in `paragraphs` (lists of lines). Lines with an `id` are yours to translate. Lines marked `fixed` are translated elsewhere: they are only context, do not answer them. A `fixed` line that carries `ru` is already translated: your lines are read together with that Russian, so make the paragraph join it grammatically (case, gender, punctuation). A `fixed` line without `ru` will be translated later on its own: keep your lines grammatically independent of it where you can. **Translate each paragraph as a whole and lay it out again over exactly the same number of lines** — a sentence may move from one line to the next, but every line id gets its part of the paragraph, in reading order, and no line is left empty unless its source is empty. Keep lines no wider than `max_px`.
- `sign` — a sign: `src` is its 4 lines; `null` marks a line you must not touch. Answer with a list of 4: `null` exactly where the source has `null`, a string everywhere else. Each line must fit in `max_px` pixels (90 px on a normal sign ≈ 14–15 Russian letters; 60 px on a hanging sign). You may redistribute words between the lines you are given. Spaces used for centring may be adjusted.
- `dialog` — a line spoken letter by letter; keep it about as long as the source.

## Technical marks you must keep

- `‹1›`, `‹2›`, … separate pieces of text with different colours or styles. Keep **the same marks in the same order**. Put the Russian words in the piece where they belong by meaning (the speaker's name stays in its own piece, a highlighted word stays highlighted). A piece may become empty only if its source piece was punctuation-like.
- `§` codes (`§6`, `§l`, `§k`, `§r`, …): keep every one, next to the words they colour.
- `%s`, `%1$s`, `%d`, `%%`: keep all of them.
- `\n` inside a string: keep the same number of line breaks.
- Keep as they are: function ids (`emis:animations/ring/resume`), selectors (`@e[...]`), commands, technical ids (`admin_contact`), numbers and formulas, the nicknames of the map's creators and players (Keeko100, DomeMaster, Rift, Zerdguyyy, ...).
- Fullwidth letters (`ＬＩＫＥ ＴＨＩＳ`) and small capitals (`ʟɪᴋᴇ ᴛʜɪs`) become plain uppercase Russian (`ВОТ ТАК`).
- Text under `§k` (scrambled on screen) is still translated.
- Use only characters the game font has: Russian letters, «» „“ — – … ’ and ordinary punctuation are fine; no emoji or exotic symbols that the source does not have.

## Names

An item's or mob's name identifies it to the game (textures and commands look for it), so: the same English name always gets the same Russian; two different English names never get the same Russian; keep names short. Item names: capital letter only at the start and in proper names («Рунный катализатор»).

## Measuring width

`uv run drl width "текст" "ещё строка"` prints the width in pixels as the game draws it. The import measures every line anyway, so do not measure line by line: measure only a few doubtful sign lines, all in one call.

## Fixed conventions

- Attribute lines, slot headers and rarity labels are translated by the tool (`+5 Броня`, `Урон при атаке: 10`, `Когда надето на ноги:`, `Артефакт`, `Легендарный`, `Мифический`, `Реликвия`, `Диковина`, `Работа мастера`). If one is in your batch, use the same forms.
- Numbers keep the dot as the game prints them (`0.15`).

## Your answer

Write a JSON object to `work/batches/<wave>/<batch>.ru.json` (same name as the batch, with `.ru.json`): one entry per id you were asked for — `"<id>": "<Russian>"` for `text`, `dialog`, item names and lore lines; `"<id>": [4 lines or null]` for signs. Nothing else in the file. Write valid JSON (escape `"` and `\` inside strings; `\n` for line breaks).

Work in as few steps as you can: read the batch, write the whole answer file in one go, then check it:

```
uv run drl import work/batches/<wave>/<batch>.ru.json
```

It prints how many items were accepted and rejected. If any were rejected, read `work/batches/<wave>/<batch>.rej.json` (each entry says what is wrong — missing ids, marks, codes, width in pixels), fix those answers in your `.ru.json`, and run the import again, until nothing is rejected. Also look at `<batch>.warn.json`: glossary forms you may have missed and English words left in the Russian; fix what is a real mistake (a warning about a name the glossary says to keep is fine).

Finish with a short report: how many entries you wrote, anything you were unsure about (ambiguous source, puns, names you had to invent), each in one line with its id.

## Books (wave B)

- `book` — a book & quill on a lectern or in a chest: `src` is the list of its pages. Answer with a list of exactly as many Russian pages. A page holds 14 lines of 114 px (about 18–20 Russian letters per line); a page that runs longer spills onto an extra page, which is allowed but better avoided — prefer a slightly tighter wording to a spill. Keep the page's own line breaks and its layout (headings, separators like `~~~` or `-----`, signatures).
- `wbook` — a written (signed) book: `pages` lists its pages, each with an `id`; answer each page id with its Russian page. Pages may contain marks ‹n› like other text.
- Books are letters, diaries, legends, notes and jokes written by people of the world. Keep each author's voice (a soldier's diary is not a priest's sermon), the period feel, and the humour.

## Holotexts (wave B)

- A `text` item with role `holotext` is a glowing panel in an Avsohmic facility: a log, memo, report or broadcast written by the empire's scientists, soldiers and officials. The first piece is the panel's title (shown in red); keep it short.
- The panel holds `lines` lines of `line_px` pixels (about 30 Russian letters per line) at normal size; the source's line breaks (`\n`) stay, and blank lines count. Text that runs longer is drawn in letters half as big, which is hard to read: condense the wording so it fits, without dropping content. The import warns when a panel will be drawn small and rejects text that does not fit even then.
