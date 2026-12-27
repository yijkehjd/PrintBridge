#!/usr/bin/env bash
# 在 Actions 之外本地复现 CI 的签名逻辑（仓库中不保存任何密钥）：
#   scripts/check_signing.sh <unsigned-or-signed.apk> [output.apk]
# 1) 用 keytool 生成临时 keystore（与工作流“未配置 Secrets”分支一致）
# 2) zipalign + apksigner sign 签名
# 3) apksigner verify --verbose --print-certs 校验
# 需要 PATH 中（或 ANDROID_HOME/build-tools/<ver> 下）有 keytool、zipalign、apksigner。
set -euo pipefail

IN_APK="${1:?用法: scripts/check_signing.sh <apk> [output.apk]}"
OUT_APK="${2:-${IN_APK%.apk}-signed.apk}"
BT="${ANDROID_HOME:-$HOME/Android/Sdk}/build-tools/34.0.0"
TOOL_PATH="$PATH"
if [ -d "$BT" ]; then
  TOOL_PATH="$BT:$TOOL_PATH"
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
KS="$TMP/printbridge-temp.jks"
PASS="printbridge-ci-temp"

keytool -genkeypair -keystore "$KS" -storepass "$PASS" -keypass "$PASS" -alias printbridge \
  -keyalg RSA -keysize 2048 -validity 10000 \
  -dname "CN=PrintBridge CI Temporary, OU=PrintBridge, O=PrintBridge, L=Local, ST=Local, C=CN" >/dev/null 2>&1

PATH="$TOOL_PATH"
zipalign -f -p 4 "$IN_APK" "$TMP/aligned.apk"
apksigner sign --ks "$KS" --ks-pass "pass:$PASS" --ks-key-alias printbridge --key-pass "pass:$PASS" \
  --out "$OUT_APK" "$TMP/aligned.apk"
apksigner verify --verbose --print-certs "$OUT_APK"
echo "已签名并校验通过：$OUT_APK"
