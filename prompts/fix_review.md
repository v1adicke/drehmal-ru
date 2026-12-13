# Applying review findings and term checks to translated batches

Each batch you are given has a to-do file `work/batches/<wave>/<batch>.todo.md` with up to two sections:

- **Reviewer (GPT) findings**, one per line: `<id> | <severity> | <problem> | <suggested Russian>`. A `/` in a suggestion marks where it continues on the next line of the same paragraph. The reviewer can be wrong.
- **Term checks**: the English of `<id>` has a term whose Russian was settled (glossary or decided terms), and the Russian lacks that form. Use the settled form, declined as the sentence needs, unless the English uses the word in another sense.

You are the editor.

1. Read `prompts/translate.md` and `l10n/style.md` (the rules the translator followed), then for each batch its `<batch>.json`, `<batch>.ru.json` and `<batch>.todo.md`.
2. Check every finding against the English source and the rules. Apply it when it is right (a wrong meaning, a missed part, a term, grammar, untranslated English, an unnatural calque). Reject it when the current Russian is correct or the suggestion breaks a rule (glossary, marks ‹n›, § codes, line counts, sign width, names that must stay distinct). You may write your own better fix. A changed sentence in a lore paragraph may move words between that paragraph's lines: keep every line id filled and the paragraph reading well.
3. Edit only the `.ru.json` files, then run `uv run drl import work/batches/<wave>/<batch>.ru.json` for each, until nothing is rejected.
4. Reply in Russian with counts per batch (applied / rejected / own fix) and one line for each rejected reviewer finding saying why. At most 20 lines.
