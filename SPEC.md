# ArtifactNoise MotorLab — ソフトウェア要求・基本設計仕様書

- 文書版: 0.5.0（2026-12-13、実機組立・初回試運転対応。v0.4.0の全要件を継承）
- 対象: Codex / 開発者
- 基本方針: Pythonによる試験管理・可視化・解析と、Cによるリアルタイム制御を分離し、通信方式に依存しないモーター特性評価基盤を構築する。
- 初期対象: TLC57-E（EtherCAT、軸径8 mm、公称保持トルク1 N·mとして設計中）。機種固有の値は実機資料および既存動作確認済みコードで検証する。
- 本書は実測結果や安全認証を示すものではない。未確定のハードウェア仕様を推測して実機を動かさないこと。

## 0. Codexへの実装指示

1. 既存リポジトリを最初に調査する。AGENTS.md、README、ビルド方法、IgH/TLC57-Eの既存Cコード、ESI、PDO設定、CiA 402状態遷移、エンコーダ単位変換を確認し、既存の動作を壊さないこと。既存コードがなければ新規構成を作る。
2. 既存コードから確認した項目と未確認項目を `docs/device-verification.md` に記録する。PDOのオフセット・単位・停止動作・ウォッチドッグ・対応モードを推測しない。
3. 最初の実装はシミュレータで完結させる。Cエンジン、IPC、Python Webサーバー、ブラウザ手順式UI、試験定義、解析、保存を実際に接続し、テストを実行する。実機未確認のドライバは明示的に未対応とする。
4. 第1段階から通信方式に依存しないAPIを使う。EtherCATの処理をPython Webサーバーや試験定義に埋め込まない。CANの実装そのものは後回しでよいが、設計上の境界とテストを先に用意する。
5. 実機は既定で禁止する。起動時の自動励磁、自動再始動、未確認の速度・加速度・停止方式による試験は禁止する。実機の限界値は承認済みの設定でのみ有効化する。
6. 下記36試験はすべてカタログに定義する。未実装や必要機能が欠ける試験を、成功・計測済みと表示してはならない。各試験を `supported / unsupported / requires_setup / not_implemented` として識別する。
7. 実装は段階ごとにビルド・テストし、READMEに再現手順、変更内容、実行済みテスト、実機未検証事項を記載する。テスト結果を捏造しない。
8. 本書に示すファイル名・APIは提案仕様である。既存リポジトリに適した変更は許可するが、責務分離、互換性、安全性の要件は維持し、変更理由を記録する。
9. 全runの原波形CSV自動バックアップと、スキーマ付きJSON結果を必須とする。手動エクスポート操作やブラウザ接続に依存させない。外部プログラムはSQLiteやMotorLab本体なしで保存ファイルを読めること（第14章）。

10. 実績のある外部ライブラリを積極的に利用する。数値解析・Web・グラフ・プロトコル・テスト等の汎用機能を独自実装しない。第3章の候補に限定せず、合理的な追加・代替をCodexの判断で行ってよい。ただし安全性・ライセンス・ARM64対応・再現性・オフライン動作の条件を守り、採用理由と検証結果を記録する。RTループには未検証の依存を持ち込まない。

## 1. 目的とスコープ

### 1.1 目的

- モーターの位置・速度・負荷応答、通信安定性、個体差を再現可能な条件で評価する。
- 指令と実測値を同期記録し、閉ループの入出力モデルを同定・検証する。
- 10台の同型モーターを同じ試験条件で比較し、個体別の試験成績書とデータを提供できるようにする。
- 将来のCANopen、独自CAN/CAN-FD、複数軸、外部センサ対応に備える。

### 1.2 初期ハードウェア

| 項目 | 初期構成 |
|---|---|
| ホスト | Raspberry Pi CM4、Debian 13、リアルタイム対応Linux（実際のカーネル設定を確認） |
| EtherCAT | Intel I210、IgH EtherCAT Master 1.6.13を想定 |
| DUT | TLC57-E、単軸、CSP/CSVを初期対象 |
| 周期 | 1 ms（設定可能、実機が対応する周期のみ） |
| 治具 | 水平軸、固定ベース、交換式アーム、対称/片側のおもり |
| アーム設計案 | A5052 無処理、120 × 40 × 6 mm、四隅R10、取付半径30/40/50 mm、中央φ12、SHF8固定M5×2（32 mmピッチ）、おもり固定M4×6 |
| ハブ候補 | SHF8、軸径8 mm、外形参考42 × 10 × 23.4 mm、取付穴φ5.6。実物穴ピッチと回転用途適合は要確認 |
| ベース設計案 | SPHC 6 mm、150 × 150 mm（M4タップ45箇所）または200 × 150 mm（59箇所）、20 mm格子、机固定用φ6.6 ×4。採用寸法・表面処理・固定方式は実機確認 |
| おもり参考候補 | ミスミ FNCL-V4.5-D20-L20（鉄系、φ20 × 20 mm、内径φ4.5、理論約46.8 g/個）、M4×25ボルト候補。追加ワッシャー等は実物登録。回転部品・締結具の質量も含める。使用可否は機械安全評価で決定 |
| 計測 | 内蔵エンコーダ、PDOで取得できる状態値。外部トルクセンサは初期範囲外 |

### 1.3 評価範囲と非目標

- 位置・速度指令から内蔵フィードバックまでの閉ループ特性を対象とする。絶対角度精度、校正済みトルク、真の軸トルク、連続速度–トルク曲線、効率、モーター単体の電磁特性を保証しない。
- 慣性、摩擦、トルク定数を分離して同定できるとは仮定しない。取得可能性と仮定を解析結果に表示する。
- 初期版は単軸、CM4上のPython WebサーバーとCエンジン、PCのブラウザを主操作画面とする。同一LANからの操作も想定するが、既定はlocalhostのみ。LAN操作は明示設定・認証・暗号化・制御権管理を備えた場合のみ有効化する。ROS 2、複数軸は将来拡張。
- 研究・自社試験用のデータを生成する。規格適合、機能安全、第三者校正を自動的に認定する機能は対象外。

## 2. アーキテクチャ

```text
Browser (HTML/CSS/JavaScript, wizard / live charts / results)
                  | HTTP REST + WebSocket
Python Web server (非リアルタイム, FastAPI)
  API / CLI / Test Runner / Analysis / Storage / Report
                 |
       versioned IPC (Unix domain sockets)
                 |
C engine (独立プロセス)
  IPC thread -> validation -> bounded command queue
                                    |
  RT thread: receive -> state -> safety -> waveform -> command -> transmit
                  |                                  |
                  +-- sample ring --> non-RT logger / telemetry
                                    |
                          Motor HAL (logical axis)
                                    |
                   Drive profile / device adapter
                    |             |              |
               EtherCAT CoE   CANopen CiA402   vendor CAN
                    |             |              |
                  IgH          SocketCAN      SocketCAN

  Simulator backend: same logical interface, no physical IO
```

- Pythonは1 msごとの指令を送信しない。試験条件、信号パラメータ、停止要求のみを送る。
- CのRTループは周期送受信、指令生成、状態監視、サンプリングを行う。動的メモリ確保、ファイルI/O、JSON、printf、Web UI処理、ブロッキングIPC、無制限ロック待ちを入れない。
- 非RTスレッドがIPC、記録、診断を担当する。コマンドキューは有界、停止要求は通常コマンドの混雑に依存しない経路を設ける。
- Web UI描画は20–50 Hzを目安に間引くが、元波形は設定した制御周期で記録する。
- HALには論理軸の機能を定義し、通信層は別にする。CiA 402状態遷移は共有可能な部分のみ `profiles/cia402` に置く。CoEとCANopenの通信処理、PDOマッピング、メーカー拡張は各ドライバが担当する。
- バックエンド固有機能（EtherCAT DC、WKC、CANバスエラーなど）は名前空間付き拡張として公開する。
- 一つの物理軸に対する書き込み所有者はCエンジンのみ。Python WebサーバーはRunnerを一元管理する。操作権を持つブラウザまたはCLIは同時に1つ。閲覧クライアントは読み取り専用。

## 3. 技術選定と外部ライブラリの積極採用

### 3.1 採用方針

- 実績のあるOSS・標準ライブラリを優先し、同等機能の自作は避ける。外部ライブラリの数を制限すること自体を目的としない。開発工数・検証工数・保守性を改善するなら追加を許可する。既存リポジトリに適した代替も許可し、変更理由を記録する。
- 初期版で必要なもの、開発時のみ必要なもの、将来追加するものを分ける。候補表の全パッケージを無条件に導入する必要はない。
- MotorLab独自部分は試験定義、HAL、状態遷移、機器固有の単位変換、安全監視、データ品質、評価指標の定義と検証を中心とする。汎用ライブラリへの依存は各アダプタ内に閉じ込め、公開データ契約にライブラリ固有オブジェクトを漏らさない。

### 3.2 推奨スタック

| 用途 | 第一候補・代替候補 | 導入時期・使い方 |
|---|---|---|
| C基盤 | C11、POSIX threads、CMake/CTest | 初期必須。周期処理は予測可能な実装 |
| EtherCAT | IgH ecrt API | 実機段階。既存検証済みコード優先 |
| C JSON | yyjson（既存にJansson等があれば再利用可） | 初期推奨、非RTのIPC専用。厳格JSON |
| Cテスト | cmocka、CTest、ASan/UBSan | 開発時。sanitizerはRT性能評価と分離 |
| CANopen | CANopenNode/CANopenLinux または Lely CANopen | 後続。マスター側機能・PDO/SYNC・タイミングを検証して選定 |
| CAN診断 | SocketCAN、can-utils、python-can、必要に応じcanopen | 後続。Pythonは診断・設定用、周期制御はC側所有 |
| Python環境 | Python 3.11以上、uv、pyproject.toml、uv.lock | 初期。対象OS/ARM64に適合する版を選ぶ |
| Web API | FastAPI、Uvicorn、Pydantic | 初期。単一Runner、複数worker禁止 |
| UI | HTML/CSS/JavaScript、Bootstrap | 初期推奨。複雑化したらVue 3 + Vite等を検討、Nodeはビルド時のみ |
| Webグラフ | Plotly.js | 初期。波形追記、ズーム、Bode線図、確定結果。ローカル配信 |
| 高速波形 | uPlot | Plotly.jsが目標性能を満たさない場合にライブ表示専用として評価 |
| Web通信 | REST + WebSocket、必要に応じHTTPX | 初期。HTTPXはAPIクライアント・結合試験用途 |
| 数値計算 | NumPy、SciPy | 初期。線形代数、最適化、信号処理、統計 |
| 制御解析 | python-control（pip名 control） | 初期推奨。伝達関数・離散系・モデル検証 |
| 同定 | SciPy optimize/linalg、SysIdentPy | 線形・低次モデルを先行。SysIdentPyはARX/NARX等の候補として検証後追加 |
| 統計 | scipy.stats、statsmodels | 個体比較段階。混合効果モデル等は実験計画が適合する場合のみ |
| 波形表解析 | pandas、必要に応じPolars | 非RT、再解析・比較。原CSVの整数精度と欠測を保持。大容量は分割読み込み |
| 設定 | PyYAML safe_load、Pydantic | 初期。YAMLから型付き検証。重複キー拒否等は追加検証 |
| 公開スキーマ | jsonschema | 初期。JSON Schemaにより保存結果の契約を独立検証 |
| 保存 | 標準csv/json/sqlite3、pathlib、hashlib | 初期必須。CSV・JSONは公開形式。SQLiteは索引。HDF5/h5py、Parquet/pyarrowは追加形式のみ |
| CLI | argparse または Typer、Rich | 初期。非対話実行も可能にする |
| レポート | Jinja2、Matplotlib、必要に応じWeasyPrint | HTML/画像は初期推奨、PDFはオプション |
| テスト | pytest、Hypothesis、Playwright | 初期。IPC、異常注入、Web E2E、データ契約 |
| 品質管理 | Ruff、mypy/pyright、clang-format、clang-tidy | 開発時。既存ルールを尊重 |
| 依存監査 | pip-auditまたはOSV-Scanner、SBOM生成（CycloneDX/SPDX） | CI/リリース時。未解決リスクを記録 |

### 3.3 数値処理とグラフの再利用

- SciPyの `signal.welch` / `csd` / `coherence`、`optimize.least_squares`、NumPy/SciPyの線形代数等を活用する。計測値の立上り・整定などは第12章の定義を満たす薄いラッパーを実装する。ライブラリの既定値を無条件に採用せず、窓、閾値、単位、フィルタ、欠測処理を明示する。
- python-controlはモデルの応答・安定性・周波数応答評価に使う。計測データから係数を自動で正確に同定できると仮定しない。ARX等は既知シミュレータと独立検証runで評価する。
- SysIdentPyの非線形同定は追加候補。過学習・励振不足・閉ループの推定バイアスを考慮し、低次線形モデルより優れる根拠がある場合に採用。外部へのモデル受渡しは係数・次数・基底・遅延等をJSONで明示し、pickleを公開契約にしない。
- ライブ表示はPlotly.jsのバッチ追記等で描画負荷を制限する。UI上の間引き、バッファ上限、WebSocketの遅延は全サンプルCSVに影響させない。uPlotを使う場合も確定結果との共通データ契約を維持する。
- 重い解析・レポート生成は非RTで実行し、必要に応じワーカープロセスとCPU/メモリ予算を使用する。Webイベントループ、C周期スレッドに重い解析を入れない。

### 3.4 依存管理・ライセンス・安全

- Codexは必要に応じて追加ライブラリを選定してよい。公式文書、保守状況、対象Python/C/ARM64 Linuxの互換性、商用利用・再配布条件、推移依存、既知脆弱性を確認する。実機ホストへの未承認のシステム変更や実機運転は行わない。
- Pythonは `pyproject.toml` と `uv.lock` をコミットし、CIで `uv sync --locked` 等により再現する。既存の同等ロック方式があれば継続可。CMake依存は固定版/コミットと必要なハッシュを記録し、浮動するmain/masterを参照しない。JSをnpm管理する場合はlockfileと `npm ci` を利用する。手動同梱の場合は版・取得先・ハッシュを記録する。
- オフライン動作必須。CDN、外部フォント、クラウドAPI、テレメトリ、実行時自動更新に依存しない。依存取得はセットアップ段階に限定。オフラインインストール用wheel/アセット等の作成方法をREADMEに記載する。外部に計測値を送信しない。
- `docs/dependencies.md` に採用目的、バージョン、公式URL、ライセンス、導入区分、RT/非RT区分、対象環境の検証結果、代替候補を記録する。`THIRD_PARTY_NOTICES` と必要なライセンス文書を配布物に添付し、SBOMと監査結果を保存する。IgHを含むGPL/LGPL等の条件は配布方式ごとに確認し、プロセス分離だけで義務が消えるとはみなさない。未確認の商用再配布条件はリリース前の阻害事項として扱う。
- RTループは第2/8章の制約を厳守。Web、JSON、汎用ロガー、動的割当・不定ブロック・ネットワーク待ちを持つ処理は非RTのみ。通信ライブラリの周期処理も実際のブロッキング、割当、最悪時間を確認し、RT適性を推測しない。
- 依存の追加でCSV/JSON形式を独自形式へ置換しない。標準csv/jsonだけで読めることを維持する。ブラウザ無しCLIも維持する。
- 依存不足・取得失敗・ビルド失敗時は理由を記録し、未検証を成功と報告しない。ARM64実機性能、ライセンス監査、全依存のバージョン組合せは実装時に検証する。

### 3.5 公式資料（選定の出発点）

- FastAPI: https://fastapi.tiangolo.com/
- SciPy signal: https://docs.scipy.org/doc/scipy/reference/signal.html
- python-control: https://python-control.readthedocs.io/en/stable/
- SysIdentPy: https://sysidentpy.org/getting-started/getting-started/
- Plotly.js: https://plotly.com/javascript/
- yyjson: https://ibireme.github.io/yyjson/doc/doxygen/html/
- CANopenNode: https://canopennode.github.io/CANopenNode/
- CANopenLinux: https://canopennode.github.io/CANopenLinux/
- Lely CANopen: https://opensource.lely.com/canopen/docs/
- cmocka: https://cmocka.org/
- uv: https://docs.astral.sh/uv/concepts/projects/sync/

## 4. リポジトリ構成

```text
MotorLab/
  README.md
  AGENTS.md                 # 短い開発ルール。既存があれば尊重
  SPEC.md                   # 本書
  CMakeLists.txt
  pyproject.toml
  uv.lock                   # または同等の固定依存管理
  THIRD_PARTY_NOTICES
  engine/
    include/motorlab/{motor_hal.h,motor_types.h,protocol.h}
    core/{rt_loop.c,trajectory.c,safety.c,sampler.c,state_machine.c}
    profiles/cia402/
    drivers/{simulator,ethercat_igh,canopen,vendor_can}/
    ipc/
    storage/
    tests/
  motorlab/
    web/                    # FastAPI, REST, WebSocket, session/lease
      static/               # HTML/CSS/JS、グラフライブラリを同梱
    cli/
    ipc/
    runner/
    analysis/
    identification/
    storage/
    reports/
  definitions/
    tests/T001.yaml ... T036.yaml
    suites/
    devices/{simulator.yaml,TLC57-E.yaml}
    fixtures/
  protocol/                 # バージョン管理されたスキーマ・テストベクトル
  docs/
    dependencies.md        # 採用理由・版・ライセンス・検証結果
  tests/                    # Python単体・結合テスト
  results/                  # git管理外。出力先変更可
```

## 5. Motor HAL とデータ契約

### 5.1 HAL概念インターフェース

```c
typedef struct MotorDevice MotorDevice;

typedef struct {
    int (*configure)(MotorDevice *, const DeviceConfig *);
    int (*activate)(MotorDevice *);          /* RT開始前 */
    int (*get_capabilities)(MotorDevice *, MotorCaps *);
    int (*request_state)(MotorDevice *, MotorRequestedState);
    int (*request_mode)(MotorDevice *, MotorMode);
    int (*cycle_receive)(MotorDevice *, uint64_t now_ns);
    int (*read_state)(MotorDevice *, MotorFeedback *);
    int (*write_command)(MotorDevice *, const MotorCommand *);
    int (*cycle_send)(MotorDevice *, uint64_t now_ns);
    int (*request_stop)(MotorDevice *, StopKind);
    int (*deactivate)(MotorDevice *);        /* 安全停止確認後、非RT */
} MotorOps;
```

上記はAPI設計の例であり、型の定義は別途実装する。`cycle_receive/read_state/write_command/cycle_send` はRT経路で有界・非ブロッキング。モード変更・状態遷移・停止は複数周期にわたる状態機械とし、関数の戻り値だけで完了とみなさない。CoE SDO、CANopen SDO、デバイス探索などの非周期処理は試験中のRTループでブロックさせない。

### 5.2 能力情報（capabilities）

- `position_control`, `velocity_control`, `torque_control`
- `position_feedback`, `velocity_feedback`, `torque_feedback`, `current_feedback`, `voltage_feedback`, `temperature_feedback`
- `drive_fault_feedback`, `controlled_stop`, `disable_confirm`, `communication_watchdog`
- `dc_sync`, `bus_diagnostics`, `cycle_period_configurable`
- 支持周期範囲、フィードバック分解能、単位変換の出典、取得方法（measured/reported/estimated/derived）

試験前に必要な能力と設定を確認し、非対応の場合は `UNSUPPORTED` と理由を返す。トルク指令非対応機器を速度指令で代替しない。フィードバックがない項目をゼロで埋めない。

### 5.3 共通単位

| 量 | 単位 |
|---|---|
| 位置（アンラップした軸位置） | rad |
| 速度 | rad/s |
| 加速度 | rad/s² |
| トルク | N·m |
| 慣性 | kg·m² |
| 電流・電圧 | A・V |
| 温度 | °C |
| 時刻・周期 | ns（内部）、表示は適宜ms/us |

- raw PDO/CAN値、ビット幅、符号、換算係数、エンコーダカウント/回転、ギヤ比、正方向を記録する。
- C/Python双方でSI単位への二重変換をしない。機種アダプタが変換を担当する。
- 実速度が内蔵エンコーダ位置の微分から算出される場合は、そのこととフィルタを記録する。ドライブ報告速度とは区別する。

### 5.4 共通サンプル（論理スキーマ v1）

| フィールド | 型 | 意味 |
|---|---|---|
| seq, cycle_index | u64 | 単調増加番号、欠落検出 |
| scheduled_ns, wake_ns, rx_ns, tx_ns | u64 | 同一ホストの単調時計。測定時点を定義し未取得はvalidで区別 |
| position_cmd_rad, position_fb_rad | f64 | 指令・フィードバック |
| velocity_cmd_rad_s, velocity_fb_rad_s | f64 | 同上 |
| torque_cmd_nm, torque_fb_nm | f64 | 対応時のみ。ドライブ推定値は実測トルクと呼ばない |
| current_a, voltage_v, temperature_c | f64 | 対応時のみ |
| drive_status_raw, error_code_raw | u32 | 機種固有値 |
| logical_state, mode, fault_flags | u32 | 共通状態 |
| validity_mask | u64 | 各フィールドの有効性 |
| cycle_jitter_ns | i64 | 実起床時刻 − 予定時刻 |
| sample_flags | u32 | stale、overrun、gap、停止中など |

- 指令の生成時刻、実際の送信周期、対応するフィードバック受信周期の関係をメタデータに記録する。PDOの受信時刻をセンサ内部の計測時刻とはみなさない。
- 非対応の浮動小数値はバイナリでNaN、JSONでnull、CSVで空欄。有効性と鮮度フラグも保持する。
- DC差分、WKC、AL状態等は `ethercat.*` 拡張記録。CANエラー等は `can.*` 拡張記録。
- Cの構造体をそのまま送信しない。型、順序、幅、エンディアンを明示し、C/Python共通のgolden vectorで確認する。

## 6. IPC v1

### 6.1 トランスポート

- 同一ホストのUnix domain socket。制御用とライブ波形用を分離する。ソケットはユーザー所有のディレクトリ（0700）に作成し、許可されたユーザーのみ接続可能にする。
- 制御: 4バイトbig-endian長さ + UTF-8 JSON。最大メッセージ64 KiBを初期値とし、長さ・型・数値・列挙値・範囲を検証。
- 波形: バージョン付きバイナリフレーム。固定幅整数・IEEE754 f64をlittle-endianで明示的に符号化。ヘッダにmagic/version/type/payload_len/sequenceを持つ。実装時に完全なバイト配置を `protocol/` に定義する。
- 接続時にプロトコル互換性を確認する。未知のmajor versionは拒否する。未知の拡張は規則に従い無視または拒否し、曖昧に処理しない。
- request_id、run_id、session_idで対応づける。再送された開始要求は二重起動しない。切断・再接続で自動再開しない。
- Web UIの遅延でライブ波形が欠落してもRTループを止めない。ライブ欠落と生データ欠落を別カウンタで管理する。

### 6.2 コマンド一覧

| コマンド | 概要 |
|---|---|
| HELLO | プロトコル版・役割・セッション確認 |
| GET_CAPABILITIES | バックエンド・機種・能力取得 |
| GET_STATE | 状態・故障・設定ハッシュ・現在run取得 |
| CONFIGURE | 停止中のみデバイス/周期/治具/限界値設定 |
| PREPARE_RUN | 試験条件を検証、波形生成とログ領域準備、run_id発行 |
| CONFIRM_SETUP | 作業者確認。特定run/治具設定に紐付け、変更時に失効 |
| ARM | 実機は明示許可・安全条件成立時のみ。励磁前確認 |
| START_RUN | 許可済みrunを開始 |
| STOP_RUN | 制御された停止を要求 |
| ABORT_RUN | 異常停止要求。停止方式は機種・リスクに依存 |
| HEARTBEAT | 制御所有者の生存確認 |
| RESET_FAULT | 原因解除確認後のみ。再始動を伴わない |
| GET_RUN_RESULT | 完了状態、ログパス、品質指標 |
| DISARM | 安全な停止・無励磁への遷移を要求 |
| SHUTDOWN | 安全停止後に終了 |

応答は `request_id`, `ok`, `code`, `message`, `data` を持つ。非同期イベントは `STATE_CHANGED`, `RUN_PROGRESS`, `FAULT`, `RUN_FINISHED`, `DATA_GAP`, `SETUP_REQUIRED` 等を定義する。IPC受領と実機処理の完了を区別する。

```json
{"version":1,"request_id":"r-001","command":"PREPARE_RUN","payload":{"test_id":"T014","mode":"velocity","signal":{"kind":"step","target":5.0,"duration_s":3.0},"fixture_id":"fixture-001"}}
```

これはシミュレータ向けの例であり、実機許容値ではない。

## 7. 状態機械・安全要件

```text
OFFLINE -> CONNECTED -> DISARMED -> CONFIGURED -> PREPARED
    -> SETUP_CONFIRMED -> ARMED -> RUNNING -> STOPPING -> DISARMED
                         any active state -> FAULT / STOP_UNCONFIRMED
```

実装上は接続状態、論理運転状態、ドライブの実状態、試験結果状態を別フィールドで管理する。`DISARMED` は確認済み無励磁相当の状態を意味し、確認不能なら `STOP_UNCONFIRMED` として扱う。ソフトウェアの状態は物理的な安全隔離の証明ではない。

### 7.1 安全上の必須条件

- 実機運転は既定で拒否。デバイス・治具・試験の上限値がすべて確定済みであり、作業者が明示許可した場合のみARM/STARTを許可する。
- 位置、速度、加速度、必要に応じジャーク、追従誤差、試験時間、温度（取得できる場合）、通信品質を監視。指令生成前の事前検証と周期ごとの監視を両方実施する。
- 速度/位置上限は生のステップ指令を許容するかどうかも含む。制限処理が信号を変形した場合は元指令・適用指令を記録し、解析の有効性を判定する。
- ドライブ異常、通信断、フィードバックの陳腐化、周期超過、ログの重大な欠落、制御クライアント切断/heartbeatタイムアウト時には試験を中断し、検証済み停止方式へ移行する。
- 通信断中に停止コマンドが届くとは仮定しない。ドライブ側ウォッチドッグと独立したハードウェア停止・電源遮断/STO等（機器が対応する場合）を別途整備・検証する。
- 通常停止は承認済み減速プロファイルを使用。急停止や無励磁は重力でアームが落下する可能性がある。停止方式の選定は機種・治具・リスクに基づく。確認不能なら安全停止済みと表示しない。
- おもり交換は停止、物理的電源隔離、残留運動/重力落下防止を確認してから行う。Web UIのチェックボックスは安全インターロックの代わりではない。
- 固定されたベース、適切な回転体用ハブ・締結、回転部の保護カバーを前提とする。許容回転数・ラジアル/アキシアル荷重・治具強度を別途確認する。
- 限界試験（T007/T008/T020–T022等）、無通電試験T031、異常停止試験T036は初期版実機で無効。個別のリスク評価と承認後にのみ有効化する。通常の自動全試験から除外。
- Python/Cの終了、SIGINT/SIGTERM、異常終了、通信切断、再接続、電源復帰をテストする。シグナルハンドラ内は非同期シグナル安全な処理に限る。SIGKILL時の停止はソフトウェアでは保証できない。
- 自動故障解除・自動再励磁・自動再始動は禁止。物理非常停止はWeb UIボタンとは独立して設計する。

### 7.2 制限設定例（実機初期値は未設定）

```yaml
backend: ethercat_igh
real_hardware_allowed: false
limits:
  position_min_rad: null
  position_max_rad: null
  velocity_max_rad_s: null
  acceleration_max_rad_s2: null
  following_error_max_rad: null
  run_duration_max_s: null
  feedback_timeout_ms: null
  stop_timeout_ms: null
  heartbeat_timeout_ms: null
  consecutive_cycle_miss_max: null
fixture_verified: false
stop_behavior_verified: false
communication_watchdog_verified: false
```

null、未検証、NaN、矛盾する上下限は実機では拒否する。シミュレータの限界値と実機設定は別ファイルにする。

## 8. Cリアルタイムエンジン

- `CLOCK_MONOTONIC` 等の単調時計を用い、絶対時刻による周期スケジューリングと遅延計測を行う。使用時計とDC同期の関連を文書化する。
- RT優先度、CPU affinity、mlockall等は設定可能。成功・失敗を記録し、要求されたRT条件が成立しない場合の実機運転ポリシーを明示する。
- 周期例: 起床・予定との差記録 → EtherCAT受信/domain処理 → フィードバック読出し・状態評価 → 安全判定 → 信号生成 → 指令書込 → DC関連処理（必要時） → domain queue/send → サンプル発行。
- IgHの正確な呼出順、DC周期、同期方式、WKC条件は既存動作確認済みコード・API仕様で確認する。マスター設定はactivate前に完了する。
- RTで使用するメモリ、軌道配列、リングバッファを事前確保する。RTと非RTの間はSPSC等の有界キューを使い、メモリ順序・オーバーフロー動作をテストする。
- サンプル収集周期と制御周期は初期版で同じ。Web UI用ダウンサンプリングは非RT側。
- 信号生成器: hold, step, ramp, sine, chirp（linear/logを明示）, PRBS（seed記録）, triangle, trajectory, stop, monitor。
- 軌道は時間基準・初期値・振幅・オフセット・繰返し・整定待機・終了条件を明示する。最大位置等は実行前にも検査する。加減速制限付きの指令は理想ステップとは区別する。
- シミュレータは同じHALで位置/速度閉ループ応答、遅延、ノイズ、負荷変化、故障、通信断、欠損を再現する。固定seed、仮想時間による高速テストと実時間モードを提供する。シミュレータ値は実機の性能値ではない。

## 9. 36試験のカタログ

凡例: P=位置制御/位置FB、V=速度制御/速度FB（または明示された派生速度）、F=治具と荷重情報、B=通信診断、D=DC同期、S=承認済み停止機能。すべての実機試験に共通安全要件が適用される。表の「制限」は個別承認を必要とし、自動通常スイートに含めない。

### 9.1 無負荷（アームなしを基本とし、ハブ等の残存部品を記録）

| ID | 試験 | 信号/手順 | 指標・出力 | 条件 |
|---|---|---|---|---|
| T001 | 静止 | hold | 位置平均、SD、peak-to-peak | P |
| T002 | 微小角度 | 微小step列 | 内蔵FB上の最小検出動作、不感帯の概略 | P |
| T003 | 位置決め | trajectory | 指令との差、整定偏差 | P |
| T004 | 繰返し位置決め | trajectory反復 | 同方向/反対方向の繰返し偏差 | P |
| T005 | 位置ステップ | step | 遅延、立上り、整定、オーバーシュート | P |
| T006 | 速度ステップ | step | 遅延、立上り、整定、定常偏差 | V |
| T007 | 速度範囲 | ramp/段階速度 | 承認範囲内の追従可能速度 | V・制限 |
| T008 | 加減速 | ramp/trajectory | 承認範囲内の追従可能加減速度 | PまたはV・制限 |
| T009 | 正逆転 | triangle/step | 反転時間、ゼロ交差、誤差 | V |
| T010 | 停止応答 | stop | 停止時間、停止距離/角度 | S・PまたはV |
| T011 | 周波数応答 | stepped sine | ゲイン、位相、FRF | PまたはV |
| T012 | チャープ | chirp | FRF、帯域、ピーク候補 | PまたはV |

### 9.2 慣性負荷（左右対称のおもり）

| ID | 試験 | 信号/手順 | 指標・出力 | 条件 |
|---|---|---|---|---|
| T013 | 負荷別位置応答 | step × load | 整定、偏差、オーバーシュート | P+F |
| T014 | 負荷別速度応答 | step × load | 遅延、立上り、定常偏差 | V+F |
| T015 | 負荷別加速度 | ramp × load | 慣性–追従加速度 | V+F |
| T016 | 負荷別減速度 | ramp × load | 慣性–追従減速度 | V+F |
| T017 | 負荷別反転 | triangle × load | 反転時間、誤差 | V+F |
| T018 | 負荷別周波数応答 | stepped sine × load | FRF、帯域、位相 | PまたはV+F |
| T019 | 正弦波追従 | sine × load | 振幅比、位相、RMS誤差 | PまたはV+F |
| T020 | 共振候補探索 | 低振幅sine/chirp | FRFピーク・異常応答候補 | PまたはV+F・制限 |
| T021 | 慣性負荷範囲 | 段階load、既定軌道 | 指定速度・精度内での最大検証済み慣性 | PまたはV+F・制限 |
| T022 | 追従動作範囲 | 速度/加速度掃引 | 検証済み動作範囲 | PまたはV+F・制限 |
| T023 | 連続往復 | triangle/trajectory | 時間変化、異常、温度（対応時） | PまたはV+F |
| T024 | 慣性トルク算出 | T013–T023の有効データ再解析 | J_ext × α、推定不確かさ | F・解析専用 |

### 9.3 重力負荷（片側のおもり、水平軸）

| ID | 試験 | 信号/手順 | 指標・出力 | 条件 |
|---|---|---|---|---|
| T025 | 角度別保持 | hold × angle | 重力トルク–位置偏差 | P+F |
| T026 | 実効位置剛性 | 同一指令で異なる既知負荷の静止比較 | Δτ/Δθ、推定限界 | P+F |
| T027 | 低速正逆転 | 低速trajectory | 方向差、ヒステリシスの概略 | PまたはV+F |
| T028 | 振り上げ | trajectory（重力逆方向） | 速度/位置追従誤差 | P+F |
| T029 | 振り下ろし | trajectory（重力方向） | 速度/位置追従誤差 | P+F |
| T030 | 負荷保持 | hold × load | 既知重力トルクでの保持・ドリフト | P+F |
| T031 | 無通電バックドライブ | 外部の安全拘束と計測手段による試験 | 起動条件・角度変化の概略 | 制限・初期実機非対応 |

T031は駆動電源遮断でPDOが読めなくなる可能性がある。独立計測なしに実装可能とはみなさない。T025–T030は重力と慣性が同時に作用することに注意する。

### 9.4 通信・制御

| ID | 試験 | 信号/手順 | 指標・出力 | 条件 |
|---|---|---|---|---|
| T032 | 周期変更 | 安全停止→再設定→同一軌道 | 周期別応答、欠落 | 周期変更能力+B |
| T033 | DC同期 | monitor | DC同期偏差の分布 | D・EtherCAT拡張 |
| T034 | ジッタ | monitor | 起床偏差、周期偏差、P99/P99.9 | B |
| T035 | 長時間通信 | monitor/低負荷軌道 | WKC異常、欠落、エラー率 | B |
| T036 | 異常停止 | シミュレータ故障注入を標準 | 検出・停止要求・停止確認の時刻 | S・実機制限 |

- T007/T008/T020–T022は破壊・脱調を目的としない。事前承認した範囲内での成功境界を求め、真の最大性能と称さない。
- T024など同じ波形を使う試験は参照元run_idを記録し、独立試行数として二重集計しない。
- 1試験の複数条件×複数回を別runとして記録する。

## 10. YAML試験定義とRunner

```yaml
schema_version: 1
id: T014
name_ja: 慣性負荷付き速度ステップ応答
required_capabilities: [velocity_control, velocity_feedback]
fixture_kind: symmetric_weights
operator_confirmation: true
risk_class: normal
mode: velocity
signal:
  kind: step
  initial: 0.0
  target: 5.0
  pre_hold_s: 1.0
  duration_s: 3.0
  post_hold_s: 1.0
repeat: 10
sample_period_us: 1000
analysis: [delay, rise_time, settling_time, overshoot, steady_state_error]
```

これはシミュレータで使う例であり、実機への数値転用は禁止。YAMLは設定データのみとし、任意Python/Cコードやシェル実行を許さない。

Runnerの責務:
1. 定義を検証し、能力情報、治具、実機制限を確認。
2. 対象軸・個体ID・試験条件・繰返し回数を展開し、実行前に作業計画を表示。
3. 荷重交換の回数が少なくなるよう同一治具条件をまとめる。試験順序は記録し、統計評価では順序による温度バイアスを管理する。
4. 交換が必要なら停止確認後に手順を表示し、物理的な安全措置と作業者確認を求める。
5. ブラウザの準備画面からPREPARE→CONFIRM→明示的な計測開始操作→ARM→START→計測中→停止確認→DISARM→ログ確定→解析→結果表示の順で実行。次の試験へ進む操作は準備画面への遷移のみで、ARM/STARTを実行しない。
6. 異常時は後続試験を停止する。再開は停止・原因解除・再確認後に新しいrunとして行う。中断済みデータを上書きしない。
7. 実行不能な試験は理由付きSKIPPED。成功判定基準がない試験はPASSとせずMEASURED/VALID等で記録する。

## 11. 治具・重力・慣性のモデル

- 治具ID、アームの質量・重心・慣性、ハブとボルト等の質量、各おもりの実測質量・重心位置・取付半径、角度原点、測定誤差、取付日を記録する。
- 外部慣性: J_ext = J_arm + J_hub + Σ(J_weight_cm + m r²) + J_fasteners。対称点質量近似では追加慣性 ΔJ ≈ 2mr²。近似であることを明記する。
- 慣性負荷トルク: τ_inertia = J_ext α。モーター内部のローター慣性、摩擦、電磁トルクは含まない。
- 重力負荷: アーム水平をθ=0、反時計回り正と定義し、右側質量mの軸まわり重力トルクは τ_gravity = −mgr cos θ。反対側は符号が反転する。釣合い誤差・治具自体の偏心を含める。
- 静止時の重力トルクは既知外部負荷として使用可能。動作時は慣性負荷と重力負荷の双方を考慮する。
- 実効位置剛性は同じ指令角度で異なる既知静的負荷を加えた場合の変位差から推定する。分解能未満の変位では値を確定せず下限・算出不能等を返す。
- 倒立振子用途の参考換算: 直接駆動のプーリー半径rに対し m_eq=J_ext/r²。GT2 20歯・2mmピッチなら有効ピッチ半径40mm/(2π)。ただしベルト弾性、摩擦、台車質量等は別途評価する。

### 11.1 組立予定治具の初期プロファイル（設計値・未検証）

以下は購入・加工を検討してきた構成であり、完成品の採寸値・発注確定情報ではない。設計値と実測値を別フィールドで保存する。実機登録画面で編集可能とし、未確認の値で運転許可しない。

| 部品 | 参考CAD / 型式 | 登録・確認事項 |
|---|---|---|
| ベース小 | `Base_150x150x6_M4_45holes.step` | 実寸、材質、固定方法、重心・安定性 |
| ベース大 | `Base_200x150x6_M4_59holes.step` | 同上。実際に採用した方のみ選択 |
| アーム | `SHF8_Arm_120x40x6_R10_M5_M4_Tap.step` | 実重量、慣性、重心、ねじ加工、回転包絡、アームの強度 |
| ハブ | SHF8（8 mm軸、参考32 mm穴ピッチ） | 実寸、締結・滑り、軸かみ合い、動的荷重への適合 |
| おもり | `FNCL-V4.5-D20-L20` | 個体ID、実重量、外径・内径・長さ、重心 |
| ボルト | M4×25候補（カラー20 mm用） | 実際の有効ねじ長・座金・ねじ掛かり・突出・締結力・緩み対策 |

- 軸方向は水平を基本とする。無負荷（回転アームなし）、アームのみ、対称荷重、片側荷重を異なるfixture configurationとして記録する。
- 半径30/40/50 mmの穴位置をブラウザ準備図に表示。左・右の装着個体ID、質量、半径、ボルト等の質量を選択し、重力トルクと外部慣性の推定値を表示する。
- φ20 mmのおもりを隣接する10 mmピッチの穴に同時装着する計画は既定で拒否する。SHF8、ボルト頭、カバー、ベースとの干渉と軸受荷重も確認する。CAD寸法やソフトチェックだけで強度や安全性を保証しない。
- FNCLの円筒中心軸が回転軸に平行な場合、中心まわり慣性は J_cm = m(R_outer² + R_inner²)/2 とし、平行軸の定理で加算する。形状・材質・実重量に基づく推定値と明示する。
- 参考計算：46.8 g/個を左右対称に半径30/40/50 mmへ装着すると、質点近似の追加慣性はそれぞれ 8.424e-5 / 1.4976e-4 / 2.34e-4 kg·m²。片側のみ水平での重力トルクの大きさは約0.0138 / 0.0184 / 0.0230 N·m。アーム・ハブ・締結具・円筒自身の慣性は別途加算する。いずれも実測値や安全な負荷条件ではない。
- アルミアームのタップおよびSHF8の動的適合は未検証。回転ハブとして適合性が確認できなければ定格が確認できる別のハブを使用する。高速回転・限界試験を初回の試験対象にしない。
- 治具の変更・再取付・ねじ締結の変更・負荷の入れ替えは新しい構成IDまたはリビジョンとして保存し、前回の作業者確認を無効にする。CSV/JSON/manifestには構成IDと当時の設定スナップショットを保存する。

## 12. 解析・システム同定

### 12.1 時系列品質

- 生波形は変更しない。欠損・重複・時間逆転・stale・異常フラグを検出し、品質をレポートに反映。
- 解析時の再サンプリング、フィルタ、微分法、窓関数、外れ値処理、対象区間、ソフトウェア版を保存する。無断補間しない。
- コマンドの予定波形でなく、実際に適用された波形を同定入力に使う。通信・処理の遅延を含む閉ループモデルであることを明記する。

### 12.2 基本指標

| 指標 | 初期定義 |
|---|---|
| 応答遅延 | 指令変化時点から、設定されたノイズ閾値を継続して超えるまで。閾値/継続時間を記録 |
| 立上り時間 | 基線から最終変化量の10%→90%。負方向は符号を正規化 |
| 整定時間 | 最終指令または定常応答の指定帯域内に規定時間連続して留まるまで。基準を明示 |
| オーバーシュート | 目標変化量を基準に最大超過量を百分率で算出 |
| 定常偏差 | 指定終端区間での指令−実測の平均 |
| 追従誤差 | RMS、MAE、最大絶対誤差、必要に応じ分位点 |
| 速度/加速度 | FBまたは指定微分法。フィルタ・遅延・分解能を記録 |
| ジッタ | 予定時刻からの起床偏差、隣接周期間隔の偏差を別集計 |
| 通信品質 | 該当周期数を分母とした異常率、件数、連続欠損長 |

整定未達、サンプル数不足、変化量ゼロ等ではnullと理由を返す。1msサンプリングからサブms精度が保証されるとは表示しない。

### 12.3 周波数応答

- stepped sineでは過渡区間を除外し、入力・出力の振幅/位相を同じ周波数で推定する。
- chirp/PRBSは適切なスペクトル推定（H1等）、コヒーレンスや励振エネルギーを品質指標として記録する。
- FRFはHz、ゲインdB、位相deg（アンラップ規則を明記）。低コヒーレンス、飽和、非定常、エイリアシングが疑われる点は無効または警告。
- 帯域は低周波ゲイン基準の−3 dB等、定義を明記。交差が見つからない場合は測定範囲内で未確定とする。
- 共振は閉ループFRF上のピーク候補であり、機械共振の確定とは区別する。

### 12.4 同定モデル

初期版で次の候補を実装する（対象信号に適したモデルを選択）。
- 一次遅れ＋むだ時間、二次遅れ＋むだ時間。
- 離散ARXモデル（サンプル周期と入力遅延を保存）。
- 必要に応じ状態空間モデルを将来追加。

学習と検証は別runを用いる。同じ波形の隣接点を無作為分割するだけで独立検証としない。RMSE、MAE、fit%、残差、モデル安定性、適用条件（機種・制御モード・負荷・振幅・温度・周期）を出力する。モデルの適合率の定義を記録し、低品質モデルや未観測領域への外挿を警告する。CSPとCSVは別モデルを基本とする。

モデルJSONにはモデル形式、係数、次数、遅延、単位、サンプル時間、使用run、検証run、評価指標、解析版、妥当範囲を保存する。内部トルク定数・摩擦・慣性が一意に得られたと主張しない。

## 13. ブラウザ手順式UI / Web API / CLI（必須要件）

### 13.1 操作方針

主操作画面はブラウザであり、PySide6等のデスクトップWeb UIは作らない。CM4上でCエンジンとPython Webサーバーを動かし、同じPCまたは許可されたLAN上のPCからブラウザで操作する。試験者が試験順やコマンドを覚えなくても、各画面の指示だけで進める。生波形、解析、試験状態はサーバーを正とし、ブラウザの状態のみで試験を進めない。

```mermaid
flowchart TD
  A[準備: 作業指示とチェック] --> B[計測開始: 明示操作]
  B --> C[計測中: ライブグラフ追記]
  C --> D[計測完了: 停止確認とログ確定]
  D --> E[計測結果: 指標と確定グラフ]
  E --> F[次の計測へ]
  F --> A
  E --> G[全試験完了: 総合結果]
  C --> H[中断・異常: 停止確認と原因表示]
  H --> I[再試験準備: 新run]
  I --> A
```

「次の計測へ」は次の準備画面に進むだけ。自動励磁や自動開始を行わない。同一治具条件でも各試験開始は明示操作を要求する。全36試験の選択・順序・スキップ理由を表示する。通常スイートは制限試験を含めない。

### 13.2 画面と遷移要件

| 画面 | 表示・操作 | 遷移条件 |
|---|---|---|
| セッション設定 | デバイス、個体ID、試験スイート、回数、周期、治具、能力チェック | 計画を確定し準備へ |
| 準備 | 試験名/目的、番号（例14/36）、取付図、左右のおもり・半径、前回との変更、必要チェック、試験条件、推定所要時間 | 停止/無励磁状態、必要な物理安全措置・確認、能力/設定の検証が成立 |
| 計測開始 | 確認済み条件を要約、開始ボタン、実機/模擬表示 | 操作権保有者の明示開始。ARM完了後START。重複開始禁止 |
| 計測中 | 指令/実測の時系列を追記、誤差、現在値、経過時間、試験内回数、全体進捗、通信・停止状態、停止ボタン | Cからの終了/中断イベント。タイマー満了だけで成功としない |
| 計測完了・解析中 | 収集完了と停止確認を区別、ログ・CSVバックアップ確定、JSON結果保存、解析進捗 | Cの停止確認、記録と結果JSON確定、解析終了または明示的な解析失敗。保存失敗は別途表示 |
| 計測結果 | 実測全波形、解析グラフ、数値指標、品質、実施条件、CSV/JSON/HTMLの保存状態とダウンロード、再試験・次の計測ボタン | 停止確認済みのときのみ次の準備へ。欠測・無効・解析失敗を明示 |
| 中断・異常 | 理由、停止要求/停止未確認/停止確認、部分データ、復旧手順 | 原因解消と再確認後に新runの準備へ。自動再始動禁止 |
| 全試験完了 | 測定済み/無効/中断/非対応一覧、比較グラフ、総合レポート | 保存済みセッションを閲覧・出力 |

### 13.3 画面設計（日本語初期表示）

```text
ArtifactNoise MotorLab   [SIMULATOR / REAL HARDWARE]   接続・停止状態
個体ID: TLC57-E-001     試験: 14/36    繰返し: 2/10
準備 ── 開始 ── 計測中 ── 完了 ── 結果 ── 次へ
----------------------------------------------------------------
試験: 慣性負荷付き速度ステップ応答 (T014)
[現在の工程に応じた指示 / ライブ波形 / 結果グラフ]
左/右のおもり、半径、取付図、前回からの変更点（準備時）
指令・実速度、追従誤差、経過時間、欠落（計測中）
立上り時間、遅延、整定、オーバーシュート、品質（結果時）
----------------------------------------------------------------
[確認項目]   [計測開始]   [停止要求]   [再試験]   [次の計測へ]
```

画面の工程に応じて表示するボタンを切り替え、無効操作はサーバーでも拒否する。停止要求は計測中いつでも見える位置に置く。日本語ラベル、SI単位、現在run ID、実機/模擬、データの鮮度を常時明示する。色のみで異常を表現しない。計測中は設定変更を禁止。セットアップ図は治具定義に基づき生成する（実際の取付・重心・強度を画像だけで保証しない）。PCブラウザを優先し、タブレットでの確認も可能にする。

### 13.4 ライブ波形と結果グラフ

- C側は設定周期（初期1 kHz）で生データを保存する。Pythonは非RT経路からライブ波形を受け取り、20～50 Hz程度でバッチ配信。ブラウザは受信点を既存グラフに追加し、毎回全グラフを再生成しない。
- X軸はrun開始からの単調時刻、Y軸は物理単位。指令とフィードバックを色・凡例・線種で区別。位置、速度、追従誤差、ジッタ、その他有効センサを試験別に選択。
- ライブ表示は有界のウィンドウ/リングバッファとし、長時間運転でメモリが増え続けない。間引きはピークを保つmin/max等を使用し、欠測は線を切る。表示のみの欠落は警告し、原データ欠落とは区別。
- WebSocketにrun_id、seq範囲、時刻、単位、validity、品質を付ける。別runの点や重複seqを混ぜない。再接続後は状態スナップショットと取得可能なライブ範囲を読み直す。欠けたライブデータを作らない。
- 結果画面はライブ画面のキャッシュではなく、確定した生データから解析する。拡大・縮小・カーソル・全時間範囲、必要に応じサーバー側の解像度別データ取得を備える。解析グラフ（Bode、負荷比較、モデル重ね描き等）を試験に応じ追加する。
- 解析失敗は計測失敗と区別し、原データから再解析可能にする。異常終了したrunも部分波形として閲覧可能だが正常結果としない。

### 13.5 Web API（v1の提案契約）

| 方法 | パス | 役割 |
|---|---|---|
| GET | /api/v1/state | エンジン/Runner状態、制御権、現在run |
| GET | /api/v1/devices | 利用可能なデバイスと能力 |
| GET | /api/v1/tests | 36試験と対応可否・理由 |
| POST | /api/v1/sessions | 試験計画作成、操作権取得 |
| GET | /api/v1/sessions/{id} | 計画、進捗、現在工程、結果 |
| POST | /api/v1/sessions/{id}/prepare | 次のrun準備、条件ハッシュ発行 |
| POST | /api/v1/sessions/{id}/confirm | 作業確認（run/条件ハッシュに紐付く） |
| POST | /api/v1/sessions/{id}/start | 明示開始、確認済み条件検証 |
| POST | /api/v1/sessions/{id}/stop | 停止要求、完了状態は別途通知 |
| POST | /api/v1/sessions/{id}/next | 次の準備へ。実機動作を開始しない |
| POST | /api/v1/sessions/{id}/retry | 新runで再試験準備 |
| GET | /api/v1/runs/{id} | 保存済み結果・指標・品質 |
| GET | /api/v1/runs/{id}/series | 結果波形（範囲/解像度指定） |
| GET | /api/v1/runs/{id}/export | 許可された形式で出力 |
| GET | /api/v1/runs/{id}/samples.csv | 自動保存済みの全波形CSVを取得 |
| GET | /api/v1/runs/{id}/result.json | 自動保存済みの機械可読結果JSONを取得 |
| GET | /api/v1/sessions/{id}/summary.json | セッション全runの結果概要を取得 |
| WS | /ws/v1/sessions/{id} | 状態遷移、進捗、警告、波形バッチ、操作権heartbeat |

- REST変更操作は認証された操作権とrequest_idを必須にし、現在のrun_id/状態/設定ハッシュを検証。重複・古い要求・別セッションは拒否または同じ応答を返す。HTTP成功は停止や運転完了を意味しない。
- 状態機械はPythonサーバー側の永続セッションとC側の運転状態を分離。起動/復旧時にCへ問い合わせて突合し、不明状態を成功・停止済みとしない。ブラウザのリロードで試験を開始しない。
- 制御操作は1クライアントのみ。タブを閉じる・切断・heartbeat失効時は制御権を失い、運転中はCの検証済み停止ポリシーを発動する。Pythonのheartbeatがブラウザ切断後も無条件に継続しない。閲覧接続は操作権を得ない。復旧しても自動再開禁止。
- FastAPIは既定で127.0.0.1にbind。LAN公開時は認証、HTTPS/WSS、Origin/CSRF対策、権限管理を必須とし、インターネット公開を前提にしない。APIから任意シェル、任意ファイルアクセス、任意PDO書込を許さない。静的JSとライブラリはローカル配信し、インターネットなしで使用可能。
- WebサーバーのイベントループにブロッキングIPC・解析を入れない。ワーカー/非同期処理、有界キューを使用する。Cの停止監視はWebサーバーから独立させる。

### 13.6 CLI例（目標インターフェース）

```bash
motor_engine --backend simulator --config definitions/devices/simulator.yaml
python -m motorlab serve --host 127.0.0.1 --port 8000
# Browser: http://127.0.0.1:8000/
python -m motorlab list-tests
python -m motorlab run --test T006 --device SIM-001 --repeat 3
python -m motorlab run-suite --suite basic --device SIM-001
python -m motorlab analyze --run-id RUN_ID
python -m motorlab report --motor-id SIM-001
python -m motorlab compare --motor-ids SIM-001 SIM-002
```

CLIはWebと同じRunner/解析を再利用する。実機では別途承認済み設定と明示操作が必要。CLIにも同じ操作権・安全制約を適用し、無確認で全試験を実機実行する `--force` 等は作らない。

## 14. データ保存と試験成績書（必須の外部データ契約）

### 14.1 保存ファイルと責務

```text
results/<motor_id>/<run_id>/
  manifest.json         # schema_version、試験、個体、条件、版、状態、ファイル整合性
  device_snapshot.json
  fixture_snapshot.json
  test_snapshot.yaml
  samples.bin           # C側の一次記録、スキーマ・チェックサム
  bus_diagnostics.bin   # 取得可能な場合
  bus_diagnostics.csv   # 診断を取得した場合の自動バックアップ
  events.jsonl          # 状態遷移、警告、確認、停止
  samples.csv           # 必須: 全取得サンプルを自動バックアップ
  result.json           # 必須: 外部連携用の試験結果、品質、条件、指標
  model.json            # 同定した場合のモデル係数（result.jsonから参照）
  series/               # FRF・モデル比較など解析曲線の機械可読CSV
  plots/                # 人間向けグラフ画像
  report.html           # 人間向け成績書
results/sessions/<session_id>/summary.json  # 全runの集約結果
protocol/schemas/
  result-v1.schema.json
  session-summary-v1.schema.json
  model-v1.schema.json
  samples-v1.md         # CSV列、型、単位、フラグ、時刻の契約
```

- `samples.bin` は一次記録、`samples.csv` は全サンプルの可搬バックアップ、`result.json` は他プログラムが利用する正規の解析結果。従来案の `metrics.json` は必須とせず、既存実装があれば互換用として生成してよいが、正規結果と矛盾させない。
- CSV/JSONを全runで自動生成する。ユーザーのダウンロード操作やブラウザの接続を要求しない。SQLiteは索引に限定し、ファイルだけで独立して読取・再解析できること。
- 一意のrun_id、UTC日時、単調時計基準、試験定義・設定・Git commit/ビルドID、OS、カーネル、ドライバ、FW、周期、実測ジッタ、温度（測定法）、電源条件、作業者、再取付ID、治具IDを記録。取得不能値はnull。
- 生データはC側の非RT記録処理で保存し、Python Web UIの接続速度に依存させない。CSVは一次記録からストリーミング変換し、全データをRAMに展開しない。CSV書込・JSON解析・ディスク同期はRTスレッド外で行う。
- 保存前に十分な空き容量を検証する。1kHz・固定長128 bytes/sampleなら一次記録だけで約461 MB/時（10進）。CSV、診断、解析曲線、別媒体バックアップ分は別途見積もる。実際のスキーマと行長で計算する。

### 14.2 CSVバックアップ契約 v1

- UTF-8（BOMなし）、カンマ区切り、ヘッダーあり、RFC 4180互換の引用規則。小数点はピリオド、ロケール依存の桁区切りなし。数値は整数を丸めず、f64は往復変換に十分な精度で出力する。
- 1行=取得した1周期のサンプル。全取得行をseq順に保存し、グラフ表示用間引き、フィルタ、平滑化、補間を適用しない。無効値・未取得値は空欄、取得した真のゼロは0。欠落seqは捏造して埋めず、品質情報に記録する。
- 基本列は第5.4節の全フィールドに `elapsed_ns`（run開始単調時刻を基準とする整数、基準の選択はmanifestに記録）を追加する。列名・単位・型・フラグビットをバージョン管理する。raw PDO/CANや固有診断は別CSVにも保存し、seq/cycle_indexで結合できるようにする。
- CSVには原データを保存し、計算済みの加速度や平滑波形は必要に応じ別の解析CSVに保存する。例えば `series/frf.csv` は `frequency_hz,gain_db,phase_deg,coherence,valid` を持つ。実際の列契約と単位は結果JSONにも記録する。
- 取得データがゼロ件のrunはヘッダーのみのCSVと理由付きJSONを保存し、計測済みとしない。途中終了は取得済み範囲のCSVを保持し、完了フラグを偽にする。
- 別ディスク/NAS等への追加バックアップ先を設定可能にする（任意）。設定した場合は確定ファイルを別媒体にコピーしてハッシュを検証し、コピー失敗は表示・再試行可能とする。同一ディスクのCSVは形式の冗長化であって媒体障害対策ではない。

### 14.3 結果JSON契約 v1

- UTF-8、標準JSON（RFC 8259）。NaN/Infinityは禁止、未取得・無効はnullと理由を付与する。JSON Schema Draft 2020-12で検証する。実装時にスキーマファイルと有効・無効のテスト例を同梱する。
- 全36試験で共通のエンベロープを使い、指標は安定した英語snake_caseキーで提供する。表示用日本語や単位付き文字列を数値の代わりに使わない。指標ごとに `value`, `unit`, `status`, `reason` を持たせ、測定/報告/推定/計算の由来を記録する。試験別指標の定義はカタログとスキーマに記録する。
- `schema_version` は整数のメジャー版、互換性を壊す変更では増分する。同一版では既存キーの意味・型・単位を変更しない。新規任意キーは読取側が無視できる契約にする。
- `run_id`, `session_id`, `motor_id`, `test_id`, `backend`, `data_origin`, `acquisition_status`, `analysis_status`, `storage_status`, `stop_status`, `conditions`, `quality`, `metrics`, `model`, `files`, `provenance` を共通化する。実機/模擬を必ず区別する。計測完了と解析成功、停止確認、保存成功は独立して表現する。
- `model.json` は第12.4節の係数・適用範囲・検証結果を保持。result.jsonのmodelはモデル有無・状態・形式・相対パス・品質を持つ。モデル未同定はnullまたは理由付きの未実施状態。
- `files` には相対パス、列スキーマ版、形式、行数、SHA-256等を記録する。参照はrunディレクトリ内に限定し、絶対パスや実行ホストへの依存を避ける。JSON自体のハッシュはmanifestに保持し、自己参照しない。
- `summary.json` はセッションID、個体ID、試験計画、全runのID/試験ID/条件/各状態/主要指標、result.jsonへの相対参照を保持する。再試験で前runを消さない。未実施・非対応・中断を含め、全体が成功したように扱わない。
- 別のPython/C/C++/MATLAB等からCSV/JSONを標準機能で読み込めること。サンプル読取スクリプト `examples/read_result.py` を同梱する。グラフ描画用画像だけを解析結果にしない。

以下はシミュレータの説明用JSON例であり、実測値・実装済みスキーマではない。ハッシュ等の省略値は実際の保存時に確定させる。

```json
{
  "schema_version": 1,
  "run_id": "run-example-001",
  "session_id": "session-example-001",
  "motor_id": "SIM-001",
  "test_id": "T014",
  "backend": "simulator",
  "data_origin": "simulated",
  "acquisition_status": "completed",
  "analysis_status": "completed",
  "storage_status": "complete",
  "stop_status": "confirmed",
  "conditions": {
    "mode": "CSV",
    "cycle_period_ns": 1000000,
    "target_velocity_rad_s": 5.0,
    "fixture": {"type": "symmetric_weights", "left_mass_kg": 0.02, "right_mass_kg": 0.02, "left_radius_m": 0.05, "right_radius_m": 0.05}
  },
  "quality": {"valid": true, "sample_count": 3000, "missing_count": 0, "warnings": []},
  "metrics": {
    "response_delay_s": {"value": 0.003, "unit": "s", "status": "valid", "reason": null, "origin": "derived"},
    "rise_time_s": {"value": 0.009, "unit": "s", "status": "valid", "reason": null, "origin": "derived"},
    "overshoot_pct": {"value": 4.2, "unit": "%", "status": "valid", "reason": null, "origin": "derived"},
    "shaft_torque_nm": {"value": null, "unit": "N*m", "status": "unsupported", "reason": "No calibrated torque sensor", "origin": null}
  },
  "model": null,
  "files": {"samples": {"path": "samples.csv", "format": "csv", "schema_version": 1, "row_count": 3000, "sha256": null}},
  "provenance": {"analysis_version": "example-only", "engine_build_id": null}
}
```

外部Pythonプログラムによる読み込み例（pandas不要）:

```python
from pathlib import Path
import csv
import json

run = Path("results/SIM-001/run-example-001")
result = json.loads((run / "result.json").read_text(encoding="utf-8"))
if result["schema_version"] != 1:
    raise ValueError("Unsupported result schema")
if result["storage_status"] != "complete" or not result["quality"]["valid"]:
    raise ValueError("Incomplete or invalid measurement")
print(result["metrics"]["rise_time_s"]["value"])
with (run / "samples.csv").open(encoding="utf-8", newline="") as f:
    for row in csv.DictReader(f):
        velocity = row["velocity_fb_rad_s"]
        if velocity != "":
            value_rad_s = float(velocity)
            # 任意の制御・解析・機械学習プログラムに渡す
```

### 14.4 確定・障害復旧・再解析

- 一次記録を確定→CSV生成・行数/seq/数値照合→解析→JSON Schema検証→ファイル原子的確定→manifestを更新する。停止確認と保存確定は独立に確認し、結果画面は両者の状態を表示する。
- 一時ファイル＋flush/fsync＋同一ファイルシステム内のrenameを基本とする。複数ファイルの確定はmanifestの完了状態をコミット境界とする。起動時に途中runを検出し、一次記録からCSVを復旧できる範囲で再生成する。破損や欠測は隠さない。
- リングバッファ溢れ、ディスク不足、書込失敗は安全停止方針・無効化に接続する。CSV/JSON生成失敗時も正常保存と表示しない。保存失敗はデータ破棄せず再試行できること。ディスクに書けない間はJSON保存成功を主張しない。
- 原データは上書きしない。再解析は解析版・設定ハッシュ・元run IDを持つ別リビジョンに保存し、旧結果を残す。正規result.jsonを更新する場合は旧版を退避し、manifestとsummaryを整合させる。
- UIはCSV/JSONの自動保存状態、件数、欠測、解析品質、ダウンロードリンクを表示する。次の試験は停止確認・必須ファイル確定を条件とする。失敗runは別途中断/復旧手順で扱い、次の開始を自動化しない。
- レポートは試験条件、測定方法、個体管理番号、数値、波形、測定不確かさ/制約、未計測項目、モデル検証結果を掲載する。メーカー保証値と自社試験値を明確に区別する。

## 15. 個体差・再現性評価

- 10台を固有IDで管理。初期計画は各条件10回の繰返しを目安とするが、実際の回数は試験時間・発熱を考慮して設定可能にする。
- 同一取付内の繰返し、再取付、別日、冷間/温間を区別。試験順序と温度の影響を記録する。
- 個体別平均・SD・中央値・範囲、個体間差、条件別差を出力する。標準偏差と試験件数を表示し、無効データは理由と件数を示す。
- 必要に応じ分散成分解析やGage R&R相当の計画を追加。単純な10台比較を正式なGage R&Rと称さない。
- 10台の結果から全生産ロットの保証範囲を断定しない。販売用非破壊試験と研究用限界試験はスイートを分ける。

## 16. EtherCATとCANへの実装方針

### EtherCAT（初期対象）
- IgHの既存制御コードをバックエンドに移植する。PDO登録、DC同期、CiA 402制御、状態監視をテストする。
- 参照候補: 0x6040/0x6041、0x6060/0x6061、0x607A/0x6064、0x60FF/0x606C、0x6071/0x6077。これは一般的なCiA 402オブジェクト候補であり、TLC57-Eがすべて実装しているとは仮定しない。機種資料・実測で確認したものだけ利用する。
- 位置指令・速度指令のスケーリング、エンコーダ分解能、起動時位置初期化、Fault reset、停止方式を検証する。
- DC同期ログ、WKC、リンク状態は拡張診断として記録する。

### CAN（後続対象）
- CANopen CiA 402とメーカー独自CANを別アダプタとする。SocketCANはトランスポートであってCANopenプロトコル実装ではない。
- CANopenのNMT、heartbeat、EMCY、PDO、SYNC、SDO、デバイスプロファイル、PDOマッピングを確認する。
- CAN-FD対応は機器・コントローラ・トランシーバ・ネットワークの対応を確認する。
- CANではEtherCATのDC同期を必須にしない。バス速度・負荷・仲裁遅延・応答周期を考慮し、1ms周期が可能とは仮定しない。
- Pythonの試験ロジックに `if backend == ...` を増やさず、capabilities、設定スキーマ、通信固有診断プラグインで分岐させる。
- 将来のCANアダプタに対し、同じHAL契約・IPCテスト・試験定義を再利用する。vcanはプロトコル検証用であり実バスのタイミング性能を保証しない。

## 17. 実装順と受入基準

| Phase | 成果物 | 完了条件 |
|---|---|---|
| P0 | リポジトリ調査、設計文書 | 確認済み/未確認の機種仕様を一覧化、ビルド構成確立 |
| P1 | C HAL・シミュレータ・RT相当ループ・IPC | IgHなしでビルド、同一APIで模擬運転、故障注入可能 |
| P2 | Python CLI・Runner・保存・基本解析 | T001/T005/T006/T009/T011の模擬run、欠落検出、全runの自動CSV・結果JSON保存、外部読取、再解析可能 |
| P3 | ブラウザ手順式UI・REST/WebSocket・グラフ | 準備→開始→ライブ追記→完了→結果→次の準備を模擬実機で連続実行。明示開始、再接続、停止未確認表示、ログとグラフの分離を検証 |
| P4 | 36試験カタログと解析 | 全ID定義、実装/非対応理由を表示、対応試験は模擬スイートで実行、T024再解析 |
| P5 | IgHバックエンド | 既存コード移植、機種マッピング検証、実機無しビルドも維持 |
| P6 | 実機段階確認 | 承認済み安全構成で人間が確認。無負荷低速→既知負荷→承認済み試験の順 |
| P7 | 同定・個体比較・報告 | 独立検証run、モデル出力、10台比較、HTML/CSV/JSON |
| P8 | CANopen/独自CAN | バックエンド差し替え、共通試験とWeb UIを無変更で再利用（固有診断除く） |

### 17.1 自動受入テスト（最低限）

| ID | 受入テスト |
|---|---|
| A01 | IgH未インストール環境でもシミュレータ版のCMakeビルドとCTestが成功 |
| A02 | Python pytestが成功。ブラウザなしCLIで接続・試験・解析が可能 |
| A03 | 36個の試験定義を読み込み、重複ID、不正値、不明signal、未対応能力を検出 |
| A04 | C/PythonのIPC golden vector一致。不正長・不正JSON・未知版・NaN・負値等の不正設定を拒否 |
| A05 | 模擬デバイスで1ms設定の3秒試験を実行し、想定サンプル数（開始/終了の境界仕様に従う）、seq連続性、時刻単調性を検証 |
| A06 | 模擬の既知応答に対し立上り、整定、FRF、モデル係数を設定した数値許容誤差内で再現。許容値と根拠をテストに記載 |
| A07 | 模擬通信断・fault・stale・追従誤差・過速度・heartbeat断で中断し、停止確認までの状態遷移を検証 |
| A08 | Web UI/CLI切断・再接続で自動再開しない。重複START、別セッション書込を拒否 |
| A09 | 遅いライブ表示を注入してもRT側キューはブロックしない。ライブ欠落と生波形欠落を区別 |
| A10 | 生波形の欠損・リング溢れ・書込失敗・容量不足で正常完了扱いしない |
| A11 | 無効なフィードバックはゼロに化けない。CSV/JSON/Web UIで欠測を保持 |
| A12 | 未承認実機設定、null限界値、未確認治具、制限試験を拒否。シミュレータ設定から実機を起動できない |
| A13 | 同一生波形の再解析で、同じ解析版・設定なら同じ結果を許容誤差内で再現 |
| A14 | 模擬2個体の比較・報告生成が動作し、SIMULATEDが明記される |
| A15 | CLI/Web UIの試験コードを変更せず、異なる能力の模擬HALへ切替可能。非対応試験に理由が表示される |
| A16 | Cエンジンの異常終了時にPythonが通信断と停止未確認を表示し、成功としない |
| A17 | ブラウザE2E（Playwright等）で2試験を準備→開始→計測中→完了→結果→次の準備の順に実行。次へだけでは運転しない |
| A18 | ライブグラフの点数・最終時刻が計測中に増加し、別run混入/重複がない。結果グラフは確定ログと一致 |
| A19 | 開始連打、ブラウザ更新、複数タブ、別クライアント、古い条件確認による二重開始・権限なし操作を拒否 |
| A20 | WebSocket切断、タブ閉鎖、Webサーバー停止で制御権失効・停止方針を検証。復旧後に自動再開しない |
| A21 | 低速ブラウザ、ライブ欠落、長時間表示、解析失敗を注入。原データの品質を独立表示し、記録・RTを阻害しない |
| A22 | 非対応試験を理由付きで表示。異常時は次試験への進行を禁止し、再試験は別runとして保存 |
| A23 | ネット接続なしで全UI/グラフを利用可能。既定localhost、未認証の制御操作、無効なOrigin/CSRFを拒否（LAN有効化時） |
| A24 | ブラウザ接続・手動出力なしで全runのsamples.csvとresult.jsonを自動確定。一次記録と全行のseq・時刻・値・無効フラグを照合 |
| A25 | JSON Schemaで正常・中断・非対応・解析失敗の結果を検証。標準Pythonのcsv/jsonのみで別ディレクトリにコピーしたrunを読み込み、指標と単位を取得 |
| A26 | 保存中断・容量不足・破損を注入し、部分データと未完了状態を保持。復旧・再生成で原データを上書きせず、正常runと誤認しない |
| A27 | 複数run・再試験をsummary.jsonに集約し、参照ファイル・ハッシュ・件数・各状態の整合性を確認 |
| A28 | 解析曲線CSVと結果グラフの一致、モデルJSONの外部読取、旧解析リビジョンの保持を検証 |
| A29 | 固定依存でクリーン環境を再構築し、x86_64シミュレータの全テストを実行。ARM64については実機/CI等の確認結果または未検証理由を明記 |
| A30 | 公式ライセンス・推移依存・SBOM・監査結果と依存一覧を照合。未解決事項は記録し、商用配布可否を推測しない |
| A31 | SciPy/python-control等の解析を既知応答・独立検証波形・欠測・単位変換で検証。外部ライブラリ版と解析設定を結果に残す |
| A32 | ネット遮断状態でWeb UIとCSV/JSON出力を確認。外部ライブラリの重い非RT処理・遅いUIがRTサンプル記録へ与える影響を評価し、実機RT性能は別途検証 |

### 17.2 実機受入（人間による検証必須）

- ESI/オブジェクト辞書と既存実機コードによるPDO・単位・制御モード確認。
- 無負荷、固定・保護済み、承認済みの小さい指令で方向、位置、速度、状態遷移を確認。
- 通常停止、通信断時のドライブ動作、独立停止手段、重力負荷時の安全な停止を個別計画で確認。
- 1ms周期の実測分布、欠落、WKC、DC偏差をWeb UI負荷あり/なしで比較。許容値は要件と実測を基に決定する。ホスト上の模擬テストで実機RT性能合格とはしない。
- 既知のおもりの質量・取付半径・アーム慣性・締結・許容速度を確認した後に負荷試験へ進む。

### 17.3 実機組立直後のコミッショニング（必須・通常試験とは別）

ブラウザに「初回試運転」専用ウィザードを実装する。結果は試験データと同様に保存するが、通常の性能評価runと混同しない。実機接続は人間の監督下で行い、Codexの自動テストで実機を起動しない。手順を完了しただけで安全認証済みと扱わない。

| 段階 | 内容 | 次へ進む条件 |
|---|---|---|
| C0 | 実機情報登録、既存Cコード/ESI照合、治具と安全構成確認 | 機種・設定・責任者・未確認事項を記録 |
| C1 | 物理的停止・隔離手段、保護カバー、ベース固定、重力落下防止、回転部クリアランス確認 | 人間が確認し、未確認の場合は運転禁止 |
| C2 | 無励磁でEtherCAT接続、状態とPDOの読み取り、実周期・WKC・DC・ログ確認 | 読取専用診断合格、実機が無励磁であることを確認 |
| C3 | 回転治具なしの承認済み小指令で方向・単位・停止挙動を確認 | 指令とFBの符号・尺度・停止を検証 |
| C4 | アームのみで低エネルギー試験、固定・滑り・干渉・振動・停止挙動を確認 | 回転部の適合が確認済み、個別承認 |
| C5 | 既知の対称おもりで承認範囲内の低エネルギー試験 | 負荷構成・実測質量・安全限界確認済み |
| C6 | 片側おもりの静止保持・低エネルギー試験 | 無励磁時の重力落下対策を別途確認し、個別承認 |
| C7 | 再現性評価、保存・再解析・UI負荷時の周期品質確認 | 結果と未確認事項を保存し、承認された通常試験のみ解放 |

- 「低エネルギー」は固定のrpmや加速度ではなく、機種・治具・固定・保護・停止方法から人間が承認した範囲を指す。未入力時は動かさない。
- 初回の性能試験はT001/T003/T005/T006/T010等から、承認済み小指令で段階的に実施する。負荷試験・チャープ・長時間試験・異常系は個別の前提が成立してから解放する。
- 1台目で条件を確立し、同一個体の繰返しと再取付を評価してから10台比較に進む。温度・電源・FW・制御設定・装着条件を記録し、同じ条件で比較する。測定値を製品保証値としない。
- 初回試運転の記録・承認を `commissioning.json` 等に保存し、装置ID、治具リビジョン、設定ハッシュに紐付ける。関連条件変更時は該当確認を失効させる。
- 追加受入テスト A33：シミュレータでC0〜C7の画面遷移を検証し、未確認・古い確認・通信断・治具変更・無効限界値で実機ARMを拒否することを確認。A34：治具登録・左右切替・干渉候補検出・慣性/重力計算・JSON外部読取を既知値で検証。実機の機械安全はこれらの自動テストとは別に確認する。

## 18. 初回Codexタスクの具体的な完了条件

最初のコミット群ではP0〜P3を優先し、最低2種類の模擬試験でブラウザの一連の手順を実際に動かす。全36試験YAMLのカタログ化も行うが、全36試験を実機で走らせることを初回の完了条件にしない。

- Cエンジンを実行し、Pythonから接続・模擬試験を開始・停止できる。
- ブラウザで準備→開始→計測中のグラフ追記→計測完了→結果と確定グラフ→次の計測→準備を2試験以上連続して実演可能。ブラウザ試験も実行する。
- 模擬位置/速度応答を保存し、少なくともT001/T005/T006/T009/T011の解析結果を出力する。全取得サンプルのCSVとresult.jsonを自動保存し、スキーマ検証と独立読取テストを実行する。
- プロトコル仕様、HAL、状態機械、シミュレータの故障注入、実機禁止のテストが存在する。
- CMake/CTest/pytestの実行方法と実行結果をREADMEまたは開発報告に記録する。
- 外部ライブラリを積極活用し、依存ロック・採用理由・ライセンス・ARM64検証状況を記録する。初期段階に不要な拡張ライブラリの導入は強制しない。
- 実機依存部分と未確認事項の一覧、次の実装タスクを出力する。

## 19. 未確定事項（実機実装前に解消）

- TLC57-Eの正確な製品型番・FW・ESI、実際のPDO構成、エンコーダ分解能、符号・単位、支持モード、各FBの更新周期。
- 実機の停止動作、ウォッチドッグ、電源遮断後のFB取得可否、独立停止装置の構成。
- 治具強度、ハブの回転用途適合、許容速度・加速度・軸荷重、アーム・おもりの実測質量と慣性、保護カバー。
- 実機用の最大速度、加速度、位置範囲、追従誤差、温度、試験時間、異常時タイムアウト。
- CM4上のRTカーネル設定・実測ジッタ・IgHライセンスおよび配布形態、Webサーバー/グラフライブラリの商用配布条件。
- 既存 `TLC57-E_test.c` 等の実ファイルはこの仕様書作成時には未確認。Codexにリポジトリとともに渡すこと。

- 現物のベース採用寸法・表面処理、SHF8の穴ピッチ・動的定格、アームとカラーの実測質量、締結具の実際の仕様は未確認。第11.1章を参考値として扱う。

## 20. Codexへの開始プロンプト例

> SPEC.mdを要求仕様として読み、既存リポジトリとAGENTS.mdを調査してください。第3章に従い、実績のある外部ライブラリを積極利用してください。推奨表以外の追加・代替も許可します。数値計算、Web、描画、システム同定、汎用プロトコル、テストを不用意に自作せず、採用理由・バージョン・ライセンス・ARM64対応・ロックファイルを記録してください。RTループの制約、オフライン動作、CSV/JSONの外部互換性は維持してください。まずP0〜P3を実装し、実機なしで動作するCのシミュレータエンジン、共通Motor HAL、バージョン付きUnix domain socket IPC、Python CLI/Runner、FastAPI Webサーバー、ブラウザ手順式UI、波形保存、基本試験と解析を作成してください。第14章に従い、すべてのrunの原波形CSVバックアップと外部連携用result.jsonを自動保存し、スキーマ・単位・品質・試験条件・モデル参照を明記してください。SQLiteに依存しない読取例、セッション集約JSON、保存障害・部分データの復旧テストも実装してください。ブラウザでは準備→計測開始→計測中（グラフ追記）→計測完了→計測結果（確定グラフ）→次の計測→準備を少なくとも2試験で実動作させてください。次へは自動開始させず、各試験で明示開始を必要とします。全36試験の定義と能力チェックを準備し、未実装は明示してください。既存EtherCATコードは尊重し、未確認のPDOや安全限界を推測しないでください。実機運転は既定で禁止し、勝手に実機試験を実行しないでください。各段階で該当するCMake/CTest/pytestおよびブラウザE2Eテストを実行し、成功・失敗・未検証事項、変更ファイル、次の作業を報告してください。将来のCAN対応でPython側の試験や解析を再実装しない構造を維持してください。

> 実機組立が近いため、第11.1章の治具登録と第17.3章の初回試運転ウィザードを追加で実装してください。実機運転は人間が安全条件を承認した場合のみ解放し、未確認のSHF8適合性や限界値を仮定しないでください。模擬試験を先に完了し、既存IgHコードの読取専用診断から段階的に接続してください。
