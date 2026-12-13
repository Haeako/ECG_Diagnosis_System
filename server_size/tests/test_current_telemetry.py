"""Regression coverage for current device flags and indication bundles."""
import asyncio
import csv
import io
import struct
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.gateway.edge_gateway import EVENT, PacketDecoder
from src.gateway.live_gateway import Gateway, SessionStore, create_app


def event(flags=0x61, status=1, stamp=6000001):
    return struct.pack('<BBBBQHHBBHHH',5,2,flags,15,stamp,75,800,95,status,1200,2448,0)


@pytest.mark.parametrize('version',[1,5])
@pytest.mark.parametrize('flags,valid,af',[(0x01,None,'unknown'),(0x41,False,'insufficient'),
    (0x61,True,'negative'),(0x63,True,'raw-positive'),(0x65,True,'suspected')])
def test_current_and_legacy_validity(version,flags,valid,af):
    payload=event(flags) if version==5 else EVENT.pack(1,2,flags,15,6000,75,800,95,1,1200,2448,0)
    result=PacketDecoder().decode(payload)
    assert result['af_valid'] is valid and result['af']==af
    assert result['ble_version']==version
    assert result['bpm']==75 and result['rr_ms']==800


def test_bad_sqi_does_not_gate_valid_af():
    r=PacketDecoder().decode(event(0x75,status=0))
    assert r['bpm'] is None and r['af_valid'] is True and r['af']=='suspected'


def test_bundles_and_atomic_rejection():
    d=PacketDecoder();d.anchor=123
    payload=event(0x41)+event(0x61,stamp=7000001)
    result=d.decode_many(payload)
    assert [r['af_valid'] for r in result]==[False,True]
    assert [r['t_us'] for r in result]==[6000001,7000001]
    for malformed in [payload[:-1],event()+event(0x80),event()+bytes(24),event()*9]:
        anchor=d.anchor
        with pytest.raises(ValueError):d.decode_many(malformed)
        assert d.anchor==anchor


def test_gateway_expands_current_payload_to_store_and_subscribers(tmp_path):
    async def run():
        g=Gateway(SessionStore(tmp_path/'telemetry.db'));await g.start()
        queue=asyncio.Queue();g.subscribers.add(queue)
        g.session=g.store.start('ble');sid=g.session
        await g.incoming.put((g.epoch,event(0x41)+event(0x61),'2026-12-06T00:00:00Z'))
        messages=[]
        while len(messages)<2:
            r=await asyncio.wait_for(queue.get(),2)
            if r['type']=='event':messages.append(r)
        assert [r['af_valid'] for r in messages]==[False,True]
        assert g.counters['invalid_packets']==0 and g.counters['packets']==1
        assert len(g.store.packets(sid))==2
        await g.close()
    asyncio.run(run())


def test_export_preserves_valid_invalid_and_unknown(tmp_path):
    app=create_app(tmp_path/'export.db',mock=True)
    with TestClient(app) as client:
        async def seed():
            store=app.state.gateway.store;sid=store.start('ble')
            for flags in [1,0x41,0x61]:
                r=PacketDecoder().decode(event(flags));r.update(v=1,source='ble',epoch=1,received_utc='test')
                store.append(sid,r)
            store.finish(sid,'fixture')
            return sid
        sid=client.portal.call(seed)
        rows=list(csv.DictReader(io.StringIO(client.get(f'/api/v1/sessions/{sid}/export?format=csv').text)))
        assert [r['af_valid'] for r in rows]==['unknown','False','True']
