# Gateway and live web

Run from `server_size/`. Requirements: Python 3.10+ and Node.js 22+.

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
npm --prefix web ci
```

Start the API and real BLE gateway:

```powershell
.venv/Scripts/python.exe -m src.app
```

In a second terminal:

```powershell
npm --prefix web run dev -- --host 127.0.0.1
```

The API listens at `http://127.0.0.1:8765`. Alternatively, use
`start_web.bat` on Windows to build and start the API and web preview.
The launcher expects `.venv/` and installed web dependencies in this folder.

For a hardware-independent check, add `--mock` to the API command.
Real mode requires the ECG-Monitor BLE peripheral.
Runtime SQLite files are created locally and ignored by Git.

Hold a real ESP BLE connection until Ctrl+C (status every 5 seconds):

```powershell
python tests/test_ble_hardware.py
python tests/test_ble_hardware.py --start
python tests/test_ble_hardware.py --name ECG-Monitor --duration 60 --start
```

The default only subscribes to notifications; `--start` also starts streaming,
requires waveform samples for a timed run, and sends `stop` before disconnecting.
An unexpected disconnect fails the run without reconnecting, so connection
interruptions remain visible. Close other BLE clients connected to the ESP first.

The hardware test is skipped during normal pytest runs. To run it explicitly:

```powershell
$env:ECG_BLE_HARDWARE = "1"
$env:ECG_BLE_DURATION = "60" # seconds; 0 holds until Ctrl+C; default is 30
$env:ECG_BLE_START = "1" # optional: start streaming
python -m pytest tests/test_ble_hardware.py -s
```

Existing protocol, HTTP and WebSocket tests:

The standalone BPM adapter lives in `src/module/BPM.py`. Install
`requirements.txt` and initialize `external/ECG_peak_detection` before using it.
It accepts a finite one-dimensional ECG array at **360 Hz**, at least **2560
samples**, and performs CPU inference. It does not resample or buffer BLE data.

```python
from src.module.BPM import APP_SWT_SepConv

detector = APP_SWT_SepConv()  # load weights once
peaks = detector.infer(ecg)  # R-peak indices relative to this window
heart_rate = detector.bpm(ecg)  # median RR BPM; None if fewer than two peaks
```

`predict_proba(ecg)` returns one probability per input sample. The adapter uses
2048-sample blocks and zero-pads the final block, so window boundaries can affect
predictions. The tests verify model execution and input handling, not detection
accuracy on clinical data.

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m pytest tests -q
npm --prefix web test
npm --prefix web run build
```

# add submodule


## Server inference: BPM / SQI / AF / Logistic fusion

`src.pipeline.InferencePipeline` processes completed 10-second, 360 Hz,
3600-sample single-lead windows. Input must match the experiment waveform
contract: notch-corrected ADC counts / 200; do not pass downsampled BLE data
or interpolate a known packet gap and call it full-rate ECG.

- BPM: existing frozen SWT/SepConv checkpoint, RR limited to 250..2500 ms,
  at least two valid RR intervals, median RR BPM.
- SQI: waveform median leave-one-out beat-template correlation and RR CV;
  flatline and insufficient beats are explicit. No quality gate blocks AF.
  This is the fusion waveform feature, not the separate BUTQDB survey's
  NeuroKit cleaned-500-Hz mean templatematch score; do not mix their metrics.
- AF: `FrozenServer` retains the original 150-class ECGFounder head, sigmoid
  AF index 5. Its checkpoint SHA256 must match the published experiment.
- Fusion: hash-verified frozen 13-feature LR fit on prepared SHDB cohort,
  threshold 0.23919581690172306; fallback cutoffs device=0.6803 and
  server=0.8013383746147156. No fitting or threshold selection at runtime.

Copy `inference.example.json` to a local config and set paths. The
`ecgfounder_source` directory must contain `net1d.py`, `util.py`, `tasks.txt`,
`ptbxl_eval.py`, `checkpoint/1_lead_ECGFounder.pth`. These ECGFounder assets are fetched from the official GitHub/Hugging Face sources and checked against models/ecgfounder_manifest.json. Missing or changed weights fail explicitly; the app never substitutes a dummy model.

Start from server_size:

    $env:ECG_INFERENCE_CONFIG=(Resolve-Path inference.local.json).Path
    .venv/Scripts/python.exe -m uvicorn src.gateway.live_gateway:create_app --factory --host 127.0.0.1 --port 8765

POST `/api/v1/inference/window` with session_id, window_id, start_ms,
processing_start_ms, snapshot_ms, waveform[3600], optional device containing
session_id, available_ms, probability, valid, sqi_score (raw 0..100, 255
unknown), sqi_status (0 bad/1 usable/2 insufficient), bpm. All times are
milliseconds in ONE session's monotonic clock domain. Caller must align
clock domains and account for queuing/network delay in processing_start_ms.
The returned availability adds measured CPU wall time. Same-session future
device results are excluded; cross-session results are rejected. Late
server results do not replace the current snapshot and route to device-only.
Do not mark legacy BLE AF telemetry valid when its validity/endpoints are unknown.

This endpoint accepts explicit windows; the existing BLE gateway/UI are not
automatically changed to infer on incomplete/decimated streams. Inference
runs serially off the async event loop. No clinical diagnostic claim is made.
Artifact protocol, audit and thresholds live in `models/fusion/`; keep them
with the model when deploying. Joblib is loaded only after exact hash check.


## Start the complete local app

Double-click `start_web.bat` or run it from PowerShell. It delegates to
`start_server.ps1`, builds the existing React frontend and starts real BLE
API on http://127.0.0.1:8765 plus frontend http://127.0.0.1:4173.
The launcher uses a local Node runtime if npm is absent from PATH. Existing
processes on those ports are not killed. Ctrl+C stops the app and its owned
frontend process. For a dependency check use `start_web.bat --check`.

Use Live Monitor/Sessions for BLE. Use the added Inference page for an
explicit JSON completed window with waveform and timing/device metadata.
Enable Real Gateway in Settings for actual BLE telemetry. Inference is a
separate result tied to its uploaded session; the app does not relabel a
100-Hz/decimated live trace as a 360-Hz window. Current live BLE telemetry
still needs reliable AF-validity/window metadata for automatic fusion.

`GET /api/v1/inference/status` reports file readiness; first inference checks
model hashes and loads models. Results are saved to `runtime/inference.sqlite3`
and available at `GET /api/v1/inference/results`. Logs for the frontend are
in runtime/web.log and runtime/web.err.log. Browser interface is for research
screening, not confirmed medical diagnosis.

To stop an app launched in the background, run `powershell -File stop_server.ps1`. The stop helper verifies the recorded launcher identity and only stops its descendant processes. Reopening start_web.bat reuses this app when both its frontend and API are already running.

For an interface smoke test, upload examples/synthetic_window.json on the Inference page. This waveform/device score is synthetic and must not be interpreted as a patient result. Saved analyses can be reopened from that page.
