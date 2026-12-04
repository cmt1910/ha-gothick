from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fontTools.ttLib import TTFont

    from font_builder.config import BuildConfig


def format_sample_error(prefix: str, items: list[str]) -> list[str]:
    if not items:
        return []
    sample = ", ".join(items[:10])
    return [f"{prefix}: {len(items)} ({sample})"]


def infer_weight(font: TTFont, config: BuildConfig) -> str | None:
    subfamily = font["name"].getDebugName(2)
    if not subfamily:
        return None
    for weight_cfg in config.weights:
        if weight_cfg.name.lower() == subfamily.lower():
            return weight_cfg.name
    return None
