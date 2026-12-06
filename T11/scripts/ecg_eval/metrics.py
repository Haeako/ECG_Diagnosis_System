"""Explicit waveform, peak, interval and AF metrics with declared denominators."""
import numpy as np
from scipy import signal


def error_stats(x):
    x=np.asarray(x,dtype=float)
    if not len(x):return dict(count=0,mae=None,rmse=None,bias=None,p95_abs=None)
    return dict(count=len(x),mae=float(np.mean(np.abs(x))),rmse=float(np.sqrt(np.mean(x*x))),
                bias=float(np.mean(x)),p95_abs=float(np.percentile(np.abs(x),95)))


def waveform(reference,capture):
    error=capture-reference;denom=float(np.ptp(reference))
    power=float(np.mean((reference-np.mean(reference))**2))
    noise=float(np.mean(error*error))
    snr=float(10*np.log10(power/noise)) if power>0 and noise>0 else None
    return dict(rmse_mv=float(np.sqrt(np.mean(error*error))),mae_mv=float(np.mean(np.abs(error))),
        bias_mv=float(np.mean(error)),correlation=float(np.corrcoef(reference,capture)[0,1]),
        pearson_r=float(np.corrcoef(reference,capture)[0,1]),snr_db=snr,
        snr_definition='10 log10(mean((reference-mean(reference))^2) / mean((capture-reference)^2)); aligned/mapped reconstruction SNR, not isolated electrical noise',
        nrmse_percent_range=float(np.sqrt(np.mean(error*error))*100/denom) if denom else None)


def confusion(truth,prediction):
    y=np.asarray(truth,dtype=bool);p=np.asarray(prediction,dtype=bool)
    if y.shape!=p.shape:raise ValueError('Truth/prediction lengths differ')
    tp=int(np.sum(y&p));fn=int(np.sum(y&~p));fp=int(np.sum(~y&p));tn=int(np.sum(~y&~p))
    return dict(n=len(y),tp=tp,fn=fn,fp=fp,tn=tn,recall=tp/(tp+fn) if tp+fn else None,
        precision=tp/(tp+fp) if tp+fp else None,specificity=tn/(tn+fp) if tn+fp else None,
        f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None)


def match(reference,detected,tolerance=.15):
    candidates=[]
    for i,t in enumerate(reference):
        lo=np.searchsorted(detected,t-tolerance);hi=np.searchsorted(detected,t+tolerance,side='right')
        candidates.extend((abs(detected[j]-t),i,j) for j in range(lo,hi))
    used_r=set();used_d=set();pairs=[]
    for _,i,j in sorted(candidates):
        if i not in used_r and j not in used_d:used_r.add(i);used_d.add(j);pairs.append((i,j))
    return sorted(pairs)


def peaks_rr(reference,detected,start,end,tolerance=.15):
    g=np.asarray(reference);d=np.asarray(detected)
    g=g[(g>=start)&(g<=end)];d=d[(d>=start)&(d<=end)]
    if np.any(np.diff(d)<=0):raise ValueError('Detected peaks must be strictly increasing')
    pairs=match(g,d,tolerance);mapping=dict(pairs);used={j for i,j in pairs}
    links=[];errors=[];rrrows=[]
    for i in range(len(g)-1):
        j=mapping.get(i);k=mapping.get(i+1);good=j is not None and k is not None and k==j+1
        if good:links.append(i);errors.append(((d[k]-d[j])-(g[i+1]-g[i]))*1000)
        rrrows.append(dict(start_s=float(g[i]),end_s=float(g[i+1]),gt_rr_ms=float((g[i+1]-g[i])*1000),
            detected_rr_ms=float((d[k]-d[j])*1000) if good else '',status='matched' if good else 'unmatched'))
    gt_rr=max(0,len(g)-1);det_rr=max(0,len(d)-1);tp=len(links)
    # A RR interval matches only when both endpoint beats match consecutively.
    rr=dict(tp=tp,fn=gt_rr-tp,fp=det_rr-tp,gt_intervals=gt_rr,detected_intervals=det_rr,
        recall=tp/gt_rr if gt_rr else None,precision=tp/det_rr if det_rr else None,
        f1=2*tp/(gt_rr+det_rr) if gt_rr+det_rr else None,error_ms=error_stats(errors),
        definition=f'One-to-one adjacent endpoint matches at +/-{tolerance*1000:g} ms; unmatched detected intervals are FP, unmatched GT intervals are FN.')
    missed=[float(t) for i,t in enumerate(g) if i not in mapping];extra=[float(t) for j,t in enumerate(d) if j not in used]
    report=dict(start_s=start,end_s=end,tolerance_ms=tolerance*1000,gt_peaks=len(g),detected_peaks=len(d),
        tp=len(pairs),fn=len(missed),fp=len(extra),recall=len(pairs)/len(g) if len(g) else None,
        precision=len(pairs)/len(d) if len(d) else None,f1=2*len(pairs)/(len(g)+len(d)) if len(g)+len(d) else None,
        timing_error_ms=error_stats([(d[j]-g[i])*1000 for i,j in pairs]),rr=rr,
        missed_times_s=missed,extra_times_s=extra)
    peakrows=[dict(gt_time_s=float(t),detected_time_s=float(d[mapping[i]]) if i in mapping else '',status='matched' if i in mapping else 'missed') for i,t in enumerate(g)]
    peakrows.extend(dict(gt_time_s='',detected_time_s=t,status='extra') for t in extra)
    return report,peakrows,rrrows


def estimate_lag(x,y,max_lag):
    cross=signal.correlate(y,x,mode='full',method='fft');lags=signal.correlation_lags(len(y),len(x))
    mask=np.abs(lags)<=min(max_lag,min(len(x),len(y))-3);lags=lags[mask];cross=cross[mask]
    r0=np.maximum(0,-lags);c0=np.maximum(0,lags);n=np.minimum(len(x)-r0,len(y)-c0)
    def sums(a,first):
        p=np.r_[0.,np.cumsum(a)];return p[first+n]-p[first]
    sx=sums(x,r0);sy=sums(y,c0)
    den=np.sqrt(np.maximum(0,sums(x*x,r0)-sx*sx/n)*np.maximum(0,sums(y*y,c0)-sy*sy/n))
    valid=(den>1e-12)&(n>=max(3,min(len(x),len(y))//2));score=np.full(len(lags),-np.inf)
    score[valid]=np.abs((cross[valid]-sx[valid]*sy[valid]/n[valid])/den[valid])
    if not np.any(valid):raise ValueError('Cannot align flat or too-short signal')
    i=int(np.argmax(score));return int(lags[i]),float(score[i])


def overlap(rhythms,start,end,label):
    return sum(max(0,min(end,r['end_s'])-max(start,r['start_s'])) for r in rhythms if r['label']==label)
