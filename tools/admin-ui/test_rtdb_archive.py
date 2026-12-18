"""Synthetic browser test for the Admin Firebase decision archive."""
import os
from pathlib import Path
import unittest
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright=None
ROOT=Path(__file__).resolve().parents[2]

@unittest.skipUnless(sync_playwright and os.environ.get('ASTRA_TEST_CHROMIUM'), 'requires Playwright and Chromium')
class ArchiveBrowserTest(unittest.TestCase):
    def test_decisions_are_visible_paged_escaped_and_fail_independently(self):
        with sync_playwright() as p:
            binary=os.environ['ASTRA_TEST_CHROMIUM']
            browser=p.chromium.launch(executable_path=None if binary=='auto' else binary,args=['--no-sandbox'])
            page=browser.new_page()
            page.set_content('''<section id="card"><button data-archive-newest>Newest</button><button data-archive-older>Older</button><div data-archive-rows></div></section>''')
            page.evaluate('''() => {
                window.esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
                window.fmtDate=t=>t?String(t):'never';window.calls=[];window.fail=false;
                window.api=async(url,data)=>{calls.push(data);if(window.fail)throw Error('Archive unavailable');
                    return data.before?{rows:[{node_id:'older',source:'firmware',action:'pump_off',reason:'older'}],before:null}:
                    {rows:[{node_id:'<img src=x onerror=alert(1)>',source:'firmware',action:'pump_on',reason:'low moisture',crop_name:'wheat',timestamp:1000}],before:'cursor'};};
            }''')
            page.add_script_tag(path=str(ROOT/'03_Core_OS_App/admin/fleet.js'))
            page.evaluate("mountFirebaseDecisions(document.querySelector('#card'), new AbortController().signal, {panel:document.querySelector('#card'),devices:[],selection:()=>({farm:'',device:''})})")
            self.assertIn('low moisture',page.locator('[data-archive-rows]').inner_text())
            self.assertIn('<img',page.locator('[data-archive-rows]').inner_text())
            self.assertEqual(page.locator('[data-archive-rows] img').count(),0)
            page.locator('[data-archive-older]').click()
            page.wait_for_function("document.querySelector('[data-archive-rows]').textContent.includes('older')")
            self.assertTrue(page.locator('[data-archive-older]').is_disabled())
            self.assertEqual(page.evaluate('calls[1].before'),'cursor')
            page.evaluate('window.fail=true')
            page.locator('[data-archive-newest]').click()
            page.wait_for_function("document.querySelector('[data-archive-rows]').textContent.includes('Archive unavailable')")
            self.assertTrue(page.locator('[data-archive-older]').is_disabled())
            browser.close()

if __name__=='__main__':unittest.main()
