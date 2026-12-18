"""V4 source and the Admin worker must ship the same Wi-Fi support code."""
import hashlib
from pathlib import Path
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent
V3 = ROOT / 'astra_node_uno_r4_ble_PRODUCTION'
V4 = ROOT / 'astra_node_uno_r4_v4'

class V4ContractTests(unittest.TestCase):
    def test_support_headers_match_admin_worker(self):
        for name in ('wifi_ble.h', 'wifi_store.h'):
            self.assertEqual((V4/name).read_bytes(), (V3/name).read_bytes(), name)
    def test_firmware_declares_v4_and_required_admin_features(self):
        source=(V4/'astra_node_uno_r4_v4.ino').read_text()
        self.assertIn('#define ASTRA_FIRMWARE_VERSION "4.0.1"',source)
        for name in ('ASTRA_ENABLE_OTA','ASTRA_ENABLE_CREDENTIAL_SYNC','ASTRA_ENABLE_WIFI_PROVISIONING'):
            self.assertIn('#define '+name+' 1',source)
        for endpoint in ('/api/fleet/credentials','/api/fleet/check-in','/api/fleet/ota'):
            self.assertIn(endpoint,source)
        self.assertIn('ASTRA_DEVICE_TOKEN',source)
        self.assertIn('ASTRA_ROOT_CA',source)
    def test_arduino_zip_has_the_exact_source_and_no_private_header(self):
        with zipfile.ZipFile(ROOT.parent/'ASTRA-UNO-R4-V4-source.zip') as archive:
            expected={'README.md','arduino_secrets.h.example','astra_node_uno_r4_v4.ino','wifi_ble.h','wifi_store.h'}
            self.assertEqual(set(archive.namelist()),{'astra_node_uno_r4_v4/'+name for name in expected})
            for name in expected:
                self.assertEqual(archive.read('astra_node_uno_r4_v4/'+name),(V4/name).read_bytes())

    def test_ota_test_logo_uses_builtin_matrix(self):
        source = (V4/'astra_node_uno_r4_v4.ino').read_text()
        self.assertIn('#include <Arduino_LED_Matrix.h>', source)
        self.assertIn('astraMatrix.loadFrame(ASTRA_LOGO_FRAME)', source)
        self.assertIn('[MATRIX] ASTRA logo displayed', source)

    def test_sync_retries_independently_and_reports_readiness(self):
        source = (V4/'astra_node_uno_r4_v4.ino').read_text()
        self.assertIn('uint32_t(millis() - credentialSyncLastAttempt) >= 30000UL', source)
        self.assertIn('credentialSyncAttempted=false;', source)
        self.assertIn('SYNC_RESPONSE_TIMEOUT_MS = 20000UL', source)
        self.assertEqual(source.count('uint32_t(millis()-start) < SYNC_RESPONSE_TIMEOUT_MS'), 3)
        self.assertIn('retryFleetAt = millis() - 60000UL;', source)
        self.assertIn('const bool responseReceived = statusLine.indexOf(" 200 ") >= 0;', source)
        self.assertNotIn('if (reachedServer && !relayState && !phoneConnected) syncInitialCredentials();', source)

    def test_fleet_response_wait_is_30_seconds_with_relay_safeguards(self):
        source = (V4/'astra_node_uno_r4_v4.ino').read_text()
        start = source.index('// A managed node also receives its pending manifest')
        end = source.index('String statusLine', start)
        wait = source[start:end]
        self.assertIn('FLEET_RESPONSE_TIMEOUT_MS = 30000UL', wait)
        self.assertIn('BLE.poll()', wait)
        self.assertIn('relayCharacteristic.written()', wait)
        self.assertIn('RELAY_MAX_ON_MS', wait)
        self.assertIn('setRelay(false, nullptr)', wait)
        self.assertIn('if (fleetWaitFailsafe) pushDecisionToFirebase', source[end:])
        self.assertIn('[FLEET] No response within 30s.', source)
        firebase = source[source.index('bool pushReadingToFirebase'):]
        self.assertIn('(millis() - waitStart) < 5000', firebase)

    def test_v4_is_a_distinct_uploaded_sketch(self):
        sketch='astra_node_uno_r4_v4.ino'
        self.assertNotEqual(hashlib.sha256((V4/sketch).read_bytes()).digest(),
                            hashlib.sha256((V3/'astra_node_uno_r4_ble_PRODUCTION.ino').read_bytes()).digest())

if __name__ == '__main__':
    unittest.main()
