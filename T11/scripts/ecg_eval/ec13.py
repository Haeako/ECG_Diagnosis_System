"""Prepare the official EC13 waveforms for the existing 360 Hz DAC."""
import urllib.request
import warnings
import numpy as np
import wfdb
from scipy.signal import resample_poly
from .data import DATA, dump, sha, write_csv


def prepare_ec13(span=10):
    base='https://physionet.org/files/aami-ec13/1.0.0/'
    source=DATA/'aami-ec13';source.mkdir(parents=True,exist_ok=True)
    for name in ['RECORDS','SHA256SUMS.txt']:
        urllib.request.urlretrieve(base+name,source/name)
    records=(source/'RECORDS').read_text().split()
    hashes={}
    for line in (source/'SHA256SUMS.txt').read_text().splitlines():
        parts=line.split()
        if len(parts)==2:hashes[parts[1].lstrip('*')]=parts[0]
    suite=[]
    for name in records:
        for ext in ['hea','dat']:
            filename=f'{name}.{ext}';path=source/filename
            urllib.request.urlretrieve(base+filename,path)
            assert sha(path)==hashes[filename],f'Checksum mismatch: {filename}'
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',DeprecationWarning)
            record=wfdb.rdrecord(str(source/name))
        assert record.fs==720 and record.n_sig==1 and record.units[0]=='mV'
        original=record.p_signal[:,0]
        values=resample_poly(original,1,2)
        codes=np.rint(127.5+values*255/span)
        clipped=int(np.sum((codes<0)|(codes>255)))
        if clipped:raise ValueError(f'{name}: {clipped} clipped samples; increase common span')
        out=DATA/'playback'/name;out.mkdir(parents=True,exist_ok=True)
        (out/'ecg.bin').write_bytes(codes.astype(np.uint8).tobytes())
        np.save(out/'reference.npy',values,allow_pickle=False)
        metadata=dict(record=name,channel=0,lead=record.sig_name[0],sample_rate_hz=360,
                      source_sample_rate_hz=720,start_sample=0,samples=len(values),span_mv=span,
                      clipped_samples=clipped,mapping='round(127.5 + ECG_mV * 255 / span_mv)',
                      resampling='scipy.signal.resample_poly(up=1,down=2), default anti-alias FIR')
        dump(out/'ecg.json',metadata)
        write_csv(out/'ecg_reference.csv',(dict(time_s=i/360,ecg_mv=float(v)) for i,v in enumerate(values)))
        info=dict(record=name,dataset='ANSI/AAMI EC13 Test Waveforms 1.0.0',metadata=metadata,
                  duration_s=len(values)/360,source_samples=len(original),source_duration_s=len(original)/720,
                  minimum_mv=float(values.min()),maximum_mv=float(values.max()),
                  triangle_prefix_s=30 if name.startswith('aami4') else 0,
                  amplitude_variant='double_per_header' if name.endswith('_d') else 'half_per_header' if name.endswith('_h') else 'original',
                  ground_truth_available=False,note='No official beat/rhythm annotations supplied. No AF/R-peak F1 claim. Resampled 8-bit DAC playback is not an EC13 compliance test.',
                  source_url=base,source_sha256={ext:sha(source/f'{name}.{ext}') for ext in ['hea','dat']},
                  files_sha256={f:sha(out/f) for f in ['ecg.bin','ecg.json','reference.npy','ecg_reference.csv']})
        dump(out/'bundle.json',info);suite.append(info)
        print(f'{name}: {len(values)/360:.3f}s, {values.min():.3f}..{values.max():.3f} mV, clipped={clipped}',flush=True)
    dump(DATA/'aami-ec13-suite.json',dict(records=suite,span_mv=span,source_url=base))
    return suite
