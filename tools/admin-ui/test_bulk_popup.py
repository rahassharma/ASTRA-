"""Browser test for the bulk sketch picker (synthetic data only).

Run with Playwright installed and ASTRA_TEST_CHROMIUM set to a Chromium binary.
The page and all API results are local mocks; no device or cloud is contacted.
"""
import base64
import hashlib
import http.server
import os
from pathlib import Path
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

class EmptyHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type','text/html')
        self.end_headers()
        self.wfile.write(b'<html><body><main id="container"></main></body></html>')
    def log_message(self,*args):
        pass

@unittest.skipUnless(sync_playwright and os.environ.get('ASTRA_TEST_CHROMIUM'), 'requires Playwright and ASTRA_TEST_CHROMIUM')
class BulkPopupBrowserTest(unittest.TestCase):
    def test_selection_masked_header_errors_and_build_review(self):
        httpd=http.server.HTTPServer(('127.0.0.1',0),EmptyHandler)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        self.addCleanup(httpd.server_close);self.addCleanup(httpd.shutdown)
        sketch=b'synthetic approved sketch'
        digest=hashlib.sha256(sketch).hexdigest()
        with sync_playwright() as p:
            binary=os.environ['ASTRA_TEST_CHROMIUM']
            browser=p.chromium.launch(executable_path=None if binary=='auto' else binary,args=['--no-sandbox'])
            page=browser.new_page()
            page.goto(f'http://127.0.0.1:{httpd.server_port}/')
            page.evaluate('''() => {
              window.$=s=>document.querySelector(s);window.esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
              window.preview=false;window.popup={open:true,close(){this.open=false}};
              window.openPanel=(title,html)=>{popup.open=true;document.querySelector('#container').innerHTML=html};
              window.toast=()=>{};window.refresh=()=>{};window.calls=[];
              window.api=async(url,data)=>{calls.push(data);if(data.action==='build_preview') return {target:data.target,source_digest:data.source_digest,devices:data.devices.map(device=>device==='bad'?{device,ready:false,error:'Wi-Fi credentials missing'}:{device,ready:true,revision:2,ping_host:null,ca_fingerprint:'a'.repeat(64)})};throw Error('Unexpected build action')};
            }''')
            page.add_script_tag(path=str(ROOT/'03_Core_OS_App/admin/ota.js'))
            page.add_script_tag(path=str(ROOT/'03_Core_OS_App/admin/fleet.js'))
            page.evaluate('''hash=>{
              window.fixture={ota_ready:true,managed_builder:true,wifi_sync_enabled:true,managed_source_digest:hash,
                farms:[{id:'farm',name:'North Field',district:'Jammu',owner:'owner'}],users:[{id:'owner',email:'farmer@example.test'}],jobs:[],
                devices:[{id:'good',model:'UNO R4 WiFi',farm:'farm',wifi_sync_revision:2,wifi_sync_key_present:true},{id:'bad',model:'UNO R4 WiFi',farm:'farm'}]};
              prepareManagedOTA(fixture,fixture.devices,{selectAll:false});
            }''',digest)
            self.assertIn('farmer@example.test',page.locator('#fleet-form').inner_text())
            self.assertIn('Jammu',page.locator('#fleet-form').inner_text())
            # Preliminary summaries work without worker configuration, version or file.
            page.evaluate("fixture.managed_builder=false;fixture.wifi_sync_enabled=false;fixture.ota_ready=false;prepareManagedOTA(fixture,fixture.devices,{selectAll:false})")
            page.locator('#managed-prelim').click()
            self.assertEqual(page.locator('.managed-row-status pre').count(),2)
            summary=page.locator('.managed-row-status pre').first.inner_text()
            self.assertIn('[stored, hidden, not verified]',summary);self.assertIn('ASTRA_DEVICE_ID "good"',summary)
            self.assertIn('No synced Wi-Fi',page.locator('.managed-row-status').nth(1).inner_text())
            self.assertIn('Build worker is not configured',page.locator('.managed-row-status').first.inner_text())
            self.assertEqual(page.evaluate('calls.length'),0)
            # Real build review continues to use the authenticated server validation.
            page.evaluate("fixture.managed_builder=true;fixture.wifi_sync_enabled=true;fixture.ota_ready=true;prepareManagedOTA(fixture,fixture.devices,{selectAll:false})")
            page.locator('input[name=target]').fill('3.0.5')
            page.locator('input[name=sketch]').set_input_files({'name':'source.ino','mimeType':'text/plain','buffer':sketch})
            self.assertEqual(page.locator('.managed-select:checked').count(),0)
            page.locator('.managed-select').first.check()
            page.locator('#fleet-form [type=submit]').click()
            page.locator('.approve-header').wait_for()
            self.assertEqual(page.locator('.approve-header').count(),1)
            self.assertTrue(page.evaluate("calls.every(c=>c.action==='build_preview')"))
            # A different compatible sketch is uploaded once, hash checked and
            # sent to server review without exposing device credentials.
            page.evaluate("""() => {
              fixture.managed_builder_mode='durable';window.calls=[];
              window.api=async(url,data)=>{calls.push(data);
                if(data.action==='build_upload_source')return {source_digest:window.customDigest};
                if(data.action==='build_preview')return {target:data.target,source_digest:data.source_digest,
                  devices:data.devices.map(device=>({device,ready:true,revision:2,ping_host:null,ca_fingerprint:'a'.repeat(64)}))};
                throw Error('Unexpected action '+data.action);
              };
              prepareManagedOTA(fixture,fixture.devices,{selectAll:false});
            }""")
            custom=(ROOT/'03_Core_OS_App/astra_node_uno_r4_v4/astra_node_uno_r4_v4.ino').read_bytes()
            page.evaluate('hash=>window.customDigest=hash',hashlib.sha256(custom).hexdigest())
            page.locator('input[name=target]').fill('3.0.5')
            page.locator('input[name=sketch]').set_input_files({'name':'custom.ino','mimeType':'text/plain','buffer':custom})
            page.locator('.initial-editor summary').first.click()
            page.locator('.initial-wifi-ssid').first.fill('new-network')
            page.locator('.initial-wifi-password').first.fill('private-fixture-4711')
            page.locator('.managed-select').first.check()
            page.locator('#fleet-form [type=submit]').click()
            page.locator('.approve-header').wait_for()
            self.assertEqual(page.evaluate('calls.map(c=>c.action)'),['build_upload_source','build_preview'])
            self.assertEqual(page.evaluate('calls[0].source_b64'),base64.b64encode(custom).decode())
            self.assertEqual(page.evaluate('calls[1].source_digest'),hashlib.sha256(custom).hexdigest())
            self.assertEqual(page.locator('.header-overrides').count(),1)
            self.assertEqual(page.locator('.build-wifi-ssid').input_value(),'new-network')
            self.assertEqual(page.locator('.build-wifi-password').input_value(),'private-fixture-4711')
            self.assertNotIn('private-fixture-4711',page.locator('#fleet-form').inner_html())
            self.assertIn('ASTRA_MOISTURE_AIR_RAW 16288',page.locator('.header-overrides').input_value())
            self.assertNotIn('fixture password',page.locator('.header-overrides').input_value())
            # Durable mode starts several devices before waiting for builds, and
            # can recover a completed job after the original tab disappeared.
            page.evaluate("""() => {
              fixture.managed_builder_mode='durable';fixture.ota_key_id='fixture';
              AstraOta.getKey=async()=>({});AstraOta.signDigest=async()=>({signature:new Uint8Array(64)});
              window.calls=[];window.jobDevices={};window.api=async(url,data)=>{calls.push(data);
                if(data.action==='build_start_batch')return {jobs:data.devices.map((d,i)=>{let job=String(i+1).padStart(32,'0');jobDevices[job]=d.device;return {job,device:d.device}})};
                if(data.action==='build_status')return {status:'ready',device:window.wrongDevice?'wrong':(jobDevices[data.job] || 'good'),target:'3.0.5',digest:'a'.repeat(64)};
                if(data.action==='build_stage')return {digest:'a'.repeat(64)};
                if(data.action==='build_list'){
                  if(window.showStaged)return {jobs:[{job:'e'.repeat(32),device:'good',target:'3.0.5',status:'staged',digest:'a'.repeat(64)}]};
                  if(window.showPages && data.cursor)return {jobs:[{job:'c'.repeat(32),device:'bad',target:'3.0.5',status:'failed',error:'Older build'}]};
                  return {jobs:[{job:'a'.repeat(32),device:'good',target:'3.0.5',status:'ready',digest:'a'.repeat(64)},{job:'b'.repeat(32),device:'bad',target:'3.0.5',status:'failed',error:'Build failed'}],next_cursor:window.showPages?{created:'2026-01-01T00:00:00.000000Z',job:'a'.repeat(32)}:null};
                }
                if(data.action==='build_discard')return {discarded:true};
                throw Error('Unexpected action '+data.action);
              };
              popup.querySelector=s=>document.querySelector('#container '+s);
              reviewManagedHeaders({fleet:fixture,devices:fixture.devices,pem:null,target:'3.0.5',hash:'x'.repeat(64),review:fixture.devices.map(d=>({device:d.id,ready:true,revision:2,ping_host:null,ca_fingerprint:'a'.repeat(64)}))});
            }""")
            page.locator('#approve-all-headers').click()
            page.locator('#fleet-form [type=submit]').click()
            page.wait_for_function("calls.filter(c=>c.action==='build_stage').length===2",timeout=8000)
            sequence=page.evaluate("calls.map(c=>c.action)")
            self.assertEqual(sequence[0],'build_start_batch')
            self.assertEqual(len(page.evaluate("calls[0].devices")),2)
            page.wait_for_timeout(100)
            self.assertEqual(page.locator('input[name=confirm]').count(),1)
            page.evaluate("recoverDurableBuilds(fixture)")
            page.locator('.recover-select').wait_for()
            page.locator('.recover-discard').nth(1).click()
            page.locator('#fleet-form [type=submit]').click()
            self.assertIn('Type DISCARD',page.locator('#fleet-form .error').inner_text())
            self.assertEqual(page.evaluate("calls.filter(c=>c.action==='build_discard').length"),0)
            page.locator('input[name=confirm]').fill('DISCARD')
            page.locator('#fleet-form [type=submit]').click()
            page.wait_for_function("calls.some(c=>c.action==='build_discard' && c.job==='b'.repeat(32))")
            page.evaluate("recoverDurableBuilds(fixture)")
            page.locator('.recover-select').wait_for()
            page.locator('#recover-select-all').click()
            self.assertEqual(page.locator('.recover-select:checked').count(),1)
            page.locator('#recover-clear').click()
            self.assertEqual(page.locator('.recover-select:checked').count(),0)
            page.locator('#recover-select-all').click()
            page.locator('#fleet-form [type=submit]').click()
            page.wait_for_function("calls.filter(c=>c.action==='build_stage').length===3",timeout=5000)
            page.wait_for_timeout(100)
            self.assertEqual(page.locator('input[name=confirm]').count(),1)

            # Stable recovery pages expose jobs beyond the first page.
            page.evaluate("window.showPages=true;recoverDurableBuilds(fixture)")
            page.locator('#recover-next').wait_for()
            page.locator('#recover-next').click()
            page.wait_for_function("document.querySelector('#fleet-form')?.textContent.includes('Older build')")
            self.assertTrue(page.evaluate("calls.some(c=>c.action==='build_list' && c.cursor?.job==='a'.repeat(32))"))
            page.locator('#recover-refresh').click()
            page.locator('#recover-next').wait_for()
            page.evaluate('window.showPages=false')

            # Never sign or stage a result for a different device.
            page.evaluate("""() => {
              window.wrongDevice=true;window.calls=[];
              reviewManagedHeaders({fleet:fixture,devices:fixture.devices.slice(0,1),pem:null,target:'3.0.5',hash:'x'.repeat(64),review:[{device:'good',ready:true,revision:2,ping_host:null,ca_fingerprint:'a'.repeat(64)}]});
            }""")
            page.locator('#approve-all-headers').click()
            page.locator('#fleet-form [type=submit]').click()
            page.wait_for_function("document.querySelector('#fleet-form .error').textContent.includes('does not match')",timeout=8000)
            self.assertEqual(page.evaluate("calls.filter(c=>c.action==='build_stage').length"),0)
            page.evaluate('window.wrongDevice=false')

            # Previously staged builds remain visible after a browser restart.
            page.evaluate("window.showStaged=true;recoverDurableBuilds(fixture)")
            page.locator('.recover-staged-select').wait_for()
            page.locator('#recover-select-staged').click()
            page.locator('#recover-review-staged').click()
            self.assertEqual(page.locator('input[name=confirm]').count(),1)
            page.evaluate('window.showStaged=false')

            # A persistent worker signer stages without asking the browser for a key.
            page.evaluate("""() => {
              fixture.managed_auto_stage=true;window.calls=[];window.keyRequested=false;
              AstraOta.getKey=async()=>{window.keyRequested=true;throw Error('Browser key must not be used')};
              window.api=async(url,data)=>{calls.push(data);
                if(data.action==='build_start_batch')return {jobs:data.devices.map(d=>({job:'d'.repeat(32),device:d.device}))};
                if(data.action==='build_status_batch')return {jobs:data.jobs.map(job=>({job,status:'ready',device:'good',target:'3.0.5',digest:'a'.repeat(64)}))};
                if(data.action==='build_authorize_sign')return {authorized:data.jobs.length};
                throw Error('Unexpected action '+data.action);
              };
              reviewManagedHeaders({fleet:fixture,devices:fixture.devices.slice(0,1),pem:null,target:'3.0.5',hash:'x'.repeat(64),review:[{device:'good',ready:true,revision:2,ping_host:null,ca_fingerprint:'a'.repeat(64)}]});
            }""")
            page.get_by_text('Replace Wi-Fi in this build').click()
            page.locator('.build-wifi-ssid').fill('fixture-network')
            page.locator('.build-wifi-password').fill('fixture-password')
            page.locator('#approve-all-headers').click()
            page.locator('#fleet-form [type=submit]').click()
            page.locator('input[name=confirm]').wait_for(timeout=8000)
            self.assertEqual(page.evaluate("calls.find(c=>c.action==='build_start_batch').devices[0].wifi_override"),{'ssid':'fixture-network','password':'fixture-password'})
            page.wait_for_function("!document.querySelector('#fleet-form [type=submit]').disabled")
            self.assertEqual(page.evaluate("calls.filter(c=>c.action==='build_authorize_sign').length"),0)
            page.locator('input[name=confirm]').fill('SIGN')
            page.locator('#fleet-form [type=submit]').click()
            page.wait_for_function("calls.some(c=>c.action==='build_authorize_sign' && c.confirm==='SIGN' && c.jobs[0].digest==='a'.repeat(64))")
            self.assertFalse(page.evaluate('window.keyRequested'))
            self.assertEqual(page.evaluate("calls.filter(c=>c.action==='build_stage').length"),0)
            page.evaluate('fixture.managed_auto_stage=false')

            # Actual dialog layout at desktop, laptop and phone widths.
            page.add_style_tag(path=str(ROOT/'03_Core_OS_App/admin/tokens.css'))
            page.add_style_tag(path=str(ROOT/'03_Core_OS_App/admin/components.css'))
            page.add_style_tag(path=str(ROOT/'03_Core_OS_App/admin/panel.css'))
            page.evaluate("""() => {
              document.body.innerHTML='<dialog id="popup"></dialog>';
              window.popup=document.querySelector('#popup');
              window.openPanel=(title,html)=>{popup.classList.remove('bulk-update-popup');popup.innerHTML=html;if(!popup.open)popup.showModal()};
              prepareManagedOTA(fixture,fixture.devices,{selectAll:false});
            }""")
            page.locator('#managed-prelim').click()
            for width in (1440,1280,1024,390):
                page.set_viewport_size({'width':width,'height':900})
                dims=page.locator('.managed-device-table').evaluate("table=>{let w=table.parentElement;return [w.clientWidth,w.scrollWidth]}")
                self.assertLessEqual(dims[1],dims[0]+1, f'horizontal overflow at {width}px')
            self.assertTrue(page.locator('#popup').evaluate("e=>e.classList.contains('bulk-update-popup')"))
            browser.close()

if __name__ == '__main__':
    unittest.main()
