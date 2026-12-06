"""Reuse frozen server modules, with an input- and model-specific cache."""
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np
from .data import sha,dump


def infer(raw,reference,windows,server_root,out,key):
    import torch
    torch.set_num_threads(2)
    root=Path(server_root).resolve()
    # The server is treated as read-only source and frozen weights.
    sys.path.insert(0,str(root))
    from src.module.AFib import FrozenServer
    from src.module.BPM import APP_SWT_SepConv
    from src.module import SQI
    af=FrozenServer(root/'external/ECGFounder',threads=2,mmap_checkpoint=True)
    bpm=APP_SWT_SepConv()
    threshold=json.loads((root/'models/fusion/thresholds.json').read_text())['server']
    provenance=dict(af_model=af.metadata,af_threshold=threshold,
        bpm_weights_sha256=sha(root/'external/ECG_peak_detection/model/trained_model.pt'),
        source_hashes={name:sha(root/'src/module'/name) for name in ['AFib.py','BPM.py','SQI.py']},
        note='Native capture windows at 360 Hz; no GT supplied to inference; fixed deployed threshold; no training or threshold fitting.',
        abnormal_note='ABNORMAL ECG task at index 0 is exploratory, separate from SQI and AF.')
    cache_key=dict(input=key,model_hash=af.metadata['checkpoint_sha256_verified'],
        bpm_hash=provenance['bpm_weights_sha256'],sources=provenance['source_hashes'],af_threshold=threshold,
        windows=[(w['native_start_sample'],w['start_s'],w['end_s']) for w in windows])
    identity=out/'model_cache_key.json';cache=out/'model_windows.jsonl'
    if identity.exists() and json.loads(identity.read_text())!=json.loads(json.dumps(cache_key)):
        raise ValueError('Model cache has a different input, alignment or frozen model; use a new output folder')
    dump(identity,cache_key);prior={}
    if cache.exists():
        for line in cache.read_text().splitlines():
            record=json.loads(line);prior[record['index']]=record
    results=[]
    with cache.open('a',encoding='utf-8') as stream:
        for w in windows:
            i=w['index']
            if i in prior:results.append(prior[i]);continue
            start=w['native_start_sample'];x=raw[start:start+3600]
            prediction=af.predict_window(x,360);peaks=np.asarray(bpm.infer(x),dtype=np.int64);quality=SQI.evaluate(x,peaks)
            # Map timestamps only after native-grid inference.
            times=w['start_s']+peaks*(w['end_s']-w['start_s'])/3600
            row=dict(index=i,start_s=w['start_s'],end_s=w['end_s'],p_af=prediction['probability'],
                af_server=bool(prediction['probability']>=threshold),p_abnormal=float(prediction['class_probabilities'][0]),
                server_template_correlation=quality['server_template_correlation'],peaks_s=times.tolist(),
                class_probabilities=[float(v) for v in prediction['class_probabilities']],quality=quality)
            stream.write(json.dumps(row,allow_nan=False)+'\n');stream.flush();results.append(row)
            if len(results)%20==0:print(f'Model: {len(results)}/{len(windows)} windows',flush=True)
    return results,provenance
