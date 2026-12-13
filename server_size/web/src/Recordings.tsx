import {useEffect,useRef,useState,type ReactNode} from 'react';
import type {Session,State,Transport} from './model';
import {ReviewWaveform} from './ReviewWaveform';
import './sessions.css';

type Recording=Pick<Session,'id'|'source'|'status'|'started_utc'>&{name:string|null;analysis:string};
type Sync={status:string;files?:number;current_file?:string;file_bytes?:number;file_size?:number;error?:string};
type SegmentSummary={number:number;start_ms:number;end_ms:number;rate:number;samples:number;eligible:number;
  analyzed:number;bpm:number|null;af:number|null;flagged:number|null;quality:string|null};
type Review={indexed:string;status:string;error:string|null;windows:number;eligible:number;analyzed:number;
  flagged:number;poor:number;mean_bpm:number|null;duration_ms:number|null;segments:SegmentSummary[];page_size:number};
type Segment={number:number;start_ms:number;end_ms:number;rate:number;eligible:boolean;gap_before:boolean;
  waveform:[number,number][];result:{
    server:{bpm_server?:number|null;server_n_peaks?:number;server_rr_cv?:number|null;r_peak_indices?:number[];
      server_sqi?:{quality_label?:string;template_correlation?:number|null;reason?:string}};
    fusion:{probability?:number|null;threshold?:number|null;prediction?:boolean|null};
  }|null};

const sourceName=(source:string)=>({ble:'BLE',sd:'SD card',upload:'Upload',demo:'Demo'}[source]||source);
const date=(value:string)=>new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
const time=(ms:number)=>{const s=Math.max(0,Math.round(ms/100))/10;return `${Math.floor(s/60)}:${(s%60).toFixed(1).padStart(4,'0')}`;};
const interval=(segment:{start_ms:number;end_ms:number})=>`${time(segment.start_ms)} – ${time(segment.end_ms)}`;
const metric=(value:number|null|undefined,digits=0)=>value==null?'—':value.toFixed(digits);
const percent=(value:number|null|undefined)=>value==null?'—':`${metric(value*100,1)}%`;
const busy=(status:string)=>status==='queued'||status==='running';
const qualityLabel=(value:string|null|undefined)=>value==='acceptable'?'Usable':value==='unacceptable'?'Low':'—';
const stateLabel=(status:string)=>({idle:'Ready',queued:'Queued',running:'Analyzing',complete:'Analyzed',error:'Needs review'}[status]||status);
const noPeaks:number[]=[];
export const canSync=(state:State,busy:boolean)=>state.connection==='connected'&&!state.session_id&&!state.streaming&&!state.sync_busy&&!busy;

function saveBlob(blob:Blob,name:string){
  const url=URL.createObjectURL(blob);
  const link=document.createElement('a');link.href=url;link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export function Recordings({transport,state,replay}:{transport:Transport;state:State;replay:(session:Recording)=>ReactNode}){
  const [records,setRecords]=useState<Recording[]>([]),[sync,setSync]=useState<Sync>({status:'idle'});
  const [selected,setSelected]=useState<string|null>(null),[query,setQuery]=useState('');
  const [pending,setPending]=useState(false),[revision,setRevision]=useState(0);
  const [notice,setNotice]=useState(''),[error,setError]=useState(''),[loaded,setLoaded]=useState(false);
  const input=useRef<HTMLInputElement>(null);
  useEffect(()=>{
    let active=true,timer:ReturnType<typeof setTimeout>;
    const refresh=async()=>{
      try{
        const [rows,status]=await Promise.all([transport.request<Recording[]>('sessions/library'),transport.request<Sync>('recordings/sync')]);
        if(active){
          setRecords(rows);setSync(status);setLoaded(true);
          setSelected(id=>id??rows.find(row=>row.status!=='recording')?.id??null);
        }
      }catch(e){if(active)setError(e instanceof Error?e.message:String(e));}
      finally{if(active)timer=setTimeout(refresh,3000);}
    };
    void refresh();return()=>{active=false;clearTimeout(timer);};
  },[transport,revision]);

  async function act(action:()=>Promise<void>){
    setPending(true);setError('');setNotice('');
    try{await action();setRevision(value=>value+1);}
    catch(e){setError(e instanceof Error?e.message:String(e));}
    finally{setPending(false);}
  }
  async function upload(file:File){
    if(!file.name.toLowerCase().endsWith('.csv'))throw new Error('Choose a CSV ECG recording.');
    const result=await transport.request<{id:string;existing:boolean}>(`sessions/upload?filename=${encodeURIComponent(file.name)}`,'POST',file);
    setSelected(result.id);
    setNotice(result.existing?'Opened the existing recording.':'Recording uploaded.');
  }
  const recording=records.find(row=>row.id===selected);
  const visible=records.filter(row=>`${row.name??''} ${sourceName(row.source)} ${date(row.started_utc)}`.toLowerCase().includes(query.trim().toLowerCase()));
  return <section className="session-workspace" aria-label="ECG sessions">
    <div className="session-toolbar">
      <details className="session-format"><summary>CSV format</summary><div>
        <strong>Single-channel ECG · 360 Hz · up to 64 MiB</strong>
        <code>timestamp_ms,adc_counts</code>
        <p>Firmware CSV and Gateway CSV exports are supported.</p>
      </div></details>
      <div className="session-toolbar-actions">
        <button title="Connect an idle ECG device to sync its SD card" disabled={!canSync(state,pending||sync.status==='running')}
          onClick={()=>void act(async()=>setSync(await transport.request<Sync>('recordings/sync','POST')))}>Sync SD</button>
        <button className="primary" disabled={pending} onClick={()=>input.current?.click()}><span aria-hidden="true">↑</span> Upload CSV</button>
        <input ref={input} hidden type="file" accept=".csv,text/csv" aria-label="Upload ECG CSV" onChange={event=>{
          const file=event.currentTarget.files?.[0];event.currentTarget.value='';
          if(file)void act(()=>upload(file));
        }}/>
      </div>
    </div>
    {sync.status==='running'&&<div className="session-message" role="status">
      Syncing SD · {sync.files??0} files {sync.current_file&&<>· {sync.current_file}</>}
      {!!sync.file_size&&<progress value={sync.file_bytes??0} max={sync.file_size} aria-label="SD file transfer"/>}
    </div>}
    {notice&&<p className="session-message" role="status">{notice}</p>}
    {(error||sync.error)&&<div className="alert" role="alert">{error||sync.error}
      {error&&<button aria-label="Dismiss error" onClick={()=>setError('')}>×</button>}
    </div>}
    <div className="session-desk">
      <aside className="panel session-library" aria-label="Recording library">
        <div className="session-library-head"><h2>Recordings</h2><span>{records.length}</span></div>
        <input type="search" placeholder="Find a recording" aria-label="Find a recording" value={query} onChange={event=>setQuery(event.target.value)}/>
        <div className="session-list">
          {visible.map(row=><button key={row.id} className="session-row" aria-pressed={row.id===selected}
            disabled={row.status==='recording'} onClick={()=>setSelected(row.id)}>
            <strong>{row.name||date(row.started_utc)}</strong>
            <span>{sourceName(row.source)}{row.name&&<> · {date(row.started_utc)}</>}</span>
            {row.status==='recording'?<small className="session-tag flag">Recording</small>:
              row.analysis!=='idle'&&<small className={`session-tag ${row.analysis==='complete'?'ok':''}`}>{stateLabel(row.analysis)}</small>}
          </button>)}
          {!visible.length&&<p className="empty">{!loaded?'Loading…':records.length?'No matches':'No recordings yet'}</p>}
        </div>
      </aside>
      {recording?<ReviewDesk key={`${recording.id}`} transport={transport} recording={recording} replay={replay}
        remove={()=>act(async()=>{await transport.request(`sessions/${recording.id}`,'DELETE');setSelected(null);})}/>:
        <section className="panel session-prompt"><span aria-hidden="true">⌁</span><h2>ECG review</h2>
          <p>{records.length?'Select a finished recording.':'Upload a CSV or record from the ECG monitor.'}</p></section>}
    </div>
  </section>;
}

function ReviewDesk({transport,recording,replay,remove}:{transport:Transport;recording:Recording;
    replay:(session:Recording)=>ReactNode;remove:()=>Promise<void>}){
  const path=`sessions/${recording.id}`;
  const [review,setReview]=useState<Review|null>(null),[segment,setSegment]=useState<Segment|null>(null);
  const [selected,setSelected]=useState(0),[revision,setRevision]=useState(0);
  const [zoom,setZoom]=useState(10),[range,setRange]=useState(0),[offset,setOffset]=useState(0);
  const [markers,setMarkers]=useState(true),[playing,setPlaying]=useState(false);
  const [confirmDelete,setConfirmDelete]=useState(false),[working,setWorking]=useState(false);
  const [error,setError]=useState('');
  const pageSize=review?.page_size??12;
  const page=Math.floor(selected/pageSize);
  const selectedRow=review?.segments.find(item=>item.number===selected);
  const analyzed=selectedRow?.analyzed;
  const pageLoaded=selectedRow!==undefined;
  useEffect(()=>{
    let active=true,timer:ReturnType<typeof setTimeout>;
    const refresh=async()=>{
      try{
        const data=await transport.request<Review>(`${path}/review?page=${page}`);
        if(active)setReview(data);
      }catch(e){if(active)setError(e instanceof Error?e.message:String(e));}
      finally{if(active)timer=setTimeout(refresh,1600);}
    };
    void refresh();return()=>{active=false;clearTimeout(timer);};
  },[transport,path,page,revision]);
  useEffect(()=>{
    if(!pageLoaded)return;
    let active=true;
    transport.request<Segment>(`${path}/review/${selected}`).then(data=>{
      if(active)setSegment(data);
    }).catch(e=>{if(active)setError(e instanceof Error?e.message:String(e));});
    return()=>{active=false;};
  },[transport,path,selected,pageLoaded,analyzed]);
  const displayed=segment?.number===selected?segment:null;
  const inProgress=working||!!review&&busy(review.status);
  const duration=displayed?displayed.end_ms-displayed.start_ms:0;
  const panLimit=Math.max(0,Math.round(duration-zoom*1000));
  const result=displayed?.result;
  const sqi=result?.server.server_sqi;
  const peaks=markers?result?.server.r_peak_indices??noPeaks:noPeaks;
  function select(number:number){setSelected(number);setOffset(0);}
  async function run(){
    setWorking(true);setError('');
    try{
      await transport.request(`${path}/analysis`,'POST');
      setReview(current=>current&&({...current,status:'queued',error:null}));
      setRevision(value=>value+1);
    }catch(e){setError(e instanceof Error?e.message:String(e));}
    finally{setWorking(false);}
  }
  async function download(format:'csv'|'json'|'results'){
    setError('');
    const name=recording.name?.replace(/\.csv$/i,'')||`ecg-${recording.id.slice(0,8)}`;
    try{saveBlob(await transport.export(recording.id,format),format==='results'?`${name}-analysis.jsonl`:`${name}.${format}`);}
    catch(e){setError(e instanceof Error?e.message:String(e));}
  }
  return <div className="session-review">
    <section className="panel review-header">
      <div className="review-heading">
        <div><div className="review-heading-meta"><span className="session-tag">{sourceName(recording.source)}</span>
          {recording.name&&<time>{date(recording.started_utc)}</time>}</div>
          <h2>{recording.name||date(recording.started_utc)}</h2>
        </div>
        <div className="review-header-actions">
          <details className="session-format review-menu"><summary>Actions</summary><div>
            <button onClick={()=>void download('csv')}>Download CSV</button>
            <button onClick={()=>void download('json')}>Download packets</button>
            {!!review?.analyzed&&<button onClick={()=>void download('results')}>Download results</button>}
            {recording.source==='ble'&&<button onClick={()=>setPlaying(value=>!value)}>{playing?'Close replay':'Replay capture'}</button>}
            {recording.source!=='sd'&&<button className="text-danger" disabled={inProgress||review?.indexed==='preparing'}
              onClick={()=>setConfirmDelete(true)}>Delete recording</button>}
          </div></details>
          <button className="primary" disabled={inProgress||review?.indexed!=='ready'||!review.eligible} onClick={()=>void run()}>
            {inProgress?'Analyzing…':review?.status==='complete'?'Run again':review?.status==='error'||review?.analyzed?'Resume analysis':'Run analysis'}
          </button>
        </div>
      </div>
      {confirmDelete&&<div className="review-confirm"><span>Delete this recording?</span>
        <button className="danger-outline" onClick={()=>{setConfirmDelete(false);void remove();}}>Delete</button>
        <button onClick={()=>setConfirmDelete(false)}>Cancel</button></div>}
      <div className="review-stats" aria-label="Recording summary">
        <div><span>Duration</span><strong>{review?.duration_ms!=null?time(review.duration_ms):'—'}</strong></div>
        <div><span>Mean heart rate</span><strong>{metric(review?.mean_bpm)} <small>bpm</small></strong></div>
        <div><span>AF flagged</span><strong>{review?.analyzed?review.flagged:'—'} <small>{review?.analyzed?`/ ${review.analyzed}`:''}</small></strong></div>
        <div><span>Low signal quality</span><strong>{review?.analyzed?review.poor:'—'} <small>{review?.analyzed?`/ ${review.analyzed}`:''}</small></strong></div>
      </div>
      {(inProgress||review?.indexed==='preparing')&&<div className="review-progress" role="status">
        <span>{inProgress?`Analysis · ${review?.analyzed??0} / ${review?.eligible??0}`:'Preparing waveform…'}</span>
        {inProgress?<progress value={review?.analyzed??0} max={review?.eligible||1} aria-label="Analysis progress"/>:
          <progress aria-label="Preparing waveform"/>}
      </div>}
    </section>
    {(error||review?.error)&&<p className="alert" role="alert">{error||review?.error}</p>}
    {playing&&replay(recording)}
    <section className="panel review-signal">
      <div className="review-section-head">
        <div><h2>ECG waveform</h2>{displayed&&<p>{interval(displayed)} · {displayed.rate} Hz · ADC counts{displayed.gap_before?' · After a signal gap':''}</p>}</div>
        {displayed&&<div className="review-signal-tools">
          <label>Zoom <select aria-label="ECG zoom" value={zoom} onChange={event=>{setZoom(Number(event.target.value));setOffset(0);}}>
            <option value={10}>10 s</option><option value={5}>5 s</option><option value={2.5}>2.5 s</option>
          </select></label>
          <label>Scale <select aria-label="ECG amplitude scale" value={range} onChange={event=>setRange(Number(event.target.value))}>
            <option value={0}>Auto</option>{[250,500,1000,2000,4000].map(value=><option key={value} value={value}>±{value}</option>)}
          </select></label>
        </div>}
      </div>
      {displayed?<><ReviewWaveform waveform={displayed.waveform} peaks={peaks} startMs={displayed.start_ms}
        durationMs={duration} zoom={zoom} offset={offset} range={range}/>
        <div className="review-strip-controls">
          <div className="review-strip-nav">
            <button aria-label="Previous ECG segment" disabled={selected===0} onClick={()=>select(selected-1)}>←</button>
            <span>Segment {selected+1} / {review?.windows??1}</span>
            <button aria-label="Next ECG segment" disabled={selected+1>=(review?.windows??1)} onClick={()=>select(selected+1)}>→</button>
          </div>
          {panLimit>25&&<input aria-label="Pan waveform" type="range" min={0} max={panLimit} step={25}
            value={offset} onChange={event=>setOffset(Number(event.target.value))}/>}
          {!!result?.server.r_peak_indices?.length&&<label className="check-label review-marker"><input type="checkbox"
            checked={markers} onChange={event=>setMarkers(event.target.checked)}/><span>▼</span> R-peaks</label>}
        </div>
        <div className="review-readings">
          <div><span>Heart rate</span><strong>{metric(result?.server.bpm_server,1)} <small>bpm</small></strong>
            {result?.server.server_n_peaks!=null&&<small>{result.server.server_n_peaks} R-peaks</small>}</div>
          <div><span>Signal quality</span><strong className={sqi?.quality_label==='unacceptable'?'review-warn':''}>{qualityLabel(sqi?.quality_label)}</strong>
            {sqi?.template_correlation!=null&&<small>Template r = {metric(sqi.template_correlation,2)}</small>}</div>
          <div><span>AF probability</span><strong>{percent(result?.fusion.probability)}</strong>
            {result?.fusion.threshold!=null&&<small>Threshold {percent(result.fusion.threshold)}</small>}</div>
          <div><span>AF screening</span><strong className={result?.fusion.prediction?'review-warn':''}>
            {result?.fusion.prediction==null?'—':result.fusion.prediction?'Flagged':'Below threshold'}</strong>
            {result?.server.server_rr_cv!=null&&<small>RR CV {metric(result.server.server_rr_cv,2)}</small>}</div>
        </div>
        {sqi?.reason&&sqi.quality_label!=='acceptable'&&<p className="review-note">{sqi.reason}</p>}
        {!displayed.eligible&&<p className="review-note">Analysis requires 10 contiguous seconds at 360 Hz.</p>}
      </>:<p className="empty">{review?.indexed==='ready'&&!review.windows?'No ECG waveform in this session.':'Loading ECG waveform…'}</p>}
    </section>
    {!!review?.windows&&<section className="panel review-timeline">
      <div className="review-section-head"><div><h2>Segment results</h2><p>{review.analyzed} / {review.eligible} analyzed</p></div>
        <div className="review-strip-nav">
          <button aria-label="Previous results page" disabled={!page} onClick={()=>select((page-1)*pageSize)}>←</button>
          <span>{page+1} / {Math.ceil(review.windows/pageSize)}</span>
          <button aria-label="Next results page" disabled={(page+1)*pageSize>=review.windows} onClick={()=>select((page+1)*pageSize)}>→</button>
        </div>
      </div>
      <div className="table-wrap"><table><thead><tr><th>Interval</th><th>HR · bpm</th><th>SQI</th><th>AF probability</th><th>Screening</th></tr></thead>
        <tbody>{review.segments.map(row=><tr key={row.number} data-current={row.number===selected} onClick={()=>select(row.number)}>
          <td><button aria-pressed={row.number===selected} onClick={()=>select(row.number)}>{interval(row)}</button></td>
          <td>{metric(row.bpm,1)}</td>
          <td className={row.quality==='unacceptable'?'review-warn':''}>{qualityLabel(row.quality)}</td>
          <td><span className="review-score">{row.af!=null&&<meter min={0} max={1} value={row.af} aria-label="AF probability"/>}{percent(row.af)}</span></td>
          <td>{row.flagged===1?<span className="session-tag flag">Flagged</span>:row.flagged===0?'Below threshold':
            row.eligible?(row.analyzed?'Unavailable':'Pending'):'Preview only'}</td>
        </tr>)}</tbody></table></div>
    </section>}
  </div>;
}
