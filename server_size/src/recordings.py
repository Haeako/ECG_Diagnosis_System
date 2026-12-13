"""Idle-only SD transfer and background analysis of immutable, verified files."""
import asyncio
import contextlib
import csv
import hashlib
import json
import math
import re
import struct
import time
import uuid
import zlib
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

SYNC_UUID='7b9a0004-6e6f-4e69-8d65-636700000001'


def recording_windows(path):
    """Bounded memory; preserve gaps and never fabricate a completed window."""
    with Path(path).open(newline='',encoding='utf-8-sig') as stream:
        first=stream.readline().strip()
        fallback=first.startswith('#SAMPLE,')
        header=first.removeprefix('#SAMPLE,').split(',')
        if not {'timestamp_ms','notch_49_51hz'}.issubset(header):
            raise ValueError('This file is an event journal, not a waveform recording')
        samples=[];last=None;start=None
        for fields in csv.reader(stream):
            if not fields:continue
            if fallback:
                if fields[0]!='SAMPLE':continue
                fields=fields[1:]
            if len(fields)!=len(header):raise ValueError('Malformed SD sample row')
            row=dict(zip(header,fields));stamp=float(row['timestamp_ms']);value=float(row['notch_49_51hz'])
            if not math.isfinite(stamp) or not math.isfinite(value):raise ValueError('Nonfinite SD sample')
            if last is not None and not 0<stamp-last<=4.5:samples=[];start=None
            if not samples:start=stamp
            # Match the firmware's fixed counts/200 normalized model input.
            samples.append(value/200.0);last=stamp
            if len(samples)==3600:
                yield start,samples
                samples=[];start=None


class RecordingService:
    def __init__(self,root,gateway,app):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.gateway=gateway;self.app=app;self.tasks=set();self.sequence=0
        self.sync={'status':'idle','files':0,'bytes':0};self.analysis={}
        self.on_waveform = None
        # Incomplete files are never listed. Inference jobs cannot resume silently.
        for path in self.root.glob('*/analysis.json'):
            state=json.loads(path.read_text())
            if state.get('status') in ('queued','running'):
                state.update(status='error',error='Server restarted; run analysis again')
                self.save(path,state)

    @staticmethod
    def save(path,value):
        path=Path(path);part=path.with_suffix(path.suffix+'.tmp')
        part.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');part.replace(path)

    def spawn(self,coro):
        task=asyncio.create_task(coro);self.tasks.add(task);task.add_done_callback(self.tasks.discard)

    async def close(self):
        for task in self.tasks:task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)

    def folder(self,rid):
        if not re.fullmatch(r'[a-f0-9]{64}',rid):raise HTTPException(404,'Recording not found')
        folder=self.root/rid
        if not (folder/'recording.json').is_file():raise HTTPException(404,'Recording not found')
        return folder

    def records(self):
        rows=[]
        for p in self.root.glob('*/recording.json'):
            row=json.loads(p.read_text());job=p.with_name('analysis.json')
            state=json.loads(job.read_text()) if job.exists() else {'status':'idle','windows':0}
            row['analysis']={key:state.get(key) for key in ('status','windows','error')}
            rows.append(row)
        return sorted(rows,key=lambda x:x['synced_utc'],reverse=True)

    async def exchange(self,client,op):
        self.sequence=(self.sequence+1)&0xffffffff
        seq=self.sequence
        await asyncio.wait_for(client.write_gatt_char(SYNC_UUID,struct.pack('<IB',seq,op),response=True),5)
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            frame=bytes(await asyncio.wait_for(client.read_gatt_char(SYNC_UUID),5))
            if len(frame)>=6:
                rid,kind,status=struct.unpack_from('<IBB',frame)
                if rid==seq and kind:
                    if status or kind==5:raise RuntimeError(frame[6:].decode('utf-8','replace'))
                    return kind,frame[6:]
            await asyncio.sleep(.02)
        raise TimeoutError('Firmware sync response timed out')

    def start_sync(self):
        g=self.gateway
        if self.sync['status']=='running' or g.sync_busy:raise HTTPException(409,'Sync already running')
        if g.session or g.state()['streaming']:raise HTTPException(409,'Stop recording before sync')
        if g.connection!='connected' or not g.client:raise HTTPException(409,'Connect the device first')
        self.sync={'status':'running','files':0,'bytes':0,'current_file':None,'error':None}
        g.sync_busy=True
        self.spawn(self.run_sync());return self.sync.copy()

    async def run_sync(self):
        g=self.gateway;client=g.client;stream=None;part=None;reserved=False
        try:
            async with g.lock:
                if g.session or g.client is not client or not client.is_connected:raise RuntimeError('Device/session changed before sync')
                kind,state=await self.exchange(client,0)
                if kind!=6 or len(state)!=2 or state[0]!=2 or state[1]:raise RuntimeError('Device must report IDLE and no active sync')
                kind,body=await self.exchange(client,1);reserved=True
                while True:
                    if kind==1:
                        if stream is not None or len(body)<5:raise RuntimeError('Unexpected file header')
                        expected=struct.unpack_from('<I',body)[0];name=body[4:].decode('ascii')
                        if not re.fullmatch(r'[A-Za-z0-9_-]{1,63}\.(?:CSV|csv|txt)',name):raise RuntimeError('Unsafe filename from device')
                        part=self.root/(uuid.uuid4().hex+'.part');stream=part.open('wb');offset=crc=0;digest=hashlib.sha256()
                        self.sync.update(current_file=name,file_size=expected,file_bytes=0)
                    elif kind==2:
                        if stream is None or len(body)<=4:raise RuntimeError('Data without a file')
                        position=struct.unpack_from('<I',body)[0];chunk=body[4:]
                        if position!=offset or offset+len(chunk)>expected:raise RuntimeError('Missing/oversized SD chunk')
                        stream.write(chunk);digest.update(chunk);crc=zlib.crc32(chunk,crc);offset+=len(chunk)
                        self.sync['bytes']+=len(chunk);self.sync['file_bytes']=offset
                    elif kind==3:
                        if stream is None or len(body)!=8:raise RuntimeError('Unexpected file completion')
                        size,checksum=struct.unpack('<II',body)
                        if size!=offset or size!=expected or checksum!=crc:raise RuntimeError('SD size/CRC verification failed')
                        stream.close();stream=None;rid=digest.hexdigest();folder=self.root/rid;folder.mkdir(exist_ok=True)
                        part.replace(folder/'data.csv');part=None
                        with (folder/'data.csv').open(encoding='utf-8-sig') as source:header=source.readline()
                        from .gateway.live_gateway import utc
                        meta=dict(id=rid,name=name,size=size,sha256=rid,crc32=checksum,synced_utc=utc(),
                                  waveform='notch_49_51hz' in header,sample_rate_hz=360)
                        self.save(folder/'recording.json',meta);self.sync['files']+=1
                        if meta['waveform'] and self.on_waveform:
                            await self.on_waveform(meta, folder/'data.csv')
                    elif kind==4:
                        if stream is not None:raise RuntimeError('Sync ended with incomplete file')
                        self.sync.update(status='complete',current_file=None);return
                    else:raise RuntimeError(f'Unexpected sync packet kind {kind}')
                    kind,body=await self.exchange(client,2)
        except asyncio.CancelledError:
            self.sync.update(status='error',error='Sync cancelled');raise
        except Exception as error:
            self.sync.update(status='error',error=str(error))
        finally:
            if stream:stream.close()
            if part:part.unlink(missing_ok=True)
            if reserved and client and client.is_connected:
                with contextlib.suppress(Exception):await self.exchange(client,3)
            g.sync_busy=False

    def analysis_state(self,rid):
        path=self.folder(rid)/'analysis.json'
        return json.loads(path.read_text()) if path.exists() else {'status':'idle','windows':0}

    def start_analysis(self,rid):
        folder=self.folder(rid)
        if not json.loads((folder/'recording.json').read_text())['waveform']:raise HTTPException(422,'Event journals do not contain waveform samples')
        state=self.analysis_state(rid)
        if state['status'] in ('queued','running'):raise HTTPException(409,'Analysis already running')
        state={'status':'queued','windows':0,'error':None,'id':rid}
        self.save(folder/'analysis.json',state);self.spawn(self.run_analysis(rid));return state

    async def run_analysis(self,rid):
        from . import inference_api
        folder=self.folder(rid);path=folder/'analysis.json'
        state={'status':'running','windows':0,'error':None,'id':rid,'latest':None}
        self.save(path,state)
        try:
            iterator=recording_windows(folder/'data.csv')
            # Keep blocking CSV reads and model work off the event loop.
            def take():return next(iterator,None)
            with (folder/'results.jsonl').open('w',encoding='utf-8') as output:
                while True:
                    item=await asyncio.to_thread(take)
                    if item is None:break
                    start,samples=item
                    result=await inference_api.recording_window(samples,rid,str(state['windows']),start)
                    output.write(json.dumps(result)+'\n');output.flush()
                    state['windows']+=1;state['latest']=result
                    self.save(path,state)
            if not state['windows']:raise ValueError('No complete contiguous 10-second windows in recording')
            state['status']='complete'
        except asyncio.CancelledError:
            state.update(status='error',error='Analysis interrupted');raise
        except Exception as error:state.update(status='error',error=str(error))
        finally:self.save(path,state)


def recording_router(service):
    router=APIRouter(prefix='/api/v1/recordings',tags=['recordings'])
    @router.get('')
    async def records():return service().records()
    @router.post('/sync')
    async def sync():return service().start_sync()
    @router.get('/sync')
    async def sync_status():return service().sync
    @router.post('/{rid}/analysis')
    async def analyze(rid:str):return service().start_analysis(rid)
    @router.get('/{rid}/analysis')
    async def analysis(rid:str):return service().analysis_state(rid)
    @router.get('/{rid}/download')
    async def download(rid:str):
        folder=service().folder(rid);meta=json.loads((folder/'recording.json').read_text())
        return FileResponse(folder/'data.csv',filename=meta['name'],media_type='text/csv')
    @router.get('/{rid}/results')
    async def results(rid:str):
        folder=service().folder(rid);state=service().analysis_state(rid)
        if state['status'] not in ('complete','error') or not (folder/'results.jsonl').exists():raise HTTPException(409,'No completed analysis results')
        return FileResponse(folder/'results.jsonl',filename=f'{rid}-analysis.jsonl',media_type='application/x-ndjson')
    return router
