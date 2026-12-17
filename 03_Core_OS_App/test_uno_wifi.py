"""Exercise the UNO's actual reconnect scheduler with a fake WiFiS3 clock and radio."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parent
SKETCH = ROOT / "astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino"


class UnoRecoveryTests(unittest.TestCase):
    def test_kit_matches_source(self):
        with zipfile.ZipFile(ROOT.parent / "ASTRA-UNO-R4-Setup.zip") as kit:
            sketch = SKETCH.read_bytes()
            self.assertEqual(kit.read(SKETCH.relative_to(ROOT).as_posix()), sketch)
            for header in ('wifi_ble.h','wifi_store.h'):
                self.assertEqual(kit.read(f'{SKETCH.parent.name}/{header}'), (SKETCH.parent/header).read_bytes())
            self.assertIn(b'ASTRA_FIRMWARE_VERSION "3.0.2"', sketch)
            self.assertIn(b'ASTRA_FIRMWARE_VERSION "3.0.2"', kit.read(
                'astra_node_uno_r4_ble_PRODUCTION/arduino_secrets.h'))
            self.assertIn(b'value="3.0.2"', kit.read('Setup.html'))

    def test_firebase_ping_does_not_hide_a_failed_core_poll(self):
        sketch = SKETCH.read_text()
        block = sketch[
            sketch.index("// Separate command-only poll.") : sketch.index("// FIREBASE RESEARCH LOG PUSH")
        ]
        self.assertIn("[OTA] Core poll connect failed; retry when idle", block)
        self.assertIn('if (!statusLine.startsWith("HTTP/")) return false;', block)
        self.assertIn("return false;", block[block.index("if (!client.connect(BACKEND_HOST") :])

    def test_offer_precedes_other_network_uploads_and_defers_archive(self):
        sketch = SKETCH.read_text()
        block = sketch[sketch.index('bool reachedServer = true, reachedArchive'):
                       sketch.index('if (scheduled) {\n      // Build JSON for snapshot')]
        offer = block.index('if (pendingTicket.length())')
        preflight = block.index('applyPendingRelease(phoneConnected)', offer)
        archive = block.index('pushReadingToFirebase', offer)
        decision = block.index('queryBackendDecisionAndLog', offer)
        self.assertLess(preflight, archive)
        self.assertLess(preflight, decision)
        self.assertIn('finishReport(retrying, reachedServer, !archiveDue, false)', block[offer:preflight])
        self.assertIn('return;', block[preflight:archive])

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
#include <cstdint>
#include <cstdio>
using String=std::string;
#define BACKEND_HOST backendHost
const char *backendHost="test.invalid";
#define ASTRA_ROOT_CA "fixture"
#define _OTA_DOWNLOAD_START "+OTADOWNLOADSTART"
#define _OTA_BEGIN "+OTABEGIN"
#define _OTA_SETCAROOT "+OTASETCAROOT"
#define PROMPT(x) x ":"
#define CMD_WRITE(x) "AT" x "="
#define MAX_BUFF_SIZE 128
uint32_t clockMs=UINT32_MAX-200;
uint32_t millis(){return clockMs;}
bool relayState=false,bleInitialized=true,connected=false,dns=true;
bool retryFleet=false; uint32_t retryFleetAt=0;
struct {bool central(){return connected;} void poll(){}} BLE;
struct IPAddress {IPAddress(int,int,int,int){} int operator[](int){return 20;}};
struct {int hostByName(const char*,IPAddress&){return dns;}} WiFi;
struct {template<class T> void print(T){} template<class T> void println(T){}} Serial;
int failure, calls, bytes, length, installs, receipts, latency;
int declaredCertSize=0, sentCertSize=0;
struct FakeModem {
  bool write(const std::string &prompt,std::string &response,const char *fmt,const char *cmd,const char *path){
    ++calls;assert(prompt=="+OTABEGIN:" && !strcmp(fmt,"%s%s,0\r\n"));
    assert(!strcmp(cmd,"AT+OTABEGIN=") && !strcmp(path,"/u"));
    response=failure==7 ? "-3" : "0";return failure!=1;
  }
  void write_nowait(const std::string &prompt,std::string &,const char *fmt,const char *cmd,int size){
    assert(prompt=="+OTASETCAROOT:" && !strcmp(fmt,"%s%d\r\n") && !strcmp(cmd,"AT+OTASETCAROOT="));
    declaredCertSize=size;
  }
  bool passthrough(const uint8_t *data,size_t n){
    ++calls;sentCertSize=n;assert(n==strlen(ASTRA_ROOT_CA)+1 && data[n-1]==0);
    assert(!memcmp(data,ASTRA_ROOT_CA,n));return failure!=2;
  }
} modem;
void reportVerifiedTransfer(){receipts++;if(failure==6)connected=true;}
struct OTAUpdate {
  enum {OTA_ERROR_NONE=0};
  int result(int n){calls++;return n==failure ? -26 : 0;}
  int begin(const char*){return result(1);}
  int setCACert(const char*){return result(2);}
  int startDownload(const char*,const char*){return result(3) ? -26 : length;}
  int downloadProgress(){clockMs+=latency;return bytes;}
  int verify(){return result(4);}
  int update(const char*){installs++;return result(5);}
};
"""
        test = r"""
void reset(){
  otaActive=otaLocked=relayState=connected=retryFleet=false;otaFailure=nullptr;dns=true;
  calls=installs=receipts=latency=failure=declaredCertSize=sentCertSize=0;backendHost="test.invalid";
  otaExpected=length=bytes=500; strcpy(otaModem,"0.5.0");pendingTicket=String(64,'a');
}
void poll(int ms=500){clockMs+=ms;serviceOta(false);}
void failed(const char *code){assert(!otaActive && otaFailure && !strcmp(code,otaFailure) && !installs);}
int main(){
  const char *codes[]={nullptr,"OTA_INIT_FAILED","OTA_CA_FAILED","OTA_DOWNLOAD_FAILED","OTA_VERIFY_FAILED","OTA_INSTALL_FAILED"};
  for(int n=0;n<=5;++n){
    reset();failure=n;applyPendingRelease(false);assert(pendingTicket.empty());
    bytes=200;poll();assert(!installs);bytes=500;poll();poll();
    if(n) assert(calls==n && otaNative==-26 && !strcmp(otaFailure,codes[n]));
    else assert(!otaFailure && calls==5 && installs==1 && receipts==1 && otaElapsed==1000);
  }
  reset();applyPendingRelease(false);
  assert(declaredCertSize==(int)strlen(ASTRA_ROOT_CA)+1 && sentCertSize==declaredCertSize);
  reset();assert(beginOtaWithoutFormatting(nullptr)==-25 && !calls);
  reset();assert(setTerminatedOtaCA(nullptr)==-25 && !calls);
  assert(setTerminatedOtaCA("")==-25 && !calls);
  reset();relayState=true;applyPendingRelease(false);failed("OTA_NOT_IDLE");assert(!calls);
  reset();failure=7;applyPendingRelease(false);failed("OTA_INIT_FAILED");assert(otaNative==-3);
  reset();dns=false;applyPendingRelease(false);failed("OTA_DNS_FAILED");assert(!calls && retryFleet && uint32_t(millis()-retryFleetAt)>=60000);
  reset();backendHost="abcdefghijklmnopqrstuvwxyzabc.invalid";applyPendingRelease(false);failed("OTA_URL_TOO_LONG");assert(!calls && !otaLocked);
  // Full command including CRLF must fit in the 127 usable buffer bytes.
  assert(strlen(CMD_WRITE(_OTA_DOWNLOAD_START)) + strlen("https://astra-1-uf7q.onrender.com/r/") + 64 + strlen(",/u\r\n") == 125);
  assert(strlen(CMD_WRITE(_OTA_DOWNLOAD_START)) + strlen("https://astra-1-uf7q.onrender.com/api/fleet/release/") + 64 + strlen(",/update.bin\r\n") == 150);
  reset();strcpy(otaModem,"0.4.9");applyPendingRelease(false);failed("OTA_MODEM_UNSUPPORTED");
  reset();strcpy(otaModem,"99.99.99");applyPendingRelease(false);failed("OTA_MODEM_UNKNOWN");
  reset();length=501;applyPendingRelease(false);failed("OTA_SIZE_INVALID");
  reset();applyPendingRelease(false);bytes=-26;poll();failed("OTA_DOWNLOAD_FAILED");
  reset();applyPendingRelease(false);bytes=250;poll();bytes=249;poll();failed("OTA_SIZE_INVALID");
  reset();applyPendingRelease(false);bytes=501;poll();failed("OTA_SIZE_INVALID");
  reset();applyPendingRelease(false);latency=30000;poll();failed("OTA_DOWNLOAD_TIMEOUT");
  reset();applyPendingRelease(false);bytes=200;poll();poll(30000);failed("OTA_DOWNLOAD_TIMEOUT");
  assert(otaBytes==200 && otaElapsed==30500);bytes=500;poll();assert(!installs);
  pendingTicket=String(64,'b');applyPendingRelease(false);failed("OTA_RESTART_REQUIRED");
  reset();applyPendingRelease(false);for(bytes=1;bytes<=6;bytes++)poll(20000);failed("OTA_DOWNLOAD_TIMEOUT");
  reset();applyPendingRelease(false);relayState=true;poll(1);relayState=false;poll();failed("OTA_NOT_IDLE");
  reset();failure=6;applyPendingRelease(false);poll();failed("OTA_NOT_IDLE");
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
            line for line in sketch.splitlines() if line.startswith("const uint32_t WIFI_CONNECT_TIMEOUT_MS")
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


class UnoV4RecoveryTests(UnoRecoveryTests):
    def setUp(self):
        self.enterContext(patch(__name__ + '.SKETCH', ROOT / 'astra_node_uno_r4_v4/astra_node_uno_r4_v4.ino'))

    @unittest.skip('Legacy setup ZIP intentionally tracks the existing firmware, not V4.')
    def test_kit_matches_source(self):
        pass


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
  tick(1000);assert(wifiLoggingReady && reportRetryDue(millis()) && wifiBackoff==30000);
  finishReport(true,true,true,true);assert(wifiBackoff==5000 && !retryFleet && !retryArchive);
  WiFi.state=0;
  tick(5000);assert(!wifiLoggingReady && retryFleet);
  tick(5000);WiFi.state=WL_CONNECTED;tick(1000);
  assert(wifiLoggingReady && reportRetryDue(millis()) && retryFleet && retryArchive);
  finishReport(true,true,true,true);
  // Archive connect failed, Core replied. Retry only Firebase.
  finishReport(false,true,false,false);
  assert(!retryFleet && retryArchive);
  tick(59999);assert(!reportRetryDue(millis()));
  tick(1);assert(reportRetryDue(millis()));
  finishReport(true,true,false,false);
  assert(retryArchive && wifiLoggingReady && !reportRetryDue(millis()));
  tick(60000);assert(reportRetryDue(millis()));
  finishReport(true,true,true,true);assert(!retryArchive);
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
  assert(retryFleet && retryArchive && WiFi.resets==resets+1 && !wifiLoggingReady);
  tick(wifiPollDelay);WiFi.state=WL_CONNECTED;tick(1000);
  assert(wifiLoggingReady && reportRetryDue(millis()) && retryFleet && retryArchive);
  finishReport(true,true,true,true);assert(!retryFleet && !retryArchive && wifiBackoff==5000);
}
"""
