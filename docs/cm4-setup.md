# 工程00：CM4 / IgH / TLC57E

ブラウザの「デモ／IgH」切替は、MotorLabサーバーが動作するホストのバックエンドを変更します。Windowsで起動したサーバーから、ネットワーク越しにCM4のIgHへ接続する機能ではありません。CM4上でPythonサーバーを起動してください。

現在はデモ6試験と、IgHの機器情報読み取り・識別照合まで実装しています。IgHのインストール、マスター設定、PDO設定、励磁、周期制御はブラウザから行いません。01への移行は接続確認の完了を意味し、実機試験開始は周期制御エンジン接続・検証までロックされます。

## 00-1 ホストとIgHの準備

1. CM4のOS、CPUアーキテクチャ、カーネル、専用NICを `cat /etc/os-release`、`uname -a`、`ip link` で確認します。仕様書のOS・IgHバージョンは予定値であり、動作確認済み構成ではありません。
2. 使用カーネルに対応するIgH EtherCAT Masterを導入します。専用NICに対応するドライバとビルド方法はIgHの公式マニュアルに従います。
3. インストール先の `ethercat.conf` の `MASTER0_DEVICE` に専用NICのMACアドレス、`DEVICE_MODULES` に適合するドライバを指定します。ファイルの配置場所とサービス名は導入方式に依存します。管理用ネットワークには別のインターフェースを使います。
4. インストールしたサービスを起動し、`ethercat master` を確認します。CLIのPATHと、MotorLab実行ユーザーの `/dev/EtherCAT0` の読み取り権限を設定します。アプリ全体をrootで実行する必要はありません。
5. TLC57Eの電源とEtherCAT INポートへの配線を確認して、次を実行します。

```sh
ethercat slaves --master 0 --verbose
```

現在の単軸確認はMaster 0、位置0、検出台数1台を対象とします。PREOP / SAFEOP / OPかつエラーフラグなしを要求します。AL状態はモーターの停止・無励磁を証明しません。接続確認時にOPへの強制遷移は行いません。

公式資料：<https://docs.etherlab.org/ethercat/1.6/pdf/ethercat_doc.pdf>
機器メーカー資料入口：<https://www.xlichuan.com/product-xq/179.html>

## 00-2 TLC57Eの識別プロファイル

銘板・メーカーESIと読み取り結果を照合し、以下のJSONを作ります。数字は推測で設定せず、手元の機器の値を記入します。下記のnullは未設定を表し、そのままでは確認を通過できません。

```json
{
  "model": "TLC57E",
  "vendor_id": null,
  "product_code": null,
  "revision": null
}
```

各識別値には `"0x12345678"` の形式で確認した値を記入します。メーカーの名称表記TLC57-Eも本アプリのプロファイルではTLC57Eと記載します。名称だけで機種判定しません。シリアル番号は読み取って表示しますが、個体固定の照合は未実装です。

## 00-3 CM4でMotorLabを起動

プロジェクトをCM4へ配置して、そのディレクトリで実行します。Windowsの `.venv` はコピーせず作り直します。Python依存のARM64環境でのインストール・動作は実機未検証です。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
export MOTORLAB_DEVICE_PROFILE=/absolute/path/tlc57e.json
python -m motorlab --host 0.0.0.0 --allowed-host motorlab.local --allowed-host 192.168.1.50
```

ホスト名とIPは実際のCM4に置き換えます。ブラウザから `http://motorlab.local:8876/` を開きます。認証は未実装なので管理用の信頼できるLAN内で使用します。localhost既定のままSSHポート転送で開く方法も使えます。HTTPのLANアクセスでもブラウザクライアントIDを生成できます。

## 00-4 ブラウザでの確認

1. IgHを選び「モードを適用・00から開始」を押す。
2. セットアップと配線・銘板照合が終わったら「機器を確認」を押す。
3. 検出したVendor ID / Product Code / Revision / AL状態と生ログを確認する。
4. 「確認完了・OK → 01へ」を押す。その時点で再度読み取り、照合成功時だけ01へ進む。

コマンド未導入、権限不足、タイムアウト、0台、複数台、識別不一致、エラー状態では移行しません。デモは「機器を確認」を省略し、00の「確認完了・OK」で直接01へ進めます。Linux以外、またはPATH上にIgHのethercatコマンドがない環境ではデモのみ選択できます。Linuxでコマンドが見つかればEtherCATを選択できますが、機器の接続確認は別途必要です。判定対象はブラウザ端末ではなくサーバーの環境です。サーバー再起動・モード変更・新しい一巡では00から再確認します。切替前の保存データは残ります。

## 次の実機実装に必要なもの

TLC57EのESI・FW・PDOマッピング・CSP/CSV対応、換算係数、停止とウォッチドッグ、実機許容値、IgHの動作確認済みCコードを確認し、周期制御エンジンへ接続します。現在の読み取り成功だけでは、これらが検証済みとは判定しません。
