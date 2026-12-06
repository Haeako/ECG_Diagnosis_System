"""T10: record normal BLE for 24 hours, then STOP and summarize."""
import argparse
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent


def api(base, path='state', body=None):
    request = Request(base.rstrip('/') + '/api/v1/' + path,
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def utc():
    return datetime.now(timezone.utc).isoformat()


def run(url, hours=24, output=ROOT/'result'):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    state = api(url)
    if state.get('session_id'):
        raise RuntimeError('Stop the existing recording before starting T10.')
    if state['connection'] != 'connected':
        api(url, 'connect', {})
    start = api(url, 'command', {'command': 'start'})
    session = start['session_id']
    began = time.monotonic()
    started = utc()
    duration = hours * 3600
    initial = start['counters']
    marks = []
    first_battery = last_battery = None
    targets = [h*3600 for h in (1, 8, 23) if h*3600 < duration]

    def snapshot(state):
        elapsed = time.monotonic() - began
        count = state['counters'].get('samples', 0) - initial.get('samples', 0)
        return dict(elapsed_s=elapsed, utc=utc(), samples=count,
                    sample_clock_difference_s=count/360-elapsed,
                    effective_fs_hz=count/elapsed if elapsed else None)

    fields = ['received_utc', 'elapsed_s', 'battery_percent', 'battery_mv', 'battery_low']
    with (output/'battery.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        marks.append(snapshot(start))
        last_stamp = None
        try:
            while time.monotonic() - began < duration:
                state = api(url)
                battery = state.get('battery') or {}
                stamp = battery.get('received_utc')
                if battery.get('valid') and state.get('battery_age_s', 999) < 15 and stamp != last_stamp:
                    row = dict(received_utc=stamp, elapsed_s=time.monotonic()-began,
                               battery_percent=battery['percent'], battery_mv=battery['millivolts'],
                               battery_low=battery['low'])
                    writer.writerow(row)
                    stream.flush()
                    first_battery = first_battery or row
                    last_battery = row
                    last_stamp = stamp
                if targets and time.monotonic()-began >= targets[0]:
                    targets.pop(0)
                    marks.append(snapshot(state))
                    (output/'checkpoints.json').write_text(json.dumps(marks, indent=2))
                    print(json.dumps(marks[-1]), flush=True)
                time.sleep(min(10, max(0, duration-(time.monotonic()-began))))
        finally:
            # Never stop a different session opened manually during this test.
            state = api(url)
            stop_requested_s = time.monotonic()-began
            battery = state.get('battery') or {}
            if battery.get('valid') and state.get('battery_age_s', 999) < 15:
                last_battery = dict(received_utc=battery.get('received_utc'),
                                    elapsed_s=stop_requested_s,
                                    battery_percent=battery['percent'],
                                    battery_mv=battery['millivolts'], battery_low=battery['low'])
                first_battery = first_battery or last_battery
                writer.writerow(last_battery)
                stream.flush()
            stop_sent = state.get('session_id') == session
            if stop_sent:
                api(url, 'command', {'command': 'stop'})
            marks.append(snapshot(state))
            elapsed = time.monotonic()-began
            counters = {k: v-initial.get(k, 0) for k,v in state['counters'].items()}
            summary = dict(session_id=session, started_utc=started, ended_utc=utc(),
                           requested_s=duration, stop_requested_s=stop_requested_s, elapsed_s=elapsed,
                           full_24h=duration>=86400 and stop_requested_s>=86400,
                           stop_sent=stop_sent, battery_before=first_battery, battery_after=last_battery,
                           battery_drop_percent=(first_battery['battery_percent']-last_battery['battery_percent'])
                           if first_battery and last_battery else None,
                           counters=counters, checkpoints=marks,
                           note='Gateway SQLite stores raw BLE. Sample timing includes BLE buffering; not a direct MCU clock measurement. STOP has no device acknowledgement.')
            (output/'summary.json').write_text(json.dumps(summary, indent=2))
            (output/'checkpoints.json').write_text(json.dumps(marks, indent=2))
            with (output/'summary.csv').open('w', newline='', encoding='utf-8') as report:
                w = csv.writer(report)
                w.writerow(['metric', 'value'])
                for k,v in summary.items():
                    w.writerow([k, json.dumps(v) if isinstance(v,(dict,list)) else v])
            print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--hours', type=float, default=24)
    parser.add_argument('--output', type=Path, default=ROOT/'result')
    args = parser.parse_args()
    run(args.url, args.hours, args.output)
