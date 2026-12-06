# T10: BLE 24-hour test

Start the production web/gateway in real BLE mode, with no recording active. Keep the laptop awake. The normal firmware continues ADC, ECG/BPM/SQI/AF, SD and BLE; no test firmware or UART is used.

```powershell
python T10/runner.py
```

START through the gateway, record for 86,400 seconds on the PC monotonic clock, then send STOP. The stop command can arrive slightly later due to the final HTTP request. No retry loops, firmware diagnostics or pass/fail audit.

One current output in `T10/result` (overwritten on the next run):

- `battery.csv`: valid, fresh battery telemetry, polled every 10 seconds.
- `checkpoints.json`: start, 1h, 8h, 23h and end; sample counts, effective sampling frequency and sample-clock difference against PC elapsed time.
- `summary.json` and `summary.csv`: actual duration, STOP time, session ID, battery before/after/drop, all gateway counter differences and checkpoints.

Raw waveform, BPM/RR, SQI, AF and battery packets remain in the gateway SQLite session. Battery before/after means the first/last fresh telemetry observed during the test, not extrapolated values. Timing derived from received sample counts includes transport/buffering delay; this does not directly measure MCU clock drift. No SD comparison is performed.

Optional short run / different gateway:

```powershell
python T10/runner.py --hours 0.01 --url http://127.0.0.1:8765
```

Python standard library only. Ctrl+C also sends STOP for this session and saves a partial summary. Running the command starts acquisition; no test is started just by editing these files.
