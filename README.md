# HF-AP1 — Windows Hi-Fi AirPlay Receiver

Stream live Windows system audio to Apple **HomePod**, **HomePod mini**, and **AirPlay / RAOP** speakers over Wi-Fi—with a classic stereo receiver faceplate, real-time 5-band EQ, analog VU meters, **Low-Latency Mode**, and a **Windows System Tray** background mode.

Built as a modern, open-source replacement for legacy tools like TuneBlade that works reliably with modern HomePod firmware via [`pyatv`](https://pyatv.dev/).

---

## Features

- **Zero Virtual Audio Cables**: Captures Windows system audio directly from any playback device using WASAPI loopback (`PyAudioWPatch`).
- **Modern HomePod & AirPlay 2 Support**: Discovers and streams cleanly to HomePod / HomePod mini (including PIN pairing when required).
- **Low-Latency Mode**: Reduces AirPlay sync buffer from `1.50 s` down to `0.25 s` with `352`-frame (`~8 ms`) capture blocks for snappy response.
- **Real-Time Hi-Fi DSP**:
  - 5-band biquad EQ (`60 Hz`, `230 Hz`, `910 Hz`, `3.6 kHz`, `14 kHz`)
  - Preamp gain, stereo balance, soft-clip limiter, and **EQ Bypass**
  - Presets: **Crisp & Clear** (default), **Flat**, **Warm**, **Bass Boost**, **Vocal**, **Acoustic**
- **Analog VU Meters & OLED Display**: Dual ballistic L/R VU meters and live telemetry over WebSockets (`30 fps`).
- **Background System Tray**: Close the window anytime—audio keeps playing and **HF-AP1** stays accessible from the Windows system tray.

---

## Quick Start (Windows Installer)

1. Download `HF-AP1-Setup.exe` from the **Releases** page (or build it yourself with `build.ps1`).
2. Run `HF-AP1-Setup.exe` to install to `%LocalAppData%\Programs\HF-AP1` and create Start Menu / Desktop shortcuts.
3. Launch **HF-AP1**, pick your HomePod and Windows audio source, and click the **Power** button.

---

## Run from Source (Development)

### Requirements
- Windows 10 / 11
- Python **3.11+**
- HomePod / AirPlay speaker on the same LAN/Wi-Fi subnet

### Setup
```powershell
git clone https://github.com/<your-username>/hifi-airplay-receiver.git
cd hifi-airplay-receiver

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Run
```powershell
.\.venv\Scripts\python.exe run.py
```
Or double-click `Start Receiver.bat` to run silently with the system tray icon.

### Run Tests
```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```

---

## Build Your Own `.exe` & Installer

Anyone who forks this repository can build `HF-AP1.exe` and `HF-AP1-Setup.exe` with one command:

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

Outputs:
- `dist\HF-AP1\HF-AP1.exe` — Portable standalone executable
- `dist\HF-AP1-Setup.exe` — Windows GUI installer with Start Menu/Desktop shortcuts and Add/Remove Programs uninstaller

---

## Project Structure

```text
hifi-airplay-receiver/
├── assets/                  # App icons (icon.ico, icon.png)
├── backend/
│   ├── airplay_streamer.py  # pyatv AirPlay/RAOP session + volume control
│   ├── audio_capture.py     # Windows WASAPI loopback capture + resampling
│   ├── discovery.py         # mDNS speaker discovery + HAP PIN pairing
│   ├── dsp.py               # 5-band biquad EQ, preamp, balance, limiter, VU dBFS
│   ├── live_source.py       # Zero-decode live PCM AudioSource + low-latency hook
│   └── server.py            # FastAPI REST API + 30 fps WebSocket telemetry
├── frontend/                # Receiver faceplate UI (HTML/CSS/Canvas JS)
├── installer/
│   └── setup_app.py         # Windows GUI installer & uninstaller registration
├── tests/                   # Automated DSP, live source, and API tests
├── tools/                   # Icon generator & hardware smoke-check scripts
├── build.ps1                # One-click PyInstaller + Setup builder
├── HF-AP1.spec              # PyInstaller spec for HF-AP1.exe
└── run.py                   # Entry point (Uvicorn server + tray + app window)
```

---

## Forks Only

This repository is maintained as-is and **does not accept pull requests or external edits**. Feel free to **fork** it to build or customize your own copy.

## License

[MIT](LICENSE)
