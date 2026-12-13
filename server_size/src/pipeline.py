"""Completed-window inference and session/availability-aware device-server fusion."""
from __future__ import annotations
import json,math,time
from dataclasses import dataclass
from pathlib import Path
import numpy as np
from .module import SQI
from .module.fusion import FusionLR

@dataclass(frozen=True)
class DeviceResult:
    session_id:str
    available_ms:float
    probability:float|None=None
    valid:bool=False
    sqi_score:float|None=None  # Raw firmware scale 0..100; 255 means insufficient.
    sqi_status:int|None=None
    bpm:float|None=None

def assemble_features(server,device,snapshot_ms):
    d=device
    quality_known=bool(d and d.sqi_status in (0,1) and d.sqi_score is not None and 0<=d.sqi_score<=100)
    score=d.sqi_score if quality_known else None
    p=d.probability if d else None;bpm=d.bpm if d else None
    sb=server.get('bpm_server');sp=server.get('p_server')
    values=dict(p_device=p,p_server=sp,device_sqi_score=score,
        device_sqi_usable=float(d.sqi_status==1) if quality_known else None,
        device_sqi_bad=float(d.sqi_status==0) if quality_known else None,
        device_age_s=(snapshot_ms-d.available_ms)/1000 if d else None,
        server_template_correlation=server.get('server_template_correlation'),server_rr_cv=server.get('server_rr_cv'),
        server_n_peaks=server.get('server_n_peaks'),bpm_device=bpm,bpm_server=sb,
        bpm_abs_difference=abs(bpm-sb) if bpm is not None and sb is not None else None,
        score_disagreement=abs(p-sp) if p is not None and sp is not None else None)
    return {k:(float(v) if v is not None and math.isfinite(float(v)) else None) for k,v in values.items()}

class InferencePipeline:
    def __init__(self,bpm,af,fusion):self.bpm,self.af,self.fusion=bpm,af,fusion

    @classmethod
    def from_config(cls,path):
        from .module.BPM import APP_SWT_SepConv
        from .module.AFib import FrozenServer
        path=Path(path).resolve();cfg=json.loads(path.read_text())
        def local(key):
            p=Path(cfg[key]);return p if p.is_absolute() else path.parent/p
        return cls(APP_SWT_SepConv(source=local('swt_source')),
                   FrozenServer(local('ecgfounder_source'),threads=cfg.get('threads',2),mmap_checkpoint=True),FusionLR(local('fusion_folder')))

    def infer(self,waveform,session_id,window_id,start_ms,snapshot_ms,device=None,processing_start_ms=None,*,waveform_unit='normalized',adc_counts_per_mv=None,offline=False):
        if not session_id or not window_id:raise ValueError('Session/window identity required')
        if not math.isfinite(start_ms) or not math.isfinite(snapshot_ms) or snapshot_ms<start_ms+10000:
            raise ValueError('Snapshot must follow completed 10-second window')
        x=np.asarray(waveform,dtype=float)
        if x.shape!=(3600,) or not np.isfinite(x).all():raise ValueError('Expected full-rate 3600 finite samples at 360 Hz')
        if device:
            if device.session_id!=session_id:raise ValueError('Cross-session device result rejected')
            if not math.isfinite(device.available_ms):raise ValueError('Invalid device availability')
            if device.available_ms>snapshot_ms:device=None
        if processing_start_ms is None:raise ValueError('Explicit processing_start_ms required in the same session clock domain')
        if not math.isfinite(processing_start_ms) or processing_start_ms<start_ms+10000 or processing_start_ms>snapshot_ms:
            raise ValueError('Invalid processing availability/clock domain')
        began=time.perf_counter();peaks=np.asarray(self.bpm.infer(x),dtype=np.int64)
        server=SQI.evaluate(x,peaks,waveform_unit=waveform_unit,adc_counts_per_mv=adc_counts_per_mv)
        server['r_peak_indices']=peaks.tolist()
        af=self.af.predict_window(x,360);server['p_server']=float(af['probability'])
        if not math.isfinite(server['p_server']) or not 0<=server['p_server']<=1:raise ValueError('Invalid server probability')
        compute_ms=(time.perf_counter()-began)*1000
        # Acquisition clock domain: processing starts at the end of the completed window.
        available=processing_start_ms+compute_ms
        current=offline or available<=snapshot_ms
        features=assemble_features(server,device,snapshot_ms)
        result=self.fusion.predict(features,bool(device and device.valid),current,True)
        result['sqi_schema']='Template SQI reported separately; legacy missing features use frozen imputer'
        result['datta_features_used_by_lr']=False
        return dict(session_id=session_id,window_id=window_id,start_ms=start_ms,end_ms=start_ms+10000,
            server_available_ms=None if offline else available,snapshot_ms=None if offline else snapshot_ms,server_current=None if offline else current,
            analysis_mode='recording' if offline else 'live',
            compute_ms=compute_ms,server=server,features=features,fusion=result,
            class_probabilities=[float(v) for v in af.get('class_probabilities',[])],model_sha256=self.fusion.sha256)


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True)
    p.add_argument('--input',required=True,help='3600-sample normalized waveform .npy')
    p.add_argument('--metadata',required=True,help='JSON: session_id, window_id, start_ms, processing_start_ms, snapshot_ms, optional device')
    p.add_argument('--output',required=True)
    a=p.parse_args();meta=json.loads(Path(a.metadata).read_text())
    device=DeviceResult(**meta.pop('device')) if meta.get('device') is not None else None
    meta.pop('device',None)
    result=InferencePipeline.from_config(a.config).infer(np.load(a.input,allow_pickle=False),device=device,**meta)
    Path(a.output).write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf8')
