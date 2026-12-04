from __future__ import annotations

import re
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from font_builder.adjust_hack import compute_vertical_cell_transform
from font_builder.config import NerdFontsConfig, load_config
from font_builder.nerd_specs import (
    NERD_SET_SPECS,
    expected_nerd_glyph_count,
    iter_target_codepoints,
    selected_nerd_sets,
)
from font_builder.patch_nerd import (
    compute_normal_icon_transform,
    compute_powerline_divider_transform,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_SAMPLE_CPS = (
    0xE606, 0xE620, 0xF07B, 0xE0A0, 0xE0B0, 0xE0D6, 0xE0D7,
    0xE800, 0xEC01, 0xF500, 0x23FB, 0x2B58, 0xF0001,
)


def _check(message: str, *, ok: bool) -> None:
    if not ok:
        raise ValueError(message)


def _test_set_definitions_and_config() -> None:
    config = load_config(PROJECT_ROOT / "config/config.yaml")
    sets = selected_nerd_sets(config)
    _check("pomicons must be excluded", ok="pomicons" not in sets)
    for name in ("font_awesome", "font_awesome_extension", "seti_custom", "iec_power_symbols"):
        _check(f"{name} must be included", ok=name in sets)
    _check(
        f"Expected 10399 glyphs, got {expected_nerd_glyph_count(config)}",
        ok=expected_nerd_glyph_count(config) == 10399,
    )

    pl_cps = {cp for s, e in NERD_SET_SPECS["powerline"].ranges for cp in range(s, e + 1)}
    ple_cps = {cp for s, e in NERD_SET_SPECS["powerline_extra"].ranges for cp in range(s, e + 1)}
    _check("powerline and powerline_extra must not overlap", ok=pl_cps.isdisjoint(ple_cps))

    target_cps = set(iter_target_codepoints(config))
    for cp in REQUIRED_SAMPLE_CPS:
        _check(f"U+{cp:04X} must be in target codepoints", ok=cp in target_cps)
    for cp in range(0xE000, 0xE00B):
        _check(f"Pomicons U+{cp:04X} must be excluded", ok=cp not in target_cps)

    bad = replace(
        config,
        nerd_fonts=NerdFontsConfig(include_sets=("unknown_set",), exclude_sets=()),
    )
    try:
        selected_nerd_sets(bad)
    except ValueError:
        pass
    else:
        raise ValueError("Unknown Nerd Fonts set name must raise ValueError")


def _test_powerline_divider_transform() -> None:
    sx, sy, ty = compute_powerline_divider_transform(1324, 1233, (-410, 1638), (-550, 2010))
    _check("x=0 must stay at 0", ok=abs(0.0 * sx) < 1e-6)
    _check("x=width must map to 1233", ok=abs(1324 * sx - 1233.0) < 1e-6)
    _check("y=-410 must map to -550", ok=abs(-410 * sy + ty - (-550.0)) < 1e-6)
    _check("y=1638 must map to 2010", ok=abs(1638 * sy + ty - 2010.0) < 1e-6)


def _test_box_drawing_vertical_transform() -> None:
    sy, ty = compute_vertical_cell_transform((-483, 1901), (-550, 2010))
    _check("y=-483 must map to -550", ok=abs(-483 * sy + ty - (-550.0)) < 1e-6)
    _check("y=1901 must map to 2010", ok=abs(1901 * sy + ty - 2010.0) < 1e-6)


def _test_normal_icon_transform() -> None:
    cases = (
        ("md-power_on", (0.0, -154.0, 168.0, 1382.0)),
        ("pl-branch", (0.0, -410.0, 833.0, 1638.0)),
        ("linux-kali_linux", (0.0, -410.0, 2730.0, 1638.0)),
        ("seti-python", (0.0, -286.0, 1762.0, 1514.0)),
    )
    for label, bbox in cases:
        scale, tx, ty = compute_normal_icon_transform(bbox, 1233, (-410, 1638), (-483, 1901))
        nx0, ny0 = bbox[0] * scale + tx, bbox[1] * scale + ty
        nx1, ny1 = bbox[2] * scale + tx, bbox[3] * scale + ty
        _check(f"{label}: x out of [0, 1233]: [{nx0}, {nx1}]", ok=0.0 <= nx0 < nx1 <= 1233.0 + 1e-6)
        _check(f"{label}: y out of [-483, 1901]: [{ny0}, {ny1}]", ok=-483.0 <= ny0 < ny1 <= 1901.0)


def _test_setup_script_matches_config() -> None:
    nerd_cfg = load_config(PROJECT_ROOT / "config/config.yaml").sources["nerd"]
    script = (PROJECT_ROOT / "setup_build_env.sh").read_text(encoding="utf-8")
    for var, expected in (
        ("NERD_FONTS_VERSION", nerd_cfg.version),
        ("NERD_ARCHIVE_SHA256", nerd_cfg.archive_sha256),
        ("NERD_TTF_SHA256", nerd_cfg.sha256),
    ):
        m = re.search(rf'^{var}="([^"]+)"', script, re.MULTILINE)
        _check(
            f"setup_build_env.sh {var} must match config.yaml",
            ok=m is not None and m.group(1) == expected,
        )


def main() -> int:
    _test_set_definitions_and_config()
    _test_powerline_divider_transform()
    _test_box_drawing_vertical_transform()
    _test_normal_icon_transform()
    _test_setup_script_matches_config()
    print("[OK] nerd patch unit tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
