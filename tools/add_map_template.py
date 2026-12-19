"""Добавить шаблон новой карты (например, когда Valve меняет пул карт Премьер-режима).

1. Сделай скриншот экрана голосования за карты (F12 в Steam, Win+Alt+PrtScn или из папки debug/).
2. Запусти:  python tools/add_map_template.py путь/к/скриншоту.png de_overpass
3. В открывшемся окне выдели мышью карточку карты ТОЧНО по белой рамке и нажми Enter.

Карточка не должна быть выбрана (без зелёной галочки/рамки). Голос (лайк) в центре допустим.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
REF_HEIGHT = 1440  # шаблоны хранятся в масштабе экрана высотой 1440
CARD = 187  # размер карточки на таком экране


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    src, name = Path(sys.argv[1]), sys.argv[2].strip().lower()
    if not name.replace("_", "").isalnum():
        sys.exit("Имя карты — латиница/цифры/подчёркивание, например de_overpass")
    img = cv2.imdecode(np.fromfile(str(src), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        sys.exit(f"Не могу открыть {src}")
    view_k = min(1.0, 1000 / img.shape[0])
    view = cv2.resize(img, None, fx=view_k, fy=view_k)
    x, y, w, h = cv2.selectROI(f"Выдели карточку {name} и нажми Enter", view, showCrosshair=False)
    cv2.destroyAllWindows()
    if w < 10 or h < 10:
        sys.exit("Ничего не выделено.")
    x, y, w, h = (round(v / view_k) for v in (x, y, w, h))
    crop = img[y:y + h, x:x + w]
    side = round(CARD * img.shape[0] / REF_HEIGHT)
    if abs(w - h) > 0.15 * max(w, h):
        print(f"Внимание: выделение не квадратное ({w}x{h}), карточка должна быть квадратной.")
    if abs(w - side) > 0.35 * side:
        print(f"Внимание: размер {w}x{h} сильно отличается от ожидаемого ~{side}x{side} — проверь выделение.")
    out = ROOT / "templates" / "maps" / f"{name}.png"
    cv2.imencode(".png", cv2.resize(crop, (CARD, CARD), interpolation=cv2.INTER_AREA))[1].tofile(str(out))
    print(f"Сохранено: {out}\nДобавь '{name}' в map_priority в config.toml и проверь:  python main.py --image {src}")


if __name__ == "__main__":
    main()
