import sys,json,hashlib
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.module import SQI
from src.module.fusion import FusionLR,FEATURES
from src.pipeline import InferencePipeline,DeviceResult,assemble_features

@pytest.fixture(scope='module')
def lr():return FusionLR(Path(__file__).resolve().parents[1]/'models/fusion')

def feature():return dict(zip(FEATURES,[.8,.9,90,1,0,1,.95,.1,10,60,60,0,.1]))

def test_frozen_lr_routes(lr):
    f=feature();r=lr.predict(f,True,True,True)
    assert r['route']=='fusion_lr' and 0<=r['probability']<=1
    assert r['threshold']==pytest.approx(.23919581690172306)
    assert lr.predict(f,False,True,True)['route']=='server_only'
    assert lr.predict(f,True,False,True)['route']=='device_only'
    assert lr.predict(f,False,False,True)['route']=='unavailable'

def test_quality_is_not_gate(lr):
    f=feature();f.update(device_sqi_score=0,device_sqi_bad=1,device_sqi_usable=0)
    assert lr.predict(f,True,True,True)['route']=='fusion_lr'

def test_missing_and_flags(lr):
    f=feature();f['p_device']=None
    assert lr.predict(f,True,True,True)['route']=='server_only'
    with pytest.raises(ValueError):lr.predict(f,'false',True,True)

def test_waveform_quality():
    x=np.sin(np.arange(3600)*2*np.pi/360);p=np.arange(180,3600,360)
    r=SQI.evaluate(x,p)
    assert r['server_template_correlation'] is None
    assert r['sqi_method']=='orphanidou2015_charlton_template'
    assert r['server_sqi']['status']=='ok'
    assert r['sqi_available'] is True
    assert r['bpm_server']==pytest.approx(60)
    assert SQI.evaluate(np.zeros(3600),p)['server_template_correlation'] is None
    with pytest.raises(ValueError):SQI.evaluate(x,np.array([4,3]))
    with pytest.raises(ValueError):SQI.evaluate(x[:100],p)

class BPM:
    def infer(self,x):return np.arange(180,3600,360)
class AF:
    def predict_window(self,x,fs):return dict(probability=.9,class_probabilities=[.9]*150)

def engine(lr):return InferencePipeline(BPM(),AF(),lr)
def device(**kw):
    return DeviceResult(**dict(dict(session_id='a',available_ms=9000,probability=.8,valid=True,sqi_status=0,sqi_score=0,bpm=60),**kw))

def test_pipeline_complete(lr):
    r=engine(lr).infer(np.ones(3600),'a','w',0,11000,device(),10000)
    assert r['fusion']['route']=='fusion_lr' and len(r['class_probabilities'])==150
    assert r['features']['device_sqi_score']==0

def test_historical_inference_has_no_live_freshness_claim(lr):
    r=engine(lr).infer(np.ones(3600),'sd','0',0,10000,processing_start_ms=10000,offline=True)
    assert r['analysis_mode']=='recording'
    assert r['server_current'] is None and r['server_available_ms'] is None and r['snapshot_ms'] is None
    assert r['fusion']['route']=='server_only'

def test_session_future_stale(lr):
    e=engine(lr)
    with pytest.raises(ValueError):e.infer(np.ones(3600),'b','w',0,11000,device(),10000)
    r=e.infer(np.ones(3600),'a','w',0,11000,device(available_ms=12000),10000)
    assert r['fusion']['route']=='server_only'
    r=e.infer(np.ones(3600),'a','w',0,10000,device(),10000)
    assert r['fusion']['route']=='device_only'
    with pytest.raises(ValueError):e.infer(np.ones(3600),'a','w',0,11000,device())

def test_imputation_and_sentinel():
    f=assemble_features({},device(sqi_score=255),11000)
    assert f['device_sqi_score'] is None and f['p_server'] is None

def test_api_unconfigured(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from src.gateway.live_gateway import create_app
    monkeypatch.delenv('ECG_INFERENCE_CONFIG',raising=False)
    with TestClient(create_app(tmp_path/'test.sqlite',mock=True)) as client:
        r=client.post('/api/v1/inference/window',json=dict(session_id='a',window_id='w',start_ms=0,processing_start_ms=10000,snapshot_ms=11000,waveform=[0.]*3600))
        assert r.status_code==503


def test_artifact_tamper_rejected(lr,tmp_path):
    import shutil
    origin=Path(__file__).resolve().parents[1]/'models/fusion'
    for f in origin.iterdir():
        if f.is_file():shutil.copy2(f,tmp_path/f.name)
    (tmp_path/'fusion_lr_full_shdb.joblib').write_bytes(b'not a model')
    with pytest.raises(ValueError):FusionLR(tmp_path)


def test_result_store_roundtrip(tmp_path):
    from src.result_store import InferenceStore
    store=InferenceStore(tmp_path/'results.sqlite')
    result=store.save(dict(session_id='abc',window_id='1',fusion=dict(route='unavailable',probability=None)))
    recent=store.recent()
    assert len(recent)==1 and recent[0]['result_id']==result['result_id']
    assert recent[0]['fusion']['probability'] is None
