from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from backend.audio_capture import AudioDeviceInfo
from backend.discovery import AirPlayDeviceInfo
from backend.dsp import HiFiDSP
from backend.server import create_app


@pytest.fixture
def mocks():
    discovery = MagicMock()
    discovery.scan = AsyncMock(
        return_value=[AirPlayDeviceInfo("hp1", "Living Room", "192.168.1.20", "HomePod Mini", False, ["RAOP", "AirPlay"])]
    )
    discovery.start_pairing = AsyncMock(return_value={"identifier": "hp1", "protocol": "RAOP", "device_provides_pin": True})
    discovery.finish_pairing = AsyncMock(return_value={"paired": True, "identifier": "hp1"})

    capture = MagicMock()
    capture.list_devices = MagicMock(return_value=[AudioDeviceInfo(7, "Speakers [Loopback]", 2, 48000, True)])

    streamer = MagicMock()
    status = {
        "state": "STANDBY", "error": None, "target_id": None, "target_name": None, "source_name": None,
        "volume": 50.0, "sample_rate": 44100, "bit_depth": 16, "channels": 2,
        "meters": {"left_rms_db": -60.0, "right_rms_db": -60.0, "left_peak_db": -60.0, "right_peak_db": -60.0},
    }
    streamer.get_status = MagicMock(return_value=status)
    streamer.connect = AsyncMock(return_value={**status, "state": "STREAMING", "target_name": "Living Room"})
    streamer.disconnect = AsyncMock(return_value=status)
    streamer.set_volume = AsyncMock(side_effect=lambda v: v)

    return discovery, capture, streamer


@pytest.fixture
def client(mocks):
    discovery, capture, streamer = mocks
    app = create_app(discovery=discovery, capture=capture, dsp=HiFiDSP(), streamer=streamer)
    with TestClient(app) as c:
        yield c


def test_health_and_index(client):
    assert client.get("/api/health").json() == {"ok": True}
    r = client.get("/")
    assert r.status_code == 200 and "Hi-Fi AirPlay Receiver" in r.text


def test_list_speakers(client):
    devices = client.get("/api/devices/airplay").json()["devices"]
    assert devices[0]["name"] == "Living Room"


def test_list_audio_sources(client):
    devices = client.get("/api/devices/audio").json()["devices"]
    assert devices[0]["index"] == 7 and devices[0]["is_default"]


def test_connect_and_disconnect(client, mocks):
    _, _, streamer = mocks
    r = client.post("/api/connect", json={"speaker_id": "hp1", "audio_device_index": 7})
    assert r.status_code == 200 and r.json()["state"] == "STREAMING"
    streamer.connect.assert_awaited_with("hp1", 7, low_latency=False)
    r_ll = client.post("/api/connect", json={"speaker_id": "hp1", "audio_device_index": 7, "low_latency": True})
    assert r_ll.status_code == 200
    streamer.connect.assert_awaited_with("hp1", 7, low_latency=True)
    assert client.post("/api/disconnect").json()["state"] == "STANDBY"


def test_connect_unknown_speaker_returns_404(client, mocks):
    mocks[2].connect.side_effect = ValueError("not found")
    assert client.post("/api/connect", json={"speaker_id": "nope"}).status_code == 404


def test_pairing_flow(client):
    assert client.post("/api/pair/start", json={"speaker_id": "hp1"}).json()["device_provides_pin"]
    assert client.post("/api/pair/finish", json={"speaker_id": "hp1", "pin": "1234"}).json()["paired"]


def test_volume_validation(client):
    assert client.post("/api/volume", json={"level": 42}).json()["volume"] == 42
    assert client.post("/api/volume", json={"level": 150}).status_code == 422


def test_dsp_updates_and_presets(client):
    r = client.post("/api/dsp", json={"preset": "Bass Boost"}).json()
    assert r["bands_db"][0] == 6.0
    r = client.post("/api/dsp", json={"preamp_db": -3, "balance": 0.5, "bypass": True}).json()
    assert r["preamp_db"] == -3 and r["balance"] == 0.5 and r["bypass"] is True
    assert client.post("/api/dsp", json={"preset": "Nope"}).status_code == 400
    assert client.post("/api/dsp", json={"bands_db": [1, 2]}).status_code == 400


def test_default_dsp_is_crisp_and_clear(mocks):
    discovery, capture, streamer = mocks
    app = create_app(discovery=discovery, capture=capture, streamer=streamer)
    with TestClient(app) as c:
        dsp = c.get("/api/dsp").json()
        assert dsp["preamp_db"] == -1.5
        assert dsp["bands_db"] == [1.0, -1.5, 0.5, 2.5, 3.0]


def test_telemetry_websocket(client):
    with client.websocket_connect("/ws/telemetry") as ws:
        msg = ws.receive_json()
        assert msg["state"] == "STANDBY" and "meters" in msg
