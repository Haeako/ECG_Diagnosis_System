import asyncio
import hashlib
import json
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
from fastapi import HTTPException
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.recordings import RecordingService,recording_windows
from src.gateway.live_gateway import create_app
from fastapi.testclient import TestClient


def waveform(n=7205,gap=None):
    rows=['timestamp_ms,notch_49_51hz']
    for i in range(n):rows.append(f'{1000+i*1000//360+(100 if gap is not None and i>=gap else 0)},{i%100-900}')
    return ('\n'.join(rows)+'\n').encode()


class SDClient:
    is_connected=True
    def __init__(self,content,bad_crc=False,mode=2,name=b'D1234000.CSV',disconnect=False):
        self.content=content;self.bad_crc=bad_crc;self.mode=mode;self.name=name
        self.position=0;self.reply=b'';self.ended=False;self.disconnect=disconnect
    async def write_gatt_char(self,uuid,payload,response):
        seq,op=struct.unpack('<IB',payload);kind=4;body=b'';status=0
        if op==0:kind=6;body=bytes([self.mode,0])
        elif op==1:
            if self.mode!=2:kind=5;status=1;body=b'Not IDLE'
            else:kind=1;body=struct.pack('<I',len(self.content))+self.name
        elif op==2:
            if self.disconnect:raise OSError('BLE link lost')
            if self.position<len(self.content):
                chunk=self.content[self.position:self.position+480];kind=2
                body=struct.pack('<I',self.position)+chunk;self.position+=len(chunk)
            elif not self.ended:
                kind=3;body=struct.pack('<II',len(self.content),zlib.crc32(self.content)^int(self.bad_crc));self.ended=True
        self.reply=struct.pack('<IBB',seq,kind,status)+body
    async def read_gatt_char(self,uuid):return self.reply


def service(tmp_path,**options):
    client=SDClient(waveform(),**options)
    gateway=SimpleNamespace(client=client,session=None,sync_busy=False,connection='connected',lock=asyncio.Lock(),state=lambda:{'streaming':False})
    return RecordingService(tmp_path,gateway,None)


@pytest.mark.parametrize('options,error',[
    ({},None),({'bad_crc':True},'CRC'),({'mode':3},'IDLE'),
    ({'name':b'../bad.CSV'},'filename'),({'disconnect':True},'link lost')])
def test_verified_sync_or_no_partial_recording(tmp_path,options,error):
    async def run():
        s=service(tmp_path,**options);s.start_sync();assert s.gateway.sync_busy
        await asyncio.gather(*s.tasks)
        assert not s.gateway.sync_busy
        if error:
            assert s.sync['status']=='error' and error in s.sync['error'];assert not s.records()
        else:
            assert s.sync['status']=='complete';assert len(s.records())==1
            record=s.records()[0];assert record['sha256']==hashlib.sha256(waveform()).hexdigest()
            assert (s.folder(record['id'])/'data.csv').read_bytes()==waveform()
        assert not list(tmp_path.glob('*.part'))
    asyncio.run(run())


def test_sync_rejects_active_gateway_and_duplicate(tmp_path):
    async def run():
        s=service(tmp_path);s.gateway.session='active'
        with pytest.raises(HTTPException,match='Stop recording'):s.start_sync()
        s.gateway.session=None;s.start_sync()
        with pytest.raises(HTTPException,match='already running'):s.start_sync()
        await asyncio.gather(*s.tasks)
    asyncio.run(run())


def test_windows_keep_gaps_and_discard_tail(tmp_path):
    p=tmp_path/'record.csv';p.write_bytes(waveform())
    windows=list(recording_windows(p));assert len(windows)==2
    assert len(windows[0][1])==3600 and windows[0][1][0]==-4.5
    p.write_bytes(waveform(gap=3500))
    assert len(list(recording_windows(p)))==1
    p.write_text('timestamp_ms,notch_49_51hz\n1000,nan\n')
    with pytest.raises(ValueError,match='Nonfinite'):list(recording_windows(p))


def test_analysis_job_uses_whole_file_and_reports_failures(tmp_path,monkeypatch):
    from src import inference_api
    seen=[]
    async def infer(samples,rid,wid,start):
        seen.append(wid);return {'window_id':wid,'analysis_mode':'recording'}
    monkeypatch.setattr(inference_api,'recording_window',infer)
    async def run():
        s=service(tmp_path);s.start_sync();await asyncio.gather(*s.tasks)
        rid=s.records()[0]['id'];s.start_analysis(rid)
        with pytest.raises(HTTPException,match='already running'):s.start_analysis(rid)
        await asyncio.gather(*s.tasks)
        assert seen==['0','1'];assert s.analysis_state(rid)['status']=='complete'
        assert len((s.folder(rid)/'results.jsonl').read_text().splitlines())==2
        async def unavailable(*args):raise RuntimeError('Model unavailable')
        monkeypatch.setattr(inference_api,'recording_window',unavailable)
        s.start_analysis(rid);await asyncio.gather(*s.tasks)
        assert s.analysis_state(rid)['status']=='error'
        assert 'Model unavailable' in s.analysis_state(rid)['error']
    asyncio.run(run())


def test_recording_routes_and_start_lock(tmp_path):
    app=create_app(tmp_path/'live.sqlite3',mock=True)
    with TestClient(app) as client:
        assert client.get('/api/v1/recordings').json()==[]
        assert client.post('/api/v1/recordings/sync').status_code==409
        app.state.gateway.sync_busy=True
        assert client.post('/api/v1/command',json={'command':'start'}).status_code==409
        app.state.gateway.sync_busy=False
        assert client.get('/api/v1/recordings/not-a-hash/download').status_code==404


def test_restart_marks_running_analysis_interrupted(tmp_path):
    folder=tmp_path/('a'*64);folder.mkdir();(folder/'analysis.json').write_text(json.dumps({'status':'running'}))
    s=service(tmp_path)
    assert json.loads((folder/'analysis.json').read_text())['status']=='error'
