from contextlib import closing
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate_session import evaluate


class SDDatabase(unittest.TestCase):
    def fixture(self, root):
        run, card = root/'run', root/'card'
        run.mkdir(); card.mkdir()
        database = root/'live.sqlite3'
        device = dict(boot_id=7, processed=1440, acquired=1440, sd_session='0001',
                      sd_mark_path='/sdcard/J000007.CSV', mark_mask=15,
                      mixed_fallback=False, sd_write_errors=0)
        marks = [dict(kind='mark', boot_id=7, marker=i, mark_reference_us=i*1000000,
                      mark_device_us=1000000+i*1000000, mark_acquired=i*360) for i in range(4)]
        summary = dict(mode='sd_database', device=device, session_id='real-session',
                       database=str(database), pc_marks=[dict(marker=i, reference_us=i*1000000) for i in range(4)],
                       targets=[1,2,3], duration_requested_s=4, pc_reference_s=4,
                       server_initial={'counters':{}}, server_final={'counters':{}},
                       audit_errors=[], uart_bad_frames=0, uart_faults=[])
        (run/'summary.json').write_text(json.dumps(summary))
        (run/'markers.jsonl').write_text(''.join(json.dumps(m)+'\n' for m in marks))
        data = 'timestamp_ms,raw_adc,notch_49_51hz\n' + ''.join(f'{1000+(i+1)*1000//360},2000,{i%37-18}\n' for i in range(1440))
        (card/'D0001000.CSV').write_bytes(data.encode())
        (card/'E0001.CSV').write_bytes(b'timestamp_ms,event_type\n')
        manifest = [dict(path='/sdcard/'+name, boot_id=7, bytes=(card/name).stat().st_size)
                    for name in ('D0001000.CSV','E0001.CSV')]
        (run/'sd_manifest.jsonl').write_text(''.join(json.dumps(m)+'\n' for m in manifest))
        journal = 'SESSION,7,0001,0\n' + ''.join(f'MARK,{m["marker"]},{m["mark_reference_us"]},{m["mark_device_us"]},{m["mark_acquired"]}\n' for m in marks)
        (card/'J000007.CSV').write_text(journal + 'END,'+json.dumps(device)+'\n')
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('CREATE TABLE live_sessions(id TEXT, source TEXT, status TEXT, ended_utc TEXT)')
            db.execute("INSERT INTO live_sessions VALUES('real-session','ble','complete','end')")
            db.execute('CREATE TABLE live_packets(id INTEGER PRIMARY KEY, session_id TEXT, payload TEXT)')
            for index in range(0,1440,32):
                samples=[dict(scheduled_us=1000000+(i+1)*1000000//360, v=i%37-18) for i in range(index,min(index+32,1440))]
                packet=dict(source='ble', type='waveform', timestamp_kind='scheduled_sample_grid_us',
                            sample_index=index, samples=samples)
                db.execute('INSERT INTO live_packets(session_id,payload) VALUES(?,?)',('real-session',json.dumps(packet)))
            # Unrelated data must never enter the evaluated session.
            db.execute('INSERT INTO live_packets(session_id,payload) VALUES(?,?)',('other','{}'))
        return run, card, database

    def test_complete_short_run(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));result=evaluate(run,card)
            self.assertEqual(result['status'],'SHORT_VALIDATION')
            self.assertEqual(result['database_samples'],1440)
            self.assertFalse(result['t10_pass'])

    def test_database_value_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,database=self.fixture(Path(temp))
            with closing(sqlite3.connect(database)) as db, db:
                packet=json.loads(db.execute('SELECT payload FROM live_packets WHERE id=1').fetchone()[0])
                packet['samples'][0]['v']+=1
                db.execute('UPDATE live_packets SET payload=? WHERE id=1',(json.dumps(packet),))
            result=evaluate(run,card)
            self.assertEqual(result['status'],'FAIL');self.assertEqual(result['waveform_mismatches'],1)

    def test_error_log_rejects_otherwise_matching_data(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=run/'summary.json'
            summary=json.loads(p.read_text())
            summary['diagnostic_errors']=['E (1) APP_RECOVERY: low state task stack']
            p.write_text(json.dumps(summary))
            result=evaluate(run,card)
            self.assertEqual(result['status'],'FAIL')
            self.assertEqual(result['waveform_mismatches'],0)

    def test_missing_tail_packet(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,database=self.fixture(Path(temp))
            with closing(sqlite3.connect(database)) as db, db:
                db.execute("DELETE FROM live_packets WHERE id=(SELECT MAX(id) FROM live_packets WHERE session_id='real-session')")
            self.assertEqual(evaluate(run,card)['status'],'FAIL')

    def test_missing_first_packet(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,database=self.fixture(Path(temp))
            with closing(sqlite3.connect(database)) as db, db:db.execute('DELETE FROM live_packets WHERE id=1')
            self.assertEqual(evaluate(run,card)['status'],'FAIL')

    def test_sd_journal_modified(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=card/'J000007.CSV'
            p.write_text(p.read_text().replace('MARK,1,1000000','MARK,1,2000000'))
            self.assertEqual(evaluate(run,card)['status'],'FAIL')

    def test_partial_database_session(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,database=self.fixture(Path(temp))
            with closing(sqlite3.connect(database)) as db, db:db.execute("UPDATE live_sessions SET status='partial'")
            self.assertEqual(evaluate(run,card)['status'],'FAIL')

    def test_missing_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=run/'markers.jsonl'
            p.write_text('\n'.join(p.read_text().splitlines()[1:])+'\n')
            self.assertEqual(evaluate(run,card)['status'],'FAIL')

    def test_reboot_in_audit(self):
        with tempfile.TemporaryDirectory() as temp:
            run,card,_=self.fixture(Path(temp));p=run/'markers.jsonl'
            p.write_text(p.read_text().replace('"boot_id": 7','"boot_id": 8'))
            self.assertEqual(evaluate(run,card)['status'],'FAIL')


if __name__=='__main__':unittest.main()
