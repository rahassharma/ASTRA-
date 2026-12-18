"""V4 source and the Admin worker must ship the same Wi-Fi support code."""
import hashlib
import shutil
import subprocess
import tempfile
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

    def test_fleet_response_wait_is_60_seconds_with_relay_safeguards(self):
        source = (V4/'astra_node_uno_r4_v4.ino').read_text()
        start = source.index('// A managed node also receives its pending manifest')
        end = source.index('String statusLine', start)
        wait = source[start:end]
        self.assertIn('FLEET_RESPONSE_TIMEOUT_MS = 60000UL', wait)
        self.assertIn('BLE.poll()', wait)
        self.assertIn('relayCharacteristic.written()', wait)
        self.assertIn('RELAY_MAX_ON_MS', wait)
        self.assertIn('setRelay(false, nullptr)', wait)
        self.assertIn('if (fleetWaitFailsafe) pushDecisionToFirebase', source[end:])
        self.assertIn('[FLEET] No response within 60s.', source)
        firebase = source[source.index('bool pushReadingToFirebase'):]
        self.assertIn('(millis() - waitStart) < 5000', firebase)

    def test_relay_runtime_cutoff_latches_and_blocks_automatic_and_ble_restart(self):
        source = (V4/'astra_node_uno_r4_v4.ino').read_text()
        self.assertIn('bool relayFailsafeTripped = false;', source)
        self.assertIn('if (on && relayFailsafeTripped)', source)
        self.assertIn('!relayState && !relayFailsafeTripped', source)
        self.assertEqual(source.count('relayFailsafeTripped = true;'), 2)
        self.assertNotIn('relayOnSince != 0 &&', source)
        self.assertIn('Connection closed before a response', source)

    @unittest.skipUnless(shutil.which('g++'), 'requires a host C++ compiler')
    def test_relay_latch_executes_against_actual_firmware_function(self):
        source = (V4/'astra_node_uno_r4_v4.ino').read_text()
        start = source.index('void setRelay(bool on, const char* decisionReason) {')
        end = source.index('\n\n// ============================================================================', start)
        function = source[start:end]
        harness = r"""
#include <cassert>
#include <cstdint>
struct Log { void print(const char*) {} void println(const char*) {} } Serial;
struct Characteristic { int value = -1; void writeValue(int v) { value = v; } } relayCharacteristic;
static bool bleInitialized=true, relayState=false, relayFailsafeTripped=false;
static bool RELAY_ACTIVE_LOW=true;
static int PIN_RELAY=4, lastPin=-1;
static const int HIGH=1, LOW=0;
static unsigned long relayOnSince=0, now=100;
unsigned long millis() { return now; }
void digitalWrite(int, int value) { lastPin=value; }
void pushDecisionToFirebase(bool, const char*) {}
""" + function + r"""
int main() {
  setRelay(true, nullptr); assert(relayState && lastPin == LOW && relayOnSince == 100);
  relayFailsafeTripped = true; setRelay(false, nullptr);
  assert(!relayState && lastPin == HIGH && relayCharacteristic.value == 0);
  now=200; setRelay(true, nullptr);
  assert(!relayState && lastPin == HIGH && relayCharacteristic.value == 0);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            cpp=Path(tmp)/'relay.cpp'; exe=Path(tmp)/'relay'
            cpp.write_text(harness)
            subprocess.run(['g++','-std=c++17','-Wall','-Werror',str(cpp),'-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)

    def test_v4_is_a_distinct_uploaded_sketch(self):
        sketch='astra_node_uno_r4_v4.ino'
        self.assertNotEqual(hashlib.sha256((V4/sketch).read_bytes()).digest(),
                            hashlib.sha256((V3/'astra_node_uno_r4_ble_PRODUCTION.ino').read_bytes()).digest())

if __name__ == '__main__':
    unittest.main()
