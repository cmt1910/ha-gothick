from __future__ import annotations

PREFERRED_BIZUD_CODEPOINTS = (0x00A5, 0x203E)
COMBINING_KANA_MARKS = frozenset({0x3099, 0x309A})
EXPLICIT_EXCLUDED_CODEPOINTS = frozenset({0x00AD})


def in_ranges(codepoint: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= codepoint <= end for start, end in ranges)
