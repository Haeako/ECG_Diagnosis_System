"""Export the exact played MIT-BIH segment and beat annotations for offline evaluation."""
import argparse
import csv
import json
from pathlib import Path

BEATS = set("NLRBAaJSVrFejnfQ?")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metadata", type=Path, default=Path(__file__).resolve().parents[1] / "DAC_firmware/main/ecg.json")
    parser.add_argument("--local", help="Local WFDB record stem, e.g. D:/mitdb/100")
    args = parser.parse_args()
    import wfdb
    meta = json.loads(args.metadata.read_text(encoding="utf-8"))
    source = args.local or meta['record']
    source_options = {} if args.local else {"pn_dir": "mitdb/1.0.0"}
    start, end = meta["start_sample"], meta["start_sample"] + meta["samples"]
    record = wfdb.rdrecord(source, sampfrom=start, sampto=end, channels=[meta["channel"]], **source_options)
    if record.fs != meta["sample_rate_hz"] or record.units[0] != "mV":
        raise ValueError("Reference metadata must match sampling rate and mV units")
    ann = wfdb.rdann(source, "atr", sampfrom=start, sampto=end, **source_options)
    folder = args.metadata.parent
    with (folder / "ecg_reference.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_s", "ecg_mv"])
        writer.writerows((i / record.fs, float(v)) for i, v in enumerate(record.p_signal[:, 0]))
    with (folder / "ecg_rpeaks.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_s", "symbol"])
        writer.writerows(((int(sample) - start) / record.fs, symbol)
                         for sample, symbol in zip(ann.sample, ann.symbol) if symbol in BEATS)
    print(f"Exported {len(record.p_signal)} samples and beat fiducials to {folder}")
    print("MIT-BIH beat annotations generally locate R peaks in channel 0; other leads may differ.")


if __name__ == "__main__":
    main()
