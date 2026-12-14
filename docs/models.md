# 機種モデル・個体記録

## 初期値の根拠

`models/TLC57-E_Model.json` は実機の MotorLab-00.json（2026-12-14 02:28:50 UTC）とメーカーESIの照合結果です。スキャン時の状態は SAFEOP / Flag E で、識別・対応機能の資料としてのみ使用しました。現在の接続確認は毎回行います。

| 内容 | 取得元 |
| --- | --- |
| TLC57-E、Vendor 0x0A79、Product 0x3000、Revision 1、シリアル0、DC 64 bit、CoE | 実機スキャン |
| メーカー、PDO、DC設定、対応モード、指令の設定範囲、エンコーダ公称値 | [メーカー資料](https://www.xlichuan.com/product-xq/179.html) と LC-EH_V1.2.xml |
| 周期1 ms、利用するドライバ | 本プロジェクトで選択した構成 |
| 実際の指令分解能、設定上限、治具の許容値、物理パラメータ | 初期値は null。公称値を実機値として扱いません |

元の診断ファイルはホスト情報を含むため配布しません。資料が手元にある場合はリポジトリ直下から別名で再生成して比較できます。既存ファイルには上書きできません。

```sh
python3 -m scripts.import_tlc MotorLab-00.json LC-EH_V1.2.xml review.json
```

## 登録と保存先

機種のキーは通信方式、Vendor ID、Product Code、Revisionです。名称だけで選択しません。EtherCATとCANは共通の `motorlab.model.v1` を使います。CAN実機の通信ドライバは未実装です。デモ専用の模擬値と試験定義は `models/demo.json` に分離しています。

- 新規機種は `results/models/<key>/<key>_Model.json` に読取専用の雛形を作成します。スキャンから運転許可は付与されません。
- 個体スキャンは `results/models/<key>/<asset>/scans/<scan>.json` に保存します。シリアルが0以外ならシリアルを優先します。0または不明なら手入力した個体IDを使い、空欄ならスキャンごとに別個体になります。IDは英数字、下線、ハイフンの48文字以内です。複数台の同時検出時はシリアルがない機器に匿名IDを付けます。再試験には1台ずつ接続して管理番号を入力してください。
- 個体の `runs/<run>.json` が各試験の状態、同定結果と保存先を記録します。波形と結果は `results/IGH-<id>/` にあります。履歴の移設はresults全体で行います。
- `samples.csv` は生波形、`result.json` は試験設定と判定、`identified_model.json` は今回の同定、`merged_model.json` はその時点の個体スキャンに今回の結果を加えたスナップショットです。再試験は新しいIDで保存します。

数値は value、unit、source の組で記録します。配列は単位と出典をまとめて保持します。source は scanned、datasheet、measured、calculated、identified、manual、unknown です。未知の値は null です。nominal_limits、configured_limits、safety_limits、tested_limits はそれぞれ公称値、設定上限、承認済み制限、今回観測した範囲です。観測最大値は実用上限を保証しません。

### 詳細スキャン

停止を確認して詳細読取を選択したときだけ、IgH の pdos と登録済みSDOの upload を実行します。現在は 6502:00、6061:00、6081:00、6083:00、6084:00 が対象です。プロファイル速度・加減速度は最大許容値に転用しません。SDOの raw はCLI標準出力を16進表記で保持します。データ型または単位が未確認なら値を換算しません。独自SDOはアドレスと型を資料で確認して communication.sdo_objects に登録してください。型と単位が確認できた項目は target に `drive_parameters.filter` などの既存欄を指定して転記できます。転記先は drive_parameters、configured_limits、resolution に限ります。未登録アドレスの総当たりは行いません。読取失敗や時間切れは診断に残します。

### 対応機種の追加

自動生成した雛形を確認し、メーカー資料とスキャンを照合してドライバ、PDO、SDO、制御モード、計測変数、換算、対応試験を登録します。対応ドライバを用意して検証したモデルのみ `models/*_Model.json` に配置します。現在のCアダプタは単軸CiA402 CSP、1 ms、Rx/Tx各1 PDOの構成用です。新しい通信方式や制御方式には対応アダプタの実装が必要です。

`models/active.json` で選択後、`make IGH_PREFIX=/usr/local` でCを再ビルドし、CとPythonを起動し直します。ビルド時にモデルから `build/model_config.h` を生成します。PythonとCは開始前にモデルのSHA-256を照合します。試験中はJSONを解析しません。

## 同定の読み方

通信と保持では指令が変化しないため、動特性は未同定です。相対移動の完了時は、位置指令と位置フィードバックの初期値を引き、閉ループ一次離散モデルを最小二乗で近似します。追加入力遅れは0〜20サンプルで探索し、指令変化の最後の約1/3を学習から外して自由応答予測を検証します。独立試験での検証ではありません。

指令変化80回未満、応答の幅が5 pulse未満、周期のずれが中央値の10%超、探索上端、検証R²が0.9未満などの場合は係数を確定しません。これらは解析の採否条件です。条件を満たせばゲイン、等価時定数、追加遅れ、離散モデルと伝達関数を保存します。減衰比、固有周波数、共振、帯域、最大実用速度・加速度、負荷慣性別モデルは現行の波形だけでは確定せず、nullを維持します。
