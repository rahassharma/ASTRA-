"""Turns BH1750 light readings into the sunlight term of the FAO-56 water calculation.

One lux number says little on its own: 20,000 lux is a clear sky at 8 am and heavy cloud at noon.
So each reading is compared with what a clear sky would give at that place and time. The result,
sky clearness (1 = clear), scales the solar radiation that drives evapotranspiration.
"""
import datetime
import math

import weather_data

LUX_PER_WM2 = 120.0        # outdoor sunlight: about 120,000 lux at 1,000 W/m2
SENSOR_MAX_LUX = 54000.0   # BH1750 tops out at 65535 / 1.2 = 54,612 lux, below full midday sun
MIN_SUN_SIN = 0.17         # ignore readings with the sun below about 10 degrees
MIN_CLEARNESS = 0.25       # overcast sky, matches the FAO-56 lower limit
PRIOR_READINGS = 3         # one reading must not decide a whole day's water
MAX_AGE_SECONDS = 24 * 3600
DEFAULT_LOCATION = (32.73, 74.87)  # Jammu, used when the state is not set


def state_location(station_rows, state):
    """Average latitude and longitude of a state's IMD stations."""
    def key(name):
        return ''.join(c for c in str(name).lower().replace('&', 'and') if c.isalpha()).replace('islands', '')
    wanted = {key(name) for name in weather_data.STATE_ALIASES.get(str(state).lower(), [state])}
    points = []
    for row in station_rows:
        if state and key(row.get('states', '')) in wanted:
            try:
                lat, lon = float(row['Latitude']), float(row['Longitude'])
            except (KeyError, TypeError, ValueError):
                continue
            if 6 <= lat <= 38 and 68 <= lon <= 98:
                points.append((lat, lon))
    if not points:
        return DEFAULT_LOCATION
    return tuple(sum(p[i] for p in points) / len(points) for i in (0, 1))


def sun_height(timestamp, lat, lon):
    """Sine of the sun's height above the horizon (negative at night)."""
    utc = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc)
    b = 2 * math.pi * (utc.timetuple().tm_yday - 81) / 364
    minutes = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    solar_hour = utc.hour + utc.minute / 60 + lon / 15 + minutes / 60
    tilt = math.radians(23.45) * math.sin(b)
    phi = math.radians(lat)
    return (math.sin(phi) * math.sin(tilt)
            + math.cos(phi) * math.cos(tilt) * math.cos(math.radians(15 * (solar_hour - 12))))


def clear_sky_wm2(sin_height):
    """Haurwitz clear-sky irradiance."""
    return 1098.0 * sin_height * math.exp(-0.057 / sin_height) if sin_height > 0 else 0.0


def sky_clearness(samples, now, lat, lon, usual):
    """samples: [{'t': epoch seconds, 'lux': n}]. Returns {'clearness', 'readings', 'used'}.

    0 lux in daytime means the sensor is missing (the firmware sends 0), so it is skipped.
    With no usable daytime reading the usual value is returned unchanged.
    """
    measured = expected = 0.0
    count = 0
    for sample in samples if isinstance(samples, list) else []:
        try:
            t, lux = float(sample['t']), float(sample['lux'])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(t) and 0 < lux <= 200000 and -300 <= now - t <= MAX_AGE_SECONDS):
            continue
        height = sun_height(t, lat, lon)
        if height < MIN_SUN_SIN:
            continue
        clear = clear_sky_wm2(height)
        # At its ceiling the sensor only says "at least this bright".
        measured += clear if lux >= SENSOR_MAX_LUX else min(clear, lux / LUX_PER_WM2)
        expected += clear
        count += 1
    if not count:
        return {"clearness": round(usual, 3), "readings": 0, "used": False}
    seen = max(MIN_CLEARNESS, min(1.0, measured / expected))
    blended = (PRIOR_READINGS * usual + count * seen) / (PRIOR_READINGS + count)
    return {"clearness": round(blended, 3), "readings": count, "used": True}
