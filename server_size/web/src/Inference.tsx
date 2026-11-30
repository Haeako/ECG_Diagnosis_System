import {useEffect,useState} from 'react';
type Result={result_id?:string;created_utc?:string;session_id:string;window_id:string;compute_ms:number;server_current:boolean;server:{bpm_server:number|null;server_template_correlation:number|null;p_server:number|null};fusion:{probability:number|null;prediction:boolean|null;route:string;threshold:number|null}};
const format=(v:number|null|undefined,d=3)=>v==null?'Unavailable':v.toFixed(d);
export function Inference({url}:{url:string}){
 const [readiness,setReadiness]=useState<{ready:boolean;loaded:boolean;missing:string[]}|null>(null);
 const [history,setHistory]=useState<Result[]>([]);
 const [input,setInput]=useState(''),[fileName,setFileName]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[result,setResult]=useState<Result|null>(null);
 const endpoint=url.replace(/\/$/,'')+'/api/v1/inference';
 useEffect(()=>{let active=true;const run=async()=>{try{const r=await fetch(endpoint+'/status');if(!r.ok)throw Error('Inference status unavailable');const data=await r.json();if(active)setReadiness(data);}catch(e){if(active)setError(String(e));}};void run();const timer=setInterval(()=>void run(),10000);return()=>{active=false;clearInterval(timer);};},[endpoint]);
 useEffect(()=>{let active=true;void fetch(endpoint+'/results').then(r=>r.ok?r.json():[]).then(rows=>{if(active)setHistory(rows);}).catch(()=>{});return()=>{active=false;};},[endpoint,result]);
 async function evaluate(){setError('');setResult(null);setBusy(true);try{const value=JSON.parse(input);if(!Array.isArray(value.waveform)||value.waveform.length!==3600)throw Error('Provide 3600 samples at 360 Hz (10 seconds).');const r=await fetch(endpoint+'/window',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));setResult(data);}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <section className="panel" style={{padding:24}}><div className="panel-head"><div><span className="eyebrow">COMPLETED WINDOW ANALYSIS</span><h2>BPM ? Waveform SQI ? AF ? Logistic fusion</h2></div><span className="badge">{readiness?.ready?'Models available':'Models not ready'}</span></div>
 <p>Analyze a complete 10-second, full-rate ECG window. Results belong to the uploaded session, independently of the live monitor. SQI does not block AF inference.</p>
 <p>Model pipeline: SWT/SepConv + ECGFounder + frozen SHDB Logistic Regression.</p>
 {!!readiness?.missing.length&&<div role="status" className="alert">Missing: {readiness.missing.join(', ')}</div>}
 <label>Window JSON <input type="file" accept=".json,application/json" onChange={async e=>{const f=e.target.files?.[0];if(!f)return;if(f.size>2000000){setError('File exceeds 2 MB');return;}setFileName(f.name);setInput(await f.text());setResult(null);setError('');}}/></label>
 <p className="footnote">Required: session_id, window_id, waveform[3600] in notch ADC counts / 200, start_ms, processing_start_ms, snapshot_ms. Optional device result must use the same session and clock. Do not upload a decimated BLE trace as full-rate ECG.</p>
 <p>{fileName}</p><button onClick={()=>void evaluate()} disabled={!input||busy||!readiness?.ready}>{busy?'Analyzing?':'Analyze window'}</button>
 {error&&<div role="alert" className="alert">{error}</div>}
 {result&&<div aria-live="polite"><h3>Session {result.session_id} ? Window {result.window_id}</h3>
 <dl><dt>Server BPM</dt><dd>{format(result.server.bpm_server,1)}</dd><dt>Waveform template correlation</dt><dd>{format(result.server.server_template_correlation)}</dd><dt>ECGFounder AF probability</dt><dd>{format(result.server.p_server)}</dd><dt>Fusion AF probability</dt><dd>{format(result.fusion.probability)}</dd><dt>Route / threshold</dt><dd>{result.fusion.route} / {format(result.fusion.threshold)}</dd><dt>AF screening result</dt><dd>{result.fusion.prediction===null?'Unavailable':result.fusion.prediction?'Positive screening':'Negative screening'}</dd><dt>Server available at snapshot</dt><dd>{String(result.server_current)}</dd><dt>Compute time</dt><dd>{format(result.compute_ms,1)} ms</dd></dl>
 <button onClick={()=>{const blob=new Blob([JSON.stringify(result,null,2)],{type:'application/json'});const href=URL.createObjectURL(blob);const a=document.createElement('a');a.href=href;a.download='ecg-inference.json';a.click();URL.revokeObjectURL(href);}}>Download result JSON</button></div>}
 <h3>Saved analyses</h3><ul>{history.slice(0,10).map(r=><li key={r.result_id||r.window_id}><button onClick={()=>setResult(r)}>{r.session_id} ? {r.window_id} ? {r.created_utc?new Date(r.created_utc).toLocaleString():''}</button></li>)}</ul>
 <p className="footnote">Research screening output, not a confirmed medical diagnosis.</p></section>;
}
