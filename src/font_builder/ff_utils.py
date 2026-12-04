from __future__ import annotations

from functools import cache
from importlib import import_module


@cache
def load_fontforge_modules() -> tuple[object, object]:
    fontforge_module = import_module("fontforge")
    ps_mat_module = import_module("psMat")
    return fontforge_module, ps_mat_module


def glyph_exists(font, codepoint: int) -> bool:
    try:
        glyph = font[codepoint]
    except (TypeError, ValueError):
        return False
    return glyph is not None and glyph.isWorthOutputting()


def copy_glyph(source_font, destination_font, codepoint: int) -> bool:
    try:
        glyph = source_font[codepoint]
    except (TypeError, ValueError):
        return False
    if glyph is None or not glyph.isWorthOutputting():
        return False
    source_font.selection.none()
    destination_font.selection.none()
    source_font.selection.select(("unicode",), codepoint)
    source_font.copy()
    destination_font.selection.select(("unicode",), codepoint)
    destination_font.paste()
    return True


def glyph_codepoints(glyph) -> list[int]:
    codepoints: list[int] = []
    if glyph.unicode >= 0:
        codepoints.append(int(glyph.unicode))
    for alt in getattr(glyph, "altuni", None) or ():
        if not alt:
            continue
        uni = alt[0]
        vs = alt[1] if len(alt) > 1 else -1
        if uni is not None and uni >= 0 and vs in (-1, None) and int(uni) not in codepoints:
            codepoints.append(int(uni))
    return codepoints


def encoded_codepoints(font) -> set[int]:
    codepoints: set[int] = set()
    for glyph in font.glyphs():
        if not glyph.isWorthOutputting():
            continue
        codepoints.update(glyph_codepoints(glyph))
    return codepoints


def optimize_glyph_outline(glyph) -> list[str]:
    warnings: list[str] = []
    for op_name, op in (
        ("correctDirection", glyph.correctDirection),
        ("canonicalContours", glyph.canonicalContours),
        ("canonicalStart", glyph.canonicalStart),
    ):
        try:
            op()
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{glyph.glyphname}.{op_name}: {exc}")
    return warnings
