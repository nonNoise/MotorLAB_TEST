# デモの依存と実行条件

Python依存は `requirements.lock` に推移依存を含めて固定。Windows x64 / Python 3.12で検証。ARM64/Linuxは未検証。すべて非RT用途。

| パッケージ | 版 | 用途 | 配布メタデータのライセンス |
| --- | --- | --- | --- |
| FastAPI | 0.168.0 | ローカルAPI | MIT |
| wsproto | 1.2.0 | WebSocket通信 | MIT |
| Uvicorn | 0.56.0 | ASGIサーバー | BSD-3-Clause |
| NumPy | 2.5.5 | 合成波形・基本解析 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| Plotly Python | 7.2.0 | 同梱Plotly.jsのローカル配信 | MIT |
| pytest | 9.2.0 | 開発時テスト | MIT |
| HTTPX | 0.29.0 | 開発時APIテスト | BSD-3-Clause |
| ReportLab | 5.1.3 | PDF帳票・ベクトル波形 | BSD-3-Clause |
| pypdf | 7.3.1 | 開発時PDF検証 | BSD-3-Clause |
| fonttools | 4.69.1 | 開発時日本語フォント生成 | MIT |

日本語PDF用にNoto Sans JPを同梱。Google Fonts公式リポジトリのコミット `66a36c8c94b1a5d992ee4e7f392fccfe4945767c` から取得した `ofl/notosansjp/NotoSansJP[wght].ttf` を、fonttoolsでwght=400のTrueTypeフォントへ変換。原本・生成版・OFL-1.1ライセンスは `motorlab/assets/` に保存。フォントのSHA-256は同ディレクトリの `sha256.json` を参照。PDFには必要グリフを埋め込みます。実行時の外部フォント取得はありません。

PDFはCM4上でもブラウザープロセス不要で出力できるようReportLabを採用。[ReportLab公式フォント資料](https://docs.reportlab.com/reportlab/userguide/ch3_fonts/) を参照。レポート画面とPDFは同じ保存済みレポートJSON・CSVを入力に使用します。

Web・グラフ・数値配列に既存ライブラリを使用。Plotly.jsはPythonパッケージ内のアセットを配信し、CDNを使わない。ブラウザー検証には環境に導入済みのPlaywrightとChromeを使用。再現時は両者の別途導入が必要。

参照：[FastAPI静的配信](https://fastapi.tiangolo.com/tutorial/static-files/)、[Plotly波形追記](https://plotly.com/javascript/streaming/)。

ライセンス原文はインストール済みPython配布物から `docs/licenses/` に複写。法務レビュー、SBOM、脆弱性監査は未実施。再配布可能性を認定するものではない。

## オフライン導入

対象OS・CPU・Python版に一致するオンライン環境でwheelを取得し、ソースとともに搬送する。

```text
python -m pip download --only-binary=:all: -r requirements.lock -d wheelhouse
python -m pip install --no-index --find-links wheelhouse -r requirements.lock
```

対象wheelがなければ依存版・ビルド条件を確認する。WindowsのwheelをARM64 Linuxへ流用しない。UIは外部リクエスト遮断で検証済み。完全オフラインの新規環境構築は未検証。

## Linuxの常駐Cエンジン

IgH 1.6に加え、制御パケットの厳密なJSON解析に[Jansson](https://jansson.readthedocs.io/) 2.14系（MIT）を使用します。CM4ではDebian arm64のlibjansson-devを使用し、実際の版を `dpkg-query -W libjansson-dev` で確認できます。OS依存のためPythonのrequirements.lockには含めません。RTワーカーはJSONを解析しません。
