"""Weather honesty: age, station matching, and no invented rain chance. No network."""
import http.client
import json
import os
import re
import socket
import threading
import time
import unittest
import urllib.request
from datetime import date, datetime, timedelta
from unittest.mock import patch

import astra_backend as api
import translation_review
import weather_data as wx

ISSUED = date(2026, 8, 8)
STATES = {'manipur': ['Imphal'], 'andhra pradesh': ['UTKURU'], 'orissa': ['Sundergarh'],
          'tamil nadu': ['HARUR'], 'bihar': ['EAST CHAMPARAN'], 'rajasthan': ['NAGAR', 'Jaipur-AMO Jaipur'],
          'jammu & kashmir': ['Jammu-City']}
NAMES = [n for names in STATES.values() for n in names]


def record(station='Jammu-City', issued=ISSUED):
    row = {'Station_Name': station, 'Date': issued.isoformat(), 'Todays_Forecast_Max_Temp': '30',
           'Todays_Forecast_Min_temp': '20', 'Todays_Forecast': 'Heavy rain', 'Past_24_hrs_Rainfall': '7'}
    for day in range(2, 8):
        row.update({f'Day_{day}_Max_Temp': str(30 + day), f'Day_{day}_Min_temp': '20', f'Day_{day}_Forecast': 'Sunny Day'})
    return row


def forecast(age, district='Jammu', state='Jammu and Kashmir'):
    return wx.forecast_for([record()], district, state, STATES, 5.0, api.phrase_to_p_rain,
                           today=ISSUED + timedelta(days=age))


class ForecastAge(unittest.TestCase):
    def test_today(self):
        f = forecast(0)
        self.assertEqual((f['status'], f['imd_data_is_live'], f['station'], len(f['forecast_days'])),
                         ('current', True, 'Jammu-City', 5))
        self.assertEqual(f['forecast_days'][0]['rain_prob_percent'], 92)

    def test_recent_forecast_uses_the_column_for_today(self):
        f = forecast(1)
        self.assertEqual((f['status'], f['age_days'], f['imd_data_is_live']), ('recent', 1, False))
        today = f['forecast_days'][0]
        self.assertEqual((today['t_max_c'], today['date'], today['rain_volume_mm']), (32.0, '2026-08-09', 0.0))
        self.assertLess(today['rain_prob_percent'], 50)

    def test_old_or_future_forecast_is_not_used(self):
        for age in (3, 141, -1):
            f = forecast(age)
            self.assertEqual((f['status'], f['forecast_days'], f['imd_data_is_live']), ('expired', [], False), age)
        self.assertEqual(forecast(141)['issued_on'], '2026-08-08')

    def test_missing_station_and_missing_data(self):
        self.assertEqual(forecast(0, 'Kishtwar')['status'], 'no_station')
        self.assertEqual(wx.forecast_for([], 'Jammu', '', {}, 5, api.phrase_to_p_rain)['status'], 'no_data')

    def test_blank_wording_is_unknown_rain(self):
        row = dict(record(), Todays_Forecast='')
        f = wx.forecast_for([row], 'Jammu', 'Jammu and Kashmir', STATES, 5, api.phrase_to_p_rain, today=ISSUED)
        self.assertIsNone(f['forecast_days'][0]['rain_prob_percent'])


class Stations(unittest.TestCase):
    def test_matching(self):
        for district, state, expected in (
                ('Jammu', 'Jammu and Kashmir', 'Jammu-City'), ('Sundargarh', 'Odisha', 'Sundergarh'),
                ('Imphal East', 'Manipur', 'Imphal'), ('Jaipur', 'Rajasthan', 'Jaipur-AMO Jaipur'),
                ('Ukhrul', 'Manipur', None), ('Karur', 'Tamil Nadu', None),
                ('West Champaran', 'Bihar', None), ('Sri Nagar', 'Rajasthan', None),
                ('Ukhrul', 'Nowhere', None), ('', 'Bihar', None)):
            self.assertEqual(wx.match_station(district, state, NAMES, STATES), expected, (district, state))

    def test_named_stations_exist_in_the_saved_data(self):
        rows = wx.load_rows(os.path.join(api.IMD_CAPTURES_DIR, 'cityforecastloc.json'))
        names = {r['Station_Name'] for r in rows}
        for stations in wx.DISTRICT_STATIONS.values():
            self.assertLessEqual(set(stations.values()), names)

    def test_observation_must_be_recent_and_in_the_state(self):
        row = {'DISTRICT': 'JAMMU', 'STATE': 'JAMMU_AND_KASHMIR', 'STATION': 'JAMMU', 'DATE': '2026-08-08',
               'TIME': '06:30:00', 'CURR_TEMP': '30.6', 'RH': '77'}
        noon = datetime(2026, 8, 8, 13, 0, tzinfo=wx.IST)
        now, status = wx.current_conditions([row], 'Jammu', 'Jammu and Kashmir', noon)
        self.assertEqual((now['curr_temp'], now['time_of_obs'], status['status']), (30.6, '12:00 IST', 'current'))
        self.assertEqual(wx.current_conditions([row], 'Jammu', 'Jammu and Kashmir', noon + timedelta(days=1))[0], {})
        self.assertEqual(wx.current_conditions([row], 'Jammu', 'Bihar', noon)[1]['status'], 'no_station')

    def test_nowcast_only_counts_while_in_force(self):
        row = {'Date': '2026-08-08', 'toi': '1000', 'vupto': '1300'}
        at = lambda day, hour: datetime(2026, 8, day, hour, 0, tzinfo=wx.IST)
        self.assertEqual(wx.hours_left_in_nowcast(row, at(8, 11)), 2)
        self.assertIsNone(wx.hours_left_in_nowcast(row, at(8, 14)))
        self.assertIsNone(wx.hours_left_in_nowcast(row, at(9, 11)))
        self.assertEqual(wx.hours_left_in_nowcast(dict(row, toi='2300', vupto='0200'), at(9, 1)), 1)


class Offline(unittest.TestCase):
    """The real HTTP advisory with every outbound connection refused."""

    @classmethod
    def setUpClass(cls):
        real = socket.socket.connect

        def local_only(sock, address):
            if address[0] not in ('127.0.0.1', '::1'):
                raise OSError('network is unreachable')
            return real(sock, address)
        cls.patches = [patch.object(socket.socket, 'connect', local_only),
                       patch.object(socket, 'getaddrinfo', side_effect=cls.lookup(socket.getaddrinfo)),
                       # A proxy on this machine would be a way out, and the decision log is live.
                       patch.object(urllib.request, 'getproxies', return_value={}),
                       patch.object(urllib.request, '_opener', None),
                       patch.object(api, '_push_engine_decision_to_firebase'),
                       patch.object(api, '_imd_refresh_configured', return_value=False),
                       patch.dict(os.environ, {'ASTRA_MANAGED_ONLY': '0'})]
        for p in cls.patches:
            p.start()
        cls.server = api.ReusableHTTPServer(('127.0.0.1', 0), api.MasterASTRABackendHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @staticmethod
    def lookup(real):
        def resolve(host, *args, **kwargs):
            if host not in ('127.0.0.1', 'localhost'):
                raise socket.gaierror('no network')
            return real(host, *args, **kwargs)
        return resolve

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        for p in cls.patches:
            p.stop()

    def request(self, method, path, body=None):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=60)
        c.request(method, path, json.dumps(body) if body else None, {'Content-Type': 'application/json'})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data)

    def advisory(self, **extra):
        return self.request('POST', '/api/compute-full-advisory', dict(
            {'raw_moisture': 20, 'air_temp': 24, 'soil_temp': 21, 'humidity': 95, 'ec_uscm': 1200,
             'region_state': 'Jammu and Kashmir', 'region_district': 'Jammu'}, **extra))

    def test_expired_data_gives_no_rain_chance_even_in_humid_air(self):
        started = time.monotonic()
        status, r = self.advisory()
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual((r['imd_5day_forecast']['status'], r['imd_5day_forecast']['forecast_days']), ('expired', []))
        self.assertEqual(r['aws_current_conditions'], {})
        self.assertEqual(r['telemetry']['air_temp'], 24)  # device reading, not an old station reading
        self.assertEqual(r['primary_decision']['action_code'], 'NORMAL')
        self.assertIn('rain_unknown', [d.get('code') for d in r['advisories']['decisions']])
        self.assertTrue(r['profitability_matrix'])
        self.assertIn('Rain forecast unavailable', api.WATERING_ENGINE.last_decision['reason'])
        self.assertIsNone(api.LATEST_IMD_SNAPSHOT['rain_prob_today'])

    def test_current_rain_forecast_still_stops_watering(self):
        today = wx.now_ist().date()
        real = wx.load_rows
        rows = lambda path: [record(issued=today)] if path.endswith('cityforecastloc.json') else real(path)
        with patch.object(wx, 'load_rows', rows):
            _, r = self.advisory()
        self.assertTrue(r['imd_5day_forecast']['imd_data_is_live'])
        self.assertEqual(r['primary_decision']['action_code'], 'RAIN_OVERRIDE')

    def test_status_reports_data_date_not_file_date(self):
        with patch.object(api, '_imd_refresh_configured', return_value=False), \
                patch.object(api, '_refresh_imd_data_background') as refresh:
            _, r = self.request('GET', '/api/status')
            refresh.assert_not_called()  # no credentials, so nothing to try
            self.assertEqual((r['imd_data_issued_on'], r['imd_data_status'], r['imd_refresh_configured']),
                             ('2026-08-08', 'expired', False))
            self.assertEqual(self.request('POST', '/api/force-refresh', {'region_state': 'x'})[1]['status'], 'unavailable')

    def test_slow_price_service_does_not_hold_up_the_page(self):
        release = threading.Event()
        try:
            with patch.object(api, '_fetch_mandi_records', side_effect=lambda *a: release.wait(20) and []), \
                    patch.object(api, 'MANDI_WAIT_SECONDS', 0.2):
                started = time.monotonic()
                self.assertEqual(api.get_all_district_mandi_prices('Goa', 'North Goa'), {})
                self.assertLess(time.monotonic() - started, 5)
        finally:
            release.set()


class Translations(unittest.TestCase):
    def test_every_language_is_complete_and_keeps_placeholders(self):
        english = translation_review._read('en.json')
        pending = translation_review._read('machine_translated.json')
        page = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'Core_UI.html'), encoding='utf-8').read()
        self.assertLessEqual(set(re.findall(r"t\('(wx\.\w+)'", page)), set(english))
        for lang, keys in pending.items():
            words = translation_review._read(f'{lang}.json')
            self.assertEqual(set(words), set(english), lang)
            for key in keys:
                self.assertTrue(words[key].strip(), (lang, key))
                self.assertEqual(translation_review.placeholders(words[key]),
                                 translation_review.placeholders(english[key]), (lang, key))


if __name__ == '__main__':
    unittest.main()
