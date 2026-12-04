from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from fontTools.ttLib import TTFont

from .common import (
    check_commands,
    ensure_directories,
    final_font_path,
    python_command,
    run_command,
    stage_path,
)
from .config import BuildConfig, load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="HA-Gothick build orchestrator")
    parser.add_argument("--weight", help="Build only one weight")
    parser.add_argument(
        "--config",
        default=str(Path("config/config.yaml")),
        help="Path to config.yaml",
    )
    parser.add_argument("--skip-hinting", action="store_true", help="Skip ttfautohint")
    args = parser.parse_args()

    config = load_config(args.config)
    missing = check_commands(["fontforge", "uv"])
    if not args.skip_hinting:
        missing.extend(check_commands(["ttfautohint"]))
    if missing:
        raise SystemExit(f"Missing required commands: {', '.join(sorted(set(missing)))}")

    ensure_directories([config.build_dir, config.dist_dir])
    weights = [config.weight(args.weight)] if args.weight else list(config.weights)
    for weight in weights:
        build_weight(config, weight.name, skip_hinting=args.skip_hinting)

    shutil.copy2(config.project_root / "LICENSE", config.dist_dir / "LICENSE.txt")


def build_weight(config: BuildConfig, weight: str, *, skip_hinting: bool) -> None:
    print(f"=== Building weight: {weight} ===")
    root = config.project_root
    config_arg = str(config.config_path)
    python_path = str(root / "src")
    current_python_path = os.environ.get("PYTHONPATH")
    fontforge_env = {
        "PYTHONPATH": f"{python_path}:{current_python_path}"
        if current_python_path
        else python_path,
    }

    def _run_fontforge(script: str) -> None:
        run_command(
            [
                "fontforge",
                "-script",
                f"src/font_builder/{script}",
                "--weight",
                weight,
                "--config",
                config_arg,
            ],
            cwd=root,
            env=fontforge_env,
        )

    print(f"[Phase 2] Hack フォント加工 ({weight})")
    _run_fontforge("adjust_hack.py")

    hack_adjusted = stage_path(config, "hack_adjusted", weight, ".ttf")
    # FontForge は単一幅 TTF 生成時に 0 幅グリフを等幅へ上書きするため復元する
    _restore_zero_widths(config.hack_source_path(weight), hack_adjusted)
    hack_hinted = stage_path(config, "hack_hinted", weight, ".ttf")
    print(f"[Phase 2.5] Hack ヒンティング ({weight})")
    if skip_hinting:
        shutil.copyfile(hack_adjusted, hack_hinted)
    else:
        _run_hinting(hack_adjusted, hack_hinted, root)

    print(f"[Phase 3] BIZ UDゴシック加工 ({weight})")
    _run_fontforge("adjust_bizud.py")

    print(f"[Phase 4] フォント合成 ({weight})")
    _run_fontforge("merge.py")

    print(f"[Phase 5] Nerd Fonts パッチ ({weight})")
    _run_fontforge("patch_nerd.py")

    nerd_patched = stage_path(config, "nerd_patched", weight, ".ttf")
    finalized = stage_path(config, "finalized", weight, ".ttf")

    print(f"[Phase 6] メタデータ調整・最終出力 ({weight})")
    run_command(
        [
            *python_command(),
            "-m",
            "font_builder.patch_tables",
            "--weight",
            weight,
            "--config",
            config_arg,
            "--input",
            str(nerd_patched),
            "--output",
            str(finalized),
        ],
        cwd=root,
    )

    final_path = final_font_path(config, weight)
    shutil.copyfile(finalized, final_path)
    print(f"=== Done: {final_path} ===")


def _restore_zero_widths(source_path: Path, target_path: Path) -> None:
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


def _run_hinting(source: Path, hinted: Path, root: Path) -> None:
    command = [
        "ttfautohint",
        "--stem-width-mode=nnn",
        "--increase-x-height=14",
        "--no-info",
        "--fallback-script=latn",
        str(source),
        str(hinted),
    ]
    completed = subprocess.run(command, cwd=str(root), check=False)
    if completed.returncode != 0:
        raise SystemExit(
            f"ttfautohint failed (exit {completed.returncode}): {source}",
        )
