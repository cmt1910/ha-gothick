#!/usr/bin/env bash
set -euo pipefail

DIST_DIR="${1:-dist}"

log()  { printf "\033[1;34m[INFO]\033[0m  %s\n" "$*"; }
warn() { printf "\033[1;33m[WARN]\033[0m  %s\n" "$*"; }
err()  { printf "\033[1;31m[FAIL]\033[0m %s\n" "$*" >&2; }

if ! command -v uv >/dev/null 2>&1; then
    err "uv が見つかりません"
    exit 1
fi

if [[ ! -d "${DIST_DIR}" ]]; then
    err "dist ディレクトリが見つかりません: ${DIST_DIR}"
    exit 1
fi

shopt -s nullglob
fonts=("${DIST_DIR}"/HA-Gothick-*.ttf)
shopt -u nullglob

if [[ ${#fonts[@]} -eq 0 ]]; then
    err "検証対象のフォントが見つかりません: ${DIST_DIR}/HA-Gothick-*.ttf"
    exit 1
fi

EXIT_CODE=0

log "検証中: ${fonts[*]}"
if ! uv run python -m font_builder.validate "${fonts[@]}"; then
    EXIT_CODE=1
fi

log "fontbakery check-universal を実行"
# 上流フォント固有の片側大文字・小文字や記号類（ⓐ〜ⓩ, ƒ, IPA 等）を削除せずに保持する
if ! uv run fontbakery check-universal "${fonts[@]}" -l WARN -x file_size -x case_mapping; then
    EXIT_CODE=1
fi

log "TTX テーブルダンプを build/ttx/ に出力"
mkdir -p build/ttx
for ttf in "${fonts[@]}"; do
    base="$(basename "${ttf}" .ttf)"
    uv run ttx -l "${ttf}" > "build/ttx/${base}_tables.txt" 2>&1 || EXIT_CODE=1
    uv run ttx -t OS/2 -o "build/ttx/${base}_OS2.ttx" "${ttf}" >/dev/null 2>&1 || EXIT_CODE=1
done

exit "${EXIT_CODE}"
