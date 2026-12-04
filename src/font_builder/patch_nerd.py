from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import NamedTuple

from font_builder.config import BuildConfig, load_config
from font_builder.ff_utils import (
    copy_glyph,
    glyph_exists,
    load_fontforge_modules,
    optimize_glyph_outline,
)


class NerdSetSpec(NamedTuple):
    ranges: tuple[tuple[int, int], ...]
    expected_count: int


# Nerd Fonts v3.4.0 (SymbolsNerdFont-Regular.ttf)
NERD_SET_SPECS: dict[str, NerdSetSpec] = {
    "powerline": NerdSetSpec(((0xE0A0, 0xE0A2), (0xE0B0, 0xE0B3)), 7),
    "powerline_extra": NerdSetSpec(
        ((0x2630, 0x2630), (0x276C, 0x2771), (0xE0A3, 0xE0A3), (0xE0B4, 0xE0D7)),
        40,
    ),
    "font_awesome": NerdSetSpec(((0xED00, 0xEFCE), (0xF000, 0xF2FF)), 1487),
    "font_awesome_extension": NerdSetSpec(((0xE200, 0xE2A9),), 170),
    "seti_custom": NerdSetSpec(((0xE5FA, 0xE6B8),), 191),
    "devicons": NerdSetSpec(((0xE700, 0xE8EF),), 496),
    "octicons": NerdSetSpec(((0x2665, 0x2665), (0x26A1, 0x26A1), (0xF400, 0xF533)), 310),
    "codicons": NerdSetSpec(((0xEA60, 0xEC1E),), 439),
    "font_logos": NerdSetSpec(((0xF300, 0xF381),), 130),
    "weather": NerdSetSpec(((0xE300, 0xE3E3),), 228),
    "material_design": NerdSetSpec(((0xF0001, 0xF1AF0),), 6896),
    "iec_power_symbols": NerdSetSpec(((0x23FB, 0x23FE), (0x2B58, 0x2B58)), 5),
    "pomicons": NerdSetSpec(((0xE000, 0xE00A),), 11),
}

POWERLINE_REPLACE_RANGES = NERD_SET_SPECS["powerline"].ranges
POWERLINE_DIVIDER_RANGES = ((0xE0B0, 0xE0D7),)
KEEP_EXISTING_CONFLICTS: dict[int, str] = {
    0x2665: "BIZ UDGothic (heart)",
    **dict.fromkeys(range(0x276C, 0x2772), "Hack (angle bracket ornament)"),
}
NORMAL_ICON_BASE_SCALE = 0.70
NORMAL_ICON_WIDTH_FILL = 0.96
NORMAL_ICON_HEIGHT_FILL = 0.85


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Patch Nerd Fonts glyphs.")
    parser.add_argument("--weight", required=True)
    parser.add_argument("--config", required=True)
    return parser.parse_args(argv)


def in_ranges(codepoint: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= codepoint <= end for start, end in ranges)


def is_powerline_divider(codepoint: int) -> bool:
    return in_ranges(codepoint, POWERLINE_DIVIDER_RANGES)


def selected_nerd_sets(config: BuildConfig) -> tuple[str, ...]:
    include_sets = config.nerd_fonts.include_sets
    exclude_sets = set(config.nerd_fonts.exclude_sets)
    unknown = sorted((set(include_sets) | exclude_sets) - set(NERD_SET_SPECS))
    if unknown:
        raise ValueError(f"Unknown Nerd Fonts set(s) in config: {', '.join(unknown)}")
    exclude_sets.add("pomicons")
    return tuple(dict.fromkeys(name for name in include_sets if name not in exclude_sets))


def expected_nerd_glyph_count(config: BuildConfig) -> int:
    return sum(NERD_SET_SPECS[name].expected_count for name in selected_nerd_sets(config))


def iter_target_codepoints(config: BuildConfig) -> list[int]:
    codepoints = {
        cp
        for name in selected_nerd_sets(config)
        for start, end in NERD_SET_SPECS[name].ranges
        for cp in range(start, end + 1)
    }
    for start, end in NERD_SET_SPECS["pomicons"].ranges:
        codepoints.difference_update(range(start, end + 1))
    return sorted(codepoints)


def verify_nerd_source_sha256(config: BuildConfig) -> str:
    nerd_path = config.nerd_source_path()
    actual = hashlib.sha256(nerd_path.read_bytes()).hexdigest()
    expected = config.sources["nerd"].sha256
    if expected and actual != expected:
        raise RuntimeError(
            f"Nerd Fonts TTF SHA256 mismatch ({nerd_path}): actual={actual}, expected={expected}",
        )
    return actual


def compute_powerline_divider_transform(
    source_width: float,
    target_width: int,
    source_vbounds: tuple[int, int],
    target_vbounds: tuple[int, int],
) -> tuple[float, float, float]:
    src_desc, src_asc = source_vbounds
    dst_desc, dst_asc = target_vbounds
    sx = target_width / source_width if source_width > 0 else 1.0
    sy = (dst_asc - dst_desc) / (src_asc - src_desc)
    ty = dst_desc - src_desc * sy
    return sx, sy, ty


def compute_normal_icon_transform(
    bbox: tuple[float, float, float, float],
    target_width: int,
    source_vbounds: tuple[int, int],
    target_vbounds: tuple[int, int],
) -> tuple[float, float, float]:
    src_desc, src_asc = source_vbounds
    dst_desc, dst_asc = target_vbounds
    x_min, y_min, x_max, y_max = bbox
    outline_w, outline_h = x_max - x_min, y_max - y_min
    scale = NORMAL_ICON_BASE_SCALE
    if outline_w > 0:
        scale = min(scale, (target_width * NORMAL_ICON_WIDTH_FILL) / outline_w)
    if outline_h > 0:
        scale = min(scale, ((dst_asc - dst_desc) * NORMAL_ICON_HEIGHT_FILL) / outline_h)

    tx = (target_width - outline_w * scale) / 2.0 - x_min * scale
    ty = (dst_asc + dst_desc) / 2.0 - ((src_asc + src_desc) / 2.0) * scale
    if y_max * scale + ty > dst_asc:
        ty -= y_max * scale + ty - dst_asc
    if y_min * scale + ty < dst_desc:
        ty += dst_desc - (y_min * scale + ty)
    return scale, tx, ty


def _fit_glyph(
    glyph,
    codepoint: int,
    target_width: int,
    source_vbounds: tuple[int, int],
    target_vbounds: tuple[int, int],
) -> bool:
    _, ps_mat = load_fontforge_modules()
    if is_powerline_divider(codepoint):
        sx, sy, ty = compute_powerline_divider_transform(
            glyph.width,
            target_width,
            source_vbounds,
            target_vbounds,
        )
        # 接続端の食い込みを維持する
        glyph.transform(ps_mat.compose(ps_mat.scale(sx, sy), ps_mat.translate(0.0, ty)))
        glyph.width = target_width
        return True

    bbox = glyph.boundingBox()
    if bbox[2] > bbox[0] or bbox[3] > bbox[1]:
        scale, tx, ty = compute_normal_icon_transform(
            bbox,
            target_width,
            source_vbounds,
            target_vbounds,
        )
        glyph.transform(ps_mat.compose(ps_mat.scale(scale, scale), ps_mat.translate(tx, ty)))
    glyph.width = target_width
    return False


def _verify_source_set_counts(nerd_font, selected_sets: tuple[str, ...]) -> dict[str, int]:
    # 上流素材欠落を素通りさせない
    set_counts: dict[str, int] = {}
    for set_name in selected_sets:
        spec = NERD_SET_SPECS[set_name]
        found = sum(
            1
            for start, end in spec.ranges
            for cp in range(start, end + 1)
            if glyph_exists(nerd_font, cp)
        )
        if found != spec.expected_count:
            raise RuntimeError(
                f"Nerd Fonts set '{set_name}' glyph count mismatch: "
                f"found={found}, expected={spec.expected_count}",
            )
        set_counts[set_name] = found
    return set_counts


def _ensure_unique_glyph_name(glyph, codepoint: int, used_names: set[str]) -> bool:
    if glyph.glyphname not in used_names:
        used_names.add(glyph.glyphname)
        return False
    base = f"nf_u{codepoint:04X}"
    candidate, suffix = base, 1
    while candidate in used_names:
        candidate = f"{base}_{suffix}"
        suffix += 1
    glyph.glyphname = candidate
    used_names.add(candidate)
    return True


def _patch_nerd_glyphs(
    merged,
    nerd,
    config: BuildConfig,
    source_vbounds: tuple[int, int],
    target_vbounds: tuple[int, int],
) -> tuple[int, int, int, list[str], list[str]]:
    target_width = config.metrics.half_width
    used_names = {glyph.glyphname for glyph in merged.glyphs() if glyph.isWorthOutputting()}
    dividers = normals = renamed = 0
    replaced: list[str] = []
    kept: list[str] = []
    unexpected: list[str] = []

    for cp in iter_target_codepoints(config):
        if not glyph_exists(nerd, cp):
            continue
        if glyph_exists(merged, cp):
            if in_ranges(cp, POWERLINE_REPLACE_RANGES):
                used_names.discard(merged[cp].glyphname)
                replaced.append(f"U+{cp:04X}(Hack->Nerd)")
            elif cp in KEEP_EXISTING_CONFLICTS:
                kept.append(f"U+{cp:04X}(kept {KEEP_EXISTING_CONFLICTS[cp]})")
                continue
            else:
                unexpected.append(f"U+{cp:04X}")
                continue

        if not copy_glyph(nerd, merged, cp):
            raise RuntimeError(f"Failed to copy Nerd Fonts glyph U+{cp:04X}")
        glyph = merged[cp]
        renamed += int(_ensure_unique_glyph_name(glyph, cp, used_names))
        if _fit_glyph(glyph, cp, target_width, source_vbounds, target_vbounds):
            dividers += 1
        else:
            normals += 1
        optimize_glyph_outline(glyph)
        # Powerline 置換元や上流 Nerd の命令を残さない
        glyph.ttinstrs = b""

    if unexpected:
        raise RuntimeError(
            f"Unexpected Nerd Fonts codepoint collisions ({len(unexpected)}): "
            + ", ".join(unexpected[:10]),
        )
    return dividers, normals, renamed, replaced, kept


def output_path(config: BuildConfig, weight: str) -> Path:
    return config.build_dir / f"nerd_patched-{weight}.ttf"


def main(argv: list[str] | None = None) -> int:
    fontforge_module, _ = load_fontforge_modules()
    args = parse_args(argv or sys.argv[1:])
    config = load_config(args.config)
    metrics = config.metrics

    merged_path = config.build_dir / f"merged-{args.weight}.ttf"
    nerd_path = config.nerd_source_path()
    output = output_path(config, args.weight)
    output.parent.mkdir(parents=True, exist_ok=True)

    source_sha256 = verify_nerd_source_sha256(config)
    selected_sets = selected_nerd_sets(config)

    merged = fontforge_module.open(str(merged_path))
    nerd = fontforge_module.open(str(nerd_path))
    if nerd.em != metrics.upm:
        raise RuntimeError(f"Nerd Fonts UPM mismatch: {nerd.em} != {metrics.upm}")

    src_asc = int(getattr(nerd, "os2_winascent", 0) or nerd.ascent)
    src_desc = -abs(int(getattr(nerd, "os2_windescent", 0) or abs(nerd.descent)))
    source_vbounds = (src_desc, src_asc)
    target_vbounds = (-metrics.win_descent, metrics.win_ascent)

    set_counts = _verify_source_set_counts(nerd, selected_sets)
    dividers, normals, renamed, replaced, kept = _patch_nerd_glyphs(
        merged,
        nerd,
        config,
        source_vbounds,
        target_vbounds,
    )
    merged.generate(str(output))

    print(f"[patch_nerd] merged={merged_path}")
    print(f"[patch_nerd] nerd={nerd_path} (sha256={source_sha256[:12]}...)")
    print(f"[patch_nerd] output={output}")
    print(
        f"[patch_nerd] source_vbounds={list(source_vbounds)} "
        f"target_vbounds={list(target_vbounds)}",
    )
    print(
        f"[patch_nerd] sets={len(selected_sets)} "
        + ", ".join(f"{name}:{count}" for name, count in set_counts.items()),
    )
    print(
        f"[patch_nerd] patched={dividers + normals} "
        f"(dividers={dividers}, normal={normals}, renamed_names={renamed})",
    )
    print(f"[patch_nerd] replaced_conflicts({len(replaced)}): {', '.join(replaced)}")
    print(f"[patch_nerd] kept_conflicts({len(kept)}): {', '.join(kept)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
