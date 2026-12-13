"""Admin API regression tests, without real credentials or hardware."""
import unittest
from unittest.mock import patch

import astra_backend as backend


class AdminLoginTests(unittest.TestCase):
    @patch.object(backend, 'ADMIN_SECRET', '')
    def test_disabled_until_configured(self):
        self.assertIsNone(backend.AdminSessionManager().login('demo'))

    @patch.object(backend, 'ADMIN_SECRET', 'test-only-ü')
    def test_secret_and_logout(self):
        sessions = backend.AdminSessionManager()
        for invalid in (None, '', 'demo', 'incorrect', {}):
            self.assertIsNone(sessions.login(invalid))
        token = sessions.login('test-only-ü')
        self.assertTrue(sessions.validate(token))
        sessions.logout(token)
        self.assertFalse(sessions.validate(token))


class AdminDataTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(backend, '_get_imd_status', return_value={}))
        self.enterContext(patch.object(backend, 'ACTIVE_SESSION', None))

    def test_no_session(self):
        self.assertEqual(backend.admin_readings_history()['readings'], [])
        self.assertFalse(backend.admin_crop_status()['has_live_reading'])
        session = backend.admin_data_overview()['active_session']
        self.assertIsNone(session['session_id'])
        self.assertEqual(session['readings_collected'], 0)

    def test_first_readings(self):
        session = backend.AnalysisSession('test')
        backend.ACTIVE_SESSION = session
        self.assertFalse(backend.admin_crop_status()['has_live_reading'])
        session.add_reading(40, 22, 24, 65, 800, persist=False)
        latest = session.add_reading(42, 22, 24, 65, 800, persist=False)
        self.assertEqual(backend.admin_readings_history(limit=1)['readings'], [latest])
        self.assertEqual(backend.admin_crop_status()['inputs']['moisture_pct'], 42)
        self.assertEqual(backend.admin_data_overview()['active_session']['readings_collected'], 2)

    @patch.object(backend, 'SUPABASE_SERVICE_ROLE_KEY', '')
    def test_missing_service_key(self):
        result = backend.admin_list_users()
        self.assertFalse(result['ok'])
        self.assertIn('SUPABASE_SERVICE_ROLE_KEY', result['error']['message'])


if __name__ == '__main__':
    unittest.main()
