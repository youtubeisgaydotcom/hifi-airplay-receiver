"""AirPlay / HomePod discovery and HAP pairing management via pyatv."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import pyatv
from pyatv.const import PairingRequirement, Protocol
from pyatv.interface import BaseConfig, PairingHandler

logger = logging.getLogger(__name__)

CREDENTIALS_DIR = Path.home() / ".hifi-airplay-receiver"
CREDENTIALS_FILE = CREDENTIALS_DIR / "credentials.json"


@dataclass
class AirPlayDeviceInfo:
    """Discovered AirPlay / HomePod speaker metadata."""

    identifier: str
    name: str
    address: str
    model: str
    requires_pairing: bool
    protocols: List[str]

    def to_dict(self) -> dict:
        return {
            "identifier": self.identifier,
            "name": self.name,
            "address": self.address,
            "model": self.model,
            "requires_pairing": self.requires_pairing,
            "protocols": self.protocols,
        }


class CredentialStore:
    """Persists AirPlay / RAOP pairing credentials locally."""

    def __init__(self, path: Path = CREDENTIALS_FILE) -> None:
        self.path = path

    def load_all(self) -> Dict[str, Dict[str, str]]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("Failed to read credentials file; starting fresh.")
            return {}

    def get(self, identifier: str) -> Dict[str, str]:
        return self.load_all().get(identifier, {})

    def save(self, identifier: str, protocol: Protocol, credentials: str) -> None:
        data = self.load_all()
        entry = data.setdefault(identifier, {})
        entry[protocol.name] = credentials
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")


class AirPlayDiscovery:
    """Scans the local network for HomePod / AirPlay speakers and manages pairing."""

    def __init__(self, store: Optional[CredentialStore] = None) -> None:
        self.store = store or CredentialStore()
        self._configs: Dict[str, BaseConfig] = {}
        self._active_pairings: Dict[str, PairingHandler] = {}

    async def scan(self, timeout: float = 4.0) -> List[AirPlayDeviceInfo]:
        """Scan for AirPlay / RAOP capable devices on the LAN."""
        loop = asyncio.get_running_loop()
        configs = await pyatv.scan(loop, timeout=timeout)
        results: List[AirPlayDeviceInfo] = []
        self._configs.clear()

        for cfg in configs:
            raop_svc = cfg.get_service(Protocol.RAOP)
            airplay_svc = cfg.get_service(Protocol.AirPlay)
            if raop_svc is None and airplay_svc is None:
                continue

            ident = cfg.identifier or str(cfg.address)
            self._configs[ident] = cfg

            # Apply any saved credentials
            saved = self.store.get(ident)
            for proto_name, creds in saved.items():
                try:
                    cfg.set_credentials(Protocol[proto_name], creds)
                except Exception:
                    pass

            primary_svc = raop_svc or airplay_svc
            requires_pairing = bool(
                primary_svc is not None
                and primary_svc.pairing in (PairingRequirement.Mandatory, PairingRequirement.Optional)
                and not saved
            )
            protos = [s.protocol.name for s in cfg.services if s.protocol in (Protocol.RAOP, Protocol.AirPlay)]
            results.append(
                AirPlayDeviceInfo(
                    identifier=ident,
                    name=cfg.name,
                    address=str(cfg.address),
                    model=cfg.device_info.model_str or str(cfg.device_info.model),
                    requires_pairing=requires_pairing,
                    protocols=protos,
                )
            )

        return results

    def get_config(self, identifier: str) -> Optional[BaseConfig]:
        cfg = self._configs.get(identifier)
        if cfg is not None:
            saved = self.store.get(identifier)
            for proto_name, creds in saved.items():
                try:
                    cfg.set_credentials(Protocol[proto_name], creds)
                except Exception:
                    pass
        return cfg

    async def start_pairing(self, identifier: str) -> dict:
        """Initiate AirPlay/RAOP PIN pairing with the specified speaker."""
        cfg = self.get_config(identifier)
        if cfg is None:
            raise ValueError(f"Speaker '{identifier}' not found. Run a scan first.")

        loop = asyncio.get_running_loop()
        protocol = Protocol.RAOP if cfg.get_service(Protocol.RAOP) else Protocol.AirPlay
        pairing = await pyatv.pair(cfg, protocol, loop)
        await pairing.begin()
        self._active_pairings[identifier] = pairing
        return {
            "identifier": identifier,
            "protocol": protocol.name,
            "device_provides_pin": pairing.device_provides_pin,
        }

    async def finish_pairing(self, identifier: str, pin: str) -> dict:
        """Complete pairing with the 4-digit PIN displayed/spoken by the HomePod."""
        pairing = self._active_pairings.pop(identifier, None)
        if pairing is None:
            raise ValueError(f"No active pairing session for '{identifier}'.")

        try:
            pairing.pin(pin)
            await pairing.finish()
            if pairing.has_paired and pairing.service.credentials:
                self.store.save(identifier, pairing.service.protocol, pairing.service.credentials)
                cfg = self._configs.get(identifier)
                if cfg is not None:
                    cfg.set_credentials(pairing.service.protocol, pairing.service.credentials)
                return {"paired": True, "identifier": identifier}
            return {"paired": False, "identifier": identifier}
        finally:
            await pairing.close()
