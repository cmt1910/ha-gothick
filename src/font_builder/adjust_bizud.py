from __future__ import annotations

import argparse
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from font_builder.config import BuildConfig, load_config
from font_builder.ff_utils import glyph_exists, load_fontforge_modules, optimize_glyph_outline

KEEP_LATIN_CODEPOINTS = frozenset({0x00A5, 0x203E})
EXPLICIT_HALF_WIDTH = frozenset({0x00A5, 0x203E})
COMBINING_KANA_MARKS = frozenset({0x3099, 0x309A})
LATIN_REMOVE_RANGES = (
    (0x0000, 0x00FF),
    (0x0100, 0x024F),
)
# 左端基準の結合濁点を直前文字の右上へ寄せるため
KANA_MARK_RIGHT_INSET = 40.0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Adjust BIZ UDGothic metrics.")
    parser.add_argument("--weight", required=True)
    parser.add_argument("--config", required=True)
    return parser.parse_args(argv)


def output_path(config: BuildConfig, weight: str) -> Path:
    return config.build_dir / f"bizud_adjusted-{weight}.sfd"


def in_ranges(codepoint: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= codepoint <= end for start, end in ranges)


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


def _encoded_codepoints(font) -> set[int]:
    codepoints: set[int] = set()
    for glyph in font.glyphs():
        if not glyph.isWorthOutputting():
            continue
        codepoints.update(glyph_codepoints(glyph))
    return codepoints


def classify_codepoint(
    codepoint: int,
    source_width: int,
    target_upm: int,
    hack_codepoints: set[int] | frozenset[int] | None = None,
) -> str:
    if (
        in_ranges(codepoint, LATIN_REMOVE_RANGES)
        and codepoint not in KEEP_LATIN_CODEPOINTS
        and (hack_codepoints is None or codepoint in hack_codepoints)
    ):
        return "exclude"
    if codepoint in COMBINING_KANA_MARKS:
        return "zero_kana_mark"
    if unicodedata.category(chr(codepoint)) in ("Mn", "Me"):
        return "zero_latin_mark"
    if codepoint in EXPLICIT_HALF_WIDTH:
        return "half"
    return classify_unencoded(source_width, target_upm)


def classify_unencoded(source_width: int, target_upm: int) -> str:
    if source_width == 0:
        return "zero_keep"
    if source_width == target_upm // 2:
        return "half"
    if source_width == target_upm:
        return "full"
    return "unclassified"


def resolve_glyph_kind(
    codepoints: list[int],
    source_width: int,
    target_upm: int,
    hack_codepoints: set[int] | frozenset[int] | None = None,
) -> tuple[str, bool]:
    if not codepoints:
        return classify_unencoded(source_width, target_upm), False

    kinds = [classify_codepoint(cp, source_width, target_upm, hack_codepoints) for cp in codepoints]
    unique_kinds = set(kinds)
    if len(unique_kinds) == 1:
        return kinds[0], False

    non_excluded = [kind for kind in kinds if kind != "exclude"]
    if not non_excluded:
        return "exclude", True

    for preferred in ("zero_kana_mark", "zero_latin_mark", "half", "full", "zero_keep"):
        if preferred in non_excluded:
            return preferred, True
    return non_excluded[0], True


def _partition_altuni(
    glyph,
    primary_cp: int,
    kind_by_cp: dict[int, str],
) -> tuple[list[tuple[int, int, int]], list[int]]:
    primary_kind = kind_by_cp[primary_cp]
    kept_altuni: list[tuple[int, int, int]] = []
    split_cps: list[int] = []
    for alt in getattr(glyph, "altuni", None) or ():
        if not alt:
            continue
        uni = alt[0]
        vs = alt[1] if len(alt) > 1 else -1
        if uni is not None and uni >= 0 and vs in (-1, None):
            cp = int(uni)
            if cp != primary_cp and kind_by_cp.get(cp) != primary_kind:
                if cp not in split_cps:
                    split_cps.append(cp)
                continue
        kept_altuni.append(alt)
    return kept_altuni, split_cps


def separate_conflicting_altuni(
    font,
    target_upm: int,
    hack_codepoints: set[int] | frozenset[int] | None = None,
) -> list[str]:
    separated: list[str] = []
    for glyph in list(font.glyphs()):
        if not glyph.isWorthOutputting():
            continue
        codepoints = glyph_codepoints(glyph)
        if len(codepoints) <= 1:
            continue

        source_width = int(glyph.width)
        kind_by_cp = {
            cp: classify_codepoint(cp, source_width, target_upm, hack_codepoints)
            for cp in codepoints
        }
        if len(set(kind_by_cp.values())) <= 1:
            continue

        primary_cp = int(glyph.unicode) if glyph.unicode >= 0 else codepoints[0]
        kept_altuni, split_cps = _partition_altuni(glyph, primary_cp, kind_by_cp)
        if not split_cps:
            continue

        glyph.altuni = tuple(kept_altuni) or None
        source_name = glyph.glyphname
        for cp in split_cps:
            if kind_by_cp[cp] == "exclude":
                continue
            font.selection.none()
            font.selection.select(source_name)
            font.copy()
            new_glyph = font.createChar(cp)
            font.selection.none()
            font.selection.select(new_glyph.glyphname)
            font.paste()
            new_glyph.width = source_width
            separated.append(f"{source_name} -> U+{cp:04X} ({kind_by_cp[cp]})")

    return separated


def fit_glyph_virtual_body(
    glyph,
    target_width: int,
    y_offset: float,
    visual_scale: float,
) -> None:
    _, ps_mat = load_fontforge_modules()
    source_width = glyph.width
    if source_width > 0:
        scale = (target_width / source_width) * visual_scale
        offset_x = (target_width - scale * source_width) / 2.0
        glyph.transform(ps_mat.scale(scale, scale))
        glyph.transform(ps_mat.translate(offset_x, y_offset))
    glyph.width = target_width


def fit_kana_combining_mark(
    glyph,
    full_width: int,
    y_offset: float,
    visual_scale: float,
) -> None:
    _, ps_mat = load_fontforge_modules()
    source_width = glyph.width
    if source_width > 0:
        scale = (full_width / source_width) * visual_scale
        glyph.transform(ps_mat.scale(scale, scale))
        _, _, right, _ = glyph.boundingBox()
        right_margin = (full_width - scale * source_width) / 2.0 + scale * KANA_MARK_RIGHT_INSET
        offset_x = -right - right_margin
        glyph.transform(ps_mat.translate(offset_x, y_offset))
    glyph.width = 0


def fit_latin_combining_mark(
    glyph,
    half_width: int,
    y_offset: float,
    visual_scale: float,
) -> None:
    _, ps_mat = load_fontforge_modules()
    source_width = glyph.width
    if source_width > 0:
        scale = (half_width / source_width) * visual_scale
        offset_x = (half_width - scale * source_width) / 2.0 - half_width
        glyph.transform(ps_mat.scale(scale, scale))
        glyph.transform(ps_mat.translate(offset_x, y_offset))
    glyph.width = 0


def aggregate_bbox(font, codepoints: Iterable[int]) -> tuple[float, float, float, float] | None:
    boxes = [
        font[codepoint].boundingBox() for codepoint in codepoints if glyph_exists(font, codepoint)
    ]
    if not boxes:
        return None
    xs0, ys0, xs1, ys1 = zip(*boxes, strict=False)
    return min(xs0), min(ys0), max(xs1), max(ys1)


def compute_y_offset(font, config: BuildConfig, visual_scale: float) -> int:
    override = config.metrics.y_offset
    if override is not None:
        return int(override)
    bbox = aggregate_bbox(font, range(0x3040, 0x30FF + 1))
    if bbox is None:
        return 0
    _, ymin, _, ymax = bbox
    source_center = (ymin + ymax) / 2.0
    target_center = config.metrics.x_height / 2.0
    return round(target_center - (source_center * visual_scale))


def scale_upm(font, target_upm: int) -> None:
    current_upm = int(font.em)
    if current_upm == target_upm:
        return
    # 手動 transform と併用すると二重拡縮する
    font.em = target_upm


def _apply_glyph_adjustment(glyph, kind: str, metrics, y_offset: float) -> None:
    if kind == "exclude":
        glyph.clear()
    elif kind == "full":
        fit_glyph_virtual_body(glyph, metrics.full_width, y_offset, metrics.bizud_visual_scale)
    elif kind == "half":
        fit_glyph_virtual_body(glyph, metrics.half_width, y_offset, metrics.bizud_visual_scale)
    elif kind == "zero_kana_mark":
        fit_kana_combining_mark(glyph, metrics.full_width, y_offset, metrics.bizud_visual_scale)
    elif kind == "zero_latin_mark":
        fit_latin_combining_mark(glyph, metrics.half_width, y_offset, metrics.bizud_visual_scale)


def _adjust_all_glyphs(
    font,
    config: BuildConfig,
    y_offset: float,
    hack_codepoints: set[int] | frozenset[int] | None = None,
) -> tuple[Counter[str], list[str], list[str], list[str]]:
    metrics = config.metrics
    separated = separate_conflicting_altuni(font, metrics.upm, hack_codepoints)
    counts: Counter[str] = Counter()
    conflicts: list[str] = []
    unclassified_encoded: list[str] = []
    processed: set[str] = set()

    for glyph in font.glyphs():
        if glyph.glyphname in processed or not glyph.isWorthOutputting():
            continue
        processed.add(glyph.glyphname)

        codepoints = glyph_codepoints(glyph)
        source_width = int(glyph.width)
        kind, has_conflict = resolve_glyph_kind(
            codepoints,
            source_width,
            metrics.upm,
            hack_codepoints,
        )
        if has_conflict:
            cp_labels = ",".join(f"U+{cp:04X}" for cp in codepoints)
            conflicts.append(f"{glyph.glyphname} ({cp_labels}) -> {kind}")

        _apply_glyph_adjustment(glyph, kind, metrics, y_offset)
        if kind != "exclude":
            optimize_glyph_outline(glyph)
        # 縮小変形後に上流 BIZUD 命令が残ると Hack の cvt/fpgm と不整合を起こす
        glyph.ttinstrs = b""
        if kind == "unclassified" and codepoints:
            cp_labels = ",".join(f"U+{cp:04X}" for cp in codepoints)
            unclassified_encoded.append(f"{glyph.glyphname} ({cp_labels}, w={source_width})")
        counts[kind] += 1

    return counts, conflicts, unclassified_encoded, separated


def main(argv: list[str] | None = None) -> int:
    fontforge_module, _ = load_fontforge_modules()
    args = parse_args(argv or sys.argv[1:])
    config = load_config(args.config)
    target_upm = config.metrics.upm
    visual_scale = config.metrics.bizud_visual_scale
    source_path = config.bizud_source_path(args.weight)
    hack_path = config.hack_source_path(args.weight)
    output = output_path(config, args.weight)
    output.parent.mkdir(parents=True, exist_ok=True)

    hack_font = fontforge_module.open(str(hack_path))
    try:
        hack_codepoints = frozenset(_encoded_codepoints(hack_font))
    finally:
        hack_font.close()

    font = fontforge_module.open(str(source_path))
    source_upm = int(font.em)
    scale_upm(font, target_upm)
    y_offset = compute_y_offset(font, config, visual_scale)
    counts, conflicts, unclassified_encoded, separated = _adjust_all_glyphs(
        font,
        config,
        y_offset,
        hack_codepoints=hack_codepoints,
    )

    font.save(str(output))
    y_offset_source = "config" if config.metrics.y_offset is not None else "auto"
    print(f"[adjust_bizud] source={source_path}")
    print(f"[adjust_bizud] output={output}")
    print(f"[adjust_bizud] source_upm={source_upm} target_upm={target_upm}")
    print(f"[adjust_bizud] y_offset={y_offset} ({y_offset_source})")
    print(f"[adjust_bizud] visual_scale={visual_scale}")
    print(
        f"[adjust_bizud] full={counts['full']} half={counts['half']} "
        f"zero_kana={counts['zero_kana_mark']} zero_latin={counts['zero_latin_mark']} "
        f"zero_kept={counts['zero_keep']} removed={counts['exclude']} "
        f"unclassified={counts['unclassified']} separated_altuni={len(separated)}",
    )
    for label, entries in (
        ("separated", separated),
        ("conflict", conflicts),
        ("unclassified", unclassified_encoded),
    ):
        for entry in entries[:20]:
            print(f"[adjust_bizud] {label} {entry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
