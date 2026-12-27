"""Saved IMD captures: how old they are, which station fits a district, and what may be used.

Every value here comes from an IMD record. When no record fits, or the record is too old, the
answer is "unavailable" with a reason. Nothing is estimated from other sensors to fill the gap.
"""
import difflib
import json
import os
import re
import threading
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
# IMD issues a 7-day outlook. A forecast up to two days old still holds an IMD prediction for
# today (its Day_2 or Day_3 columns) plus the following days; past that it is not used.
MAX_FORECAST_AGE_DAYS = 2
MAX_OBSERVATION_AGE_HOURS = 6
FORECAST_DAYS_SHOWN = 5
FUZZY_CUTOFF = 0.8  # spelling variants only: Sundargarh/Sundergarh, not Ukhrul/Utkuru

_cache = {}
_cache_lock = threading.Lock()


def now_ist():
    return datetime.now(IST)


def load_rows(path):
    """Rows of one capture file, re-read only when the file changes. [] when absent or unreadable."""
    try:
        stat = os.stat(path)
        stamp = (stat.st_mtime_ns, stat.st_size)
        with _cache_lock:
            cached = _cache.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        print(f"[IMD] Failed to read {os.path.basename(path)}: {type(e).__name__}")
        return []
    rows = raw.get('data') if isinstance(raw, dict) else raw
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    with _cache_lock:
        _cache[path] = (stamp, rows)
    return rows


def parse_date(value):
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float('inf') else None


def newest_date(rows, key='Date'):
    return max((d for d in (parse_date(r.get(key)) for r in rows) if d), default=None)


def age_status(issued, today):
    """'current', 'recent' or 'expired' for a forecast issue date. A date in the future is not trusted."""
    if issued is None:
        return 'expired'
    age = (today - issued).days
    if age == 0:
        return 'current'
    return 'recent' if 0 < age <= MAX_FORECAST_AGE_DAYS else 'expired'


# ---- station matching -----------------------------------------------------------------------
# App state name -> names used in the IMD station list (which has its own spellings).
STATE_ALIASES = {
    'andaman and nicobar islands': ['andaman & nicobar'],
    'chandigarh': [],  # listed under Haryana and Punjab; matched by station name
    'chhattisgarh': ['chhatisgarh'],
    'dadra and nagar haveli and daman and diu': ['diu', 'gujarat'],
    'jammu and kashmir': ['jammu & kashmir'],
    'ladakh': ['ladakh ut'],
    'odisha': ['orissa'],
    'puducherry': ['pondicherry'],
    'uttarakhand': ['uttrakhand'],
}


# Districts whose main IMD station has a different name. Each station lies inside the district
# (or, for Delhi, the same city). The app always shows the station name next to the forecast.
DISTRICT_STATIONS = {
    'andhra pradesh': {'east godavari': 'Kakinada', 'guntur': 'Amaravati-AP', 'krishna': 'Machilipatnam',
                       'prakasam': 'Ongole', 'srikakulam': 'Kalingapatnam', 'ysr kadapa': 'Cuddappah'},
    'bihar': {'saran': 'Chapra'},
    'delhi': {d: 'New Delhi-Safdarjung' for d in (
        'central delhi', 'east delhi', 'north delhi', 'north east delhi', 'north west delhi', 'shahdara',
        'south delhi', 'south east delhi', 'south west delhi', 'west delhi')},
    'goa': {'north goa': 'Panjim', 'south goa': 'MADGAON'},
    'haryana': {'charkhi dadri': 'CH DADRI', 'gurugram': 'Gurgaon', 'mahendragarh': 'Narnaul'},
    'jammu and kashmir': {'doda': 'Bhaderwah', 'ramban': 'Banihal', 'reasi': 'Katra'},
    'karnataka': {'bengaluru urban': 'Bengaluru-City', 'dakshina kannada': 'Mangaluru',
                  'uttara kannada': 'Karwar'},
    'lakshadweep': {'lakshadweep': 'Kavarati'},
    'maharashtra': {'mumbai city': 'Mumbai-Colaba', 'mumbai suburban': 'Mumbai-Santacruz',
                    'raigad': 'Alibag', 'sindhudurg': 'Vengurla', 'yavatmal': 'Yeotmal'},
    'meghalaya': {'east khasi hills': 'Shillong', 'west garo hills': 'TURA',
                  'west khasi hills': 'NONGSTOIN'},
    'sikkim': {'east sikkim': 'Gangtok', 'north sikkim': 'Mangan', 'south sikkim': 'Namchi',
               'west sikkim': 'Gyalsingh'},
    'tripura': {'unakoti': 'Kailashahar', 'west tripura': 'Agartala'},
    'uttar pradesh': {'sant kabir nagar': 'KHALILABAD', 'sonbhadra': 'ROBERTSGANJ'},
}


def _words(name):
    return re.findall(r'[a-z0-9]+', str(name).lower())


def _contains(outer, inner):
    return any(outer[i:i + len(inner)] == inner for i in range(len(outer) - len(inner) + 1))


# Words too common in Indian place names to identify a district on their own.
_GENERIC = {'nagar', 'city', 'north', 'south', 'east', 'west', 'central', 'upper', 'lower',
            'rural', 'urban', 'new', 'district', 'and', 'islands'}


def match_station(district, state, station_names, state_stations):
    """Station for a district, or None. Never crosses into another state on a loose match.

    state_stations: {lowercase IMD state name: [station names]}.
    """
    target = _words(district)
    if not target:
        return None
    state_key = ' '.join(_words(state))
    named = DISTRICT_STATIONS.get(state_key, {}).get(' '.join(target))
    if named in station_names:
        return named
    known = {' '.join(_words(k)): k for k in state_stations}
    aliases = STATE_ALIASES.get(state_key)
    if aliases is None:
        close = difflib.get_close_matches(state_key, known, n=1, cutoff=0.85) if state_key else []
        aliases = [known[close[0]]] if close else []
    allowed = {name for alias in aliases for name in state_stations.get(alias, [])}
    pool = [n for n in station_names if n in allowed]
    in_state = bool(pool)
    if not in_state:
        pool = list(station_names)

    split = {n: _words(n) for n in pool}
    for name, words in split.items():
        if words in (target, target + ['city']):
            return name
    if not in_state:
        return None  # state unknown: only an exact name is safe
    for name, words in split.items():
        if _contains(words, target) and not set(target) <= _GENERIC:
            return name
    for name, words in split.items():
        if words and _contains(target, words) and not set(words) <= _GENERIC:
            return name
    joined = {}
    for name, words in split.items():
        joined.setdefault(''.join(words), name)
    # Directions must agree: "East X" and "West X" are spelt alike but are different places.
    directions = {'north', 'south', 'east', 'west', 'upper', 'lower', 'central'}
    for close in difflib.get_close_matches(''.join(target), joined, n=5, cutoff=FUZZY_CUTOFF):
        same_start = close[0] == target[0][0] or close.endswith(''.join(target))  # not Karur/Harur
        if same_start and set(split[joined[close]]) & directions == set(target) & directions:
            return joined[close]
    return None


# ---- forecast ---------------------------------------------------------------------------------
def _day(record, column, et0, rain_probability):
    """One IMD forecast column (1 = the issue date). None when IMD gave no temperatures for it."""
    if column == 1:
        t_max = _number(record.get('Today_Max_temp'))
        t_min = _number(record.get('Today_Min_temp'))
        t_max = _number(record.get('Todays_Forecast_Max_Temp')) if t_max is None else t_max
        t_min = _number(record.get('Todays_Forecast_Min_temp')) if t_min is None else t_min
        phrase = record.get('Todays_Forecast')
        rain_mm = _number(record.get('Past_24_hrs_Rainfall')) or 0.0
    else:
        t_max = _number(record.get(f'Day_{column}_Max_Temp'))
        t_min = _number(record.get(f'Day_{column}_Min_temp'))
        phrase = record.get(f'Day_{column}_Forecast')
        rain_mm = 0.0
    if t_max is None or t_min is None:
        return None
    phrase = str(phrase or '').strip()
    known = phrase and phrase.upper() != 'NA'
    return {
        't_max_c': round(t_max, 1), 't_min_c': round(t_min, 1),
        'rain_prob_percent': round(rain_probability(phrase) * 100) if known else None,
        'rain_volume_mm': rain_mm,
        'net_water_deficit_mm': round(et0 - rain_mm, 1),
    }


def forecast_for(rows, district, state, state_stations, et0, rain_probability, today=None):
    """Forecast for today onwards plus its provenance.

    status: current | recent | expired | no_station | no_data. forecast_days is empty unless the
    status is current or recent, and then forecast_days[0] is always IMD's prediction for today.
    """
    today = today or now_ist().date()
    result = {'forecast_days': [], 'imd_data_is_live': False, 'status': 'no_data',
              'station': None, 'issued_on': None, 'age_days': None}
    issued = newest_date(rows)
    if issued is None:
        return result
    by_name = {r['Station_Name']: r for r in rows if r.get('Station_Name')}
    station = match_station(district, state, list(by_name), state_stations)
    if station:
        issued = parse_date(by_name[station].get('Date')) or issued
    age = (today - issued).days
    result.update(station=station, issued_on=issued.isoformat(), age_days=age)
    result['status'] = 'no_station' if not station else age_status(issued, today)
    if result['status'] not in ('current', 'recent'):
        return result
    for offset in range(FORECAST_DAYS_SHOWN):
        day = _day(by_name[station], 1 + age + offset, et0, rain_probability)
        if day is None:
            break
        result['forecast_days'].append(dict(
            day, day_name=f'Day {offset + 1}', date=(today + timedelta(days=offset)).isoformat()))
    if not result['forecast_days']:
        result['status'] = 'no_data'
    result['imd_data_is_live'] = result['status'] == 'current'
    return result


# ---- station observations -------------------------------------------------------------------
def observation_time(row):
    """AWS rows carry UTC time."""
    try:
        return datetime.fromisoformat(f"{row.get('DATE')}T{row.get('TIME')}").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def current_conditions(rows, district, state, now=None):
    """(conditions, status). conditions is {} unless a reading in the district is recent enough."""
    now = now or now_ist()
    target = _words(district)
    wanted = ''.join(_words(state)).replace('islands', '')
    if not target:
        return {}, {'status': 'no_station', 'observed_at': None}
    found = []
    for row in rows:
        row_state = ''.join(_words(row.get('STATE')))
        same_state = not wanted or (row_state and (row_state in wanted or wanted in row_state))
        if same_state and _contains(_words(row.get('DISTRICT')), target) and _number(row.get('CURR_TEMP')) is not None:
            seen = observation_time(row)
            if seen:
                found.append((_contains(_words(row.get('STATION')), target), seen, row))
    if not found:
        return {}, {'status': 'no_station', 'observed_at': None}
    limit = timedelta(hours=MAX_OBSERVATION_AGE_HOURS)
    fresh = [f for f in found if -timedelta(hours=1) <= now - f[1] <= limit]
    if not fresh:
        newest = max(f[1] for f in found)
        return {}, {'status': 'expired', 'observed_at': newest.astimezone(IST).isoformat()}
    _, seen, best = max(fresh, key=lambda f: f[:2])
    local = seen.astimezone(IST)
    return {
        'curr_temp': _number(best.get('CURR_TEMP')), 'feel_like': _number(best.get('Feel Like')),
        'rh': _number(best.get('RH')), 'wind_speed': _number(best.get('WIND_SPEED')),
        'min_temp': _number(best.get('MIN_TEMP')), 'max_temp': _number(best.get('MAX_TEMP')),
        'rainfall': _number(best.get('RAINFALL')) or 0.0,
        'weather_message': best.get('WEATHER_MESSAGE') or '', 'station': best.get('STATION') or '',
        'time_of_obs': local.strftime('%H:%M IST'),
    }, {'status': 'current', 'observed_at': local.isoformat()}


# ---- nowcast ------------------------------------------------------------------------------------
def hours_left_in_nowcast(row, now=None):
    """Hours until a nowcast warning ends, or None when it is not in force right now."""
    now = now or now_ist()
    issued = parse_date(row.get('Date'))
    start, end = str(row.get('toi') or '').strip(), str(row.get('vupto') or '').strip()
    if issued is None or not start.isdigit() or not end.isdigit():
        return None
    try:
        begin, finish = (
            datetime(issued.year, issued.month, issued.day, int(v.zfill(4)[:2]), int(v.zfill(4)[2:]), tzinfo=IST)
            for v in (start, end))
    except ValueError:
        return None
    if finish <= begin:
        finish += timedelta(days=1)
    if not begin <= now <= finish:
        return None
    return max(0.1, (finish - now).total_seconds() / 3600)
