import json
import tempfile
import unittest
import types
from unittest.mock import patch
from pathlib import Path
import test_sd_database
import verify_sd
from evaluate_session import evaluate


class CardCSV(unittest.TestCase):
    def fixture(self, root):
        run,card,database=test_sd_database.SDDatabase.fixture(self,root)
        p=run/'summary.json';summary=json.loads(p.read_text())
        token='1234567890abcdef1234567890abcdef'
        summary['mode']='sd_card_database';summary['run_token']=token
        summary['stop_ack']=dict(kind='stop',run_token=token,boot_id=7,audit_errors=0,sd_write_errors=0)
        del summary['device'];p.write_text(json.dumps(summary))
        marks=[json.loads(line) for line in (run/'markers.jsonl').read_text().splitlines()]
        journal=f'SESSION,2,{token},7,0001,0\n'
        journal+=''.join(f'MARK,{m["marker"]},{m["mark_reference_us"]},{m["mark_device_us"]},{m["mark_acquired"]}\n' for m in marks)
        journal+='COUNTERS,0,0,0,0,0,0,0,0,0\nEND,5000000,1440,1440,15,0,0\n'
        (card/'J000007.CSV').write_bytes(journal.encode())
        (run/'markers.jsonl').unlink();(run/'sd_manifest.jsonl').unlink()
        return run,card,database

    def test_pc_builds_evidence_from_csv_only(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp))
            (card/'J999999.CSV').write_text('SESSION,2,other,8,FFFF,0\n')
            (card/'DFFFF000.CSV').write_text('unrelated data')
            result=evaluate(run,card)
            self.assertEqual(result['status'],'SHORT_VALIDATION')
            self.assertEqual(result['sd_samples'],1440)
            self.assertTrue((run/'device_from_sd.json').exists())
            self.assertTrue((run/'markers.jsonl').exists())
            self.assertTrue((run/'sd_manifest.jsonl').exists())

    def test_windows_detects_inserted_card_by_run_token(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp))
            fake_ctypes=types.SimpleNamespace(windll=types.SimpleNamespace(kernel32=types.SimpleNamespace(GetLogicalDrives=lambda:1<<4)))
            def drive_path(value):
                return card if str(value)=='E:/' else Path(value)
            with patch.dict('sys.modules',{'ctypes':fake_ctypes}), patch.object(verify_sd.sys,'platform','win32'), patch.object(verify_sd,'Path',side_effect=drive_path), patch('builtins.print'):
                self.assertEqual(verify_sd.wait_for_card(run),card)

    def test_missing_end_cannot_complete(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=card/'J000007.CSV'
            p.write_text('\n'.join(p.read_text().splitlines()[:-1])+'\n')
            with self.assertRaisesRegex(ValueError,'COUNTERS/END'):evaluate(run,card)

    def test_duplicate_run_identity_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp))
            (card/'J000008.CSV').write_bytes((card/'J000007.CSV').read_bytes())
            with self.assertRaisesRegex(ValueError,'found 2'):evaluate(run,card)

    def test_wrong_card_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=card/'J000007.CSV'
            p.write_text(p.read_text().replace('1234567890abcdef1234567890abcdef','0'*32))
            with self.assertRaisesRegex(ValueError,'found 0'):evaluate(run,card)

    def test_reboot_identity_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=run/'summary.json'
            summary=json.loads(p.read_text());summary['stop_ack']['boot_id']=8;p.write_text(json.dumps(summary))
            with self.assertRaisesRegex(ValueError,'does not match'):evaluate(run,card)

    def test_journal_write_error_cannot_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=run/'summary.json'
            summary=json.loads(p.read_text());summary['stop_ack']['audit_errors']=1;p.write_text(json.dumps(summary))
            self.assertEqual(evaluate(run,card)['status'],'FAIL')

    def test_truncated_final_line_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=card/'J000007.CSV'
            p.write_bytes(p.read_bytes().rstrip(b'\n'))
            with self.assertRaisesRegex(ValueError,'Truncated'):evaluate(run,card)


if __name__=='__main__':unittest.main()
