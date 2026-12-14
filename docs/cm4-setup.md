# CM4でTLC57-Eを試す

対象は専用NICのMaster 0、位置0の1台。Linux ARM64、IgH **1.6** のユーザー空間APIを使用します。CM4実機での動作確認は未実施です。最初は無負荷、アームなしで、電源を独立して遮断できる状態で試してください。画面の停止ボタンは非常停止の代用にはなりません。

## 1. 機器資料と対応範囲

[メーカー製品ページ](https://www.xlichuan.com/product-xq/179.html) の資料ダウンロード欄で次の3点を確認しました。直リンクが403の場合は製品ページからダウンロードしてください。

- [LC-EH_V1.2.xml](https://omo-oss-file110.thefastfile.com/portal-saas/pg2024121216272237966/cms/file/lc-eh_v1.2.xml) の TLC57-E。Vendor ID 0xA79、Product Code 0x3000、Revision 1。確認したXMLのSHA-256は `147407a48fc7b730a3ec749bcf15c704e7c427e2078250e81f6c234725e9ae28`。
- [TL57-E 使用手冊](<https://omo-oss-file110.thefastfile.com/portal-saas/pg2024121216272237966/cms/file/tl57-e%20ethercat总线型一体机使用手册.pdf>) の4.1、4.2節。CSPは6060h=8、6061hで確認。PP、PV、HMも記載があります。CSVは確認できていません。
- [TL57-E 操作手冊](<https://omo-oss-file110.thefastfile.com/portal-saas/pg2024121216272237966/cms/file/tl57-e%20ethercat总线型一体机操作手册.pdf>) のPA_002、PA_003、PA_014を参照。閉ループ設定、1回転の指令パルス数、エンコーダ分解能は個別に確認します。

メーカー原本は再配布せず、対応する識別値とPDO定義を実装しています。実行時にXMLの読み込みは不要です。異なる機種やRevisionでは試験を開始しません。

## 2. IgHとビルド

使用カーネルとNICに合った[IgH 1.6](https://docs.etherlab.org/ethercat/1.6/pdf/ethercat_doc.pdf)のマスター、開発ヘッダー、libethercat、CLIを導入してください。管理用LANとは別のNICをethercat.confのMASTER0_DEVICEに割り当て、対応するDEVICE_MODULESを指定します。サービス名やパスは導入先によります。

```sh
ethercat master
ethercat slaves --master 0 --verbose
ethercat pdos -m 0 -p 0
sudo apt install build-essential libjansson-dev
make IGH_PREFIX=/usr/local
ldd build/motorlabd
```

/opt/etherlab に導入した場合は `make IGH_PREFIX=/opt/etherlab`。パッケージ版で /usr/include/ecrt.h の場合は `make IGH_PREFIX=/usr`。ビルドにはmakeとCコンパイラが必要です。アプリ実行ユーザーに /dev/EtherCAT0 の読み書き権限と、SCHED_FIFO優先度50、メモリ固定の権限を付与してください。systemdではサービスのLimitRTPRIOとLimitMEMLOCK、対話シェルでは `ulimit -r` と `ulimit -l` を確認します。旧版のexit=69はドメイン取得・メモリ固定・優先度設定のいずれかの失敗です。新版はSCHED_FIFO設定失敗をexit=72、mlockall失敗をexit=73として区別します。

<a id="permissions"></a>

### sudoでしかEtherCATにアクセスできないとき

Pythonも工程00と試験直前にIgH CLIを使います。CとPythonを別ユーザーで起動すると既定のソケットパスが異なります。CM4の一般ユーザーで `sudo apt install acl util-linux` を実行し、下の端末1の `./build/motorlabd` を `sh scripts/start-igh.sh` に置き換えます。スクリプトをsourceせず、shで実行します。

- 必要な場合だけ、[setfacl](https://man7.org/linux/man-pages/man1/setfacl.1.html) で実行ユーザーに /dev/EtherCAT0 の読み書きを許可します。この権限はCの終了後もデバイスが再作成されるまで残ります。再起動後も同じスクリプトで起動できます。デバイス側のACL対応が必要です。
- [prlimit](https://man7.org/linux/man-pages/man1/prlimit.1.html) でC起動用プロセスと子プロセスにRT優先度上限50、メモリ固定上限64 MiBを設定します。ログインシェルとPythonの上限は変更しません。スクリプトは上限値を表示し、一般ユーザーのまま `chrt -f 50 /usr/bin/true` を実行します。`[RT CHECK] SCHED_FIFO priority=50 OK` が出れば優先度設定の確認に成功しています。確認失敗時はマスターに接続せず終了します。
- 端末2で `id -u` と `ethercat slaves --master 0 --verbose` をsudoなしで確認します。C端末のUIDと一致し、機器情報が表示されたらPythonを起動します。以前sudoで作成したresultsに書き込めない場合は、Python起動前に `export MOTORLAB_RESULTS="$HOME/motorlab-results"` で別の保存先を指定できます。

### モーターを使わずに通信を確認する

テスト依存を `.venv/bin/python -m pip install -e ".[test]"` で導入したら `make check` でテスト用CエンジンとPythonの結合試験を実行できます。テスト用の一時ソケットを使い、IgHや実機には接続しません。通信仕様は[IPC v1](../protocol/README.md)を参照してください。

## 3. CエンジンとWebサーバーを別々に起動する

同じユーザーで2つの端末を用意します。Cは必要な初期化の間だけマスターを確保し、待機中は解放します。以前の build/tlc57e は使用しません。

<a id="boot"></a>

### 起動ログの確認

- 起動前に停止・固定を現場で確認してください。起動時の初期化はEtherCATの通信状態が対象です。ドライブのアラーム解除や停止確認を代行しません。
- Master 0、位置0のTLC57-E Rev.1が1台だけで、リンク確立・スキャン完了の場合に進みます。正常なPREOP、SAFEOP、OPでは状態要求を送りません。正常なINITはPREOPを要求します。
- INIT、PREOP、SAFEOPのエラーでは、[AL Status Code 0x0134](https://infosys.beckhoff.com/content/1033/ethercatsystem/2469080715.html) の読取結果を端末に出し、[IgH CLI](https://docs.etherlab.org/ethercat/1.6/pdf/ethercat_doc.pdf) でINITとPREOPを順に要求します。PATHにethercatとtimeoutが必要です。マスター確保時にPREOPへ復帰した場合は追加の状態変更を省きます。各要求後は最大約5秒、50ms間隔で3回連続の状態一致とFlag +を確認します。OPの異常時や不明な状態では自動復旧しません。
- 初期化失敗時は `[BOOT]` の全行とAL Status Code、`ethercat slaves -m 0 -v` および `sudo journalctl -k -b | grep -i ethercat | tail -50` を確認してください。IgHのFlag Eだけでは異常の原因を特定できません。
- `[IDLE]` 後は工程00の「機器を確認」を再実行します。Cの起動だけで工程00は完了しません。

端末1で実行します。

```sh
mkdir -p ~/.config/motorlab
cp -n profiles/tlc57e.json ~/.config/motorlab/tlc57e.json
export MOTORLAB_DEVICE_PROFILE="$HOME/.config/motorlab/tlc57e.json"
./build/motorlabd
```

端末2で同じ設定ファイルを指定します。

READMEのPython環境を作成し、リポジトリ直下で実行します。

```sh
mkdir -p ~/.config/motorlab
cp -n profiles/tlc57e.json ~/.config/motorlab/tlc57e.json
export MOTORLAB_DEVICE_PROFILE="$HOME/.config/motorlab/tlc57e.json"
.venv/bin/python -m motorlab
```

同じローカルLANの別PCから使う場合は、最後の起動コマンドを次に置き換えます。IPはCM4の管理用アドレスに合わせてください。

```sh
.venv/bin/python -m motorlab --host 192.168.1.4
```

[操作画面](http://192.168.1.4:8876/)を開きます。パスワードの入力はありません。サーバーに接続できる端末は操作権を取得できるため、試験用LAN内で使用してください。

## 4. 段階試験

1. 工程00でEtherCATを適用し、機器を確認。銘板と識別値を照合してOKを押します。
2. **PDO通信（励磁指令なし）**を確認・開始。モーターの有効化指令は出しませんが、マスターを占有し、PDO構成とCSPを設定してOPへ移行し、制御語と補助出力をゼロにします。他の制御ソフトを停止し、ブレーキ等に出力を使用していない状態で行ってください。通信中に位置・速度・状態・WKCを確認します。
3. 実機でDC 1 ms対応、通信ウォッチドッグ、電源遮断、閉ループ設定、指令と実位置のパルス単位・向きの一致を確認します。値が不明なら励磁を有効にしないでください。設定ファイルを変更したら工程00からやり直し、通信試験を再実行します。
4. **現在位置保持**を選択。保持中の記録時間は0.5秒、1秒、2秒、4秒です。各段階で停止と波形を確認し、次の段階の準備、OK、励磁開始を個別に操作します。励磁の開始・終了処理は記録時間に含まれません。停止と無効状態を現場でも確認します。
5. **相対位置移動**を選択。開始位置を基準に、1秒静止、1秒の滑らかな移動、2秒保持を行います。移動後は元の位置に戻りません。再試験のたびに位置が累積します。負荷試験、速度指令、理想ステップ入力は対象外です。

工程02の設定が不足している場合、画面の4段階ガイドで設定案を作成できます。工程00の機器確認後にも同じガイドを使えます。監視上限は既定で固定です。段階式を選ぶと、保持中の記録時間0.5、1、2、4秒に応じて設定した最大値の1/8、1/4、1/2、全量を使います。異常検出後に上限を自動で広げる処理はありません。モーター軸の角度はPA_003を掛けて360で割り、rpmはPA_003を掛けて60で割り、端数を切り捨てます。1パルス未満の値は保存しません。上記の操作手冊3.5節を参照してPA_002が2（閉ループ）であることを確認し、PA_003の実機値を入力します。MotorLabがこれらを自動で読み書きすることはありません。設定案は現在位置保持用で、move_pulsesは未設定のままです。ブラウザに表示される起動手順を控えてから、両端末に同じ設定を適用してください。

| JSON項目 | 設定する値 |
|---|---|
| staged_hold_limits | trueの場合のみ工程02の監視上限を段階式にする。省略時は固定 |
| allow_enable | 現場確認後に限り true。初期値は false |
| pulses_per_rev | 確認済み1回転パルス数。記録・表示用 |
| max_travel_pulses | 開始位置からの相対実位置上限 |
| max_velocity_pps | 実速度上限（pulse/s） |
| max_following_pulses | 目標と実位置の許容差（pulse） |
| move_pulses | 符号付き相対移動量。絶対値は移動上限未満、2倍が速度上限以下 |

数値は整数で指定します。移動量以外は正数です。設備固有の上限をメーカー定格やデモ値から推定しないでください。設定値はソフト監視用で、機械の絶対端や加速度を直接制限しません。

## 5. 記録と異常時

実測は results/IGH-…/samples.csv と result.json に保存します。CSVは受信後の時刻差（ns）、その周期に出す位置指令、受信した実位置と速度、状態語、モード、エラー、WKC、起床遅延を含みます。通信試験の指令欄は無効時の保持用内部値です。結果画面に確定波形を表示します。デモ6試験のPDFとは別管理です。

C側はSM2 1600h、SM3 1A00h、DC 0300hを使用します。6060hはSDOで設定し、6061hと状態語を確認します。通信異常、モード逸脱、監視上限超過、周期超過、操作画面の切断で中断します。Pythonからの監視が途切れるとC側で停止処理に入ります。異常リセットは自動実行しません。通信断やプロセス異常では停止指令が届かない場合があります。停止未確認時は独立停止と現物確認を行ってください。停止表示は物理的な電源遮断の証明にはなりません。

### 6041hの判定

工程01ではSwitch on disabled（SW & 0x004F = 0x0040）またはReady to switch on（SW & 0x006F = 0x0021）で、通信正常、mode=8、異常なし、速度ゼロの連続100周期を開始前と停止時に確認します。記録中も状態と速度を検査します。SW=0x0231はbit 4が1で電圧あり、bit 2が0で運転許可OFFです。

工程02は明示的な開始操作後、制御語0送信後のフィードバックで上記2状態のいずれかが一定で、実位置も変わらないことを連続100周期確認します。その位置を目標値に固定し、6040hを6 → 7 → 15と進め、6041hがそれぞれの遷移条件を満たすことを確認します。記録中はOperation enabledが必須です。終了時は停止処理後に制御語0を送信した後のフィードバックのみで、運転許可OFFと静止を改めて100周期確認します。0x0231のままでも条件を満たせますが電源遮断を意味しません。未確認時はexit=70として再試験を止めます。

工程03の開始・停止判定はSwitch on disabledのみです。[CiA402状態語の参考資料](https://software-dl.ti.com/processor-industrial-sw/esd/ind_comms_sdk/am243x/latest/docs/am243x/ethercat_subdevice/example2.html) と上記使用手冊4.1.2を参照してください。

実機検証前の開発版です。ARM64オブジェクトのコンパイルと模擬プロセスによる制御フローを検証しました。実際のIgHライブラリとのリンク、DC同期精度、機器のWatchdog動作、運転・停止は実機未検証です。
