"""FastAPI server exposing the Hi-Fi Receiver REST API, WebSocket telemetry, and UI."""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .airplay_streamer import AirPlayStreamer
from .audio_capture import WasapiLoopbackCapture
from .discovery import AirPlayDiscovery
from .dsp import DEFAULT_PREAMP_DB, DEFAULT_PRESET, EQ_FREQUENCIES, EQ_PRESETS, DSPConfig, HiFiDSP

logger = logging.getLogger(__name__)

FRONTEND_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "frontend"


class ConnectRequest(BaseModel):
    speaker_id: str
    audio_device_index: Optional[int] = None
    low_latency: bool = False


class PairStartRequest(BaseModel):
    speaker_id: str


class PairFinishRequest(BaseModel):
    speaker_id: str
    pin: str = Field(min_length=1, max_length=8)


class VolumeRequest(BaseModel):
    level: float = Field(ge=0.0, le=100.0)


class DSPRequest(BaseModel):
    preamp_db: Optional[float] = None
    balance: Optional[float] = None
    bypass: Optional[bool] = None
    bands_db: Optional[List[float]] = None
    preset: Optional[str] = None


def _dsp_to_dict(cfg: DSPConfig) -> dict:
    return {
        "preamp_db": cfg.preamp_db,
        "balance": cfg.balance,
        "bypass": cfg.bypass,
        "bands_db": cfg.bands_db,
        "frequencies": EQ_FREQUENCIES,
        "presets": list(EQ_PRESETS.keys()),
    }


def create_app(
    discovery: Optional[AirPlayDiscovery] = None,
    capture: Optional[WasapiLoopbackCapture] = None,
    dsp: Optional[HiFiDSP] = None,
    streamer: Optional[AirPlayStreamer] = None,
) -> FastAPI:
    """Build the FastAPI app. Dependencies are injectable for testing."""
    discovery = discovery or AirPlayDiscovery()
    capture = capture or WasapiLoopbackCapture()
    if dsp is None:
        dsp = HiFiDSP(
            initial_config=DSPConfig(
                preamp_db=DEFAULT_PREAMP_DB,
                bands_db=list(EQ_PRESETS[DEFAULT_PRESET]),
            )
        )
    streamer = streamer or AirPlayStreamer(discovery, capture, dsp)

    app = FastAPI(title="Hi-Fi AirPlay Receiver")
    app.state.discovery = discovery
    app.state.capture = capture
    app.state.dsp = dsp
    app.state.streamer = streamer

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True}

    @app.get("/api/status")
    async def status() -> dict:
        return streamer.get_status()

    @app.get("/api/devices/airplay")
    async def list_speakers(timeout: float = 4.0) -> dict:
        try:
            devices = await discovery.scan(timeout=timeout)
        except Exception as exc:
            logger.exception("AirPlay scan failed")
            raise HTTPException(status_code=500, detail=f"Scan failed: {exc}") from exc
        return {"devices": [d.to_dict() for d in devices]}

    @app.get("/api/devices/audio")
    async def list_audio_sources() -> dict:
        try:
            devices = await asyncio.to_thread(capture.list_devices)
        except Exception as exc:
            logger.exception("Listing WASAPI devices failed")
            raise HTTPException(status_code=500, detail=f"Audio device query failed: {exc}") from exc
        return {"devices": [d.to_dict() for d in devices]}

    @app.post("/api/connect")
    async def connect(req: ConnectRequest) -> dict:
        try:
            return await streamer.connect(req.speaker_id, req.audio_device_index, low_latency=req.low_latency)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Connect failed")
            raise HTTPException(status_code=502, detail=f"Could not connect: {exc}") from exc

    @app.post("/api/disconnect")
    async def disconnect() -> dict:
        return await streamer.disconnect()

    @app.post("/api/pair/start")
    async def pair_start(req: PairStartRequest) -> dict:
        try:
            return await discovery.start_pairing(req.speaker_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Pairing start failed")
            raise HTTPException(status_code=502, detail=f"Pairing failed: {exc}") from exc

    @app.post("/api/pair/finish")
    async def pair_finish(req: PairFinishRequest) -> dict:
        try:
            return await discovery.finish_pairing(req.speaker_id, req.pin)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Pairing finish failed")
            raise HTTPException(status_code=502, detail=f"Pairing failed: {exc}") from exc

    @app.post("/api/volume")
    async def set_volume(req: VolumeRequest) -> dict:
        level = await streamer.set_volume(req.level)
        return {"volume": level}

    @app.get("/api/dsp")
    async def get_dsp() -> dict:
        return _dsp_to_dict(dsp.get_config())

    @app.post("/api/dsp")
    async def update_dsp(req: DSPRequest) -> dict:
        cfg = dsp.get_config()
        if req.preset is not None:
            if req.preset not in EQ_PRESETS:
                raise HTTPException(status_code=400, detail=f"Unknown preset '{req.preset}'")
            cfg.bands_db = list(EQ_PRESETS[req.preset])
        if req.bands_db is not None:
            if len(req.bands_db) != len(EQ_FREQUENCIES):
                raise HTTPException(status_code=400, detail="bands_db must have 5 values")
            cfg.bands_db = list(req.bands_db)
        if req.preamp_db is not None:
            cfg.preamp_db = req.preamp_db
        if req.balance is not None:
            cfg.balance = req.balance
        if req.bypass is not None:
            cfg.bypass = req.bypass
        return _dsp_to_dict(dsp.update_config(cfg))

    @app.websocket("/ws/telemetry")
    async def telemetry(ws: WebSocket) -> None:
        await ws.accept()

        async def _watch_disconnect() -> None:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return

        watcher = asyncio.create_task(_watch_disconnect())
        try:
            while not watcher.done():
                await ws.send_json(streamer.get_status())
                await asyncio.sleep(1 / 30)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            watcher.cancel()

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        await streamer.disconnect()

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

        @app.get("/")
        async def index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app
