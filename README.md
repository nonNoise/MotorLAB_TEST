# MotorLab_SPEC

**モーターの特性試験を、ブラウザーで「調整 → 計測 → グラフ確認 → 次の試験」と進めるソフトウェアです。**

対象は **Raspberry Pi Compute Module 4（CM4）＋ IgH EtherCAT Master ＋ TLC57E**。現在は、実機に先行して操作を確認できるデモと、IgHの機器検出・識別照合を実装しています。

> デモの波形・数値は合成データです。実機の周期制御・運転はまだ実装していません。IgHモードは接続確認までで、実機の計測開始はロックされています。

## できること

- 工程00でデモ／EtherCATを選択。**デモは機器確認を省略してOKで開始**できます。
- Linux以外、またはIgHの`ethercat`コマンドがない環境ではデモのみ選択可能。
- Linux＋IgHがある環境ではEtherCATを選択し、TLC57Eの識別情報を照合。
- 各試験を個別ページで表示。調整が終わるまでOKを待ち、明示操作で計測を開始。
- 指令・応答のライブグラフ、基本指標、CSV／JSONの保存。
- 全工程終了後の結果一覧、波形付き日本語PDFレポート。

基準仕様は [SPEC.md（v0.5.0）](SPEC.md)。仕様の36試験のうち、現在のデモは次の6試験です。

| ページ | 試験ID | 内容 |
| --- | --- | --- |
| 00 | — | モード選択・EtherCATセットアップ・機器確認 |
| 01 | T001 | 静止安定性 |
| 02 | T005 | 位置ステップ応答 |
| 03 | T006 | 速度ステップ応答 |
| 04 | T013 | 左右対称の慣性負荷・位置応答 |
| 05 | T014 | 左右対称の慣性負荷・速度応答 |
| 06 | T025 | 右側おもり・角度保持（単一角度） |
| 結果一覧 | — | 全工程の集計・レポート出力 |

## まずデモを動かす

必要なもの：**Git、Python 3.11以上、ブラウザー**。検証環境はWindows x64／Python 3.12／Chromeです。

### Windows（PowerShell）

```powershell
git clone https://github.com/nonNoise/MotorLAB_TEST.git
cd MotorLAB_TEST
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m motorlab
```

[http://127.0.0.1:8876/](http://127.0.0.1:8876/) を開きます。終了は起動したターミナルで **Ctrl+C**。

2回目以降は、プロジェクトのディレクトリから `.\start-demo.ps1` でも起動できます。ポートを変更する場合は `.\start-demo.ps1 -Port 8878` を使います。

### Linux／CM4

CM4の管理用IPが 192.168.1.4 の場合は、インストール後に
`.venv/bin/python -m motorlab --host 192.168.1.4` で起動し、
[http://192.168.1.4:8876/](http://192.168.1.4:8876/) にアクセスします。
指定したIPは自動で許可されます。別名で開く場合は `--allowed-host motorlab.local` を追加します。
`--host 0.0.0.0` の場合はアクセス先のIPや名前を `--allowed-host` で明示してください。

```sh
git clone https://github.com/nonNoise/MotorLAB_TEST.git
cd MotorLAB_TEST
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m motorlab
```

Linux／ARM64でのインストール・動作は未検証です。依存パッケージの対象wheelがない場合は、対象OS・Python版に合わせてビルド条件を確認してください。Windowsの`.venv`はCM4にコピーせず、作り直します。

## デモの操作

1. **00：セットアップ**でデモを選択し、**「確認完了・OK → 01へ」**を押します。機器確認は不要です。
2. 各試験の右側に表示される、接続・治具・原点／可動範囲・試験条件の4項目を順番に確認します。
3. 調整が完了した項目ごとに**「調整完了・OK」**を押します。全項目がそろうまで開始できません。
4. **「計測開始」**で合成波形を表示。終了後に原波形と解析結果を自動保存します。
5. 結果を確認し、**「次の試験の準備へ」**で次ページへ進みます。移動だけでは計測を開始しません。
6. 最後に**「全工程の結果を確認」**を押すと、結果一覧・詳細レポート・PDFを利用できます。

工程00は`/setup`、各試験は`/tests/T001`など、結果一覧は`/summary`です。URLを直接開いても試験順序や確認工程は飛ばせず、サーバーの現在の工程を表示します。

条件変更・再試験・次の試験では調整OKを解除します。操作できるブラウザーは1つで、別画面は閲覧専用です。操作画面との通信が5秒途切れると模擬計測を中断します。

## CM4でEtherCATを使う

詳しい準備手順は **[CM4／IgH／TLC57Eセットアップ](docs/cm4-setup.md)** を参照してください。

1. CM4に、使用カーネルと専用NICに対応したIgHを導入し、マスターを設定・起動します。
2. `ethercat slaves --master 0 --verbose`で機器情報を読み取れる状態にします。
3. TLC57Eの銘板・メーカーESIと照合し、Vendor ID／Product Code／Revisionを記入したJSONプロファイルを用意します。
4. CM4で`MOTORLAB_DEVICE_PROFILE`にそのファイルの絶対パスを設定してMotorLabを起動します。
5. ブラウザーでEtherCATを選択して適用し、「機器を確認」→「確認完了・OK」で01へ進みます。

IgHの有無を判定するのは**ブラウザー端末ではなくMotorLabサーバー**です。Windows側サーバーからCM4へ遠隔接続する構成ではありません。CM4側でサーバーを動かしてください。

機器確認はMaster 0・位置0・1台構成が対象です。識別不一致、未検出、複数台、読み取り失敗では01へ進めません。OK時にも再照合します。接続確認は運転許可を意味しません。

別PCのブラウザーから開く場合の例（実際のホスト名・IPに置き換え）：

```sh
export MOTORLAB_DEVICE_PROFILE=/absolute/path/tlc57e.json
.venv/bin/python -m motorlab --host 0.0.0.0 --allowed-host motorlab.local --allowed-host 192.168.1.50
```

認証は未実装です。信頼できる管理用LAN内で利用してください。既定ではlocalhostのみで待ち受けます。

## 結果とPDF

| 保存先 | 内容 |
| --- | --- |
| `results/DEMO-<UUID>/samples.csv` | 全サンプルの原波形 |
| 同ディレクトリの`result.json` | 条件、指標、単位、確認履歴、品質、解析条件 |
| 同ディレクトリの`manifest.json` | 保存状態とCSV／JSONのSHA-256 |
| `results/reports/REPORT-<UUID>/` | 集計JSONと日本語PDF |

- 通常のPDFは一覧1ページ＋6試験の詳細で7ページ。再試験があれば履歴ページが追加されます。
- 各試験の最後の有効結果を採用し、中断・再試験も履歴として残します。合否基準未設定なので「合格」とは判定しません。
- PDF作成だけ失敗した場合は、詳細レポートから再試行できます。
- [保存済みレポート一覧](http://127.0.0.1:8876/reports)で過去の結果を閲覧できます。
- [サンプルPDF](output/pdf/MotorLab_demo_report.pdf)を同梱しています。すべて模擬データです。

保存データはサーバー再起動後も残りますが、途中の工程・セッションは復元しません。計測途中の強制終了・電源断からの波形復旧も未実装です。保存失敗時は次工程を止めて再保存できます。

`results/`、仮想環境、ログ、テスト生成物はGit管理対象外です。必要な測定結果は別途バックアップしてください。

## 実装範囲と今後の作業

| 項目 | 状態 |
| --- | --- |
| 6試験のデモ、確認ゲート、グラフ、CSV／JSON、PDF | 実装・Windowsで検証済み |
| IgH読み取り、機器プロファイル照合、00→01のゲート | 実装済み。CM4／TLC57E実機では未検証 |
| 実機用C周期制御、HAL／IPC、PDO制御、励磁・停止 | 未実装 |
| 周波数応答、モデル係数推定、独立データによるモデル検証 | 未実装 |
| 仕様書の残り30試験、負荷・角度の自動掃引 | 未実装 |

デモの仮想サンプル周期は1 ms、画面表示は5点ごとに間引き、HTTPポーリングは約10 Hzです。実時間1 kHz制御の保証ではありません。簡略化した合成応答は実機の物理モデルや同定結果として使用しないでください。

## 開発・テスト

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

2026-12-13時点で**26件成功**。確認ゲート、環境判定、識別照合、保存・停止、レポート、PDFなどを検証しています。TestClient由来のhttpx非推奨警告が1件あります。

ブラウザー試験には、別途Node.js・Playwright・Chromeが必要です。現在のE2EはWindowsのデモ環境向けです。

```powershell
# インストール済みPlaywrightのパッケージディレクトリを指定
$env:PLAYWRIGHT_MODULE = 'C:\path\to\node_modules\playwright'
node tests/browser.cjs
```

工程00、全6試験のページ遷移、確認OK、波形とCSVの一致、結果一覧、PDFダウンロード、再試験、タブレット幅を確認します。実行時のUIはCDN不要で、外部リクエストを遮断した検証も通過しています。

## ファイル構成

```text
motorlab/
  commissioning.py   IgH環境判定・機器情報読み取り
  workbench.py       モード切替・工程00のゲート
  runner.py          試験進行・操作権・確認・保存
  demo.py            合成応答・基本指標
  server.py          FastAPI・API・画面配信
  reports.py         結果集計・PDF作成
  static/            HTML・JavaScript・CSS
  assets/            日本語フォントとライセンス
 tests/              Python/API・ブラウザーテスト
 docs/               セットアップ・設計・依存情報
 SPEC.md             元の仕様書
 requirements.lock   検証環境の固定依存
```

[依存情報](docs/dependencies.md)／[実機情報の確認状況](docs/device-verification.md)／[設計上の試験フロー](docs/workflow.md)／[第三者ライセンス](THIRD_PARTY_NOTICES)

## リポジトリの更新方針

このプロジェクトは、依頼された変更と必要な検証が完了したらcommitし、`origin`へpushします。自動実行の常駐処理ではなく、開発作業ごとの運用方針です。pushに失敗した場合はローカルcommitを保持して状況を報告します。詳細は[AGENTS.md](AGENTS.md)に記載しています。
