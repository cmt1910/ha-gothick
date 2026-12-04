from __future__ import annotations

import json
import shutil
import subprocess
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING

from font_builder.checks import format_sample_error
from font_builder.ft_utils import (
    collect_ligature_components,
    compute_ligature_caret_positions,
    compute_x_avg_char_width,
    gdef_class_defs,
    glyph_bounds,
)
from font_builder.policy import COMBINING_KANA_MARKS, PREFERRED_BIZUD_CODEPOINTS

if TYPE_CHECKING:
    from fontTools.ttLib import TTFont

    from font_builder.config import MetricsConfig

LEFT_ALIGNED_PUNCTUATION = (
    0x3001,
    0x3002,
    0x300D,
    0x300F,
    0xFF09,
    0xFF61,
    0xFF63,
    0xFF64,
    0x309B,
    0x309C,
    0xFF9E,
    0xFF9F,
)
RIGHT_ALIGNED_PUNCTUATION = (
    0x300C,
    0x300E,
    0xFF08,
    0xFF62,
)


def check_metrics(font: TTFont, metrics: MetricsConfig) -> list[str]:
    errors: list[str] = []
    expected_xavg = compute_x_avg_char_width(font)
    checks = (
        (font["post"].isFixedPitch, 1, "post.isFixedPitch must be 1"),
        (font["post"].formatType, 2.0, "post.formatType must be 2.0"),
        (font["OS/2"].panose.bProportion, 9, "OS/2.panose.bProportion must be 9"),
        (font["OS/2"].xAvgCharWidth, expected_xavg, f"OS/2.xAvgCharWidth must be {expected_xavg}"),
        (font["head"].unitsPerEm, metrics.upm, f"head.unitsPerEm must be {metrics.upm}"),
        (
            font["OS/2"].sTypoAscender,
            metrics.typo_ascender,
            f"OS/2.sTypoAscender must be {metrics.typo_ascender}",
        ),
        (
            font["OS/2"].sTypoDescender,
            metrics.typo_descender,
            f"OS/2.sTypoDescender must be {metrics.typo_descender}",
        ),
        (font["OS/2"].sTypoLineGap, 0, "OS/2.sTypoLineGap must be 0"),
        (font["hhea"].ascent, metrics.win_ascent, f"hhea.ascent must be {metrics.win_ascent}"),
        (
            font["hhea"].descent,
            -metrics.win_descent,
            f"hhea.descent must be {-metrics.win_descent}",
        ),
        (font["hhea"].lineGap, 0, "hhea.lineGap must be 0"),
    )
    for actual, expected, message in checks:
        if actual != expected:
            errors.append(message)
    return errors


def check_required_mappings(font: TTFont, cmap: dict[int, str]) -> list[str]:
    errors: list[str] = []
    presence_checks = (
        (0xE0A0, True, "Powerline glyph U+E0A0 is missing"),
        (0xE000, False, "Pomicons glyph U+E000 must not be present"),
        (0x00AD, False, "Soft Hyphen U+00AD must not be present"),
        (0x3099, True, "Combining voiced sound mark U+3099 is missing"),
        (0x309A, True, "Combining semi-voiced sound mark U+309A is missing"),
    )
    for codepoint, should_exist, message in presence_checks:
        exists = codepoint in cmap
        if exists != should_exist:
            errors.append(message)

    formats = {table.format for table in font["cmap"].tables}
    if 4 not in formats:
        errors.append("cmap format 4 is missing")
    if 12 not in formats:
        errors.append("cmap format 12 is missing")
    return errors


def check_required_width_sets(
    font: TTFont,
    cmap: dict[int, str],
    metrics: MetricsConfig,
) -> list[str]:
    errors: list[str] = []
    # 必須文字セットは欠落を許容しない
    strict_sets = (
        ("ASCII", range(0x20, 0x7F), metrics.half_width),
        ("Halfwidth Katakana/Punct", range(0xFF61, 0xFFA0), metrics.half_width),
        ("Preferred BIZUD Halfwidth", PREFERRED_BIZUD_CODEPOINTS, metrics.half_width),
        ("Katakana Extensions", range(0x31F0, 0x3200), metrics.full_width),
        (
            "Fullwidth Punctuation",
            (0x3001, 0x3002, 0x300C, 0x300D, 0x300E, 0x300F),
            metrics.full_width,
        ),
    )
    hmtx = font["hmtx"].metrics
    for label, codepoints, expected_width in strict_sets:
        spec = (label, codepoints, expected_width)
        errors.extend(_check_widths(hmtx, cmap, spec, require_all=True))

    sample_sets = (
        ("Hiragana", range(0x3041, 0x3097), metrics.full_width),
        ("Katakana", range(0x30A1, 0x30FB), metrics.full_width),
        ("CJK sample", range(0x4E00, 0x4E50), metrics.full_width),
        ("CJK Ext A/B sample", (0x3400, 0x2000B, 0x29FCE, 0x29FD7), metrics.full_width),
    )
    for label, codepoints, expected_width in sample_sets:
        spec = (label, codepoints, expected_width)
        errors.extend(_check_widths(hmtx, cmap, spec, require_all=False))
    return errors


def _check_widths(
    hmtx: dict[str, tuple[int, int]],
    cmap: dict[int, str],
    spec: tuple[str, object, int],
    *,
    require_all: bool,
) -> list[str]:
    label, codepoints, expected_width = spec
    errors: list[str] = []
    present = 0
    for codepoint in codepoints:
        glyph_name = cmap.get(codepoint)
        if glyph_name is None:
            if require_all:
                errors.append(f"{label} glyph missing: U+{codepoint:04X}")
            continue
        present += 1
        width, _ = hmtx[glyph_name]
        if width != expected_width:
            errors.append(
                f"{label} width mismatch for U+{codepoint:04X}: {width} != {expected_width}",
            )
    if present == 0:
        errors.append(f"{label} glyphs are missing")
    return errors


def check_all_glyph_widths(font: TTFont, metrics: MetricsConfig) -> list[str]:
    allowed = {0, metrics.half_width, metrics.full_width}
    hmtx = font["hmtx"].metrics
    unexpected = [
        f"{glyph_name}={width}"
        for glyph_name in font.getGlyphOrder()
        if (width := hmtx[glyph_name][0]) not in allowed
    ]
    if not unexpected:
        return []
    sample = ", ".join(unexpected[:10])
    return [
        f"Unexpected glyph widths outside {sorted(allowed)}: "
        f"{len(unexpected)} glyphs ({sample})",
    ]


def check_combining_marks(
    font: TTFont,
    cmap: dict[int, str],
    metrics: MetricsConfig,
) -> list[str]:
    errors: list[str] = []
    hmtx = font["hmtx"].metrics
    gdef_classes = gdef_class_defs(font)

    for cp, glyph_name in sorted(cmap.items()):
        if unicodedata.category(chr(cp)) not in ("Mn", "Me"):
            continue
        width = hmtx[glyph_name][0]
        if width != 0:
            errors.append(f"Combining mark U+{cp:04X} ({glyph_name}) width must be 0, got {width}")
        if gdef_classes.get(glyph_name) != 3:
            errors.append(
                f"Combining mark U+{cp:04X} ({glyph_name}) GDEF GlyphClassDef must be 3, "
                f"got {gdef_classes.get(glyph_name)}",
            )

    glyph_set = font.getGlyphSet()
    for cp in sorted(COMBINING_KANA_MARKS):
        glyph_name = cmap.get(cp)
        if glyph_name is None:
            continue
        bounds = glyph_bounds(glyph_set, glyph_name)
        if bounds is None:
            errors.append(f"Combining kana mark U+{cp:04X} has empty bounds")
            continue
        x_min, _, x_max, _ = bounds
        if not (-metrics.full_width < x_min < x_max < 0):
            errors.append(
                f"Combining kana mark U+{cp:04X} must sit over previous full-width cell: "
                f"x=[{x_min:.1f}, {x_max:.1f}]",
            )
    return errors


def check_punctuation_balance(font: TTFont, cmap: dict[int, str]) -> list[str]:
    errors: list[str] = []
    hmtx = font["hmtx"].metrics
    glyph_set = font.getGlyphSet()

    for cp in LEFT_ALIGNED_PUNCTUATION:
        errors.extend(_check_horizontal_side(cp, cmap, hmtx, glyph_set, expect_left=True))
    for cp in RIGHT_ALIGNED_PUNCTUATION:
        errors.extend(_check_horizontal_side(cp, cmap, hmtx, glyph_set, expect_left=False))
    return errors


def _check_horizontal_side(
    codepoint: int,
    cmap: dict[int, str],
    hmtx: dict[str, tuple[int, int]],
    glyph_set,
    *,
    expect_left: bool,
) -> list[str]:
    glyph_name = cmap.get(codepoint)
    if glyph_name is None:
        return [f"Punctuation glyph missing: U+{codepoint:04X}"]
    width = hmtx[glyph_name][0]
    bounds = glyph_bounds(glyph_set, glyph_name)
    if bounds is None or width <= 0:
        return [f"Punctuation glyph U+{codepoint:04X} has invalid bounds or width"]
    x_min, _, x_max, _ = bounds
    center_ratio = ((x_min + x_max) / 2.0) / width
    if expect_left and center_ratio >= 0.48:
        return [
            f"Left-aligned glyph U+{codepoint:04X} lost asymmetry: center_ratio={center_ratio:.3f}",
        ]
    if not expect_left and center_ratio <= 0.52:
        return [
            f"Right-aligned glyph U+{codepoint:04X} lost asymmetry: "
            f"center_ratio={center_ratio:.3f}",
        ]
    return []


def check_typo_ascender(font: TTFont) -> list[str]:
    glyph_name = font.getBestCmap().get(0x00C0)
    if glyph_name is None:
        return ["Agrave glyph is missing"]

    bounds = glyph_bounds(font.getGlyphSet(), glyph_name)
    if bounds is None:
        return ["/Agrave bounds could not be calculated"]

    _, _, _, y_max = bounds
    if font["OS/2"].sTypoAscender <= y_max:
        return [f"OS/2.sTypoAscender must be greater than /Agrave yMax {int(y_max)}"]
    return []


def check_ligature_carets(font: TTFont) -> list[str]:
    ligatures = collect_ligature_components(font)
    if not ligatures:
        return []
    if "GDEF" not in font or getattr(font["GDEF"].table, "LigCaretList", None) is None:
        return ["GDEF LigCaretList must exist for GSUB ligatures"]

    lig_caret_list = font["GDEF"].table.LigCaretList
    coverage = getattr(getattr(lig_caret_list, "Coverage", None), "glyphs", []) or []
    errors: list[str] = []
    for glyph_name, components in ligatures.items():
        if glyph_name not in coverage:
            errors.append(f"Ligature caret missing for {glyph_name}")
            continue
        coverage_index = coverage.index(glyph_name)
        lig_glyph = lig_caret_list.LigGlyph[coverage_index]
        expected_positions = compute_ligature_caret_positions(font, glyph_name, components)
        if lig_glyph.CaretCount != len(expected_positions):
            errors.append(f"Ligature caret count mismatch for {glyph_name}")
            continue
        actual_positions = [caret.Coordinate for caret in lig_glyph.CaretValue]
        if actual_positions != expected_positions:
            errors.append(
                "Ligature caret positions mismatch for "
                f"{glyph_name}: {actual_positions} != {expected_positions}",
            )
    return errors


def check_unique_glyph_names(font: TTFont) -> list[str]:
    seen: set[str] = set()
    dups = [name for name in font.getGlyphOrder() if name in seen or seen.add(name)]
    return format_sample_error("Duplicate glyph names found", dups)


def check_shaping(font_path: Path, metrics: MetricsConfig) -> list[str]:
    hb_shape = shutil.which("hb-shape")
    if hb_shape is None:
        return []

    errors: list[str] = []
    cases = (
        ("が", metrics.full_width, 1),
        ("か\u3099", metrics.full_width, 1),
        ("ぱ", metrics.full_width, 1),
        ("は\u309A", metrics.full_width, 1),
        ("か\u309A", metrics.full_width, 1),
        ("あ\u3099", metrics.full_width, 2),
        ("ABCあいうがか\u3099123", metrics.half_width * 6 + metrics.full_width * 5, 11),
    )
    for text, expected_advance, expected_len in cases:
        completed = subprocess.run(
            [hb_shape, "--output-format=json", str(font_path), text],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            errors.append(f"hb-shape failed for {text!r}: {completed.stderr.strip()}")
            continue
        glyphs = json.loads(completed.stdout)
        total_advance = sum(int(item["ax"]) for item in glyphs)
        if len(glyphs) != expected_len or total_advance != expected_advance:
            errors.append(
                f"Shaping mismatch for {text!r}: count={len(glyphs)} (expected {expected_len}), "
                f"advance={total_advance} (expected {expected_advance}), raw={glyphs}",
            )

    errors.extend(_check_uvs_shaping(hb_shape, font_path, metrics))
    return errors


def _check_uvs_shaping(hb_shape: str, font_path: Path, metrics: MetricsConfig) -> list[str]:
    base_res = subprocess.run(
        [hb_shape, "--output-format=json", str(font_path), "\u5026"],
        check=False,
        capture_output=True,
        text=True,
    )
    ivs_res = subprocess.run(
        [hb_shape, "--output-format=json", str(font_path), "\u5026\U000E0100"],
        check=False,
        capture_output=True,
        text=True,
    )
    if base_res.returncode != 0 or ivs_res.returncode != 0:
        return ["hb-shape failed during UVS shaping check"]
    base_glyphs = json.loads(base_res.stdout)
    ivs_glyphs = json.loads(ivs_res.stdout)
    if len(ivs_glyphs) != 1 or int(ivs_glyphs[0]["ax"]) != metrics.full_width:
        return [f"IVS shaping width mismatch for U+5026+U+E0100: {ivs_glyphs}"]
    if base_glyphs and ivs_glyphs[0]["g"] == base_glyphs[0]["g"]:
        return [f"IVS U+5026+U+E0100 did not select variant glyph: {ivs_glyphs}"]
    return []
