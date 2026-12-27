"""Crop ranking, seasons and sunlight: rules, edge cases and the HTTP answer. No network."""
import contextlib
import datetime
import http.client
import io
import json
import math
import os
import re
import shutil
import subprocess
import threading
import unittest
from unittest.mock import patch

import astra_backend as api
import crop_decision as cd
import sunlight

HERE = os.path.dirname(os.path.abspath(__file__))
JUNE = datetime.date(2026, 6, 20)
NOVEMBER = datetime.date(2026, 11, 10)
GOOD = dict(soil_ec=900, current_moisture=40, current_temp=24, current_soil_temp=20, sowing_date=NOVEMBER)


def rank(**changes):
    with contextlib.redirect_stdout(io.StringIO()), \
         patch.object(api.ml_engine, 'get_yield_predictor', side_effect=ValueError('baseline')), \
         patch.object(api.ml_engine, 'get_price_forecaster', side_effect=ValueError('baseline')):
        return api.CropPlanningSimplexSolver.optimize_farm_allocation(**dict(GOOD, **changes))


def pick(rows, crop):
    return next(r for r in rows if r['crop_key'] == crop)


def codes(row):
    return [f['code'] for f in row['decision']['failures']]


class Explanation(unittest.TestCase):
    def test_weights_total_100(self):
        self.assertEqual(sum(cd.WEIGHTS.values()), 100)

    def test_points_add_up_to_the_score_for_every_crop(self):
        for extra in ({}, dict(soil_ph=7, tested_npk=dict(n=200, p=12, k=150)), dict(current_soil_temp=None)):
            for row in rank(**extra):
                d = row['decision']
                self.assertAlmostEqual(sum(f['points'] for f in d['factors']), d['score'], delta=0.5)
                self.assertAlmostEqual(sum(f['max_points'] for f in d['factors']), 100, delta=0.5)
                self.assertEqual({f['factor'] for f in d['factors']}, set(cd.WEIGHTS))

    def test_unmeasured_factors_are_left_out_not_guessed(self):
        d = rank()[0]['decision']
        missing = {f['factor']: f for f in d['factors'] if f['evidence'] == 'missing'}
        self.assertEqual(set(missing), {'ph', 'nutrients'})
        self.assertTrue(all(f['value'] is None and f['max_points'] == 0 for f in missing.values()))
        self.assertEqual(d['evidence_pct'], 80)

    def test_a_score_does_not_depend_on_which_other_crops_pass(self):
        alone = {'wheat': api.CROP_AGMARKNET_DATABASE['wheat'], 'tomato': api.CROP_AGMARKNET_DATABASE['tomato']}
        refs = cd.references(api.CROP_AGMARKNET_DATABASE)
        full = pick(rank(), 'wheat')['decision']['score']
        with patch.object(api, 'CROP_AGMARKNET_DATABASE', alone), patch.object(cd, 'references', return_value=refs):
            self.assertEqual(pick(rank(), 'wheat')['decision']['score'], full)

    def test_good_price_cannot_rescue_a_crop_outside_its_limits(self):
        rows = rank(soil_ec=1500, mandi_prices={'Onion': {'modal_price': 12000, 'market': 'M'}})
        onion = pick(rows, 'onion')
        self.assertIn('salinity_exceeds_limit', codes(onion))
        self.assertEqual(onion['pareto_score'], 0)
        self.assertGreater(rows.index(onion), max(i for i, r in enumerate(rows) if not r['rejection_reason']))

    def test_ranking_order(self):
        rows = rank()
        good = [r['decision']['score'] for r in rows if r['decision']['status'] == 'recommended']
        self.assertGreater(len(good), 3)
        self.assertEqual(good, sorted(good, reverse=True))

    def test_soil_test_changes_the_result(self):
        self.assertNotIn('ph_out_of_range', codes(pick(rank(), 'wheat')))
        self.assertIn('ph_out_of_range', codes(pick(rank(soil_ph=9.0), 'wheat')))
        poor = pick(rank(tested_npk=dict(n=50, p=3, k=40)), 'wheat')['decision']
        rich = pick(rank(tested_npk=dict(n=600, p=30, k=300)), 'wheat')['decision']
        self.assertLess(poor['score'], rich['score'])


class BadReadings(unittest.TestCase):
    def test_unplugged_or_impossible_values_count_as_missing(self):
        for value in (-127, 85, float('nan'), float('inf'), 'abc', None, True, [], ''):
            self.assertIsNone(cd.usable('soil_temp', value), value)
        self.assertEqual(cd.usable('soil_temp', '21.5'), 21.5)

    def test_one_missing_sensor_still_gives_a_ranking(self):
        row = rank(current_soil_temp=-127)[0]
        self.assertEqual(row['decision']['status'], 'recommended')
        self.assertEqual(row['decision']['evidence_pct'], 70)

    def test_too_few_sensors_recommends_nothing(self):
        for bad in (dict(current_moisture=None, soil_ec=None, current_soil_temp=None),
                    dict(current_moisture=0, soil_ec=0, current_soil_temp=0),  # nothing has reported yet
                    dict(soil_ec=0, current_soil_temp=-127)):
            rows = rank(**bad)
            self.assertTrue(all(r['rejection_code'] == 'insufficient_data' for r in rows), bad)
            self.assertTrue(all(r['near_miss'] is None for r in rows))

    def test_partial_soil_test_is_not_scored(self):
        d = rank(tested_npk=dict(n=200, p=None, k=100))[0]['decision']
        self.assertEqual(next(f for f in d['factors'] if f['factor'] == 'nutrients')['evidence'], 'missing')

    def test_unit_mistake_in_a_mandi_price_is_ignored(self):
        for price in (22.75, 0, 227500, None):
            row = pick(rank(mandi_prices={'Wheat': {'modal_price': price, 'market': 'M'}}), 'wheat')
            self.assertNotEqual(row['price_source'], 'LIVE', price)
        self.assertEqual(pick(rank(mandi_prices={'Wheat': {'modal_price': 2500, 'market': 'M'}}), 'wheat')['price_source'], 'LIVE')

    def test_score_stays_in_range_at_extremes(self):
        for moisture in (0, 1, 50, 100):
            for temp in (-10, 0, 25, 55):
                for ec in (1, 500, 20000):
                    for row in rank(current_moisture=moisture, current_soil_temp=temp, soil_ec=ec):
                        d = row['decision']
                        self.assertTrue(0 <= d['score'] <= 100 and 0 <= row['soil_fitness'] <= 1)

    def test_near_miss_only_for_problems_a_farmer_can_fix_now(self):
        dry = pick(rank(current_moisture=3), 'wheat')
        self.assertEqual(dry['near_miss']['blocking_factors'], ['moisture_out_of_range'])
        self.assertGreater(dry['near_miss']['projected_soil_fitness'], dry['soil_fitness'])
        self.assertIsNone(pick(rank(current_moisture=3, sowing_date=JUNE), 'wheat')['near_miss'])


class Season(unittest.TestCase):
    def test_out_of_season_is_enforced_by_the_server(self):
        wheat = pick(rank(sowing_date=JUNE), 'wheat')
        self.assertEqual(wheat['rejection_code'], 'out_of_season')
        self.assertEqual(wheat['pareto_score'], 0)
        self.assertGreater(wheat['soil_fitness'], 0.5)  # an already growing crop keeps its soil score

    def test_edges_of_the_window(self):
        fit = lambda m, d, crop='gram', state='': cd.season_fit(crop, datetime.date(2026, m, d), state)
        self.assertEqual([fit(9, 15), fit(9, 16), fit(9, 30), fit(10, 1), fit(11, 30), fit(12, 1), fit(12, 15), fit(12, 16)],
                         [0.0, 0.5, 0.5, 1.0, 1.0, 0.5, 0.5, 0.0])

    def test_year_end_and_leap_day(self):
        self.assertEqual(cd.season_fit('wheat', datetime.date(2027, 1, 5)), 0.5)
        self.assertEqual(cd.season_fit('tomato', datetime.date(2026, 12, 25)), 0.5)
        self.assertEqual(cd.season_fit('sugarcane', datetime.date(2028, 2, 29)), 1.0)

    def test_second_crop_only_in_states_that_grow_it(self):
        december = datetime.date(2026, 12, 27)
        self.assertEqual(cd.season_fit('groundnut', december, 'Gujarat'), 1.0)
        self.assertEqual(cd.season_fit('groundnut', december, 'Jammu and Kashmir'), 0.0)
        self.assertEqual(cd.season_fit('rice', december, 'Tamil Nadu'), 1.0)

    def test_unknown_crop_has_unknown_season(self):
        self.assertIsNone(cd.season_fit('saffron', JUNE))

    def test_edge_of_season_is_a_caution_below_in_season_crops(self):
        rows = rank(sowing_date=datetime.date(2026, 12, 27))
        status = [r['decision']['status'] for r in rows]
        self.assertIn('caution', status)
        self.assertLess(max(i for i, s in enumerate(status) if s == 'recommended'), status.index('caution'))

    def test_every_ranked_crop_has_a_calendar(self):
        self.assertFalse(set(api.CROP_AGMARKNET_DATABASE) - set(cd.SOWING_MONTHS))
        for months in cd.SOWING_MONTHS.values():
            self.assertTrue(months and all(1 <= m <= 12 for m in months))

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_the_web_page_uses_the_same_calendar(self):
        with open(os.path.join(HERE, 'Core_UI.html'), encoding='utf-8') as f:
            page = f.read()
        block = re.search(r'// SEASON-START.*?// SEASON-END', page, re.S)[0]
        crops = [c for c in cd.SOWING_MONTHS if c != 'sunflower']  # the page does not offer sunflower
        names = {'gram': 'Chickpea', 'pigeonpea': 'PigeonPea'}
        states = ['', 'Tamil Nadu', 'Bihar', 'Jammu and Kashmir', 'Gujarat', 'Punjab', 'Karnataka']
        script = block + '''
          const out = [];
          for (const s of %s) for (const c of %s) for (let d = 0; d < 365; d++)
            out.push(seasonFit(c, new Date(2027, 0, 1 + d, 12), s));
          console.log(JSON.stringify(out));''' % (json.dumps(states), json.dumps([names.get(c, c.capitalize()) for c in crops]))
        got = json.loads(subprocess.run(['node', '-'], input=script, capture_output=True, text=True, check=True).stdout)
        start = datetime.date(2027, 1, 1)
        want = [cd.season_fit(c, start + datetime.timedelta(days=d), s) for s in states for c in crops for d in range(365)]
        self.assertEqual(got, want)


class Sunlight(unittest.TestCase):
    LAT, LON = 32.73, 74.87
    NOON = datetime.datetime(2026, 6, 21, 7, 0, tzinfo=datetime.timezone.utc).timestamp()  # 12:30 IST

    def clearness(self, samples, usual=0.8, now=None):
        return sunlight.sky_clearness(samples, now or self.NOON, self.LAT, self.LON, usual)

    def test_sun_position(self):
        self.assertAlmostEqual(sunlight.sun_height(self.NOON, self.LAT, self.LON), 0.985, delta=0.02)
        self.assertLess(sunlight.sun_height(self.NOON - 12 * 3600, self.LAT, self.LON), 0)

    def test_no_sensor_night_and_bad_samples_change_nothing(self):
        midnight = self.NOON - 12 * 3600
        for samples in ([], None, 'x', [{}], [{'t': self.NOON, 'lux': 0}], [{'t': self.NOON, 'lux': -5}],
                        [{'t': self.NOON, 'lux': float('nan')}], [{'t': midnight, 'lux': 300}],
                        [{'t': self.NOON - 2 * 86400, 'lux': 9000}], [{'t': self.NOON + 9999, 'lux': 9000}]):
            self.assertEqual(self.clearness(samples), {'clearness': 0.8, 'readings': 0, 'used': False}, samples)

    def test_sensor_ceiling_counts_as_clear_sky(self):
        many = [{'t': self.NOON - i * 600, 'lux': 54612} for i in range(12)]
        self.assertGreater(self.clearness(many)['clearness'], 0.95)

    def test_one_cloudy_reading_moves_it_less_than_a_cloudy_day(self):
        one = self.clearness([{'t': self.NOON, 'lux': 8000}])['clearness']
        day = self.clearness([{'t': self.NOON - i * 600, 'lux': 8000} for i in range(12)])['clearness']
        self.assertTrue(0.8 > one > day > 0.25)

    def test_brighter_sky_needs_more_water(self):
        et0 = [api.PenmanMonteithEngine.compute_full_penman_monteith(35, 25, 30, 70, 45, 2.1, sky_clearness=c)['et0_mm_day']
               for c in (0.3, 0.6, 1.0)]
        self.assertEqual(et0, sorted(et0))
        self.assertGreater(et0[2], et0[0] * 1.3)


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = [patch.object(api, 'get_all_district_mandi_prices', return_value={}),
                       patch.object(api, 'get_aws_current_conditions', return_value=({}, {})),
                       patch.object(api, 'ACTIVE_SESSION', None)]
        for p in cls.patches:
            p.start()
        cls.ready = api._STARTUP_READY.is_set()
        api._STARTUP_READY.set()
        cls.server = api.ReusableHTTPServer(('127.0.0.1', 0), api.MasterASTRABackendHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if not cls.ready:
            api._STARTUP_READY.clear()
        for p in cls.patches:
            p.stop()

    def ask(self, **body):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=60)
        connection.request('POST', '/api/compute-full-advisory', json.dumps(body), {'Content-Type': 'application/json'})
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        self.assertEqual(response.status, 200, data)
        return data

    def test_profile_average_ranks_crops_and_unplugged_probe_is_survived(self):
        data = self.ask(raw_moisture=90, soil_temp=-127, air_temp=24, humidity=50, ec_uscm=900,
                        soil_profile={'moisture': 40, 'soil_temp': 20, 'salinity': 900, 'air_temp': 24},
                        soil_test={'ph': 6.8})
        self.assertEqual(data['decision_model']['weights'], cd.WEIGHTS)
        rows = {f['factor']: f for f in data['profitability_matrix'][0]['decision']['factors']}
        self.assertEqual((rows['moisture']['value'], rows['ph']['value']), (40, 6.8))

    def test_empty_request_recommends_nothing(self):
        data = self.ask()
        self.assertTrue(all(r['rejection_code'] == 'insufficient_data' for r in data['profitability_matrix']))

    def test_light_log_reaches_the_water_plan(self):
        body = dict(raw_moisture=30, soil_temp=25, air_temp=30, humidity=40, ec_uscm=900,
                    region_state='Jammu and Kashmir')
        self.assertFalse(self.ask(**body)['light_input']['used'])
        now = Sunlight.NOON
        water = {}
        with patch.object(api.time, 'time', return_value=now), \
             patch.object(cd, 'today_in_india', return_value=datetime.date(2026, 6, 21)):
            for lux in (6000, 54612):
                data = self.ask(**body, light_log=[{'t': now - i * 600, 'lux': lux} for i in range(12)])
                self.assertEqual(data['light_input']['readings'], 12)
                water[lux] = data['agrometeorological_metrics']['water_req_liters']
        self.assertLess(water[6000], water[54612])


if __name__ == '__main__':
    unittest.main()
