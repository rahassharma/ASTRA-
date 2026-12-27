"""Price model: no look-ahead, a fair baseline, and committed results that match the data."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import mandi_history
import ml_engine
import price_model


def weekly(values):
    return pd.Series(values, pd.date_range('2019-01-02', periods=len(values), freq='7D'))


def saved(name):
    with open(os.path.join(price_model.MODELS_DIR, name), encoding='utf-8') as f:
        return json.load(f)


class Backtest(unittest.TestCase):
    def test_forecasts_ignore_everything_after_the_forecast_date(self):
        rng = np.random.default_rng(1)
        prices = 1000 * np.exp(np.cumsum(rng.normal(0, .03, 200)))
        changed = prices.copy()
        cut = price_model.split(200)[1] + 5
        changed[cut + 1:] *= 3
        with patch.object(price_model, 'METHODS', ('today', 'ridge')):
            before = price_model.backtest(weekly(prices)).set_index('origin')
            after = price_model.backtest(weekly(changed)).set_index('origin')
        known = before.index <= weekly(prices).index[cut]
        self.assertGreater(known.sum(), 5)
        pd.testing.assert_frame_equal(before.loc[known, ['today', 'ridge']], after.loc[known, ['today', 'ridge']])

    def test_validation_outcomes_end_before_test_begins(self):
        with patch.object(price_model, 'METHODS', ('today',)):
            table = price_model.backtest(weekly(np.arange(1.0, 301)))
        gap = pd.Timedelta(weeks=price_model.HORIZON_WEEKS)
        self.assertLess(table[table.period == 'validation'].origin.max() + gap, table[table.period == 'test'].origin.min())

    def test_todays_price_wins_a_tie(self):
        with patch.object(price_model, 'forecast', side_effect=lambda p, m: float(p[-1])):
            result = price_model.evaluate_crop(weekly(np.arange(1.0, 301)))
        self.assertEqual(result['chosen_on_validation'], 'today')

    def test_ridge_learns_a_real_season(self):
        t = np.arange(300)
        noise = np.random.default_rng(0).normal(0, .01, 300)
        prices = 1000 * np.exp(.4 * np.sin(t * 2 * np.pi / 52.18) + noise)
        with patch.object(price_model, 'METHODS', ('today', 'ridge')):
            result = price_model.evaluate_crop(weekly(prices))
        self.assertLess(result['test_mape']['ridge'], result['test_mape']['today'] / 3)


class SingleMarkets(unittest.TestCase):
    def test_each_market_is_judged_against_its_own_later_price(self):
        dates = pd.date_range('2025-01-01', periods=5, freq='7D')
        panel = pd.DataFrame({'a': [100.0] * 4 + [110.0], 'b': [200.0] * 5, 'silent': [50.0] + [np.nan] * 4}, dates)
        table = pd.DataFrame({'origin': dates[:1], 'today': [150.0], 'ridge': [165.0]})     # ridge says +10%
        with patch.object(price_model, 'METHODS', ('today', 'ridge')):
            errors = price_model.market_errors(table, panel)
        self.assertEqual(errors, {'today': round(100 * 10 / 110 / 2, 2), 'ridge': 5.0})


class History(unittest.TestCase):
    def test_market_rename_is_one_market(self):
        self.assertEqual(mandi_history.market_key('Punjab', 'Khanna APMC'), mandi_history.market_key('Punjab', 'Khanna'))

    def test_panel_choice_ignores_dates_after_the_cutoff(self):
        dates = pd.date_range(end=mandi_history.PANEL_CUTOFF, periods=20, freq='7D').append(
            pd.date_range(mandi_history.PANEL_CUTOFF + pd.Timedelta(days=7), periods=50, freq='7D'))
        table = pd.DataFrame({'old': [1.0] * 20 + [np.nan] * 50, 'new': [np.nan] * 20 + [1.0] * 50}, dates)
        self.assertEqual(mandi_history.choose_panel(table), ['old'])

    def test_committed_prices_follow_from_the_committed_panel(self):
        for crop in mandi_history.CROPS:
            with self.subTest(crop):
                price = mandi_history.weekly_price(mandi_history.read_panel(crop))
                stored = pd.read_csv(os.path.join(price_model.DATA_DIR, f'{crop}_price_data.csv'), parse_dates=['date'])
                np.testing.assert_allclose(price.to_numpy(), stored['price'].to_numpy())
                self.assertEqual(list(price.index), list(stored['date']))


class Committed(unittest.TestCase):
    def test_baseline_error_in_the_report_matches_the_data(self):
        report = saved(price_model.REPORT_FILE)
        self.assertEqual(set(report['crops']), set(mandi_history.CROPS))
        with patch.object(price_model, 'METHODS', ('today', 'ridge')):
            for crop, expected in report['crops'].items():
                with self.subTest(crop):
                    series = price_model.load_series(os.path.join(price_model.DATA_DIR, f'{crop}_price_data.csv'))
                    got = price_model.evaluate_crop(series)
                    self.assertEqual(got['test_from'], expected['test_from'])
                    self.assertEqual(got['test_mape']['today'], expected['test_mape']['today'])
                    self.assertAlmostEqual(got['test_mape']['ridge'], expected['test_mape']['ridge'], delta=0.02)

    def test_served_method_is_the_one_validation_chose(self):
        report, served = saved(price_model.REPORT_FILE)['crops'], saved(price_model.FORECAST_FILE)['crops']
        self.assertEqual({c: r['chosen_on_validation'] for c, r in report.items()},
                         {c: r['method'] for c, r in served.items()})
        for crop, entry in served.items():
            if entry['method'] == 'today':
                self.assertEqual(entry['forecast'], entry['last_price'], crop)


class Serving(unittest.TestCase):
    CROPS = {'wheat': {'mandi_price': 1}, 'sugarcane': {'mandi_price': 340}}

    def test_uses_history_and_falls_back_to_the_baseline_without_it(self):
        forecaster = ml_engine.PriceForecaster(self.CROPS)
        self.assertEqual(forecaster.predict_price('wheat'), saved(price_model.FORECAST_FILE)['crops']['wheat']['forecast'])
        self.assertIsNone(forecaster.details('sugarcane'))
        self.assertEqual(forecaster.predict_price('sugarcane'), 340)

    def test_missing_forecast_file_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as empty, patch.object(ml_engine, 'MODELS_DIR', empty):
            self.assertEqual(ml_engine.PriceForecaster(self.CROPS).predict_price('wheat'), 1)

    def test_planner_names_the_source_of_each_price(self):
        import astra_backend as api
        forecaster = ml_engine.PriceForecaster(api.CROP_AGMARKNET_DATABASE)
        live = {'Wheat': {'modal_price': 2600.0, 'market': 'Khanna'}}
        with patch.object(api.ml_engine, 'get_yield_predictor', side_effect=ValueError('not needed')), \
             patch.object(api.ml_engine, 'get_price_forecaster', return_value=forecaster):
            rows = api.CropPlanningSimplexSolver.optimize_farm_allocation(
                soil_ph=6.5, soil_ec=1000, current_moisture=40, current_temp=22, soil_npk=[80, 50, 40], mandi_prices=live)
        priced = [r for r in rows if r['rejection_reason'] is None]
        by_crop = {r['crop_key']: r for r in priced}
        self.assertEqual(by_crop['wheat']['price_source'], 'LIVE')
        others = [r for r in priced if r['crop_key'] != 'wheat' and r['crop_key'] in mandi_history.CROPS]
        self.assertTrue(others)
        for row in others:
            self.assertEqual(row['price_source'], 'MANDI HISTORY')
            self.assertIn(forecaster.details(row['crop_key'])['as_of'], row['market_name'])
            self.assertEqual(row['yield_model_status'], 'illustrative')
        for row in priced:
            if row['crop_key'] not in mandi_history.CROPS:
                self.assertEqual(row['price_source'], 'MSP')


if __name__ == '__main__':
    unittest.main()
