"""Read-only IgH discovery. No bus-state changes, SDO writes or motion."""
import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def igh_availability():
    if platform.system() != "Linux":
        return dict(available=False, reason="Linux以外の環境のため、デモのみ利用できます。")
    if not shutil.which("ethercat"):
        return dict(available=False, reason="IgHのethercatコマンドが見つからないため、デモのみ利用できます。")
    return dict(available=True, reason="IgHを検出しました。EtherCATを選択できます。")


def parse_slaves(raw):
    devices = []
    for match in re.finditer(r"=== Master (\d+), Slave (\d+) ===\s*([\s\S]*?)(?==== Master |\Z)", raw):
        body = match[3]
        def field(label):
            found = re.search(r"^\s*" + re.escape(label) + r":\s*([^\r\n]+)", body, re.M)
            return found[1].strip() if found else ""
        devices.append(dict(master=int(match[1]), position=int(match[2]),
                            vendor_id=field("Vendor Id"), product_code=field("Product code"),
                            revision=field("Revision number"), serial=field("Serial number"),
                            state=field("State"), flag=field("Flag")))
    return devices


IDENTITY = {"vendor_id": 0xa79, "product_code": 0x3000, "revision": 1}


def load_profile():
    path = os.environ.get("MOTORLAB_DEVICE_PROFILE")
    if not path:
        return dict(model="TLC57E", **IDENTITY, allow_enable=False)
    profile = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(profile, dict) or profile.get("model") != "TLC57E":
        raise ValueError("JSONのmodelにTLC57Eを指定してください。")
    for key in IDENTITY:
        try:
            int(str(profile[key]), 0)
        except (ValueError, KeyError):
            raise ValueError(f"{key} が未設定または数値形式が不正です。") from None
    return profile


def probe_igh():
    path = os.environ.get("MOTORLAB_DEVICE_PROFILE")
    result = dict(ok=False, simulated=False, checked_at=datetime.now(timezone.utc).isoformat(),
                  host=f"{platform.node()} / {platform.system()} {platform.release()}",
                  devices=[], raw="", message="", expected=IDENTITY,
                  command="ethercat slaves --master 0 --verbose",
                  profile=path or "内蔵 TLC57-E Rev.1（励磁禁止）")

    def fail(code, message, hint):
        result.update(code=code, message=message, hint=hint)
        return result

    if platform.system() != "Linux":
        return fail("OS", "Linux以外で実行中です。", "CM4上でMotorLabを起動してください。")
    executable = shutil.which("ethercat")
    if not executable:
        return fail("CLI", "ethercatが見つかりません。", "MotorLabの起動ユーザーで command -v ethercat を確認してください。")
    result["executable"] = executable
    try:
        response = subprocess.run([executable, "slaves", "--master", "0", "--verbose"],
                                  capture_output=True, text=True, errors="replace", timeout=5, check=False,
                                  env={**os.environ, "LC_ALL": "C"})
    except subprocess.TimeoutExpired:
        return fail("TIMEOUT", "IgHが5秒以内に応答しません。", "CM4で ethercat master の応答を確認してください。")
    except OSError as exc:
        return fail("EXEC", str(exc), "ethercatの実行権限とパスを確認してください。")
    result["exit_code"] = response.returncode
    result["raw"] = (response.stderr + "\n" + response.stdout).strip()[:32000]
    if response.returncode:
        if "permission denied" in result["raw"].lower():
            return fail("PERMISSION", "IgHの読み取り権限がありません。", "起動ユーザーで id と ls -l /dev/EtherCAT0 を確認してください。")
        return fail("MASTER", "Master 0の読み取りに失敗しました。", "ethercat master と /dev/EtherCAT0 の有無を確認してください。")
    result["devices"] = devices = parse_slaves(response.stdout)
    if not devices:
        if response.stdout.strip():
            return fail("FORMAT", "IgH出力を解析できません。", "下の診断ログで機器情報の書式を確認してください。")
        return fail("NO_SLAVE", "Master 0の検出台数は0台です。", "ethercat master のLink、専用NIC、電源、IN側配線を確認してください。")
    if len(devices)!=1:
        return fail("COUNT", f"{len(devices)}台を検出しました。", "Master 0にTLC57-Eを1台だけ接続してください。")
    device = devices[0]
    try:
        profile = load_profile()
    except (OSError, ValueError) as exc:
        return fail("PROFILE", str(exc), "MOTORLAB_DEVICE_PROFILEのパス・読み取り権限・JSONを確認してください。")
    result["expected"] = expected = {k:int(str(profile[k]),0) for k in IDENTITY}
    try:
        mismatch = [k for k in expected if int(device[k],0) != expected[k]]
    except ValueError:
        return fail("FORMAT", "機器の識別値を解析できません。", "IgH出力のVendor Id・Product code・Revision numberを確認してください。")
    if mismatch:
        return fail("IDENTITY", "識別値が一致しません（"+", ".join(mismatch)+"）。", "下の期待値と検出値を銘板・メーカーESIと照合してください。")
    if expected != IDENTITY:
        return fail("UNSUPPORTED", "この機器設定は実機エンジンの対応外です。", "対応はVendor 0xA79、Product 0x3000、Revision 1です。")
    if device["master"]!=0 or device["position"]!=0:
        return fail("POSITION", "接続位置が異なります。", "Master 0・位置0の構成を確認してください。")
    if device["flag"]!="+" or device["state"] not in ("PREOP","SAFEOP","OP"):
        return fail("AL_STATE", f"AL状態 {device['state']} / Flag {device['flag']}", "PREOP・SAFEOP・OPかつFlag + が必要です。停止とドライブ表示を確認し、C起動時の[BOOT]ログを確認してください。[IDLE]後に「機器を確認」を押してください。")
    result.update(ok=True, code="OK", message="TLC57-Eを確認しました。", hint="確認完了・OKで再照合して01へ進みます。")
    return result


def probe_demo():
    return dict(ok=True, simulated=True, checked_at=datetime.now(timezone.utc).isoformat(),
                host="Python demo", devices=[], raw="", message="デモのため機器確認を省略しました。実機の検出は行っていません。")


if __name__ == "__main__":
    report = probe_igh()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["ok"] else 1)
