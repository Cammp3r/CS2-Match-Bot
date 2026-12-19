"""Распознавание экранов CS2: кнопка «Принять», голосование за карты, выбор стороны.

Всё работает по картинке, без чтения памяти игры. Разрешение и язык клиента не важны:
- кнопка «Принять» ищется по цвету и форме (мятно-зелёный прямоугольник);
- карты и стороны ищутся по шаблонам-картинкам с перебором масштаба.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

# Шаблоны вырезаны со скриншота 1920x1440, карточка карты = 187x187 px.
TEMPLATE_REF_HEIGHT = 1440
# Все вычисления делаем на кадре, приведённом к этой высоте (быстрее и одинаково для всех разрешений).
WORK_HEIGHT = 720

# Мятно-зелёный цвет интерфейса CS2 (кнопка ACCEPT, галочки, «лайк» голоса). HSV в шкале OpenCV.
MINT_LO = np.array([66, 140, 170], np.uint8)
MINT_HI = np.array([94, 255, 255], np.uint8)
# Более мягкий диапазон для зелёной рамки выбранной карты.
GREEN_SOFT_LO = np.array([55, 70, 90], np.uint8)
GREEN_SOFT_HI = np.array([97, 255, 255], np.uint8)
# Высота кнопки ACCEPT на скриншоте-эталоне (1920x1440) — по ней узнаём масштаб интерфейса.
ACCEPT_REF_HEIGHT = 112


@dataclass
class Card:
    name: str
    score: float
    x: int  # левый верхний угол в координатах исходного кадра
    y: int
    w: int
    h: int
    picked: bool = False  # карта уже выбрана (зелёная рамка / галочка)
    my_vote: bool = False  # на карте стоит наш «лайк»

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2

    @property
    def bottom_center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + int(self.h * 0.93)


@dataclass
class Template:
    name: str
    gray: np.ndarray  # шаблон в оттенках серого, размер исходника (187x187)
    mask: np.ndarray
    _cache: dict = field(default_factory=dict)

    def scaled(self, s: float) -> tuple[np.ndarray, np.ndarray]:
        key = round(s, 3)
        if key not in self._cache:
            k = WORK_HEIGHT / TEMPLATE_REF_HEIGHT * s
            size = (max(8, round(self.gray.shape[1] * k)), max(8, round(self.gray.shape[0] * k)))
            g = cv2.resize(self.gray, size, interpolation=cv2.INTER_AREA)
            m = cv2.resize(self.mask, size, interpolation=cv2.INTER_NEAREST)
            self._cache[key] = (g, m)
        return self._cache[key]


def _card_mask(h: int, w: int) -> np.ndarray:
    """Маска «полезной» части карточки: убираем рамку, название сверху, центр (галочка/лайк)
    и низ (надписи Pick / THEIR PICK)."""
    m = np.zeros((h, w), np.uint8)
    b = max(2, round(w * 0.03))
    top, bottom = round(h * 0.21), round(h * 0.77)
    m[top:bottom, b:w - b] = 255
    cx0, cx1 = round(w * 0.20), round(w * 0.80)
    cy0, cy1 = round(h * 0.22), round(h * 0.76)
    m[cy0:cy1, cx0:cx1] = 0
    return m


def load_templates(folder: Path) -> list[Template]:
    out = []
    for p in sorted(folder.glob("*.png")):
        img = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        out.append(Template(p.stem, g, _card_mask(*g.shape)))
    return out


def mint_mask(bgr: np.ndarray, soft: bool = False) -> np.ndarray:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    if soft:
        return cv2.inRange(hsv, GREEN_SOFT_LO, GREEN_SOFT_HI)
    return cv2.inRange(hsv, MINT_LO, MINT_HI)


class Frame:
    """Кадр экрана + его уменьшенная копия для быстрого анализа."""

    def __init__(self, bgr: np.ndarray):
        self.bgr = bgr
        self.h, self.w = bgr.shape[:2]
        self.k = WORK_HEIGHT / self.h  # коэффициент «исходник -> рабочий»
        self.small = cv2.resize(bgr, (max(1, round(self.w * self.k)), WORK_HEIGHT), interpolation=cv2.INTER_AREA)
        self.small_gray = cv2.cvtColor(self.small, cv2.COLOR_BGR2GRAY)

    def to_full(self, x: float, y: float) -> tuple[int, int]:
        return round(x / self.k), round(y / self.k)


# ---------------------------------------------------------------- кнопка «Принять»

@dataclass
class Button:
    x: int  # центр в координатах кадра
    y: int
    ui_scale: float  # масштаб интерфейса относительно эталона (1.0 = как на 1920x1440)


def find_accept_button(frame: Frame) -> Button | None:
    """Ищет мятно-зелёную кнопку ACCEPT/ПРИНЯТЬ/ПРИЙНЯТИ."""
    mask = mint_mask(frame.small)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    H, W = frame.small.shape[:2]
    best = None
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        area = w * h
        rel = area / (H * H)
        aspect = w / max(1, h)
        if not (0.006 < rel < 0.035 and 1.7 < aspect < 3.4):
            continue
        fill = cv2.contourArea(c) / max(1, area)
        if fill < 0.8:
            continue
        # кнопка всегда в центральной части экрана
        cx, cy = x + w / 2, y + h / 2
        if not (0.25 * W < cx < 0.75 * W and 0.2 * H < cy < 0.75 * H):
            continue
        if best is None or area > best[0]:
            best = (area, cx, cy, h)
    if best is None:
        return None
    x, y = frame.to_full(best[1], best[2])
    ui_scale = (best[3] / H) / (ACCEPT_REF_HEIGHT / TEMPLATE_REF_HEIGHT)
    return Button(x, y, ui_scale)


# ---------------------------------------------------------------- шаблоны (карты, стороны)

DEFAULT_SCALES = [1.0, 0.95, 1.05, 0.9, 1.1, 0.85, 1.15, 0.8, 1.2, 0.75, 1.25, 0.7, 1.3, 0.65, 1.4, 0.6, 1.5]


def _match(frame: Frame, t: Template, s: float) -> tuple[float, int, int, int]:
    g, m = t.scaled(s)
    if g.shape[0] >= frame.small_gray.shape[0] or g.shape[1] >= frame.small_gray.shape[1]:
        return -1.0, 0, 0, 0
    res = cv2.matchTemplate(frame.small_gray, g, cv2.TM_CCOEFF_NORMED, mask=m)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, mx, _, loc = cv2.minMaxLoc(res)
    return float(mx), loc[0], loc[1], g.shape[1]


class TemplateFinder:
    """Ищет набор шаблонов и запоминает найденный масштаб интерфейса."""

    def __init__(self, templates: list[Template], threshold: float, min_found: int):
        self.templates = templates
        self.threshold = threshold
        self.min_found = min_found
        self.scale: float | None = None  # точно найденный масштаб
        self.hint: float | None = None  # предполагаемый масштаб (например, по кнопке ACCEPT)

    def _scales(self) -> list[float]:
        if self.scale is not None:
            return [self.scale, self.scale * 0.97, self.scale * 1.03]
        if self.hint:
            # проверяем только масштабы рядом с подсказкой (±13%) — так в разы быстрее
            near = [s for s in DEFAULT_SCALES + [self.hint] if abs(s / self.hint - 1) <= 0.13]
            return sorted(near, key=lambda s: abs(s - self.hint))
        return DEFAULT_SCALES

    def find(self, frame: Frame) -> list[Card]:
        best_cards: list[Card] = []
        best_s = None
        for s in self._scales():
            cards = []
            for i, t in enumerate(self.templates):
                score, x, y, size = _match(frame, t, s)
                if score >= self.threshold:
                    fx, fy = frame.to_full(x, y)
                    fs = round(size / frame.k)
                    cards.append(Card(t.name, score, fx, fy, fs, fs))
                # если даже с оставшимися шаблонами min_found уже не набрать — масштаб не тот
                if len(cards) + (len(self.templates) - i - 1) < self.min_found:
                    break
            cards = _drop_overlaps(cards)
            if len(cards) > len(best_cards) or (
                len(cards) == len(best_cards) and cards and
                sum(c.score for c in cards) > sum(c.score for c in best_cards)
            ):
                best_cards, best_s = cards, s
            if len(cards) >= max(self.min_found, len(self.templates) - 1):
                break  # нашли почти всё — дальше не ищем
        if len(best_cards) >= self.min_found:
            self.scale = best_s
            return best_cards
        return []


def _drop_overlaps(cards: list[Card]) -> list[Card]:
    """Если два шаблона нашлись в одном месте — оставляем лучший."""
    cards = sorted(cards, key=lambda c: -c.score)
    kept: list[Card] = []
    for c in cards:
        if all(abs(c.center[0] - k.center[0]) > c.w * 0.5 or abs(c.center[1] - k.center[1]) > c.h * 0.5 for k in kept):
            kept.append(c)
    return kept


# ---------------------------------------------------------------- этап голосования

# Этапы в полосе сверху экрана (слева направо) и сколько голосов в каждом отдаёт команда.
STAGES = ["Pick 1 Map", "Pick 2 Maps", "Pick 1 Map", "Selecting Map", "Pick Starting Team"]
VOTES_PER_STAGE = [1, 2, 1, 0, 0]


def find_stage(frame: Frame) -> int | None:
    """Номер текущего этапа (0..4) по зелёной полосе прогресса вверху экрана.

    Полоса этапов занимает всю ширину и делится на 5 равных частей; под активным этапом
    рисуется мятная полоса, которая растёт слева направо. Берём её левый край.
    """
    H, W = frame.small.shape[:2]
    band = mint_mask(frame.small[: int(H * 0.12)]) > 0
    rows = np.where(band.sum(axis=1) >= 2)[0]
    cols = np.where(band.sum(axis=0) >= 2)[0]
    if len(cols) == 0 or len(rows) == 0 or rows.max() - rows.min() > H * 0.04:
        return None  # полосы нет или это не тонкая полоса
    seg = W / len(STAGES)
    idx = int((cols.min() + seg * 0.1) / seg)
    return min(idx, len(STAGES) - 1)


# ---------------------------------------------------------------- состояние карточки

def _ratio(mask: np.ndarray) -> float:
    return float(np.count_nonzero(mask)) / max(1, mask.size)


def card_state(frame: Frame, c: Card) -> Card:
    img = frame.bgr
    H, W = img.shape[:2]
    x0, y0 = max(0, c.x), max(0, c.y)
    x1, y1 = min(W, c.x + c.w), min(H, c.y + c.h)
    if x1 - x0 < 10 or y1 - y0 < 10:
        return c
    crop = img[y0:y1, x0:x1]
    h, w = crop.shape[:2]
    # Рамка: полоса ~4% по левому и правому краю (верх/низ пропускаем — там надписи).
    # Строка считается «зелёной», если в ней есть хоть один зелёный пиксель — так рамка
    # находится даже после размытия при маленьком разрешении.
    b = max(3, round(w * 0.04))
    soft = mint_mask(crop, soft=True) > 0
    rows = slice(h // 5, h * 4 // 5)
    left = soft[rows, :b].any(axis=1).mean()
    right = soft[rows, w - b:].any(axis=1).mean()
    c.picked = min(left, right) > 0.6
    # центр: «лайк» (наш голос) — ярко-зелёный значок в пунктирном квадрате
    strong = mint_mask(crop)
    center = strong[round(h * 0.36): round(h * 0.64), round(w * 0.36): round(w * 0.64)]
    c.my_vote = (not c.picked) and _ratio(center) > 0.12
    return c
