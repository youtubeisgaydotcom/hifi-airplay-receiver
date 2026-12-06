import struct

import numpy as np
import pytest

from backend.airplay_streamer import build_streaming_wav_header
from backend.audio_capture import _resample_stereo
from backend.dsp import SAMPLE_RATE, DSPConfig, HiFiDSP, _linear_to_dbfs


def sine(freq, amp=0.5, n=4096, sr=SAMPLE_RATE):
    t = np.arange(n) / sr
    s = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.column_stack((s, s))


def pcm_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32).reshape(-1, 2) / 32767.0


def rms(x):
    return float(np.sqrt(np.mean(x * x)))


def test_flat_eq_is_unity_passthrough():
    dsp = HiFiDSP()
    src = sine(1000)
    pcm, _ = dsp.process(src)
    out = pcm_to_float(pcm)
    assert out.shape == src.shape
    assert np.max(np.abs(out - src)) < 1e-3


def test_band_boost_increases_level_at_band_frequency():
    dsp = HiFiDSP()
    cfg = DSPConfig(bands_db=[0, 0, 0, 0, 0])
    cfg.bands_db[0] = 6.0  # 60 Hz +6 dB
    dsp.update_config(cfg)
    src = sine(60, amp=0.2, n=SAMPLE_RATE // 2)
    out = pcm_to_float(dsp.process(src)[0])
    gain_db = 20 * np.log10(rms(out[2000:, 0]) / rms(src[2000:, 0]))
    assert 5.0 < gain_db < 7.0


def test_band_boost_leaves_distant_frequencies_mostly_alone():
    dsp = HiFiDSP()
    dsp.update_config(DSPConfig(bands_db=[6.0, 0, 0, 0, 0]))
    src = sine(10000, amp=0.2, n=8192)
    out = pcm_to_float(dsp.process(src)[0])
    gain_db = 20 * np.log10(rms(out[1000:, 0]) / rms(src[1000:, 0]))
    assert abs(gain_db) < 0.5


def test_preamp_gain():
    dsp = HiFiDSP()
    dsp.update_config(DSPConfig(preamp_db=-6.0))
    src = sine(1000, amp=0.5)
    out = pcm_to_float(dsp.process(src)[0])
    assert rms(out) / rms(src) == pytest.approx(10 ** (-6 / 20), rel=0.01)


def test_bypass_ignores_eq_and_preamp():
    dsp = HiFiDSP()
    dsp.update_config(DSPConfig(preamp_db=-12, bands_db=[12] * 5, bypass=True))
    src = sine(1000, amp=0.3)
    out = pcm_to_float(dsp.process(src)[0])
    assert np.max(np.abs(out - src)) < 1e-3


def test_balance_full_right_mutes_left():
    dsp = HiFiDSP()
    dsp.update_config(DSPConfig(balance=1.0))
    out = pcm_to_float(dsp.process(sine(1000, amp=0.5))[0])
    assert rms(out[:, 0]) < 1e-4
    assert rms(out[:, 1]) > 0.3


def test_limiter_prevents_clipping():
    dsp = HiFiDSP()
    dsp.update_config(DSPConfig(preamp_db=12.0))
    out = pcm_to_float(dsp.process(sine(1000, amp=0.9))[0])
    assert np.max(np.abs(out)) <= 1.0


def test_config_is_clamped():
    dsp = HiFiDSP()
    cfg = dsp.update_config(DSPConfig(preamp_db=40, balance=-5, bands_db=[99, -99, 0, 0, 0]))
    assert cfg.preamp_db == 12.0
    assert cfg.balance == -1.0
    assert cfg.bands_db[:2] == [12.0, -12.0]


def test_meters_report_expected_dbfs():
    dsp = HiFiDSP()
    _, meters = dsp.process(sine(1000, amp=0.5))
    # Sine RMS = amp/sqrt(2) -> -9.03 dBFS; peak -6.02 dBFS
    assert meters["left_rms_db"] == pytest.approx(-9.03, abs=0.1)
    assert meters["left_peak_db"] == pytest.approx(-6.02, abs=0.1)
    _, silent = dsp.process(np.zeros((1024, 2), dtype=np.float32))
    assert silent["left_rms_db"] == -60.0


def test_linear_to_dbfs_floor():
    assert _linear_to_dbfs(0.0) == -60.0
    assert _linear_to_dbfs(1.0) == pytest.approx(0.0)


def test_resample_48k_to_44k():
    src = sine(1000, n=4800, sr=48000)
    out = _resample_stereo(src, 48000, 44100)
    assert out.shape == (4410, 2)


def test_wav_header():
    header = build_streaming_wav_header()
    assert len(header) == 44
    riff, _, wave, fmt, _, tag, ch, sr, br, ba, bps, data, _ = struct.unpack("<4sI4s4sIHHIIHH4sI", header)
    assert (riff, wave, fmt, data) == (b"RIFF", b"WAVE", b"fmt ", b"data")
    assert (tag, ch, sr, bps) == (1, 2, 44100, 16)
    assert br == 44100 * 4 and ba == 4
