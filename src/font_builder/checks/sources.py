from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from fontTools.ttLib import TTFont

from font_builder.checks import format_sample_error, infer_weight
from font_builder.common import stage_path
from font_builder.ft_utils import extract_uvs_map
from font_builder.nerd_specs import POWERLINE_REPLACE_RANGES, iter_target_codepoints
from font_builder.policy import EXPLICIT_EXCLUDED_CODEPOINTS, PREFERRED_BIZUD_CODEPOINTS

if TYPE_CHECKING:
    from font_builder.config import BuildConfig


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
        nerd_targets = set(iter_target_codepoints(config))
        expected_cps = (
            set(hack_font.getBestCmap() or {})
            | set(bizud_font.getBestCmap() or {})
            | (set(nerd_font.getBestCmap() or {}) & nerd_targets)
        ) - EXPLICIT_EXCLUDED_CODEPOINTS

        expected_uvs: set[tuple[int, int]] = set()
        for src_font in (hack_font, bizud_font, nerd_font):
            for cp, vs in extract_uvs_map(src_font):
                if cp in expected_cps:
                    expected_uvs.add((cp, vs))
        return expected_cps, expected_uvs
    finally:
        hack_font.close()
        bizud_font.close()
        nerd_font.close()


def check_source_mapping_preservation(font: TTFont, config: BuildConfig) -> list[str]:
    weight = infer_weight(font, config)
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

    actual_uvs = extract_uvs_map(font)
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


def print_stage_diff_report(font: TTFont, config: BuildConfig, font_path: Path) -> None:
    weight = infer_weight(font, config)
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
            suvs = extract_uvs_map(stage_font)
            nondef = sum(1 for target in suvs.values() if target is not None)
            print(
                f"  stage={stage:12s} glyphs={len(stage_font.getGlyphOrder()):5d} "
                f"cmap={len(scmap):5d} uvs={len(suvs):5d} (nondef={nondef})",
            )
        finally:
            stage_font.close()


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
        return format_sample_error("Preferred BIZUD glyphs must be unhinted", hinted_preferred)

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

    return format_sample_error("Non-Hack glyphs must not have hinting", unexpected_hinted)


def check_hinting(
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
    errors.extend(format_sample_error("ASCII glyphs missing hinting", missing_ascii_hints))

    uvs_nondefault_glyphs = {
        target for target in extract_uvs_map(font).values() if target is not None
    }
    hinted_uvs = sorted(g for g in uvs_nondefault_glyphs if g in hinted_lengths)
    errors.extend(format_sample_error("UVS variant glyphs must be unhinted", hinted_uvs))

    weight = infer_weight(font, config)
    sources = _collect_hack_hint_sources(config, weight) if weight is not None else None
    errors.extend(_check_non_hack_hinting(cmap, hinted_lengths, uvs_nondefault_glyphs, sources))
    return errors
