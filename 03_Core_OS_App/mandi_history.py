"""Build weekly mandi price history from data.gov.in. See MODEL_DATA.md for source and terms.

  DATAGOV_API_KEY=... python mandi_history.py --fetch   download (resumable, about half an hour)
  python mandi_history.py --build                       turn downloads into the CSVs in data/

Only --fetch needs the network and a (free) key. The CSVs that --build writes are
committed, so the model comparison runs without either.

One market day a week is downloaded (Wednesday). For each crop a fixed panel of
markets is chosen by how regularly they report before PANEL_CUTOFF, at most
PER_STATE from one state. The cutoff is
earlier than any date the models are tested on. The crop's price for a week is the
median over that panel, so markets entering or leaving do not look like price moves.
"""
import argparse
import csv
import datetime as dt
import gzip
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'data')
PANEL_DIR = os.path.join(DATA_DIR, 'mandi_panel')
RAW_DIR = os.environ.get('ASTRA_MANDI_RAW', os.path.join(DATA_DIR, 'mandi_raw'))
URL = 'https://api.data.gov.in/resource/35985678-0d79-46b4-9ed6-6f13308a1d24'

START, END = dt.date(2019, 1, 2), dt.date(2026, 12, 23)     # both Wednesdays
PANEL_CUTOFF = pd.Timestamp('2023-06-30')
PANEL_SIZE = 60
PER_STATE = 8               # a few states report far more regularly than the rest
MIN_SHARE = 0.25            # of the weeks before the cutoff
MIN_MARKETS = 5
CARRY_WEEKS = 3             # a market that skips a week keeps its last price this long
PAGE = 5000

# Commodity names in this dataset. Paddy was renamed during 2025-26, so both are read.
# Two ASTRA crops are absent on purpose. Sugarcane: mills buy it at a government-set
# price and the dataset holds under 3,000 records since 2002. Sunflower: only 10
# markets reported regularly and none of them in the second half of 2026.
CROPS = {
    'wheat': ['Wheat'], 'rice': ['Paddy(Dhan)(Common)', 'Paddy(Common)'], 'cotton': ['Cotton'],
    'tomato': ['Tomato'], 'maize': ['Maize'], 'potato': ['Potato'], 'mustard': ['Mustard'],
    'gram': ['Bengal Gram(Gram)(Whole)'], 'groundnut': ['Groundnut'], 'soybean': ['Soyabean'],
    'onion': ['Onion'], 'garlic': ['Garlic'], 'chilli': ['Dry Chillies'],
    'bajra': ['Bajra(Pearl Millet/Cumbu)'],
    'jowar': ['Jowar(Sorghum)'],
}
FIELDS = ['State', 'District', 'Market', 'Variety', 'Modal_Price']


def weeks():
    return [START + dt.timedelta(days=7 * i) for i in range((END - START).days // 7 + 1)]


def raw_path(commodity, day):
    return os.path.join(RAW_DIR, re.sub(r'\W+', '_', commodity).strip('_'), f'{day}.csv.gz')


def fetch_day(session, key, commodity, day):
    params = {'api-key': key, 'format': 'json', 'limit': PAGE, 'filters[Commodity]': commodity,
              'filters[Arrival_Date]': day.strftime('%d/%m/%Y')}
    for attempt in range(5):
        try:
            answer = session.get(URL, params=params, timeout=45)
            answer.raise_for_status()
            body = answer.json()
            records, total = body['records'], int(body['total'])
            break
        except (OSError, ValueError, KeyError) as error:
            if attempt == 4:
                # Not str(error): it can contain the URL, which contains the key.
                return f'{commodity} {day}: {type(error).__name__}'
            time.sleep(2 ** attempt)
    if total != len(records):
        return f'{commodity} {day}: got {len(records)} of {total} records'
    path = raw_path(commodity, day)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path + '.part', 'wt', newline='', encoding='utf-8') as f:
        out = csv.DictWriter(f, FIELDS, extrasaction='ignore')
        out.writeheader()
        out.writerows(records)
    os.replace(path + '.part', path)
    return None


def fetch(jobs=6):
    import requests
    key = os.environ.get('DATAGOV_API_KEY')
    if not key:
        sys.exit('Set DATAGOV_API_KEY (free, from data.gov.in).')
    session = requests.Session()
    session.headers['User-Agent'] = 'mandi-history/1.0'     # the default one is never answered
    todo = [(c, d) for d in reversed(weeks()) for names in CROPS.values() for c in names
            if not os.path.exists(raw_path(c, d))]
    print(f'{len(todo)} downloads to go', flush=True)
    failed = []
    with ThreadPoolExecutor(jobs) as pool:
        for i, problem in enumerate(pool.map(lambda t: fetch_day(session, key, *t), todo), 1):
            if problem:
                failed.append(problem)
                print(problem, flush=True)
            if i % 250 == 0:
                print(f'{i}/{len(todo)}, {len(failed)} failed', flush=True)
    if failed:
        sys.exit(f'{len(failed)} downloads failed. Run --fetch again to retry them.')


STATE_RENAMES = {'Keralam': 'Kerala', 'Chattisgarh': 'Chhattisgarh', 'Uttrakhand': 'Uttarakhand',
                 'Pondicherry': 'Puducherry', 'Delhi': 'NCT of Delhi'}


def market_key(state, market):
    """'Dabra APMC' and 'Dabra' are one market; the dataset added the suffix in 2025-26."""
    name = re.sub(r'\bAPMC\b|\bMarket$', '', ' '.join(str(market).split()), flags=re.I)
    state = str(state).strip()
    return f"{STATE_RENAMES.get(state, state)} / {' '.join(name.split())}"


def load_raw(crop):
    """Rows are weeks, columns are markets, values are the median modal price that day."""
    columns = {}
    for day in weeks():
        frames = [pd.read_csv(raw_path(c, day)) for c in CROPS[crop]]
        frame = pd.concat(frames, ignore_index=True)
        frame['Modal_Price'] = pd.to_numeric(frame['Modal_Price'], errors='coerce')
        frame = frame[frame['Modal_Price'] > 0]
        keys = [market_key(s, m) for s, m in zip(frame['State'], frame['Market'])]
        columns[pd.Timestamp(day)] = frame.groupby(keys)['Modal_Price'].median()
    return pd.DataFrame(columns).T.rename_axis('date')


def choose_panel(table):
    """The most regular reporters before the cutoff. Nothing later is looked at."""
    share = table[table.index <= PANEL_CUTOFF].notna().mean()
    share = share[share >= MIN_SHARE].rename_axis('market').reset_index(name='share')
    share = share.sort_values(['share', 'market'], ascending=[False, True])
    share = share[share.groupby(share['market'].str.split(' / ').str[0]).cumcount() < PER_STATE]
    return share['market'].head(PANEL_SIZE).tolist()


def weekly_price(panel):
    """Median over the panel, for weeks in which enough of its markets have a recent price."""
    filled = panel.ffill(limit=CARRY_WEEKS)
    return filled.median(axis=1)[filled.notna().sum(axis=1) >= MIN_MARKETS].round(2)


def read_panel(crop):
    return pd.read_csv(os.path.join(PANEL_DIR, f'{crop}.csv'), index_col='date', parse_dates=['date'])


def build():
    os.makedirs(PANEL_DIR, exist_ok=True)
    for crop in CROPS:
        table = load_raw(crop)
        panel = table[choose_panel(table)].round(2)
        panel.to_csv(os.path.join(PANEL_DIR, f'{crop}.csv'), float_format='%.10g')
        price = weekly_price(panel)
        price.rename('price').to_csv(os.path.join(DATA_DIR, f'{crop}_price_data.csv'))
        print(f'{crop:<10} markets {panel.shape[1]:>3}  weeks {len(price):>3}  '
              f'reporting in the last 26 weeks {panel.tail(26).notna().any().sum():>3}  last {price.iloc[-1]:.0f}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--build', action='store_true')
    args = parser.parse_args()
    if not (args.fetch or args.build):
        parser.error('choose --fetch and/or --build')
    if args.fetch:
        fetch()
    if args.build:
        build()
