"""Record-independent BLE analysis. Only complete, declared data are scored."""
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy import signal
from .data import ROOT,bundle,read_csv,write_csv,dump,sha
from .metrics import estimate_lag,waveform,peaks_rr,confusion,overlap


def validity(row):
    flags=int(row.get('flags') or 0)
    text=str(row.get('af_valid','')).strip().lower()
    explicit={'true':True,'false':False,'1':True,'0':False}.get(text)
    if flags&0x40:
        result=bool(flags&0x20)
        if explicit is not None and explicit!=result:raise ValueError('CSV af_valid contradicts wire flags')
        return result
    if flags&0x20:raise ValueError('AF_VALID without AF_VALIDITY_PRESENT')
    return explicit


def load_capture(path):
    rows=read_csv(path)
    if not rows or not {'type','timestamp_ms','value'}<=rows[0].keys():
        raise ValueError('Expected gateway CSV with type,timestamp_ms,value columns')
    waves=[r for r in rows if r['type']=='waveform'];events=[r for r in rows if r['type']=='event']
    t=np.asarray([float(r['timestamp_ms'])/1000 for r in waves]);x=np.asarray([float(r['value']) for r in waves])
    if len(x)<3600 or not np.isfinite(x).all() or not np.isfinite(t).all():raise ValueError('Need >=10 s finite waveform')
    delta=np.diff(t)
    if np.any(np.abs(delta-1/360)>2e-6):
        where=np.flatnonzero(np.abs(delta-1/360)>2e-6)
        raise ValueError(f'{len(where)} timestamp gaps/duplicates/nonuniform intervals; first at sample {where[0]}. Do not drop rows and assume regular samples.')
    for e in events:e['_valid']=validity(e)
    return t,x,events


def align(reference,raw):
    fs=360;lag,confidence=estimate_lag(reference,raw,60*fs)
    if confidence<.5:raise ValueError(f'Unreliable record alignment ({confidence:.3f}); check record/lead/playback')
    r0=max(0,-lag);c0=max(0,lag);n=min(len(reference)-r0,len(raw)-c0)
    if n<30*fs:raise ValueError('Need >=30 s overlap for clock estimation')
    ref=reference[r0:r0+n];cap=raw[c0:c0+n];points=[]
    width=min(60*fs,n)
    for start in range(0,n-width+1,width):
        residual,score=estimate_lag(ref[start:start+width],cap[start:start+width],fs)
        points.append(dict(center_s=(r0+start+width/2)/fs,residual_lag_ms=residual/fs*1000,correlation_abs=score))
    reliable=[p for p in points if p['correlation_abs']>=.5]
    warnings=[]
    if len(reliable)>=3:
        xx=np.asarray([p['center_s'] for p in reliable]);yy=np.asarray([p['residual_lag_ms'] for p in reliable])
        slope,intercept=np.polyfit(xx,yy,1)
        residual=yy-(slope*xx+intercept);mad=np.median(np.abs(residual-np.median(residual)))
        good=np.abs(residual-np.median(residual))<=max(8,5*mad)
        if good.sum()>=3 and good.sum()<len(xx):slope,intercept=np.polyfit(xx[good],yy[good],1);warnings.append('Outlier minute lags excluded from linear clock fit')
    else:
        slope=intercept=0.;warnings.append('Short/low-confidence capture: clock drift not estimated; global alignment only')
    ratio=1+slope/1000;origin=(c0-r0)/fs+intercept/1000
    if not .999<=ratio<=1.001:raise ValueError(f'Implausible fitted clock ratio {ratio}; inspect alignment')
    indices=origin*fs+np.arange(len(reference))*ratio;valid=(indices>=0)&(indices<=len(raw)-1)
    values=np.interp(indices,np.arange(len(raw)),raw,left=np.nan,right=np.nan)
    first,last=np.flatnonzero(valid)[[0,-1]]
    return values,dict(global_lag_ms=lag/fs*1000,global_correlation_abs=confidence,clock_start_capture_s=float(origin),
        clock_ratio=float(ratio),drift_ppm=float(slope*1000),reference_start_s=float(first/fs),reference_end_s=float(last/fs),
        evaluated_samples=int(valid.sum()),evaluated_seconds=float(valid.sum()/fs),warnings=warnings),points


def evaluate(args):
    source=args.capture.resolve();folder,info=bundle(args.record)
    if info.get('ground_truth_available') is False:
        raise ValueError('This dataset has no official beat/rhythm GT; the annotated MITDB evaluator cannot score AF/RR F1. Use the prepared waveform reference for waveform-only analysis.')
    tolerance_ms=getattr(args,'tolerance_ms',150.)
    if not np.isfinite(tolerance_ms) or tolerance_ms<=0:raise ValueError('tolerance-ms must be finite and positive')
    output=(args.out or ROOT/'results'/f'{source.stem}_record{args.record}').resolve();output.mkdir(parents=True,exist_ok=True)
    key=dict(capture_sha256=sha(source),bundle_sha256=sha(folder/'bundle.json'),scale=args.scale,offset=args.offset,
             pipeline='T11-eval-v1',models=args.models,segment_seconds=args.segment_seconds,tolerance_ms=tolerance_ms,
             source_sha256={name:sha(Path(__file__).with_name(name)) for name in
                            ['analysis.py','metrics.py','data.py','models.py','report.py']})
    manifest=output/'evaluation_input.json'
    if manifest.exists() and json.loads(manifest.read_text())!=key:
        raise ValueError(f'{output} belongs to another input or analysis configuration; choose a new --out')
    dump(manifest,key)
    reference=np.load(folder/'reference.npy',allow_pickle=False);beats=read_csv(folder/'ecg_rpeaks.csv');rhythms=read_csv(folder/'rhythm_gt.csv')
    for b in beats:b['time_s']=float(b['time_s']);b['sample']=int(b['sample'])
    for r in rhythms:r['start_s']=float(r['start_s']);r['end_s']=float(r['end_s'])
    timestamps,raw,events=load_capture(source);aligned,clock,points=align(reference,raw)
    usable=np.isfinite(aligned)
    if args.scale is not None:
        if not np.isfinite(args.scale) or args.scale==0 or not np.isfinite(args.offset):raise ValueError('Invalid fixed calibration')
        scale,offset=args.scale,args.offset;mode='fixed_calibrated'
    else:
        scale,offset=np.linalg.lstsq(np.column_stack([aligned[usable],np.ones(usable.sum())]),reference[usable],rcond=None)[0];mode='fitted_shape_only'
    mapped=aligned*scale+offset
    origin=clock['clock_start_capture_s'];ratio=clock['clock_ratio']
    event_times=np.array([(float(e['timestamp_ms'])/1000-timestamps[0]-origin)/ratio for e in events])
    device_peaks=np.array([t for t,e in zip(event_times,events) if int(e.get('flags') or 0)&1])
    gt=np.array([b['time_s'] for b in beats]);start=clock['reference_start_s']+.2;end=clock['reference_end_s']-.2
    peak_metric,peak_rows,rr_rows=peaks_rr(gt,device_peaks,start,end,tolerance_ms/1000)
    metric=dict(schema_version=1,record=str(args.record),capture=str(source),input=key,metadata=info['metadata'],clock=clock,
        primary_rmse_mv=waveform(reference[usable],mapped[usable])['rmse_mv'],waveform=waveform(reference[usable],mapped[usable]),
        amplitude_mapping=dict(mode=mode,scale_mv_per_count=float(scale),offset_mv=float(offset)),
        primary_rmse_definition='Single fitted/fixed amplitude mapping and offline linear clock alignment; no extra denoising',
        capture_samples=len(raw),capture_seconds=float(timestamps[-1]-timestamps[0]),timestamp_gaps=0,
        device_peaks=peak_metric,device_af_validity=dict(Counter(str(e['_valid']) for e in events)),
        gt_beat_counts=info['beat_counts'],gt_rhythm_seconds=info['rhythm_seconds'],
        gt_rhythms=rhythms,analysis_warnings=clock['warnings'],
        metric_definitions=dict(rr_f1=f'2*adjacent_endpoint_matches/(GT_RR_count+detected_RR_count), +/-{tolerance_ms:g} ms endpoint tolerance',
            af_gt='10-second window positive if any (AFIB overlap; (AFL and other rhythms AF-negative. Unknown GT excluded.',
            af_unavailable='Do not count invalid/missing device AF as negative; report availability separately.',
            no_af_record='If no GT AF and no predicted AF, AF F1 and recall are undefined, not 100%.'))
    start_native=max(0,round(origin*360));window_rows=[]
    for i,s in enumerate(range(start_native,len(raw)-3600+1,3600)):
        begin=(s/360-origin)/ratio;stop=((s+3600)/360-origin)/ratio
        if begin<-.003 or stop>len(reference)/360+.003:continue
        begin=max(0,begin);stop=min(len(reference)/360,stop)
        af=overlap(rhythms,begin,stop,'(AFIB');unknown=overlap(rhythms,begin,stop,'UNKNOWN')
        local=[e for t,e in zip(event_times,events) if begin<=t<stop];valid=[e for e in local if e['_valid'] is True]
        sqi=[float(e['sqi_score']) for e in local if e.get('sqi_score') and float(e['sqi_score'])<=100]
        window_rows.append(dict(index=i,native_start_sample=s,start_s=begin,end_s=stop,gt_af_any=af>1e-8,
            gt_af_fraction=af/(stop-begin),gt_unknown_seconds=unknown,gt_known=unknown<1e-8,
            gt_flutter_seconds=overlap(rhythms,begin,stop,'(AFL'),device_available=bool(valid),
            device_raw_any=any(int(e.get('flags') or 0)&2 for e in valid),
            device_confirmed_any=any(int(e.get('flags') or 0)&4 for e in valid),
            device_sqi_median=float(np.median(sqi)) if sqi else None))
    models=[]
    if args.models=='server':
        from .models import infer
        models,provenance=infer(raw,reference,window_rows,args.server_root,output,key)
        dump(output/'model_provenance.json',provenance)
        for row,r in zip(window_rows,models):row.update({k:r[k] for k in ['p_af','af_server','p_abnormal','server_template_correlation']})
        known=[r for r in window_rows if r['gt_known']]
        metric['af_server']=confusion([r['gt_af_any'] for r in known],[r['af_server'] for r in known])
        metric['af_threshold']=provenance['af_threshold'];metric['af_server_gt_unknown_excluded']=len(window_rows)-len(known)
        sv=np.sort([v for r in models for v in r['peaks_s']])
        if len(sv):metric['server_peaks'],_,_=peaks_rr(gt,sv,start,min(end,window_rows[-1]['end_s']-.2),tolerance_ms/1000)
    else:metric['af_server']=None;metric['analysis_warnings'].append('Server model intentionally disabled: AF server metrics unavailable')
    available=[r for r in window_rows if r['gt_known'] and r['device_available']]
    metric['af_device_raw']=confusion([r['gt_af_any'] for r in available],[r['device_raw_any'] for r in available])
    metric['af_device_confirmed']=confusion([r['gt_af_any'] for r in available],[r['device_confirmed_any'] for r in available])
    metric['device_af_unavailable_windows']=sum(r['gt_known'] and not r['device_available'] for r in window_rows)
    metric['af_device_scope']='Observed valid BLE flags grouped by retrospective acquisition timestamps; original 30-RR bounds are not transmitted.'
    metric['summary']=dict(record=str(args.record),capture=str(source),rmse_mv=metric['primary_rmse_mv'],
        pearson_r=metric['waveform']['pearson_r'],snr_db=metric['waveform']['snr_db'],
        af_f1=metric['af_server']['f1'] if metric['af_server'] else None,
        af_recall=metric['af_server']['recall'] if metric['af_server'] else None,
        rr_f1=metric['device_peaks']['rr']['f1'],r_peak_recall=metric['device_peaks']['recall'],
        af_source='server' if args.models=='server' else 'unavailable',rr_source='device BLE R-peak flags')
    dump(output/'metrics.json',metric);dump(output/'summary.json',metric['summary'])
    write_csv(output/'summary.csv',[metric['summary']]);write_csv(output/'windows_10s.csv',window_rows)
    write_csv(output/'peak_matching.csv',peak_rows);write_csv(output/'rr_matching.csv',rr_rows)
    write_csv(output/'device_events.csv',[dict(reference_time_s=float(t),**{k:v for k,v in e.items() if k!='_valid'}) for t,e in zip(event_times,events)])
    write_csv(output/'alignment_minute.csv',points)
    write_csv(output/'aligned.csv',(dict(time_s=i/360,reference_mv=float(reference[i]),capture_mv=float(mapped[i]) if usable[i] else '',error_mv=float(mapped[i]-reference[i]) if usable[i] else '') for i in range(len(reference))))
    from .report import render_report
    render_report(output,metric,reference,mapped,gt,device_peaks,beats,rhythms,window_rows,args.segment_seconds)
    print(json.dumps(metric['summary'],indent=2),flush=True);print(f'Report: {output/"report.html"}',flush=True)
    return metric
