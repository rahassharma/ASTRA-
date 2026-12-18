"""OTA report keeps rollout facts across pages while drawing vector charts."""
import unittest
from ota_report_pdf import render, transfer_timing, acknowledged_timing, duration

class OtaPdfDesignTests(unittest.TestCase):
    def test_timing_boundaries_and_missing_values(self):
        report = {'created':100, 'finished':500}
        complete = {'status':'Applied', 'updated':160, 'transfer':{'phase':'install', 'size':1000, 'bytes':1000, 'elapsed_ms':12500}}
        self.assertEqual(transfer_timing(complete), (12500, True))
        self.assertEqual(acknowledged_timing(complete, report), 60)
        self.assertEqual(duration(12.5), '12.5 s')
        self.assertEqual(duration(60), '1 min 00 s')
        partial = {'status':'Failed', 'updated':140, 'transfer':{'phase':'progress', 'size':1000, 'bytes':300, 'elapsed_ms':8000}}
        self.assertEqual(transfer_timing(partial), (8000, False))
        self.assertIsNone(acknowledged_timing(partial, report))
        self.assertEqual(transfer_timing({}), (None, False))
        self.assertEqual(transfer_timing({'transfer':{'phase':'install', 'bytes':1000, 'size':1000, 'elapsed_ms':True}}), (None, False))
        self.assertIsNone(acknowledged_timing({'status':'Applied', 'updated':501}, report))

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
