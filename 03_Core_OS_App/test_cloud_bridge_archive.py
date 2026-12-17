"""Admin archive: allowlisted synthetic Firebase streams, never credentials."""
import json
import unittest
from unittest.mock import patch
from cloud_bridge import research_page

class ArchiveTests(unittest.TestCase):
    def fetch(self, stream, records, **options):
        with patch('cloud_bridge.firebase_headers', return_value={}), patch('cloud_bridge.urllib.request.urlopen') as call:
            call.return_value.__enter__.return_value.read.return_value=json.dumps(records).encode()
            result=research_page('https://example.test',stream,**options)
            self.assertIn('/'+stream+'.json?',call.call_args.args[0].full_url)
            return result

    def test_sketch_streams_are_allowlisted_and_unrelated_fields_are_dropped(self):
        reading={'node_id':'board1','timestamp':1700000000000,'moisture_pct':42,
                 'wifi_password':'secret','device_token':'secret'}
        self.assertEqual(self.fetch('readings',{'a':reading})['rows'],[
            {'key':'a','node_id':'board1','timestamp':1700000000000,'moisture_pct':42}])
        decision={'node_id':'board1','source':'firmware','action':'pump_on','reason':'fixture',
                  'crop_id':2,'moisture_threshold_low':28.5,'password':'secret'}
        row=self.fetch('decisions',{'b':decision})['rows'][0]
        self.assertEqual((row['source'],row['crop_id'],row['moisture_threshold_low']),('firmware',2,28.5))
        self.assertNotIn('secret',json.dumps(row))
        with self.assertRaises(ValueError):self.fetch('nodes',{})

    def test_serial_messages_are_restricted_and_pagination_is_stable(self):
        records={'a':{'node_id':'board','tag':'profile','line':'password=secret'},
                 'b':{'node_id':'board','tag':'profile','line':'[PROFILE] Crop profile saved -- cropId=3 moisture[20.0,45.0]'},
                 'c':{'node_id':'board','tag':'autonomy','line':'[AUTO] Soil at 12.0% <= threshold 20.0% -- pump ON (offline autonomy)'}}
        first=self.fetch('serial_log',records,size=2)
        self.assertEqual([r['key'] for r in first['rows']],['c','b'])
        self.assertEqual(first['before'],'b')
        older=self.fetch('serial_log',{'a':records['a'],'b':records['b']},before='b',size=2)
        self.assertEqual(older['rows'][0]['line'],'[Unrecognized serial message hidden]')
        self.assertNotIn('secret',json.dumps(older))

class ArchiveHttpTests(unittest.TestCase):
    def test_archive_requires_admin_and_returns_only_selected_stream(self):
        import test_live
        fixture=test_live.LiveTests(methodName='runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        with patch('cloud_bridge.firebase_headers',return_value={}), patch('cloud_bridge.urllib.request.urlopen') as call:
            call.return_value.__enter__.return_value.read.return_value=(
                b'{"a":{"node_id":"board","tag":"profile","line":"password=secret"}}')
            fixture.post('admin/fleet',{'action':'research','stream':'serial_log'},expected=401)
            self.assertFalse(call.called)
            result=fixture.post('admin/fleet',{'action':'research','stream':'serial_log'},fixture.admin)
            self.assertEqual(result['rows'][0]['line'],'[Unrecognized serial message hidden]')
            self.assertNotIn('secret',json.dumps(result))
            fixture.post('admin/fleet',{'action':'research','stream':'nodes'},fixture.admin,expected=400)

if __name__=='__main__':unittest.main()
