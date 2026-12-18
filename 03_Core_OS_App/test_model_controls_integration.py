"""Control application in crop planning without network, hardware or real models."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import astra_backend as api
from fleet import Fleet
import model_controls

class PlannerControlsIntegration(unittest.TestCase):
    def test_explicit_model_and_baseline_affect_planner(self):
        with tempfile.TemporaryDirectory() as d:
            fleet=Fleet(Path(d)/'fleet.db')
            config={'source':'test data','baseline':{'npk_opt':[100,50,40]},
                    'yield_model':{'type':'linear_v1','intercept':50,'coefficients':{'n_gap':-0.1,'p_gap':0,'k_gap':0,'max_temp':0,'rain_vol':0}},
                    'price_model':{'type':'constant_v1','value':2500}}
            with fleet.connect() as db: model_controls.save(db,'wheat',config,0)
            with patch.object(api,'FLEET',fleet), patch.object(api.ml_engine,'get_yield_predictor',side_effect=ValueError('no model')), patch.object(api.ml_engine,'get_price_forecaster',side_effect=ValueError('no model')):
                rows=api.CropPlanningSimplexSolver.optimize_farm_allocation(soil_ph=6.5,soil_ec=1000,current_moisture=40,current_temp=20,soil_npk=[80,50,40])
            wheat=next(r for r in rows if r['crop_key']=='wheat')
            self.assertEqual(wheat['predicted_yield_qtl_ha'],48)
            self.assertEqual(wheat['mandi_price_rs_qtl'],2450)
            self.assertEqual(wheat['price_source'],'ADMIN MODEL')
            self.assertEqual(wheat['planning_model_source'],'test data')

if __name__ == '__main__': unittest.main()
