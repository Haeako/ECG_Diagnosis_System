import asyncio
from pathlib import Path
import sys
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.module.live_sqi import LiveSQIWindow
from src.gateway.live_gateway import Gateway,SessionStore
from src.module import SQI


def packet(index,count=90,gap=0):
    return dict(type='waveform',sample_rate_hz=360,amplitude_unit='adc_counts',adc_counts_per_mv=200,
        sample_index=index,missing_samples=gap,samples=[dict(v=200,scheduled_us=((i+1)*1000000)//360)
        for i in range(index,index+count)])


def test_full_windows_preserve_units_and_no_future_padding():
    buffer=LiveSQIWindow();outputs=[]
    for i in range(0,3600,90):outputs+=buffer.accept(packet(i),'one')
    assert len(outputs)==1 and outputs[0]['samples']==[200.]*3600
    assert outputs[0]['sample_start_index']==0 and outputs[0]['sample_end_index']==3599
    assert buffer.accept(packet(3600,30),'one')==[]


def test_gap_and_epoch_reset_never_join_two_segments():
    buffer=LiveSQIWindow()
    assert not buffer.accept(packet(0,3500),'one')
    assert not buffer.accept(packet(3501,100,gap=1),'one')
    assert len(buffer.samples)==100
    assert not buffer.accept(packet(0,100),'two')
    assert len(buffer.samples)==100
    assert not buffer.accept(dict(type='waveform',samples=[]),'two')
    assert buffer.samples==[]


def test_sliding_windows_use_two_second_hop_and_preserve_snapshots():
    buffer=LiveSQIWindow()
    first=buffer.accept(packet(0,3600),'one')[0]
    assert buffer.accept(packet(3600,719),'one')==[]
    second=buffer.accept(packet(4319,1),'one')[0]
    third=buffer.accept(packet(4320,720),'one')[0]
    for window,start in zip((first,second,third),(0,720,1440)):
        assert len(window['samples'])==3600
        assert window['sample_start_index']==start
        assert window['sample_end_index']==start+3599
        assert window['window_start_us']==((start+1)*1000000)//360
        assert window['window_end_us']==((start+3600)*1000000)//360
    assert not buffer.accept(packet(5041,720,gap=1),'one')
    recovered=buffer.accept(packet(5761,2880),'one')[0]
    assert recovered['sample_start_index']==5041


def test_gateway_computes_server_quality_in_background(tmp_path,monkeypatch):
    calls=[]
    def compute(values,fs):
        calls.append((len(values),fs))
        return dict(status='ok',method='orphanidou2015_charlton_template',features=None,quality_label='acceptable')
    monkeypatch.setattr(SQI,'evaluate_mv',compute)
    async def run():
        gateway=Gateway(SessionStore(tmp_path/'sqi.sqlite'))
        await gateway.start()
        try:
            for i in range(0,3600,90):gateway.feed_sqi(packet(i))
            async def ready():
                while gateway.server_sqi is None or gateway.server_sqi['status']!='ok':await asyncio.sleep(.01)
            await asyncio.wait_for(ready(),3)
            state=gateway.state()
            assert state['server_sqi']['source']=='server'
            assert state['server_sqi']['quality_label']=='acceptable'
            assert state['server_sqi_age_s'] is not None
            assert calls==[(3600,360)]
        finally:await gateway.close()
    asyncio.run(run())
