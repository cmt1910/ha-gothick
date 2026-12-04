from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import unicodedata
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

from font_builder.common import stage_path
from font_builder.config import BuildConfig, load_config
from font_builder.ft_utils import (
    collect_ligature_components,
    compute_ligature_caret_positions,
    compute_x_avg_char_width,
)
from font_builder.merge import PREFERRED_BIZUD_CODEPOINTS
from font_builder.patch_nerd import (
    KEEP_EXISTING_CONFLICTS,
    NERD_SET_SPECS,
    POWERLINE_REPLACE_RANGES,
    is_powerline_divider,
    selected_nerd_sets,
    verify_nerd_source_sha256,
)
from font_builder.patch_nerd import (
    iter_target_codepoints as iter_nerd_target_codepoints,
)
from font_builder.patch_tables import EXPLICIT_EXCLUDED_CODEPOINTS

REQUIRED_NERD_CODEPOINTS = (
    0xE0A0, 0xE0B0, 0xE0B2, 0xE0B8, 0xE0D6, 0xE0D7,  # Powerline / Extra
    0xE200, 0xE300, 0xE606, 0xE620,  # FAE / Weather / Seti (Python, Lua)
    0xE700, 0xE800, 0xE8EF, 0xEA60, 0xEC01, 0xEC1E,  # Devicons / Codicons
    0xED00, 0xEE00, 0xF07B, 0xF2FF, 0xF300,  # Font Awesome / Extra / Logos
    0x26A1, 0xF400, 0xF500, 0xF533,  # Octicons
    0x23FB, 0x23FC, 0x23FD, 0x23FE, 0x2B58,  # IEC Power Symbols
    0xF0001, 0xF08D0, 0xF0903, 0xF1AF0,  # Material Design (incl. unprefixed heart)
)

POWERLINE_LEFT_BLEED_DIVIDERS = (
    0xE0B0, 0xE0B4, 0xE0B8, 0xE0BC, 0xE0C0, 0xE0C8, 0xE0CC, 0xE0D2, 0xE0D6,
)
POWERLINE_RIGHT_BLEED_DIVIDERS = (
    0xE0B2, 0xE0B6, 0xE0BA, 0xE0BE, 0xE0C2, 0xE0CA, 0xE0D4, 0xE0D7,
)
POWERLINE_FLUSH_DIVIDERS = (
    0xE0B1, 0xE0B3, 0xE0B5, 0xE0B7, 0xE0B9, 0xE0BB, 0xE0BD, 0xE0BF,
)
POWERLINE_FULL_HEIGHT_DIVIDERS = (
    *POWERLINE_LEFT_BLEED_DIVIDERS,
    *POWERLINE_RIGHT_BLEED_DIVIDERS,
    *POWERLINE_FLUSH_DIVIDERS,
    0xE0CD, 0xE0CE, 0xE0CF, 0xE0D1,
)

BOX_DRAWING_EDGE_RULES: dict[int, tuple[str, ...]] = {
    **dict.fromkeys((0x2500, 0x2501, 0x2550, 0x2580, 0x2584), ("left", "right")),
    **dict.fromkeys((0x2502, 0x2503, 0x2551, 0x258C, 0x2590), ("bottom", "top")),
    **dict.fromkeys((0x253C, 0x2588), ("left", "right", "bottom", "top")),
    0x250C: ("right", "bottom"),
    0x2510: ("left", "bottom"),
    0x2514: ("right", "top"),
    0x2518: ("left", "top"),
}

LEFT_ALIGNED_PUNCTUATION = (
    0x3001,  # ideographic comma
    0x3002,  # ideographic full stop
    0x300D,  # right corner bracket
    0x300F,  # right white corner bracket
    0xFF09,  # fullwidth right parenthesis
    0xFF61,  # halfwidth ideographic full stop
    0xFF63,  # halfwidth right corner bracket
    0xFF64,  # halfwidth ideographic comma
    0x309B,  # voiced sound mark
    0x309C,  # semi-voiced sound mark
    0xFF9E,  # halfwidth voiced sound mark
    0xFF9F,  # halfwidth semi-voiced sound mark
)
RIGHT_ALIGNED_PUNCTUATION = (
    0x300C,  # left corner bracket
    0x300E,  # left white corner bracket
    0xFF08,  # fullwidth left parenthesis
    0xFF62,  # halfwidth left corner bracket
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate HA-Gothick artifacts.")
    parser.add_argument("fonts", nargs="+", help="Font file(s) to validate")
    parser.add_argument("--config", default="config/config.yaml", help="Path to config.yaml")
    parser.add_argument(
        "--diff-report",
        action="store_true",
        help="Print stage-by-stage cmap and UVS diff summary",
    )
    args = parser.parse_args()

    config = load_config(args.config)
    loaded: list[tuple[Path, TTFont]] = []
    failed = False

    for font_arg in args.fonts:
        font_path = Path(font_arg)
        font = TTFont(str(font_path))
        loaded.append((font_path, font))
        if args.diff_report:
            _print_stage_diff_report(font, config, font_path)
        errors = validate_font(font, config, font_path=font_path)
        if errors:
            failed = True
            for error in errors:
                print(f"[FAIL] {font_path.name}: {error}")
        else:
            print(f"[OK] {font_path.name}")

    if len(loaded) >= 2:
        cross_errors = validate_weight_consistency(loaded)
        if cross_errors:
            failed = True
            for error in cross_errors:
                print(f"[FAIL] cross-weight: {error}")
        else:
            names = ", ".join(path.name for path, _ in loaded)
            print(f"[OK] cross-weight width consistency ({names})")

    if failed:
        raise SystemExit(1)


def validate_font(
    font: TTFont,
    config: BuildConfig,
    *,
    font_path: Path | None = None,
) -> list[str]:
    metrics = config.metrics
    cmap = font.getBestCmap()
    errors = _check_metrics(font, metrics)
    errors.extend(_check_required_mappings(font, cmap))
    errors.extend(_check_typo_ascender(font))
    errors.extend(_check_ligature_carets(font))
    errors.extend(_check_required_width_sets(font, cmap, metrics))
    errors.extend(_check_all_glyph_widths(font, metrics))
    errors.extend(_check_combining_marks(font, cmap, metrics))
    errors.extend(_check_punctuation_balance(font, cmap))
    errors.extend(_check_unique_glyph_names(font))
    errors.extend(_check_nerd_fonts(font, cmap, config))
    errors.extend(_check_box_drawing_and_blocks(font, cmap, config))
    errors.extend(_check_source_mapping_preservation(font, config))
    errors.extend(_check_hinting(font, cmap, config))
    if font_path is not None:
        errors.extend(_check_shaping(font_path, metrics))
    return errors


def validate_weight_consistency(fonts: list[tuple[Path, TTFont]]) -> list[str]:
    errors: list[str] = []
    base_path, base_font = fonts[0]
    base_cmap = base_font.getBestCmap()
    base_hmtx = base_font["hmtx"].metrics

    for other_path, other_font in fonts[1:]:
        other_cmap = other_font.getBestCmap()
        other_hmtx = other_font["hmtx"].metrics
        common_cps = sorted(set(base_cmap) & set(other_cmap))
        mismatches: list[str] = []
        for cp in common_cps:
            base_w = base_hmtx[base_cmap[cp]][0]
            other_w = other_hmtx[other_cmap[cp]][0]
            if base_w != other_w:
                mismatches.append(f"U+{cp:04X} ({base_w} != {other_w})")
        if mismatches:
            sample = ", ".join(mismatches[:10])
            errors.append(
                f"{base_path.name} vs {other_path.name}: "
                f"{len(mismatches)} common codepoints have mismatched widths ({sample})",
            )
    return errors


def _check_metrics(font: TTFont, metrics) -> list[str]:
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


def _check_required_mappings(font: TTFont, cmap: dict[int, str]) -> list[str]:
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


def _check_required_width_sets(font: TTFont, cmap: dict[int, str], metrics) -> list[str]:
    errors: list[str] = []
    # 必須文字セットは欠落を許容しない
    strict_sets = (
        ("ASCII", range(0x20, 0x7F), metrics.half_width),
        ("Halfwidth Katakana/Punct", range(0xFF61, 0xFFA0), metrics.half_width),
        ("Preferred BIZUD Halfwidth", (0x00A5, 0x203E), metrics.half_width),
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


def _check_all_glyph_widths(font: TTFont, metrics) -> list[str]:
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


def _check_combining_marks(font: TTFont, cmap: dict[int, str], metrics) -> list[str]:
    errors: list[str] = []
    hmtx = font["hmtx"].metrics
    gdef_classes = _gdef_class_defs(font)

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
    for cp in (0x3099, 0x309A):
        glyph_name = cmap.get(cp)
        if glyph_name is None:
            continue
        pen = BoundsPen(glyph_set)
        glyph_set[glyph_name].draw(pen)
        if pen.bounds is None:
            errors.append(f"Combining kana mark U+{cp:04X} has empty bounds")
            continue
        x_min, _, x_max, _ = pen.bounds
        if not (-metrics.full_width < x_min < x_max < 0):
            errors.append(
                f"Combining kana mark U+{cp:04X} must sit over previous full-width cell: "
                f"x=[{x_min:.1f}, {x_max:.1f}]",
            )
    return errors


def _gdef_class_defs(font: TTFont) -> dict[str, int]:
    if "GDEF" not in font:
        return {}
    gcd = getattr(font["GDEF"].table, "GlyphClassDef", None)
    if gcd is None or gcd.classDefs is None:
        return {}
    return gcd.classDefs


def _check_punctuation_balance(font: TTFont, cmap: dict[int, str]) -> list[str]:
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
    pen = BoundsPen(glyph_set)
    glyph_set[glyph_name].draw(pen)
    if pen.bounds is None or width <= 0:
        return [f"Punctuation glyph U+{codepoint:04X} has invalid bounds or width"]
    x_min, _, x_max, _ = pen.bounds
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


def _check_shaping(font_path: Path, metrics) -> list[str]:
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


def _check_uvs_shaping(hb_shape: str, font_path: Path, metrics) -> list[str]:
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


def _extract_uvs_map(font: TTFont) -> dict[tuple[int, int], str | None]:
    uvs: dict[tuple[int, int], str | None] = {}
    for table in font["cmap"].tables:
        if table.format != 14:
            continue
        for selector, entries in table.uvsDict.items():
            for codepoint, glyph_name in entries:
                uvs[(codepoint, selector)] = glyph_name
    return uvs


def _infer_weight(font: TTFont, config: BuildConfig) -> str | None:
    subfamily = font["name"].getDebugName(2)
    if not subfamily:
        return None
    for weight_cfg in config.weights:
        if weight_cfg.name.lower() == subfamily.lower():
            return weight_cfg.name
    return None


def _expected_source_mappings(
    config: BuildConfig,
    weight: str,
) -> tuple[set[int], set[tuple[int, int]]] | None:
    hack_path = config.hack_source_path(weight)
    bizud_path = config.bizud_source_path(weight)
    nerd_path = config.nerd_source_path()
    if not (hack_path.exists() and bizud_path.exists() and nerd_path.exists()):
        return None

    hack_font = TTFont(str(hack_path))
    bizud_font = TTFont(str(bizud_path))
    nerd_font = TTFont(str(nerd_path))
    try:
        nerd_targets = set(iter_nerd_target_codepoints(config))
        expected_cps = (
            set(hack_font.getBestCmap() or {})
            | set(bizud_font.getBestCmap() or {})
            | (set(nerd_font.getBestCmap() or {}) & nerd_targets)
        ) - EXPLICIT_EXCLUDED_CODEPOINTS

        expected_uvs: set[tuple[int, int]] = set()
        for src_font in (hack_font, bizud_font, nerd_font):
            for cp, vs in _extract_uvs_map(src_font):
                if cp in expected_cps:
                    expected_uvs.add((cp, vs))
        return expected_cps, expected_uvs
    finally:
        hack_font.close()
        bizud_font.close()
        nerd_font.close()


def _check_source_mapping_preservation(font: TTFont, config: BuildConfig) -> list[str]:
    weight = _infer_weight(font, config)
    if weight is None:
        return []
    expected = _expected_source_mappings(config, weight)
    if expected is None:
        return []

    expected_cps, expected_uvs = expected
    actual_cmap = font.getBestCmap() or {}
    actual_cps = set(actual_cmap)
    errors: list[str] = []

    missing_cps = sorted(expected_cps - actual_cps)
    if missing_cps:
        sample = ", ".join(f"U+{cp:04X}" for cp in missing_cps[:10])
        errors.append(f"Unexplained missing codepoints: {len(missing_cps)} ({sample})")

    actual_uvs = _extract_uvs_map(font)
    glyph_order = set(font.getGlyphOrder())
    if not expected_uvs:
        if actual_uvs:
            errors.append(
                f"Unexpected cmap format 14 entries without source UVS: {len(actual_uvs)}",
            )
        return errors

    missing_uvs = sorted(expected_uvs - set(actual_uvs))
    if missing_uvs:
        sample = ", ".join(f"U+{cp:04X}+U+{vs:04X}" for cp, vs in missing_uvs[:10])
        errors.append(f"Missing UVS entries: {len(missing_uvs)} ({sample})")

    extra_uvs = sorted(set(actual_uvs) - expected_uvs)
    if extra_uvs:
        sample = ", ".join(f"U+{cp:04X}+U+{vs:04X}" for cp, vs in extra_uvs[:10])
        errors.append(f"Unexpected UVS entries not in sources: {len(extra_uvs)} ({sample})")

    broken_targets = [
        f"U+{cp:04X}+U+{vs:04X}->{glyph_name}"
        for (cp, vs), glyph_name in actual_uvs.items()
        if glyph_name is not None and glyph_name not in glyph_order
    ]
    if broken_targets:
        sample = ", ".join(broken_targets[:10])
        errors.append(f"UVS entries referencing missing glyphs: {len(broken_targets)} ({sample})")

    return errors


def _print_stage_diff_report(font: TTFont, config: BuildConfig, font_path: Path) -> None:
    weight = _infer_weight(font, config)
    if weight is None:
        return
    expected = _expected_source_mappings(config, weight)
    if expected is None:
        return
    expected_cps, expected_uvs = expected
    excluded = ", ".join(f"U+{cp:04X}" for cp in sorted(EXPLICIT_EXCLUDED_CODEPOINTS))
    print(
        f"[diff] {font_path.name} ({weight}): "
        f"expected_cmap={len(expected_cps)}, expected_uvs={len(expected_uvs)}, "
        f"explicit_excluded=[{excluded}]",
    )
    for stage in ("hack_adjusted", "hack_hinted", "merged", "nerd_patched", "finalized"):
        p = stage_path(config, stage, weight, ".ttf")
        if not p.exists():
            continue
        stage_font = TTFont(str(p))
        try:
            scmap = stage_font.getBestCmap() or {}
            suvs = _extract_uvs_map(stage_font)
            nondef = sum(1 for target in suvs.values() if target is not None)
            print(
                f"  stage={stage:12s} glyphs={len(stage_font.getGlyphOrder()):5d} "
                f"cmap={len(scmap):5d} uvs={len(suvs):5d} (nondef={nondef})",
            )
        finally:
            stage_font.close()


def _check_typo_ascender(font: TTFont) -> list[str]:
    glyph_name = font.getBestCmap().get(0x00C0)
    if glyph_name is None:
        return ["Agrave glyph is missing"]

    pen = BoundsPen(font.getGlyphSet())
    font.getGlyphSet()[glyph_name].draw(pen)
    if pen.bounds is None:
        return ["/Agrave bounds could not be calculated"]

    _, _, _, y_max = pen.bounds
    if font["OS/2"].sTypoAscender <= y_max:
        return [f"OS/2.sTypoAscender must be greater than /Agrave yMax {int(y_max)}"]
    return []


def _check_ligature_carets(font: TTFont) -> list[str]:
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


def _check_unique_glyph_names(font: TTFont) -> list[str]:
    seen: set[str] = set()
    dups = [name for name in font.getGlyphOrder() if name in seen or seen.add(name)]
    return _format_sample_error("Duplicate glyph names found", dups)


def _glyph_bounds(glyph_set, glyph_name: str) -> tuple[float, float, float, float] | None:
    pen = BoundsPen(glyph_set)
    glyph_set[glyph_name].draw(pen)
    return pen.bounds


def _collect_expected_nerd_codepoints(
    config: BuildConfig,
    selected_sets: tuple[str, ...],
) -> tuple[set[int], list[str]]:
    nerd_path = config.nerd_source_path()
    if not nerd_path.exists():
        return set(), []
    errors: list[str] = []
    try:
        verify_nerd_source_sha256(config)
    except RuntimeError as err:
        errors.append(str(err))

    expected: set[int] = set()
    nerd_font = TTFont(str(nerd_path))
    try:
        nerd_cmap = nerd_font.getBestCmap() or {}
        for set_name in selected_sets:
            spec = NERD_SET_SPECS[set_name]
            in_source = [
                cp
                for start, end in spec.ranges
                for cp in range(start, end + 1)
                if cp in nerd_cmap
            ]
            if len(in_source) != spec.expected_count:
                errors.append(
                    f"Nerd source set '{set_name}' count mismatch: "
                    f"{len(in_source)} != {spec.expected_count}",
                )
            expected.update(in_source)
    finally:
        nerd_font.close()
    return expected, errors


def _format_sample_error(prefix: str, items: list[str]) -> list[str]:
    if not items:
        return []
    sample = ", ".join(items[:10])
    return [f"{prefix}: {len(items)} ({sample})"]


def _check_nerd_glyph_bounds(
    target_cps: set[int],
    cmap: dict[int, str],
    hmtx: dict[str, tuple[int, int]],
    glyph_set,
    metrics,
) -> list[str]:
    win_asc = metrics.win_ascent
    win_desc = -metrics.win_descent
    width_mismatches: list[str] = []
    vertical_overflows: list[str] = []
    horizontal_overflows: list[str] = []

    for cp in sorted(target_cps):
        glyph_name = cmap.get(cp)
        if cp in KEEP_EXISTING_CONFLICTS or glyph_name is None:
            continue
        width = hmtx[glyph_name][0]
        if width != metrics.half_width:
            width_mismatches.append(f"U+{cp:04X}={width}")
        if is_powerline_divider(cp):
            continue
        bounds = _glyph_bounds(glyph_set, glyph_name)
        if bounds is None:
            continue
        x_min, y_min, x_max, y_max = bounds
        if y_min < win_desc - 2 or y_max > win_asc + 2:
            vertical_overflows.append(f"U+{cp:04X}(y=[{y_min:.0f},{y_max:.0f}])")
        if x_min < -10 or x_max > metrics.half_width + 10:
            horizontal_overflows.append(f"U+{cp:04X}(x=[{x_min:.0f},{x_max:.0f}])")

    return [
        *_format_sample_error(
            f"Nerd Fonts advance width != {metrics.half_width}",
            width_mismatches,
        ),
        *_format_sample_error(
            f"Normal Nerd icons exceed vertical cell [{win_desc}, {win_asc}]",
            vertical_overflows,
        ),
        *_format_sample_error(
            f"Normal Nerd icons exceed horizontal cell [0, {metrics.half_width}]",
            horizontal_overflows,
        ),
    ]


def _check_nerd_fonts(
    font: TTFont,
    cmap: dict[int, str],
    config: BuildConfig,
) -> list[str]:
    errors = [
        f"Pomicons glyph U+{cp:04X} must not be present"
        for cp in range(0xE000, 0xE00B)
        if cp in cmap
    ]
    errors.extend(
        f"Required Nerd Fonts glyph missing: U+{cp:04X}"
        for cp in REQUIRED_NERD_CODEPOINTS
        if cp not in cmap
    )

    try:
        selected_sets = selected_nerd_sets(config)
    except ValueError as err:
        return [*errors, str(err)]

    nerd_cps_expected, source_errors = _collect_expected_nerd_codepoints(config, selected_sets)
    errors.extend(source_errors)
    if nerd_cps_expected:
        missing_nerd = sorted(nerd_cps_expected - set(cmap))
        if missing_nerd:
            sample = ", ".join(f"U+{cp:04X}" for cp in missing_nerd[:10])
            errors.append(
                f"Missing Nerd Fonts codepoints from selected sets: "
                f"{len(missing_nerd)} ({sample})",
            )

    target_cps = nerd_cps_expected or (set(iter_nerd_target_codepoints(config)) & set(cmap))
    glyph_set = font.getGlyphSet()
    errors.extend(
        _check_nerd_glyph_bounds(target_cps, cmap, font["hmtx"].metrics, glyph_set, config.metrics),
    )
    errors.extend(_check_powerline_dividers(cmap, glyph_set, config.metrics))
    return errors


def _check_powerline_dividers(cmap: dict[int, str], glyph_set, metrics) -> list[str]:
    errors: list[str] = []
    win_asc = metrics.win_ascent
    win_desc = -metrics.win_descent
    half_w = metrics.half_width
    tol = 3.0

    for cp in POWERLINE_FULL_HEIGHT_DIVIDERS:
        glyph_name = cmap.get(cp)
        if glyph_name is None:
            errors.append(f"Powerline divider missing: U+{cp:04X}")
            continue
        bounds = _glyph_bounds(glyph_set, glyph_name)
        if bounds is None:
            errors.append(f"Powerline divider U+{cp:04X} has empty bounds")
            continue
        x_min, y_min, x_max, y_max = bounds
        if y_min > win_desc + tol or y_max < win_asc - tol:
            errors.append(
                f"Powerline divider U+{cp:04X} does not reach vertical cell "
                f"[{win_desc}, {win_asc}]: y=[{y_min:.1f}, {y_max:.1f}]",
            )
        if cp in POWERLINE_LEFT_BLEED_DIVIDERS and (x_min >= 0 or x_max < half_w - tol):
            errors.append(
                f"Powerline left-bleed divider U+{cp:04X} edge mismatch: "
                f"x=[{x_min:.1f}, {x_max:.1f}]",
            )
        if cp in POWERLINE_RIGHT_BLEED_DIVIDERS and (x_min > tol or x_max <= half_w):
            errors.append(
                f"Powerline right-bleed divider U+{cp:04X} edge mismatch: "
                f"x=[{x_min:.1f}, {x_max:.1f}]",
            )
        if cp in POWERLINE_FLUSH_DIVIDERS and (x_min > tol or x_max < half_w - tol):
            errors.append(
                f"Powerline flush divider U+{cp:04X} edge mismatch: "
                f"x=[{x_min:.1f}, {x_max:.1f}]",
            )
    return errors


def _check_box_drawing_edges(cmap: dict[int, str], glyph_set, metrics) -> list[str]:
    errors: list[str] = []
    win_asc, win_desc, half_w = metrics.win_ascent, -metrics.win_descent, metrics.half_width

    for cp, edges in BOX_DRAWING_EDGE_RULES.items():
        glyph_name = cmap.get(cp)
        if glyph_name is None:
            continue
        bounds = _glyph_bounds(glyph_set, glyph_name)
        if bounds is None:
            errors.append(f"Box/block U+{cp:04X} has empty bounds")
            continue
        edge_checks = (
            ("left", bounds[0] > 0, f"x_min={bounds[0]:.1f}"),
            ("right", bounds[2] < half_w, f"x_max={bounds[2]:.1f}"),
            ("bottom", bounds[1] > win_desc, f"y_min={bounds[1]:.1f}"),
            ("top", bounds[3] < win_asc, f"y_max={bounds[3]:.1f}"),
        )
        errors.extend(
            f"Box/block U+{cp:04X} misses {side} edge: {detail}"
            for side, failed, detail in edge_checks
            if side in edges and failed
        )
    return errors


def _check_box_drawing_hack_preservation(
    font: TTFont,
    cmap: dict[int, str],
    glyph_set,
    config: BuildConfig,
) -> list[str]:
    weight = _infer_weight(font, config)
    if weight is None:
        return []
    hack_path = config.hack_source_path(weight)
    if not hack_path.exists():
        return []

    hack_font = TTFont(str(hack_path))
    try:
        hack_cmap = hack_font.getBestCmap() or {}
        hack_gset = hack_font.getGlyphSet()
        drifted: list[str] = []
        for cp in range(0x2500, 0x25A0):
            if cp not in cmap or cp not in hack_cmap:
                continue
            actual_b = _glyph_bounds(glyph_set, cmap[cp])
            hack_b = _glyph_bounds(hack_gset, hack_cmap[cp])
            if actual_b is None or hack_b is None:
                continue
            if any(abs(a - h) > 2.0 for a, h in zip(actual_b, hack_b, strict=True)):
                drifted.append(f"U+{cp:04X}")
        if not drifted:
            return []
        sample = ", ".join(drifted[:10])
        return [f"Box/block glyphs drifted from Hack source ({len(drifted)}): {sample}"]
    finally:
        hack_font.close()


def _check_box_drawing_and_blocks(
    font: TTFont,
    cmap: dict[int, str],
    config: BuildConfig,
) -> list[str]:
    errors: list[str] = []
    half_w = config.metrics.half_width
    hmtx = font["hmtx"].metrics
    glyph_set = font.getGlyphSet()

    for cp in range(0x2500, 0x25A0):
        glyph_name = cmap.get(cp)
        if glyph_name is None:
            errors.append(f"Box drawing/block glyph missing: U+{cp:04X}")
            continue
        width = hmtx[glyph_name][0]
        if width != half_w:
            errors.append(f"Box drawing/block U+{cp:04X} width mismatch: {width} != {half_w}")

    errors.extend(_check_box_drawing_edges(cmap, glyph_set, config.metrics))
    errors.extend(_check_box_drawing_hack_preservation(font, cmap, glyph_set, config))
    return errors


def _glyph_instruction_length(font: TTFont, glyph_name: str) -> int:
    glyph = font["glyf"][glyph_name]
    program = getattr(glyph, "program", None)
    if program is None:
        return 0
    return len(program.getBytecode())


def _collect_hack_hint_sources(
    config: BuildConfig,
    weight: str,
) -> tuple[set[int], set[str], set[int]] | None:
    hack_path = config.hack_source_path(weight)
    if not hack_path.exists():
        return None

    hack_font = TTFont(str(hack_path))
    try:
        hack_cps = set(hack_font.getBestCmap() or {})
        hack_glyph_names = set(hack_font.getGlyphOrder())
    finally:
        hack_font.close()

    common_hack_cps = set(hack_cps)
    for weight_cfg in config.weights:
        if weight_cfg.name == weight:
            continue
        other_path = config.hack_source_path(weight_cfg.name)
        if not other_path.exists():
            continue
        other_font = TTFont(str(other_path))
        try:
            common_hack_cps &= set(other_font.getBestCmap() or {})
        finally:
            other_font.close()

    weight_override_cps: set[int] = set()
    bizud_path = config.bizud_source_path(weight)
    if bizud_path.exists():
        bizud_font = TTFont(str(bizud_path))
        try:
            bizud_cps = set(bizud_font.getBestCmap() or {})
            weight_override_cps = (hack_cps - common_hack_cps) & bizud_cps
        finally:
            bizud_font.close()

    powerline_replace_cps = {
        cp for start, end in POWERLINE_REPLACE_RANGES for cp in range(start, end + 1)
    }
    non_hack_cps = set(PREFERRED_BIZUD_CODEPOINTS) | powerline_replace_cps | weight_override_cps
    return hack_cps, hack_glyph_names, non_hack_cps


def _check_hinting_tables(font: TTFont) -> list[str]:
    errors = [
        f"Hinting table '{tag}' is missing or empty"
        for tag in ("fpgm", "prep")
        if tag not in font or not font[tag].program.getBytecode()
    ]
    if "cvt " not in font or not font["cvt "].values:
        errors.append("Hinting table 'cvt ' is missing or empty")
    return errors


def _check_non_hack_hinting(
    cmap: dict[int, str],
    hinted_lengths: dict[str, int],
    uvs_nondefault_glyphs: set[str],
    sources: tuple[set[int], set[str], set[int]] | None,
) -> list[str]:
    if sources is None:
        hinted_preferred = [
            f"U+{cp:04X}"
            for cp in PREFERRED_BIZUD_CODEPOINTS
            if (gname := cmap.get(cp)) is not None and gname in hinted_lengths
        ]
        return _format_sample_error("Preferred BIZUD glyphs must be unhinted", hinted_preferred)

    hack_cps, hack_glyph_names, non_hack_cps = sources
    glyph_to_cps: dict[str, set[int]] = {}
    for cp, gname in cmap.items():
        glyph_to_cps.setdefault(gname, set()).add(cp)

    unexpected_hinted: list[str] = []
    for gname in sorted(hinted_lengths):
        if gname in uvs_nondefault_glyphs:
            continue
        cps = glyph_to_cps.get(gname)
        if cps:
            if (cps & non_hack_cps) or not (cps & hack_cps):
                cp_label = ",".join(f"U+{cp:04X}" for cp in sorted(cps))
                unexpected_hinted.append(f"{gname}({cp_label})")
        elif gname not in hack_glyph_names:
            unexpected_hinted.append(f"{gname}(unencoded)")

    return _format_sample_error("Non-Hack glyphs must not have hinting", unexpected_hinted)


def _check_hinting(
    font: TTFont,
    cmap: dict[int, str],
    config: BuildConfig,
) -> list[str]:
    errors = _check_hinting_tables(font)
    if "glyf" not in font or "maxp" not in font:
        return [*errors, "Missing 'glyf' or 'maxp' table for hinting check"]

    hinted_lengths = {
        name: length
        for name in font.getGlyphOrder()
        if (length := _glyph_instruction_length(font, name)) > 0
    }
    max_instr = max(hinted_lengths.values(), default=0)
    if max_instr == 0:
        errors.append("No glyphs contain TrueType hinting instructions")
    if font["maxp"].maxSizeOfInstructions < max_instr:
        errors.append(
            f"maxp.maxSizeOfInstructions ({font['maxp'].maxSizeOfInstructions}) "
            f"< max glyph instruction size ({max_instr})",
        )
    if font["maxp"].maxFunctionDefs <= 0:
        errors.append(f"maxp.maxFunctionDefs must be positive, got {font['maxp'].maxFunctionDefs}")

    missing_ascii_hints = [
        f"U+{cp:04X}"
        for cp in range(0x21, 0x7F)
        if (gname := cmap.get(cp)) is not None and gname not in hinted_lengths
    ]
    errors.extend(_format_sample_error("ASCII glyphs missing hinting", missing_ascii_hints))

    uvs_nondefault_glyphs = {
        target for target in _extract_uvs_map(font).values() if target is not None
    }
    hinted_uvs = sorted(g for g in uvs_nondefault_glyphs if g in hinted_lengths)
    errors.extend(_format_sample_error("UVS variant glyphs must be unhinted", hinted_uvs))

    weight = _infer_weight(font, config)
    sources = _collect_hack_hint_sources(config, weight) if weight is not None else None
    errors.extend(_check_non_hack_hinting(cmap, hinted_lengths, uvs_nondefault_glyphs, sources))
    return errors


if __name__ == "__main__":
    main()
