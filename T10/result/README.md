# T10 results

New runs use the normal firmware without wrappers. The laptop stores stopwatch checkpoints and read-only serial logs. Afterward it analyzes the ordinary SD CSV files and the server SQLite session.

From the `T10` directory:

```powershell
python .\verify_sd.py --run result/YYYYMMDD_HHMMSS --wait
```

Insert SD when prompted. Or specify `--card E:/`. Use `--database D:/data/ecg-live.sqlite3` for another database file, and `--sd-session 0B2B` when automatic SD matching is ambiguous.

Read `REPORT.md` and `report.json`. Short matching runs receive `SHORT_VALIDATION`. Full matching runs receive `DATA_MATCH_TIMING_UNVERIFIED`; packet reception timing includes BLE latency. Errors or missing data produce `FAIL`.
