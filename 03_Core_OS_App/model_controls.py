"""Validated non-executable crop-planning overrides; no pickle loading."""
import json
import math
import os
from pathlib import Path
import time

SCALARS = {'yield': (0, 10000), 'seeds': (0, 1e8), 'fertilizer': (0, 1e8), 'elec': (0, 1e8),
           'labor': (0, 1e8), 'kc': (0.01, 10), 'mandi_price': (0, 1e7), 'ec_limit': (0, 1e7), 'ec_min': (0, 1e7)}
RANGES = {'ph_range': (0, 14, 2), 'moisture_opt': (0, 100, 2), 'temp_opt': (-80, 100, 2), 'npk_opt': (0, 10000, 3)}
FEATURES = ('n_gap', 'p_gap', 'k_gap', 'max_temp', 'rain_vol')


def native_enabled():
    # Existing native databases need an explicit migration before the feature is used.
    return os.getenv('ASTRA_EXPERIMENTAL_NATIVE_FLEET') != '1' or os.getenv('ASTRA_ENABLE_PLANNING_CONTROLS') == '1'


def ensure_writable_storage():
    if not native_enabled():
        raise ValueError('Install the planning-controls native migration and set ASTRA_ENABLE_PLANNING_CONTROLS=1.')
    if os.getenv('RENDER') and not os.getenv('ASTRA_FLEET_POSTGRES_URL'):
        path = os.getenv('ASTRA_FLEET_DB')
        if not path or not os.path.ismount(str(Path(path).resolve().parent)):
            raise ValueError('Planning controls require PostgreSQL or a mounted persistent fleet volume; Firebase device backup does not store them.')


def numeric(value, lo, hi):
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError('A numeric value is outside the allowed range.')
    return float(value)


def validate(config):
    if not isinstance(config, dict) or set(config) - {'baseline', 'yield_model', 'price_model', 'source'}:
        raise ValueError('Unknown configuration fields.')
    baseline = config.get('baseline', {})
    if not isinstance(baseline, dict) or set(baseline) - (set(SCALARS) | set(RANGES)):
        raise ValueError('Unknown baseline field.')
    clean = {}
    for key, value in baseline.items():
        if key in SCALARS:
            clean[key] = numeric(value, *SCALARS[key])
        else:
            low, high, size = RANGES[key]
            if not isinstance(value, list) or len(value) != size:
                raise ValueError('Invalid baseline array length.')
            clean[key] = [numeric(v, low, high) for v in value]
            if size == 2 and clean[key][0] > clean[key][1]:
                raise ValueError('Range minimum exceeds maximum.')
    if 'ec_min' in clean and 'ec_limit' in clean and clean['ec_min'] > clean['ec_limit']:
        raise ValueError('EC minimum exceeds maximum.')
    source = config.get('source', '')
    if not isinstance(source, str) or not source.strip() or len(source) > 500:
        raise ValueError('Provide a source or model provenance (maximum 500 characters).')
    result = {'baseline': clean, 'source': source.strip()}
    ym = config.get('yield_model')
    if ym is not None:
        if not isinstance(ym, dict) or set(ym) != {'type', 'intercept', 'coefficients'} or ym['type'] != 'linear_v1':
            raise ValueError('Yield model must be a linear_v1 declarative model.')
        coef = ym['coefficients']
        if not isinstance(coef, dict) or set(coef) != set(FEATURES):
            raise ValueError('Yield model must specify all five documented coefficients.')
        result['yield_model'] = {'type': 'linear_v1', 'intercept': numeric(ym['intercept'], -1e6, 1e6),
                                 'coefficients': {k: numeric(coef[k], -1e4, 1e4) for k in FEATURES}}
    pm = config.get('price_model')
    if pm is not None:
        if not isinstance(pm, dict) or set(pm) != {'type', 'value'} or pm['type'] != 'constant_v1':
            raise ValueError('Price model must be a constant_v1 declarative model.')
        result['price_model'] = {'type': 'constant_v1', 'value': numeric(pm['value'], 0, 1e7)}
    return result


def read_all(db):
    return {r['crop']: json.loads(r['config']) for r in db.execute('SELECT crop,config FROM crop_planning_controls')}


def get(db, crop):
    row = db.execute('SELECT revision,config,updated FROM crop_planning_controls WHERE crop=?', (crop,)).fetchone()
    return {'revision': row['revision'], 'config': json.loads(row['config']), 'updated': row['updated']} if row else {'revision': 0, 'config': None, 'updated': None}


def save(db, crop, config, revision):
    if type(revision) is not int or revision < 0:
        raise ValueError('Invalid revision.')
    current = get(db, crop)
    if current['revision'] != revision:
        raise ValueError('Configuration changed; reload before saving.')
    clean = validate(config)
    now = int(time.time())
    # Compare both EC limits with effective defaults at API layer.
    if revision:
        updated = db.execute('UPDATE crop_planning_controls SET revision=?,config=?,updated=? WHERE crop=? AND revision=?',
                             (revision+1, json.dumps(clean, separators=(',', ':')), now, crop, revision))
        if updated.rowcount != 1:
            raise ValueError('Configuration changed; reload before saving.')
    else:
        db.execute('INSERT INTO crop_planning_controls(crop,revision,config,updated) VALUES(?,?,?,?)',
                   (crop, 1, json.dumps(clean, separators=(',', ':')), now))
    return get(db, crop)


def predict_yield(model, info, soil_npk, forecast):
    opt = info['npk_opt']
    features = {k: max(0, opt[i] - soil_npk[i]) for i, k in enumerate(FEATURES[:3])}
    features['max_temp'] = max([float(d.get('t_max_c', 25)) for d in forecast] + [25])
    features['rain_vol'] = sum(float(d.get('rain_volume_mm', 0)) for d in forecast)
    value = model['intercept'] + sum(model['coefficients'][k] * features[k] for k in FEATURES)
    return max(0.0, min(10000.0, value))
