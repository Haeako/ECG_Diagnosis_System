"""Map, align and compare a captured ECG CSV with a single playback segment."""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]


def read_column(path, column, delimiter=",", allow_empty=False):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        if not reader.fieldnames or column not in reader.fieldnames:
            raise ValueError(f"{path}: missing column {column!r}; available: {reader.fieldnames}")
        # BLE exports mix waveform, analysis events and battery rows. Select
        # waveform rows for both signal and timestamp, preserving every sample.
        ble_export = "type" in reader.fieldnames and "value" in reader.fieldnames
        values = np.array([float(row[column]) for row in reader
                           if (not ble_export or row["type"] == "waveform")], dtype=float)
    if (not len(values) and not allow_empty) or not np.all(np.isfinite(values)):
        raise ValueError(f"{path}: empty column or NaN/Inf; fix missing samples before evaluation")
    return values


def load_capture(args):
    raw = read_column(args.capture, args.signal_column, args.delimiter)
    fs = args.capture_fs
    if args.time_column:
        times = read_column(args.capture, args.time_column, args.delimiter) * args.time_scale
        delta = np.diff(times)
        if len(times) < 3 or np.any(delta <= 0):
            raise ValueError("Timestamps must be strictly increasing, in a single uninterrupted segment")
        median = float(np.median(delta))
        if np.max(np.abs(delta / median - 1)) > args.timestamp_tolerance:
            raise ValueError("Nonuniform timestamps/dropouts: split or repair capture first; do not discard rows")
        measured_fs = 1 / float(np.mean(delta))
        if fs is not None and abs(fs / measured_fs - 1) > .01:
            raise ValueError("--capture-fs differs from timestamp sample rate by more than 1%")
        # Use the actual timestamp grid, including small clock rounding jitter.
        fs = measured_fs
        uniform = np.arange(int(np.floor((times[-1] - times[0]) * fs)) + 1) / fs
        raw = np.interp(uniform, times - times[0], raw)
    if fs is None or not np.isfinite(fs) or fs <= 0:
        raise ValueError("Supply --capture-fs or --time-column with timestamps in seconds")
    return raw, fs


def resample(values, original_fs, target_fs):
    ratio = Fraction(float(target_fs / original_fs)).limit_denominator(10000)
    return signal.resample_poly(values, ratio.numerator, ratio.denominator)


def aligned_slices(nref, ncap, lag):
    # Positive lag: capture has an initial delay; capture[i + lag] matches reference[i].
    ref_start, cap_start = max(0, -lag), max(0, lag)
    count = min(nref - ref_start, ncap - cap_start)
    if count <= 0:
        raise ValueError("No overlapping samples at this lag")
    return ref_start, cap_start, count


def estimate_lag(reference, captured, max_lag):
    """Overlap-normalized Pearson correlation, allowing inverted analog polarity."""
    x, y = np.asarray(reference, float), np.asarray(captured, float)
    cross = signal.correlate(y, x, mode="full", method="fft")
    lags = signal.correlation_lags(len(y), len(x))
    mask = np.abs(lags) <= min(max_lag, min(len(x), len(y)) - 3)
    lags, cross = lags[mask], cross[mask]
    r0, c0 = np.maximum(0, -lags), np.maximum(0, lags)
    count = np.minimum(len(x) - r0, len(y) - c0)
    def sums(v, starts):
        prefix = np.r_[0., np.cumsum(v)]
        return prefix[starts + count] - prefix[starts]
    sx, sy = sums(x, r0), sums(y, c0)
    vx, vy = sums(x * x, r0) - sx * sx / count, sums(y * y, c0) - sy * sy / count
    denom = np.sqrt(np.maximum(vx, 0) * np.maximum(vy, 0))
    valid = (count >= max(3, min(len(x), len(y)) // 2)) & (denom > 1e-12)
    score = np.full(len(lags), -np.inf)
    score[valid] = np.abs((cross[valid] - sx[valid] * sy[valid] / count[valid]) / denom[valid])
    if not np.any(valid):
        raise ValueError("Cannot align a flat/too short signal")
    best = int(np.argmax(score))
    return int(lags[best]), float(score[best])


def waveform_metrics(reference, captured):
    error = captured - reference
    spread = float(np.ptp(reference))
    rmse = float(np.sqrt(np.mean(error ** 2)))
    corr = None
    if np.std(reference) > 1e-12 and np.std(captured) > 1e-12:
        corr = float(np.corrcoef(reference, captured)[0, 1])
    return dict(rmse_mv=rmse, mae_mv=float(np.mean(np.abs(error))),
                bias_mv=float(np.mean(error)), max_abs_error_mv=float(np.max(np.abs(error))),
                nrmse_percent_of_reference_range=100 * rmse / spread if spread > 0 else None,
                correlation=corr)


def detect_peaks(values, fs, polarity, prominence, refractory_ms):
    """Heuristic candidates, not a validated arrhythmia detector."""
    centered = values - np.median(values)
    if fs <= 80 or len(values) < fs:
        raise ValueError("Peak detection requires fs > 80 Hz and at least one second")
    sos = signal.butter(3, [5, 25], btype="bandpass", fs=fs, output="sos")
    filtered = signal.sosfiltfilt(sos, centered)
    if polarity == "auto":
        polarity = "positive" if np.percentile(filtered, 99.5) >= -np.percentile(filtered, .5) else "negative"
    direction = 1 if polarity == "positive" else -1
    threshold = prominence if prominence is not None else max(.15 * np.ptp(filtered), 1e-6)
    candidates, _ = signal.find_peaks(direction * filtered, prominence=threshold,
                                     distance=max(1, round(refractory_ms * fs / 1000)))
    radius = max(1, round(.04 * fs))
    # Refine in the unfiltered waveform to avoid reporting a filter extremum.
    refined = [max(0, p - radius) + np.argmax(direction * centered[max(0, p - radius):p + radius + 1])
               for p in candidates]
    return np.unique(refined) / fs


def match_peaks(reference, captured, tolerance_s):
    # Nearest first, one-to-one. Refractory/tolerance should prevent ambiguous matches.
    candidates = []
    for i, t in enumerate(reference):
        lo = np.searchsorted(captured, t - tolerance_s, side="left")
        hi = np.searchsorted(captured, t + tolerance_s, side="right")
        candidates.extend((abs(captured[j] - t), i, j) for j in range(lo, hi))
    pairs, used_ref, used_cap = [], set(), set()
    for _, i, j in sorted(candidates):
        if i not in used_ref and j not in used_cap:
            pairs.append((i, j))
            used_ref.add(i)
            used_cap.add(j)
    return sorted(pairs)


def error_stats(values):
    values = np.asarray(values, float)
    if not len(values):
        return dict(count=0, bias=None, mae=None, rmse=None, p95_abs=None, max_abs=None)
    return dict(count=len(values), bias=float(np.mean(values)), mae=float(np.mean(np.abs(values))),
                rmse=float(np.sqrt(np.mean(values ** 2))), p95_abs=float(np.percentile(np.abs(values), 95)),
                max_abs=float(np.max(np.abs(values))))


def save_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


def parser_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--signal-column", default="signal")
    parser.add_argument("--time-column", help="Optional timestamp column (relative origin is discarded)")
    parser.add_argument("--time-scale", type=float, default=1., help="Multiply timestamps: .001 for ms")
    parser.add_argument("--timestamp-tolerance", type=float, default=.05, help="Allowed relative sample interval variation")
    parser.add_argument("--capture-fs", type=float)
    parser.add_argument("--delimiter", default=",")
    parser.add_argument("--metadata", type=Path, default=ROOT / "DAC_firmware/main/ecg.json")
    parser.add_argument("--dac-bin", type=Path, default=ROOT / "DAC_firmware/main/ecg.bin")
    parser.add_argument("--reference", type=Path, help="Optional CSV in ECG mV, instead of decoded DAC bytes")
    parser.add_argument("--reference-column", default="ecg_mv")
    parser.add_argument("--reference-start", type=float, default=0., help="Expected capture start within reference, seconds")
    mapping = parser.add_mutually_exclusive_group(required=True)
    mapping.add_argument("--scale", type=float, help="ECG mV per capture unit; mapped = raw * scale + offset")
    mapping.add_argument("--fit-map", action="store_true", help="Fit to reference; gain/offset errors will be removed")
    parser.add_argument("--offset", type=float, default=0., help="Offset in ECG mV, after scaling")
    parser.add_argument("--max-lag", type=float, default=2., help="Auto alignment search +/- seconds")
    parser.add_argument("--lag-ms", type=float, help="Manual lag instead of auto; positive means capture delayed")
    parser.add_argument("--alignment-seconds", type=float, default=60.)
    parser.add_argument("--reference-peaks", type=Path, help="CSV time_s relative to complete reference (e.g. ecg_rpeaks.csv)")
    parser.add_argument("--capture-peaks", type=Path, help="CSV time_s relative to first capture sample, before alignment")
    parser.add_argument("--polarity", choices=["auto", "positive", "negative"], default="auto")
    parser.add_argument("--prominence-mv", type=float)
    parser.add_argument("--refractory-ms", type=float, default=200.)
    parser.add_argument("--match-ms", type=float, default=50.)
    parser.add_argument("--edge-ms", type=float, default=200., help="Exclude peaks near overlap edges")
    parser.add_argument("--plot-seconds", type=float, default=10.)
    parser.add_argument("--out", type=Path, default=ROOT / "results/latest")
    args = parser.parse_args()
    numeric = [args.time_scale, args.timestamp_tolerance, args.reference_start, args.offset,
               args.max_lag, args.alignment_seconds, args.refractory_ms, args.match_ms, args.edge_ms, args.plot_seconds]
    numeric += [x for x in [args.scale, args.lag_ms, args.capture_fs, args.prominence_mv] if x is not None]
    if not all(np.isfinite(numeric)):
        parser.error("Numeric arguments must be finite")
    if (min(args.time_scale, args.alignment_seconds, args.refractory_ms, args.match_ms, args.plot_seconds) <= 0
            or min(args.reference_start, args.max_lag, args.edge_ms, args.timestamp_tolerance) < 0
            or args.scale == 0 or (args.prominence_mv is not None and args.prominence_mv <= 0)):
        parser.error("Invalid rate, window, mapping or threshold")
    return args


def run(args):
    warnings = []
    meta = json.loads(args.metadata.read_text(encoding="utf-8"))
    fs = float(meta["sample_rate_hz"])
    if fs <= 80 or not np.isfinite(fs):
        raise ValueError("Invalid reference sampling rate")
    if args.reference:
        reference = read_column(args.reference, args.reference_column)
        if len(reference) != meta["samples"]:
            raise ValueError("Reference CSV must contain the complete played segment described by metadata")
        reference_kind = "original_reference_csv_mv"
    else:
        codes = np.fromfile(args.dac_bin, dtype=np.uint8)
        if len(codes) != meta["samples"]:
            raise ValueError("ecg.bin length does not match metadata; regenerate both together")
        reference = (codes.astype(float) - 127.5) * float(meta["span_mv"]) / 255
        reference_kind = "dac_codes_reconstructed_ecg_mv"
    offset_samples = round(args.reference_start * fs)
    reference = reference[offset_samples:]
    raw, capture_fs = load_capture(args)
    raw = resample(raw, capture_fs, fs)
    if min(len(raw), len(reference)) < 2 * fs:
        raise ValueError("Need at least two seconds of reference and capture")
    if args.lag_ms is None:
        window = round(args.alignment_seconds * fs)
        lag, confidence = estimate_lag(reference[:window], raw[:window], round(args.max_lag * fs))
        if abs(lag) == round(args.max_lag * fs) and args.max_lag > 0:
            warnings.append("Alignment hit search boundary; verify --reference-start/--max-lag")
        if confidence < .8:
            warnings.append("Low alignment correlation; inspect overlay before interpreting metrics")
    else:
        lag, confidence = round(args.lag_ms * fs / 1000), None
    r0, c0, count = aligned_slices(len(reference), len(raw), lag)
    ref, raw = reference[r0:r0 + count], raw[c0:c0 + count]
    if count < 2 * fs or np.std(raw) < 1e-12 or np.std(ref) < 1e-12:
        raise ValueError("Overlap too short or flat signal; check capture/channel/mapping")
    fit_scale, fit_offset = np.linalg.lstsq(np.column_stack([raw, np.ones(count)]), ref, rcond=None)[0]
    fitted = raw * fit_scale + fit_offset
    scale, offset = (float(fit_scale), float(fit_offset)) if args.fit_map else (args.scale, args.offset)
    mapped = raw * scale + offset
    if args.fit_map:
        warnings.append("Mapping fitted on this capture: primary RMSE excludes gain/offset errors")
    if args.reference_peaks:
        rp = read_column(args.reference_peaks, "time_s", allow_empty=True) - (offset_samples + r0) / fs
        reference_peak_method = "provided_fiducials"
    else:
        rp = detect_peaks(ref, fs, args.polarity, args.prominence_mv, args.refractory_ms)
        reference_peak_method = "heuristic_bandpass_extrema"
        warnings.append("Reference peaks are heuristic. Supply MIT-BIH beat fiducials for stronger timing evidence")
    if args.capture_peaks:
        cp = read_column(args.capture_peaks, "time_s", allow_empty=True) - c0 / fs
        capture_peak_method = "provided_fiducials"
    else:
        cp = detect_peaks(mapped, fs, args.polarity, args.prominence_mv, args.refractory_ms)
        capture_peak_method = "heuristic_bandpass_extrema"
        warnings.append("Capture detector is heuristic; tune polarity/prominence and inspect missed/extra peaks")
    edge, end = args.edge_ms / 1000, (count - 1) / fs - args.edge_ms / 1000
    if any(np.any(np.diff(p) <= 0) for p in [rp, cp]):
        raise ValueError("Peak time files must be strictly increasing without duplicates")
    rp, cp = rp[(rp >= edge) & (rp <= end)], cp[(cp >= edge) & (cp <= end)]
    pairs = match_peaks(rp, cp, args.match_ms / 1000)
    rows, timing, amplitudes, rr = [], [], [], []
    used_ref, used_cap = set(), set()
    for i, j in pairs:
        ri, ci = round(rp[i] * fs), round(cp[j] * fs)
        dt = (cp[j] - rp[i]) * 1000
        amplitude_error = float(mapped[ci] - ref[ri])
        rows.append(["matched", rp[i], cp[j], dt, dt + lag * 1000 / fs,
                     ref[ri], mapped[ci], amplitude_error])
        timing.append(dt)
        amplitudes.append(amplitude_error)
        used_ref.add(i)
        used_cap.add(j)
    for i, j in zip(pairs, pairs[1:]):
        # Never compare RR across a missed or extra beat.
        if j[0] == i[0] + 1 and j[1] == i[1] + 1:
            rr.append(((cp[j[1]] - cp[i[1]]) - (rp[j[0]] - rp[i[0]])) * 1000)
    rows += [["missed", t, "", "", "", "", "", ""] for i, t in enumerate(rp) if i not in used_ref]
    rows += [["extra", "", t, "", "", "", "", ""] for j, t in enumerate(cp) if j not in used_cap]
    tp, fn, fp = len(pairs), len(rp) - len(pairs), len(cp) - len(pairs)
    if tp == 0:
        warnings.append("No matched peaks: timing/amplitude/RR error statistics are undefined")
    report = dict(
        capture=str(args.capture), reference_kind=reference_kind, metadata=meta,
        capture_fs_hz=capture_fs, evaluation_fs_hz=fs, overlap_samples=count, overlap_seconds=count / fs,
        reference_overlap_start_s=(offset_samples + r0) / fs, capture_overlap_start_s=c0 / fs,
        alignment=dict(lag_ms=lag * 1000 / fs, correlation_abs=confidence,
                       meaning="Positive lag means capture delayed; residual peak timing excludes this global lag"),
        mapping=dict(mode="fitted" if args.fit_map else "fixed", scale_mv_per_unit=scale, offset_mv=offset),
        waveform=waveform_metrics(ref, mapped),
        fitted_mapping_diagnostic=dict(scale_mv_per_unit=float(fit_scale), offset_mv=float(fit_offset),
                                       waveform=waveform_metrics(ref, fitted)),
        r_peaks=dict(reference_method=reference_peak_method, capture_method=capture_peak_method,
                     tolerance_ms=args.match_ms, reference_count=len(rp), capture_count=len(cp),
                     matched=tp, missed=fn, extra=fp, sensitivity=tp / len(rp) if len(rp) else None,
                     precision=tp / len(cp) if len(cp) else None,
                     f1=2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
                     residual_timing_ms=error_stats(timing),
                     peak_value_error_mv=error_stats(amplitudes), rr_interval_error_ms=error_stats(rr)),
        warnings=warnings)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "metrics.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    save_csv(args.out / "aligned.csv", ["overlap_time_s", "reference_mv", "capture_mapped_mv", "capture_fitted_mv", "error_mv"],
             zip(np.arange(count) / fs, ref, mapped, fitted, mapped - ref))
    save_csv(args.out / "beats.csv", ["status", "reference_time_s", "capture_aligned_time_s", "residual_error_ms",
             "error_including_global_lag_ms", "reference_peak_mv", "capture_peak_mv", "peak_value_error_mv"], rows)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), layout="constrained")
    visible = min(count, round(args.plot_seconds * fs))
    t = np.arange(visible) / fs
    axes[0].plot(t, ref[:visible], label="Reference", lw=1)
    axes[0].plot(t, mapped[:visible], label="Mapped capture", lw=.8, alpha=.8)
    for peaks, values, label, marker in [(rp, ref, "Reference peaks", "o"), (cp, mapped, "Capture peaks", "x")]:
        peaks = peaks[peaks <= t[-1]]
        axes[0].scatter(peaks, values[np.rint(peaks * fs).astype(int)], label=label, marker=marker, s=20)
    axes[0].set(ylabel="ECG (mV)", title=f"Aligned overlay; lag={lag * 1000 / fs:.2f} ms")
    axes[0].legend(loc="upper right", ncols=2)
    axes[1].plot(t, (mapped - ref)[:visible], lw=.8)
    axes[1].set(xlabel="Overlap time (s)", ylabel="Error (mV)")
    axes[2].hist(timing, bins=25)
    axes[2].set(xlabel="Matched peak residual timing error (ms)", ylabel="Beats")
    fig.savefig(args.out / "comparison.png", dpi=160)
    plt.close(fig)
    print(json.dumps({"waveform": report["waveform"], "r_peaks": report["r_peaks"],
                      "lag_ms": report["alignment"]["lag_ms"], "warnings": warnings}, indent=2))
    print(f"Saved metrics.json, aligned.csv, beats.csv and comparison.png to {args.out}")
    return report


if __name__ == "__main__":
    try:
        run(parser_args())
    except (ValueError, OSError, KeyError) as exc:
        raise SystemExit(f"Evaluation failed: {exc}") from exc
