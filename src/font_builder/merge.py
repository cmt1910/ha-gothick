from __future__ import annotations

import argparse
import sys
from pathlib import Path

from font_builder.config import BuildConfig, load_config
from font_builder.ff_utils import copy_glyph, glyph_exists, load_fontforge_modules

PREFERRED_BIZUD_CODEPOINTS = (0x00A5, 0x203E)
SPACE_WIDTHS = {
    0x0020: "half_width",
    0x00A0: "half_width",
    0x2002: "half_width",
    0x2003: "full_width",
    0x3000: "full_width",
}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Merge adjusted Hack and BIZ UDGothic.")
    parser.add_argument("--weight", required=True)
    parser.add_argument("--config", required=True)
    return parser.parse_args(argv)


def output_path(config: BuildConfig, weight: str) -> Path:
    return config.build_dir / f"merged-{weight}.ttf"


def _encoded_codepoints(font) -> set[int]:
    codepoints: set[int] = set()
    for glyph in font.glyphs():
        if not glyph.isWorthOutputting():
            continue
        if glyph.unicode >= 0:
            codepoints.add(int(glyph.unicode))
        for alt in getattr(glyph, "altuni", None) or ():
            if not alt or alt[0] is None or alt[0] < 0:
                continue
            if len(alt) < 2 or alt[1] in (-1, None):
                codepoints.add(int(alt[0]))
    return codepoints


def collect_weight_asymmetric_bizud_overrides(
    fontforge_module,
    config: BuildConfig,
    current_weight: str,
    base_font,
    bizud_font,
) -> list[int]:
    if len(config.weights) <= 1:
        return []

    current_cps = _encoded_codepoints(base_font)
    common_hack_cps = set(current_cps)
    for weight_cfg in config.weights:
        if weight_cfg.name == current_weight:
            continue
        other_hack = fontforge_module.open(str(config.hack_source_path(weight_cfg.name)))
        try:
            common_hack_cps &= _encoded_codepoints(other_hack)
        finally:
            other_hack.close()

    # 片方のウェイトにしか無い Hack 文字を残すとウェイト間で幅と採用元がずれる
    extra_hack_cps = current_cps - common_hack_cps
    return sorted(cp for cp in extra_hack_cps if glyph_exists(bizud_font, cp))


def main(argv: list[str] | None = None) -> int:
    fontforge_module, _ = load_fontforge_modules()
    args = parse_args(argv or sys.argv[1:])
    config = load_config(args.config)

    metrics = config.metrics
    build_dir = config.build_dir
    hack_path = build_dir / f"hack_hinted-{args.weight}.ttf"
    bizud_path = build_dir / f"bizud_adjusted-{args.weight}.sfd"
    output = output_path(config, args.weight)
    output.parent.mkdir(parents=True, exist_ok=True)

    base = fontforge_module.open(str(hack_path))
    bizud = fontforge_module.open(str(bizud_path))

    weight_overrides = collect_weight_asymmetric_bizud_overrides(
        fontforge_module,
        config,
        args.weight,
        base,
        bizud,
    )

    base.mergeFonts(str(bizud_path))

    replaced = 0
    for codepoint in PREFERRED_BIZUD_CODEPOINTS:
        if copy_glyph(bizud, base, codepoint):
            base[codepoint].ttinstrs = b""
            replaced += 1

    weight_aligned = 0
    for codepoint in weight_overrides:
        if copy_glyph(bizud, base, codepoint):
            base[codepoint].ttinstrs = b""
            weight_aligned += 1

    for codepoint, metric_name in SPACE_WIDTHS.items():
        width = getattr(metrics, metric_name)
        glyph = base.createChar(codepoint)
        glyph.width = width

    base.generate(str(output))
    print(f"[merge] hack={hack_path}")
    print(f"[merge] bizud={bizud_path}")
    print(f"[merge] output={output}")
    print(f"[merge] bizud_replaced={replaced}")
    print(f"[merge] weight_aligned_to_bizud={weight_aligned}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
