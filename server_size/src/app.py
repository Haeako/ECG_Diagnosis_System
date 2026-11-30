"""Local server entrypoint used by start_web.bat."""
import os
from pathlib import Path
import uvicorn
from .gateway.live_gateway import create_app

def app_factory():
    root=Path(__file__).resolve().parents[1]
    os.environ.setdefault('ECG_INFERENCE_CONFIG',str(root/'inference.local.json'))
    return create_app(root/'runtime/ecg-live.sqlite3',mock=os.getenv('ECG_APP_MOCK')=='1')

if __name__=='__main__':
    uvicorn.run(app_factory(),host='127.0.0.1',port=8765,workers=1)
