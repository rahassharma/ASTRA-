"""Hand machine-translated phrases to a fluent speaker, and take the checked ones back.

    python translation_review.py export doi review_doi.csv   # fill the "corrected" column
    python translation_review.py apply doi review_doi.csv

lang/machine_translated.json lists every phrase no fluent speaker has checked yet. In the CSV,
write a correction, or "ok" to accept the phrase as it is. Blank rows stay on the list.
"""
import csv
import json
import os
import re
import sys

LANG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lang')


def _read(name):
    with open(os.path.join(LANG, name), encoding='utf-8') as f:
        return json.load(f)


def _write(name, data, indent):
    with open(os.path.join(LANG, name), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
        f.write('\n')


def placeholders(text):
    return sorted(re.findall(r'\{\w+\}', text))


def export(lang, path):
    english, words = _read('en.json'), _read(f'{lang}.json')
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        rows = csv.writer(f)
        rows.writerow(['key', 'english', 'machine_translation', 'corrected'])
        rows.writerows([k, english[k], words[k], ''] for k in _read('machine_translated.json').get(lang, []))


def apply(lang, path):
    english, words, pending = _read('en.json'), _read(f'{lang}.json'), _read('machine_translated.json')
    done = set()
    with open(path, encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            key, text = row['key'], (row.get('corrected') or '').strip()
            if not text or key not in pending.get(lang, []):
                continue
            if text.lower() != 'ok':
                if placeholders(text) != placeholders(english[key]):
                    raise SystemExit(f'{key}: keep these exactly as they are: {placeholders(english[key])}')
                words[key] = (' ' if english[key].startswith(' ') else '') + text
            done.add(key)
    pending[lang] = [k for k in pending.get(lang, []) if k not in done]
    _write(f'{lang}.json', words, 2)
    _write('machine_translated.json', pending, 1)
    print(f'{lang}: {len(done)} checked, {len(pending[lang])} left')


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('export', 'apply'):
        raise SystemExit(__doc__)
    {'export': export, 'apply': apply}[sys.argv[1]](sys.argv[2], sys.argv[3])
