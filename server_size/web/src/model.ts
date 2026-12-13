export type ServerSQI = {status:string;method:string;features:Record<string,number>|null;quality_label?:'acceptable'|'unacceptable';flatline?:boolean;template_correlation?:number|null;beat_feasible?:boolean;threshold?:number;reason?:string;window_start_us?:number;window_end_us?:number;source?:string};
export type Sample = {t:number; v:number; gap?:boolean};
export type EventPacket = {v:1; type:'event'; source:string; epoch:number; received_utc:string; t:number; flags:number; r_peak:boolean; bpm:number|null; rr_ms:number|null; bpm_raw:number; rr_raw:number; sqi_score:number|null; sqi_status:number; sqi_rule_mask:number; af_probability_raw:number; af_valid:boolean|null; af_score:number; af_event_id:number; af:string; ble_version?:number; cursor?:number};
export type WavePacket = {v:1; type:'waveform'; source:string; epoch:number; received_utc:string; samples:Sample[]; sequence:number; period_ms:number; missing_packets:number; cursor?:number};
export type BatteryPacket = {v:1;type:'battery';source:string;epoch:number;received_utc:string;t:number;valid:boolean;millivolts:number|null;percent:number|null;low:boolean;charging:null;estimated:true;cursor?:number};
export type Packet = EventPacket | WavePacket | BatteryPacket;
export type State = {sync_busy?:boolean;v:1; type:'state'; source:string; connection:string; streaming:boolean; session_id:string|null; epoch:number; command_sent:{command:string;at:string;acknowledged:boolean}|null; device_recording:string; counters:Record<string,number>; packets_per_second:number; logs:{at:string;message:string}[]; last_sample_age_s?:number|null;battery?:BatteryPacket|null;battery_age_s?:number|null;server_sqi?:ServerSQI|null;server_sqi_age_s?:number|null};
export type Message = Packet | State | {v:1;type:'gap';reason:string};
export type Session = {id:string;started_utc:string;ended_utc:string|null;source:string;status:string;reason:string|null;packets:number};

export const emptyState = ():State => ({v:1,type:'state',source:'ble',connection:'disconnected',streaming:false,session_id:null,epoch:0,command_sent:null,device_recording:'unknown',counters:{},packets_per_second:0,logs:[]});

export class ECGStore {
  samples:Sample[]=[];
  events:EventPacket[]=[];
  state=emptyState();
  transport='offline';
  revision=0;
  lastArrival=0;
  private epoch='';
  private batteryArrival=0;
  private eventArrival:number|null=null;
  private gap=false;
  ingest(message:Message) {
    if(message.type==='gap') {this.gap=true; this.revision++; return;}
    if(message.type==='state') {this.state=message;this.batteryArrival=performance.now();this.revision++;return;}
    if(message.type==='battery') {this.state={...this.state,battery:message,battery_age_s:0};this.batteryArrival=performance.now();this.revision++;return;}
    const epoch=`${message.source}:${message.epoch}`;
    if(this.epoch!==epoch) {this.samples=[];this.events=[];this.eventArrival=null;this.epoch=epoch;this.gap=true;}
    if(message.type==='waveform') {
      const previous=this.samples.at(-1);
      const gap=this.gap || message.missing_packets>0 || !!(previous && message.samples[0].t-previous.t>message.period_ms*2);
      this.samples.push(...message.samples.map((sample,i)=>({...sample,gap:i===0&&gap})));
      if(this.samples.length>4500) this.samples.splice(0,this.samples.length-4500);
      this.gap=false;
      this.lastArrival=performance.now();
    } else {
      this.events.push(message);
      this.eventArrival=performance.now();
      if(this.events.length>200) this.events.splice(0,this.events.length-200);
    }
    this.revision++;
  }
  batteryAge() {return (this.state.battery_age_s??Infinity)+(performance.now()-this.batteryArrival)/1000;}
  clear() {this.state={...this.state,battery:null,battery_age_s:null};this.samples=[];this.events=[];this.eventArrival=null;this.epoch='';this.gap=true;this.revision++;}
  // Telemetry is the newest received snapshot, even when its R-peak time is backdated.
  latestEvent() {return this.events.at(-1);}
  // Acquisition timestamps can be 5-10 seconds old when a QRS window completes.
  // Freshness follows actual arrival, while plotting retains the original time.
  telemetryFresh(maxAgeMs=15000) {return this.eventArrival!==null && performance.now()-this.eventArrival<maxAgeMs;}
}

export function afScreening(event:EventPacket|undefined) {
  if(!event)return {label:'Unknown',description:'Awaiting AF telemetry'};
  if(event.af_valid===false)return {label:'Insufficient data',description:'AF window not valid yet'};
  const label=event.af==='suspected'?'Suspected':event.af==='raw-positive'?'Raw positive':event.af_valid===true?'No AF flag':'Unknown';
  const description=event.af_valid===true?`Valid AF window - p=${event.af_probability_raw.toFixed(4)}`:'AF validity not transmitted by this firmware';
  return {label,description};
}

export interface Transport {
  open(handler:(message:Message)=>void, status:(value:string)=>void):void;
  close():void;
  request<T>(path:string, method?:string, body?:unknown):Promise<T>;
  export(id:string, format:'csv'|'json'|'results'):Promise<Blob>;
}

export class GatewayTransport implements Transport {
  private socket?:WebSocket;
  private timer?:ReturnType<typeof setTimeout>;
  private stopped=false;
  constructor(readonly base:string) {
    const url=new URL(base);
    if(!['http:','https:'].includes(url.protocol)) throw new Error('Gateway URL must use HTTP or HTTPS');
  }
  open(handler:(message:Message)=>void,status:(value:string)=>void) {
    this.stopped=false;
    const connect=()=>{
      if(this.stopped)return;
      status('connecting');
      const url=new URL(this.base+'/api/v1/ws');url.protocol=url.protocol==='https:'?'wss:':'ws:';
      const socket=this.socket=new WebSocket(url);
      socket.onopen=()=>{status('online');handler({v:1,type:'gap',reason:'WebSocket connected'});};
      socket.onmessage=event=>{
        try {const message=JSON.parse(event.data);if(message.v!==1)throw new Error('Unsupported API version');handler(message);}
        catch {status('invalid API message');}
      };
      socket.onerror=()=>status('gateway unavailable');
      socket.onclose=()=>{status('offline');if(!this.stopped)this.timer=setTimeout(connect,2000);};
    };
    connect();
  }
  close(){this.stopped=true;clearTimeout(this.timer);this.socket?.close();}
  async request<T>(path:string,method='GET',body?:unknown):Promise<T> {
    const uploading=body instanceof File;
    const response=await fetch(this.base+'/api/v1/'+path,{method,
      headers:{'Content-Type':uploading?'text/csv':'application/json'},
      body:uploading?body:body===undefined?undefined:JSON.stringify(body),
      signal:AbortSignal.timeout(uploading?180_000:40_000)});
    if(!response.ok){const error=await response.json().catch(()=>({detail:response.statusText}));throw new Error(typeof error.detail==='string'?error.detail:JSON.stringify(error.detail));}
    return response.json();
  }
  async export(id:string,format:'csv'|'json'|'results') {
    const resource=format==='results'?'results':`export?format=${format}`;
    const response=await fetch(`${this.base}/api/v1/sessions/${encodeURIComponent(id)}/${resource}`);
    if(!response.ok)throw new Error(await response.text());
    return response.blob();
  }
}

export function serverSQIPresentation(quality:ServerSQI|null|undefined,age:number|null|undefined,streaming:boolean) {
  if(!streaming)return {value:'Offline',detail:'Server SQI waits for a live 360 Hz stream'};
  if(!quality)return {value:'Waiting',detail:'Server SQI: collecting 10 seconds of contiguous ECG'};
  if(quality.status==='processing')return {value:'Processing',detail:'Server SQI is assessing the completed window'};
  if(age!=null&&age>25)return {value:'Stale',detail:'No recent server SQI result; check stream continuity'};
  if(quality.status==='ok'&&quality.quality_label)return {value:quality.quality_label==='acceptable'?'Usable':'Unusable',detail:quality.reason||'Orphanidou/Charlton SQI for HR and QRS usability'};
  return {value:'Unavailable',detail:quality.reason||'Server SQI could not evaluate this window'};
}
