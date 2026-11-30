"""Frozen SHDB LR fusion, explicit availability and fallback routes."""
import hashlib,json,math
from pathlib import Path
import numpy as np
import pandas as pd
FEATURES = (
    "p_device", "p_server", "device_sqi_score", "device_sqi_usable",
    "device_sqi_bad", "device_age_s", "server_template_correlation",
    "server_rr_cv", "server_n_peaks", "bpm_device", "bpm_server",
    "bpm_abs_difference", "score_disagreement",
)

class FusionLR:
    def __init__(self,folder):
        import joblib
        folder=Path(folder)
        audit=json.loads((folder/'publication_audit.json').read_text())
        protocol=json.loads((folder/'protocol.json').read_text())
        artifact=folder/'fusion_lr_full_shdb.joblib'
        if audit.get('status')!='PASS' or hashlib.sha256(artifact.read_bytes()).hexdigest()!=audit['model_sha256']:
            raise ValueError('Fusion artifact audit/hash mismatch')
        if tuple(protocol['features'])!=FEATURES:raise ValueError('Fusion feature order mismatch')
        self.model=joblib.load(artifact)  # Only the hash-verified local artifact.
        if tuple(self.model.feature_names_in_)!=FEATURES:raise ValueError('Fitted feature order mismatch')
        self.thresholds=json.loads((folder/'thresholds.json').read_text())
        if self.thresholds['fusion_lr']!=protocol['threshold']:raise ValueError('Threshold mismatch')
        self.sha256=audit['model_sha256']

    def predict(self,features,device_valid,server_current,server_valid):
        for flag in (device_valid,server_current,server_valid):
            if type(flag) is not bool:raise ValueError('Availability flags must be booleans')
        values={k:features.get(k) for k in FEATURES}
        def probability(key):
            x=values[key]
            return x is not None and math.isfinite(float(x)) and 0<=float(x)<=1
        device_ok=device_valid and probability('p_device')
        server_ok=server_current and server_valid and probability('p_server')
        if device_ok and server_ok:
            frame=pd.DataFrame([[values[k] for k in FEATURES]],columns=FEATURES,dtype=float).replace([np.inf,-np.inf],np.nan)
            index=list(self.model.classes_).index(1)
            score=float(self.model.predict_proba(frame)[0,index]);route='fusion_lr';cut=self.thresholds['fusion_lr']
        elif server_ok:score=float(values['p_server']);route='server_only';cut=self.thresholds['server']
        elif device_ok:score=float(values['p_device']);route='device_only';cut=self.thresholds['device']
        else:return dict(probability=None,prediction=None,threshold=None,route='unavailable')
        return dict(probability=score,prediction=bool(score>=cut),threshold=cut,route=route)
