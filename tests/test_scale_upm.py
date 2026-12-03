from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import fontforge

from font_builder.adjust_bizud import scale_upm


def _make_square_font(upm: int, width: int, rect_right: int) -> fontforge.font:
    font = fontforge.font()
    font.encoding = "UnicodeFull"
    font.em = upm
    glyph = font.createChar(0x3042)
    glyph.width = width
    pen = glyph.glyphPen()
    pen.moveTo((0, 0))
    pen.lineTo((rect_right, 0))
    pen.lineTo((rect_right, rect_right))
    pen.lineTo((0, rect_right))
    pen.closePath()
    return font


def _verify_scaled_square(upm: int, expected_right: float) -> None:
    font = _make_square_font(upm=upm, width=upm, rect_right=upm // 2)
    scale_upm(font, 2048)

    if int(font.em) != 2048:
        raise ValueError(f"Expected em=2048, got {font.em}")
    glyph = font[0x3042]
    if glyph.width != 2048:
        raise ValueError(f"Expected width=2048, got {glyph.width}")
    _, _, right, top = glyph.boundingBox()
    if not math.isclose(right, expected_right, abs_tol=1.0):
        raise ValueError(f"Expected right~{expected_right}, got {right}")
    if not math.isclose(top, expected_right, abs_tol=1.0):
        raise ValueError(f"Expected top~{expected_right}, got {top}")
    font.close()


def main() -> int:
    _verify_scaled_square(upm=1000, expected_right=1024.0)
    _verify_scaled_square(upm=2048, expected_right=1024.0)
    print("[OK] scale_upm tests passed (1000->2048 and 2048->2048)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
