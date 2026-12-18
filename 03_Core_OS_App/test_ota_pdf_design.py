"""OTA report keeps rollout facts across pages while drawing vector charts."""
import unittest
from ota_report_pdf import render

class OtaPdfDesignTests(unittest.TestCase):
    def test_empty_and_multipage_reports(self):
        r = {'batch':'batch', 'target':'4.1', 'created':1, 'finished':2, 'deadline':3, 'reason':'final', 'devices':[]}
        self.assertTrue(render(r).startswith(b'%PDF-'))
        device = {'device':'NODE-1','farm':'Farm','owner':'owner','district':'district','status':'Applied',
                  'before':{'presence':'Online','firmware':'4.0','vitals':{}},
                  'after':{'presence':'Online','firmware':'4.1','seen':2,'vitals':{}},'errors':[]}
        r['devices'] = [device for _ in range(30)]
        pdf = render(r)
        self.assertTrue(pdf.startswith(b'%PDF-'))
        self.assertGreater(pdf.count(b'/Type /Page\n'), 1)

if __name__ == '__main__': unittest.main()
