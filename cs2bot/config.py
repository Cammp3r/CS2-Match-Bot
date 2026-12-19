from __future__ import annotations

import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    map_priority: list[str] = field(default_factory=list)
    side: str = "CT"
    tg_enabled: bool = False
    tg_token: str = ""
    tg_chat_id: str = ""
    tg_notify_on_accept: bool = False
    gsi_enabled: bool = True
    gsi_port: int = 3010
    cs2_cfg_dir: str = ""
    exit_on_game_start: bool = True
    stop_key: str = "F8"
    save_debug_screenshots: bool = True
    map_threshold: float = 0.9
    side_threshold: float = 0.9


def load(path: Path | None = None) -> tuple[Config, bool]:
    """Загружает config.toml. Возвращает (конфиг, был ли он только что создан из примера)."""
    path = path or ROOT / "config.toml"
    created = False
    if not path.exists():
        shutil.copy(ROOT / "config.example.toml", path)
        created = True
    with open(path, "rb") as f:
        d = tomllib.load(f)
    tg, gsi, bot = d.get("telegram", {}), d.get("gsi", {}), d.get("bot", {})
    side = str(d.get("side", "CT")).strip().upper()
    if side not in ("CT", "T", "NONE"):
        raise ValueError(f'side должен быть "CT", "T" или "none", а не {side!r}')
    cfg = Config(
        map_priority=[str(m).strip().lower() for m in d.get("map_priority", [])],
        side=side,
        tg_enabled=bool(tg.get("enabled", False)),
        tg_token=str(tg.get("token", "")).strip(),
        tg_chat_id=str(tg.get("chat_id", "")).strip(),
        tg_notify_on_accept=bool(tg.get("notify_on_accept", False)),
        gsi_enabled=bool(gsi.get("enabled", True)),
        gsi_port=int(gsi.get("port", 3010)),
        cs2_cfg_dir=str(gsi.get("cs2_cfg_dir", "")).strip(),
        exit_on_game_start=bool(bot.get("exit_on_game_start", True)),
        stop_key=str(bot.get("stop_key", "F8")),
        save_debug_screenshots=bool(bot.get("save_debug_screenshots", True)),
        map_threshold=float(bot.get("map_threshold", 0.9)),
        side_threshold=float(bot.get("side_threshold", 0.9)),
    )
    return cfg, created
