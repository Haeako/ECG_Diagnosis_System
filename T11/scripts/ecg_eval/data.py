"""Official WFDB data, immutable record bundles and provenance checks."""
import csv
import hashlib
import json
import math
from pathlib import Path
import urllib.request
import warnings

import numpy as np
import wfdb

ROOT=Path(__file__).resolve().parents[2]
DATA=ROOT/'data'
BEATS=set('NLRBAaJSVrFejnfQ?/')
ROLES={'100':'Baseline NSR with isolated PAC/PVC; AF-negative control',
       '202':'Clean mixed NSR/AF/flutter; AF transitions',
       '203':'Difficult AF/flutter/VT with noise; stress test',
       '208':'Frequent PVC/fusion and trigeminy without AF; specificity control'}


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def dump(path,data):
    Path(path).write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def write_csv(path,rows,columns=None):
    iterator=iter(rows);first=next(iterator,None)
    with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
        names=columns or (list(first) if first is not None else [])
        w=csv.DictWriter(f,fieldnames=names);w.writeheader()
        if first is not None:w.writerow(first)
        w.writerows(iterator)


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def wfdb_record(record,channel=0):
    path=DATA/'mitdb'/str(record)
    # Support the stable WFDB v4/v5 API; v6 migration is deliberately not implicit.
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',DeprecationWarning)
        r=wfdb.rdrecord(str(path),channels=[channel])
        a=wfdb.rdann(str(path),'atr')
    values=np.asarray(r.p_signal[:,0],dtype=float)
    if r.fs!=360 or r.units[0]!='mV' or not np.isfinite(values).all():
        raise ValueError(f'{record}: require finite 360 Hz physical mV')
    beats=[dict(sample=int(s),time_s=float(s/r.fs),symbol=symbol) for s,symbol in zip(a.sample,a.symbol) if symbol in BEATS]
    changes=[dict(time_s=float(s/r.fs),label=aux.strip('\0')) for s,symbol,aux in zip(a.sample,a.symbol,a.aux_note) if symbol=='+']
    rhythms=[];duration=len(values)/r.fs
    if not changes or changes[0]['time_s']>0:
        rhythms.append(dict(start_s=0,end_s=changes[0]['time_s'] if changes else duration,label='UNKNOWN'))
    for i,c in enumerate(changes):
        rhythms.append(dict(start_s=c['time_s'],end_s=changes[i+1]['time_s'] if i+1<len(changes) else duration,label=c['label']))
    return values,beats,rhythms,r.sig_name[0]


def prepare_suite(records,span=10,download=False):
    if not np.isfinite(span) or span<=0:raise ValueError('span-mv must be finite and positive')
    suite=[]
    for record in records:
        if not str(record).isdigit():raise ValueError('Record IDs must be numeric')
        source=DATA/'mitdb';source.mkdir(parents=True,exist_ok=True)
        for ext in ['hea','dat','atr']:
            path=source/f'{record}.{ext}'
            if not path.exists():
                if not download:raise FileNotFoundError(f'{path}; use prepare --download')
                temporary=path.with_suffix(path.suffix+'.part')
                urllib.request.urlretrieve(f'https://physionet.org/files/mitdb/1.0.0/{record}.{ext}',temporary)
                temporary.replace(path)
        values,beats,rhythms,lead=wfdb_record(record)
        raw=np.rint(127.5+values*255/span);clipped=int(np.sum((raw<0)|(raw>255)))
        if clipped:raise ValueError(f'{record}: {clipped} clipped samples at span {span}; use a larger common span for the suite')
        codes=raw.astype(np.uint8);folder=DATA/'playback'/str(record);folder.mkdir(parents=True,exist_ok=True)
        metadata=dict(record=str(record),channel=0,lead=lead,sample_rate_hz=360,start_sample=0,samples=len(values),
            span_mv=float(span),clipped_samples=clipped,mapping='code = clip(round(127.5 + ECG_mV * 255 / span_mv), 0, 255)')
        # Deterministic artifacts: preparing again does not change bytes or hashes.
        (folder/'ecg.bin').write_bytes(codes.tobytes());dump(folder/'ecg.json',metadata)
        np.save(folder/'reference.npy',values,allow_pickle=False)
        write_csv(folder/'ecg_reference.csv',(dict(time_s=i/360,ecg_mv=float(v)) for i,v in enumerate(values)))
        write_csv(folder/'ecg_rpeaks.csv',beats,['sample','time_s','symbol'])
        write_csv(folder/'rhythm_gt.csv',rhythms,['start_s','end_s','label'])
        from collections import Counter
        record_info=dict(schema_version=1,record=str(record),dataset='MIT-BIH Arrhythmia Database 1.0.0',
            source_url=f'https://physionet.org/files/mitdb/1.0.0/{record}.hea',role=ROLES.get(str(record),'Custom record'),
            metadata=metadata,duration_s=len(values)/360,beat_counts=dict(Counter(b['symbol'] for b in beats)),
            rhythm_seconds={label:sum(r['end_s']-r['start_s'] for r in rhythms if r['label']==label) for label in sorted({r['label'] for r in rhythms})},
            source_sha256={ext:sha(source/f'{record}.{ext}') for ext in ['hea','dat','atr']},
            files_sha256={name:sha(folder/name) for name in ['ecg.bin','ecg.json','reference.npy','ecg_reference.csv','ecg_rpeaks.csv','rhythm_gt.csv']})
        dump(folder/'bundle.json',record_info);suite.append(record_info)
        print(f'{record}: {lead}, {len(values)} samples, {len(values)/360:.3f} s, clipped={clipped}, AF={record_info["rhythm_seconds"].get("(AFIB",0):.2f}s',flush=True)
    dump(DATA/'suite.json',dict(schema_version=1,records=suite,span_mv=span,
        note='Prepared files only; no device flash or running session changed. Same fixed DAC mapping for all records.'))
    return suite


def bundle(record):
    folder=DATA/'playback'/str(record)
    info=json.loads((folder/'bundle.json').read_text())
    if info['record']!=str(record):raise ValueError('Bundle record mismatch')
    for name,expected in info['files_sha256'].items():
        if sha(folder/name)!=expected:raise ValueError(f'Bundle modified: {folder/name}')
    return folder,info
