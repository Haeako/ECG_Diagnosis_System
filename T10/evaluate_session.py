"""Post-session physical SD and read-only production SQLite evaluation."""
from contextlib import closing
import csv
import hashlib
import json
import math
import sqlite3
from pathlib import Path


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line]


def readonly(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)


def load_card_evidence(summary, card):
    """Discover only the journal bound to the laptop run token, then read CSV."""
    token = summary['run_token']
    candidates = []
    for path in card.glob('J*.CSV'):
        if not path.resolve().is_relative_to(card):
            continue
        with path.open(encoding='utf-8') as stream:
            header = stream.readline(256).strip().split(',')
        if len(header) == 6 and header[:3] == ['SESSION', '2', token]:
            candidates.append((path, header))
    if len(candidates) != 1:
        raise ValueError(f'Expected one SD journal for run {token}; found {len(candidates)}')
    path, header = candidates[0]
    boot = int(header[3]); session = header[4]
    if len(session) != 4 or any(c not in '0123456789ABCDEF' for c in session):
        raise ValueError('Invalid SD session identifier')
    rows = list(csv.reader(path.read_text(encoding='utf-8').splitlines()))
    with path.open('rb') as stream:
        stream.seek(-1, 2)
        if stream.read(1) != b'\n':
            raise ValueError('Truncated SD journal')
    marks = []
    counters = []
    ends = []
    for row in rows[1:]:
        if row and row[0] == 'MARK' and len(row) == 5:
            marker,reference,when,acquired = map(int,row[1:])
            marks.append(dict(kind='mark',boot_id=boot,marker=marker,mark_reference_us=reference,
                              mark_device_us=when,mark_acquired=acquired))
        elif row and row[0] == 'COUNTERS' and len(row) == 10:
            counters.append(list(map(int,row[1:])))
        elif row and row[0] == 'END' and len(row) == 7:
            ends.append(list(map(int,row[1:])))
        else:
            raise ValueError('Malformed or unexpected SD journal row')
    if len(counters) != 1 or len(ends) != 1 or rows[-1][0] != 'END' or rows[-2][0] != 'COUNTERS':
        raise ValueError('SD journal has no unique final COUNTERS/END records')
    end_keys = ['stop_device_us','acquired','processed','mark_mask','audit_errors','sd_write_errors']
    counter_keys = ['raw_drops','adc_errors','window_misses','timer_skips','sd_drops','ble_drops',
                    'release_overruns','ble_failures','ble_not_ready']
    device = dict(kind='stop',boot_id=boot,recording=False,sd_session=session,
                  sd_mark_path='/sdcard/'+path.name,mixed_fallback=bool(int(header[5])),
                  **dict(zip(end_keys,ends[0])),**dict(zip(counter_keys,counters[0])))
    ack = summary['stop_ack']
    if ack['run_token'] != token or ack['boot_id'] != boot:
        raise ValueError('SD journal does not match the completed laptop run')
    problems = []
    if ack.get('audit_errors') or ack.get('sd_write_errors'):
        problems.append('Device reported errors while closing the SD journal')
    manifest = [dict(boot_id=boot,path='/sdcard/'+item.name,bytes=item.stat().st_size)
                for item in sorted(card.glob('D'+session+'*.CSV')) if item.is_file()]
    event = card/('E'+session+'.CSV')
    if event.is_file():
        manifest.append(dict(boot_id=boot,path='/sdcard/'+event.name,bytes=event.stat().st_size))
    return device, marks, manifest, problems


def evaluate(run, card, database=None):
    run, card = Path(run), Path(card).resolve()
    summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
    card_csv = summary.get('mode') == 'sd_card_database'
    if card_csv:
        device, marks, manifest, errors = load_card_evidence(summary, card)
        for name, values in [('markers',marks),('sd_manifest',manifest)]:
            (run/(name+'.jsonl')).write_text(''.join(json.dumps(v)+'\n' for v in values),encoding='utf-8')
        (run/'device_from_sd.json').write_text(json.dumps(device,indent=2),encoding='utf-8')
    else:
        device = summary['device']
        errors = []
        manifest = read_jsonl(run / 'sd_manifest.jsonl')
        marks = read_jsonl(run / 'markers.jsonl')
    if summary.get('mode') not in ('sd_database','sd_card_database'):
        raise ValueError('Not an SD/database run')
    if summary.get('audit_errors') or summary.get('uart_bad_frames') or summary.get('uart_faults') or summary.get('diagnostic_errors'):
        errors.append('Final UART audit contains errors')
    for key in ('raw_drops', 'adc_errors', 'window_misses', 'timer_skips', 'sd_drops',
                'ble_drops', 'release_overruns', 'sd_write_errors', 'audit_errors',
                'ble_failures', 'ble_not_ready'):
        if device.get(key, 0):
            errors.append(f'Device {key}={device[key]}')
    if device.get('mixed_fallback') or not device.get('sd_session'):
        errors.append('Production session files unavailable or mixed fallback used')
    if device['acquired'] != device['processed']:
        errors.append('Acquired/processed counts differ')
    if device.get('mark_mask') != 15:
        errors.append('Missing device checkpoints')
    by_id = {m['marker']: m for m in marks}
    pc = {m['marker']: m for m in summary['pc_marks']}
    timing = []
    if len(marks) != 4 or set(by_id) != {0, 1, 2, 3} or set(pc) != set(by_id):
        errors.append('Need exactly four laptop/device checkpoints')
    elif any(m.get('boot_id') != device['boot_id'] for m in marks):
        errors.append('Device reboot/session mismatch')
    else:
        baseline = by_id[0]
        for i in range(4):
            if by_id[i]['mark_reference_us'] != pc[i]['reference_us']:
                errors.append('Laptop/SD reference mismatch at marker ' + str(i))
        for i in range(1, 4):
            m = by_id[i]
            reference = (m['mark_reference_us'] - baseline['mark_reference_us']) / 1e6
            elapsed = (m['mark_device_us'] - baseline['mark_device_us']) / 1e6
            samples = m['mark_acquired'] - baseline['mark_acquired']
            if reference <= 0 or elapsed <= 0 or samples <= 0:
                errors.append('Nonmonotonic checkpoint ' + str(i))
                continue
            row = dict(marker=i, reference_s=reference, device_clock_error_s=elapsed-reference,
                       sample_clock_error_s=samples/360-reference,
                       effective_fs_hz=samples/reference, fs_error_ppm=(samples/360/reference-1)*1e6)
            row['pass_30s'] = max(abs(row['device_clock_error_s']), abs(row['sample_clock_error_s'])) <= 30
            timing.append(row)
            if not row['pass_30s']:
                errors.append('Timing threshold exceeded at marker ' + str(i))
    if not card_csv:
        journal_path = card / Path(device['sd_mark_path']).name
        try:
            saved_marks = []
            saved_end = []
            session_rows = []
            for line in journal_path.read_text(encoding='utf-8').splitlines():
                if line.startswith('MARK,'):
                    saved_marks.append(tuple(map(int, line.split(',')[1:])))
                elif line.startswith('END,'):
                    saved_end.append(json.loads(line[4:]))
                elif line.startswith('SESSION,'):
                    session_rows.append(line.split(','))
            expected_marks = [(m['marker'], m['mark_reference_us'], m['mark_device_us'], m['mark_acquired']) for m in marks]
            if saved_marks != expected_marks or saved_end != [device]:
                errors.append('Physical SD audit does not match final device audit')
            if session_rows != [['SESSION', str(device['boot_id']), device['sd_session'], '0']]:
                errors.append('Physical SD session identity mismatch')
        except (OSError, ValueError, KeyError):
            errors.append('Missing/malformed physical SD audit')
    files = []
    waveform_paths = []
    seen = set()
    for item in manifest:
        name = Path(item['path']).name
        path = (card / name).resolve()
        if not path.is_relative_to(card) or name in seen:
            errors.append('Unsafe/duplicate SD manifest name ' + name)
            continue
        seen.add(name)
        if item.get('boot_id') != device['boot_id'] or name[1:5] != device['sd_session']:
            errors.append('Manifest session mismatch ' + name)
            continue
        if not path.is_file():
            errors.append('Missing ' + name)
            continue
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b''):
                digest.update(chunk)
            if stream.tell():
                stream.seek(-1, 2)
                if stream.read(1) != b'\n':
                    errors.append('Incomplete final CSV row ' + name)
        size = path.stat().st_size
        if size != item['bytes']:
            errors.append('Size mismatch ' + name)
        files.append(dict(file=name, bytes=size, sha256=digest.hexdigest()))
        if name.startswith('D'):
            waveform_paths.append(path)
    if not waveform_paths:
        errors.append('No production SD waveform files')
    elif [int(p.stem[5:], 16) for p in sorted(waveform_paths)] != list(range(len(waveform_paths))):
        errors.append('Missing SD waveform segment')
    if 'E' + device['sd_session'] + '.CSV' not in seen:
        errors.append('Missing production event journal')

    def sd_samples():
        previous = None
        for path in sorted(waveform_paths):
            with path.open(encoding='utf-8', newline='') as stream:
                for row in csv.DictReader(stream):
                    stamp = int(row['timestamp_ms'])
                    if previous is not None and stamp <= previous:
                        raise ValueError('SD sample timestamp not increasing')
                    previous = stamp
                    yield stamp, int(row['notch_49_51hz'])

    database = Path(database or summary['database']).resolve()
    sd_count = db_count = mismatches = gaps = 0
    epoch = None
    session_row = None
    with closing(readonly(database)) as db:
        db.row_factory = sqlite3.Row
        record = db.execute('SELECT * FROM live_sessions WHERE id=?', (summary['session_id'],)).fetchone()
        if record is None:
            raise ValueError('Session not found in production database')
        session_row = dict(record)
        if record['source'] != 'ble' or record['status'] != 'complete' or not record['ended_utc']:
            errors.append('Production database session is not a complete real BLE session')
        sd = iter(sd_samples())
        for record in db.execute('SELECT payload FROM live_packets WHERE session_id=? ORDER BY id', (summary['session_id'],)):
            packet = json.loads(record[0])
            if packet.get('source') != 'ble':
                errors.append('Non-BLE packet in production session')
                break
            if packet.get('type') != 'waveform':
                continue
            if packet.get('timestamp_kind') != 'scheduled_sample_grid_us':
                errors.append('Need full-rate timed waveform packets')
                break
            index = packet['sample_index']
            if index != db_count:
                gaps += abs(index-db_count) or 1
            for offset, sample in enumerate(packet['samples']):
                ordinal = index+offset+1
                inferred = sample['scheduled_us'] - ordinal*1000000//360
                if epoch is None:
                    epoch = inferred
                elif inferred != epoch:
                    errors.append('Database scheduled sample clock changed')
                    break
                try:
                    _, value = next(sd)
                    sd_count += 1
                    if value != sample['v']:
                        mismatches += 1
                except StopIteration:
                    mismatches += 1
                db_count += 1
        for _ in sd:
            sd_count += 1
    if gaps:
        errors.append(f'Database sample index gaps/duplicates: {gaps}')
    if mismatches:
        errors.append(f'SD/database waveform value mismatches: {mismatches}')
    if not (sd_count == db_count == device['processed'] and db_count > 0):
        errors.append('SD/database/device sample counts differ')
    initial = summary['server_initial'].get('counters', {})
    final = summary['server_final'].get('counters', {})
    for key in ('invalid_packets', 'ingress_drops', 'missing_samples', 'missing_packets', 'reconnects'):
        if final.get(key, 0) != initial.get(key, 0):
            errors.append('Normal server ' + key + ' changed')
    inference_count = None
    inference_db = database.with_name('inference.sqlite3')
    if inference_db.exists():
        with closing(readonly(inference_db)) as db:
            inference_count = db.execute('SELECT COUNT(*) FROM inference_results WHERE session_id=?', (summary['session_id'],)).fetchone()[0]
    full = (summary['duration_requested_s'] >= 86400 and summary['pc_reference_s'] >= 86400
            and summary['targets'] == [3600, 28800, 82800])
    result = dict(mode=summary['mode'], status='FAIL' if errors else ('PASS' if full else 'SHORT_VALIDATION'),
                  full_24h=full, t10_pass=not errors and full, errors=errors, timing=timing,
                  laptop_elapsed_s=summary['pc_reference_s'], session_id=summary['session_id'],
                  sd_samples=sd_count, database_samples=db_count, waveform_mismatches=mismatches,
                  database_session=session_row, inference_records=inference_count, files=files,
                  sha256_scope='Archive hashes computed on laptop after physical SD readback')
    (run / 'sd_verification.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    (run / 'report.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    text = ['# T10 result', '', 'Status: ' + result['status'],
            'Session: ' + summary['session_id'], f'Laptop elapsed: {summary["pc_reference_s"]:.3f} s',
            f'Samples: SD={sd_count}, database={db_count}, device={device["processed"]}',
            f'Waveform mismatches: {mismatches}', f'Inference records in session: {inference_count}', '',
            '| Mark | Reference s | Device error s | Sample error s | Hz |',
            '|---|---:|---:|---:|---:|']
    for m in timing:
        text.append(f'| {m["marker"]} | {m["reference_s"]:.3f} | {m["device_clock_error_s"]:.6f} | {m["sample_clock_error_s"]:.6f} | {m["effective_fs_hz"]:.6f} |')
    if errors:
        text += ['', 'Errors:'] + ['- ' + e for e in errors]
    (run / 'REPORT.md').write_text('\n'.join(text) + '\n', encoding='utf-8')
    return result
