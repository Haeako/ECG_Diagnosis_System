import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runner


class SerialRunner(unittest.TestCase):
    def test_server_keeps_session_until_device_drains(self):
        clock = types.SimpleNamespace(now=0.0)
        clock.perf_counter_ns = lambda: round(clock.now*1e9)
        clock.monotonic = lambda: clock.now
        clock.sleep = lambda seconds: setattr(clock, 'now', clock.now+seconds)
        requests = []
        commands = []
        readings = []
        state = dict(source='ble', connection='connected', session_id=None, counters={})
        serial = types.SimpleNamespace()
        class UART:
            def __init__(self, **kwargs):
                self.frames = b'E (100) ECG_APP: startup diagnostic\n'
                serial.instance = self
            def open(self): pass
            def close(self): pass
            def reset_input_buffer(self): pass
            def flush(self): pass
            def write(self, data):
                command=data.decode().strip();commands.append((clock.now,command))
                if command.startswith('ARM '):
                    self.token=command[4:]
                    self.frames+=f'T10_READY,{self.token}\n'.encode()
                if command.startswith('MARK 1 '):
                    self.frames += b'E (4000) APP_RECOVERY: example error\n'
                if command=='STOP':
                    self.frames = f'T10_STOPPED,{self.token},7,0,0\n'.encode()
            @property
            def in_waiting(self): return len(self.frames)
            def read(self, size):
                readings.append(clock.now)
                data,self.frames=self.frames,b''
                return data
        serial.Serial=UART
        def http(base,path,body=None):
            requests.append((clock.now,path,body))
            if body=={'command':'start'}:state['session_id']='test-session'
            elif body=={'command':'stop'}:
                if not any(command=='STOP' for _,command in commands) or serial.instance.frames:
                    raise AssertionError('Gateway closed before device audit')
                state['session_id']=None
            return dict(state)
        with tempfile.TemporaryDirectory() as temp:
            args=types.SimpleNamespace(server_url='http://localhost',name='ECG-Monitor',port='COM_TEST',
                start_settle=3,duration=4,marks='1,2,3',finish_timeout=10,database=str(Path(temp)/'live.sqlite3'))
            with patch.dict(sys.modules, {'serial':serial}), patch.object(runner,'ROOT',Path(temp)), patch.object(runner,'time',clock), patch.object(runner,'http',http), patch.object(runner,'ctypes',types.SimpleNamespace()), patch('builtins.print') as output:
                runner.run(args)
            self.assertEqual([command for _,command in commands[1:]], ['MARK 0 0','MARK 1 1000000','MARK 2 2000000','MARK 3 3000000','STOP'])
            self.assertTrue(all(not commands[1][0] < when < commands[-1][0] for when,_,_ in requests))
            self.assertTrue(any(commands[1][0] < when < commands[-1][0] for when in readings))
            self.assertTrue(any('example error' in str(call) for call in output.call_args_list))
            summaries=list(Path(temp).glob('result/*/summary.json'))
            self.assertEqual(len(summaries),1)
            self.assertAlmostEqual(json.loads(summaries[0].read_text())['pc_reference_s'],4)
            summary=json.loads(summaries[0].read_text())
            self.assertEqual(summary['mode'],'sd_card_database')
            self.assertEqual(summary['stop_ack']['run_token'],serial.instance.token)
            self.assertNotIn('device',summary)
            self.assertEqual(summary['result'],'DEVICE_ERRORS')
            self.assertEqual(len(summary['diagnostic_errors']),2)
            log=summaries[0].with_name('uart.log').read_text()
            self.assertIn('startup diagnostic', log)
            self.assertIn('example error', log)


if __name__=='__main__': unittest.main()
