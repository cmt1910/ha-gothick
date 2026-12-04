from __future__ import annotations

import math
from collections.abc import Iterable

from font_builder.common import parse_common_args, stage_path
from font_builder.ff_utils import glyph_exists, load_fontforge_modules, optimize_glyph_outline


def iter_target_codepoints() -> Iterable[int]:
    ranges = (
        (0x0020, 0x007E),
        (0x00A0, 0x00FF),
        (0x0100, 0x024F),
    )
    for start, end in ranges:
        yield from range(start, end + 1)


def center_glyph_horizontally(glyph, target_width: int) -> None:
    _, ps_mat = load_fontforge_modules()
    bbox = glyph.boundingBox()
    left, _, right, _ = bbox
    outline_width = right - left
    offset = (target_width - outline_width) / 2.0 - left
    glyph.transform(ps_mat.translate(offset, 0))
    glyph.width = target_width


def normalize_hack_glyph_width(glyph, target_width: int) -> bool:
    _, ps_mat = load_fontforge_modules()
    current_width = glyph.width
    if current_width <= 0:
        glyph.width = target_width
        return True
    if current_width == target_width:
        return False
    scale = target_width / current_width
    glyph.transform(ps_mat.scale(scale, scale))
    center_glyph_horizontally(glyph, target_width)
    return True


def apply_slashed_zero(font) -> None:
    fontforge_module, _ = load_fontforge_modules()
    if not glyph_exists(font, 0x0030):
        return
    glyph = font[0x0030]
    layer = glyph.foreground
    contours: list[tuple[float, object, tuple[float, float, float, float]]] = []
    for contour in layer:
        xmin, ymin, xmax, ymax = contour.boundingBox()
        contours.append(((xmax - xmin) * (ymax - ymin), contour, (xmin, ymin, xmax, ymax)))
    if len(contours) < 2:
        return
    contours.sort(key=lambda item: item[0], reverse=True)
    _, outer_contour, (ox0, _, ox1, _) = contours[0]
    _, inner_contour, (ix0, iy0, ix1, iy1) = contours[1]

    cx = (ix0 + ix1) / 2.0
    cy = (iy0 + iy1) / 2.0
    inner_w = ix1 - ix0
    inner_h = iy1 - iy0
    v_stem = ((ox1 - ox0) - inner_w) / 2.0

    # Bold でも白抜きを潰さない
    thickness = min(v_stem * 0.68, inner_w * 0.40)
    half_t = thickness / 2.0
    # 外周からはみ出して Ø と混同しない
    dx_half = inner_w / 2.0 + v_stem * 0.38
    dy_half = (inner_h / 2.0) * 0.68
    length = math.hypot(2.0 * dx_half, 2.0 * dy_half)
    nx = -2.0 * dy_half / length
    ny = 2.0 * dx_half / length

    p0x, p0y = cx - dx_half, cy - dy_half
    p1x, p1y = cx + dx_half, cy + dy_half

    is_quad = layer.is_quadratic
    slash = fontforge_module.contour()
    slash.is_quadratic = is_quad
    slash.moveTo(round(p0x + nx * half_t), round(p0y + ny * half_t))
    slash.lineTo(round(p1x + nx * half_t), round(p1y + ny * half_t))
    slash.lineTo(round(p1x - nx * half_t), round(p1y - ny * half_t))
    slash.lineTo(round(p0x - nx * half_t), round(p0y - ny * half_t))
    slash.closed = True

    new_layer = fontforge_module.layer()
    new_layer.is_quadratic = is_quad
    new_layer += outer_contour
    new_layer += inner_contour
    new_layer += slash
    glyph.foreground = new_layer
    glyph.removeOverlap()
    glyph.round()


BOX_DRAWING_START = 0x2500
BOX_DRAWING_END = 0x259F


def compute_vertical_cell_transform(
    source_vbounds: tuple[int, int],
    target_vbounds: tuple[int, int],
) -> tuple[float, float]:
    src_desc, src_asc = source_vbounds
    dst_desc, dst_asc = target_vbounds
    sy = (dst_asc - dst_desc) / (src_asc - src_desc)
    ty = dst_desc - src_desc * sy
    return sy, ty


def scale_box_drawing_vertically(
    font,
    source_vbounds: tuple[int, int],
    target_vbounds: tuple[int, int],
) -> int:
    if source_vbounds == target_vbounds:
        return 0
    _, ps_mat = load_fontforge_modules()
    sy, ty = compute_vertical_cell_transform(source_vbounds, target_vbounds)
    matrix = ps_mat.compose(ps_mat.scale(1.0, sy), ps_mat.translate(0.0, ty))
    scaled = 0
    for codepoint in range(BOX_DRAWING_START, BOX_DRAWING_END + 1):
        if not glyph_exists(font, codepoint):
            continue
        font[codepoint].transform(matrix)
        scaled += 1
    return scaled


def find_vertical_overflows(font, win_ascent: int, win_descent: int) -> list[str]:
    overflows: list[str] = []
    lower_limit = -abs(win_descent)
    for glyph in font.glyphs():
        if not glyph.isWorthOutputting():
            continue
        _, ymin, _, ymax = glyph.boundingBox()
        if ymax > win_ascent or ymin < lower_limit:
            label = glyph.glyphname
            if glyph.unicode != -1:
                label = f"U+{glyph.unicode:04X} {label}"
            overflows.append(label)
    return overflows


def _prepare_for_hinting(font) -> list[str]:
    warnings: list[str] = []
    for glyph in font.glyphs():
        if not glyph.isWorthOutputting():
            continue
        warnings.extend(optimize_glyph_outline(glyph))
        # 輪郭最適化後の点番号ずれで上流ヒントが破綻するのを防ぐ
        glyph.ttinstrs = b""
    for tag in ("fpgm", "prep", "cvt "):
        font.setTableData(tag, None)
    return warnings


def main(argv: list[str] | None = None) -> int:
    fontforge_module, _ = load_fontforge_modules()
    args, config = parse_common_args("Adjust Hack font metrics.", argv)
    source_path = config.hack_source_path(args.weight)
    target_width = config.metrics.half_width
    expected_upm = config.metrics.upm

    output = stage_path(config, "hack_adjusted", args.weight, ".ttf")
    output.parent.mkdir(parents=True, exist_ok=True)

    font = fontforge_module.open(str(source_path))
    if int(font.em) != expected_upm:
        raise SystemExit(
            f"Hack UPM mismatch: expected {expected_upm}, got {font.em} ({source_path})",
        )

    changed: list[str] = []
    for codepoint in iter_target_codepoints():
        if not glyph_exists(font, codepoint):
            continue
        glyph = font[codepoint]
        if normalize_hack_glyph_width(glyph, target_width):
            changed.append(f"U+{codepoint:04X}")

    apply_slashed_zero(font)

    source_vbounds = (
        -abs(int(getattr(font, "os2_windescent", 0) or abs(font.descent))),
        int(getattr(font, "os2_winascent", 0) or font.ascent),
    )
    target_vbounds = (-config.metrics.win_descent, config.metrics.win_ascent)
    scaled_box = scale_box_drawing_vertically(font, source_vbounds, target_vbounds)

    overflows = find_vertical_overflows(font, config.metrics.win_ascent, config.metrics.win_descent)
    warnings = _prepare_for_hinting(font)

    font.generate(str(output))
    print(f"[adjust_hack] source={source_path}")
    print(f"[adjust_hack] output={output}")
    print(f"[adjust_hack] normalized={len(changed)} glyphs")
    print(
        f"[adjust_hack] scaled_box_drawing={scaled_box} "
        f"({list(source_vbounds)}->{list(target_vbounds)})",
    )
    for warning in warnings:
        print(f"[adjust_hack] warning: {warning}")
    if overflows:
        print(f"[adjust_hack] vertical overflow glyphs={len(overflows)}")
        for entry in overflows[:20]:
            print(f"[adjust_hack] overflow {entry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
