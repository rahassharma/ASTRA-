#!/usr/bin/env python3
"""Exercise the actual two upstream command-handler fragments before/after the patch.

Pass cmds_ota.h from Arduino bridge tag 0.6.0 as argv[1]. Offline after download.
This is a host-side behavioral test, not an ESP32 or hardware test.
"""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(source).hexdigest() == '34aedc65152bc6b9eef7316aed0771611720ec6e3880d04d440d322d7da0b981', 'Not the pinned upstream source'
patch = Path(__file__).with_name('guard-failed-start.patch').resolve()

def fragments(text):
    found = []
    for invocation in ('OTA.startDownload(url.c_str());', 'OTA.startDownload(url.c_str(), path.c_str());'):
        start = text.index('int ota_error = ' + invocation)
        end = text.index('return chAT::CommandStatus::OK;', start)
        found.append(text[start:end] + 'return ota_error;')
    return found

harness = r'''
#include <cassert>
#include <functional>
#include <string>
using std::string;
struct String : string { String(int n) : string(std::to_string(n)) {} String(const string& s) : string(s) {} };
#define _ENDL "\r\n"
struct Server { void write_response_prompt(){} void write_str(const char*){} void write_line_end(){} } srv;
struct FakeOTA {
  int result=0; bool http=false;
  int startDownload(const char*) { http=result>=0; return result; }
  int startDownload(const char*,const char*) { http=result>=0; return result; }
} OTA;
struct Handler;
void otaDownloadProgress(Handler*);
struct Handler {
  std::function<void()> task;
  void addTask(std::function<void()> f) { task=f; }
  int one() { string url="url"; ONE }
  int two() { string url="url", path="/u"; TWO }
};
int nullPolls=0, validPolls=0;
void otaDownloadProgress(Handler*) { if (!OTA.http) ++nullPolls; else ++validPolls; }
int main() {
  for (int which=0; which<2; ++which) for(int result : {-14,-6,-3,0,100}) {
    Handler h; OTA.result=result;
    assert((which ? h.two() : h.one())==result);
    if(h.task) h.task();
  }
#ifdef PATCHED
  assert(nullPolls==0 && validPolls==4);
#else
  assert(nullPolls==6 && validPolls==4);
#endif
}
'''
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    target = tmp / 'UNOR4USBBridge' / 'cmds_ota.h'
    target.parent.mkdir(); target.write_bytes(source)
    original = target.read_text()
    subprocess.run(['patch','-p1','-i',str(patch)], cwd=tmp, check=True, capture_output=True)
    fixed = target.read_text()
    for label, text in [('upstream', original), ('patched', fixed)]:
        a,b=fragments(text)
        cpp=tmp/(label+'.cpp'); exe=tmp/label
        cpp.write_text(harness.replace('ONE', a).replace('TWO', b))
        flags=['-DPATCHED'] if label=='patched' else []
        subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',*flags,str(cpp),'-o',str(exe)],check=True)
        subprocess.run([str(exe)],check=True)
        print(label + ': expected scheduling behavior verified')
