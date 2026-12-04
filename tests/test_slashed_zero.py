from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import fontforge

from font_builder.adjust_hack import apply_slashed_zero

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _verify_slashed_zero(source_path: Path) -> None:
    font = fontforge.open(str(source_path))
    try:
        glyph = font[0x0030]
        orig_width = glyph.width
        orig_bbox = glyph.boundingBox()

        apply_slashed_zero(font)

        if glyph.width != orig_width:
            raise ValueError(f"{source_path.name}: width changed {orig_width} -> {glyph.width}")
        new_bbox = glyph.boundingBox()
        for orig, new in zip(orig_bbox, new_bbox, strict=True):
            if not math.isclose(orig, new, abs_tol=1.0):
                raise ValueError(f"{source_path.name}: bbox changed {orig_bbox} -> {new_bbox}")

        contours = list(glyph.foreground)
        if len(contours) != 3:
            raise ValueError(f"{source_path.name}: expected 3 contours, got {len(contours)}")

        inner_centers = []
        for contour in sorted(
            contours,
            key=lambda c: (c.boundingBox()[2] - c.boundingBox()[0])
            * (c.boundingBox()[3] - c.boundingBox()[1]),
        )[:2]:
            xmin, ymin, xmax, ymax = contour.boundingBox()
            inner_centers.append(((xmin + xmax) / 2.0, (ymin + ymax) / 2.0))
        dx = inner_centers[0][0] - inner_centers[1][0]
        dy = inner_centers[0][1] - inner_centers[1][1]
        if abs(dy) < 100.0 or dx * dy >= 0:
            raise ValueError(f"{source_path.name}: counters not split diagonally: {inner_centers}")
    finally:
        font.close()


def main() -> int:
    for name in ("Hack-Regular.ttf", "Hack-Bold.ttf"):
        _verify_slashed_zero(PROJECT_ROOT / "sources" / "hack" / name)
    print("[OK] apply_slashed_zero tests passed (Regular and Bold)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
