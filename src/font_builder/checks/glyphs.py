from __future__ import annotations

from typing import TYPE_CHECKING

from fontTools.ttLib import TTFont

from font_builder.adjust_hack import compute_vertical_cell_transform
from font_builder.checks import format_sample_error, infer_weight
from font_builder.ft_utils import glyph_bounds
from font_builder.nerd_specs import (
    KEEP_EXISTING_CONFLICTS,
    NERD_SET_SPECS,
    is_powerline_divider,
    iter_target_codepoints,
    selected_nerd_sets,
    verify_nerd_source_sha256,
)

if TYPE_CHECKING:
    from font_builder.config import BuildConfig, MetricsConfig

REQUIRED_NERD_CODEPOINTS = (
    0xE0A0, 0xE0B0, 0xE0B2, 0xE0B8, 0xE0D6, 0xE0D7,
    0xE200, 0xE300, 0xE606, 0xE620,
    0xE700, 0xE800, 0xE8EF, 0xEA60, 0xEC01, 0xEC1E,
    0xED00, 0xEE00, 0xF07B, 0xF2FF, 0xF300,
    0x26A1, 0xF400, 0xF500, 0xF533,
    0x23FB, 0x23FC, 0x23FD, 0x23FE, 0x2B58,
    0xF0001, 0xF08D0, 0xF0903, 0xF1AF0,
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


def _check_nerd_glyph_bounds(
    target_cps: set[int],
    cmap: dict[int, str],
    hmtx: dict[str, tuple[int, int]],
    glyph_set,
    metrics: MetricsConfig,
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
        bounds = glyph_bounds(glyph_set, glyph_name)
        if bounds is None:
            continue
        x_min, y_min, x_max, y_max = bounds
        if y_min < win_desc - 2 or y_max > win_asc + 2:
            vertical_overflows.append(f"U+{cp:04X}(y=[{y_min:.0f},{y_max:.0f}])")
        if x_min < -10 or x_max > metrics.half_width + 10:
            horizontal_overflows.append(f"U+{cp:04X}(x=[{x_min:.0f},{x_max:.0f}])")

    return [
        *format_sample_error(
            f"Nerd Fonts advance width != {metrics.half_width}",
            width_mismatches,
        ),
        *format_sample_error(
            f"Normal Nerd icons exceed vertical cell [{win_desc}, {win_asc}]",
            vertical_overflows,
        ),
        *format_sample_error(
            f"Normal Nerd icons exceed horizontal cell [0, {metrics.half_width}]",
            horizontal_overflows,
        ),
    ]


def check_nerd_fonts(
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

    target_cps = nerd_cps_expected or (set(iter_target_codepoints(config)) & set(cmap))
    glyph_set = font.getGlyphSet()
    errors.extend(
        _check_nerd_glyph_bounds(target_cps, cmap, font["hmtx"].metrics, glyph_set, config.metrics),
    )
    errors.extend(_check_powerline_dividers(cmap, glyph_set, config.metrics))
    return errors


def _check_powerline_dividers(
    cmap: dict[int, str],
    glyph_set,
    metrics: MetricsConfig,
) -> list[str]:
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
        bounds = glyph_bounds(glyph_set, glyph_name)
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


def _check_box_drawing_edges(
    cmap: dict[int, str],
    glyph_set,
    metrics: MetricsConfig,
) -> list[str]:
    errors: list[str] = []
    win_asc, win_desc, half_w = metrics.win_ascent, -metrics.win_descent, metrics.half_width

    for cp, edges in BOX_DRAWING_EDGE_RULES.items():
        glyph_name = cmap.get(cp)
        if glyph_name is None:
            continue
        bounds = glyph_bounds(glyph_set, glyph_name)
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
    weight = infer_weight(font, config)
    if weight is None:
        return []
    hack_path = config.hack_source_path(weight)
    if not hack_path.exists():
        return []

    hack_font = TTFont(str(hack_path))
    try:
        hack_cmap = hack_font.getBestCmap() or {}
        hack_gset = hack_font.getGlyphSet()
        source_vbounds = (-hack_font["OS/2"].usWinDescent, hack_font["OS/2"].usWinAscent)
        target_vbounds = (-config.metrics.win_descent, config.metrics.win_ascent)
        sy, ty = compute_vertical_cell_transform(source_vbounds, target_vbounds)
        drifted: list[str] = []
        for cp in range(0x2500, 0x25A0):
            if cp not in cmap or cp not in hack_cmap:
                continue
            actual_b = glyph_bounds(glyph_set, cmap[cp])
            hack_b = glyph_bounds(hack_gset, hack_cmap[cp])
            if actual_b is None or hack_b is None:
                continue
            expected_b = (hack_b[0], hack_b[1] * sy + ty, hack_b[2], hack_b[3] * sy + ty)
            if any(abs(a - e) > 2.0 for a, e in zip(actual_b, expected_b, strict=True)):
                drifted.append(f"U+{cp:04X}")
        if not drifted:
            return []
        sample = ", ".join(drifted[:10])
        return [f"Box/block glyphs drifted from Hack source ({len(drifted)}): {sample}"]
    finally:
        hack_font.close()


def check_box_drawing_and_blocks(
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
