---
name: font-change-report
description: >-
  Standardizes completion reports for HA-Gothick font changes with visual diffs.
  Use when reporting results after modifying glyph outlines, widths, positioning,
  combining marks, or OpenType tables, or when the user asks to review glyph changes.
---

# Font Change Report

フォントのグリフ・メトリクス・配置・OpenType テーブルを修正した際の成果報告は、
以下の構成と視覚的比較を標準とする。

## 報告の必須構成

1. **実用上の問題と解決（ユーザー目線）**
   - コード変更の羅列だけでなく、「日本語コーディングフォントとして使用する上で何が問題だったか」と「今回の修正で何が解決されたか」を項目ごとに対比して説明する。
2. **視覚的比較画像（可能な限り3種を提示）**
   - **修正前後（Before / After）画像**: ルーラー行（`0123456789...`）と縦棒 `|` を含め、等幅グリッドの揃い方を Regular / Bold で比較する。
   - **重ね合わせ差分画像**: 修正前（赤）・修正後（青）・一致箇所（黒）を同一座標で合成し、移動量・幅変化・結合挙動の差を一目で確認できるようにする。
   - **仮想ボディ配置画像**: 代表グリフを論理ボックスでレンダリングし、目標セル枠 `[0, W]`・縮小後仮想ボディ枠（`bizud_visual_scale`）・セル中央線・ベースライン・修正前幅線（幅変化がある場合）を重ねて赤/青で比較する。
3. **変更内容・自動検証結果・未確認事項**
   - 変更ファイル（クリック可能なリンク）、実行したテスト／`validate.py` の結果、未確認事項・リスクを簡潔にまとめる。

## 比較画像の生成手順

1. **修正前フォントの再現（ワーキングツリーを汚さない）**
   - `dist/` は git 非追跡のため、一時ディレクトリ（例: `<Artifact Directory>/scratch/before_repo`）へ `git archive main | tar -x` で展開し、`sources/` をシンボリックリンクして修正前 TTF をビルドする。
   - 比較対象が和文・幅・結合文字・配置のみの場合は、`adjust_bizud.py` + `merge.py` のみで高速に再現してよい（ヒンティング差がある点は報告末尾に明記する）。
2. **`hb-view` でレンダリング**
   - 通常比較・重ね合わせ用:
     `hb-view --output-format=png --font-size=44 --line-space=14 --margin=24 --background=#ffffff --foreground=#000000`
   - 仮想ボディ論理セル用:
     `hb-view --output-format=png --font-size=192 --logical --margin=0 --background=#ffffff --foreground=#000000`
     - `--font-extents` に font unit 値を渡さない（フォントの `hhea` メトリクスを自動利用させる）。
   - サンプル文字列には、収録確認済みの文字のみを使う（未収録文字による tofu `□` を避ける）。
3. **画像合成と保存**
   - PNG は `<Artifact Directory>/` 直下に保存する（チャットへ `![caption](/absolute/path)` で埋め込むため）。
   - Pillow が無い環境でも Python 標準ライブラリ（`struct` + `zlib`）で赤/青/黒の合成およびガイド線描画を行える。
4. **提示前の目視確認（必須）**
   - 生成した PNG を必ず `read_file` で読み込み、描画切れ・空白化・tofu・ガイド線ズレがないことを確認してからユーザーへ提示する。
