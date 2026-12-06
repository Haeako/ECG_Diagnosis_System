"""Export one WFDB lead at 360 Hz to unsigned 8-bit DAC samples."""
import argparse
import json
import math
from pathlib import Path


def quantize(samples, span_mv):
    result = bytearray()
    clipped = 0
    for sample in samples:
        value = float(sample)
        if not math.isfinite(value):
            raise ValueError("Signal contains missing/non-finite samples")
        code = round(127.5 + value * 255 / span_mv)
        clipped += int(code < 0 or code > 255)
        result.append(max(0, min(255, code)))
    return bytes(result), clipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", help="MIT-BIH record ID (100) or local WFDB path without extension")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--channel", type=int, default=0)
    parser.add_argument("--start", type=float, default=0, help="Start time in seconds")
    parser.add_argument("--seconds", type=float, help="Default: remainder of record")
    parser.add_argument("--span-mv", type=float, default=10, help="Full-scale ECG span in mV")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "DAC_firmware/main")
    args = parser.parse_args()
    if (not math.isfinite(args.span_mv) or args.span_mv <= 0 or
            not math.isfinite(args.start) or args.start < 0 or args.channel < 0 or
            (args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0))):
        parser.error("Require positive finite span/duration, nonnegative start/channel")
    import wfdb
    # Pin the dataset version so playback remains reproducible.
    record_path = args.record
    source_options = {} if args.local else {"pn_dir": "mitdb/1.0.0"}
    header = wfdb.rdheader(record_path, **source_options)
    if header.fs != 360:
        parser.error(f"Expected 360 Hz; got {header.fs}. Resampling is not implicit.")
    if args.channel >= header.n_sig:
        parser.error("Channel is outside record")
    start = round(args.start * 360)
    end = header.sig_len if args.seconds is None else min(header.sig_len, start + round(args.seconds * 360))
    if start >= end:
        parser.error("Empty selection")
    record = wfdb.rdrecord(record_path, sampfrom=start, sampto=end, channels=[args.channel], **source_options)
    if record.units[0] != "mV":
        parser.error(f"Expected mV; got {record.units[0]}")
    payload, clipped = quantize(record.p_signal[:, 0], args.span_mv)
    if len(payload) > 2000000:
        parser.error("Selection exceeds embedded record budget")
    metadata = dict(record=args.record, channel=args.channel, lead=record.sig_name[0],
                    sample_rate_hz=360, start_sample=start, samples=len(payload),
                    span_mv=args.span_mv, clipped_samples=clipped,
                    mapping="code = clip(round(127.5 + ECG_mV * 255 / span_mv), 0, 255)")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "ecg.bin").write_bytes(payload)
    (args.out / "ecg.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
