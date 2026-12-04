from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, NamedTuple

from font_builder.policy import in_ranges

if TYPE_CHECKING:
    from font_builder.config import BuildConfig


class NerdSetSpec(NamedTuple):
    ranges: tuple[tuple[int, int], ...]
    expected_count: int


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
