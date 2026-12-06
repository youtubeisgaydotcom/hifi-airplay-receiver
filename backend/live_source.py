"""Live raw-PCM AudioSource for pyatv's RAOP sender.

pyatv's ``stream_file`` normally decodes its input with miniaudio after first scanning it
for metadata and seeking back. A never-ending live stream can't be rewound like that, so
decoding fails. Our audio is already 44.1 kHz / 16-bit / stereo PCM, so this source hands
frames straight to the RAOP sender with no decoding at all.
"""

from __future__ import annotations

import asyncio
import threading

from pyatv.interface import MediaMetadata
from pyatv.protocols import raop as _raop
from pyatv.protocols.raop.audio_source import AudioSource, _to_audio_samples
from pyatv.protocols.raop.stream_client import StreamClient

from .dsp import SAMPLE_RATE

CHANNELS = 2
SAMPLE_SIZE = 2  # bytes (16-bit)
BYTES_PER_FRAME = CHANNELS * SAMPLE_SIZE


class LivePcmSource(AudioSource):
    """Thread-safe FIFO of little-endian s16 stereo PCM that the RAOP sender pulls from."""

    def __init__(
        self,
        metadata: MediaMetadata,
        max_latency_s: float = 0.35,
        underflow_wait_s: float = 0.02,
        target_latency_frames: int | None = None,
    ) -> None:
        self._metadata = metadata
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._max_bytes = int(max_latency_s * SAMPLE_RATE) * BYTES_PER_FRAME
        self._underflow_wait_s = underflow_wait_s
        self.target_latency_frames = target_latency_frames
        self._closed = False
        self.underflows = 0
        self.dropped_bytes = 0

    def write(self, pcm: bytes) -> None:
        """Append PCM produced by the DSP. Drops the oldest audio if latency would exceed the cap."""
        if self._closed or not pcm:
            return
        with self._lock:
            self._buf += pcm
            overflow = len(self._buf) - self._max_bytes
            if overflow > 0:
                overflow -= overflow % BYTES_PER_FRAME
                del self._buf[:overflow]
                self.dropped_bytes += overflow

    def buffered_frames(self) -> int:
        with self._lock:
            return len(self._buf) // BYTES_PER_FRAME

    async def close(self) -> None:
        self._closed = True

    async def readframes(self, nframes: int) -> bytes:
        if self._closed:
            return AudioSource.NO_FRAMES
        want = nframes * BYTES_PER_FRAME
        with self._lock:
            have = len(self._buf)
        if have < want:
            # Give the capture thread a moment to catch up before padding with silence.
            await asyncio.sleep(self._underflow_wait_s)
        with self._lock:
            chunk = bytes(self._buf[:want])
            del self._buf[: len(chunk)]
        if len(chunk) < want:
            self.underflows += 1
            chunk += b"\x00" * (want - len(chunk))
        return _to_audio_samples(chunk)

    async def get_metadata(self) -> MediaMetadata:
        return self._metadata

    @property
    def sample_rate(self) -> int:
        return SAMPLE_RATE

    @property
    def channels(self) -> int:
        return CHANNELS

    @property
    def sample_size(self) -> int:
        return SAMPLE_SIZE

    @property
    def duration(self) -> int:
        return 0


_installed = False


def install_live_source_support() -> None:
    """Let ``atv.stream.stream_file`` accept a ready-made AudioSource (used as-is, no decoding)
    and honor ``LivePcmSource.target_latency_frames`` when specified."""
    global _installed
    if _installed:
        return
    original_open_source = _raop.open_source
    original_send_audio = StreamClient.send_audio

    async def open_source(source, sample_rate, channels, sample_size):
        if isinstance(source, AudioSource):
            return source
        return await original_open_source(source, sample_rate, channels, sample_size)

    async def send_audio(self, source, metadata=None, /, volume=None):
        if isinstance(source, LivePcmSource) and source.target_latency_frames is not None:
            orig_reset = self.context.reset

            def _low_latency_reset():
                orig_reset()
                self.context.latency = source.target_latency_frames

            self.context.reset = _low_latency_reset
            try:
                if metadata is None:
                    return await original_send_audio(self, source, volume=volume)
                return await original_send_audio(self, source, metadata, volume=volume)
            finally:
                self.context.reset = orig_reset

        if metadata is None:
            return await original_send_audio(self, source, volume=volume)
        return await original_send_audio(self, source, metadata, volume=volume)

    _raop.open_source = open_source
    StreamClient.send_audio = send_audio
    _installed = True
