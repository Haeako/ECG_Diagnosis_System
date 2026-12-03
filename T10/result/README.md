# T10 results

Each run creates its own `YYYYMMDD_HHMMSS` directory. The laptop measures elapsed time and saves serial logs. The ESP stores compact CSV checkpoints and final counters on SD; it generates no JSON report. The production server receives BLE and stores the session normally.

From the `T10` directory, start detection and insert the SD card:

```powershell
python .\verify_sd.py --run result/YYYYMMDD_HHMMSS --wait
```

Or specify the card drive:

```powershell
python .\verify_sd.py --run result/YYYYMMDD_HHMMSS --card E:/
```

The PC matches the run token, reads the SD files, queries SQLite, and generates `REPORT.md` and `report.json`. Clean short runs receive `SHORT_VALIDATION`. Missing checkpoints, a missing final CSV record, or errors prevent PASS.
