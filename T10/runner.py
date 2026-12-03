"""Laptop stopwatch; production gateway owns BLE and database persistence."""
import argparse
import ctypes
import json
import math
import re
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def fnv(data,h=2166136261):
    for b in data:h=((h^b)*16777619)&0xffffffff
    return h

def marker_metrics(z,m):
    dt=m['mark_reference_us']/1e6
    if dt<=0:raise ValueError('Nonpositive reference interval')
    ds=(m['mark_acquired']-z['mark_acquired'])/360
    drift=(m['mark_device_us']-z['mark_device_us'])/1e6-dt
    uncertainty=z['rtt_s']+m['rtt_s']+1/360
    return dict(marker=m['marker'],reference_s=dt,device_clock_error_s=drift,
                reconstructed_sample_clock_error_s=ds-dt,uncertainty_bound_s=uncertainty,
                effective_fs_hz=(m['mark_acquired']-z['mark_acquired'])/dt,
                fs_error_ppm=(ds/dt-1)*1e6,
                pass_30s=max(abs(drift),abs(ds-dt))+uncertainty<=30,
                acquired=m['mark_acquired'])

class Parser:
    def __init__(self):self.buffer=bytearray();self.bad=0;self.faults=[];self.diagnostic_errors=[]
    def feed(self,chunk):
        self.buffer.extend(chunk);rows=[]
        while b'\n' in self.buffer:
            line,_,rest=self.buffer.partition(b'\n');self.buffer=bytearray(rest)
            if any(x in line for x in (b'ASSERT_PARAM',b'Guru Meditation',b'rst:',b'Brownout')):self.faults.append(line.decode(errors='replace'))
            plain=re.sub(r'\x1b\[[0-9;]*m','',line.decode(errors='replace'))
            if re.match(r'^E\s+\(\s*\d+\)',plain):self.diagnostic_errors.append(plain)
            if plain.startswith(('T10_READY,','T10_STOPPED,','T10_STOP_FAILED','T10_ARM_FAILED')):
                fields=plain.strip().split(',')
                try:
                    if fields[0]=='T10_READY' and len(fields)==2:
                        rows.append(dict(kind='ready',run_token=fields[1]))
                    elif fields[0]=='T10_STOPPED' and len(fields)==5:
                        rows.append(dict(kind='stop',run_token=fields[1],boot_id=int(fields[2]),
                                         audit_errors=int(fields[3]),sd_write_errors=int(fields[4])))
                    elif fields==['T10_STOP_FAILED'] or fields==['T10_ARM_FAILED']:
                        rows.append(dict(kind='stop_failed'))
                    else:raise ValueError('Malformed CSV acknowledgement')
                except ValueError:self.bad+=1
                continue
            start=line.rfind(b'T10,')
            if start<0:continue
            try:
                data,h=line[start+4:].strip().rsplit(b',FNV=',1)
                if len(h)!=8 or fnv(data)!=int(h,16):raise ValueError('CRC')
                row=json.loads(data);rows.append(row)
            except (ValueError,TypeError):self.bad+=1
        if len(self.buffer)>65536:self.buffer.clear();self.bad+=1
        return rows


def http(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(base.rstrip('/') + path, data=data,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def run(a):
    import serial
    state = http(a.server_url, '/api/v1/state')
    if state.get('source') != 'ble':
        raise RuntimeError('Use the real BLE server, not demo mode')
    if state.get('session_id'):
        raise RuntimeError('Server already has a recording; refusing to take over')
    if state.get('connection') != 'connected':
        state = http(a.server_url, '/api/v1/connect', {'name': a.name})
    if state.get('connection') != 'connected':
        raise RuntimeError('Normal server could not connect to device')
    out = ROOT / 'result' / datetime.now().strftime('%Y%m%d_%H%M%S')
    out.mkdir(parents=True, exist_ok=False)
    run_token=uuid.uuid4().hex
    (out / 'protocol.json').write_text(json.dumps(dict(vars(a),run_token=run_token), indent=2), encoding='utf-8')
    uart = serial.Serial(port=None, baudrate=115200, timeout=.25)
    uart.dtr = False
    uart.rts = False
    uart.port = a.port
    uart.open()
    parser = Parser()
    rows = []
    sent = []
    session = None
    origin = None
    stop_sent = None
    final = None
    stream = (out / 'uart.log').open('wb')
    def receive(chunk):
        nonlocal final
        if not chunk:
            return
        stream.write(chunk)
        stream.flush()
        print(chunk.decode('utf-8', errors='replace'), end='', flush=True)
        for row in parser.feed(chunk):
            rows.append(row)
            if row.get('kind') == 'stop_failed':
                raise RuntimeError('Device could not stop/drain')
            if row.get('kind') == 'stop':
                if row.get('run_token') != run_token:
                    raise RuntimeError('Device acknowledgement does not match this run; flash the current T10 firmware')
                final = row
    def monitor():
        waiting = uart.in_waiting
        if waiting:
            receive(uart.read(min(waiting, 4096)))
    def wait_until(deadline):
        while True:
            remaining = deadline - time.perf_counter_ns() / 1e9
            if remaining <= 0:
                return
            monitor()
            if final is not None and stop_sent is None:
                raise RuntimeError('Device stopped before the laptop timed interval ended')
            time.sleep(min(remaining, .1))
    def send(command):
        before = time.perf_counter_ns()
        uart.write((command + '\n').encode())
        uart.flush()
        return before
    try:
        print('Serial monitor:', a.port, '(115200 baud)', flush=True)
        print('UART log:', out / 'uart.log', flush=True)
        if hasattr(ctypes, 'windll'):
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)
        send('ARM '+run_token)
        ready_deadline=time.monotonic()+10
        while time.monotonic()<ready_deadline:
            receive(uart.read(4096))
            if any(row.get('kind')=='ready' and row.get('run_token')==run_token for row in rows):break
        else:raise TimeoutError('No T10_READY acknowledgement; flash the current T10 firmware')
        started = http(a.server_url, '/api/v1/command', {'command': 'start'})
        session = started.get('session_id')
        if not session:
            raise RuntimeError('Normal server did not create a session')
        # Give the production START time to finish before the baseline.
        wait_until(time.perf_counter_ns() / 1e9 + a.start_settle)
        origin = time.perf_counter_ns()
        send('MARK 0 0')
        sent.append(dict(marker=0, reference_us=0, pc_send_ns=origin))
        marks = [float(x) for x in a.marks.split(',')]
        for marker, target in enumerate(marks + [a.duration], 1):
            wait_until(origin / 1e9 + target)
            before = time.perf_counter_ns()
            elapsed_us = round((before - origin) / 1000)
            if marker <= 3:
                send(f'MARK {marker} {elapsed_us}')
                sent.append(dict(marker=marker, reference_us=elapsed_us, pc_send_ns=before))
            else:
                stop_sent = send('STOP')
        # Only a short stop acknowledgement arrives over UART. Evidence stays on SD.
        deadline = time.monotonic() + a.finish_timeout
        while time.monotonic() < deadline:
            receive(uart.read(4096))
            if final is not None:
                break
        if final is None:
            raise TimeoutError('No stop acknowledgement; inspect SD before retrying')
        # The gateway stays in recording state until the MCU has flushed BLE.
        # Wait for its ingress to settle, only after the measured interval.
        previous = None
        stable = 0
        for _ in range(30):
            state = http(a.server_url, '/api/v1/state')
            if state.get('session_id') != session:
                raise RuntimeError('Normal server session changed during the test')
            counters = state.get('counters', {})
            if counters == previous:
                stable += 1
            else:
                stable = 0
            previous = counters.copy()
            if stable >= 3:
                break
            wait_until(time.perf_counter_ns() / 1e9 + 1)
        else:
            raise RuntimeError('Server ingress did not settle after device STOP')
        server_final = state
        http(a.server_url, '/api/v1/command', {'command': 'stop'})
        summary = dict(mode='sd_card_database', session_id=session, run_token=run_token, stop_ack=final,
                       pc_reference_s=(stop_sent-origin)/1e9, targets=marks,
                       duration_requested_s=a.duration, pc_marks=sent,
                       server_initial=started, server_final=server_final,
                       audit_errors=[r for r in rows if r.get('kind') == 'audit_error'],
                       uart_bad_frames=parser.bad, uart_faults=parser.faults,
                       diagnostic_errors=parser.diagnostic_errors,
                       database=str(Path(a.database).resolve()),
                       result='SD_DATABASE_PENDING')
        if (parser.diagnostic_errors or parser.bad or parser.faults or summary['audit_errors'] or
            any(final.get(k,0) for k in ('raw_drops','adc_errors','window_misses','timer_skips',
                'sd_drops','ble_drops','release_overruns','sd_write_errors','audit_errors',
                'ble_failures','ble_not_ready'))):
            summary['result']='DEVICE_ERRORS'
        (out / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        print('Session ended:', session)
        print('Run status:', summary['result'])
        print('Results:', out)
        print('Next: verify_sd.py --run "' + str(out) + '" --card E:/')
    except BaseException as error:
        (out / 'failure.json').write_text(json.dumps(dict(error=repr(error), session_id=session,
            pc_marks=sent, final=final, received_audit=rows,run_token=run_token), indent=2), encoding='utf-8')
        # Do not close the normal server session before the device drain.
        # Interrupted/failed runs remain incomplete for manual SD inspection.
        if session and final is None:
            try:
                send('STOP')
            except Exception:
                pass
        raise
    finally:
        stream.close()
        uart.close()
        if hasattr(ctypes, 'windll'):
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port', default='COM18')
    p.add_argument('--server-url', default='http://127.0.0.1:8765')
    p.add_argument('--name', default='ECG-Monitor')
    p.add_argument('--database', default=str(ROOT.parent / '.cache/deploy_split/server/server_size/runtime/ecg-live.sqlite3'))
    p.add_argument('--duration', type=float, default=86400)
    p.add_argument('--marks', default='3600,28800,82800')
    p.add_argument('--start-settle', type=float, default=3)
    p.add_argument('--finish-timeout', type=float, default=600)
    a = p.parse_args()
    targets = [float(x) for x in a.marks.split(',')]
    if (not math.isfinite(a.duration) or len(targets) != 3 or
        not all(math.isfinite(x) for x in targets) or targets != sorted(set(targets)) or
        targets[0] <= 0 or targets[-1] >= a.duration or
        not math.isfinite(a.start_settle) or a.start_settle < 0 or
        not math.isfinite(a.finish_timeout) or a.finish_timeout <= 0):
        p.error('Require positive duration, three increasing markers before end, valid timeouts')
    run(a)
