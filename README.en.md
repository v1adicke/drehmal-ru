# Drehmal: APOTHEOSIS — Russian translation

An unofficial Russian translation of the Minecraft map [Drehmal: APOTHEOSIS](https://www.drehmal.net/) **2.2.2f** (Java **1.20.1**, Fabric): signs, books, dialogue, items, advancements, chat, titles, boss bars, holographic text panels (redrawn in Russian), splash lines and sound subtitles.

The map itself is not in this repository. The tool takes the official map (from the authors' servers, or files you already have) and translates it on your own machine.

## Install

1. Install Drehmal the official way (the Drehmal 2.2.2f modpack on Modrinth, or the official Drehmal installer) and close the game.
2. Run one line:
   - Windows (PowerShell): `irm https://github.com/v1adicke/drehmal-ru/releases/latest/download/install.ps1 | iex`
   - Linux, macOS: `curl -LsSf https://github.com/v1adicke/drehmal-ru/releases/latest/download/install.sh | sh`
3. The tool finds the game folder, lists the Drehmal saves and asks whether to translate one of them or make a new Russian save. It also builds the overlay resource pack and sets `lang:ru_ru` in `options.txt`.

Running the same line again updates the translation; `--restore` undoes the last run. The tool speaks Russian; `--help` lists the options. Python and [uv](https://github.com/astral-sh/uv) go into the tool's own data folder; `PATH` is not changed.

## How it was made and tested

The translation was made with language models (Claude by Anthropic translated, GPT by OpenAI reviewed every batch) following a shared glossary and style guide, with automated checks for fit, markup and name consistency; errors found while playing the map are fixed as they come up. It has been played on Linux. On Windows and macOS it is checked only by automated installs in GitHub Actions that compare a content fingerprint with the reference build.

## Rights

The map, its text, assets and names belong to [Drehmal Team](https://www.drehmal.net/); this translation is unofficial and free. Code: MIT ([LICENSE](LICENSE)). The Russian translation in `l10n/`: CC BY-NC-SA 4.0 ([LICENSE-TRANSLATION](LICENSE-TRANSLATION)). See [CREDITS.md](CREDITS.md). Not affiliated with Mojang or Microsoft.
