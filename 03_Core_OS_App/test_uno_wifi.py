"""Exercise the UNO's actual reconnect scheduler with a fake WiFiS3 clock and radio."""

from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent
SKETCH = next(ROOT.glob("astra_node_uno*/*.ino"))


class UnoRecoveryTests(unittest.TestCase):
    def test_kit_matches_source(self):
        with zipfile.ZipFile(ROOT.parent / "ASTRA-UNO-R4-Setup.zip") as kit:
            self.assertEqual(kit.read(SKETCH.relative_to(ROOT).as_posix()), SKETCH.read_bytes())

    def test_recovery(self):
        sketch = SKETCH.read_text()
        scheduler = sketch[
            sketch.index("bool wifiLoggingReady") : sketch.index("// NOTE (verify on real hardware")
        ]
        timeout = next(
            line
            for line in sketch.splitlines()
            if line.startswith("const uint32_t WIFI_CONNECT_TIMEOUT_MS")
        )
        with tempfile.TemporaryDirectory() as folder:
            executable = str(Path(folder) / "wifi")
            subprocess.run(
                ["g++", "-std=c++17", "-x", "c++", "-", "-o", executable],
                check=True,
                text=True,
                input=RADIO + timeout + "\n" + scheduler + TEST,
            )
            subprocess.run([executable], check=True, timeout=3)


RADIO = r"""
#include <cassert>
#include <cstdint>
#define ASTRA_DEVICE_TOKEN "test"
#define ASTRA_DEVICE_ID "fixture"
const bool ENABLE_WIFI_LOGGING = true;
const int WL_CONNECTED = 3, ssid = 1, password = 2;
uint32_t clockMs = UINT32_MAX - 12000;
uint32_t millis(){return clockMs;}
struct IPAddress {
  int data[4];
  IPAddress(int a,int b,int c,int d):data{a,b,c,d}{}
  int operator[](int i){return data[i];}
};
struct {
  int joins = 0, resets = 0, state = 0;
  IPAddress ip{0,0,0,0};
  void begin(int,int){joins++;}
  void setTimeout(int t){assert(t<=250);}
  int status(){return state;}
  IPAddress localIP(){return ip;}
  void end(){resets++;state=0;}
} WiFi;
struct {
  template<class T> void print(T value){}
  template<class T> void println(T value){}
} Serial;
"""
TEST = r"""
void tick(uint32_t delta){clockMs+=delta;serviceWiFi();}
int main(){
  tick(0);
  assert(WiFi.joins==1 && !wifiLoggingReady);
  // Router starts after the board. Cross millis() rollover, then retry.
  tick(20000);
  assert(WiFi.resets==1 && wifiPollDelay==5000);
  tick(4999);assert(WiFi.joins==1);
  tick(1);assert(WiFi.joins==2);
  WiFi.state=WL_CONNECTED;
  tick(1000);assert(!wifiLoggingReady);
  WiFi.ip=IPAddress(169,254,1,1);
  tick(1000);assert(!wifiLoggingReady);
  WiFi.ip=IPAddress(192,168,1,12);
  tick(1000);assert(wifiLoggingReady && !wifiJoining);
  // A lost lease must recover even if status still says connected.
  WiFi.ip=IPAddress(0,0,0,0);
  tick(5000);assert(!wifiLoggingReady && retryFleet);
  for(int i=0;i<8;i++){
    assert(wifiPollDelay<=30000);
    tick(wifiPollDelay);assert(wifiJoining);
    tick(20000);assert(!wifiJoining && !wifiLoggingReady);
  }
  assert(wifiPollDelay==30000 && !fleetRetryDue(millis()));
  tick(30000);WiFi.state=WL_CONNECTED;WiFi.ip=IPAddress(10,0,0,7);
  tick(1000);assert(wifiLoggingReady && fleetRetryDue(millis()) && wifiBackoff==5000);
  retryFleet=false;
  WiFi.state=0;
  tick(5000);assert(!wifiLoggingReady && retryFleet);
  tick(5000);WiFi.state=WL_CONNECTED;tick(1000);
  assert(wifiLoggingReady && !fleetRetryDue(millis()));
  tick(54000);assert(fleetRetryDue(millis()));
}
"""
