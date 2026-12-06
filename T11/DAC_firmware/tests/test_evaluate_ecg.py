"""Numerical regressions for lag sign, gain, resampling and beat matching."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

import numpy as np

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/evaluate_ecg.py"
spec = importlib.util.spec_from_file_location("evaluation", SCRIPT)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


class EvaluationTests(unittest.TestCase):
    def test_mixed_ble_csv_preserves_waveform_and_detects_gaps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ble.csv"
            path.write_text("type,timestamp_ms,value\nwaveform,0,1\nevent,1,\n"
                            "battery,2,\nwaveform,10,2\nwaveform,20,3\n")
            args = SimpleNamespace(capture=path, signal_column="value", delimiter=",", capture_fs=None,
                                   time_column="timestamp_ms", time_scale=.001, timestamp_tolerance=.05)
            values, fs = evaluation.load_capture(args)
            np.testing.assert_allclose(values, [1, 2, 3])
            self.assertAlmostEqual(fs, 100)
            path.write_text(path.read_text() + "waveform,40,4\n")
            with self.assertRaisesRegex(ValueError, "dropouts"):
                evaluation.load_capture(args)

    def test_lag_sign_polarity_and_offsets(self):
        x = np.random.default_rng(42).normal(size=2000)
        delayed = np.r_[np.zeros(37), -2 * x + 100]
        lag, score = evaluation.estimate_lag(x, delayed, 100)
        self.assertEqual(lag, 37)
        self.assertAlmostEqual(score, 1, places=8)
        lag, _ = evaluation.estimate_lag(delayed, x, 100)
        self.assertEqual(lag, -37)

    def test_fixed_mapping_does_not_hide_gain_error(self):
        x = np.sin(np.arange(2000) * .1)
        metrics = evaluation.waveform_metrics(x, 2 * x + .5)
        self.assertGreater(metrics["rmse_mv"], .8)
        self.assertAlmostEqual(metrics["bias_mv"], np.mean(x) + .5)

    def test_peaks_one_to_one_and_missing_extra(self):
        reference = np.array([1., 2., 3., 4.])
        capture = np.array([1.01, 2.02, 2.03, 4.01, 5.])
        self.assertEqual(evaluation.match_peaks(reference, capture, .05), [(0, 0), (1, 1), (3, 3)])
        self.assertIsNone(evaluation.error_stats([])["rmse"])

    def test_resample_different_rate(self):
        x = np.sin(2 * np.pi * 3 * np.arange(5000) / 500)
        y = evaluation.resample(x, 500, 360)
        self.assertEqual(len(y), 3600)
        target = np.sin(2 * np.pi * 3 * np.arange(3600) / 360)
        self.assertLess(np.sqrt(np.mean((y[50:-50] - target[50:-50]) ** 2)), .002)

    def test_reject_timestamp_dropout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.csv"
            path.write_text("time_s,signal\n0,1\n0.01,2\n0.02,3\n0.04,4\n")
            args = SimpleNamespace(capture=path, signal_column="signal", delimiter=",", capture_fs=None,
                                   time_column="time_s", time_scale=1., timestamp_tolerance=.05)
            with self.assertRaisesRegex(ValueError, "dropouts"):
                evaluation.load_capture(args)

    def test_cli_pipeline_known_delay_and_gain(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fs, delay = 360, 18
            t = np.arange(3600) / fs
            peaks = np.array([.8, 1.73, 2.9, 3.65, 4.8, 5.9, 6.7, 7.8, 9.])
            reference = sum(np.exp(-.5 * ((t - p) / .018) ** 2) for p in peaks)
            capture = np.r_[np.full(delay, .6), reference * 2 + .6]
            evaluation.save_csv(folder / "reference.csv", ["ecg_mv"], zip(reference))
            evaluation.save_csv(folder / "capture.csv", ["signal"], zip(capture))
            evaluation.save_csv(folder / "peaks.csv", ["time_s"], zip(peaks))
            evaluation.save_csv(folder / "capture_peaks.csv", ["time_s"], zip(peaks + delay / fs))
            (folder / "meta.json").write_text(json.dumps(dict(sample_rate_hz=fs, samples=len(reference))))
            args = SimpleNamespace(
                metadata=folder / "meta.json", reference=folder / "reference.csv", reference_column="ecg_mv",
                reference_start=0., capture=folder / "capture.csv", signal_column="signal", delimiter=",",
                capture_fs=fs, time_column=None, lag_ms=None, alignment_seconds=10., max_lag=.5,
                scale=.5, offset=-.3, fit_map=False, reference_peaks=folder / "peaks.csv",
                capture_peaks=folder / "capture_peaks.csv", polarity="auto", prominence_mv=None,
                refractory_ms=200., edge_ms=200., match_ms=50., out=folder / "results", plot_seconds=5.)
            report = evaluation.run(args)
            self.assertAlmostEqual(report["alignment"]["lag_ms"], 50.)
            self.assertLess(report["waveform"]["rmse_mv"], 1e-12)
            self.assertEqual(report["r_peaks"]["matched"], len(peaks))
            self.assertLess(report["r_peaks"]["residual_timing_ms"]["mae"], 1e-10)
            self.assertTrue((args.out / "comparison.png").is_file())


if __name__ == "__main__":
    unittest.main()
