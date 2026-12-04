# HA-Gothick

![サンプル画像](./docs/sample.png)

欧文フォント **Hack** と日本語フォント **BIZ UDGothic** を合成し、**Nerd Fonts Symbols Only** のアイコンを統合した日本語対応の等幅プログラミングフォント（半角:全角 = 1:2）です。

設計方針・仕様の詳細は [docs/spec.md](docs/spec.md)、ビルドパラメータは [config/config.yaml](config/config.yaml) を参照してください。

## 前提ツール

- `docker`

ローカル環境（Apple Silicon 含む）と CI の出力を一致させるため、ビルド・検証は `linux/amd64` の Docker コンテナ内で実行します。

## セットアップ（ソースフォント取得）

初回はビルド用イメージを作成し、コンテナ内でソースフォントの取得と依存同期を実行します。

```bash
docker build --platform linux/amd64 -t ha-gothick-build:latest .
docker run --rm \
  --platform linux/amd64 \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp/ha-gothick-home \
  -e UV_CACHE_DIR=/work/.uv-cache \
  -v "$PWD:/work" \
  -w /work \
  ha-gothick-build:latest \
  bash ./setup_build_env.sh
```

手動で配置する場合は、[config/config.yaml](config/config.yaml) の `sources` / `weights` で指定された TTF ファイルを `sources/` 配下に配置してください。

## ビルド

```bash
bash ./build.sh
```

単一ウェイト指定（`--weight Regular`）やクリーンアップ（`--clean`）などのオプションは `bash ./build.sh --help` を参照してください。

成功すると `dist/` に以下が出力されます。

```text
dist/
├── HA-Gothick-Regular.ttf
├── HA-Gothick-Bold.ttf
└── LICENSE.txt
```

## 検証

生成済みフォントの構造検証・`fontbakery` チェック・TTX ダンプ出力を実行します。

```bash
docker run --rm \
  --platform linux/amd64 \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp/ha-gothick-home \
  -e UV_CACHE_DIR=/work/.uv-cache \
  -v "$PWD:/work" \
  -w /work \
  ha-gothick-build:latest \
  bash ./validate.sh
```

## 開発（Lint / Format / Test）

ローカルに `uv` がある場合は直接、ない場合は上記コンテナ内で実行できます。

```bash
uv run ruff check .
uv run ruff format .
uv run python tests/test_mapping_preservation.py
uv run python tests/test_nerd_patch.py
```

FontForge 依存のテストはコンテナ内で実行します。

```bash
fontforge -script tests/test_scale_upm.py
```

## ライセンス

合成フォントの配布ライセンスは SIL Open Font License 1.1 です。上流フォントの権利表記を含む全文は [LICENSE](LICENSE) を参照してください。
