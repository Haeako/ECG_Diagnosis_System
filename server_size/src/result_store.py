import json,sqlite3,uuid
from datetime import datetime,timezone
from pathlib import Path
class InferenceStore:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS inference_results (id TEXT PRIMARY KEY, created_utc TEXT, session_id TEXT, window_id TEXT, result TEXT)')
    def save(self,result):
        key=uuid.uuid4().hex;created=datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO inference_results VALUES(?,?,?,?,?)',(key,created,result['session_id'],result['window_id'],json.dumps(result,allow_nan=False)))
        return dict(result_id=key,created_utc=created,**result)
    def recent(self,limit=50):
        with sqlite3.connect(self.path) as db:
            rows=db.execute('SELECT id,created_utc,result FROM inference_results ORDER BY created_utc DESC LIMIT ?',(limit,)).fetchall()
        return [dict(result_id=k,created_utc=t,**json.loads(r)) for k,t,r in rows]
