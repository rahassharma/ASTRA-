# Changing text in ASTRA

Every edit to text a farmer can see must be ready in English and all 22 Indian languages before it
is merged. `test_translations.py` runs on every pull request and fails if anything is missing.

1. Give the text a key.
   - In markup: `<h3 data-i18n="cd.pick_title">Choose a different crop</h3>`
   - In script: `t('cd.why', 'Why this score')`
   - Use `{name}` for values. Never build a sentence by joining pieces, because word order differs.
   - The server sends a code and its values, not a sentence. The page turns the code into text.
2. Run `python translation_check.py --sync` to copy new keys into `lang/en.json`.
3. Add the key to all 22 `lang/*.json` files. If no fluent speaker wrote the translation, add the key
   to that language's list in `lang/machine_translated.json`.
4. If you change the English meaning of an existing key, update all 22 files as well. The check cannot
   see this case.
5. Run `python translation_check.py`. It must report no new gaps.
6. Ask fluent speakers to check the machine translations:
   `python translation_review.py export hi hi.csv`, then `python translation_review.py apply hi hi.csv`.

`lang/known_gaps.json` lists older text that is still in English. It may only get shorter: translate an
entry and remove it from the file. Do not add new entries.
