"""Standalone adapter checks against the vendored model weights."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.module.BPM import APP_SWT_SepConv


@pytest.fixture(scope="module")
def detector():
    return APP_SWT_SepConv()


@pytest.mark.parametrize("length", [2560, 3601, 4096])
def test_real_weights_and_partial_block(detector, length):
    ecg = np.sin(2 * np.pi * np.arange(length) / 360)
    probabilities = detector.predict_proba(ecg)
    assert probabilities.shape == (length,)
    assert np.isfinite(probabilities).all()
    assert ((probabilities >= 0) & (probabilities <= 1)).all()
    peaks = detector.infer(ecg)
    assert peaks.ndim == 1 and peaks.dtype.kind in "iu"
    assert ((peaks >= 0) & (peaks < length)).all()
    assert (np.diff(peaks) > 0).all()


def test_flat_ecg_features_are_finite():
    features = APP_SWT_SepConv.swt_features(np.zeros(3600))
    assert features.shape == (3600, 2)
    assert np.isfinite(features).all()


@pytest.mark.parametrize("ecg", [[], np.zeros(100), np.zeros((3600, 2)),
                                 np.full(3600, np.nan), np.full(3600, np.inf)])
def test_invalid_input(ecg):
    with pytest.raises(ValueError):
        APP_SWT_SepConv.swt_features(ecg)


@pytest.mark.parametrize("peaks, expected", [
    ([], None), ([360], None), ([0, 360, 720, 1080], 60),
    ([0, 288, 576, 1152], 75),
])
def test_bpm_uses_median_rr(detector, monkeypatch, peaks, expected):
    monkeypatch.setattr(detector, "infer", lambda ecg: np.asarray(peaks, dtype=np.int64))
    assert detector.bpm(np.zeros(3600)) == expected


def test_missing_weights_has_clear_error():
    with pytest.raises(FileNotFoundError, match="Model weights not found"):
        APP_SWT_SepConv(weights=Path(__file__).with_suffix(".missing.pt"))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
