"""Recover-build cleanup: local mocked browser test, no cloud access."""
import os
import unittest
from pathlib import Path
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[2]

@unittest.skipUnless(sync_playwright and os.getenv('ASTRA_TEST_CHROMIUM'), 'requires Playwright and ASTRA_TEST_CHROMIUM')
class RecoverCleanupTest(unittest.TestCase):
    def test_confirm_and_protect_staged_and_running(self):
        with sync_playwright() as pw:
            binary = os.environ['ASTRA_TEST_CHROMIUM']
            browser = pw.chromium.launch(executable_path=None if binary == 'auto' else binary, args=['--no-sandbox'])
            page = browser.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.set_content('<dialog id="popup"></dialog>')
            page.evaluate('''() => {
              window.$=s=>document.querySelector(s);window.popup=$('#popup');
              popup.close=()=>popup.removeAttribute('open');
              window.openPanel=(title,body)=>{popup.innerHTML='<h2>'+title+'</h2>'+body;popup.setAttribute('open','')};
              window.preview=false;window.esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
              window.toast=()=>{};window.refresh=()=>{};window.calls=[];
              window.api=async(url,p)=>{calls.push(p);if(p.action==='build_list')return {jobs:[
                {job:'a'.repeat(32),device:'dev',target:'4.1.0',status:'ready',size:12000},
                {job:'b'.repeat(32),device:'dev',target:'4.1.1',status:'failed'},
                {job:'c'.repeat(32),device:'dev',target:'4.1.2',status:'staged'},
                {job:'d'.repeat(32),device:'dev',target:'4.1.3',status:'building'}]};
                if(p.action==='build_discard')return {discarded:p.job[0]==='a'};throw Error('Unexpected request')};
              window.fixture={managed_builder_mode:'durable',managed_auto_stage:true,devices:[{id:'dev',model:'UNO R4 WiFi'}]};
            }''')
            page.add_script_tag(path=str(ROOT/'03_Core_OS_App/admin/fleet.js'))
            page.evaluate('recoverDurableBuilds(fixture)')
            page.wait_for_selector('.recover-delete-select')
            self.assertEqual(page.locator('.recover-delete-select').count(), 2)
            page.locator('.recover-delete-select').nth(0).check()
            page.locator('.recover-delete-select').nth(1).check()
            page.locator('#recover-delete-selected').click()
            page.locator('#delete-build-run').click()
            self.assertIn('Type DELETE', page.locator('#delete-build-status').inner_text())
            self.assertEqual(page.evaluate("calls.filter(c=>c.action==='build_discard').length"), 0)
            page.locator('#delete-build-confirm').fill('DELETE')
            page.locator('#delete-build-run').click()
            page.get_by_text('1 deleted; 1 already staged or unavailable', exact=False).wait_for()
            calls = page.evaluate("calls.filter(c=>c.action==='build_discard').map(c=>c.job)")
            self.assertEqual(calls, ['a'*32, 'b'*32])
            self.assertFalse(errors)
            browser.close()

if __name__ == '__main__':
    unittest.main()
