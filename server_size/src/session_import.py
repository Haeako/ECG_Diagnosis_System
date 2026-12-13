"""Validate ECG CSV input and store it as regular Gateway session packets."""
import csv
import io
import json
import math
import sqlite3
import tempfile

PERIOD_MS = 1000 / 360
MAX_UPLOAD_BYTES = 64 * 1024 * 1024


def csv_samples(stream):
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    firmware_journal = header[:1] == ['#SAMPLE']
    if firmware_journal:
        header = header[1:]
    if len(set(header)) != len(header):
        raise ValueError('CSV contains duplicate column names')
    if 'timestamp_ms' not in header:
        raise ValueError('Expected timestamp_ms and adc_counts columns in a 360 Hz ECG CSV')
    if 'notch_49_51hz' in header:
        value_column = 'notch_49_51hz'
    elif 'adc_counts' in header:
        value_column = 'adc_counts'
    elif {'type', 'value', 'received_utc', 'sequence', 'missing_packets'} <= set(header):
        value_column = 'value'
    else:
        raise ValueError('Expected ECG samples in adc_counts or notch_49_51hz')
    stamp_index = header.index('timestamp_ms')
    value_index = header.index(value_column)
    type_index = header.index('type') if value_column == 'value' else None
    previous = anchor = None
    steps = contiguous_pairs = 0
    for row in reader:
        if not row:
            continue
        if firmware_journal:
            if row[0] != 'SAMPLE':
                continue
            row = row[1:]
        line = reader.line_num
        if len(row) != len(header):
            raise ValueError(f'Line {line}: expected {len(header)} columns')
        if type_index is not None:
            if row[type_index] in ('battery', 'event'):
                continue
            if row[type_index] != 'waveform':
                raise ValueError(f'Line {line}: unknown row type')
        try:
            stamp, value = float(row[stamp_index]), float(row[value_index])
        except ValueError as error:
            raise ValueError(f'Line {line}: timestamp and ADC value must be numbers') from error
        if not math.isfinite(stamp) or not 0 <= stamp <= 2**53 / 1000:
            raise ValueError(f'Line {line}: invalid timestamp')
        if not math.isfinite(value) or not -32768 <= value <= 32767:
            raise ValueError(f'Line {line}: invalid ADC value')
        if previous is not None and stamp <= previous:
            raise ValueError(f'Line {line}: waveform timestamps must increase')
        gap = previous is not None and stamp - previous > 4.5
        if previous is None or gap:
            anchor, steps = stamp, 0
        else:
            if not 1.9 <= stamp - previous <= 4.5:
                raise ValueError(f'Line {line}: expected 360 Hz sample spacing')
            steps += 1
            contiguous_pairs += 1
            if steps >= 359:
                if abs(stamp - anchor - steps * PERIOD_MS) > 3:
                    raise ValueError(f'Line {line}: timestamps do not match a 360 Hz recording')
                anchor, steps = stamp, 0
        previous = stamp
        yield {'t': stamp, 'v': value}, gap
    if not contiguous_pairs:
        raise ValueError('No consecutive 360 Hz ECG samples found')


def csv_packets(stream, source, received_utc):
    samples = []
    sequence = 0
    initial_gap = False
    for sample, gap in csv_samples(stream):
        if samples and (gap or len(samples) == 128):
            yield dict(type='waveform', v=1, source=source, epoch=0, received_utc=received_utc,
                       sequence=sequence, period_ms=PERIOD_MS, sample_rate_hz=360,
                       amplitude_unit='adc_counts', missing_packets=int(initial_gap), samples=samples)
            sequence += 1
            samples = []
        if not samples:
            initial_gap = gap
        samples.append(sample)
    if samples:
        yield dict(type='waveform', v=1, source=source, epoch=0, received_utc=received_utc,
                   sequence=sequence, period_ms=PERIOD_MS, sample_rate_hz=360,
                   amplitude_unit='adc_counts', missing_packets=int(initial_gap), samples=samples)


def import_csv(database, binary, session_id, name, created, source):
    with tempfile.TemporaryFile(mode='w+t', encoding='utf-8') as staged:
        binary.seek(0)
        stream = io.TextIOWrapper(binary, encoding='utf-8-sig', newline='')
        try:
            for packet in csv_packets(stream, source, created):
                staged.write(json.dumps(packet, separators=(',', ':')) + '\n')
        except (UnicodeError, csv.Error) as error:
            raise ValueError('Invalid UTF-8 ECG CSV') from error
        finally:
            stream.detach()

        staged.seek(0)
        db = sqlite3.connect(database, timeout=30)
        try:
            with db:
                inserted = db.execute(
                    """INSERT OR IGNORE INTO live_sessions
                       (id, started_utc, ended_utc, source, status, reason)
                       VALUES (?,?,?,?,'complete',NULL)""",
                    (session_id, created, created, source),
                ).rowcount
                if not inserted:
                    return False
                db.execute('INSERT INTO session_files(session_id, name) VALUES (?,?)', (session_id, name))
                db.executemany(
                    'INSERT INTO live_packets(session_id, received_utc, payload) VALUES (?,?,?)',
                    ((session_id, created, payload) for payload in staged),
                )
        finally:
            db.close()
    return True
