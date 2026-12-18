"""Fieldnote advisory PDF smoke and pagination tests."""
import unittest
from advisory_report_pdf import render


class AdvisoryPdfTests(unittest.TestCase):
    def test_empty_report_is_pdf(self):
        pdf = render([], [])
        self.assertTrue(pdf.startswith(b'%PDF-'))
        self.assertIn(b'%%EOF', pdf)

    def test_large_and_untrusted_advisories_render(self):
        farm = {'id': 'farm-1', 'name': 'North <Field>'}
        advice = [{'farm': 'farm-1', 'crop': 'Wheat', 'message': '<b>Test</b> & ' + 'water ' * 350,
                   'issued': 1766000000} for _ in range(20)]
        pdf = render([farm], advice, 'ASTRA-003')
        self.assertTrue(pdf.startswith(b'%PDF-'))
        self.assertGreater(pdf.count(b'/Type /Page\n'), 1)

if __name__ == '__main__':
    unittest.main()
