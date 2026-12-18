"""Exercise the real socket during deliberately blocked startup recovery."""
import http.client
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import astra_backend as api
import ml_engine


class StartupTests(unittest.TestCase):
    def test_listens_while_recovery_blocks_and_rejects_fleet_until_ready(self):
        recovery_entered, release, listening = threading.Event(), threading.Event(), threading.Event()
        servers = []
        real_server = api.ReusableHTTPServer

        class SlowCloud:
            def refresh(self, fleet):
                recovery_entered.set()
                if not release.wait(5):
                    raise RuntimeError("test timeout")

        class FakeFleet:
            cloud = SlowCloud()

        def factory(address, handler):
            server = real_server(('127.0.0.1', 0), handler)
            servers.append(server)
            listening.set()
            return server

        def get(method, path, body=None):
            connection = http.client.HTTPConnection('127.0.0.1', servers[0].server_port, timeout=3)
            connection.request(method, path, body=body)
            response = connection.getresponse()
            result = response.status, response.read()
            connection.close()
            return result

        with patch.object(api, 'ReusableHTTPServer', side_effect=factory), \
             patch.object(api, 'FLEET', FakeFleet()), \
             patch.object(api, '_resume_active_session_from_disk'), \
             patch.object(api, '_scheduled_imd_refresh'), \
             patch.object(api, '_watering_engine_background_ticker'), \
             patch.object(api, '_ble_manager_background_loop'), \
             patch.object(api, 'SUPABASE_SERVICE_ROLE_KEY', ''), \
             patch.object(api, '_get_imd_status', return_value={
                 'token_valid': False, 'token_expires_at': None,
                 'cache_available': False, 'cache_size_mb': 0,
             }), \
             patch.dict(os.environ, {'ASTRA_PRELOAD_MODELS': '0'}):
            thread = threading.Thread(target=api.run_server, args=(0,), daemon=True)
            thread.start()
            try:
                self.assertTrue(listening.wait(3), 'server failed to bind promptly')
                self.assertTrue(recovery_entered.wait(3))
                self.assertEqual(get('GET', '/')[0], 200)
                code, body = get('GET', '/api/status')
                self.assertEqual((code, json.loads(body)['status']), (200, 'STARTING'))
                self.assertEqual(get('POST', '/api/fleet/check-in', b'{}')[0], 503)
                self.assertEqual(get('GET', '/r/' + 'a' * 64)[0], 503)
                release.set()
                self.assertTrue(api._STARTUP_READY.wait(3))
                code, body = get('GET', '/api/status')
                self.assertEqual((code, json.loads(body)['status']), (200, 'ONLINE'))
            finally:
                release.set()
                if servers:
                    servers[0].shutdown()
                thread.join(3)
                api._STARTUP_READY.set()
            self.assertFalse(thread.is_alive())

    def test_concurrent_model_requests_initialize_once(self):
        entered, release = threading.Event(), threading.Event()
        instance = object()
        output = []

        def factory(*args):
            entered.set()
            self.assertTrue(release.wait(3))
            return instance

        with patch.object(ml_engine, '_YIELD_PREDICTOR', None), \
             patch.object(ml_engine, 'YieldPredictor', side_effect=factory) as constructor:
            threads = [threading.Thread(target=lambda: output.append(ml_engine.get_yield_predictor({}))) for _ in range(4)]
            try:
                for thread in threads:
                    thread.start()
                self.assertTrue(entered.wait(3))
            finally:
                release.set()
                for thread in threads:
                    thread.join(3)
            self.assertEqual(len(output), 4)
            self.assertTrue(all(result is instance for result in output))
            constructor.assert_called_once()

    def test_exact_port_conflict_does_not_fall_back(self):
        server = api.ReusableHTTPServer(('127.0.0.1', 0), api.MasterASTRABackendHandler)
        try:
            with self.assertRaises(OSError):
                api.run_server(server.server_port)
        finally:
            server.server_close()
            api._STARTUP_READY.set()


if __name__ == '__main__':
    unittest.main()
