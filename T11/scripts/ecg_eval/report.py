"""Generic, self-contained HTML and vector SVG reporting for any prepared record."""
import html
import json
import math
from pathlib import Path
import zipfile

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from .data import write_csv

plt.rcParams.update({'svg.fonttype':'none','path.simplify':False,'font.size':10})


def percent(value):return 'N/A' if value is None else f'{value*100:.2f}%'


def render_report(out,m,reference,capture,gt,device,beats,rhythms,windows,segment):
    folder=out/'svg';folder.mkdir(exist_ok=True);duration=len(reference)/360
    abnormal=[]
    for i,b in enumerate(beats):
        if b['symbol']!='N':abnormal.append(((gt[i-1]+gt[i])/2 if i else 0,(gt[i]+gt[i+1])/2 if i+1<len(gt) else duration))
    low=min(float(reference.min()),float(np.nanmin(capture)))-.1;high=max(float(reference.max()),float(np.nanmax(capture)))+.1
    handles=[Line2D([],[],color='#666',label='Original MIT-BIH'),Line2D([],[],color='#1765b0',label='Capture (mapped + clock aligned)'),
        Patch(facecolor='#ffcf40',alpha=.4,label='GT AF / abnormal beat'),Patch(facecolor='#ffcf40',hatch='//',label='GT flutter, not AFib'),
        Patch(facecolor='#d32e2e',label='Model AF, top band'),Line2D([],[],color='black',marker='o',markerfacecolor='none',linestyle='none',label='Missed device R')]
    strips=[];row_count=segment//10
    for number,start in enumerate(np.arange(0,duration,segment)):
        end=min(duration,start+segment)
        fig,axes=plt.subplots(row_count+2,1,figsize=(19,row_count*2.4+3.8),height_ratios=[2]*row_count+[1,1],layout='constrained')
        for j,ax in enumerate(axes[:row_count]):
            s=start+j*10;e=min(end,s+10)
            if s>=e:ax.set_visible(False);continue
            for r in rhythms:
                if r['label'] in ['(AFIB','(AFL'] and r['start_s']<e and r['end_s']>s:
                    ax.axvspan(max(s,r['start_s']),min(e,r['end_s']),color='#ffcf40',alpha=.24,hatch='//' if r['label']=='(AFL' else None)
            for a,b in abnormal:
                if a<e and b>s:ax.axvspan(max(s,a),min(e,b),color='#ffcf40',alpha=.18)
            for w in windows:
                if w.get('af_server') and w['start_s']<e and w['end_s']>s:
                    ax.axvspan(max(s,w['start_s']),min(e,w['end_s']),ymin=.92,ymax=1,color='#d32e2e',alpha=.8)
            a=int(s*360);b=min(len(reference),int(e*360));t=np.arange(a,b)/360
            ax.plot(t,reference[a:b],color='#666',lw=.8);ax.plot(t,capture[a:b],color='#1765b0',lw=.7)
            missing=np.array([x for x in m['device_peaks']['missed_times_s'] if s<=x<e])
            if len(missing):ax.scatter(missing,np.interp(missing,np.arange(len(reference))/360,reference),s=45,facecolors='none',edgecolors='black',zorder=4)
            ax.set(xlim=(s,e),ylim=(low,high),xlabel='Reference time (s)',ylabel='ECG (mV)');ax.grid(alpha=.18)
        for w in windows:
            if w['start_s']>=end or w['end_s']<=start:continue
            x=[max(start,w['start_s']),min(end,w['end_s'])]
            if 'p_af' in w:axes[-2].plot(x,[w['p_af']]*2,color='#d32e2e',lw=1.4)
            if w['device_available']:axes[-2].plot(x,[float(w['device_confirmed_any'])]*2,color='#24845c',ls='--')
            if w['device_sqi_median'] is not None:axes[-1].plot(x,[w['device_sqi_median']]*2,color='#24845c')
            if w.get('server_template_correlation') is not None:axes[-1].plot(x,[w['server_template_correlation']*100]*2,color='#1765b0',ls='--')
        if 'af_threshold' in m:axes[-2].axhline(m['af_threshold'],color='#d32e2e',ls=':',lw=.8)
        axes[-2].set(xlim=(start,end),ylim=(-.04,1.05),ylabel='AF p / flag')
        axes[-2].legend(handles=[Line2D([],[],color='#d32e2e',label='Server AF probability'),Line2D([],[],color='#24845c',ls='--',label='Observed device confirmed flag')],loc='center left',fontsize=8)
        axes[-1].set(xlim=(start,end),ylim=(0,105),ylabel='SQI / corr ×100',xlabel='Reference time (s)')
        axes[-1].legend(handles=[Line2D([],[],color='#24845c',label='Device SQI event median'),Line2D([],[],color='#1765b0',ls='--',label='Server template correlation ×100')],loc='lower left',fontsize=8)
        fig.suptitle(f'T11 | record {m["record"]} / {m["metadata"]["lead"]} | {start:.0f}–{end:.2f} s | vector, all samples',fontsize=14)
        fig.legend(handles=handles,loc='outside lower center',ncol=3,fontsize=8)
        path=folder/f'{number+1:03d}_{int(start):04d}-{int(math.ceil(end)):04d}s.svg';fig.savefig(path)
        if number==0:fig.savefig(out/'preview.png',dpi=100)
        plt.close(fig);strips.append(dict(start_s=float(start),end_s=float(end),svg=path.relative_to(out).as_posix()))
        if (number+1)%20==0:print(f'SVG: {number+1}/{math.ceil(duration/segment)}',flush=True)
    write_csv(out/'segments.csv',strips)
    fig,axes=plt.subplots(3,1,figsize=(17,9),sharex=True,layout='constrained')
    for r in rhythms:
        if r['label'] in ['(AFIB','(AFL']:axes[0].axvspan(r['start_s']/60,r['end_s']/60,ymin=.6,ymax=.9,color='#ffcf40',hatch='//' if r['label']=='(AFL' else None)
    for w in windows:
        if w.get('af_server'):axes[0].plot([w['start_s']/60,w['end_s']/60],[.3,.3],color='#d32e2e',lw=9)
    axes[0].set(ylim=(0,1),yticks=[.3,.75],yticklabels=['Model AF','GT AF / AFL'])
    tx=[(w['start_s']+w['end_s'])/120 for w in windows]
    axes[1].plot(tx,[w.get('p_af',np.nan) for w in windows],color='#d32e2e',label='Server AF probability')
    if 'af_threshold' in m:axes[1].axhline(m['af_threshold'],color='#d32e2e',ls=':')
    axes[1].set_ylabel('AF probability');axes[1].legend()
    axes[2].plot(gt[1:]/60,np.diff(gt)*1000,color='#777',lw=.7,label='GT RR')
    pp=device[(device>=m['clock']['reference_start_s'])&(device<=m['clock']['reference_end_s'])]
    axes[2].scatter(pp[1:]/60,np.diff(pp)*1000,s=3,color='#1765b0',label='Device RR')
    axes[2].set(xlabel='Reference time (min)',ylabel='RR (ms)');axes[2].legend()
    for ax in axes:ax.grid(alpha=.2)
    fig.suptitle(f'Record {m["record"]} | RMSE {m["primary_rmse_mv"]:.4f} mV | yellow GT, red model AF')
    fig.savefig(out/'overview.svg');plt.close(fig)
    summary=m['summary'];rr=m['device_peaks']['rr']
    rows=[]
    for name,value in [('Server AF',m['af_server']),('Device raw AF',m['af_device_raw']),('Device confirmed AF',m['af_device_confirmed'])]:
        if value:rows.append(f'<tr><td>{name}</td><td>{value["n"]}</td><td>{value["tp"]}</td><td>{value["fn"]}</td><td>{value["fp"]}</td><td>{value["tn"]}</td><td>{percent(value["f1"])}</td><td>{percent(value["recall"])}</td></tr>')
    links=''.join(f'<a href="{r["svg"]}">{r["start_s"]:.0f}–{r["end_s"]:.1f} s</a> ' for r in strips)
    unknown_note='N/A for AF recall/F1 when no positive class exists; no positive and no prediction is not scored as perfect AF detection.'
    document=f'''<!doctype html><html lang="vi"><meta charset="utf-8"><title>T11 record {m['record']}</title><style>body{{font:16px/1.55 system-ui;max-width:1250px;margin:40px auto;padding:0 24px;color:#203047}}table{{border-collapse:collapse;width:100%;margin:20px 0}}td,th{{padding:8px;border-bottom:1px solid #ddd;text-align:left}}th{{background:#eef3f8}}a{{color:#1559a7}}img{{width:100%}}.note{{background:#fff5d8;padding:16px;border-left:4px solid #e9b521}}.links a{{display:inline-block;padding:6px}}</style>
<h1>T11 · record {m['record']} / {html.escape(m['metadata']['lead'])}</h1>
<p>Pearson r: {m['waveform']['pearson_r']:.6f}; reconstruction SNR: {m['waveform']['snr_db']:.3f} dB. SNR uses centered reference power divided by capture-reference error power after the same amplitude/clock mapping as RMSE.</p>
<table><tr><th>RMSE</th><th>F1 AFib (server)</th><th>Recall AFib (server)</th><th>F1 RR (device)</th></tr><tr><td><b>{summary['rmse_mv']:.4f} mV</b></td><td>{percent(summary['af_f1'])}</td><td>{percent(summary['af_recall'])}</td><td>{percent(summary['rr_f1'])}</td></tr></table>
<p><a href="report.zip">Download report + SVG</a> · <a href="metrics.json">Metrics/definitions</a> · <a href="summary.csv">Summary CSV</a> · <a href="windows_10s.csv">AF/SQI windows</a> · <a href="peak_matching.csv">Peaks</a> · <a href="rr_matching.csv">RR</a></p>
<div class="note">One primary RMSE: {html.escape(m['primary_rmse_definition'])}. Mapping mode: <b>{m['amplitude_mapping']['mode']}</b>. Fitted gain/offset removes gain error and is not independent absolute amplitude calibration. Clock alignment is reference-assisted offline. Scored reference interval {m['clock']['reference_start_s']:.3f}–{m['clock']['reference_end_s']:.3f} s, {m['clock']['evaluated_samples']:,} actual-overlap samples. No extrapolation of missing start/end data. No timestamp gaps found.</div>
<h2>AFib evaluation</h2><p>GT positive: any (AFIB overlap in the native capture 10 s window. Flutter (AFL and other rhythms are AF-negative. Unknown GT excluded. Frozen deployed threshold: {m.get('af_threshold','unavailable')}. {unknown_note}</p><table><tr><th>Source</th><th>Windows</th><th>TP</th><th>FN</th><th>FP</th><th>TN</th><th>F1</th><th>Recall</th></tr>{''.join(rows)}</table>
<p>Device validity-unavailable windows: {m['device_af_unavailable_windows']}. Device AF is the observed BLE state in each 10 s region, not exact original 30-RR boundaries. No valid flag means unavailable, not negative. SQI does not gate AF; abnormal model output is separate from quality.</p>
<h2>R peaks and RR</h2><p>Device missed {m['device_peaks']['fn']} peaks, extra {m['device_peaks']['fp']}, peak recall {percent(m['device_peaks']['recall'])}. Endpoint tolerance +/-{m['device_peaks']['tolerance_ms']:g} ms. RR TP={rr['tp']}, FN={rr['fn']}, FP={rr['fp']}; recall={percent(rr['recall'])}, precision={percent(rr['precision'])}, F1={percent(rr['f1'])}. A RR matches only if both endpoints match consecutive detector peaks. Matched RR error RMS={rr['error_ms']['rmse']} ms. This definition does not hide missed beats with interpolation.</p>
<h2>Overview</h2><a href="overview.svg"><img src="overview.svg" alt="GT AF and model AF with RR"></a><h2>Vector waveform strips</h2><p>Yellow: GT AF or abnormal beat context; hatched yellow: flutter; red top band: server AF; black circles: missing device R peaks. Every waveform sample is retained; no raster in SVG.</p><div class="links">{links}</div>
<h2>Provenance</h2><p>Official WFDB reference/annotations, per-record bundle with SHA256. <a href="evaluation_input.json">Input hashes</a>. Capture: {html.escape(m['capture'])}. Analysis never modifies the CSV, prepared record or production firmware. Legacy AF validity stays unknown unless explicitly supplied.</p><p>Run: <code>python T11/eval.py evaluate CAPTURE.csv --record {m['record']}</code>. Results are specific to this bench recording; model screening output is not a medical diagnosis.</p></html>'''
    (out/'report.html').write_text(document,encoding='utf-8')
    with zipfile.ZipFile(out/'report.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for path in out.rglob('*'):
            if path.is_file() and path.suffix in ['.html','.svg','.json','.csv']:archive.write(path,path.relative_to(out))
