"""Real-time Hi-Fi DSP engine: 5-band biquad EQ, preamp, balance, soft limiter, and VU metering."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import numpy as np

SAMPLE_RATE = 44100
EQ_FREQUENCIES = [60.0, 230.0, 910.0, 3600.0, 14000.0]
EQ_Q = 1.0

EQ_PRESETS: Dict[str, List[float]] = {
    "Crisp & Clear": [1.0, -1.5, 0.5, 2.5, 3.0],
    "Flat": [0.0, 0.0, 0.0, 0.0, 0.0],
    "Warm": [3.5, 2.0, 0.0, -1.0, -1.5],
    "Bass Boost": [6.0, 3.5, 0.0, 0.0, 0.5],
    "Vocal": [-1.5, 0.0, 3.5, 3.0, 1.0],
    "Acoustic": [2.5, 1.0, 0.5, 2.0, 3.0],
}

DEFAULT_PRESET = "Crisp & Clear"
DEFAULT_PREAMP_DB = -1.5


@dataclass
class DSPConfig:
    """Thread-safe configuration snapshot for the Hi-Fi DSP stage."""

    preamp_db: float = 0.0
    balance: float = 0.0  # -1.0 (full left) to +1.0 (full right)
    bypass: bool = False
    bands_db: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0, 0.0])

    def clamped(self) -> "DSPConfig":
        bands = [max(-12.0, min(12.0, float(b))) for b in (self.bands_db + [0.0] * 5)[:5]]
        return DSPConfig(
            preamp_db=max(-12.0, min(12.0, float(self.preamp_db))),
            balance=max(-1.0, min(1.0, float(self.balance))),
            bypass=bool(self.bypass),
            bands_db=bands,
        )


@dataclass
class _BiquadBand:
    """Stereo Direct Form II Transposed biquad peaking EQ filter."""

    freq: float
    q: float = EQ_Q
    sample_rate: int = SAMPLE_RATE
    gain_db: float = 0.0

    # Normalized coefficients
    b0: float = 1.0
    b1: float = 0.0
    b2: float = 0.0
    a1: float = 0.0
    a2: float = 0.0

    # State per channel (L, R)
    z1_l: float = 0.0
    z2_l: float = 0.0
    z1_r: float = 0.0
    z2_r: float = 0.0

    def set_gain(self, gain_db: float) -> None:
        if abs(gain_db - self.gain_db) < 1e-4 and self.b0 != 1.0:
            return
        self.gain_db = gain_db
        if abs(gain_db) < 1e-3:
            self.b0, self.b1, self.b2, self.a1, self.a2 = 1.0, 0.0, 0.0, 0.0, 0.0
            return

        a = 10.0 ** (gain_db / 40.0)
        w0 = 2.0 * math.pi * self.freq / self.sample_rate
        cos_w0 = math.cos(w0)
        alpha = math.sin(w0) / (2.0 * self.q)

        b0 = 1.0 + alpha * a
        b1 = -2.0 * cos_w0
        b2 = 1.0 - alpha * a
        a0 = 1.0 + alpha / a
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha / a

        inv_a0 = 1.0 / a0
        self.b0 = b0 * inv_a0
        self.b1 = b1 * inv_a0
        self.b2 = b2 * inv_a0
        self.a1 = a1 * inv_a0
        self.a2 = a2 * inv_a0

    def reset_state(self) -> None:
        self.z1_l = self.z2_l = self.z1_r = self.z2_r = 0.0

    def process_block(self, left: np.ndarray, right: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        if abs(self.gain_db) < 1e-3:
            return left, right

        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        z1_l, z2_l = self.z1_l, self.z2_l
        z1_r, z2_r = self.z1_r, self.z2_r

        l_list = left.tolist()
        r_list = right.tolist()
        out_l = [0.0] * len(l_list)
        out_r = [0.0] * len(r_list)

        for i, (xl, xr) in enumerate(zip(l_list, r_list)):
            yl = b0 * xl + z1_l
            z1_l = b1 * xl - a1 * yl + z2_l
            z2_l = b2 * xl - a2 * yl
            out_l[i] = yl

            yr = b0 * xr + z1_r
            z1_r = b1 * xr - a1 * yr + z2_r
            z2_r = b2 * xr - a2 * yr
            out_r[i] = yr

        self.z1_l, self.z2_l = z1_l, z2_l
        self.z1_r, self.z2_r = z1_r, z2_r
        return np.asarray(out_l, dtype=np.float32), np.asarray(out_r, dtype=np.float32)


def _linear_to_dbfs(val: float, floor_db: float = -60.0) -> float:
    if val <= 1e-6:
        return floor_db
    db = 20.0 * math.log10(val)
    return max(floor_db, min(3.0, db))


class HiFiDSP:
    """Real-time stereo Hi-Fi DSP processor for 44.1 kHz float32 audio blocks."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, initial_config: DSPConfig | None = None) -> None:
        self.sample_rate = sample_rate
        self._lock = threading.Lock()
        self._config = DSPConfig()
        self._bands = [_BiquadBand(freq=f, sample_rate=sample_rate) for f in EQ_FREQUENCIES]
        if initial_config is not None:
            self.update_config(initial_config)

    def get_config(self) -> DSPConfig:
        with self._lock:
            return DSPConfig(
                preamp_db=self._config.preamp_db,
                balance=self._config.balance,
                bypass=self._config.bypass,
                bands_db=list(self._config.bands_db),
            )

    def update_config(self, config: DSPConfig) -> DSPConfig:
        clamped = config.clamped()
        with self._lock:
            self._config = clamped
            for band, gain in zip(self._bands, clamped.bands_db):
                band.set_gain(gain)
            return DSPConfig(
                preamp_db=clamped.preamp_db,
                balance=clamped.balance,
                bypass=clamped.bypass,
                bands_db=list(clamped.bands_db),
            )

    def reset(self) -> None:
        with self._lock:
            for band in self._bands:
                band.reset_state()

    def process(self, stereo_frames: np.ndarray) -> Tuple[bytes, dict]:
        """Process a (N, 2) float32 array in [-1, 1] and return (int16 PCM bytes, meter telemetry)."""
        if stereo_frames.size == 0:
            return b"", {"left_rms_db": -60.0, "right_rms_db": -60.0, "left_peak_db": -60.0, "right_peak_db": -60.0}

        left = stereo_frames[:, 0].astype(np.float32, copy=False)
        right = stereo_frames[:, 1].astype(np.float32, copy=False)

        with self._lock:
            cfg = self._config
            if not cfg.bypass:
                if abs(cfg.preamp_db) > 1e-3:
                    preamp_lin = 10.0 ** (cfg.preamp_db / 20.0)
                    left = left * preamp_lin
                    right = right * preamp_lin

                for band in self._bands:
                    left, right = band.process_block(left, right)

                if abs(cfg.balance) > 1e-3:
                    # Attenuate opposite channel smoothly
                    l_gain = 1.0 - max(0.0, cfg.balance)
                    r_gain = 1.0 - max(0.0, -cfg.balance)
                    left = left * l_gain
                    right = right * r_gain

        # Soft-clip limiter above 0.90 to prevent harsh digital clipping
        left = np.where(np.abs(left) > 0.90, np.tanh(left), left)
        right = np.where(np.abs(right) > 0.90, np.tanh(right), right)

        # Compute VU meter telemetry
        l_rms = float(np.sqrt(np.mean(left * left)))
        r_rms = float(np.sqrt(np.mean(right * right)))
        l_peak = float(np.max(np.abs(left)))
        r_peak = float(np.max(np.abs(right)))

        meters = {
            "left_rms_db": round(_linear_to_dbfs(l_rms), 2),
            "right_rms_db": round(_linear_to_dbfs(r_rms), 2),
            "left_peak_db": round(_linear_to_dbfs(l_peak), 2),
            "right_peak_db": round(_linear_to_dbfs(r_peak), 2),
        }

        # Interleave and convert to 16-bit little-endian PCM
        interleaved = np.empty((left.shape[0], 2), dtype=np.float32)
        interleaved[:, 0] = left
        interleaved[:, 1] = right
        pcm_int16 = np.clip(interleaved * 32767.0, -32768.0, 32767.0).astype("<i2")
        return pcm_int16.tobytes(), meters
