from __future__ import annotations

from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont


def compute_x_avg_char_width(font: TTFont) -> int:
    widths = [width for width, _ in font["hmtx"].metrics.values() if width > 0]
    if not widths:
        raise ValueError("No non-zero glyph widths available for xAvgCharWidth")
    return round(sum(widths) / len(widths))


def collect_ligature_components(font: TTFont) -> dict[str, tuple[str, ...]]:
    if "GSUB" not in font:
        return {}
    ligatures: dict[str, tuple[str, ...]] = {}
    for lookup in font["GSUB"].table.LookupList.Lookup:
        if lookup.LookupType != 4:
            continue
        for subtable in lookup.SubTable:
            for first_component, entries in getattr(subtable, "ligatures", {}).items():
                for ligature in entries:
                    components = (first_component, *ligature.Component)
                    ligatures.setdefault(ligature.LigGlyph, components)
    return ligatures


def compute_ligature_caret_positions(
    font: TTFont,
    ligature_glyph: str,
    components: tuple[str, ...],
) -> list[int]:
    count = len(components)
    if count <= 1:
        return []
    hmtx = font["hmtx"].metrics
    lig_width = hmtx[ligature_glyph][0] if ligature_glyph in hmtx else 0
    comp_widths = [hmtx[name][0] if name in hmtx else 0 for name in components]
    total_width = sum(comp_widths)

    if total_width > 0:
        positions: list[int] = []
        cumulative = 0
        for comp_width in comp_widths[:-1]:
            cumulative += comp_width
            positions.append(round(lig_width * cumulative / total_width))
        return positions
    return [round(lig_width * index / count) for index in range(1, count)]


def restore_zero_widths(source_path: Path, target_path: Path) -> None:
    source = TTFont(str(source_path))
    target = TTFont(str(target_path))
    try:
        zero_names = {name for name, (width, _) in source["hmtx"].metrics.items() if width == 0}
        target_hmtx = target["hmtx"].metrics
        changed = False
        for name in zero_names:
            if name in target_hmtx and target_hmtx[name][0] != 0:
                target_hmtx[name] = (0, target_hmtx[name][1])
                changed = True
        if changed:
            target.save(str(target_path))
    finally:
        source.close()
        target.close()


def extract_uvs_map(font: TTFont) -> dict[tuple[int, int], str | None]:
    uvs: dict[tuple[int, int], str | None] = {}
    for table in font["cmap"].tables:
        if table.format != 14:
            continue
        for selector, entries in table.uvsDict.items():
            for codepoint, glyph_name in entries:
                uvs[(codepoint, selector)] = glyph_name
    return uvs


def gdef_class_defs(font: TTFont) -> dict[str, int]:
    if "GDEF" not in font:
        return {}
    gcd = getattr(font["GDEF"].table, "GlyphClassDef", None)
    if gcd is None or gcd.classDefs is None:
        return {}
    return gcd.classDefs


def glyph_bounds(glyph_set, glyph_name: str) -> tuple[float, float, float, float] | None:
    pen = BoundsPen(glyph_set)
    glyph_set[glyph_name].draw(pen)
    return pen.bounds
