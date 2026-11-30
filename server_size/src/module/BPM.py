"""Standalone CPU SWT/SepConv R-peak detector for ECG sampled at 360 Hz.

Usage: detector = APP_SWT_SepConv(); peaks = detector.infer(ecg)
Input is one ECG lead; output indices are local to each input window.
This module does not maintain a streaming buffer or resample the input.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pywt
from scipy import signal
import torch

METHOD = "SWT_SepConv_model"
MODEL_SOURCE = Path(__file__).resolve().parents[2] / "external" / "ECG_peak_detection"


def _load_source(path, name):
    if not path.is_file():
        raise FileNotFoundError(f"Missing {path}; initialize the ECG_peak_detection submodule")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    exec(compile(path.read_bytes(),str(path),"exec"),module.__dict__)
    return module


class APP_SWT_SepConv:
    """Reuse one pretrained model for independent windows of ECG at 360 Hz.

    Input must be finite and one-dimensional, with at least 2560 samples for
    level-9 db3 preprocessing. No amplitude unit conversion is performed.
    """

    sample_rate = 360
    min_samples = 2560
    block_size = 2048

    def __init__(self, source=None, weights=None):
        source = Path(source) if source is not None else MODEL_SOURCE
        weights = Path(weights) if weights is not None else source / "model" / "trained_model.pt"
        if not weights.is_file():
            raise FileNotFoundError(f"Model weights not found: {weights}")
        architecture = _load_source(source / "utils" / "sep_conv.py", "_bpm_swt_arch")
        self._localizer_cls = _load_source(
            source / "utils" / "localizer.py", "_bpm_swt_localizer"
        ).Localizer
        self.model = architecture.Sep_conv_detector(n_channel=2, atrous_rate=[1, 3, 6, 9])
        self.model.load_state_dict(
            torch.load(weights, map_location="cpu", weights_only=True), strict=True
        )
        self.model.eval().requires_grad_(False)

    @classmethod
    def swt_features(cls, ecg):
        """Apply db3 baseline removal, 40 Hz low-pass and two SWT features."""
        x = np.asarray(ecg, dtype=np.float64)
        if x.ndim != 1 or x.size < cls.min_samples:
            raise ValueError(f"ECG must be a 1-D array with at least {cls.min_samples} samples at 360 Hz")
        if not np.isfinite(x).all():
            raise ValueError("ECG must contain only finite values")
        coeffs = pywt.wavedec(x, "db3", level=9)
        coeffs[0] = np.zeros_like(coeffs[0])
        x = pywt.waverec(coeffs, "db3")[:len(x)]
        sos = signal.butter(5, 40, btype="low", fs=cls.sample_rate, output="sos")
        y = signal.sosfilt(sos, x)
        y = signal.sosfilt(sos, y[::-1])[::-1]
        pad = -len(y) % 16
        padded = np.pad(y, (0, pad), mode="edge") if pad else y
        coeffs = pywt.swt(padded, "sym4", level=4, trim_approx=True)
        coeffs.reverse()
        wave = coeffs[3][:len(y)]
        diff = np.diff(y, append=y[-1])

        def normalize(values):
            rms = np.sqrt(np.mean(values ** 2))
            return values / rms / 16 if rms else values

        return np.stack((normalize(wave), normalize(diff)), axis=1).astype(np.float32)

    def predict_proba(self, ecg):
        """Return one probability per input sample using padded 2048-sample blocks."""
        features = self.swt_features(ecg)
        outputs = np.empty(len(features), dtype=np.float32)
        with torch.inference_mode():
            for start in range(0, len(features), self.block_size):
                stop = min(start + self.block_size, len(features))
                chunk = features[start:stop]
                if len(chunk) < self.block_size:
                    chunk = np.pad(chunk, ((0, self.block_size - len(chunk)), (0, 0)))
                tensor = torch.from_numpy(np.ascontiguousarray(chunk.T[None]))
                logits = self.model(tensor).reshape(-1)
                outputs[start:stop] = torch.sigmoid(logits[:stop-start]).numpy()
        return outputs

    def infer(self, ecg):
        """Return R-peak sample indices as an integer NumPy array."""
        probabilities = self.predict_proba(ecg)
        localizer = self._localizer_cls(
            np.empty(0, dtype=np.int64), probabilities,
            np.zeros(len(probabilities), dtype=np.uint8),
        )
        localizer.find_peak()
        return localizer.list_peak

    def bpm(self, ecg):
        """Return median RR heart rate, or None if fewer than two peaks exist."""
        peaks = self.infer(ecg)
        if len(peaks) < 2:
            return None
        return float(60 * self.sample_rate / np.median(np.diff(peaks)))

    @classmethod
    def load(cls, source=None, weights=None):
        """Create a reusable, callable detector instance."""
        return cls(source=source, weights=weights)

    __call__ = infer

if __name__ == "__main__":
    uut = APP_SWT_SepConv()
    # Dummy containt a full ECG sample for one inference:
    # Hz = 
    # sample = 
    # length = (s) 
    dummy = []
    uut.infer(dummy) 