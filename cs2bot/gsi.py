"""Game State Integration: the official way CS2 reports its state to other programs.

CS2 posts JSON to a local HTTP server. From it the bot learns that the match has started,
on which map and on which side. Valve supports this (overlays and streaming tools use it).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import threading
import time
import winreg
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CFG_NAME = "gamestate_integration_cs2_match_bot.cfg"
CS2_DIR = Path("steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg")


class GSIServer:
    def __init__(self, port: int, token: str):
        self.port = port
        self.token = token
        self.last: dict | None = None
        self.last_time = 0.0
        self.received_any = False
        self._lock = threading.Lock()
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    data = json.loads(self.rfile.read(n) or b"{}")
                    if data.get("auth", {}).get("token") == srv.token:
                        with srv._lock:
                            srv.last = data
                            srv.last_time = time.time()
                            srv.received_any = True
                except Exception:
                    pass
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def state(self) -> dict | None:
        with self._lock:
            return self.last

    def in_match(self) -> tuple[bool, str | None, str | None]:
        """(in a match?, map name, player side)."""
        s = self.state()
        if not s:
            return False, None, None
        m = s.get("map") or {}
        name = m.get("name")
        team = (s.get("player") or {}).get("team")
        return bool(name), name, team


# ---------------------------------------------------------------- locating CS2 and installing the cfg

def _steam_libraries() -> list[Path]:
    roots: list[Path] = []
    for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
        for val in ("SteamPath", "InstallPath"):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(Path(winreg.QueryValueEx(k, val)[0]))
            except OSError:
                pass
    libs: list[Path] = []
    for r in roots:
        libs.append(r)
        vdf = r / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                libs.append(Path(p.replace("\\\\", "\\")))
    seen, out = set(), []
    for p in libs:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def find_cs2_cfg_dir() -> Path | None:
    for lib in _steam_libraries():
        d = lib / CS2_DIR
        if d.is_dir():
            return d
    return None


def cfg_text(port: int, token: str) -> str:
    return f'''"CS2 Match Bot"
{{
    "uri"       "http://127.0.0.1:{port}/"
    "timeout"   "5.0"
    "buffer"    "0.1"
    "throttle"  "0.5"
    "heartbeat" "10.0"
    "auth"
    {{
        "token" "{token}"
    }}
    "data"
    {{
        "provider"  "1"
        "map"       "1"
        "player_id" "1"
    }}
}}
'''


def read_token(cfg_file: Path) -> str | None:
    try:
        m = re.search(r'"token"\s+"([^"]+)"', cfg_file.read_text(encoding="utf-8"))
        return m.group(1) if m else None
    except OSError:
        return None


def install_cfg(cfg_dir: Path, port: int) -> tuple[str, bool]:
    """Writes the cfg into the CS2 folder. Returns (token, whether the file changed)."""
    f = cfg_dir / CFG_NAME
    token = read_token(f) or secrets.token_hex(8)
    text = cfg_text(port, token)
    if f.exists() and f.read_text(encoding="utf-8") == text:
        return token, False
    f.write_text(text, encoding="utf-8")
    return token, True


def cs2_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq cs2.exe", "/NH"], capture_output=True,
                             text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return "cs2.exe" in out.lower()
    except Exception:
        return False
