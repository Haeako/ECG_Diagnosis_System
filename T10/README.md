# T10 - Timing accuracy (201.12.4.4.110)

Run continuously for 24 hours. The laptop uses its own `time.perf_counter_ns()` clock and sends checkpoints at the baseline, hour 1, hour 8, and hour 23. The ESP writes short CSV checkpoint rows to the SD card. The laptop creates JSON evidence and reports after reading the physical SD card.

The device keeps normal 360 Hz ADC acquisition, ECG/BPM/SQI/AF processing, SD CSV recording, and BLE transmission. The production server receives BLE and saves the session in SQLite. Keep the normal interface and inference workflow running. T10 does not open another BLE connection or rerun server models.

## Preparation

Prepare the board, ECG circuit, stable power, and an SD card with enough space. Measure storage usage with a short run before testing for 24 hours. Start the production web/server normally at `http://127.0.0.1:8765`, using real BLE mode with no recording active. Close other serial monitors using the COM port. Keep the laptop awake and the server running throughout the test.

Run these commands from `D:\DOC\ECG_Diagnosis_System\T10`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\build.ps1
.\flash.ps1 -Port COM18
```

The firmware reuses `device_size/firmware_ws`. Periodic measurement logs are disabled, while error logs and `ECG_APP` state transitions remain visible. The runner prints serial output live and immediately saves it to `uart.log`.

Flash the updated firmware before using this runner. It checks a short `T10_READY` acknowledgement before starting a server session, so firmware versions cannot be mixed silently.

## Run the test

Short validation:

```powershell
.\run.ps1 -Port COM18 -Duration 120 -Marks '30,60,90'
```

Full 24-hour test:

```powershell
.\run.ps1 -Port COM18 -Duration 86400 -Marks '3600,28800,82800'
```

Different server/database:

```powershell
.\run.ps1 -Port COM18 -Duration 86400 -Marks '3600,28800,82800' -ServerUrl 'http://127.0.0.1:8765' -Database 'D:/data/ecg-live.sqlite3'
```

The runner assigns a unique run token, arms the ESP, and starts recording through the normal server API. After a three-second startup interval, it establishes checkpoint 0. It continues monitoring serial logs while sending the remaining checkpoints. The ESP writes each checkpoint to SD without sending a JSON response.

At the end, the runner sends STOP. The ESP drains acquisition and SD/BLE queues, writes short `COUNTERS` and `END` CSV rows, closes/unmounts SD, and sends a short `T10_STOPPED` acknowledgement. It does not build JSON, list SD files, calculate file hashes, or generate reports. The runner keeps the server session open until BLE reception settles, then closes it.

Serial errors are retained in `summary.json` as `diagnostic_errors`. Runs with errors are labeled `DEVICE_ERRORS`; otherwise they remain `SD_DATABASE_PENDING` until the card is checked. A reboot, early stop, missing acknowledgement, or interrupted run cannot count as completed.

## Insert the SD card and evaluate on the PC

Wait for the runner to finish before removing the card. Choose the run directory printed by the runner. On Windows, start automatic detection, then insert the card:

```powershell
$run='D:/DOC/ECG_Diagnosis_System/T10/result/YYYYMMDD_HHMMSS'
python .\verify_sd.py --run $run --wait
```

The script waits for the card containing the matching run token and then evaluates it automatically. To choose a known drive explicitly:

```powershell
python .\verify_sd.py --run $run --card E:/
```

Both commands generate `REPORT.md` and `report.json`. To display an existing report:

```powershell
python .\analyze.py --run $run
```

The PC finds the matching `Jxxxxxx.CSV` journal by run token, checks its boot/session identity, reads all four checkpoints and the final counters, and discovers that session's waveform `Dxxxxxxx.CSV` and event `Exxxx.CSV` files. Other sessions are excluded. The journal contains CSV only:

```text
SESSION,2,<run_token>,<boot_id>,<sd_session>,<mixed_fallback>
MARK,<marker>,<laptop_reference_us>,<device_us>,<acquired>
COUNTERS,<raw_drops>,<adc_errors>,<window_misses>,<timer_skips>,<sd_drops>,<ble_drops>,<release_overruns>,<ble_failures>,<ble_not_ready>
END,<stop_device_us>,<acquired>,<processed>,<mark_mask>,<audit_errors>,<sd_write_errors>
```

The evaluator opens the database saved in `summary.json` read-only and queries `live_sessions` and `live_packets` for the exact server `session_id`. It checks sample counts, missing/duplicate sample indices, and database waveform values against the SD `notch_49_51hz` column. It checks segment continuity and complete final rows, and computes SHA256 archive hashes on the PC. Inference records for the same session are counted in `inference.sqlite3` if available.

For each checkpoint:

- `device_error = delta_ESP_time - delta_laptop_time`.
- `sample_error = delta_acquired / 360 - delta_laptop_time`.
- Frequency deviation is reported separately in Hz and ppm.

## Results

Each `result/YYYYMMDD_HHMMSS/` directory preserves its own evidence:

- Before reading SD: `protocol.json`, `summary.json`, and live `uart.log`.
- After reading SD: PC-generated `device_from_sd.json`, `markers.jsonl`, `sd_manifest.jsonl`, `sd_verification.json`, `report.json`, and `REPORT.md`.
- Interrupted or failed runner: `failure.json`.

`PASS` requires 24 hours measured by the laptop; all hour 1/8/23 checkpoints within 30 seconds for both device and sample clocks; no errors or lost samples; a complete real server session; and matching SD/database data. Clean short runs receive `SHORT_VALIDATION`. A missing final CSV record or an incorrect card/run identity is rejected.

This test does not constitute standards compliance certification. Host builds and tests do not replace a physical board run.

```powershell
python -m unittest discover -s tests -v
```
