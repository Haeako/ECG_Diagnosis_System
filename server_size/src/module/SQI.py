"""Waveform SQI and RR descriptors; quality never gates AF inference."""
import numpy as np

def evaluate(waveform, peaks, fs=360):
    x=np.asarray(waveform,dtype=float);p=np.asarray(peaks)
    if x.ndim!=1 or len(x)!=round(fs*10) or not np.isfinite(x).all():
        raise ValueError("SQI requires a finite completed 10-second waveform")
    if p.ndim!=1 or not np.issubdtype(p.dtype,np.integer) or np.any(p<0) or np.any(p>=len(x)) or np.any(np.diff(p)<=0):
        raise ValueError("Peaks must be sorted unique in-window integer indices")
    rr=np.diff(p)*1000/fs;valid=rr[(rr>=250)&(rr<=2500)]
    bpm=float(60000/np.median(valid)) if len(valid)>=2 else None
    cv=float(np.std(valid)/np.mean(valid)) if len(valid)>=2 else None
    correlation=None
    # Median leave-one-out correlation, as specified by the fusion protocol.
    if len(valid)>=2:
        width=int(round(np.median(valid)*fs/1000));left=width//2
        beats=[x[i-left:i-left+width] for i in p if i>=left and i-left+width<=len(x)]
        if len(beats)>=3 and width>=2:
            beats=np.asarray(beats);total=beats.sum(axis=0);scores=[]
            for b in beats:
                template=(total-b)/(len(beats)-1);u=b-b.mean();v=template-template.mean()
                denom=np.linalg.norm(u)*np.linalg.norm(v)
                if denom>0:scores.append(float(np.dot(u,v)/denom))
            if len(scores)==len(beats):correlation=float(np.median(scores))
    return dict(server_template_correlation=correlation,server_rr_cv=cv,
                server_n_peaks=int(len(p)),bpm_server=bpm,
                flatline=bool(np.ptp(x)==0),sqi_available=correlation is not None)
