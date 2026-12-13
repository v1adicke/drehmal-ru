# Maintaining the translation

How the translation is made, fixed and released. The player never needs any of this: `drehmal-ru` (the player's command, `drl/player.py`) builds everything from the packaged data.

## How it works

Every piece of player-facing text in the map is a *unit*: a JSON text component, a sign (four lines), a book (pages), a plain string (a lang value, a splash line, a holotext panel), keyed by `unit_key(kind, src)`, a hash of the English source. The translation memory (TM) maps unit ids to Russian; it never holds the English.

- `l10n/tm/*.jsonl` — `{id, kind, ru, batch}` rows (wave A, wave B, stat lines translated by rule in `auto.jsonl`, sound subtitles in `subtitles.jsonl`); `l10n/overrides.jsonl` — manual fixes `{id, kind, ru, note}`, they win over the TM; `l10n/keep.jsonl` — `{id, kind}` of units that stay as the map has them (internal names, the map's own language, shout-outs), which win over both. No published row repeats the English: `drl release-check` refuses a rendering equal to it.
- `l10n/ledger.jsonl` — every rendering ever shipped, `{id, kind, shipped, since}`, append-only. A save translated by an older release still holds old renderings; the ledger lets `apply` recognise them and bring them to the current one.
- `l10n/index/units.jsonl` — the slim unit index `{id, kind, roles, n, where}`; units used as names also carry `name`, the flat English name, because selectors (`@e[name=...]`) and texture rules match on it. `l10n/index/keys.json` — the lang keys the map uses.
- `l10n/holotext_panels.json` — the holotext panels: texture, font, box, unit id, run colours.
- `l10n/inputs.json` — every input pinned by hash: the three world shards, the resource pack, the four pristine datapacks, the 1.20.1 client jar, the official installer's 25 mods (with their Fabric ids).
- `l10n/expected.json` — the content fingerprint of the reference build (pristine world plus `build/ru`), tied to the TM digest; installs are compared with it.
- `l10n/glossary.json`, `l10n/style.md` — terms and the style guide every translation follows; `prompts/` — the prompts the translator and fixer agents follow.

Engines walk the map's NBT (regions, entities, `level.dat`, player files), the datapacks and the resource pack: the `Collector` gathers units, the `TMEngine` renders the TM, the `ApplyEngine` updates a save that already holds earlier renderings, leaving text the map did not write (a player's own books and signs) alone.

## Setting up

- Python 3.14 and [uv](https://github.com/astral-sh/uv); `uv sync`, then `uv run drl --help`, `uv run pytest`.
- `uv run drl fetch` downloads the official shards, the resource pack and the client jar into `downloads/` and the cache (hash-checked, resumable); `uv run drl unpack` unzips the world into `extracted/world`; `uv run drl extract` writes `work/units.jsonl` (the English of every unit, local only) and the index. `downloads/` and `extracted/` are never written after that.
- `drl.local.toml` at the repository root (git-ignored) holds machine paths for the commands that need them:

  ```toml
  launcher = "~/.local/share/PrismLauncher"     # drl install: the launcher folder
  java = "/path/to/java21/bin/java"             # drl check --only server, drl install
  vanilla_ru = "/path/to/assets/objects/95/952874e29b82ca49622119fc80809889b143d01f"  # vanilla ru_ru.json
  client_jar = "/path/to/minecraft-1.20.1-client.jar"  # optional; else the launcher's or the cache's
  ```

- The English holotext transcriptions (`l10n/holotext_src.json`) and the vanilla glossary (`l10n/glossary_vanilla.json`) stay local; `drl holo-sources <folder of the wiki's holotext pages>` and `drl/glossary.py` regenerate them. Without them the published panels and index are used as they are.

## Translating and fixing

- `drl export A|B [--only groups] [--near N]` writes batches to `work/batches/<wave>/`; a translator follows `prompts/translate.md` and runs `drl import`. `drl review` has GPT review answered batches (`*.review.md`), `drl review --todo` adds term checks (`*.todo.md`); fixes follow `prompts/fix_review.md`. `drl auto` translates formulaic stat lines by rule. `drl status` shows coverage.
- A wrong line reported by a player: `drl find "<Russian fragment>"` gives its id (and the English, when `work/units.jsonl` is there); `drl fix <id> "<new Russian>" --note "<why>"` records an override after checking markers, length and terms; given the English itself, it lists the unit in `keep.jsonl` instead. A sign line once shipped without letters ("№ 2") stays as it is: saves read such a line as locked, so `drl release-check` refuses a change to it.
- `drl build ru` writes `build/ru` (the world delta, datapacks, `Drehmal-RU.zip`); `drl check ru` runs the acceptance checks (untranslated English, glossary, logic, fit on signs and pages, integrity; `--only server` boots a local server with Java, `--accept-eula` once).
- Your own save: `drl apply --save <save>` with the world closed (`--dry-run` first), or `drl install` for a Prism-style launcher instance.

## Releasing

1. `uv run drl build ru`, `uv run drl check ru`.
2. `uv run drl release-check --record` appends the new renderings to the ledger (never edit or remove ledger rows: CI compares the ledger with the previous tag).
3. `uv run drl fingerprint --write-expected` writes `l10n/expected.json` for this translation.
4. `uv run pytest`; bump `version` in `pyproject.toml`; write `docs/releases/v<version>.md` (Russian).
5. `uv run drl release-assets --tag v<version>-rc.N` builds `dist/` for a pre-release: the wheel, `install.sh`, `install.ps1` and `drehmal-ru.cmd` with that tag, this version and the wheel's sha256, and `SHA256SUMS`. Without `--tag` the scripts point at `v<version>`. The wheel is the same in both: what the pre-release tested is what the release ships.
6. Commit and push `main`. Tag the commit `v<version>-rc.N` and push that tag alone (`git push origin refs/tags/v<version>-rc.N`; never `--all` or `--mirror`). Publish the pre-release: `gh release create v<version>-rc.N dist/* --prerelease --verify-tag --notes-file docs/releases/v<version>.md`.
7. Test the pre-release:
   - `gh workflow run e2e.yml -f tag=v<version>-rc.N`. On three systems the `player` jobs take a game folder from the official modpack, run the published line (`--new-save --mods --low-disk --verify`), run it again (0 changes), then go through a changed translation and back to `l10n/expected.json`; the `maintainer` jobs run the whole pipeline from a clean checkout.
   - The one-liner here, with an empty home folder: `curl -LsSf https://github.com/v1adicke/drehmal-ru/releases/download/v<version>-rc.N/install.sh | env -i HOME=<empty folder> PATH=/usr/bin:/bin LANG=C.UTF-8 sh -s -- --game-dir <game folder> --new-save --verify --yes`, then again with `--save "Drehmal APOTHEOSIS RU"`: 0 changes. Use the pre-release's own address: `releases/latest` skips pre-releases.
   - Someone opens the world in the game, from an instance imported from the official modpack.
   A fix means a new pre-release, `rc.N+1`, from the fixed commit.
8. Release from the commit of the last pre-release: `uv run drl release-assets` (the scripts now point at `v<version>`; the wheel in `SHA256SUMS` must equal the pre-release's), `git tag v<version> <that commit>`, push that tag alone, `gh release create v<version> dist/* --verify-tag --latest --notes-file docs/releases/v<version>.md`. Then check that `releases/latest/download/install.sh` is the new one, run the one-liner from the README once more and the `e2e` workflow with `v<version>`.

The one-liner always fetches `install.sh`/`install.ps1` of the latest release, which hold that release's version and wheel hash; the wheel holds the translation, so a player's second run is the update.

## Tests

- `uv run pytest` — everything; tests that need the real map skip without `extracted/` and `work/`. A synthetic map (`tests/synth.py`) covers the player's paths: new save, update, ledger, backups and restore, interrupted install, options.txt, mods, discovery, downloads, safe unzip. `tests/test_lock_java.py` needs a JDK. `tests/test_hygiene.py` keeps machine paths, addresses, internal notes, map files and English source rows out of the repository.
- `ci.yml` runs the tests on Linux, Windows and macOS on every push. `e2e.yml` (manual) does what a player does on the three systems with the real map, and the maintainer pipeline from a clean checkout.
