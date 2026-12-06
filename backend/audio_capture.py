"""Windows WASAPI loopback audio capture via PyAudioWPatch."""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from typing import List, Optional

import numpy as np

from .dsp import SAMPLE_RATE

logger = logging.getLogger(__name__)

CHUNK_FRAMES = 1024


@dataclass
class AudioDeviceInfo:
    """Represents a Windows WASAPI loopback audio source."""

    index: int
    name: str
    channels: int
    sample_rate: int
    is_default: bool = False

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "name": self.name,
            "channels": self.channels,
            "sample_rate": self.sample_rate,
            "is_default": self.is_default,
        }


def _resample_stereo(frames: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample (N, 2) float32 audio from src_rate to dst_rate using linear interpolation."""
    if src_rate == dst_rate or frames.shape[0] == 0:
        return frames
    src_len = frames.shape[0]
    dst_len = max(1, int(round(src_len * dst_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, src_len, endpoint=False)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
    left = np.interp(x_new, x_old, frames[:, 0]).astype(np.float32)
    right = np.interp(x_new, x_old, frames[:, 1]).astype(np.float32)
    return np.column_stack((left, right))


class WasapiLoopbackCapture:
    """Captures live Windows system audio in a background thread at 44.1 kHz stereo float32."""

    def __init__(self, max_queue_blocks: int = 32) -> None:
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=max_queue_blocks)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active_device: Optional[AudioDeviceInfo] = None

    @staticmethod
    def list_devices() -> List[AudioDeviceInfo]:
        """List all available WASAPI loopback devices on Windows."""
        import pyaudiowpatch as pyaudio

        devices: List[AudioDeviceInfo] = []
        p = pyaudio.PyAudio()
        try:
            default_index = -1
            try:
                default_index = int(p.get_default_wasapi_loopback()["index"])
            except (OSError, LookupError, TypeError):
                pass

            for dev in p.get_loopback_device_info_generator():
                name = str(dev.get("name", "Unknown Device"))
                is_default = int(dev["index"]) == default_index
                devices.append(
                    AudioDeviceInfo(
                        index=int(dev["index"]),
                        name=name,
                        channels=max(1, int(dev.get("maxInputChannels", 2))),
                        sample_rate=int(dev.get("defaultSampleRate", SAMPLE_RATE)),
                        is_default=is_default,
                    )
                )
        finally:
            p.terminate()
        return devices

    @property
    def active_device(self) -> Optional[AudioDeviceInfo]:
        return self._active_device

    def start(self, device_index: Optional[int] = None, chunk_frames: int = CHUNK_FRAMES) -> AudioDeviceInfo:
        """Start capturing from the specified loopback device index (or system default)."""
        self.stop()
        devices = self.list_devices()
        if not devices:
            raise RuntimeError("No Windows WASAPI loopback audio devices found.")

        selected: Optional[AudioDeviceInfo] = None
        if device_index is not None:
            selected = next((d for d in devices if d.index == device_index), None)
        if selected is None:
            selected = next((d for d in devices if d.is_default), devices[0])

        self._active_device = selected
        self._stop_event.clear()
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

        self._thread = threading.Thread(
            target=self._capture_loop,
            args=(selected, max(128, int(chunk_frames))),
            name="WasapiLoopbackCapture",
            daemon=True,
        )
        self._thread.start()
        return selected

    def stop(self) -> None:
        """Stop the background capture thread."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._active_device = None

    def read_available(self) -> list[np.ndarray]:
        """Drain all currently queued 44.1 kHz stereo float32 blocks without blocking."""
        blocks: list[np.ndarray] = []
        while True:
            try:
                blocks.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return blocks

    def read_block(self, timeout: float = 0.05, frames: int = CHUNK_FRAMES) -> np.ndarray:
        """Read the next 44.1 kHz stereo float32 block, or return silence immediately if empty."""
        try:
            if timeout <= 0.0:
                return self._queue.get_nowait()
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return np.zeros((frames, 2), dtype=np.float32)

    def _capture_loop(self, device: AudioDeviceInfo, chunk_frames: int = CHUNK_FRAMES) -> None:
        import pyaudiowpatch as pyaudio

        p = pyaudio.PyAudio()
        stream = None
        try:
            src_channels = device.channels
            src_rate = device.sample_rate
            stream = p.open(
                format=pyaudio.paInt16,
                channels=src_channels,
                rate=src_rate,
                input=True,
                input_device_index=device.index,
                frames_per_buffer=chunk_frames,
            )
            logger.info("Started WASAPI loopback capture on %s (%d Hz, %d ch, %d frames)", device.name, src_rate, src_channels, chunk_frames)

            while not self._stop_event.is_set():
                raw = stream.read(chunk_frames, exception_on_overflow=False)
                samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                if src_channels == 1:
                    stereo = np.column_stack((samples, samples))
                else:
                    reshaped = samples.reshape(-1, src_channels)
                    stereo = reshaped[:, :2]

                if src_rate != SAMPLE_RATE:
                    stereo = _resample_stereo(stereo, src_rate, SAMPLE_RATE)

                if self._queue.full():
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        pass
                self._queue.put_nowait(stereo)
        except Exception:
            logger.exception("WASAPI loopback capture error")
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            p.terminate()
