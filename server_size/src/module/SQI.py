"""Published template-matching SQI on server; independent of AF inference."""
import math
import threading
import numpy as np
from .template_sqi.engine import SQIEngine,BackendError,BusyError

_engine = None
_lock = threading.Lock()


def get_engine():
    global _engine
    with _lock:
        if _engine is None:
            _engine = SQIEngine()
        return _engine


def evaluate_mv(samples_mv, fs=360):
    return get_engine().compute(np.asarray(samples_mv,dtype=float).tolist(),fs)


def evaluate(waveform, peaks, fs=360, *, waveform_unit='normalized', adc_counts_per_mv=None):
    x=np.asarray(waveform,dtype=float);p=np.asarray(peaks)
    if x.ndim!=1 or len(x)!=round(fs*10) or not np.isfinite(x).all():
        raise ValueError('SQI requires a finite completed 10-second waveform')
    if p.ndim!=1 or not np.issubdtype(p.dtype,np.integer) or np.any(p<0) or np.any(p>=len(x)) or np.any(np.diff(p)<=0):
        raise ValueError('Peaks must be sorted unique in-window integer indices')
    rr=np.diff(p)*1000/fs;valid=rr[(rr>=250)&(rr<=2500)]
    bpm=float(60000/np.median(valid)) if len(valid)>=2 else None
    cv=float(np.std(valid)/np.mean(valid)) if len(valid)>=2 else None
    try:
        if waveform_unit not in ('mV','adc_counts','normalized'):
            raise ValueError('waveform_unit must be mV, adc_counts or normalized')
        if adc_counts_per_mv is not None and (not math.isfinite(adc_counts_per_mv) or adc_counts_per_mv<=0):
            raise ValueError('adc_counts_per_mv must be positive when supplied')
        # The published correlation/feasibility method is scale independent.
        quality=evaluate_mv(x,fs)
    except (BackendError,BusyError) as error:
        # A failed quality backend must not prevent independent AF inference.
        quality=dict(status='unavailable',features=None,method='orphanidou2015_charlton_template',
                     reason='SQI runtime unavailable: '+type(error).__name__)
    return dict(server_template_correlation=None,server_rr_cv=cv,
                server_n_peaks=int(len(p)),bpm_server=bpm,flatline=bool(np.ptp(x)==0),
                sqi_available=quality['status']=='ok',server_sqi=quality,
                sqi_method='orphanidou2015_charlton_template')
