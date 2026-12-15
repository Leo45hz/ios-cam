"""Persistent user preferences storage in %APPDATA%/iOSCam/config.json."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .pipeline import ImageSettings


def get_config_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home())
    cfg_dir = Path(appdata) / "iOSCam"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / "config.json"


def get_snapshots_dir() -> Path:
    pics = Path.home() / "Pictures" / "iOSCam"
    pics.mkdir(parents=True, exist_ok=True)
    return pics


@dataclass
class AppConfig:
    last_wifi_ip: str = ""
    auto_usb: bool = True
    auto_vcam: bool = False
    output_scale: str = "Nativa (Igual al iPhone)"
    codec: str = "H.264 (Baja Latencia)"
    bitrate_label: str = "12 Mbps (Equilibrado)"
    grid_overlay: bool = False
    color_preset: str = "Natural"
    image: dict = field(default_factory=lambda: ImageSettings().to_dict())

    def save(self) -> None:
        try:
            path = get_config_path()
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass

    @classmethod
    def load(cls) -> AppConfig:
        try:
            path = get_config_path()
            if not path.exists():
                return cls()
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            valid = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
            return cls(**valid)
        except Exception:
            return cls()
