import json
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import inference_api
from src.gateway.live_gateway import create_app, utc


def csv_record(samples, gap_at=None, header='timestamp_ms,adc_counts'):
    rows = [header]
    for i in range(samples):
        stamp = 1000 + i * 1000 // 360 + (100 if gap_at is not None and i >= gap_at else 0)
        rows.append(f'{stamp},{i % 200 - 100}')
    return '\n'.join(rows).encode()


def poll(client, path, condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get(path)
        assert response.status_code == 200, response.text
        result = response.json()
        if condition(result):
            return result
        time.sleep(.025)
    raise AssertionError(result)


def test_upload_rejects_whole_file_and_reuses_existing_session(tmp_path):
    with TestClient(create_app(tmp_path / 'test.sqlite3', mock=True)) as client:
        upload = '/api/v1/sessions/upload?filename=record.csv'
        for invalid in (b'event_type,bpm\nR_PEAK,70', csv_record(3601) + b'\n20000,nan',
                        b'timestamp_ms,adc_counts\n0,3\n10,4', b'\xff'):
            assert client.post(upload, content=invalid).status_code == 422
        assert client.get('/api/v1/sessions').json() == []
        body = csv_record(4000)
        first = client.post(upload, content=body).json()
        again = client.post(upload, content=body).json()
        assert not first['existing'] and again == {'id': first['id'], 'existing': True}
        session = client.get('/api/v1/sessions').json()[0]
        assert session['id'] == first['id'] and session['packets'] > 0
        assert client.get('/api/v1/sessions/library').json()[0]['name'] == 'record.csv'
        exported = client.get(f"/api/v1/sessions/{first['id']}/export?format=csv")
        assert client.post(upload, content=exported.content).status_code == 200


def test_waveform_and_analysis_share_segment_ids_and_preserve_gaps(tmp_path, monkeypatch):
    received = []

    async def infer(samples, sid, wid, start):
        received.append((wid, start, len(samples)))
        return {'window_id': wid, 'server': {'bpm_server': 73, 'r_peak_indices': [100, 200]},
                'fusion': {'probability': .8, 'threshold': .5, 'prediction': True}}

    monkeypatch.setattr(inference_api, 'recording_window', infer)
    database = tmp_path / 'test.sqlite3'
    with TestClient(create_app(database, mock=True)) as client:
        response = client.post('/api/v1/sessions/upload?filename=record.csv',
                               content=csv_record(4000, gap_at=400))
        sid = response.json()['id']
        path = f'/api/v1/sessions/{sid}'
        indexed = poll(client, path + '/review', lambda row: row['indexed'] == 'ready')
        assert indexed['windows'] == 2 and indexed['eligible'] == 1
        preview = client.get(path + '/review/0').json()
        assert len(preview['waveform']) == 400 and not preview['eligible']
        detail = client.get(path + '/review/1').json()
        assert len(detail['waveform']) == 3600 and detail['gap_before'] and detail['eligible']
        assert client.post(path + '/analysis').status_code == 202
        analyzed = poll(client, path + '/review', lambda row: row['status'] == 'complete')
        assert analyzed['analyzed'] == analyzed['flagged'] == 1
        assert received == [('1', detail['start_ms'], 3600)]
        assert json.loads(client.get(path + '/results').text)['window_id'] == '1'

    with TestClient(create_app(database, mock=True)) as client:
        assert client.get(path + '/review/1').json()['result']['server']['r_peak_indices'] == [100, 200]


def test_old_sql_and_sd_sessions_use_same_review(tmp_path):
    from src.gateway.live_gateway import SessionStore

    database = tmp_path / 'test.sqlite3'
    store = SessionStore(database)
    sid = store.start('ble')
    store.append(sid, dict(type='waveform', received_utc=utc(), period_ms=10, epoch=1,
                           samples=[{'t': 1000 + i * 10, 'v': i} for i in range(50)]))
    store.finish(sid, 'complete')
    store.db.close()
    sd_id = 'b' * 64
    folder = tmp_path / 'recordings' / sd_id
    folder.mkdir(parents=True)
    (folder / 'recording.json').write_text(json.dumps(dict(id=sd_id, waveform=True,
        name='device.csv', synced_utc=utc())))
    (folder / 'data.csv').write_bytes(csv_record(3600, header='timestamp_ms,notch_49_51hz'))
    with TestClient(create_app(database, mock=True)) as client:
        library = poll(client, '/api/v1/sessions/library', lambda rows: len(rows) == 2)
        assert {row['source'] for row in library} == {'sd', 'ble'}
        review = poll(client, f'/api/v1/sessions/{sid}/review', lambda row: row['indexed'] == 'ready')
        assert review['eligible'] == 0 and review['segments'][0]['rate'] == 100
        assert client.post(f'/api/v1/sessions/{sid}/analysis').status_code == 422
        review = poll(client, f'/api/v1/sessions/{sd_id}/review', lambda row: row['indexed'] == 'ready')
        assert review['eligible'] == 1
