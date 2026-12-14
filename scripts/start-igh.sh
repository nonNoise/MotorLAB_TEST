#!/bin/sh
# Run from a regular user session. Only the two setup commands need sudo.
set -eu
cd "$(dirname "$0")/.."
uid=$(id -u)
if [ "$uid" = 0 ]; then
    echo "sudo を付けず、Pythonと同じ一般ユーザーで実行してください。" >&2
    exit 1
fi
if [ ! -x ./build/motorlabd ]; then
    echo "先に motorlabd をビルドしてください。例: make IGH_PREFIX=/usr/local" >&2
    exit 1
fi
dev=/dev/EtherCAT0
if [ ! -c "$dev" ]; then
    echo "$dev がありません。IgHマスターの起動を確認してください。" >&2
    exit 1
fi
for tool in setfacl prlimit chrt; do
    if ! command -v "$tool" >/dev/null; then
        echo "$tool がありません。sudo apt install acl util-linux を実行してください。" >&2
        exit 1
    fi
done
echo "[SETUP] uid=$uid device=$dev"
if [ ! -r "$dev" ] || [ ! -w "$dev" ]; then
    sudo setfacl -m "u:$uid:rw" "$dev"
fi
if [ ! -r "$dev" ] || [ ! -w "$dev" ]; then
    echo "$dev の読み書き権限を取得できません。" >&2
    exit 1
fi
# Only this script process (replaced by motorlabd) and its children inherit these limits.
sudo prlimit --pid "$$" --rtprio=50:50 --memlock=67108864:67108864
prlimit --pid "$$" --rtprio --memlock
# Test the actual policy as the operator, without opening the EtherCAT master.
if ! chrt -f 50 /usr/bin/true; then
    echo "[ERROR] SCHED_FIFO priority=50 設定不可。上の上限値と実行環境のRT制限を確認してください。" >&2
    exit 1
fi
echo "[RT CHECK] SCHED_FIFO priority=50 OK"
exec ./build/motorlabd
