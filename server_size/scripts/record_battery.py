"""Record real ECG-Monitor battery telemetry through the running gateway."""
import argparse
import csv
import json
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

FIELDS = ['received_utc', 'epoch', 'timestamp_ms', 'battery_percent', 'battery_mv', 'battery_low']


def battery_row(state):
    battery = state.get('battery') or {}
    age = state.get('battery_age_s')
    if (state.get('source') != 'ble' or state.get('connection') != 'connected'
            or age is None or not 0 <= age < 15 or not battery.get('valid')):
        return None
    percent, mv = battery.get('percent'), battery.get('millivolts')
    if percent is None or mv is None or not 0 <= percent <= 100 or not 2800 <= mv <= 4350:
        return None
    return dict(zip(FIELDS, [battery['received_utc'], battery['epoch'], battery['t'],
                             percent, mv, battery['low']]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / 'runtime/battery.csv')
    parser.add_argument('--interval', type=float, default=1, help='Polling interval in seconds')
    parser.add_argument('--duration', type=float, default=0, help='Seconds; 0 records until Ctrl+C')
    args = parser.parse_args()
    if args.interval <= 0 or args.duration < 0:
        parser.error('interval must be positive and duration must be nonnegative')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists() and args.output.stat().st_size:
        with args.output.open(encoding='utf-8-sig', newline='') as existing:
            if next(csv.reader(existing), None) != FIELDS:
                parser.error('Existing CSV has a different header; choose another --output')
    new_file = not args.output.exists() or args.output.stat().st_size == 0
    started, last_key, last_notice = time.monotonic(), None, None
    print(f'Recording board battery to {args.output}. Ctrl+C to stop.', flush=True)
    try:
        with args.output.open('a', encoding='utf-8', newline='') as output:
            writer = csv.DictWriter(output, fieldnames=FIELDS)
            if new_file:
                writer.writeheader()
                output.flush()
            while args.duration == 0 or time.monotonic() - started < args.duration:
                try:
                    with urlopen(args.url.rstrip('/') + '/api/v1/state', timeout=5) as response:
                        row = battery_row(json.load(response))
                    if row is None:
                        notice = 'Waiting for fresh, valid real BLE battery telemetry. Connect ECG-Monitor in the web UI.'
                    else:
                        key = (row['epoch'], row['received_utc'], row['timestamp_ms'])
                        if key != last_key:
                            writer.writerow(row)
                            output.flush()
                            last_key = key
                            print(f"{row['received_utc']}  {row['battery_percent']}%  {row['battery_mv']} mV", flush=True)
                        notice = None
                except (URLError, TimeoutError, OSError, ValueError) as error:
                    notice = f'Gateway unavailable: {error}'
                if notice and notice != last_notice:
                    print(notice, flush=True)
                last_notice = notice
                delay = args.interval
                if args.duration:
                    delay = min(delay, max(0, args.duration - (time.monotonic() - started)))
                time.sleep(delay)
    except KeyboardInterrupt:
        print('\nStopped; CSV saved.')


if __name__ == '__main__':
    main()
