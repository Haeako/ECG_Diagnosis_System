"""Index and analyze waveforms from the Gateway's SQLite session library."""
import asyncio
import hashlib
import json
import logging
import math
import sqlite3
import tempfile
import threading
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from .session_import import MAX_UPLOAD_BYTES, import_csv

log = logging.getLogger(__name__)
WINDOW_MS = 10_000
WINDOW_SAMPLES = 3600
PAGE_SIZE = 12


def packet_rate(packet):
    period = packet.get('period_ms')
    if not isinstance(period, (float, int)) or not math.isfinite(period) or period < 1:
        return None
    return round(1000 / period) if period <= 1000 else None


def window_index(packets):
    """Store pointers to original samples. Never analyze across a gap or clock reset."""
    anchor = previous = None
    count = 0
    display_clock_offset = 0
    display_end = 0
    gap_before = False
    for cursor, packet in packets:
        rate = packet_rate(packet)
        if rate is None:
            continue
        period = 1000 / rate
        for offset, sample in enumerate(packet['samples']):
            stamp = sample['t']
            if not math.isfinite(stamp) or not math.isfinite(sample['v']):
                continue
            epoch = packet.get('epoch')
            reset = previous is not None and (epoch != previous[1] or stamp <= previous[0])
            gap = previous is not None and (
                reset or rate != previous[2] or stamp - previous[0] > period * 1.62
                or (offset == 0 and (packet.get('missing_packets') or packet.get('missing_samples')))
            )
            if count and (gap or stamp - anchor[2] >= WINDOW_MS):
                yield (*anchor, *end, count, gap_before)
                count = 0
            if previous is None or reset:
                display_clock_offset = display_end - stamp
            if not count:
                anchor = (cursor, offset, stamp, stamp + display_clock_offset, rate)
                gap_before = bool(gap)
            count += 1
            display_end = stamp + display_clock_offset + period
            end = (cursor, offset, display_end)
            previous = (stamp, epoch, rate)
            if count == round(rate * WINDOW_MS / 1000):
                yield (*anchor, *end, count, gap_before)
                count = 0
    if count:
        yield (*anchor, *end, count, gap_before)


class SessionReview:
    def __init__(self, database, recording_root):
        self.database = database
        self.recording_root = recording_root
        self.index_tasks = set()
        self.analysis_tasks = set()
        self.stopping = threading.Event()
        with self.connect() as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS session_files (
                    session_id TEXT PRIMARY KEY, name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS session_review (
                    session_id TEXT PRIMARY KEY, indexed TEXT NOT NULL DEFAULT 'idle',
                    status TEXT NOT NULL DEFAULT 'idle', error TEXT
                );
                CREATE TABLE IF NOT EXISTS session_windows (
                    session_id TEXT NOT NULL, number INTEGER NOT NULL,
                    first_packet INTEGER, first_offset INTEGER, raw_start REAL,
                    start_ms REAL, rate INTEGER, last_packet INTEGER, last_offset INTEGER,
                    end_ms REAL, samples INTEGER, gap_before INTEGER, eligible INTEGER,
                    result TEXT, bpm REAL, af REAL, flagged INTEGER, quality TEXT,
                    PRIMARY KEY (session_id, number)
                );
            """)
            db.execute("UPDATE session_review SET indexed='idle' WHERE indexed='preparing'")
            db.execute("""UPDATE session_review SET status='error', error='Analysis interrupted. Resume to continue.'
                          WHERE status IN ('queued', 'running')""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def spawn(tasks, coroutine):
        task = asyncio.create_task(coroutine)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def close(self):
        self.stopping.set()
        for task in self.analysis_tasks:
            task.cancel()
        await asyncio.gather(*self.analysis_tasks, *self.index_tasks, return_exceptions=True)

    def library(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("""
                SELECT s.id, s.started_utc, s.source, s.status, f.name,
                       COALESCE(r.status,'idle') AS analysis
                FROM live_sessions s LEFT JOIN session_files f ON f.session_id=s.id
                LEFT JOIN session_review r ON r.session_id=s.id ORDER BY s.started_utc DESC
            """)]

    def session(self, db, sid):
        row = db.execute('SELECT status, source FROM live_sessions WHERE id=?', (sid,)).fetchone()
        if row is None:
            raise HTTPException(404, 'Session not found')
        if row['status'] == 'recording':
            raise HTTPException(409, 'Stop recording before opening this session')
        return row

    def packets(self, db, sid, cursor=0, end=None):
        while not self.stopping.is_set():
            rows = db.execute("""SELECT id, payload FROM live_packets
                WHERE session_id=? AND id>? AND id<=? ORDER BY id LIMIT 500""",
                (sid, cursor, end if end is not None else 2**63 - 1)).fetchall()
            if not rows:
                return
            for row in rows:
                packet = json.loads(row['payload'])
                if packet['type'] == 'waveform':
                    yield row['id'], packet
            cursor = rows[-1]['id']

    def prepare(self, sid):
        with self.connect() as db, db:
            self.session(db, sid)
            existing = db.execute('SELECT indexed FROM session_review WHERE session_id=?', (sid,)).fetchone()
            if existing and existing['indexed'] != 'idle':
                return
            db.execute('INSERT OR IGNORE INTO session_review(session_id) VALUES (?)', (sid,))
            queued = db.execute("""UPDATE session_review SET indexed='preparing', error=NULL
                WHERE session_id=? AND indexed='idle'""", (sid,)).rowcount
            if queued:
                db.execute('DELETE FROM session_windows WHERE session_id=?', (sid,))
        if queued:
            self.spawn(self.index_tasks, run_in_threadpool(self.build_index, sid))

    def build_index(self, sid):
        with self.connect() as db:
            try:
                batch = []
                for number, entry in enumerate(window_index(self.packets(db, sid))):
                    _, _, _, start, rate, _, _, end, samples, _ = entry
                    eligible = rate == 360 and samples == WINDOW_SAMPLES and abs(end - start - WINDOW_MS) <= 3
                    batch.append((sid, number, *entry, eligible))
                    if number == 0 or len(batch) == 64:
                        self.write_index(db, batch)
                        batch.clear()
                self.write_index(db, batch)
                if not self.stopping.is_set():
                    self.restore_sd_results(db, sid)
                    with db:
                        db.execute("UPDATE session_review SET indexed='ready' WHERE session_id=?", (sid,))
            except Exception as error:
                log.exception('Could not index ECG session %s', sid)
                with db:
                    db.execute("UPDATE session_review SET indexed='error', error=? WHERE session_id=?",
                               (str(error), sid))

    def restore_sd_results(self, db, sid):
        if len(sid) != 64 or any(char not in '0123456789abcdef' for char in sid):
            return
        folder = self.recording_root / sid
        state_path = folder / 'analysis.json'
        if not state_path.is_file():
            return
        try:
            state = json.loads(state_path.read_text(encoding='utf-8'))
            if state.get('status') != 'complete':
                return
            windows = {row['raw_start']: row for row in db.execute(
                'SELECT number, raw_start, start_ms FROM session_windows WHERE session_id=? AND eligible=1', (sid,))}
            restored = 0
            with (folder / 'results.jsonl').open(encoding='utf-8') as stream:
                for line in stream:
                    result = json.loads(line)
                    row = windows.pop(result.get('start_ms'), None)
                    if row is not None and 'server' in result and 'fusion' in result:
                        result.update(window_id=str(row['number']), start_ms=row['start_ms'],
                                      end_ms=row['start_ms'] + WINDOW_MS)
                        self.save_result(db, sid, row['number'], result)
                        restored += 1
            if restored and not windows:
                with db:
                    db.execute("UPDATE session_review SET status='complete' WHERE session_id=?", (sid,))
        except (OSError, ValueError):
            log.warning('Could not restore previous SD analysis for %s', sid, exc_info=True)

    @staticmethod
    def write_index(db, batch):
        if batch:
            with db:
                db.executemany("""INSERT INTO session_windows (
                    session_id, number, first_packet, first_offset, raw_start, start_ms, rate,
                    last_packet, last_offset, end_ms, samples, gap_before, eligible)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", batch)

    def overview(self, sid, page):
        with self.connect() as db:
            job = db.execute('SELECT indexed, status, error FROM session_review WHERE session_id=?', (sid,)).fetchone()
            summary = db.execute("""SELECT COUNT(*) AS windows, COALESCE(SUM(eligible),0) AS eligible,
                COUNT(result) AS analyzed, COALESCE(SUM(flagged),0) AS flagged,
                COUNT(CASE WHEN quality='unacceptable' THEN 1 END) AS poor,
                AVG(bpm) AS mean_bpm, MAX(end_ms) AS duration_ms FROM session_windows WHERE session_id=?""",
                (sid,)).fetchone()
            rows = db.execute("""SELECT number, start_ms, end_ms, rate, samples, gap_before, eligible,
                bpm, af, flagged, quality, result IS NOT NULL AS analyzed
                FROM session_windows WHERE session_id=? AND number>=?
                ORDER BY number LIMIT ?""", (sid, page * PAGE_SIZE, PAGE_SIZE))
            return {**job, **summary, 'segments': [dict(row) for row in rows], 'page_size': PAGE_SIZE}

    def read_segment(self, db, sid, number):
        row = db.execute('SELECT * FROM session_windows WHERE session_id=? AND number=?', (sid, number)).fetchone()
        if row is None:
            raise HTTPException(404, 'ECG segment not found')
        samples = []
        for cursor, packet in self.packets(db, sid, row['first_packet'] - 1, row['last_packet']):
            start = row['first_offset'] if cursor == row['first_packet'] else 0
            end = row['last_offset'] + 1 if cursor == row['last_packet'] else len(packet['samples'])
            for sample in packet['samples'][start:end]:
                samples.append([sample['t'] - row['raw_start'], sample['v']])
        return row, samples

    def segment(self, sid, number):
        with self.connect() as db:
            self.session(db, sid)
            row, samples = self.read_segment(db, sid, number)
            return dict(number=number, start_ms=row['start_ms'], end_ms=row['end_ms'], rate=row['rate'],
                        eligible=bool(row['eligible']), gap_before=bool(row['gap_before']), waveform=samples,
                        result=json.loads(row['result']) if row['result'] else None)

    def results(self, sid):
        with self.connect() as db:
            self.session(db, sid)
            if not db.execute('SELECT 1 FROM session_windows WHERE session_id=? AND result IS NOT NULL LIMIT 1',
                              (sid,)).fetchone():
                raise HTTPException(409, 'No analysis results available')

        def lines():
            after = -1
            while True:
                with self.connect() as db:
                    rows = db.execute("""SELECT number, result FROM session_windows
                        WHERE session_id=? AND number>? AND result IS NOT NULL ORDER BY number LIMIT 100""",
                        (sid, after)).fetchall()
                if not rows:
                    return
                for row in rows:
                    yield row['result'] + '\n'
                after = rows[-1]['number']

        return lines()

    def queue_analysis(self, sid):
        with self.connect() as db, db:
            self.session(db, sid)
            job = db.execute('SELECT indexed, status FROM session_review WHERE session_id=?', (sid,)).fetchone()
            if not job or job['indexed'] != 'ready':
                raise HTTPException(409, 'Wait for the ECG waveform to finish loading')
            if job['status'] in ('queued', 'running'):
                raise HTTPException(409, 'Analysis already running')
            if not db.execute('SELECT 1 FROM session_windows WHERE session_id=? AND eligible=1 LIMIT 1', (sid,)).fetchone():
                raise HTTPException(422, 'Analysis requires a contiguous 10-second segment at 360 Hz')
            if job['status'] == 'complete':
                db.execute("""UPDATE session_windows SET result=NULL, bpm=NULL, af=NULL, flagged=NULL,
                              quality=NULL WHERE session_id=?""", (sid,))
            db.execute("UPDATE session_review SET status='queued', error=NULL WHERE session_id=?", (sid,))
        self.spawn(self.analysis_tasks, self.analyze(sid))

    def set_analysis(self, sid, status, error=None):
        with self.connect() as db, db:
            db.execute('UPDATE session_review SET status=?, error=? WHERE session_id=?', (status, error, sid))

    @staticmethod
    def save_result(db, sid, number, result):
        server = result.get('server', {})
        screening = result.get('fusion', {})
        quality = (server.get('server_sqi') or {}).get('quality_label')
        with db:
            db.execute("""UPDATE session_windows SET result=?, bpm=?, af=?, flagged=?, quality=?
                WHERE session_id=? AND number=?""", (json.dumps(result, allow_nan=False), server.get('bpm_server'),
                screening.get('probability'), screening.get('prediction'), quality, sid, number))

    def next_analysis_segment(self, sid, after):
        with self.connect() as db:
            row = db.execute("""SELECT number, start_ms FROM session_windows WHERE session_id=?
                AND number>? AND eligible=1 AND result IS NULL ORDER BY number LIMIT 1""", (sid, after)).fetchone()
            if row is None:
                return None
            _, samples = self.read_segment(db, sid, row['number'])
            if len(samples) != WINDOW_SAMPLES:
                raise ValueError('Incomplete waveform segment in SQLite')
            return row['number'], row['start_ms'], [sample[1] / 200 for sample in samples]

    async def analyze(self, sid):
        from .inference_api import recording_window

        self.set_analysis(sid, 'running')
        after = -1
        try:
            while (segment := await run_in_threadpool(self.next_analysis_segment, sid, after)) is not None:
                after, start, samples = segment
                result = await recording_window(samples, sid, str(after), start)
                with self.connect() as db:
                    self.save_result(db, sid, after, result)
            self.set_analysis(sid, 'complete')
        except asyncio.CancelledError:
            self.set_analysis(sid, 'error', 'Analysis interrupted. Resume to continue.')
            raise
        except Exception as error:
            log.exception('Could not analyze ECG session %s', sid)
            self.set_analysis(sid, 'error', str(error))

    def import_sd(self, meta, path):
        with self.connect() as db:
            if db.execute('SELECT 1 FROM live_sessions WHERE id=?', (meta['id'],)).fetchone():
                return
        try:
            with path.open('rb') as stream:
                import_csv(self.database, stream, meta['id'], meta['name'], meta['synced_utc'], 'sd')
        except (ValueError, OSError):
            log.warning('SD file could not be added to the ECG library: %s', meta['name'], exc_info=True)

    async def sync_waveform(self, meta, path):
        await run_in_threadpool(self.import_sd, meta, path)

    async def import_legacy_sd(self, recordings):
        for meta in await run_in_threadpool(recordings.records):
            if self.stopping.is_set():
                return
            if meta['waveform']:
                await run_in_threadpool(self.import_sd, meta, recordings.root / meta['id'] / 'data.csv')


def session_review_router(service, utc):
    router = APIRouter(prefix='/api/v1/sessions', tags=['session review'])

    @router.get('/library')
    def library():
        return service().library()

    @router.post('/upload')
    async def upload(request: Request, filename: str):
        if not filename.lower().endswith('.csv') or len(filename) > 255 or any(
            char in filename for char in ('/', '\\', ':')
        ) or any(ord(char) < 32 for char in filename):
            raise HTTPException(422, 'Choose a CSV ECG recording')
        digest = hashlib.sha256()
        size = 0
        with tempfile.TemporaryFile() as binary:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, 'The CSV exceeds 64 MiB')
                digest.update(chunk)
                await run_in_threadpool(binary.write, chunk)
            sid = digest.hexdigest()
            try:
                inserted = await run_in_threadpool(import_csv, service().database, binary, sid, filename, utc(), 'upload')
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
        return {'id': sid, 'existing': not inserted}

    @router.get('/{sid}/review')
    async def review(sid: str, page: int = 0):
        if not 0 <= page <= 10_000_000:
            raise HTTPException(422, 'Invalid page')
        instance = service()
        instance.prepare(sid)
        return await run_in_threadpool(instance.overview, sid, page)

    @router.get('/{sid}/review/{number}')
    def segment(sid: str, number: int):
        return service().segment(sid, number)

    @router.post('/{sid}/analysis', status_code=202)
    async def analyze(sid: str):
        service().queue_analysis(sid)
        return {'status': 'queued'}

    @router.get('/{sid}/results')
    def results(sid: str):
        return StreamingResponse(service().results(sid), media_type='application/x-ndjson',
                                 headers={'Content-Disposition': f'attachment; filename="ecg-{sid}-analysis.jsonl"'})

    return router
