"""CS2 Match Bot: accepts a Premier match, votes for maps and the starting side,
sends a Telegram message when the game starts, then exits.

Run:              python main.py
Check capture:    python main.py --test
Analyze an image: python main.py --image screenshot.png
Telegram:         python main.py --telegram-chatid   /   python main.py --telegram-test
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from cs2bot import config as config_mod
from cs2bot import gsi as gsi_mod
from cs2bot import telegram, winapi
from cs2bot.config import ROOT, Config
from cs2bot.vision import (STAGES, VOTES_PER_STAGE, Card, Frame, TemplateFinder, card_state,
                           find_accept_button, find_stage, load_templates)

TICK = 0.4  # how often to look at the screen, seconds
CLICK_COOLDOWN = 2.5  # pause between vote attempts, seconds
MAX_ATTEMPTS = 12  # attempts per voting situation (then wait until the situation changes)
DEBUG_DIR = ROOT / "debug"


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def pretty_map(name: str | None) -> str:
    if not name:
        return "?"
    return name.split("/")[-1].removeprefix("de_").removeprefix("cs_").capitalize()


class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.maps = TemplateFinder(load_templates(ROOT / "templates" / "maps"), cfg.map_threshold, min_found=4)
        self.sides = TemplateFinder(load_templates(ROOT / "templates" / "sides"), cfg.side_threshold, min_found=2)
        if not self.maps.templates:
            raise SystemExit("No map templates found in templates/maps")
        unknown = [m for m in cfg.map_priority if m not in {t.name for t in self.maps.templates}]
        if unknown:
            log(f"Warning: no templates in templates/maps for these maps, they will be skipped: {', '.join(unknown)}")
        self.screen = winapi.Screen()
        self.stop_vk = winapi.vk_from_name(cfg.stop_key)
        self.gsi: gsi_mod.GSIServer | None = None

        self.started_at = time.time()
        self.accepted_at = 0.0  # last time "Accept" was clicked
        self.last_accept_click = 0.0
        self.last_vote_click = 0.0
        self.last_vote_check = 0.0
        self.vote_screen_seen_at = 0.0
        self.situation: tuple | None = None
        self.stage_key: tuple | None = None
        self.attempts = 0
        self.reported_vote: str | None = None
        self.gsi_was_out_of_match = False
        self.warned: set[str] = set()
        self.black_frames = 0

    # ------------------------------------------------------------ helpers

    def warn_once(self, key: str, msg: str) -> None:
        if key not in self.warned:
            self.warned.add(key)
            log(msg)

    def notify(self, text: str) -> None:
        if self.cfg.tg_enabled and self.cfg.tg_token and self.cfg.tg_chat_id:
            if telegram.send(self.cfg.tg_token, self.cfg.tg_chat_id, text):
                log("Telegram message sent")

    def save_debug(self, img: np.ndarray, tag: str) -> None:
        if not self.cfg.save_debug_screenshots:
            return
        DEBUG_DIR.mkdir(exist_ok=True)
        p = DEBUG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{tag}.jpg"
        cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(str(p))
        files = sorted(DEBUG_DIR.glob("*.jpg"))
        for old in files[:-60]:  # keep only the last 60
            old.unlink(missing_ok=True)

    def click(self, rect, x: int, y: int) -> None:
        winapi.click(rect[0] + x, rect[1] + y)

    # ------------------------------------------------------------ GSI

    def setup_gsi(self) -> None:
        if not self.cfg.gsi_enabled:
            log("GSI is disabled in config.toml: game start will be detected from the screen (less reliable).")
            return
        cfg_dir = Path(self.cfg.cs2_cfg_dir) if self.cfg.cs2_cfg_dir else gsi_mod.find_cs2_cfg_dir()
        if not cfg_dir or not cfg_dir.is_dir():
            log("CS2 folder not found. Set it manually in config.toml -> [gsi] cs2_cfg_dir. "
                "Until then game start will be detected from the screen.")
            self.cfg.gsi_enabled = False
            return
        try:
            token, changed = gsi_mod.install_cfg(cfg_dir, self.cfg.gsi_port)
        except OSError as e:
            log(f"Could not write the GSI cfg to {cfg_dir}: {e}")
            self.cfg.gsi_enabled = False
            return
        if changed:
            log(f"GSI config installed: {cfg_dir / gsi_mod.CFG_NAME}")
            if gsi_mod.cs2_running():
                log("!!! CS2 is already running. RESTART the game so it loads the config, "
                    "otherwise the bot won't know when the match starts.")
        try:
            self.gsi = gsi_mod.GSIServer(self.cfg.gsi_port, token)
        except OSError as e:
            log(f"Port {self.cfg.gsi_port} is busy ({e}). Change [gsi] port in config.toml.")
            self.cfg.gsi_enabled = False

    def game_started(self, now: float) -> tuple[bool, str | None, str | None]:
        if self.gsi:
            in_match, name, team = self.gsi.in_match()
            if not self.gsi.received_any:
                if now - self.started_at > 60 and winapi.find_cs2_window():
                    self.warn_once("gsi", "No GSI data from CS2. If the cfg was just installed, restart CS2.")
                return False, None, None
            if not in_match:
                self.gsi_was_out_of_match = True
                return False, None, None
            # Trigger only on the "menu -> match" transition, so the bot doesn't exit right away
            # if it was started while you were already in a game.
            if self.gsi_was_out_of_match or self.accepted_at:
                return True, name, team
            return False, None, None
        # Fallback without GSI: the voting screen was seen and then disappeared for a while.
        if self.vote_screen_seen_at and now - self.vote_screen_seen_at > 25 and now - self.last_accept_click > 25:
            return True, None, None
        return False, None, None

    # ------------------------------------------------------------ voting

    def map_rank(self, c: Card) -> tuple:
        try:
            return (0, self.cfg.map_priority.index(c.name))
        except ValueError:
            return (1, -c.score)

    def handle_maps(self, frame: Frame, rect, cards: list[Card], now: float) -> None:
        cards = [card_state(frame, c) for c in cards]
        stage = find_stage(frame)
        # Votes needed at this stage: 1, 2 ("Pick 2 Maps") or 0 ("Selecting Map").
        # If the stage is not recognized, vote for one map.
        need = VOTES_PER_STAGE[stage] if stage is not None else 1
        picked_names = frozenset(c.name for c in cards if c.picked)
        mine = [c for c in cards if c.my_vote]

        stage_key = ("maps", stage, picked_names)
        if stage_key != self.stage_key:
            self.stage_key = stage_key
            picked = ", ".join(pretty_map(n) for n in sorted(picked_names)) or "none"
            stage_name = STAGES[stage] if stage is not None else "unknown stage"
            log(f"Map voting: {stage_name} (votes needed: {need}). Already picked: {picked}")

        voted = ", ".join(pretty_map(c.name) for c in mine)
        if mine and self.reported_vote != voted:
            self.reported_vote = voted
            log(f"Vote registered: {voted} ({len(mine)}/{need})")
        if len(mine) >= need:
            return
        free = sorted((c for c in cards if not c.picked and not c.my_vote), key=self.map_rank)
        if not free:
            return
        # New situation (stage, picked maps, number of our votes) -> reset the attempt counter.
        situation = (stage_key, len(mine))
        if situation != self.situation:
            self.situation, self.attempts = situation, 0
        if self.attempts >= MAX_ATTEMPTS or now - self.last_vote_click < CLICK_COOLDOWN:
            return
        target = free[0]
        # odd attempts click the card center, even ones the "Pick" button at the bottom
        x, y = target.center if self.attempts % 2 == 0 else target.bottom_center
        self.attempts += 1
        log(f"Voting for {pretty_map(target.name)} (attempt {self.attempts})")
        self.click(rect, x, y)
        self.last_vote_click = now
        self.save_debug(frame.bgr, f"vote_{target.name}")

    def handle_sides(self, frame: Frame, rect, cards: list[Card], now: float) -> None:
        cards = [card_state(frame, c) for c in cards]
        cards_by = {c.name: c for c in cards}
        if any(c.my_vote for c in cards):
            voted = next(c.name for c in cards if c.my_vote).upper()
            if self.reported_vote != voted:
                self.reported_vote = voted
                log(f"Side vote registered: {voted}")
            return
        if self.cfg.side == "NONE":
            self.warn_once("side_none", "Side selection screen: voting is disabled (side = none).")
            return
        target = cards_by.get(self.cfg.side.lower())
        if not target:
            return
        if self.situation != ("side",):
            self.situation, self.attempts, self.reported_vote = ("side",), 0, None
            log("Side selection screen")
        if self.attempts >= MAX_ATTEMPTS or now - self.last_vote_click < CLICK_COOLDOWN:
            return
        x, y = target.center if self.attempts % 2 == 0 else target.bottom_center
        self.attempts += 1
        log(f"Voting for side {self.cfg.side} (attempt {self.attempts})")
        self.click(rect, x, y)
        self.last_vote_click = now
        self.save_debug(frame.bgr, f"side_{self.cfg.side}")

    # ------------------------------------------------------------ main loop

    def step(self, now: float) -> None:
        hwnd = winapi.find_cs2_window()
        if not hwnd:
            self.warn_once("nowin", "Waiting for CS2 to start...")
            return
        self.warned.discard("nowin")
        if winapi.is_minimized(hwnd) or not winapi.is_foreground(hwnd):
            self.warn_once("bg", "CS2 window is not active, waiting (the bot only clicks in the active CS2 window).")
            return
        self.warned.discard("bg")
        rect = winapi.client_rect(hwnd)
        if not rect:
            return
        img = self.screen.grab(rect)
        if img.mean() < 2:
            self.black_frames += 1
            if self.black_frames > 10:
                self.warn_once("black", "Screen capture is black. Set CS2 display mode to Fullscreen Windowed "
                                        "and restart the bot.")
            return
        self.black_frames = 0
        frame = Frame(img)

        btn = find_accept_button(frame)
        if btn:
            if now - self.last_accept_click > 1.5:
                log("Match found, clicking Accept")
                self.click(rect, btn.x, btn.y)
                self.last_accept_click = now
                if not self.accepted_at or now - self.accepted_at > 60:
                    self.save_debug(frame.bgr, "accept")
                    if self.cfg.tg_notify_on_accept:
                        self.notify("🔔 Match found, the bot clicked Accept")
                self.accepted_at = now
                self.maps.hint = self.sides.hint = btn.ui_scale
            return

        # Look for voting screens often after accepting a match, rarely otherwise.
        interval = 0.8 if (self.accepted_at and now - self.accepted_at < 600) else 5.0
        if now - self.last_vote_check < interval:
            return
        self.last_vote_check = now

        cards = self.maps.find(frame)
        if cards:
            self.vote_screen_seen_at = now
            if self.sides.scale is None:
                self.sides.hint = self.maps.scale  # side cards have the same size as map cards
            self.handle_maps(frame, rect, cards, now)
            return
        sides = self.sides.find(frame)
        if sides:
            self.vote_screen_seen_at = now
            self.handle_sides(frame, rect, sides, now)

    def run(self) -> None:
        self.started_at = time.time()
        self.setup_gsi()
        log(f"Bot started. Map priority: {', '.join(pretty_map(m) for m in self.cfg.map_priority)}; "
            f"side: {self.cfg.side}. Press {self.cfg.stop_key} to stop.")
        log("Start a Premier search and keep the CS2 window active.")
        while True:
            now = time.time()
            if winapi.key_pressed(self.stop_vk):
                log("Stopped by hotkey.")
                return
            started, map_name, team = self.game_started(now)
            if started:
                parts = ["✅ Game started!"]
                if map_name:
                    parts.append(f"Map: {pretty_map(map_name)}")
                if team:
                    parts.append(f"Side: {team}")
                text = "\n".join(parts)
                log(text.replace("\n", " | "))
                self.notify(text)
                if self.cfg.exit_on_game_start:
                    log("Exiting. Good luck and have fun!")
                    return
                # not exiting: wait for the next match
                self.accepted_at = self.vote_screen_seen_at = 0.0
                self.gsi_was_out_of_match = False
            try:
                self.step(now)
            except Exception as e:  # a single recognition error must not kill the bot
                self.warn_once(f"err:{type(e).__name__}", f"Error: {e!r}")
            time.sleep(TICK)


# ---------------------------------------------------------------- diagnostic modes

def analyze(bot: Bot, img: np.ndarray, out: Path | None) -> None:
    frame = Frame(img)
    vis = img.copy()
    btn = find_accept_button(frame)
    print(f"Frame size: {frame.w}x{frame.h}")
    print(f"Accept button: {f'found at {(btn.x, btn.y)}, UI scale {btn.ui_scale:.2f}' if btn else 'not found'}")
    if btn:
        cv2.circle(vis, (btn.x, btn.y), 30, (0, 0, 255), 4)
        bot.maps.hint = bot.sides.hint = btn.ui_scale
    stage = find_stage(frame)
    print(f"Voting stage: {STAGES[stage] if stage is not None else 'not found'}")
    for title, finder in (("Maps", bot.maps), ("Sides", bot.sides)):
        cards = [card_state(frame, c) for c in finder.find(frame)]
        print(f"{title}: {'not found' if not cards else ''}")
        for c in cards:
            print(f"   {c.name:12s} match {c.score:.2f}  picked={c.picked}  my_vote={c.my_vote}")
            color = (0, 255, 0) if c.picked else (0, 200, 255) if c.my_vote else (255, 0, 255)
            cv2.rectangle(vis, (c.x, c.y), (c.x + c.w, c.y + c.h), color, 3)
            cv2.putText(vis, c.name, (c.x, c.y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
    if out:
        cv2.imencode(".png", vis)[1].tofile(str(out))
        print(f"Annotated image: {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description="CS2 Match Bot")
    ap.add_argument("--test", action="store_true", help="capture the CS2 window in 3 s and show what the bot sees")
    ap.add_argument("--image", type=Path, help="analyze an existing screenshot")
    ap.add_argument("--telegram-chatid", action="store_true", help="find your chat_id (send /start to your bot first)")
    ap.add_argument("--telegram-test", action="store_true", help="send a test message")
    args = ap.parse_args()

    winapi.set_dpi_aware()
    cfg, created = config_mod.load()
    if created:
        log("config.toml created. Open it to set your maps, side and Telegram.")

    if args.telegram_chatid:
        if not cfg.tg_token:
            sys.exit("Put your bot token into config.toml -> [telegram] first")
        ids = telegram.find_chat_ids(cfg.tg_token)
        if not ids:
            print("No messages found. Send /start to your bot in Telegram and run this command again.")
        for cid, name in ids:
            print(f"chat_id = {cid}   ({name})")
        return
    if args.telegram_test:
        if not (cfg.tg_token and cfg.tg_chat_id):
            sys.exit("Fill in token and chat_id in config.toml -> [telegram]")
        ok = telegram.send(cfg.tg_token, cfg.tg_chat_id, "👋 Test from CS2 Match Bot: it works!")
        print("Sent!" if ok else "Failed, check token/chat_id.")
        return

    bot = Bot(cfg)
    if args.image:
        img = cv2.imdecode(np.fromfile(str(args.image), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            sys.exit(f"Cannot open {args.image}")
        analyze(bot, img, args.image.with_name(args.image.stem + "_analyzed.png"))
        return
    if args.test:
        print("Switch to CS2, capturing in 3 seconds...")
        time.sleep(3)
        hwnd = winapi.find_cs2_window()
        if not hwnd:
            sys.exit("CS2 window not found.")
        rect = winapi.client_rect(hwnd)
        if not rect:
            sys.exit("Could not read the CS2 window size (is it minimized?).")
        img = bot.screen.grab(rect)
        DEBUG_DIR.mkdir(exist_ok=True)
        p = DEBUG_DIR / "test_capture.png"
        cv2.imencode(".png", img)[1].tofile(str(p))
        print(f"CS2 window: {rect}. Screenshot: {p}  (mean brightness {img.mean():.0f}; ~0 means capture doesn't work)")
        analyze(bot, img, DEBUG_DIR / "test_capture_analyzed.png")
        return
    bot.run()


if __name__ == "__main__":
    main()
