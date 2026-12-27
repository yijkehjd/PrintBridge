# -*- coding: utf-8 -*-
"""成品 PrintBridge.exe 冒烟测试（纯标准库）。

前提：PrintBridge.exe 已用 --headless --virtual-print 启动。
流程：读取 data-dir/config.json 中的配对码 -> 配对拿 token -> 取打印机 ->
上传中文文件名打印 1 份 -> 查任务记录确认成功。任何一步失败返回非 0。
"""
from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
import urllib.parse
from pathlib import Path


def call(port: int, method: str, path: str, headers=None, body=None, timeout: float = 20.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
    finally:
        conn.close()
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        data = {}
    return status, data, raw


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18999)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args()

    cfg_path = Path(args.data_dir) / "config.json"
    if not cfg_path.exists():
        print(f"[FAIL] 找不到配置文件：{cfg_path}")
        return 1
    code = str(json.loads(cfg_path.read_text(encoding="utf-8"))["pair_code"])

    status, data, raw = call(args.port, "GET", "/api/ping")
    if status != 200 or not data.get("ok") or data.get("service") != "PrintBridge":
        print(f"[FAIL] exe ping 失败：{status} {raw[:200]!r}")
        return 1
    print(f"[PASS] exe /api/ping -> {data.get('service')} v{data.get('version')}")

    status, data, raw = call(
        args.port,
        "POST",
        "/api/pair",
        headers={"Content-Type": "application/json"},
        body=json.dumps({"code": code, "device": "exe-smoke"}).encode("utf-8"),
    )
    token = str(data.get("token", ""))
    if status != 200 or len(token) != 64:
        print(f"[FAIL] exe 配对失败：{status} {raw[:200]!r}")
        return 1
    print("[PASS] exe 配对成功，拿到 64 位 token")

    status, data, raw = call(args.port, "GET", "/api/printers", headers={"X-Token": token})
    printers = data.get("printers") or []
    if status != 200 or not printers:
        print(f"[FAIL] exe 读取打印机失败：{status} {raw[:200]!r}")
        return 1
    names = [p.get("name", "") for p in printers]
    print(f"[PASS] exe 读取到 {len(printers)} 台系统打印机：{names}")

    target = "Microsoft Print to PDF" if "Microsoft Print to PDF" in names else (data.get("default_printer") or names[0])
    filename = "成品 冒烟 (中文 空格).txt"
    payload = "PrintBridge exe smoke test\n".encode("utf-8")
    status, data, raw = call(
        args.port,
        "POST",
        "/api/print",
        headers={
            "X-Token": token,
            "X-File-Name": urllib.parse.quote(filename, safe=""),
            "X-Printer": urllib.parse.quote(target, safe=""),
            "X-Copies": "1",
            "Content-Type": "application/octet-stream",
        },
        body=payload,
        timeout=30.0,
    )
    if status != 200 or not data.get("ok"):
        print(f"[FAIL] exe 打印调用失败：{status} {raw[:300]!r}")
        return 1
    if data.get("filename") != filename or data.get("printer") != target:
        print(f"[FAIL] exe 返回的文件名/打印机不符合预期：{data}")
        return 1
    print(f"[PASS] exe 打印调用成功：{data.get('taskId')} -> {target}：{data.get('message')}")

    deadline = time.time() + 10
    last = None
    while time.time() < deadline:
        status, data, raw = call(args.port, "GET", "/api/jobs", headers={"X-Token": token})
        jobs = data.get("jobs") or []
        if jobs:
            last = jobs[0]
            if last.get("ok") is True and last.get("filename") == filename and last.get("printer") == target:
                print(f"[PASS] exe 任务记录正确：{last.get('time')} {last.get('filename')} {last.get('copies')} 份 {last.get('result')}")
                print("[RESULT] PrintBridge.exe 冒烟测试全部通过")
                return 0
        time.sleep(0.3)
    print(f"[FAIL] exe 任务记录不符合预期：{last}")
    return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    raise SystemExit(main())
