#!/usr/bin/env bash
# 云端互通验证入口：由 reactivecircus/android-emulator-runner 在模拟器启动后调用。
#   1) 在宿主机启动「电脑端模拟服务」（真实 PrintBridge 服务端 + 模拟打印后端）
#   2) 安装待测 APK
#   3) 用 adb + uiautomator 驱动 App 完成连接/配对/打印/异常/自动重配等场景
#   4) 收集电脑端日志与最终状态，连同截图/界面树一起交给 workflow 上传
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

APK="${1:-android/app/build/outputs/apk/debug/app-debug.apk}"
OUT="${INTEROP_OUT:-interop-out}"
PAIR_CODE="${PAIR_CODE:-246810}"
HTTP_PORT=8765
UDP_PORT=45679
CTL_PORT=8799

echo "== 环境 =="
adb version | head -2 || true
java -version 2>&1 | head -2 || true
python3 --version || true
ls -l "$APK" || { echo "::error::找不到 APK：$APK"; exit 1; }

rm -rf "$OUT" "$ROOT/interop-data"
mkdir -p "$OUT/screens" "$OUT/dumps" "$OUT/server"

# 1) 电脑端模拟服务
python3 tests/interop/pc_sim_server.py \
  --data-dir "$ROOT/interop-data" --port "$HTTP_PORT" --udp-port "$UDP_PORT" \
  --control-port "$CTL_PORT" --pair-code "$PAIR_CODE" \
  > "$OUT/server/pc_sim.log" 2>&1 &
SERVER_PID=$!
echo "[INFO] 电脑端模拟服务 PID=$SERVER_PID"
for _ in $(seq 1 60); do
  grep -q "SIM_PC_READY" "$OUT/server/pc_sim.log" && break
  sleep 0.25
done
cat "$OUT/server/pc_sim.log"
if ! grep -q "SIM_PC_READY" "$OUT/server/pc_sim.log"; then
  echo "::error::电脑端模拟服务启动失败"
  kill "$SERVER_PID" 2>/dev/null || true
  exit 1
fi
curl -s --max-time 5 "http://127.0.0.1:$CTL_PORT/state" > "$OUT/server/initial_state.json" || true

# 2) 安装 APK
if ! adb install -r -t "$APK" > "$OUT/server/adb_install.log" 2>&1; then
  echo "::error::APK 安装失败"
  cat "$OUT/server/adb_install.log"
  kill "$SERVER_PID" 2>/dev/null || true
  exit 1
fi
cat "$OUT/server/adb_install.log"
adb shell pm clear com.printbridge.app >/dev/null 2>&1 || true

# 软件渲染的模拟器上系统桌面容易 ANR，隐藏系统错误弹窗，避免遮挡被测 App 与界面树
adb shell settings put global hide_error_dialogs 1 >/dev/null 2>&1 || true
adb shell settings put secure anr_show_background 0 >/dev/null 2>&1 || true
adb shell settings put global window_animation_scale 0 >/dev/null 2>&1 || true
adb shell settings put global transition_animation_scale 0 >/dev/null 2>&1 || true
adb shell settings put global animator_duration_scale 0 >/dev/null 2>&1 || true

# 3) 驱动 App
python3 tests/interop/drive_android.py --out "$OUT" --server "http://127.0.0.1:$CTL_PORT" --pair-code "$PAIR_CODE"
RC=$?

# 4) 收集现场
curl -s --max-time 10 "http://127.0.0.1:$CTL_PORT/state" > "$OUT/server/final_state.json" || true
kill "$SERVER_PID" 2>/dev/null || true
sleep 0.5
cp "$ROOT/interop-data/logs/"*.log "$OUT/server/" 2>/dev/null || true
cp "$ROOT/interop-data/jobs.json" "$OUT/server/jobs.json" 2>/dev/null || true

echo "== 互通测试退出码：$RC =="
exit "$RC"
