"""Mandi price forecasting on recorded prices, with an honest baseline.

Input: data/<crop>_price_data.csv, one row per week with columns date,price
(see mandi_history.py for how those files are built and where they come from).

The forecast is the price four weeks ahead. Three methods compete:
  today   the last known price, unchanged (the baseline)
  arima   ARIMA(1,1,1) on log price, the specification ASTRA already used
  ridge   ridge regression on recent changes, distance from the yearly mean,
          season, and the same four weeks one year earlier

For each crop the method is chosen on a validation period, then scored once on
later dates that played no part in the choice. Every forecast is refitted using
only prices known on the day it is made.

Reproduce the comparison:   python price_model.py --evaluate
Refit the served forecasts: python price_model.py --train
"""
import argparse
import json
import math
import os
import warnings

import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'data')
MODELS_DIR = os.path.join(BASE, 'models')
FORECAST_FILE = 'price_forecasts.json'
REPORT_FILE = 'price_evaluation.json'

HORIZON_WEEKS = 4
MIN_HISTORY_WEEKS = 78      # ridge needs a year of lags plus something to fit
ARIMA_WINDOW_WEEKS = 156
VALIDATION_SHARE = 0.2      # of the weeks after MIN_HISTORY_WEEKS
TEST_SHARE = 0.3            # the latest weeks
METHODS = ('today', 'arima', 'ridge')


def load_series(path):
    """Weekly price series on a regular grid; gaps of up to four weeks are carried forward."""
    frame = pd.read_csv(path, parse_dates=['date'])
    series = frame.set_index('date')['price'].astype(float).sort_index()
    if series.index.has_duplicates or not (series > 0).all():
        raise ValueError(f'{path}: dates must be unique and prices positive.')
    series = series.resample('168h', origin=series.index[0]).last()
    return series.ffill(limit=4)


def _features(logs):
    """One row per week, using only that week and earlier."""
    n = len(logs)
    s = pd.Series(logs)
    out = pd.DataFrame({
        'd1': s - s.shift(1),
        'd4': s - s.shift(4),
        'd13': s - s.shift(13),
        'from_mean': s - s.rolling(52, min_periods=40).mean(),
        # What the same four weeks did last year: known at the forecast date.
        'last_year': s.shift(52 - HORIZON_WEEKS) - s.shift(52),
    })
    week = np.arange(n) * 2 * math.pi / 52.18
    out['sin'], out['cos'] = np.sin(week), np.cos(week)
    return out.to_numpy()


def _ridge(logs):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    x = _features(logs)
    y = np.full(len(logs), np.nan)
    y[:-HORIZON_WEEKS] = logs[HORIZON_WEEKS:] - logs[:-HORIZON_WEEKS]
    ok = np.isfinite(x).all(axis=1) & np.isfinite(y)
    if ok.sum() < 20 or not np.isfinite(x[-1]).all():
        raise ValueError('Not enough history for ridge.')
    model = make_pipeline(StandardScaler(), Ridge(alpha=10.0)).fit(x[ok], y[ok])
    return logs[-1] + float(model.predict(x[-1:])[0])


def _arima(logs):
    from statsmodels.tsa.arima.model import ARIMA
    window = logs[-ARIMA_WINDOW_WEEKS:]
    window = window[np.isfinite(window)]
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return float(ARIMA(window, order=(1, 1, 1)).fit().forecast(HORIZON_WEEKS)[-1])


def forecast(prices, method):
    """Price HORIZON_WEEKS after the last element of `prices`. Uses nothing else."""
    prices = np.asarray(prices, dtype=float)
    if not np.isfinite(prices[-1]):
        raise ValueError('The latest price is missing.')
    if method == 'today':
        return float(prices[-1])
    logs = np.log(prices)
    return float(math.exp({'arima': _arima, 'ridge': _ridge}[method](logs)))


def split(n):
    """(first validation origin, first test origin). Validation targets end before test begins."""
    usable = n - MIN_HISTORY_WEEKS
    if usable < 60:
        raise ValueError(f'{n} weeks is too short to hold out later dates.')
    test = n - int(usable * TEST_SHARE)
    return test - HORIZON_WEEKS - int(usable * VALIDATION_SHARE), test


def market_errors(table, panel):
    """The same forecasts judged in single markets, as mean absolute % error.

    Each method's predicted change is applied to a market's own price and compared
    with that market's own price four weeks later. Unlike the crop-wide median, this
    cannot be flattered by noise from which markets happened to report.
    """
    later = panel.shift(-HORIZON_WEEKS)
    errors = {m: [] for m in METHODS}
    for _, row in table.iterrows():
        now, then = panel.loc[row['origin']], later.loc[row['origin']]
        both = now.notna() & then.notna()
        for m in METHODS:
            errors[m].append((100 * (now[both] * row[m] / row['today'] - then[both]).abs() / then[both]).to_numpy())
    return {m: round(float(np.concatenate(e).mean()), 2) for m, e in errors.items()}


def backtest(series):
    """Every method's forecast from every weekly origin in validation and test."""
    prices = series.to_numpy()
    start_val, start_test = split(len(prices))
    rows = []
    for i in range(start_val, len(prices) - HORIZON_WEEKS):
        actual = prices[i + HORIZON_WEEKS]
        if i < start_test and i + HORIZON_WEEKS >= start_test:
            continue  # its outcome falls in the test period
        if not (np.isfinite(prices[i]) and np.isfinite(actual)):
            continue
        row = {'origin': series.index[i], 'period': 'test' if i >= start_test else 'validation',
               'actual': actual}
        for method in METHODS:
            try:
                row[method] = forecast(prices[:i + 1], method)
            except (ValueError, np.linalg.LinAlgError):
                row[method] = float(prices[i])  # what serving would fall back to
        rows.append(row)
    return pd.DataFrame(rows)


def _mape(frame, method):
    return float((100 * (frame[method] - frame['actual']).abs() / frame['actual']).mean())


def evaluate_crop(series, panel=None):
    table = backtest(series)
    val, test = table[table.period == 'validation'], table[table.period == 'test']
    chosen = min(METHODS, key=lambda m: _mape(val, m))  # ties go to 'today'
    result = {
        'weeks': int(series.notna().sum()),
        'first_date': str(series.index[0].date()), 'last_date': str(series.index[-1].date()),
        'test_from': str(test.origin.iloc[0].date()), 'test_forecasts': len(test),
        'chosen_on_validation': chosen,
        'validation_mape': {m: round(_mape(val, m), 2) for m in METHODS},
        'test_mape': {m: round(_mape(test, m), 2) for m in METHODS},
        'test_mape_chosen': round(_mape(test, chosen), 2),
    }
    if panel is not None:
        result['test_mape_single_markets'] = market_errors(test, panel)
    return result


def summarize(crops):
    """Unweighted mean over crops, so no crop dominates through its price level."""
    mean = lambda f: round(float(np.mean([f(c) for c in crops.values()])), 2)
    result = {
        'crops': len(crops),
        'test_mape': {m: mean(lambda c: c['test_mape'][m]) for m in METHODS},
        'test_mape_chosen': mean(lambda c: c['test_mape_chosen']),
        'crops_where_beats_today': {m: sum(c['test_mape'][m] < c['test_mape']['today'] for c in crops.values())
                                    for m in METHODS[1:]},
        'crops_where_chosen_beats_today': sum(c['test_mape_chosen'] < c['test_mape']['today'] for c in crops.values()),
    }
    single = 'test_mape_single_markets'
    if all(single in c for c in crops.values()):
        result[single] = {m: mean(lambda c: c[single][m]) for m in METHODS}
        result[single + '_chosen'] = mean(lambda c: c[single][c['chosen_on_validation']])
    return result


def available(crop_keys, data_dir=DATA_DIR):
    paths = {k: os.path.join(data_dir, f'{k}_price_data.csv') for k in crop_keys}
    return {k: p for k, p in paths.items() if os.path.isfile(p)}


def evaluate(crop_keys, data_dir=DATA_DIR, jobs=-1):
    from joblib import Parallel, delayed
    from mandi_history import read_panel
    paths = available(crop_keys, data_dir)
    results = Parallel(n_jobs=jobs)(delayed(evaluate_crop)(load_series(p), read_panel(c)) for c, p in paths.items())
    crops = dict(zip(paths, results))
    return {'horizon_weeks': HORIZON_WEEKS, 'summary': summarize(crops), 'crops': crops}


def train(report, data_dir=DATA_DIR):
    """Latest forecast per crop, using the method validation picked for it."""
    out = {}
    for crop, result in report['crops'].items():
        series = load_series(os.path.join(data_dir, f'{crop}_price_data.csv')).dropna()
        method = result['chosen_on_validation']
        out[crop] = {'forecast': round(forecast(series.to_numpy(), method), 2), 'method': method,
                     'last_price': float(series.iloc[-1]), 'as_of': str(series.index[-1].date())}
    return {'horizon_weeks': HORIZON_WEEKS, 'crops': out}


def _write(name, value):
    with open(os.path.join(MODELS_DIR, name), 'w', encoding='utf-8') as f:
        json.dump(value, f, indent=1)
        f.write('\n')


def _print(report):
    print(f"\nMean absolute % error, {report['horizon_weeks']} weeks ahead, held-out later dates")
    print(f"{'crop':<11}{'test from':<12}{'n':>4}{'today':>8}{'arima':>8}{'ridge':>8}  chosen on validation")
    for crop, r in report['crops'].items():
        t = r['test_mape']
        print(f"{crop:<11}{r['test_from']:<12}{r['test_forecasts']:>4}{t['today']:>8.2f}{t['arima']:>8.2f}"
              f"{t['ridge']:>8.2f}  {r['chosen_on_validation']} ({r['test_mape_chosen']:.2f})")
    s = report['summary']
    t = s['test_mape']
    print(f"{'mean':<27}{t['today']:>8.2f}{t['arima']:>8.2f}{t['ridge']:>8.2f}  chosen: {s['test_mape_chosen']:.2f}")
    print(f"Beats today's price: arima {s['crops_where_beats_today']['arima']}, ridge "
          f"{s['crops_where_beats_today']['ridge']}, chosen {s['crops_where_chosen_beats_today']} of {s['crops']} crops")
    m = s['test_mape_single_markets']
    print(f"Same forecasts judged in single markets: today {m['today']:.2f}, arima {m['arima']:.2f}, "
          f"ridge {m['ridge']:.2f}, chosen {s['test_mape_single_markets_chosen']:.2f}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--evaluate', action='store_true', help='print the comparison, change nothing')
    parser.add_argument('--train', action='store_true', help='re-evaluate, then save the report and the served forecasts')
    args = parser.parse_args()
    if not (args.evaluate or args.train):
        parser.error('choose --evaluate or --train')
    from mandi_history import CROPS
    result = evaluate(CROPS)
    _print(result)
    if args.train:
        _write(REPORT_FILE, result)
        _write(FORECAST_FILE, train(result))
        print(f'Saved {REPORT_FILE} and {FORECAST_FILE} in models/')
