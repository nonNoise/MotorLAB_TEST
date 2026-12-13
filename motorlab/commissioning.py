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


def probe_igh():
    result = dict(ok=False, simulated=False, checked_at=datetime.now(timezone.utc).isoformat(),
                  host=f"{platform.node()} / {platform.system()} {platform.release()}",
                  devices=[], raw="", message="")
    try:
        if platform.system() != "Linux":
            raise ValueError("IgHの機器確認はLinux上で実行してください。このサーバーはCM4ではありません。")
        executable = shutil.which("ethercat")
        if not executable:
            raise ValueError("IgH ethercatコマンドが見つかりません。工程00のセットアップ手順を確認してください。")
        response = subprocess.run([executable, "slaves", "--master", "0", "--verbose"],
                                  capture_output=True, text=True, timeout=5, check=False,
                                  env={**os.environ, "LC_ALL": "C"})
        result["raw"] = (response.stdout + response.stderr)[:32000]
        if response.returncode:
            raise ValueError("IgHの読み取りに失敗しました。マスター起動・接続・読み取り権限を確認してください。")
        result["devices"] = parse_slaves(response.stdout)
        if len(result["devices"]) != 1:
            raise ValueError("単軸構成として、Master 0に機器がちょうど1台必要です。")
        profile_path = os.environ.get("MOTORLAB_DEVICE_PROFILE")
        if not profile_path:
            raise ValueError("機器を検出しました。TLC57EのESI・銘板と照合した機器プロファイルを設定してください。")
        profile = json.loads(Path(profile_path).read_text(encoding="utf-8-sig"))
        device = result["devices"][0]
        if profile.get("model") != "TLC57E":
            raise ValueError("プロファイルのmodelはTLC57Eが必要です。")
        for key in ("vendor_id", "product_code", "revision"):
            if int(str(profile[key]), 0) != int(device[key], 0):
                raise ValueError(f"TLC57Eプロファイルと{key}が一致しません。")
        if device["position"] != 0 or device["flag"] != "+" or device["state"] not in ("PREOP", "SAFEOP", "OP"):
            raise ValueError("機器の位置・AL状態・エラーフラグを確認してください。")
        result.update(ok=True, message="TLC57Eプロファイルとの一致を確認しました。接続確認であり、運転許可ではありません。")
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        result["message"] = str(exc) or "機器確認に失敗しました。"
    return result


def probe_demo():
    return dict(ok=True, simulated=True, checked_at=datetime.now(timezone.utc).isoformat(),
                host="Python demo", devices=[], raw="", message="デモのため機器確認を省略しました。実機の検出は行っていません。")
