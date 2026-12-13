# Gateway and live web

## Current device telemetry

The gateway supports waveform v1/v2/v4 and analysis event v1/v5. Event
flags include `0x40` (AF validity supplied) and `0x20` (valid AF window).
Older firmware stays `af_valid=null`; an explicit invalid window is false,
and a valid window is true. SQI does not gate AF flags. CSV exports preserve
all three validity states instead of writing `unknown` unconditionally.

Indications may contain up to eight consecutive 24-byte v5 events; the
gateway validates the entire payload and publishes each event separately.
Telemetry freshness uses browser arrival time (15-second expiry), while
R-peak plotting retains the original retrospective acquisition timestamp.

Regression checks: `python -m pytest tests/test_current_telemetry.py
tests/test_ble_v2.py tests/test_live_gateway.py -q`, then `npm --prefix web
test` and `npm --prefix web run build`. Restart the gateway after a backend
update, then refresh the browser. Existing saved sessions remain unchanged.

## Record board battery to CSV

Start the real gateway as below and connect ECG-Monitor in the web UI.
From `server_size/`, run:

```powershell
.venv/Scripts/python.exe scripts/record_battery.py
# Optional: stop after 2 hours (seconds)
.venv/Scripts/python.exe scripts/record_battery.py --duration 7200
.venv/Scripts/python.exe scripts/plot_battery.py --show
```

Ctrl+C stops recording safely. Defaults are `runtime/battery.csv` and
`runtime/battery-chart.png`; use `--output` to change them and `--input` for
the plot CSV. The recorder polls `/api/v1/state` every second, writes only new,
valid BLE battery readings younger than 15 seconds, and waits through gateway
outages/disconnections. It reuses the gateway connection; no second BLE client
is opened. Polling records the latest telemetry, so intermediate packets can
be missed. Percent is the firmware's voltage-based estimate; voltage is also
saved in mV. The plot shows percent and volts; decrease is percentage points,
not energy in Wh. Charging state is unknown. Matplotlib is in requirements.txt.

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

## Reviewing sessions

Open **Sessions** and choose a recording or **Upload CSV**. The upload accepts
single-channel 360 Hz ECG in UTF-8 CSV with `timestamp_ms,adc_counts`, firmware
CSV with `notch_49_51hz`, or a Gateway CSV export with increasing waveform
timestamps. The size limit is 64 MiB. Invalid uploads leave no session behind.

Uploads, completed Gateway captures and SD waveforms share the same SQLite
session and packet tables. Inspect any segment before running analysis. The
server analyzes contiguous 10-second windows at 360 Hz and keeps shorter or
lower-rate segments available for waveform review. Select an interval to see
its waveform, R-peaks, heart rate, SQI and AF screening result. Results persist
in SQLite and can be downloaded from **Actions**.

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


## Selected SQI: published template matching, server only

Active implementation: src/module/template_sqi. Paper: Orphanidou et al. (2015),
https://doi.org/10.1109/JBHI.2014.2338351 . Original co-author Peter H Charlton's
notebook and Hamilton detector source are preserved, hash-verified and attributed
in ATTRIBUTION.md. Unused notebook code is not executed. No training, quantization
or tuned quality thresholds. NumPy/SciPy run this method on CPU.

The original method applies a 1-15 Hz filter and normalized beat detection,
published HR/RR feasibility checks, and mean beat-template correlation >= 0.66.
Its scope is reliable HR/QRS extraction, not diagnostic morphology. Genuine
arrhythmia can fail its feasibility checks. SQI NEVER gates AF inference.

Live BLE contributes exactly 3600 contiguous raw ADC samples at 360 Hz. Gaps and
session changes reset the window; no padding. Positive amplitude scaling and
DC offset do not require calibration. The /200 firmware divisor is AF input
normalization, not a measured ADC-to-mV calibration. BLE metadata now reports
raw counts without invented mV fields; device AF input scaling is unchanged.

POST /api/v1/inference/sqi retains samples_mv for backward compatibility, but
this scale-independent method accepts any consistent amplitude unit. Exactly
10 seconds at integer 100..1000 Hz is required. Normalized and ADC input do not
require calibration for SQI. Results expose quality_label, beat_feasible,
template_correlation (null if feasibility fails), threshold, and reason.
Correlation is not a probability or calibrated /100 quality score.

Local exploratory 439-window check: Q1 usable 134/180, Q2 usable 123/180,
Q3 rejected 74/79, including 45/45 nearly pure bad windows. These results are
not the paper's validation. The method can reject good data and miss noise.
Implementation matched the original notebook/detector on every test window.

The old CNN-LSTM package and exact server files are backed up in the experiment
workspace (experiment/SQI/replacement/before_template_replacement.zip). Rollback
helper: experiment/SQI/replacement/restore_previous.py. The prior GPU environment
remains installed; the active SQI no longer uses it. AF/LR source, models, config,
thresholds and ESP firmware are unchanged. Demo waveform generation stays removed.
