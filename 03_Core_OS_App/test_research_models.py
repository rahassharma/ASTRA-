"""Model training data is bounded, labelled and never deserialized."""
import tempfile
import unittest
from pathlib import Path
from model_research import summarize

class SyntheticResearchTests(unittest.TestCase):
    def test_summary_and_digest(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'wheat_price_data.csv').write_text('date,price\na,10\nb,30\nc,bad\n')
            r = summarize(d, {'wheat': {}}, 'wheat', 'price')
            self.assertEqual((r['rows'], r['valid'], r['missing']), (3, 2, 1))
            self.assertEqual((r['mean'], r['median']), (20, 20))
            self.assertEqual(r['source'], 'recorded mandi prices (data.gov.in)')
            Path(d, 'rice_yield_data.csv').write_text('yield\n5\n')
            self.assertEqual(summarize(d, {'rice': {}}, 'rice', 'yield')['source'], 'synthetic training data')
            self.assertEqual(len(r['sha256']), 64)
            self.assertFalse(summarize(d, {'wheat': {}}, 'wheat', 'yield')['available'])
            with self.assertRaises(ValueError):
                summarize(d, {'wheat': {}}, '../wheat', 'price')

if __name__ == '__main__': unittest.main()
