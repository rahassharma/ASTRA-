"""The SQL compatibility layer is an experimental test probe only."""
import unittest
from native_fleet_probe import Row, sql_parameters

class NativeProbeTests(unittest.TestCase):
    def test_parameter_conversion_and_quoting(self):
        self.assertEqual(sql_parameters("SELECT ?, '?', 'it''s ?', \"?\", '50%'"),
                         "SELECT %s, '?', 'it''s ?', \"?\", '50%%'")
        for query in ("SELECT 'unterminated",'SELECT 1 -- comment','SELECT $$x$$'):
            with self.assertRaises(ValueError):sql_parameters(query)
    def test_row_supports_index_mapping_and_iteration(self):
        row=Row(['id','value'],('one',2))
        self.assertEqual(row[0],'one');self.assertEqual(row['value'],2)
        self.assertEqual(dict(row),{'id':'one','value':2})
        self.assertEqual(tuple(row),('one',2))

if __name__=='__main__':unittest.main()
