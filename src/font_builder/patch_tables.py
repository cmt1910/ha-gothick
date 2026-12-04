from __future__ import annotations

import argparse
import re
import unicodedata
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables import otTables
from fontTools.ttLib.tables._c_m_a_p import cmap_format_14

from font_builder.common import stage_path
from font_builder.config import BuildConfig, MetricsConfig, load_config
from font_builder.ft_utils import (
    collect_ligature_components,
    compute_ligature_caret_positions,
    compute_x_avg_char_width,
    extract_uvs_map,
)
from font_builder.policy import EXPLICIT_EXCLUDED_CODEPOINTS

_FS_SELECTION_BOLD = 1 << 5
_FS_SELECTION_REGULAR = 1 << 6
_FS_SELECTION_USE_TYPO_METRICS = 1 << 7


def main() -> None:
    parser = argparse.ArgumentParser(description="Patch font metadata tables.")
    parser.add_argument("--weight", required=True, help="Target weight")
    parser.add_argument("--config", default="config/config.yaml", help="Path to config.yaml")
    parser.add_argument("--input", help="Override input font path")
    parser.add_argument("--output", help="Override output font path")
    args = parser.parse_args()

    config = load_config(args.config)
    input_path = (
        Path(args.input) if args.input else stage_path(config, "nerd_patched", args.weight, ".ttf")
    )
    output_path = (
        Path(args.output) if args.output else stage_path(config, "patched", args.weight, ".ttf")
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    font = TTFont(str(input_path))
    patch_tables(font, config, args.weight)
    _validate_cmap(font)
    font.save(str(output_path))


def patch_tables(font: TTFont, config: BuildConfig, weight: str) -> None:
    metrics = config.metrics
    family = config.font.family_name
    subfamily = weight
    full_name = f"{family} {subfamily}"
    postscript_name = f"{family.replace(' ', '-')}-{subfamily}"
    opentype_version = _format_opentype_version(config.font.version)

    _patch_name_table(
        font,
        {
            0: config.font.copyright,
            1: family,
            2: subfamily,
            4: full_name,
            5: f"Version {opentype_version}",
            6: postscript_name,
            8: family,
            9: config.font.vendor_url,
            11: config.font.vendor_url,
            12: config.font.vendor_url,
            13: config.font.license,
            14: config.font.license_url,
        },
    )
    _patch_os2_table(font, metrics, weight)
    _patch_hhea_head_tables(font, metrics, weight, opentype_version)

    bizud_sfd = stage_path(config, "bizud_adjusted", weight, ".sfd")
    if bizud_sfd.exists():
        restore_uvs_from_sfd(font, bizud_sfd)

    _subset_font(font)
    _patch_post_table(font, metrics)
    _ensure_gdef_mark_classes(font)
    _ensure_ligature_carets(font)
    font["OS/2"].xAvgCharWidth = compute_x_avg_char_width(font)


def _patch_os2_table(font: TTFont, metrics: MetricsConfig, weight: str) -> None:
    os2 = font["OS/2"]
    os2.sTypoAscender = metrics.typo_ascender
    os2.sTypoDescender = metrics.typo_descender
    os2.sTypoLineGap = metrics.typo_line_gap
    os2.usWinAscent = metrics.win_ascent
    os2.usWinDescent = metrics.win_descent
    os2.sxHeight = metrics.x_height
    os2.sCapHeight = metrics.cap_height
    os2.panose.bProportion = 9
    os2.fsSelection |= _FS_SELECTION_USE_TYPO_METRICS
    if weight.lower() == "bold":
        os2.usWeightClass = 700
        os2.fsSelection |= _FS_SELECTION_BOLD
        os2.fsSelection &= ~_FS_SELECTION_REGULAR
    else:
        os2.usWeightClass = 400
        os2.fsSelection &= ~_FS_SELECTION_BOLD
        os2.fsSelection |= _FS_SELECTION_REGULAR


def _patch_hhea_head_tables(
    font: TTFont,
    metrics: MetricsConfig,
    weight: str,
    opentype_version: str,
) -> None:
    hhea = font["hhea"]
    hhea.ascent = metrics.win_ascent
    hhea.descent = -metrics.win_descent
    hhea.lineGap = metrics.line_gap

    head = font["head"]
    if head.unitsPerEm != metrics.upm:
        raise ValueError(f"Unexpected unitsPerEm: {head.unitsPerEm} != {metrics.upm}")
    head.macStyle = 1 if weight.lower() == "bold" else 0
    head.fontRevision = float(opentype_version)


def _patch_post_table(font: TTFont, metrics: MetricsConfig) -> None:
    post = font["post"]
    post.isFixedPitch = 1 if metrics.is_fixed_pitch else 0
    post.formatType = 2.0
    post.extraNames = []
    post.mapping = {}


def _patch_name_table(font: TTFont, entries: dict[int, str]) -> None:
    name_table = font["name"]
    target_ids = {0, 1, 2, 4, 5, 6, 8, 9, 11, 12, 13, 14}
    name_table.names = [
        record
        for record in name_table.names
        if record.platformID != 1 and record.nameID not in target_ids
    ]

    for name_id, value in entries.items():
        name_table.setName(value, name_id, 3, 1, 0x0409)


def _format_opentype_version(version: str) -> str:
    parts = [int(part) for part in re.findall(r"\d+", version)]
    if not parts:
        raise ValueError(f"Invalid font version: {version}")
    major = parts[0]
    minor = parts[1] if len(parts) > 1 else 0
    patch = parts[2] if len(parts) > 2 else 0
    return f"{major}.{(minor * 100 + patch):03d}"


def extract_uvs_from_sfd(sfd_path: Path) -> dict[tuple[int, int], str]:
    text = sfd_path.read_text(encoding="utf-8", errors="replace")
    uvs_map: dict[tuple[int, int], str] = {}
    for block in text.split("StartChar: ")[1:]:
        glyph_name = block.splitlines()[0].strip()
        for match in re.finditer(r"^AltUni2:\s*(.+)$", block, flags=re.MULTILINE):
            for token in match.group(1).split():
                parts = token.split(".")
                if len(parts) < 2 or parts[1].lower() == "ffffffff":
                    continue
                uvs_map[(int(parts[0], 16), int(parts[1], 16))] = glyph_name
    return uvs_map


def restore_uvs_from_sfd(font: TTFont, sfd_path: Path) -> int:
    uvs_map = extract_uvs_from_sfd(sfd_path)
    if not uvs_map:
        return 0

    best_cmap = font.getBestCmap() or {}
    glyph_order = set(font.getGlyphOrder())
    uvs_dict: dict[int, list[tuple[int, str | None]]] = {}
    restored = 0

    for (codepoint, selector), glyph_name in sorted(uvs_map.items()):
        if codepoint in EXPLICIT_EXCLUDED_CODEPOINTS or codepoint not in best_cmap:
            continue
        if glyph_name not in glyph_order:
            continue
        target = None if best_cmap[codepoint] == glyph_name else glyph_name
        uvs_dict.setdefault(selector, []).append((codepoint, target))
        restored += 1

    if not uvs_dict:
        return 0

    cmap_table = font["cmap"]
    cmap_table.tables = [table for table in cmap_table.tables if table.format != 14]
    subtable = cmap_format_14(14)
    subtable.platformID = 0
    subtable.platEncID = 5
    subtable.language = 0
    subtable.cmap = {}
    subtable.uvsDict = uvs_dict
    cmap_table.tables.append(subtable)
    return restored


def _subset_font(font: TTFont) -> None:
    cmap = font.getBestCmap()
    uvs_selectors = {selector for _, selector in extract_uvs_map(font)}
    # 異体字セレクタを渡さないと fontTools.subset が format 14 と参照グリフを落とす
    keep_codepoints = sorted((set(cmap) - EXPLICIT_EXCLUDED_CODEPOINTS) | uvs_selectors)

    options = subset.Options()
    options.name_IDs = ["*"]
    options.name_languages = ["*"]
    options.name_legacy = False
    options.layout_features = ["*"]
    options.hinting = True
    options.notdef_glyph = True
    options.notdef_outline = True
    options.recommended_glyphs = True

    subsetter = subset.Subsetter(options=options)
    subsetter.populate(unicodes=keep_codepoints)
    subsetter.subset(font)


def _validate_cmap(font: TTFont) -> None:
    cmap = font["cmap"]
    formats = {table.format for table in cmap.tables}
    if 4 not in formats:
        raise ValueError("cmap format 4 is missing")
    if 12 not in formats:
        raise ValueError("cmap format 12 is missing")

    best_map = cmap.getBestCmap()
    if 0xE0A0 not in best_map:
        raise ValueError("Powerline glyph U+E0A0 is missing")
    if not any(codepoint > 0xFFFF for codepoint in best_map):
        raise ValueError("Supplementary Unicode mappings are missing from cmap")


def _ensure_gdef_mark_classes(font: TTFont) -> None:
    cmap = font.getBestCmap() or {}
    mark_glyphs = {
        glyph_name
        for codepoint, glyph_name in cmap.items()
        if unicodedata.category(chr(codepoint)) in ("Mn", "Me")
    }
    if not mark_glyphs:
        return

    gdef = _ensure_gdef_table(font)
    class_defs = _ensure_glyph_class_def(gdef)
    for glyph_name in mark_glyphs:
        class_defs[glyph_name] = 3


def _ensure_ligature_carets(font: TTFont) -> None:
    ligatures = collect_ligature_components(font)
    if not ligatures:
        return

    gdef = _ensure_gdef_table(font)
    class_defs = _ensure_glyph_class_def(gdef)

    coverage = otTables.Coverage()
    # 名前順だと HarfBuzz で未ソート警告が出る
    coverage.glyphs = sorted(ligatures, key=font.getGlyphID)

    lig_glyphs: list[otTables.LigGlyph] = []
    for glyph_name in coverage.glyphs:
        components = ligatures[glyph_name]
        class_defs[glyph_name] = 2

        lig_glyph = otTables.LigGlyph()
        caret_values: list[otTables.CaretValue] = []
        for coordinate in compute_ligature_caret_positions(font, glyph_name, components):
            caret = otTables.CaretValue()
            caret.Format = 1
            caret.Coordinate = coordinate
            caret_values.append(caret)

        lig_glyph.CaretValue = caret_values
        lig_glyph.CaretCount = len(caret_values)
        lig_glyphs.append(lig_glyph)

    lig_caret_list = otTables.LigCaretList()
    lig_caret_list.Coverage = coverage
    lig_caret_list.LigGlyph = lig_glyphs
    lig_caret_list.LigGlyphCount = len(lig_glyphs)
    gdef.LigCaretList = lig_caret_list


def _ensure_gdef_table(font: TTFont) -> otTables.GDEF:
    if "GDEF" not in font:
        table = newTable("GDEF")
        table.table = otTables.GDEF()
        table.table.Version = 0x00010000
        font["GDEF"] = table
    gdef = font["GDEF"].table
    if getattr(gdef, "Version", None) is None:
        gdef.Version = 0x00010000
    return gdef


def _ensure_glyph_class_def(gdef: otTables.GDEF) -> dict[str, int]:
    glyph_class_def = getattr(gdef, "GlyphClassDef", None)
    if glyph_class_def is None:
        glyph_class_def = otTables.ClassDef()
        glyph_class_def.classDefs = {}
        gdef.GlyphClassDef = glyph_class_def
    elif glyph_class_def.classDefs is None:
        glyph_class_def.classDefs = {}
    return glyph_class_def.classDefs


if __name__ == "__main__":
    main()
