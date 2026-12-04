from __future__ import annotations

import argparse
from pathlib import Path

from fontTools.ttLib import TTFont

from font_builder.checks.glyphs import check_box_drawing_and_blocks, check_nerd_fonts
from font_builder.checks.metrics import (
    check_all_glyph_widths,
    check_combining_marks,
    check_ligature_carets,
    check_metrics,
    check_punctuation_balance,
    check_required_mappings,
    check_required_width_sets,
    check_shaping,
    check_typo_ascender,
    check_unique_glyph_names,
)
from font_builder.checks.sources import (
    check_hinting,
    check_source_mapping_preservation,
    print_stage_diff_report,
)
from font_builder.config import BuildConfig, load_config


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
            print_stage_diff_report(font, config, font_path)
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
    errors = check_metrics(font, metrics)
    errors.extend(check_required_mappings(font, cmap))
    errors.extend(check_typo_ascender(font))
    errors.extend(check_ligature_carets(font))
    errors.extend(check_required_width_sets(font, cmap, metrics))
    errors.extend(check_all_glyph_widths(font, metrics))
    errors.extend(check_combining_marks(font, cmap, metrics))
    errors.extend(check_punctuation_balance(font, cmap))
    errors.extend(check_unique_glyph_names(font))
    errors.extend(check_nerd_fonts(font, cmap, config))
    errors.extend(check_box_drawing_and_blocks(font, cmap, config))
    errors.extend(check_source_mapping_preservation(font, config))
    errors.extend(check_hinting(font, cmap, config))
    if font_path is not None:
        errors.extend(check_shaping(font_path, metrics))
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


if __name__ == "__main__":
    main()
