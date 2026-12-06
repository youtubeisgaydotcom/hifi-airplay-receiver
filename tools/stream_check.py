"""End-to-end AirPlay check: connect to the first speaker found, stream ~6 s, report state, disconnect."""

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.airplay_streamer import AirPlayStreamer
from backend.audio_capture import WasapiLoopbackCapture
from backend.discovery import AirPlayDiscovery
from backend.dsp import HiFiDSP


async def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    discovery = AirPlayDiscovery()
    speakers = await discovery.scan(timeout=5)
    if not speakers:
        print("No speakers found")
        return
    sp = speakers[0]
    streamer = AirPlayStreamer(discovery, WasapiLoopbackCapture(), HiFiDSP())
    low_latency = "--low-latency" in sys.argv
    print(f"Connecting to {sp.name} ({sp.address}) low_latency={low_latency}...")
    status = await streamer.connect(sp.identifier, low_latency=low_latency)
    print(f"State after connect: {status['state']} | source: {status['source_name']} | volume: {status['volume']}")
    for i in range(6):
        await asyncio.sleep(1)
        s = streamer.get_status()
        print(f"  t+{i + 1}s state={s['state']} error={s['error']} underflows={s['underflows']} meters L={s['meters']['left_rms_db']} R={s['meters']['right_rms_db']}")
    final = await streamer.disconnect()
    print(f"Disconnected: {final['state']}")


if __name__ == "__main__":
    asyncio.run(main())
