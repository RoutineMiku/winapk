"""应用级设置（引擎选择等），存储于 %LOCALAPPDATA%/winapk/settings.json。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from .store import data_dir


@dataclass
class AppSettings:
    backend: str = "whpx"      # whpx | qemu | vbox | hyperv
    whpx_ram_mb: int = 2048
    prefer_virgl: bool = True

    @property
    def backend_label(self) -> str:
        return {
            "whpx": "WHPX 自研内核",
            "qemu": "QEMU",
            "vbox": "VirtualBox",
            "hyperv": "Hyper-V",
        }.get(self.backend, self.backend)


class SettingsStore:
    def __init__(self) -> None:
        self.path = data_dir() / "settings.json"
        self.settings = AppSettings()
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            known = set(asdict(self.settings))
            for k, v in raw.items():
                if k in known:
                    setattr(self.settings, k, v)
        except Exception:
            pass

    def save(self) -> None:
        self.path.write_text(
            json.dumps(asdict(self.settings), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
