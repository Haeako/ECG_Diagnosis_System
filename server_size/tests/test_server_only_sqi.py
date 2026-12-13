"""Current no-device-SQI packets, physical units and one template quality method."""
import struct
import sys
from pathlib import Path
import numpy as np
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.gateway.edge_gateway import PacketDecoder
from src.gateway.live_gateway import create_app
from src.module import SQI
from src.pipeline import DeviceResult,assemble_features


def test_current_server_only_event_keeps_bpm_rr_and_af():
    payload=struct.pack('<BBBBQHHBBHHH',5,2,0x65,0,90000012345,75,800,255,2,8765,15000,3)
    decoder=PacketDecoder()
    events=decoder.decode_many(payload+payload)
    for event in events:
        assert event['bpm']==75 and event['rr_ms']==800
        assert event['sqi_score'] is None and event['device_sqi_available'] is False
        assert event['sqi_source']=='server' and event['af']=='suspected'
        assert event['af_valid'] is True and event['t_us']==90000012345


def test_waveform_physical_units_preserve_original_counts():
    payload=struct.pack('<BBBBIQ3h',4,1,3,1,7,90000000001,-200,0,400)
    message=PacketDecoder().decode(payload)
    assert message['sample_rate_hz']==360 and message['amplitude_calibrated'] is False
    assert [s['v'] for s in message['samples']]==[-200,0,400]
    assert all('mv' not in s for s in message['samples'])
    assert [s['scheduled_us'] for s in message['samples']]==[90000000001,90000002779,90000005556]


def test_missing_device_quality_not_fabricated_as_good_or_bad():
    d=DeviceResult('a',9000,probability=.8,valid=True,sqi_score=255,sqi_status=2,bpm=75)
    features=assemble_features({},d,11000)
    for name in ('device_sqi_score','device_sqi_usable','device_sqi_bad'):
        assert features[name] is None
    assert features['p_device']==.8 and features['bpm_device']==75


def test_sqi_calibration_and_single_method(monkeypatch):
    seen=[]
    def compute(x,fs):
        seen.append((x.copy(),fs))
        return dict(status='ok',features=None,quality_label='acceptable',method='orphanidou2015_charlton_template')
    monkeypatch.setattr(SQI,'evaluate_mv',compute)
    x=np.ones(3600)*200;p=np.arange(180,3600,360)
    result=SQI.evaluate(x,p,waveform_unit='adc_counts',adc_counts_per_mv=200)
    np.testing.assert_array_equal(seen[0][0],x)
    assert result['sqi_available'] and result['server_template_correlation'] is None
    assert result['server_sqi']['method']=='orphanidou2015_charlton_template'
    assert SQI.evaluate(x,p,waveform_unit='adc_counts')['sqi_available']
    result=SQI.evaluate(x,p)
    assert result['server_sqi']['status']=='ok' and len(seen)==3


def test_sqi_api_independent_of_af_models_and_bad_input(tmp_path,monkeypatch):
    monkeypatch.delenv('ECG_INFERENCE_CONFIG',raising=False)
    calls=[]
    def evaluate(samples,fs):
        calls.append((len(samples),fs))
        return dict(status='ok',features=None,quality_label='acceptable',method='orphanidou2015_charlton_template')
    monkeypatch.setattr(SQI,'evaluate_mv',evaluate)
    with TestClient(create_app(tmp_path/'gateway.sqlite',mock=True)) as client:
        result=client.post('/api/v1/inference/sqi',json=dict(samples_mv=[.1]*3600,sample_rate_hz=360))
        assert result.status_code==200 and result.json()['method']=='orphanidou2015_charlton_template'
        assert calls==[(3600,360)]
        assert client.post('/api/v1/inference/sqi',json=dict(samples_mv=[.1]*10,sample_rate_hz=360)).status_code==422


def test_sqi_runtime_failure_does_not_block_af(monkeypatch):
    from src.module.template_sqi.engine import BackendError
    from src.pipeline import InferencePipeline
    calls=[]
    def broken(*args):
        raise BackendError('runtime absent')
    monkeypatch.setattr(SQI,'evaluate_mv',broken)
    class BPM:
        def infer(self,x):return np.arange(180,3600,360)
    class AF:
        def predict_window(self,x,fs):
            calls.append('AF')
            return {'probability':.9}
    class Fusion:
        sha256='fixture'
        def predict(self,features,*flags):return {'route':'server_only','probability':features['p_server']}
    result=InferencePipeline(BPM(),AF(),Fusion()).infer(np.ones(3600),'a','w',0,20000,
        processing_start_ms=10000,waveform_unit='mV')
    assert calls==['AF'] and result['server']['server_sqi']['status']=='unavailable'
    assert result['fusion']['probability']==.9
