"""Crop-planning overrides use bounded declarative data and optimistic revisions."""
import sqlite3
import unittest
import model_controls as m

class ModelControlsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE crop_planning_controls (crop TEXT PRIMARY KEY, revision INTEGER, config TEXT, updated INTEGER)')
        self.addCleanup(self.db.close)
    def test_save_revision_restore_and_prediction(self):
        config = {'source':'field study', 'baseline':{'yield':40,'npk_opt':[100,50,40]},
                  'yield_model':{'type':'linear_v1','intercept':50,'coefficients':{'n_gap':-0.1,'p_gap':0,'k_gap':0,'max_temp':0,'rain_vol':0}},
                  'price_model':{'type':'constant_v1','value':2300}}
        saved=m.save(self.db,'wheat',config,0)
        self.assertEqual(saved['revision'],1)
        self.assertEqual(m.predict_yield(saved['config']['yield_model'],{'npk_opt':[100,50,40]},[80,50,40],[]),48)
        with self.assertRaises(ValueError): m.save(self.db,'wheat',config,0)
        restored=m.save(self.db,'wheat',{'baseline':{},'source':'Restore defaults'},1)
        self.assertNotIn('yield_model',restored['config'])
        self.assertEqual(m.read_all(self.db)['wheat'],restored['config'])
    def test_invalid_payloads(self):
        bad=[{'source':'x','baseline':{'ph_range':[9,2]}},
             {'source':'x','baseline':{'yield':float('nan')}},
             {'source':'x','yield_model':{'type':'pickle','path':'evil.pkl'}},
             {'source':'x','price_model':{'type':'constant_v1','value':-1}},
             {'source':'x','baseline':{'ec_min':100,'ec_limit':50}},
             {'source':'','baseline':{}}]
        for config in bad:
            with self.subTest(config=config), self.assertRaises(ValueError): m.validate(config)

if __name__ == '__main__': unittest.main()
