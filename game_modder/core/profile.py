"""游戏档案：把「模块 + 偏移 + 指针链」保存到本地，下次启动直接重算地址。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

from ..backend.base import ModuleInfo
from .pointer_scan import StableAddress
from .value_types import ValueType


@dataclass
class GameProfile:
    name: str
    process_name: str
    module: str
    module_offset: int
    offsets: tuple[int, ...]
    final_offset: int
    value_type: ValueType
    note: str = ""
    created_at: str = ""

    @property
    def expression(self) -> str:
        text = f"{self.module}+0x{self.module_offset:X}"
        for offset in self.offsets:
            text = f"[{text}]+0x{offset:X}" if offset else f"[{text}]"
        text = f"[{text}]"
        if self.final_offset:
            text += f"+0x{self.final_offset:X}"
        return text

    def resolve(self, reader, modules: Sequence[ModuleInfo]) -> Optional[int]:
        base = None
        for module in modules:
            if module.name.lower() == self.module.lower():
                base = module.base
                break
        if base is None:
            return None
        address = base + self.module_offset
        try:
            for offset in self.offsets:
                address = int.from_bytes(reader.read(address, 8), "little") + offset
            address = int.from_bytes(reader.read(address, 8), "little")
        except Exception:
            return None
        return address + self.final_offset

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "process_name": self.process_name,
            "module": self.module,
            "module_offset": self.module_offset,
            "offsets": list(self.offsets),
            "final_offset": self.final_offset,
            "value_type": self.value_type.value,
            "note": self.note,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GameProfile":
        return cls(
            name=str(data.get("name") or "未命名"),
            process_name=str(data.get("process_name") or ""),
            module=str(data.get("module") or ""),
            module_offset=int(data.get("module_offset", 0)),
            offsets=tuple(int(item) for item in data.get("offsets") or []),
            final_offset=int(data.get("final_offset", 0)),
            value_type=ValueType(str(data.get("value_type") or "int32")),
            note=str(data.get("note") or ""),
            created_at=str(data.get("created_at") or ""),
        )

    @classmethod
    def from_stable(
        cls,
        stable: StableAddress,
        name: str,
        process_name: str,
        note: str = "",
    ) -> "GameProfile":
        return cls(
            name=name,
            process_name=process_name,
            module=stable.module,
            module_offset=stable.module_offset,
            offsets=tuple(stable.offsets),
            final_offset=stable.final_offset,
            value_type=stable.value_type,
            note=note,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )


def profiles_dir() -> Path:
    from .user_config import config_path

    return config_path().parent / "profiles"


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", name.strip(), flags=re.UNICODE).strip("._")
    return cleaned or "profile"


def save_profile(profile: GameProfile, directory: Optional[Path] = None) -> Path:
    target_dir = Path(directory) if directory is not None else profiles_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{_safe_name(profile.name)}.json"
    path.write_text(json.dumps(profile.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_profile(path: Path) -> GameProfile:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return GameProfile.from_dict(data)


def list_profiles(directory: Optional[Path] = None) -> list[GameProfile]:
    target_dir = Path(directory) if directory is not None else profiles_dir()
    profiles: list[GameProfile] = []
    if not target_dir.exists():
        return profiles
    for path in sorted(target_dir.glob("*.json")):
        try:
            profiles.append(load_profile(path))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return profiles
