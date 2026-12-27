"""Fails when user-facing text is not ready in every language. See TRANSLATIONS.md."""
import re
import unittest

import crop_decision
import translation_check as check


class Translations(unittest.TestCase):
    def test_everything_is_translated(self):
        self.assertEqual(check.problems(), [])

    def test_every_crop_limit_has_a_translated_sentence(self):
        page = check.read('Core_UI.html')
        source = check.read('crop_decision.py')
        codes = set(re.findall(r'fail\("(\w+)"|"(\w+_out_of_range)"', source))
        codes = {a or b for a, b in codes} - {'out_of_season'}  # built from x.se_title + x.se_sow
        self.assertGreater(len(codes), 5)
        for code in codes:
            self.assertRegex(page, r"\b%s: '(rejection|cd)\." % code)
        for factor in crop_decision.WEIGHTS:
            self.assertRegex(page, r"\b%s: \(\) => t\('" % factor)

    def test_every_watering_reason_has_a_translated_sentence(self):
        page, server = check.read('Core_UI.html'), check.read('astra_backend.py')
        calls = re.findall(r'self\._record_decision\(.*', server)
        codes = [re.search(r', [\d.a-z]+, "(\w+)"(.*)\)$', c) for c in calls]
        self.assertTrue(calls and all(codes), 'every watering decision needs a reason code')
        english = check.read('lang', 'en.json')
        for code, params in (c.groups() for c in codes):
            self.assertIn(f"t('watering.r_{code}'", page)
            sent = sorted('{%s}' % p for p in re.findall(r'(\w+)=', params))
            self.assertEqual(check.placeholders(english[f'watering.r_{code}']), sent, code)

    def test_every_language_has_twelve_months(self):
        for code in check.languages(check.read('Core_UI.html')):
            months = check.read('lang', f'{code}.json')['ui.months'].split(',')
            self.assertEqual(len([m for m in months if m.strip()]), 12, code)

    def test_gaps_are_noticed(self):
        page = '<p>Plain words</p><b data-i18n="a.b">Known words</b><script>x = `<i>More words</i>${t(\'a.c\', \'New\')}`</script>'
        self.assertEqual(check.hard_coded(page), {'Plain words', 'More words'})
        self.assertEqual(check.page_defaults(page), {'a.b': 'Known words', 'a.c': 'New'})
        self.assertTrue(check.wrong_script('Reset only when needed'))
        self.assertFalse(check.wrong_script('ASTRA में pH सेंसर नहीं है'))

    def test_known_gaps_only_shrink(self):
        known = check.read('lang', 'known_gaps.json')
        page_text = check.hard_coded(check.read('Core_UI.html'))
        self.assertEqual(sorted(set(known['no_key']) - page_text), [], 'fixed: remove from known_gaps.json')
        for code, keys in known['not_translated'].items():
            words = check.read('lang', f'{code}.json')
            fixed = [k for k in keys if not check.wrong_script(words[k])]
            self.assertEqual(fixed, [], f'{code} fixed: remove from known_gaps.json')


if __name__ == '__main__':
    unittest.main()
