"""CS2 Match Bot — принимает матч в Премьер-режиме, голосует за карты и сторону,
пишет в Telegram, когда игра началась, и закрывается.

Запуск:          python main.py
Проверка экрана: python main.py --test
Разбор картинки: python main.py --image screenshot.png
Telegram:        python main.py --telegram-chatid   /   python main.py --telegram-test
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

TICK = 0.4  # как часто смотреть на экран, сек
CLICK_COOLDOWN = 2.5  # пауза между попытками проголосовать, сек
MAX_ATTEMPTS = 12  # попыток на одну ситуацию голосования (потом ждём, пока ситуация изменится)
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
            raise SystemExit("Нет шаблонов карт в templates/maps")
        unknown = [m for m in cfg.map_priority if m not in {t.name for t in self.maps.templates}]
        if unknown:
            log(f"Внимание: для этих карт нет шаблонов в templates/maps и они будут пропущены: {', '.join(unknown)}")
        self.screen = winapi.Screen()
        self.stop_vk = winapi.vk_from_name(cfg.stop_key)
        self.gsi: gsi_mod.GSIServer | None = None

        self.accepted_at = 0.0  # когда последний раз нажали «Принять»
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
                log("Сообщение в Telegram отправлено")

    def save_debug(self, img: np.ndarray, tag: str) -> None:
        if not self.cfg.save_debug_screenshots:
            return
        DEBUG_DIR.mkdir(exist_ok=True)
        p = DEBUG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{tag}.jpg"
        cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(str(p))
        files = sorted(DEBUG_DIR.glob("*.jpg"))
        for old in files[:-60]:  # храним только последние 60
            old.unlink(missing_ok=True)

    def click(self, rect, x: int, y: int) -> None:
        winapi.click(rect[0] + x, rect[1] + y)

    # ------------------------------------------------------------ GSI

    def setup_gsi(self) -> None:
        if not self.cfg.gsi_enabled:
            log("GSI выключен в config.toml — начало игры будет определяться по экрану (менее надёжно).")
            return
        cfg_dir = Path(self.cfg.cs2_cfg_dir) if self.cfg.cs2_cfg_dir else gsi_mod.find_cs2_cfg_dir()
        if not cfg_dir or not cfg_dir.is_dir():
            log("Не нашёл папку CS2. Укажи её вручную в config.toml -> [gsi] cs2_cfg_dir. "
                "Пока что начало игры будет определяться по экрану.")
            self.cfg.gsi_enabled = False
            return
        try:
            token, changed = gsi_mod.install_cfg(cfg_dir, self.cfg.gsi_port)
        except OSError as e:
            log(f"Не удалось записать GSI cfg в {cfg_dir}: {e}")
            self.cfg.gsi_enabled = False
            return
        if changed:
            log(f"Установлен GSI-конфиг: {cfg_dir / gsi_mod.CFG_NAME}")
            if gsi_mod.cs2_running():
                log("!!! CS2 уже запущена — ПЕРЕЗАПУСТИ игру, чтобы она подхватила конфиг. "
                    "Без этого бот не узнает о начале матча.")
        try:
            self.gsi = gsi_mod.GSIServer(self.cfg.gsi_port, token)
        except OSError as e:
            log(f"Порт {self.cfg.gsi_port} занят ({e}). Поменяй [gsi] port в config.toml.")
            self.cfg.gsi_enabled = False

    def game_started(self, now: float) -> tuple[bool, str | None, str | None]:
        if self.gsi:
            in_match, name, team = self.gsi.in_match()
            if not self.gsi.received_any:
                if now - self.started_at > 60 and winapi.find_cs2_window():
                    self.warn_once("gsi", "Нет данных от CS2 по GSI. Если cfg только что установлен — перезапусти CS2.")
                return False, None, None
            if not in_match:
                self.gsi_was_out_of_match = True
                return False, None, None
            # Срабатываем только на переходе «меню -> матч», чтобы не выйти сразу,
            # если бот запустили, когда ты уже в игре.
            if self.gsi_was_out_of_match or self.accepted_at:
                return True, name, team
            return False, None, None
        # Запасной вариант без GSI: экран голосования был, а потом пропал надолго.
        if self.vote_screen_seen_at and now - self.vote_screen_seen_at > 25 and now - self.last_accept_click > 25:
            return True, None, None
        return False, None, None

    # ------------------------------------------------------------ голосование

    def map_rank(self, c: Card) -> tuple:
        try:
            return (0, self.cfg.map_priority.index(c.name))
        except ValueError:
            return (1, -c.score)

    def handle_maps(self, frame: Frame, rect, cards: list[Card], now: float) -> None:
        cards = [card_state(frame, c) for c in cards]
        stage = find_stage(frame)
        # Сколько голосов нужно на этом этапе: 1, 2 (этап «Pick 2 Maps») или 0 («Selecting Map»).
        # Если этап не распознан — голосуем за одну карту, как раньше.
        need = VOTES_PER_STAGE[stage] if stage is not None else 1
        picked_names = frozenset(c.name for c in cards if c.picked)
        mine = [c for c in cards if c.my_vote]

        stage_key = ("maps", stage, picked_names)
        if stage_key != self.stage_key:
            self.stage_key = stage_key
            picked = ", ".join(pretty_map(n) for n in sorted(picked_names)) or "нет"
            stage_name = STAGES[stage] if stage is not None else "этап не распознан"
            log(f"Экран выбора карт: {stage_name} (нужно голосов: {need}). Уже выбраны: {picked}")

        voted = ", ".join(pretty_map(c.name) for c in mine)
        if mine and self.reported_vote != voted:
            self.reported_vote = voted
            log(f"Голос засчитан: {voted} ({len(mine)}/{need})")
        if len(mine) >= need:
            return
        free = sorted((c for c in cards if not c.picked and not c.my_vote), key=self.map_rank)
        if not free:
            return
        # Новая ситуация (этап, выбранные карты, число наших голосов) — счётчик попыток с нуля.
        situation = (stage_key, len(mine))
        if situation != self.situation:
            self.situation, self.attempts = situation, 0
        if self.attempts >= MAX_ATTEMPTS or now - self.last_vote_click < CLICK_COOLDOWN:
            return
        target = free[0]
        # нечётные попытки — по центру карточки, чётные — по кнопке «Pick» внизу
        x, y = target.center if self.attempts % 2 == 0 else target.bottom_center
        self.attempts += 1
        log(f"Голосую за {pretty_map(target.name)} (попытка {self.attempts})")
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
                log(f"Голос за сторону засчитан: {voted}")
            return
        if self.cfg.side == "NONE":
            self.warn_once("side_none", "Экран выбора стороны — голосование выключено (side = none).")
            return
        target = cards_by.get(self.cfg.side.lower())
        if not target:
            return
        if self.situation != ("side",):
            self.situation, self.attempts, self.reported_vote = ("side",), 0, None
            log("Экран выбора стороны")
        if self.attempts >= MAX_ATTEMPTS or now - self.last_vote_click < CLICK_COOLDOWN:
            return
        x, y = target.center if self.attempts % 2 == 0 else target.bottom_center
        self.attempts += 1
        log(f"Голосую за сторону {self.cfg.side} (попытка {self.attempts})")
        self.click(rect, x, y)
        self.last_vote_click = now
        self.save_debug(frame.bgr, f"side_{self.cfg.side}")

    # ------------------------------------------------------------ главный цикл

    def step(self, now: float) -> None:
        hwnd = winapi.find_cs2_window()
        if not hwnd:
            self.warn_once("nowin", "Жду, пока запустится CS2...")
            return
        self.warned.discard("nowin")
        if winapi.is_minimized(hwnd) or not winapi.is_foreground(hwnd):
            self.warn_once("bg", "Окно CS2 не активно — бот ждёт (он кликает только по активному окну CS2).")
            return
        self.warned.discard("bg")
        rect = winapi.client_rect(hwnd)
        if not rect:
            return
        img = self.screen.grab(rect)
        if img.mean() < 2:
            self.black_frames += 1
            if self.black_frames > 10:
                self.warn_once("black", "Скриншот экрана чёрный. Поставь в CS2 режим «Полный экран в окне» "
                                        "(Fullscreen Windowed) и перезапусти бота.")
            return
        self.black_frames = 0
        frame = Frame(img)

        btn = find_accept_button(frame)
        if btn:
            if now - self.last_accept_click > 1.5:
                log("Матч найден — нажимаю «Принять»")
                self.click(rect, btn.x, btn.y)
                self.last_accept_click = now
                if not self.accepted_at or now - self.accepted_at > 60:
                    self.save_debug(frame.bgr, "accept")
                    if self.cfg.tg_notify_on_accept:
                        self.notify("🔔 Матч найден — бот нажал «Принять»")
                self.accepted_at = now
                self.maps.hint = self.sides.hint = btn.ui_scale
            return

        # Экраны голосования ищем часто после принятия матча и редко в остальное время.
        interval = 0.8 if (self.accepted_at and now - self.accepted_at < 600) else 5.0
        if now - self.last_vote_check < interval:
            return
        self.last_vote_check = now

        cards = self.maps.find(frame)
        if cards:
            self.vote_screen_seen_at = now
            if self.sides.scale is None:
                self.sides.hint = self.maps.scale  # карточки сторон того же размера, что и карт
            self.handle_maps(frame, rect, cards, now)
            return
        sides = self.sides.find(frame)
        if sides:
            self.vote_screen_seen_at = now
            self.handle_sides(frame, rect, sides, now)

    def run(self) -> None:
        self.started_at = time.time()
        self.setup_gsi()
        log(f"Бот запущен. Приоритет карт: {', '.join(pretty_map(m) for m in self.cfg.map_priority)}; "
            f"сторона: {self.cfg.side}. Остановка — клавиша {self.cfg.stop_key}.")
        log("Запусти поиск матча в Премьер-режиме и держи окно CS2 активным.")
        while True:
            now = time.time()
            if winapi.key_pressed(self.stop_vk):
                log("Остановлено клавишей.")
                return
            started, map_name, team = self.game_started(now)
            if started:
                parts = ["✅ Игра началась!"]
                if map_name:
                    parts.append(f"Карта: {pretty_map(map_name)}")
                if team:
                    parts.append(f"Сторона: {team}")
                text = "\n".join(parts)
                log(text.replace("\n", " | "))
                self.notify(text)
                if self.cfg.exit_on_game_start:
                    log("Бот завершает работу. Удачной игры!")
                    return
                # если не выходим — ждём следующий матч
                self.accepted_at = self.vote_screen_seen_at = 0.0
                self.gsi_was_out_of_match = False
            try:
                self.step(now)
            except Exception as e:  # бот не должен падать от одной ошибки распознавания
                self.warn_once(f"err:{type(e).__name__}", f"Ошибка: {e!r}")
            time.sleep(TICK)


# ---------------------------------------------------------------- режимы проверки

def analyze(bot: Bot, img: np.ndarray, out: Path | None) -> None:
    frame = Frame(img)
    vis = img.copy()
    btn = find_accept_button(frame)
    print(f"Размер кадра: {frame.w}x{frame.h}")
    print(f"Кнопка «Принять»: {'найдена в ' + str((btn.x, btn.y)) + f', масштаб UI {btn.ui_scale:.2f}' if btn else 'нет'}")
    if btn:
        cv2.circle(vis, (btn.x, btn.y), 30, (0, 0, 255), 4)
        bot.maps.hint = bot.sides.hint = btn.ui_scale
    for title, finder in (("Карты", bot.maps), ("Стороны", bot.sides)):
        cards = [card_state(frame, c) for c in finder.find(frame)]
        print(f"{title}: {'не найдены' if not cards else ''}")
        for c in cards:
            print(f"   {c.name:12s} совпадение {c.score:.2f}  выбрана={c.picked}  мой голос={c.my_vote}")
            color = (0, 255, 0) if c.picked else (0, 200, 255) if c.my_vote else (255, 0, 255)
            cv2.rectangle(vis, (c.x, c.y), (c.x + c.w, c.y + c.h), color, 3)
            cv2.putText(vis, c.name, (c.x, c.y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
    if out:
        cv2.imencode(".png", vis)[1].tofile(str(out))
        print(f"Картинка с разметкой: {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description="CS2 Match Bot")
    ap.add_argument("--test", action="store_true", help="сделать скриншот окна CS2 через 3 сек и показать, что видит бот")
    ap.add_argument("--image", type=Path, help="проанализировать готовый скриншот")
    ap.add_argument("--telegram-chatid", action="store_true", help="узнать свой chat_id (сначала напиши боту /start)")
    ap.add_argument("--telegram-test", action="store_true", help="отправить тестовое сообщение")
    args = ap.parse_args()

    winapi.set_dpi_aware()
    cfg, created = config_mod.load()
    if created:
        log("Создан config.toml — открой его и настрой карты, сторону и Telegram.")

    if args.telegram_chatid:
        if not cfg.tg_token:
            sys.exit("Сначала впиши token бота в config.toml -> [telegram]")
        ids = telegram.find_chat_ids(cfg.tg_token)
        if not ids:
            print("Сообщений не найдено. Напиши своему боту в Telegram /start и запусти команду ещё раз.")
        for cid, name in ids:
            print(f"chat_id = {cid}   ({name})")
        return
    if args.telegram_test:
        if not (cfg.tg_token and cfg.tg_chat_id):
            sys.exit("Заполни token и chat_id в config.toml -> [telegram]")
        ok = telegram.send(cfg.tg_token, cfg.tg_chat_id, "👋 Тест от CS2 Match Bot — всё работает!")
        print("Отправлено!" if ok else "Не получилось — проверь token/chat_id.")
        return

    bot = Bot(cfg)
    if args.image:
        img = cv2.imdecode(np.fromfile(str(args.image), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            sys.exit(f"Не могу открыть {args.image}")
        analyze(bot, img, args.image.with_name(args.image.stem + "_analyzed.png"))
        return
    if args.test:
        print("Переключись на CS2 — скриншот через 3 секунды...")
        time.sleep(3)
        hwnd = winapi.find_cs2_window()
        if not hwnd:
            sys.exit("Окно CS2 не найдено.")
        rect = winapi.client_rect(hwnd)
        img = bot.screen.grab(rect)
        DEBUG_DIR.mkdir(exist_ok=True)
        p = DEBUG_DIR / "test_capture.png"
        cv2.imencode(".png", img)[1].tofile(str(p))
        print(f"Окно CS2: {rect}. Скриншот: {p}  (средняя яркость {img.mean():.0f}; если ~0 — захват не работает)")
        analyze(bot, img, DEBUG_DIR / "test_capture_analyzed.png")
        return
    bot.run()


if __name__ == "__main__":
    main()
