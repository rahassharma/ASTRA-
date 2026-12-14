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

    def test_ota_stages(self):
        sketch = SKETCH.read_text()
        source = sketch[
            sketch.index("String pendingTicket;") : sketch.index("\n#endif\nbool extendedDiagnostics")
        ]
        mock = r"""
#include <cassert>
#include <cctype>
#include <string>
#include <cstring>
using String=std::string;
#define BACKEND_HOST "test.invalid"
#define ASTRA_ROOT_CA "fixture"
bool relayState=false,bleInitialized=true;
struct {bool central(){return false;}} BLE;
struct {template<class T> void print(T){} template<class T> void println(T){}} Serial;
int failure, calls;
struct OTAUpdate {
  enum {OTA_ERROR_NONE=0};
  int result(){return ++calls==failure ? -calls : 0;}
  int begin(const char*){return result();}
  int setCACert(const char*){return result();}
  int download(const char*,const char*){int rc=result();return rc ? rc : 500;}
  int verify(){return result();}
  int update(const char*){return result();}
};
"""
        test = r"""
int main(){
  const char *codes[]={nullptr,"OTA_INIT_FAILED","OTA_CA_FAILED","OTA_DOWNLOAD_FAILED","OTA_VERIFY_FAILED","OTA_INSTALL_FAILED"};
  for(failure=0;failure<=5;++failure){
    pendingTicket=String(64,'a'); calls=0; otaFailure=nullptr;
    applyPendingRelease(false);
    assert(pendingTicket.empty());
    if(failure) assert(calls==failure && otaNative==-failure && !strcmp(otaFailure,codes[failure]));
    else assert(!otaFailure && calls==5);
  }
  pendingTicket=String(64,'a'); calls=0; relayState=true;
  applyPendingRelease(false); assert(!calls);
}
"""
        with tempfile.TemporaryDirectory() as folder:
            executable = str(Path(folder) / "ota")
            subprocess.run(
                ["g++", "-std=c++17", "-x", "c++", "-", "-o", executable],
                input=mock + source + test,
                text=True,
                check=True,
            )
            subprocess.run([executable], check=True, timeout=3)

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
  assert(wifiPollDelay==30000 && !reportRetryDue(millis()));
  tick(30000);WiFi.state=WL_CONNECTED;WiFi.ip=IPAddress(10,0,0,7);
  tick(1000);assert(wifiLoggingReady && reportRetryDue(millis()) && wifiBackoff==5000);
  retryFleet=false;
  WiFi.state=0;
  tick(5000);assert(!wifiLoggingReady && retryFleet);
  tick(5000);WiFi.state=WL_CONNECTED;tick(1000);
  assert(wifiLoggingReady && !reportRetryDue(millis()));
  tick(54000);assert(reportRetryDue(millis()));
  // Archive connect failed, Core replied. Retry only Firebase.
  finishReport(false,true,false,false);
  assert(!retryFleet && retryArchive);
  tick(59999);assert(!reportRetryDue(millis()));
  tick(1);assert(reportRetryDue(millis()));
  finishReport(true,true,false,false);
  assert(!retryArchive && wifiLoggingReady);
  // Lost Firebase response after sending must not cause duplicate writes.
  finishReport(false,false,false,true);
  assert(retryFleet && !retryArchive);
  finishReport(false,true,true,true); // any HTTP status (including 403)
  assert(!retryFleet && !retryArchive);
  // Both HTTPS connects failed. Keep DHCP lease until one delayed retry.
  int resets=WiFi.resets;
  finishReport(false,false,false,false);
  assert(retryFleet && retryArchive && WiFi.resets==resets);
  tick(60000);assert(reportRetryDue(millis()));
  finishReport(true,false,false,false);
  assert(!retryFleet && !retryArchive && WiFi.resets==resets+1 && !wifiLoggingReady);
}
"""
