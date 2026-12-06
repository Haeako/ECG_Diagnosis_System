"""Sequential, logged DAC playback -> existing BLE gateway capture -> eval."""
from collections import deque
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.request

import serial
from .data import ROOT,bundle,dump,sha,write_csv


def utc():return datetime.now(timezone.utc).isoformat()


def api(base,path,body=None,timeout=20):
    request=urllib.request.Request(base.rstrip('/')+'/api/v1/'+path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=timeout) as response:return json.load(response)


def open_serial(port):
    device=serial.Serial(port=None,baudrate=115200,timeout=.15)
    device.dtr=False;device.rts=False;device.port=port;device.open()
    return device


def reset(device):
    device.dtr=False;device.rts=True;time.sleep(.12);device.rts=False


def identify(port):
    with open_serial(port) as device:
        reset(device);end=time.monotonic()+6;text=''
        while time.monotonic()<end:text+=device.read(4096).decode('utf-8','replace')
    if not re.search(r'Project name:\s+Playback_DAC',text):
        raise RuntimeError(f'{port} did not identify as Playback_DAC. Refusing to flash. Log:\n{text[-4000:]}')
    print(f'{port}: verified Playback_DAC',flush=True)
    return text


def idf_environment():
    env=os.environ.copy()
    # The optional analysis dependency overlay must never shadow IDF's
    # constrained Python packages (notably pyparsing).
    env.pop('PYTHONPATH',None)
    env.pop('PYTHONHOME',None)
    env.update(IDF_PATH='C:/esp/v6.0.1/esp-idf',IDF_TOOLS_PATH='C:/Espressif/tools',
        IDF_PYTHON_ENV_PATH='C:/Espressif/tools/python/v6.0.1/venv',ESP_IDF_VERSION='6.0.1',
        ESP_ROM_ELF_DIR='C:/Espressif/tools/esp-rom-elfs/20241011')
    tools=['C:/Espressif/tools/cmake/4.0.3/bin','C:/Espressif/tools/ninja/1.12.1',
           'C:/Espressif/tools/xtensa-esp-elf/esp-15.2.0_20251204/xtensa-esp-elf/bin']
    env['PATH']=os.pathsep.join(tools+[env['PATH']])
    return env


def command(argv,cwd,log,env=None):
    with Path(log).open('w',encoding='utf-8') as stream:
        stream.write('ARGV: '+json.dumps([str(v) for v in argv])+'\n');stream.flush()
        result=subprocess.run([str(v) for v in argv],cwd=cwd,env=env,stdout=stream,stderr=subprocess.STDOUT)
    if result.returncode:raise RuntimeError(f'Command failed ({result.returncode}); see {log}')


class Runner:
    def __init__(self,args):
        self.args=args
        self.folder=(args.run_dir or ROOT/'captures'/datetime.now(timezone.utc).strftime('suite_%Y%m%dT%H%M%SZ')).resolve()
        self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'run.json'
        if self.path.exists():raise RuntimeError(f'Run already exists: {self.path}. Do not start a second capture; inspect its process first.')
        self.state=dict(schema_version=1,pid=os.getpid(),started_utc=utc(),updated_utc=utc(),status='starting',
            records=args.records,dac_port=args.dac_port,gateway=args.gateway,interval_seconds=args.interval_seconds,runs=[])
        self.save()

    def save(self,**updates):
        self.state.update(updates);self.state['updated_utc']=utc()
        temporary=self.path.with_suffix('.tmp');dump(temporary,self.state);temporary.replace(self.path)

    def run(self):
        active=api(self.args.gateway,'state')
        if active['session_id'] or active['streaming']:raise RuntimeError('Gateway has active acquisition; refusing to replace an existing session')
        if active['connection']!='connected':api(self.args.gateway,'connect',{})
        log=identify(self.args.dac_port);(self.folder/'dac_identity.log').write_text(log,encoding='utf-8')
        for record in self.args.records:
            self.one(record)
        self.aggregate();self.save(status='complete',finished_utc=utc(),phase='complete')
        print(f'SUITE COMPLETE: {self.folder/"report.html"}',flush=True)

    def one(self,record):
        prepared,info=bundle(record);folder=self.folder/str(record);folder.mkdir(exist_ok=True)
        run=dict(record=str(record),status='building',started_utc=utc(),bundle_sha256=sha(prepared/'bundle.json'),
            expected_samples=info['metadata']['samples'],duration_s=info['duration_s'])
        self.state['runs'].append(run);self.save(record=record,phase='build')
        firmware=ROOT/'DAC_firmware';env=idf_environment();idf_python=Path(env['IDF_PYTHON_ENV_PATH'])/'Scripts/python.exe'
        # Do not mutate the active source ecg.bin/ecg.json. Embed this immutable bundle explicitly.
        config=(firmware/'sdkconfig').read_text()
        if re.search(r'^CONFIG_ECG_DAC_MEAN_TEST=y$',config,re.M):
            raise RuntimeError('DAC is configured TEST_MEAN. Select PLAY_ONCE before capture.')
        command([idf_python,Path(env['IDF_PATH'])/'tools/idf.py',f'-DECG_RECORD_DIR={prepared.as_posix()}','build'],firmware,folder/'build.log',env)
        run['firmware_sha256']=sha(firmware/'build/Playback_DAC.bin');self.save(phase='flash')
        with open_serial(self.args.dac_port):pass # Fail before opening a BLE recording if UART is busy.
        command([idf_python,'-m','esptool','--chip','esp32','--port',self.args.dac_port,'-b','460800',
                 '--before','default-reset','--after','no-reset','write-flash','@flash_args'],firmware/'build',folder/'flash.log',env)
        self.save(phase='receiver_preroll')
        start=api(self.args.gateway,'command',{'command':'start'});sid=start['session_id']
        if not sid:raise RuntimeError('No gateway session after START')
        run.update(status='recording',session_id=sid);self.save()
        try:
            base=api(self.args.gateway,'state');baseline=dict(base['counters'])
            # Let the receiver get past its initial 10-second QRS context.
            until=time.monotonic()+12
            while time.monotonic()<until:
                state=api(self.args.gateway,'state')
                if state['session_id']!=sid:raise RuntimeError('Session interrupted during pre-roll')
                time.sleep(.4)
            self.observe(record,info,folder,sid,baseline,run)
            stopped=api(self.args.gateway,'command',{'command':'stop'})
            if stopped['session_id'] is not None:raise RuntimeError('STOP did not close the expected gateway session')
            run['capture_finished_utc']=utc();self.save(phase='export')
            capture=folder/'capture.csv'
            url=self.args.gateway.rstrip('/')+f'/api/v1/sessions/{sid}/export?format=csv'
            temporary=capture.with_suffix('.part')
            with urllib.request.urlopen(url,timeout=180) as source,temporary.open('wb') as target:
                shutil.copyfileobj(source,target,1024*1024)
            temporary.replace(capture);run['capture_sha256']=sha(capture)
            dump(folder/'record_bundle.json',info);self.save(phase='evaluate')
            command([sys.executable,ROOT/'eval.py','evaluate',capture,'--record',str(record),'--out',folder/'evaluation'],
                    ROOT.parent,folder/'evaluation.log')
            run.update(status='complete',finished_utc=utc(),summary=json.loads((folder/'evaluation/summary.json').read_text()))
            self.save();self.aggregate()
        except BaseException:
            run['status']='failed';self.save()
            try:
                state=api(self.args.gateway,'state')
                if state['session_id']==sid:api(self.args.gateway,'command',{'command':'stop'})
            except Exception:pass
            raise

    def observe(self,record,info,folder,sid,baseline,run):
        lines=deque(maxlen=12);buffer='';identity=False;complete_at=None;begin=time.monotonic()
        next_state=begin;next_summary=begin;last_wave=begin;last_samples=baseline.get('samples',0);last_state=None
        mode_count=0
        with open_serial(self.args.dac_port) as device,(folder/'serial.log').open('w',encoding='utf-8') as serial_log,(folder/'checks.jsonl').open('w',encoding='utf-8') as checks:
            device.reset_input_buffer();reset(device);self.save(phase='playback',serial_verified=False)
            while True:
                chunk=device.read(4096).decode('utf-8','replace')
                if chunk:
                    serial_log.write(chunk);serial_log.flush();buffer+=chunk
                    while '\n' in buffer:
                        line,buffer=buffer.split('\n',1);line=re.sub(r'\x1b\[[0-9;]*m','',line).strip()
                        if not line:continue
                        lines.append(line)
                        if 'MODE=TEST_MEAN' in line:raise RuntimeError('DAC entered TEST_MEAN instead of PLAY_ONCE')
                        if 'MODE=PLAY_ONCE' in line:
                            mode_count+=1
                            if mode_count>1:raise RuntimeError('DAC rebooted/restarted playback during capture')
                        match=re.search(r'RECORD=(\d+) SAMPLES=(\d+) BIN_SHA256=([a-f0-9]{64})',line)
                        if match:
                            if (match[1]!=str(record) or int(match[2])!=info['metadata']['samples'] or match[3]!=info['files_sha256']['ecg.bin']):
                                raise RuntimeError('Serial record identity/hash differs from prepared data')
                            identity=True;run['serial_verified']=True
                        if 'Playback aborted' in line or 'Guru Meditation' in line or 'panic' in line.lower():
                            raise RuntimeError('DAC playback failed: '+line)
                        if ('complete; max callback lateness=' in line
                                and 'holding midpoint until reset' in line):
                            if not identity:raise RuntimeError('Playback ended without verified identity')
                            complete_at=time.monotonic();run['dac_completion_line']=line;run['dac_complete_utc']=utc()
                now=time.monotonic()
                if now>=next_state:
                    state=api(self.args.gateway,'state');last_state=state;next_state=now+5
                    if state['session_id']!=sid:raise RuntimeError('Gateway session changed/stopped; capture is not complete')
                    if state['connection']!='connected':raise RuntimeError('BLE disconnected during capture')
                    counters=state['counters'];count=counters.get('samples',0)
                    if count>last_samples:last_wave=now;last_samples=count
                    if now-last_wave>20:raise RuntimeError('No new BLE waveform for >20 seconds')
                    if counters.get('missing_samples',0)>baseline.get('missing_samples',0):raise RuntimeError('Missing BLE samples during capture')
                    if counters.get('invalid_packets',0)>baseline.get('invalid_packets',0):raise RuntimeError('Invalid BLE payload during capture')
                    self.save(elapsed_playback_s=round(now-begin,1),sample_count=count-baseline.get('samples',0),serial_verified=identity,
                              last_serial_lines=list(lines),dac_completed=complete_at is not None)
                if now>=next_summary:
                    item=dict(utc=utc(),record=record,elapsed_s=round(now-begin,1),serial_identity_verified=identity,
                              serial_tail=list(lines),gateway=last_state)
                    checks.write(json.dumps(item)+'\n');checks.flush()
                    print(f'CHECK {record} elapsed={item["elapsed_s"]}s verified={identity} samples={self.state.get("sample_count",0)} complete={complete_at is not None}',flush=True)
                    next_summary=now+self.args.interval_seconds
                if not identity and now-begin>30:raise RuntimeError('No verified DAC identity within 30 seconds')
                if complete_at is not None and now-complete_at>=15:break
                if now-begin>info['duration_s']+90:raise RuntimeError('DAC did not report completion by expected deadline')
        run['serial_checks_complete']=True

    def aggregate(self):
        completed=[r for r in self.state['runs'] if r['status']=='complete'];summaries=[r['summary'] for r in completed]
        if not completed:return
        write_csv(self.folder/'summary.csv',summaries)
        metrics=[json.loads((self.folder/r['record']/'evaluation/metrics.json').read_text()) for r in completed]
        af={k:sum(m['af_server'][k] for m in metrics if m['af_server']) for k in ['tp','fn','fp','tn']}
        rr={k:sum(m['device_peaks']['rr'][k] for m in metrics) for k in ['tp','fn','fp']}
        def score(c):
            tp,fn,fp=c['tp'],c['fn'],c['fp']
            return dict(**c,f1=2*tp/(2*tp+fn+fp) if 2*tp+fn+fp else None,recall=tp/(tp+fn) if tp+fn else None)
        pooled=dict(af=score(af),rr=score(rr),records_complete=len(completed),records_expected=len(self.args.records),
            rmse_mv=(sum(m['primary_rmse_mv']**2*m['clock']['evaluated_samples'] for m in metrics)/sum(m['clock']['evaluated_samples'] for m in metrics))**.5,
            rmse_note='Sample-weighted RMS of per-record shape RMSE; gain/offset fitted separately per recording')
        dump(self.folder/'pooled_metrics.json',pooled)
        from .report import percent
        table=''.join(f'<tr><td>{r["record"]}</td><td>{r["rmse_mv"]:.4f}</td><td>{percent(r["af_f1"])}</td><td>{percent(r["af_recall"])}</td><td>{percent(r["rr_f1"])}</td><td><a href="{r["record"]}/evaluation/report.html">Report + SVG</a></td></tr>' for r in summaries)
        (self.folder/'report.html').write_text(f'''<!doctype html><meta charset="utf-8"><title>T11 suite</title><style>body{{font:16px/1.5 system-ui;max-width:1100px;margin:40px auto}}td,th{{padding:12px;border-bottom:1px solid #ddd;text-align:left}}</style><h1>T11 suite</h1><p>{len(completed)}/{len(self.args.records)} records completed. AF metrics: frozen server model; RR metrics: device BLE peaks.</p><table><tr><th>Record</th><th>RMSE (mV)</th><th>F1 AFib</th><th>Recall AFib</th><th>F1 RR</th><th>Details</th></tr>{table}</table><p>Pooled F1 AFib {percent(pooled['af']['f1'])}, recall {percent(pooled['af']['recall'])}; F1 RR {percent(pooled['rr']['f1'])}; weighted shape RMSE {pooled['rmse_mv']:.4f} mV.</p><p>N/A means no positive denominator, not perfect detection. RMSE uses fitted gain/offset plus offline clock alignment. See each report for missing warmup/end coverage and validity.</p><p><a href="summary.csv">CSV</a> · <a href="pooled_metrics.json">Pooled counts</a> · <a href="run.json">Capture manifest</a></p>''',encoding='utf-8')


def capture_suite(args):
    if not 120<=args.interval_seconds<=300:raise ValueError('Serial summary interval must be 120–300 seconds')
    if args.identify_only:identify(args.dac_port);return
    runner=Runner(args)
    try:runner.run()
    except BaseException as exc:
        runner.save(status='failed',phase='failed',error=repr(exc),finished_utc=utc())
        raise
