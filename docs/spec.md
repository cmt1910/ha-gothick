# HA-Gothick 設計仕様書

## 1. 目的と基本要件

**HA-Gothick** は、欧文の **Hack**、和文の **BIZ UDGothic**、アイコンの **Nerd Fonts Symbols Only** を合成した、ターミナル・エディタ向けの日本語対応等幅プログラミングフォント（Regular / Bold）である。

満たすべき不変条件は以下のとおり。

- **厳密な 1:2 等幅セル**: 全グリフの送り幅は `0`（非前進結合記号）、`half_width`、`full_width`（`= half_width * 2`）の 3 値のみとする。
- **ウェイト間の一貫性**: Regular と Bold の双方に存在するコードポイントは、採用元フォントおよび送り幅を一致させる。
- **再現性のある自動ビルド**: 固定バージョンのコンテナ環境とピン留めされた素材から、ローカル（Apple Silicon 含む）と CI で同一品質の成果物を生成できること。

具体的な数値パラメータ・対象セット・ハッシュ値は [config/config.yaml](../config/config.yaml) を単一情報源とする。

## 2. 素材フォントとライセンス方針

| 役割 | 上流フォント | 上流ライセンス |
| --- | --- | --- |
| 欧文 | Hack | Modified SIL OFL 1.1 + Bitstream Vera License |
| 日本語 | BIZ UDGothic | SIL OFL 1.1 |
| アイコン | Nerd Fonts (Symbols Only) | SIL OFL 1.1（グリフデータ） |

合成フォントは **SIL Open Font License 1.1** で配布し、以下の制約を守る。

- Hack の Reserved Font Name `"Hack"` をファミリ名に使用しない。
- 各上流フォントの著作権表示と由来情報を [LICENSE](../LICENSE) および `name` テーブルに保持する。
- Nerd Fonts に含まれる **Pomicons**（`U+E000..U+E00A`）は商用ライセンス制約のため常に除外する。

## 3. 実行環境の設計判断

- **Docker（`linux/amd64`）への統一**: FontForge や `ttfautohint` のバージョン・CPU アーキテクチャ差による出力揺れを避けるため、ローカル実行と CI の双方で `linux/amd64` コンテナを基準環境とする。
- **FontForge と `uv` 仮想環境のプロセス分離**: `python3-fontforge` は OS パッケージ（システム Python バインディング）として提供され `uv` の仮想環境へ直接導入できない。そのため、アウトライン加工・フォント合成はシステム側の `fontforge -script` で実行し、OpenType テーブル編集および検証は `uv` 管理下の Python（`fontTools` / `fontbakery`）で実行する。

## 4. グリフ採用優先度と衝突解決ポリシー

基本方針は **Hack をベースとして優先**し、Hack が持たないコードポイントを BIZ UDGothic で補完する（Latin 拡張領域であっても Hack 未収録の文字は BIZ UDGothic 由来を残し、欠落させない）。

用途・慣例上の例外と衝突解決ルールは以下のとおり。

| 対象 | 扱い | 理由 |
| --- | --- | --- |
| `U+00A5` (¥), `U+203E` (‾) | BIZ UDGothic で上書き | 日本語環境での字形慣例を優先するため |
| 片方のウェイトの Hack にのみ存在する文字 | BIZ UDGothic で上書き（収録時） | ウェイト間で字形ソースと送り幅がずれるのを防ぐため |
| 罫線・ブロック要素 (`U+2500..U+259F`) | Hack の水平形状を保持し、垂直方向のみ新行セルへ線形追従 | 行高変更後も半角セルの上下左右端で隙間なく接続するため |
| Powerline 基本記号 (`U+E0A0..U+E0A2`, `U+E0B0..U+E0B3`) | Nerd Fonts で上書き | Powerline Extra や他アイコンと接続仕様・デザインを統一するため |
| 非 PUA の Nerd Fonts 重複 (`U+2665`, `U+276C..U+2771`) | 既存（BIZ UDGothic / Hack）を保持 | 一般文字・括弧記号をアイコン字形で潰さないため |
| `U+00AD` (Soft Hyphen) | 最終成果物から除外 | エディタ・ターミナルでの不可視幅崩れを防ぐため |

### 補足判断

- **Nerd Fonts 公式 `font-patcher` を使わない理由**: `--careful` を付けると Hack 内蔵の Powerline を置換できず、外すと非 PUA の既存文字まで上書きされるため、`SymbolsNerdFont-Regular.ttf` から必要なセットのみを直接抽出・合成する。
- **複数コードポイント共有グリフ（`altuni`）の分離**: BIZ UDGothic 内で 1 つのグリフに「除外対象と保持対象」や「半角と全角」など異なる区分のコードポイントが相乗りしている場合、変形前にグリフを複製・分離して巻き添えによる消失や幅崩れを防ぐ。

## 5. メトリクス・字形配置方針

- **垂直メトリクスと行間の統一**: 日本語混植時の行間を確保するため、`config/config.yaml` の垂直メトリクス（`1.25 em`）で `OS/2`（Typo / Win）と `hhea` の上下端・LineGap を整合させたうえで `OS/2.fsSelection` の `USE_TYPO_METRICS` を有効化する。これにより Windows / macOS / Linux 間の行間差異を防ぐ。
- **BIZ UDGothic の視覚縮小と重心維持**:
  - 仮想ボディ内の窮屈さを緩和するため、`bizud_visual_scale` を乗じて等方縮小する。その際、外接枠の中央揃えではなく元の送り幅に対する比率で配置し、句読点や括弧類が持つ左右非対称なアキを維持する。
  - 縦位置は英字 x-height 中心への機械的な一致よりも、BIZ UDGothic 本来の仮想ボディを行セル（`[-win_descent, +win_ascent]`）中央へ収める `y_offset` で調整し、上下のはみ出しや欧文ディセンダとの接触を防ぐ。
- **結合文字の配置**:
  - 結合濁点・半濁点（`U+3099`, `U+309A`）は送り幅 `0` とし、直前の全角セル右上へ重なる位置に配置する。
  - 欧文等の非前進結合記号（Unicode カテゴリ `Mn` / `Me`）は送り幅 `0` とし、直前の半角セルへ重なる位置に配置する。
- **Nerd Fonts グリフの配置分離**:
  - **Powerline ディバイダ（`U+E0B0..U+E0D7`）**: 隣接セルとの接続と左右の食い込み（bleed）を維持するため、水平方向は `x = 0` 基準、垂直方向は素材セルから目標垂直セル全体へ非等方写像する。
  - **通常アイコン**: アスペクト比を保った等方スケールでセル上限枠内に収め、水平中央・垂直セル中心基準（上下端のはみ出し補正付き）に配置する。

## 6. ヒンティングと OpenType テーブル方針

- **Hack 単体への先行ヒンティング**: 合成後フォント全体への自動ヒンティングは行わない。輪郭正規化・上流ヒント除去後の **Hack 単体**にのみ `ttfautohint` を適用し、BIZ UDGothic・Nerd Fonts 由来グリフ（異体字を含む）はすべて無ヒントで合成する。これにより、複雑な和文輪郭への不要なヒント付与や、変形済みグリフの上流命令と Hack 側 `fpgm` / `prep` / `cvt` の不整合を防ぐ。
- **ツール境界で失われる情報の復元・正規化**:
  - FontForge が等幅 TTF 生成時に等幅へ上書きしてしまう 0 幅結合記号の送り幅を、元フォント基準で復元する。
  - FontForge 合成経由で欠落する異体字セレクタ（UVS / `cmap` format 14）を BIZ UDGothic の中間 SFD から復元し、サブセット化時も UVS セレクタを明示指定して未符号化異体字グリフの脱落を防ぐ。
  - `GDEF` テーブルに結合記号クラス（Mark = 3）および GSUB リガチャのキャレット位置（GID 昇順 Coverage）を生成する。
  - `name` テーブルはレガシーな Mac Roman（platformID 1）を除去し、Windows Unicode（platformID 3）に統一する。
- **`fontbakery` の除外項目**:
  - `file_size`: CJK グリフと Nerd Fonts アイコン群を同梱する設計上、欧文単体フォント向けのサイズ閾値を超えるため除外する。
  - `case_mapping`: 上流フォント由来の片側ケース文字や記号類（`ƒ`、丸囲み英小文字、IPA 等）を削らず保持するため除外する。

## 7. 手動品質確認（QA）と保留事項

### 7.1 手動表示確認の観点

自動検証では代替できない以下の視覚項目を、主要 OS（Windows / macOS / Linux）のターミナル・エディタ・ブラウザ（9〜18pt 程度）で確認する。確認用テキストは [tests/rendering/sample.txt](../tests/rendering/sample.txt) を用いる。

- 半角 2 文字と全角 1 文字の表示幅が厳密に揃うこと
- 文字の上下切れがなく、行間とアンチエイリアスが自然であること
- Hack の判別性（スラッシュ付き `0`、`1` / `l` / `I`、引用符）と BIZ UDGothic の可読性が損なわれていないこと
- 罫線・ブロック要素および Powerline ディバイダが隣接セルと隙間なく接続すること
- 自動チェックだけでは設計差と不具合を切り分けにくい字形項目（`alt_caron` や輪郭数警告など）に視覚上の破綻がないこと

### 7.2 既知の保留事項

- `chws` / `vchw`（連続約物のアキ調整）feature は未実装。等幅グリッド維持との兼ね合いを踏まえ、必要が生じた段階で導入を検討する。

## 8. 参考資料

- [Hack](https://github.com/source-foundry/Hack)
- [BIZ UDGothic](https://github.com/googlefonts/morisawa-biz-ud-gothic)
- [Nerd Fonts](https://github.com/ryanoasis/nerd-fonts)
- [FontForge Python Scripting](https://fontforge.org/docs/scripting/python.html)
- [fontTools Documentation](https://fonttools.readthedocs.io/)
- [ttfautohint Documentation](https://freetype.org/ttfautohint/doc/)
- [OpenType Specification](https://learn.microsoft.com/typography/opentype/spec/)
- [SIL Open Font License 1.1](https://openfontlicense.org/)
- [HackGen](https://github.com/yuru7/HackGen) / [PlemolJP](https://github.com/yuru7/PlemolJP)（合成フォントの参考実装）
