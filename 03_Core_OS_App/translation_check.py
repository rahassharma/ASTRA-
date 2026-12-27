"""Finds user-facing text that is not ready in all 22 languages.

    python translation_check.py          report problems (exit code 1 if there are any)
    python translation_check.py --sync   copy missing keys from the page into lang/en.json

test_translations.py runs the same checks, so a pull request with untranslated text fails.
The steps to follow are in TRANSLATIONS.md.
"""
import json
import os
import re
import sys
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
LANG = os.path.join(HERE, 'lang')
KEY = re.compile(r"""['"]((?:%s)\.[A-Za-z0-9_.]*[A-Za-z0-9_])['"]""")
# Names and abbreviations that stay in Latin script.
KEEP = re.compile(r'\{\w+\}|https?://\S+|\S+@\S+|ASTRA|IMD|eNAM|MSP|TDS|BLE|OTA|FAO|Wi-Fi|UNO R4|ET0|\bpH\b|\b[A-Z]\b|[µ°]\S+')


def read(*path):
    with open(os.path.join(HERE, *path), encoding='utf-8') as f:
        return json.load(f) if path[-1].endswith('.json') else f.read()


def languages(page):
    return re.findall(r"\{ code: '(\w+)', label:", page)


def placeholders(text):
    return sorted(re.findall(r'\{\w+\}', text))


def page_defaults(page):
    """{key: English text} for every data-i18n element and every t('key', 'English') call."""
    found = {}
    for quote in ("'", '"'):
        pattern = r"\bt\(\s*'([\w.]+)'\s*,\s*%s((?:[^%s\\]|\\.)*)%s" % (quote, quote, quote)
        for key, text in re.findall(pattern, page):
            found.setdefault(key, text.replace("\\'", "'").replace('\\"', '"'))
    for key, text in re.findall(r'data-i18n="([\w.]+)"[^>]*>([^<]+)<', page):
        found.setdefault(key, ' '.join(text.replace('&amp;', '&').split()))
    return found


def used_keys(page, server, english):
    """Keys the page or the server refers to, including the ones looked up through a table."""
    groups = '|'.join(sorted({re.escape(k.split('.')[0]) for k in english}))
    keys = set(page_defaults(page)) | set(re.findall(r'data-i18n(?:-ph)?="([\w.]+)"', page))
    keys |= {k for k in re.findall(KEY.pattern % groups, page) if not k.endswith(('.json', '.js'))}
    # translatedCropName and translatedCropCategory build their keys from the crop table.
    for name, category in re.findall(r"^\s+(\w+): \{ category: '([^']+)'", page, re.M):
        keys |= {f'crop.name.{name.lower()}', 'crop.category.' + category.lower().replace(' ', '_')}
    for code in re.findall(r'"code": "(\w+)"', server):
        keys |= {f'advisory.{code}.title', f'advisory.{code}.text'}
    keys |= {f'schedule.reason.{code}' for code in re.findall(r'"reason_code": "(\w+)"', server)}
    return keys


class _Text(HTMLParser):
    """Visible words in the page markup that carry no data-i18n key."""
    VOID = {'input', 'br', 'img', 'meta', 'link', 'hr', 'path', 'circle', 'rect', 'line', 'source'}

    def __init__(self):
        super().__init__()
        self.stack, self.found = [], set()

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append((tag, any(k.startswith('data-i18n') for k, _ in attrs)))

    def handle_endtag(self, tag):
        while self.stack:
            if self.stack.pop()[0] == tag:
                break

    def handle_data(self, data):
        text = ' '.join(data.split())
        if (re.search('[A-Za-z]{3}', KEEP.sub('', text)) and not any(keyed for _, keyed in self.stack)
                and not any(tag in ('script', 'style', 'title') for tag, _ in self.stack)):
            self.found.add(text)


def hard_coded(page):
    """English text that can never be translated, because it has no key."""
    parser = _Text()
    parser.feed(page)
    script = page[page.rindex('<script>'):]
    for text in re.findall(r'>([^<>`${}=;()|&]*[A-Za-z]{3}[^<>`${}=;()|&]*)<', script):
        text = ' '.join(text.split())
        looks_like_code = re.search(r"[\[\]]|'\s*:|:\s*'|\w\.\w", text)
        if re.search('[A-Za-z]{3}', KEEP.sub('', text)) and not looks_like_code:
            parser.found.add(text)
    return parser.found


def wrong_script(text):
    """Mostly Latin letters in a language that is not written in Latin script."""
    text = KEEP.sub('', text)
    latin = len(re.findall('[A-Za-z]', text))
    return latin > 12 and latin > len(re.findall(r'[^\W\d_A-Za-z]', text))


def problems():
    page, server, english = read('Core_UI.html'), read('astra_backend.py'), read('lang', 'en.json')
    known = read('lang', 'known_gaps.json')
    out = [f'en: no English text for {k}' for k in sorted(used_keys(page, server, english) - set(english))]
    out += [f'page: text without a translation key: {t!r}' for t in sorted(hard_coded(page) - set(known['no_key']))]
    for code in languages(page):
        if code == 'en':
            continue
        words = read('lang', f'{code}.json')
        out += [f'{code}: missing {k}' for k in sorted(set(english) - set(words))]
        out += [f'{code}: unknown key {k}' for k in sorted(set(words) - set(english))]
        for key in sorted(set(english) & set(words)):
            if not words[key].strip():
                out.append(f'{code}: empty {key}')
            elif placeholders(words[key]) != placeholders(english[key]):
                out.append(f'{code}: {key} must keep {placeholders(english[key])}')
            elif wrong_script(words[key]) and key not in known['not_translated'].get(code, []):
                out.append(f'{code}: {key} is still in Latin script')
    return out


def sync():
    page, english = read('Core_UI.html'), read('lang', 'en.json')
    added = {k: v for k, v in page_defaults(page).items() if k not in english}
    english.update(added)
    with open(os.path.join(LANG, 'en.json'), 'w', encoding='utf-8') as f:
        json.dump(english, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(f'{len(added)} keys added to en.json:', *added, sep='\n  ')


if __name__ == '__main__':
    if sys.argv[1:] == ['--sync']:
        sync()
    elif sys.argv[1:]:
        raise SystemExit(__doc__)
    else:
        found = problems()
        known = read('lang', 'known_gaps.json')
        print('\n'.join(found) or 'No new gaps.')
        print(f"Older gaps still open (lang/known_gaps.json): {len(known['no_key'])} texts without a key, "
              f"{sum(map(len, known['not_translated'].values()))} phrases still in Latin script.")
        raise SystemExit(bool(found))
