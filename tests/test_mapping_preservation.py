from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.ttProgram import Program

from font_builder.adjust_bizud import classify_codepoint
from font_builder.checks.sources import check_hinting
from font_builder.config import load_config
from font_builder.patch_tables import _subset_font, restore_uvs_from_sfd

if TYPE_CHECKING:
    from fontTools.ttLib import TTFont


def _check(message: str, *, ok: bool) -> None:
    if not ok:
        raise ValueError(message)


def _build_minimal_ttf() -> TTFont:
    glyph_order = [".notdef", "A", "uni00AD", "uni0192", "uni24D0", "uni5026", "uni5026.aalt"]
    fb = FontBuilder(2048, isTTF=True)
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(
        {
            0x0041: "A",
            0x00AD: "uni00AD",
            0x0192: "uni0192",
            0x24D0: "uni24D0",
            0x5026: "uni5026",
        },
    )
    glyf_map = {}
    metrics = {}
    for name in glyph_order:
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0))
        pen.lineTo((500, 0))
        pen.lineTo((500, 500))
        pen.lineTo((0, 500))
        pen.closePath()
        glyf_map[name] = pen.glyph()
        metrics[name] = (2466 if name.startswith("uni5026") else 1233, 0)
    fb.setupGlyf(glyf_map)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=1901, descent=-483)
    fb.setupNameTable({"familyName": "Test", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    return fb.font


def _test_uvs_restore_and_subset() -> None:
    font = _build_minimal_ttf()
    sfd_content = (
        "StartChar: uni5026\n"
        "AltUni2: 005026.0e0101.0\n"
        "EndChar\n"
        "StartChar: uni5026.aalt\n"
        "AltUni2: 005026.0e0100.0\n"
        "EndChar\n"
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        sfd_path = Path(tmpdir) / "bizud.sfd"
        sfd_path.write_text(sfd_content, encoding="utf-8")
        restored = restore_uvs_from_sfd(font, sfd_path)
        _check(f"Expected 2 restored UVS entries, got {restored}", ok=restored == 2)

    _subset_font(font)

    cmap = font.getBestCmap()
    _check("Soft hyphen U+00AD must be excluded", ok=0x00AD not in cmap)
    _check("U+0192 (ƒ) must not be dropped", ok=0x0192 in cmap)
    _check("U+24D0 (ⓐ) must not be dropped", ok=0x24D0 in cmap)
    _check(
        "Unencoded UVS variant glyph must survive subset",
        ok="uni5026.aalt" in font.getGlyphOrder(),
    )

    fmt14_tables = [t for t in font["cmap"].tables if t.format == 14]
    _check("cmap format 14 must survive subset", ok=len(fmt14_tables) == 1)
    uvs = fmt14_tables[0].uvsDict
    _check(
        "nonDefaultUVS must point to variant glyph",
        ok=(0x5026, "uni5026.aalt") in uvs[0xE0100],
    )
    _check("defaultUVS must map to None", ok=(0x5026, None) in uvs[0xE0101])


def _test_no_uvs_source_does_not_create_format14() -> None:
    font = _build_minimal_ttf()
    with tempfile.TemporaryDirectory() as tmpdir:
        sfd_path = Path(tmpdir) / "no_uvs.sfd"
        sfd_path.write_text("StartChar: A\nEndChar\n", encoding="utf-8")
        restored = restore_uvs_from_sfd(font, sfd_path)
        _check(f"Expected 0 restored UVS entries, got {restored}", ok=restored == 0)
    _check(
        "No format 14 table should be created when source has no UVS",
        ok=not any(t.format == 14 for t in font["cmap"].tables),
    )


def _test_classify_preserves_bizud_only_latin() -> None:
    hack_cps = frozenset({0x0041})
    _check(
        "Hack Latin excluded",
        ok=classify_codepoint(0x0041, 1024, 2048, hack_cps) == "exclude",
    )
    _check(
        "BIZUD-only Latin kept",
        ok=classify_codepoint(0x01CD, 2048, 2048, hack_cps) == "full",
    )
    _check(
        "BIZUD-only half kept",
        ok=classify_codepoint(0x0193, 1024, 2048, hack_cps) == "half",
    )
    _check(
        "Yen sign aligned to cap height and baseline",
        ok=classify_codepoint(0x00A5, 1024, 2048, hack_cps) == "half_cap_baseline",
    )
    _check(
        "Overline stays half virtual body",
        ok=classify_codepoint(0x203E, 1024, 2048, hack_cps) == "half",
    )


def _add_minimal_hinting(font: TTFont) -> None:
    for tag in ("fpgm", "prep"):
        table = newTable(tag)
        table.program = Program()
        table.program.fromBytecode(b"\x00")
        font[tag] = table
    cvt = newTable("cvt ")
    cvt.values = [100]
    font["cvt "] = cvt
    font["maxp"].maxFunctionDefs = 1
    font["maxp"].maxSizeOfInstructions = 3
    font["glyf"]["A"].program = Program()
    font["glyf"]["A"].program.fromBytecode(b"\x00\x01\x02")


def _test_check_hinting_detects_violations() -> None:
    config = load_config(Path(__file__).resolve().parents[1] / "config/config.yaml")

    font = _build_minimal_ttf()
    _add_minimal_hinting(font)
    errors = check_hinting(font, font.getBestCmap(), config)
    _check(f"Valid minimal hinted font should pass, got: {errors}", ok=not errors)

    with tempfile.TemporaryDirectory() as tmpdir:
        sfd_path = Path(tmpdir) / "bizud.sfd"
        sfd_path.write_text("StartChar: uni5026.aalt\nAltUni2: 005026.0e0100.0\nEndChar\n")
        restore_uvs_from_sfd(font, sfd_path)
    font["glyf"]["uni5026.aalt"].program = Program()
    font["glyf"]["uni5026.aalt"].program.fromBytecode(b"\x00")
    errors = check_hinting(font, font.getBestCmap(), config)
    _check(
        f"UVS variant with hinting must fail, got: {errors}",
        ok=any("UVS variant" in err for err in errors),
    )

    font2 = _build_minimal_ttf()
    _add_minimal_hinting(font2)
    del font2["fpgm"]
    font2["maxp"].maxSizeOfInstructions = 1
    errors2 = check_hinting(font2, font2.getBestCmap(), config)
    _check(
        f"Missing fpgm must fail, got: {errors2}",
        ok=any("fpgm" in err for err in errors2),
    )
    _check(
        f"Undersized maxSizeOfInstructions must fail, got: {errors2}",
        ok=any("maxSizeOfInstructions" in err for err in errors2),
    )


def main() -> int:
    _test_uvs_restore_and_subset()
    _test_no_uvs_source_does_not_create_format14()
    _test_classify_preserves_bizud_only_latin()
    _test_check_hinting_detects_violations()
    print("[OK] mapping preservation tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
