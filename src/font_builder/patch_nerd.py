from __future__ import annotations

from typing import TYPE_CHECKING

from font_builder.common import parse_common_args, stage_path
from font_builder.ff_utils import (
    copy_glyph,
    glyph_exists,
    load_fontforge_modules,
    optimize_glyph_outline,
)
from font_builder.nerd_specs import (
    KEEP_EXISTING_CONFLICTS,
    NERD_SET_SPECS,
    POWERLINE_REPLACE_RANGES,
    is_powerline_divider,
    iter_target_codepoints,
    selected_nerd_sets,
    verify_nerd_source_sha256,
)
from font_builder.policy import in_ranges

if TYPE_CHECKING:
    from font_builder.config import BuildConfig

NORMAL_ICON_BASE_SCALE = 0.70
NORMAL_ICON_WIDTH_FILL = 0.96
NORMAL_ICON_HEIGHT_FILL = 0.85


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


def main(argv: list[str] | None = None) -> int:
    fontforge_module, _ = load_fontforge_modules()
    args, config = parse_common_args("Patch Nerd Fonts glyphs.", argv)
    metrics = config.metrics

    merged_path = stage_path(config, "merged", args.weight, ".ttf")
    nerd_path = config.nerd_source_path()
    output = stage_path(config, "nerd_patched", args.weight, ".ttf")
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
