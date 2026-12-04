from __future__ import annotations

from typing import TYPE_CHECKING

from font_builder.common import parse_common_args, stage_path
from font_builder.ff_utils import (
    copy_glyph,
    encoded_codepoints,
    glyph_exists,
    load_fontforge_modules,
)
from font_builder.policy import PREFERRED_BIZUD_CODEPOINTS

if TYPE_CHECKING:
    from font_builder.config import BuildConfig

SPACE_WIDTHS = {
    0x0020: "half_width",
    0x00A0: "half_width",
    0x2002: "half_width",
    0x2003: "full_width",
    0x3000: "full_width",
}


def collect_weight_asymmetric_bizud_overrides(
    fontforge_module,
    config: BuildConfig,
    current_weight: str,
    base_font,
    bizud_font,
) -> list[int]:
    if len(config.weights) <= 1:
        return []

    current_cps = encoded_codepoints(base_font)
    common_hack_cps = set(current_cps)
    for weight_cfg in config.weights:
        if weight_cfg.name == current_weight:
            continue
        other_hack = fontforge_module.open(str(config.hack_source_path(weight_cfg.name)))
        try:
            common_hack_cps &= encoded_codepoints(other_hack)
        finally:
            other_hack.close()

    # 片方のウェイトにしか無い Hack 文字を残すとウェイト間で幅と採用元がずれる
    extra_hack_cps = current_cps - common_hack_cps
    return sorted(cp for cp in extra_hack_cps if glyph_exists(bizud_font, cp))


def main(argv: list[str] | None = None) -> int:
    fontforge_module, _ = load_fontforge_modules()
    args, config = parse_common_args("Merge adjusted Hack and BIZ UDGothic.", argv)

    metrics = config.metrics
    hack_path = stage_path(config, "hack_hinted", args.weight, ".ttf")
    bizud_path = stage_path(config, "bizud_adjusted", args.weight, ".sfd")
    output = stage_path(config, "merged", args.weight, ".ttf")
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
