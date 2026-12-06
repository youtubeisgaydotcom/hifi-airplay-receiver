import array
import asyncio
import sys

from pyatv.interface import MediaMetadata
from pyatv.protocols import raop
from pyatv.protocols.raop.audio_source import AudioSource

from backend.live_source import BYTES_PER_FRAME, LivePcmSource, install_live_source_support


def run(coro):
    return asyncio.run(coro)


def _le_frames(n, value=1000):
    return array.array("h", [value] * (n * 2)).tobytes()


def _as_native(raw: bytes) -> list:
    # pyatv byteswaps s16 on little-endian hosts; undo it to compare values
    a = array.array("h", raw)
    if sys.byteorder == "little":
        a.byteswap()
    return a.tolist()


def test_reads_written_pcm_in_pyatv_byte_order():
    src = LivePcmSource(MediaMetadata(title="t"))
    src.write(_le_frames(352, 1234))
    out = run(src.readframes(352))
    assert len(out) == 352 * BYTES_PER_FRAME
    assert set(_as_native(out)) == {1234}


def test_underflow_pads_with_silence_instead_of_ending_stream():
    src = LivePcmSource(MediaMetadata(), underflow_wait_s=0.0)
    src.write(_le_frames(100, 500))
    out = _as_native(run(src.readframes(352)))
    assert len(out) == 352 * 2
    assert out[:200] == [500] * 200 and set(out[200:]) == {0}
    assert src.underflows == 1


def test_latency_cap_drops_oldest_audio():
    src = LivePcmSource(MediaMetadata(), max_latency_s=0.01)  # 441 frames
    src.write(_le_frames(441, 1))
    src.write(_le_frames(441, 2))
    assert src.buffered_frames() == 441
    assert set(_as_native(run(src.readframes(441)))) == {2}


def test_closed_source_ends_stream():
    src = LivePcmSource(MediaMetadata())
    run(src.close())
    assert run(src.readframes(352)) == AudioSource.NO_FRAMES


def test_open_source_shim_passes_audio_sources_through():
    install_live_source_support()
    src = LivePcmSource(MediaMetadata())
    assert run(raop.open_source(src, 44100, 2, 2)) is src
