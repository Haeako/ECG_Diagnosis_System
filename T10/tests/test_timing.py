import unittest,sys,json,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner import Parser,fnv,marker_metrics
from verify_sd import verify
class Timing(unittest.TestCase):
 def test_known_fnv(self):self.assertEqual(fnv(b'hello'),0x4f9f2cab)
 def test_partial_frame(self):
  p=Parser();data=b'{"kind":"status"}';frame=b'T10,'+data+b',FNV='+f'{fnv(data):08x}'.encode()+b'\n';rows=[]
  for b in frame:rows+=p.feed(bytes([b]))
  self.assertEqual(rows,[{'kind':'status'}]);self.assertEqual(p.bad,0)
 def test_bad_crc_rejected(self):
  p=Parser();self.assertEqual(p.feed(b'T10,{},FNV=00000000\n'),[]);self.assertEqual(p.bad,1)
 def test_split_fault(self):
  p=Parser();p.feed(b'ASSERT_');p.feed(b'PARAM(4 0), in rwble.c\n');self.assertEqual(len(p.faults),1)
 def test_split_colored_error_log(self):
  p=Parser();p.feed(b'\x1b[0;31mE (590632) APP_RECOVERY: low state ')
  p.feed(b'task stack\x1b[0m\nW (590632) ECG_APP: state change\n')
  self.assertEqual(p.diagnostic_errors,['E (590632) APP_RECOVERY: low state task stack'])
  self.assertEqual(p.bad,0)
 def test_clock_math(self):
  z=dict(mark_device_us=100,mark_acquired=0,rtt_s=.1)
  m=dict(marker=1,mark_device_us=3600000100,mark_acquired=1296000,mark_reference_us=3600000000,rtt_s=.1)
  r=marker_metrics(z,m);self.assertTrue(r['pass_30s']);self.assertEqual(r['effective_fs_hz'],360)
  m['mark_device_us']+=30000000;self.assertFalse(marker_metrics(z,m)['pass_30s'])
 def test_nonpositive_reference(self):
  with self.assertRaises(ValueError):marker_metrics({},dict(mark_reference_us=0))
class Readback(unittest.TestCase):
 def fixture(self,root):
  run=root/'run';card=root/'card';run.mkdir();card.mkdir()
  data=b'timestamp_ms,raw_adc\n1,100\n4,200\n';(card/'D0001000.CSV').write_bytes(data)
  (run/'sd_manifest.jsonl').write_text(json.dumps(dict(path='/sdcard/D0001000.CSV',bytes=len(data),fnv32=fnv(data)))+'\n')
  (run/'summary.json').write_text(json.dumps(dict(device=dict(processed=2,sd_mark_path='/sdcard/J000001.CSV'))))
  marks=[];lines=[]
  for i in range(4):
   marks.append(dict(kind='mark',marker=i,mark_reference_us=i*1000000,mark_device_us=i*1000000+10,mark_acquired=i*360))
   lines.append(f'{i},{i*1000000},{i*1000000+10},{i*360}')
  (card/'J000001.CSV').write_text('\n'.join(lines)+'\n');(run/'markers.jsonl').write_text('\n'.join(json.dumps(x) for x in marks))
  return run,card
 def test_good_readback(self):
  with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'result') as d:
   run,card=self.fixture(Path(d));self.assertEqual(verify(run,card)['status'],'PASS')
 def test_corruption_rejected(self):
  with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'result') as d:
   run,card=self.fixture(Path(d));(card/'D0001000.CSV').write_bytes(b'bad')
   self.assertEqual(verify(run,card)['status'],'FAIL')
 def test_missing_marker_rejected(self):
  with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'result') as d:
   run,card=self.fixture(Path(d));(card/'J000001.CSV').unlink()
   self.assertEqual(verify(run,card)['status'],'FAIL')
if __name__=='__main__':unittest.main()
