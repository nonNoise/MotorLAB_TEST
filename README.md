# MotorLab_SPEC

**モーターの特性試験を、ブラウザーで「調整 → 計測 → グラフ確認 → 次の試験」と進めるソフトウェアです。**

対象は **Raspberry Pi Compute Module 4（CM4）＋ IgH EtherCAT Master 1.6 ＋ TLC57-E** です。

**[実機試験の準備と操作手順](docs/cm4-setup.md)** にメーカーESI・マニュアル、ビルド、設定、確認項目をまとめています。PDO通信（励磁指令なし）、現在位置保持、相対位置移動を順に実行します。実機未検証の開発版です。初期設定では励磁指令を出しません。

## 既存環境の更新とライブ表示

試験を終了してプロジェクト直下で更新します。実機用Cエンジンを更新する場合は下記の「CM4でEtherCATを使う」に従い再ビルド・再起動してください。CM4では同じシェルで機器プロファイルの設定を引き継いでください。

```sh
git pull --ff-only
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m motorlab --host 192.168.1.4
```

デモと実機の波形・状態を同一オリジンのWebSocket `/api/live` で表示します。計測中は約40 msごとを目安に、指令・応答・偏差を全点まとめて転送します。実機の位置はpulse、偏差は右軸です。通信試験の指令欄は保持用の内部値です。開始・停止・設定と確定CSV／PDFはHTTPを使用します。プロキシ経由の場合はWebSocketのUpgradeを許可してください。

画面上部の往復時間はブラウザーとサーバー間の応答時間です。EtherCAT周期の遅延とは別です。未受信は転送待ちの点数、欠番は受信した連番の不一致を示します。再接続すると同じrunの続きから取得します。停止済みの試験を自動再開することはありません。操作画面の応答が途絶えると、実機は約1秒、デモは約5秒で中断を要求します。C側は独立してPythonの監視信号を確認します。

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

## 工程00で進めないとき

「EtherCAT」を選択して「モードを適用」→「機器を確認」を押します。失敗時には画面にコード、対処方法、期待値と実機の比較、IgHの出力が表示されます。診断JSONはホスト名、機器シリアル、設定パスを含むため、共有前に確認してください。

CM4のMotorLab起動ユーザー・同じ環境変数で、リポジトリ直下からも確認できます。読み取りのみで、励磁やOP移行は行いません。

```sh
.venv/bin/python -m motorlab.commissioning
```

| コード | 確認する箇所 |
|---|---|
| CLI / MASTER / PERMISSION | ethercatのPATH、マスターの起動、/dev/EtherCAT0 の権限 |
| NO_SLAVE / COUNT | 専用NICのリンク、電源、IN端子、接続台数 |
| PROFILE | MOTORLAB_DEVICE_PROFILEの指定先とJSON |
| IDENTITY / UNSUPPORTED | 銘板・ESIとVendor ID、Product Code、Revision |
| AL_STATE | AL状態とエラーフラグ、ドライブの異常表示 |

MOTORLAB_DEVICE_PROFILEを指定しない場合は内蔵のTLC57-E Rev.1識別値で照合します。利用できる実機試験はPDO通信（励磁指令なし）のみです。明示した設定ファイルが無効な場合は停止します。

## CM4でEtherCATを使う

[CM4実機手順](docs/cm4-setup.md)に従い、IgHのマスターと開発環境を用意します。無負荷で、独立した停止手段を準備してください。

**CとPythonを別々に起動します。** デモにはCは不要です。実機は同じLinuxユーザーでターミナルを2つ開き、リポジトリ直下で実行します。IgHの配置先が /usr/local の例です。

### C起動時のEtherCAT通信初期化

モーターの停止と機器の固定を確認し、TLC57-Eを1台接続してからターミナル1でCエンジンを起動します。起動時にMaster 0の機器識別値を照合します。SAFEOP / Flag E の場合はAL Status Codeを読み取り、INIT → PREOPへの復旧を1回だけ試みます。正常なPREOP・SAFEOP・OPは変更しません。ドライブのFaultリセット、励磁、自動試験は行いません。

`[BOOT] 確認完了` と `[IDLE]` が出たらブラウザで工程00の「機器を確認」を押してください。起動前の検出結果は自動更新されません。初期化が失敗したら試験受付を開始せず終了します。再起動を繰り返さず、[起動ログの確認手順](docs/cm4-setup.md#boot)を参照してください。

**EtherCATにsudoが必要なCM4** では、下記の通常起動の代わりに次を使えます。両端末とも同じ一般ユーザーで開き、スクリプト自体とPythonにはsudoを付けません。

```sh
sudo apt install acl util-linux build-essential libjansson-dev
make IGH_PREFIX=/usr/local
sh scripts/start-igh.sh
```

起動時に `[RT CHECK] SCHED_FIFO priority=50 OK` が出ることを確認します。旧版で `exit=69` と `sched_setscheduler: Operation not permitted` が出ていた場合も、このスクリプトで起動します。別の端末やサービスで起動済みのCには設定が反映されません。

[権限設定の範囲と確認方法](docs/cm4-setup.md#permissions)も参照してください。すでに権限を設定済みの場合は通常起動できます。

```sh
sudo apt install build-essential libjansson-dev
make IGH_PREFIX=/usr/local
./build/motorlabd
```

ターミナル2でWebサーバーを起動します。

```sh
.venv/bin/python -m motorlab --host 192.168.1.4
```

初期状態は通信試験のみです。保持・移動試験では両方の端末で起動前に同じ機器設定を指定してください。Cの終了はCtrl+Cです。Pythonだけを再起動してもCは常駐します。試験中に接続が切れると停止処理に入ります。

### 工程02のブラウザ設定ガイド

工程01の成功後に「02 無負荷・現在位置保持」を選択します。設定が不足している場合はブラウザで次の順に進みます。

1. 無負荷、固定、回転部の保護、独立停止を現場で確認します。
2. メーカーの調整ソフトでPA_002とPA_003を読み取ります。閉ループ設定と実際の指令パルス数を確認できるまで先へ進めません。
3. 設備で確認済みの移動上限、速度上限、許容偏差を入力します。初期値や試験01からの推定値は使用しません。
4. 入力内容を確認して「CM4に設定案を保存」を押します。結果フォルダの `profiles/<ID>/hold.json` に新規保存します。励磁許可を含むため、内容を確認してから画面に表示された2つの端末コマンドで適用してください。既存の設定とドライブのパラメータは変更しません。

設定案の保存操作では励磁しません。適用後は00と01をやり直し、02の確認と試験開始を別々に操作します。この設定案では03は実行できません。


画面の「Pythonの機器設定」とC起動時の `profile=` を確認します。内蔵設定のままでは工程01のみ利用できます。[機器設定手順](docs/cm4-setup.md#permissions)に従い、両方の端末で起動前に `MOTORLAB_DEVICE_PROFILE` に同じJSONの絶対パスを指定します。工程02では移動量 `move_pulses` は不要です。換算値・監視上限が不明な間は `allow_enable` をfalseに保ってください。

### 工程01・02の開始と終了

工程01は制御語を0に保つ通信試験です。SW=0x0231（Ready to switch on）も通信対象とします。運転許可がOFFでも電圧ありのビットが立つため、電源遮断の確認には使えません。工程02も0x0231から開始可能です。**工程02の開始ボタンを押すと実際に励磁します。** 軸を無負荷にし、固定・保護・独立停止を確認してください。前回停止未確認の場合は現物と電源状態を確認してから工程00へ戻ります。

工程02は位置と速度の静止確認後、現在位置を目標に保持します。記録中は運転許可ON、終了時は制御語ゼロ送信後に運転許可OFF・速度ゼロ・位置不変を確認します。ログのprevCWは直前に送信した制御語、SWは受信した状態語です。工程03は従来どおりSwitch on disabledが必要です。

### 工程01が進まないとき

「01 PDO通信（励磁指令なし）（選択中）」は現在の試験名です。操作はその下の「無負荷・固定・独立停止・試験条件を確認しました・OK」から始めます。02と03は前工程の成功後に選択できます。

OKが無効なら、画面の理由とPythonの接続先を確認してください。C端末の起動行とソケットのパスが同じか比較します。Cを後から起動した場合も自動で表示が更新されます。「状態を再確認」は画面の状態を読み直すだけで、試験を開始しません。

C端末に時刻付きで診断ログが出ます。ファイルにも残す場合は通常の起動コマンドを次に置き換えます。

```sh
./build/motorlabd 2>&1 | tee motorlabd.log
```

工程00と工程01のOK確認はPython側です。工程01で「PDO通信試験開始（励磁指令なし）」を押し、Pythonの再確認が通るとCに接続します。最後に表示された行と、その直前のエラーを確認します。

| 表示 | 確認する内容 |
|---|---|
| [IDLE] のまま | Cは接続待ち。ブラウザのエラー、Python端末、両プロセスのユーザーとソケットパスを確認 |
| [IPC] / [HELLO] / [START_RUN] | 接続、試験ID、開始受付。拒否時はcodeを表示 |
| [INIT] / [MASTER] / [SLAVE] | マスター取得、台数、スキャン中か、機器識別値 |
| [CONFIG] / [ACTIVATE] / [RT] | PDO・DC・SDO設定、有効化、メモリ固定、周期優先度。失敗した関数は[ERROR]に表示 |
| [WAIT] | リンク・OP・WKCと工程別のドライブ状態、mode=8、速度ゼロの連続確認。stableは連続成立回数。通信未確立時のPDO値は参考外 |
| [RECORD] | 記録済みサンプル数。目標は4000点 |
| [STOP] / [RESULT] | 停止確認と最終結果。exit=0はC処理正常終了。ブラウザ側でもデータを検証 |

状態変化時と約1秒ごとに表示します。周期処理からは別プロセスに非ブロッキングで通知するため、出力が詰まると一部のログが欠けることがあります。試験中断時は最初のreasonと最後のexitの両方を確認してください。


[通信APIの詳細](protocol/README.md) ／ [CM4でのビルド・通信確認](docs/cm4-setup.md)

[CM4の画面](http://192.168.1.4:8876/) でEtherCATを選択・適用し、機器確認 → OK → PDO通信試験へ進みます。IPは実際の管理用アドレスに変更してください。HTTPでの直接操作は隔離した管理LANに限定してください。SSH転送も利用できます。

実測のCSVとJSONは `results/IGH-<UUID>/` に保存します。位置・速度はpulse、pulse/sで表示します。励磁を伴う試験には機器別設定を別途作成し、実機の許容値を記入してください。詳細は[設定表](docs/cm4-setup.md)を参照してください。

## デモの結果とPDF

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
| IgH用C周期制御、PDO、励磁・停止、ブラウザー操作 | 無負荷CSP用を実装、実機未検証 |
| 周波数応答、モデル係数推定、独立データによるモデル検証 | 未実装 |
| 仕様書の残り30試験、負荷・角度の自動掃引 | 未実装 |

デモの仮想サンプル周期は1 msです。実時間1 kHz制御の保証ではありません。簡略化した合成応答は実機の物理モデルや同定結果として使用しないでください。

## 開発・テスト

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

2026-12-14時点で**44件成功、Linux専用の結合試験1件はWindowsでスキップ**。確認ゲート、環境判定、識別照合、保存・停止、レポート、PDFなどを検証しています。TestClient由来のhttpx非推奨警告が1件あります。

ブラウザー試験には、別途Node.js・Playwright・Chromeが必要です。現在のE2EはWindowsのデモ環境向けです。

```powershell
# インストール済みPlaywrightのパッケージディレクトリを指定
$env:PLAYWRIGHT_MODULE = 'C:\path\to\node_modules\playwright'
node tests/browser.cjs
```

工程00、全6試験のページ遷移、確認OK、波形とCSVの一致、結果一覧、PDFダウンロード、再試験、タブレット幅を確認します。実行時のUIはCDN不要で、外部リクエストを遮断した検証も通過しています。

## ファイル構成

```text
native/daemon.c      常駐IPCサーバー
motorlab/ipc.py      Unixソケットクライアント
native/tlc57e.c      IgH 1.6 周期制御
profiles/            TLC57-E設定例
motorlab/
  hardware.py        実機プロセス監視と記録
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
