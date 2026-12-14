# MotorLab ローカルIPC v1

CM4上で常駐する motorlabd が制御サーバー、Pythonがクライアントです。ブラウザー用WebSocketとは別の通信です。仕様書第6章のうち、現在の3試験に必要な部分を実装しています。

## 起動と寿命

同じLinuxユーザーで起動します。既定は /tmp/motorlab-<uid>/control.sock。両方に MOTORLAB_RUNTIME_DIR を指定すると絶対パスで変更できます。ディレクトリは所有者本人のみアクセス可能な0700で、ソケットを含め107バイト以内です。Cは起動時の通信初期化に成功してからソケットを公開します。Cは待機中にマスターを占有しません。工程00の読み取りは引き続きPythonからIgH CLIで行います。

制御はAF_UNIXのSOCK_SEQPACKETで、1接続1試験の直列処理です。Cは試験開始時に専用ワーカーをforkし、終了時に回収します。マスター・周期通信・制御語・位置指令・停止確認をワーカーが担当します。JSON処理は常駐側だけで行います。接続断、STOP_RUN、500 msの監視断で監視パイプを閉じ、ワーカーが停止処理に入ります。応答不明の場合は停止未確認として扱い、再接続しても試験を再開しません。Python停止中もCは待機できます。Pythonの再起動時には工程00から確認します。

## 制御パケット

1パケットに4バイトのbig-endian本文長とUTF-8 JSONオブジェクト1個を格納します。本文は1〜65536バイト。versionは整数1、session_id、run_id、request_idは1〜64字の16進数字・ハイフン・アンダースコアです。PythonはSESSION-とIGH-を取り除いたUUIDを送ります。

```json
{"version":1,"request_id":"01","session_id":"abcd","run_id":"1234","command":"HELLO","payload":{}}
```

| 順序 | command | 処理 |
|---|---|---|
| 1 | HELLO | 版とセッションを確定。backendがighかmockかを照合 |
| 任意 | GET_STATE | 現接続の終了コードの照会。監視信号は更新しない |
| 2 | START_RUN | confirmed=true、args=[種別,相対移動pulse,移動上限pulse,速度上限pulse/s,偏差上限pulse]。種別1だけ末尾に記録点数（500、1000、2000、4000のいずれか）を加えた6要素が必須。旧版との混在時はCONFIGで拒否。同じパケットでSCM_RIGHTSにより波形用socketpairの一端を渡す |
| 3 | HEARTBEAT | 約20 msごとに生存通知と結果取得 |
| 停止時 | STOP_RUN | 停止要求。完了通知まで繰り返し可能 |

工程02の設定に `staged_hold_limits: true` がある場合、3つの監視上限はそれぞれ max(1, floor(設定最大値 × 記録点数 / 4000)) として送信します。C側でも同じ計算を行い、不一致はCONFIGで拒否します。実際に送信した上限はresult.jsonのeffective_limitsに保存します。設定省略時と工程03は従来の固定値です。

種別0は励磁指令なしの通信試験でargsは[0,0,2147483647,2147483647,2147483647]。種別1は保持、2は移動です。HELLOでCが返すmodel_hashをPythonが照合します。ブラウザで承認した保持試験は START_SESSION_HOLD で args と hold_profile を同時に渡します。種別1、移動量ゼロのみ有効で、Cには保存しません。従来の START_RUN での励磁には両プロセスで同じファイルを指定します。操作順とOKはPython側で管理し、C側は数値範囲、許可設定、機器情報を独立して検査します。ローカルユーザーは信頼する前提です。runの重複開始を防ぐためランタイムディレクトリにrun-IDという空のファイルを残します。削除や再起動で消える場合があるためIDは再利用しません。

```json
{"version":1,"request_id":"01","ok":true,"code":"OK","message":"OK","data":{"backend":"igh","exit_code":-1}}
```

開始応答は要求受領を示します。exit_code=-1は結果未確定、0は正常終了、10〜21は中断、64〜73は構成・起動・停止確認などのエラーです。詳細はmotorlab/hardware.pyのERRORSにあります。最後の結果通知後に切断します。未対応コマンドや不正パケットはエラーで終了します。

## 波形

AF_UNIX SOCK_SEQPACKET、1サンプル96バイト、little-endian。先頭16バイトはASCII MLAB、uint16版1、uint16種別1、uint32本文長80、uint32連番。以降は符号付き64ビット整数10個で、連番、経過ns、指令位置、実位置、実速度、状態語、モード、異常コード、WKC、起床遅延nsの順です。Pythonの書式は `<4sHHII10q` です。生データの送信は非ブロッキングで、送信失敗は中断、連番や長さが不正な試験は無効です。ブラウザー描画はこの経路に入りません。

CONFIGURE、ARM等の独立コマンド、イベント購読、障害後のログ復元は未実装です。Jansson 2.14系（MIT、Debianのlibjansson-dev）でJSONを解析します。Linuxでは `make check` が専用mockdを起動し、IgHをリンクせず通信と停止を検証します。

## 開始前の設定拒否

START系要求でワーカーを生成する前に拒否した場合、Cは ok=false、exit_code=-1 と CONFIG 系の理由コードを返します。Pythonは要求ID・プロトコル版・応答内容が一致する場合だけ開始前拒否として記録し、調整確認を失効させます。通信断やタイムアウトは停止未確認のまま扱います。

## START_SIGNAL

工程04〜18のみ使用します。従来の種別2の args と confirmed に加え、motion_confirmed と signal が必要です。Cは移動プロファイルと追加許可、絶対上下限、指令加速度、分解能を検査します。args の移動量は既存プロファイル照合用です。実際の指令には signal から生成した軌道を使用します。Hold用の一時設定を流用しません。

signal の shape は0〜5で Hold、Step、Ramp、Sine、Chirp、Triangle の順です。pre、duration、post、rise は1 ms単位、amplitude はpulse、rate はpulse/s、f0_mhz と f1_mhz はmHz、cycles は往復数です。lower、upper、accel、resolution、serial を照合し、波形を事前計算します。既存の波形フレーム形式、監視通信、停止処理を維持し、受信上限は pre + duration + post 点です。

## ブラウザ承認の移動試験

START_SESSION_MOVE は工程03専用の1秒静止、1秒移動、2秒保持です。START_SESSION_SIGNAL は拡張試験用です。いずれも種別2の引数と motion_profile、signal、motion_confirmed が必要です。専用プロファイルに機種ID、指令分解能、シリアル、移動量・各上限と明示の allow_motion を含めます。拡張にはさらに allow_characterization が必要です。C側は試験ごとに照合し、既存の移動用ファイルの上書きを拒否します。保持専用の START_SESSION_HOLD から移動は要求できません。
