"""Add a template for a new map (e.g. when Valve changes the Premier map pool).

1. Take a screenshot of the map voting screen (F12 in Steam, Win+Alt+PrtScn, or one from debug/).
2. Run:  python tools/add_map_template.py path/to/screenshot.png de_overpass
3. In the window that opens, drag a box EXACTLY along the card's white border and press Enter.

The card must not be picked (no green check mark / border). A thumbs-up vote in the center is fine.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
REF_HEIGHT = 1440  # templates are stored at the scale of a 1440-pixel-high screen
CARD = 187  # card size on such a screen


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    src, name = Path(sys.argv[1]), sys.argv[2].strip().lower()
    if not name.replace("_", "").isalnum() or not name.isascii():
        sys.exit("Map name must be latin letters/digits/underscores, e.g. de_overpass")
    img = cv2.imdecode(np.fromfile(str(src), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        sys.exit(f"Cannot open {src}")
    view_k = min(1.0, 1000 / img.shape[0])
    view = cv2.resize(img, None, fx=view_k, fy=view_k)
    x, y, w, h = cv2.selectROI(f"Select the {name} card and press Enter", view, showCrosshair=False)
    cv2.destroyAllWindows()
    if w < 10 or h < 10:
        sys.exit("Nothing selected.")
    x, y, w, h = (round(v / view_k) for v in (x, y, w, h))
    crop = img[y:y + h, x:x + w]
    side = round(CARD * img.shape[0] / REF_HEIGHT)
    if abs(w - h) > 0.15 * max(w, h):
        print(f"Warning: the selection is not square ({w}x{h}); map cards are square.")
    if abs(w - side) > 0.35 * side:
        print(f"Warning: size {w}x{h} is far from the expected ~{side}x{side}; check the selection.")
    out = ROOT / "templates" / "maps" / f"{name}.png"
    cv2.imencode(".png", cv2.resize(crop, (CARD, CARD), interpolation=cv2.INTER_AREA))[1].tofile(str(out))
    print(f"Saved: {out}\nAdd '{name}' to map_priority in config.toml and check:  python main.py --image {src}")


if __name__ == "__main__":
    main()
