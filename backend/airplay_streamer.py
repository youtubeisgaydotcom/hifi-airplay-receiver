"""AirPlay / RAOP audio streamer bridging WASAPI loopback + HiFiDSP to HomePod."""

from __future__ import annotations

import asyncio
import logging
import struct
import time
from typing import Callable, Optional

import pyatv
from pyatv.interface import AppleTV, MediaMetadata

from .audio_capture import CHUNK_FRAMES, WasapiLoopbackCapture
from .discovery import AirPlayDiscovery
from .dsp import SAMPLE_RATE, HiFiDSP
from .live_source import LivePcmSource, install_live_source_support

logger = logging.getLogger(__name__)

SILENT_METERS = {
    "left_rms_db": -60.0,
    "right_rms_db": -60.0,
    "left_peak_db": -60.0,
    "right_peak_db": -60.0,
}


def build_streaming_wav_header(
    sample_rate: int = SAMPLE_RATE,
    channels: int = 2,
    bits_per_sample: int = 16,
) -> bytes:
    """Build a 44-byte RIFF/WAV header for continuous live PCM (kept as a utility, e.g. for recording)."""
    byte_rate = sample_rate * channels * bits_per_sample // 8
    block_align = channels * bits_per_sample // 8
    unknown_size = 0xFFFFFFFF
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        unknown_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        unknown_size,
    )


class AirPlayStreamer:
    """Manages an active AirPlay streaming session to a HomePod / Apple speaker."""

    def __init__(
        self,
        discovery: AirPlayDiscovery,
        capture: WasapiLoopbackCapture,
        dsp: HiFiDSP,
        on_telemetry: Optional[Callable[[dict], None]] = None,
    ) -> None:
        install_live_source_support()
        self.discovery = discovery
        self.capture = capture
        self.dsp = dsp
        self.on_telemetry = on_telemetry

        self._atv: Optional[AppleTV] = None
        self._source: Optional[LivePcmSource] = None
        self._stream_task: Optional[asyncio.Task] = None
        self._feeder_task: Optional[asyncio.Task] = None
        self._state: str = "STANDBY"  # STANDBY | CONNECTING | STREAMING | ERROR
        self._error: Optional[str] = None
        self._target_name: Optional[str] = None
        self._target_id: Optional[str] = None
        self._source_name: Optional[str] = None
        self._volume: float = 50.0
        self._low_latency: bool = False
        self._chunk_frames: int = CHUNK_FRAMES
        self._latest_meters: dict = dict(SILENT_METERS)

    def get_status(self) -> dict:
        return {
            "state": self._state,
            "error": self._error,
            "target_id": self._target_id,
            "target_name": self._target_name,
            "source_name": self._source_name,
            "volume": round(self._volume, 1),
            "low_latency": self._low_latency,
            "sample_rate": SAMPLE_RATE,
            "bit_depth": 16,
            "channels": 2,
            "meters": self._latest_meters,
            "underflows": self._source.underflows if self._source else 0,
        }

    async def connect(
        self,
        speaker_id: str,
        audio_device_index: Optional[int] = None,
        low_latency: bool = False,
    ) -> dict:
        """Connect to the HomePod and begin streaming Windows system audio."""
        await self.disconnect()

        cfg = self.discovery.get_config(speaker_id)
        if cfg is None:
            raise ValueError(f"Speaker '{speaker_id}' not found. Scan for speakers first.")

        self._state = "CONNECTING"
        self._error = None
        self._target_id = speaker_id
        self._target_name = cfg.name
        self._low_latency = bool(low_latency)
        self._chunk_frames = 352 if self._low_latency else CHUNK_FRAMES

        try:
            loop = asyncio.get_running_loop()
            self._atv = await pyatv.connect(cfg, loop)

            try:
                self._volume = float(self._atv.audio.volume)
            except Exception:
                pass

            source = self.capture.start(audio_device_index, chunk_frames=self._chunk_frames)
            self._source_name = source.name
            self.dsp.reset()

            if self._low_latency:
                self._source = LivePcmSource(
                    MediaMetadata(title="Windows System Audio", artist="Hi-Fi AirPlay Receiver"),
                    max_latency_s=0.08,
                    underflow_wait_s=0.008,
                    target_latency_frames=11025,
                )
            else:
                self._source = LivePcmSource(
                    MediaMetadata(title="Windows System Audio", artist="Hi-Fi AirPlay Receiver")
                )

            self._state = "STREAMING"
            self._feeder_task = asyncio.create_task(self._audio_feeder_loop(self._source), name="AudioFeeder")
            self._stream_task = asyncio.create_task(self._run_stream(self._source), name="AirPlayStream")
            logger.info("Streaming '%s' -> '%s'", self._source_name, self._target_name)
            return self.get_status()
        except Exception as exc:
            self._state = "ERROR"
            self._error = str(exc)
            await self.disconnect(preserve_error=True)
            raise

    async def disconnect(self, preserve_error: bool = False) -> dict:
        """Stop streaming and close the AirPlay connection."""
        if self._source is not None:
            await self._source.close()

        for task in (self._feeder_task, self._stream_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._feeder_task = None
        self._stream_task = None
        self._source = None

        self.capture.stop()

        if self._atv is not None:
            try:
                self._atv.close()
            except Exception:
                pass
            self._atv = None

        if not preserve_error:
            self._state = "STANDBY"
            self._error = None
        self._latest_meters = dict(SILENT_METERS)
        return self.get_status()

    async def set_volume(self, level: float) -> float:
        """Set HomePod volume (0.0 to 100.0)."""
        clamped = max(0.0, min(100.0, float(level)))
        self._volume = clamped
        if self._atv is not None:
            try:
                await self._atv.audio.set_volume(clamped)
            except Exception as exc:
                logger.warning("Failed to set AirPlay volume: %s", exc)
        return self._volume

    async def _audio_feeder_loop(self, live: LivePcmSource) -> None:
        """Drain WASAPI blocks, run HiFiDSP, and keep LivePcmSource topped up without timer-tick drift."""
        import numpy as np

        loop = asyncio.get_running_loop()
        target_buf_frames = (352 * 4) if self._low_latency else (CHUNK_FRAMES * 3)
        poll_interval = 0.008 if self._low_latency else 0.015
        try:
            while self._state == "STREAMING":
                blocks = self.capture.read_available()
                if blocks:
                    combined = np.concatenate(blocks, axis=0) if len(blocks) > 1 else blocks[0]
                    pcm_bytes, meters = await loop.run_in_executor(None, self.dsp.process, combined)
                    self._latest_meters = meters
                    live.write(pcm_bytes)
                else:
                    deficit = target_buf_frames - live.buffered_frames()
                    if deficit > 0:
                        silence = np.zeros((deficit, 2), dtype=np.float32)
                        pcm_bytes, meters = await loop.run_in_executor(None, self.dsp.process, silence)
                        self._latest_meters = meters
                        live.write(pcm_bytes)

                if self.on_telemetry:
                    self.on_telemetry(self.get_status())
                await asyncio.sleep(poll_interval)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Audio feeder loop error")
            self._state = "ERROR"
            self._error = str(exc)

    async def _run_stream(self, live: LivePcmSource) -> None:
        """Drive pyatv's RAOP sender until stopped or disconnected."""
        assert self._atv is not None
        try:
            await self._atv.stream.stream_file(live, metadata=await live.get_metadata())
            if self._state == "STREAMING":
                self._state = "ERROR"
                self._error = "AirPlay stream ended unexpectedly"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("AirPlay stream ended with error")
            self._state = "ERROR"
            self._error = str(exc)
