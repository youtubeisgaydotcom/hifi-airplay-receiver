"""Hardware smoke check: DSP throughput, WASAPI loopback devices + 1 s capture, HomePod scan."""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from backend.audio_capture import WasapiLoopbackCapture
from backend.discovery import AirPlayDiscovery
from backend.dsp import DSPConfig, HiFiDSP


def bench_dsp() -> None:
    dsp = HiFiDSP()
    dsp.update_config(DSPConfig(preamp_db=2, bands_db=[4, 2, -1, 3, 2], balance=0.1))
    block = (np.random.rand(1024, 2).astype(np.float32) - 0.5) * 0.5
    n = 100
    t0 = time.perf_counter()
    for _ in range(n):
        dsp.process(block)
    per_block_ms = (time.perf_counter() - t0) / n * 1000
    budget_ms = 1024 / 44100 * 1000
    print(f"DSP: {per_block_ms:.2f} ms per 1024-frame block (real-time budget {budget_ms:.2f} ms, "
          f"load {per_block_ms / budget_ms * 100:.0f}%)")


def check_capture() -> None:
    devices = WasapiLoopbackCapture.list_devices()
    print(f"WASAPI loopback devices: {len(devices)}")
    for d in devices:
        print(f"  [{d.index}] {d.name} ({d.sample_rate} Hz, {d.channels} ch){' *default*' if d.is_default else ''}")
    if not devices:
        return
    cap = WasapiLoopbackCapture()
    dev = cap.start()
    blocks = [cap.read_block(timeout=0.1) for _ in range(43)]
    cap.stop()
    peak = max(float(np.max(np.abs(b))) for b in blocks)
    print(f"Captured 1 s from '{dev.name}': {sum(len(b) for b in blocks)} frames, peak {peak:.3f}")


async def scan() -> None:
    devices = await AirPlayDiscovery().scan(timeout=5)
    print(f"AirPlay speakers found: {len(devices)}")
    for d in devices:
        print(f"  {d.name} | {d.model} | {d.address} | pairing={d.requires_pairing} | {d.protocols}")


if __name__ == "__main__":
    bench_dsp()
    check_capture()
    asyncio.run(scan())
