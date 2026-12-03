"""Summarize timing without changing raw logs; show raw and drift-adjusted pipeline lag."""
import argparse,json
from pathlib import Path


def analyze(run):
    run=Path(run);summary=json.loads((run/'summary.json').read_text())
    if summary.get('mode') in ('sd_database','sd_card_database'):
        report=run/'report.json'
        if not report.exists():
            raise ValueError('Run verify_sd.py with the physical SD card first')
        return json.loads(report.read_text(encoding='utf-8'))
    import numpy as np
    marks=[json.loads(x) for x in (run/'markers.jsonl').read_text().splitlines()]
    marks=sorted({x['marker']:x for x in marks if x.get('kind')=='mark'}.values(),key=lambda x:x['marker'])
    if len(marks)!=4:raise ValueError('Need baseline and all three reference markers')
    device=np.asarray([m['mark_device_us'] for m in marks],float)
    ref=np.asarray([m['mark_reference_us']/1e6 for m in marks],float)
    if np.any(np.diff(device)<=0) or np.any(np.diff(ref)<=0):raise ValueError('Nonmonotonic clock anchors')
    pairs=[json.loads(x) for x in (run/'pairing.jsonl').read_text().splitlines()]
    adjusted=[];bounds=[];extrapolated=0
    for row in pairs:
        t=row['device_available_us'];j=max(0,min(len(device)-2,int(np.searchsorted(device,t)-1)))
        # Offline interpolation is for measurement only, never retroactive live fusion.
        mapped=ref[j]+(t-device[j])*(ref[j+1]-ref[j])/(device[j+1]-device[j])
        adjusted.append((row['server_finished_ref_s']-mapped)*1000)
        bounds.append((marks[j]['rtt_s']+marks[j+1]['rtt_s'])*1000)
        extrapolated+=int(t>device[-1] or t<device[0])
    def stats(values):
        return dict(p50=float(np.median(values)),p99=float(np.percentile(values,99)),max=float(np.max(values))) if values else None
    sd_path=run/'sd_verification.json';sd=json.loads(sd_path.read_text()) if sd_path.exists() else None
    passed=bool(summary['full_24h'] and summary['timing_pass'] and summary['stream_pass'] and summary['server_windows'] and
                summary['device']['sd_marks_verified'] and sd and sd['status']=='PASS')
    report=dict(t10_pass=passed,status='PASS' if passed else ('SD_PENDING' if not sd else 'NOT_PASS'),
        device_vs_reference=summary['markers'],server_vs_reference='Sample-clock reconstruction uses observed full-rate waveform indices; see markers. PC server clock is the reference itself, not an independently calibrated clock.',
        pipeline_lag_raw_ms=summary['server_minus_device_ms'],pipeline_lag_drift_adjusted_ms=stats(adjusted),
        mapping_uncertainty_bound_ms=stats(bounds),extrapolated_windows=extrapolated,
        note='Post-hoc piecewise clock interpolation. Extrapolated tail after hour 23 has unbounded additional oscillator-change error; not a precise one-way network latency measurement.',
        full_24h=summary['full_24h'],stream_pass=summary['stream_pass'],sd_verification=sd['status'] if sd else 'PENDING')
    (run/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False))
    text=['# T10 result',f"Status: {report['status']}; full 24h: {summary['full_24h']}",'', '| Mark | Device error s | Server sample-clock error s | Bound s |','|---|---:|---:|---:|']
    for m in summary['markers']:text.append(f"| {m['marker']} | {m['device_clock_error_s']:.6f} | {m['reconstructed_sample_clock_error_s']:.6f} | {m['uncertainty_bound_s']:.6f} |")
    text+=['',f"Raw server-device lag ms: {report['pipeline_lag_raw_ms']}",f"Drift-adjusted lag ms: {report['pipeline_lag_drift_adjusted_ms']}",f"SD readback: {report['sd_verification']}",report['note']]
    (run/'REPORT.md').write_text('\n'.join(text),encoding='utf8');return report
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',required=True);a=p.parse_args();print(json.dumps(analyze(a.run),indent=2,ensure_ascii=False))
