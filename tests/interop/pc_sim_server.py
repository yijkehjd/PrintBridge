#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""云端互通验证用的「电脑端模拟服务」。

复用 pc/printbridge 里真实的 PrintBridge 服务端实现（HTTP API、UDP 发现、鉴权、
流式落盘、配对码/token、任务记录），只把「调用 Windows 打印」这一层换成
SimPrintBackend，以便在没有 Windows 和实体打印机的 Linux 运行器上验证手机端 APK：

  - 两台虚拟打印机：
      模拟激光打印机 MFP（默认，提交成功 -> 「已提交打印队列（模拟打印后端提交）」）
      模拟喷墨打印机（离线，提交必然失败 -> 返回模拟的 Windows 系统错误原文）
  - 记录每次提交的文件名、大小、SHA256、份数、打印机，供测试断言。

另在 127.0.0.1:8799 提供仅测试用的控制接口：
  GET  /state           查看配对次数、提交记录、任务列表、打印机
  POST /revoke-tokens   清空 token（保留配对码），用于验证手机端 401 自动重配
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import signal
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
PC_DIR = ROOT / "pc"
if str(PC_DIR) not in sys.path:
    sys.path.insert(0, str(PC_DIR))

from printbridge.config import DataStore, UDP_PORT  # noqa: E402
from printbridge.printers import PrinterInfo, PrintOutcome  # noqa: E402
from printbridge.server import PrintBridgeService  # noqa: E402

DEFAULT_PRINTER = "模拟激光打印机 MFP"
FAIL_PRINTER = "模拟喷墨打印机"
SIM_FAIL_MESSAGE = (
    "调用系统打印接口（printto）失败（错误码 1801）：打印机名称无效。"
    "（这是模拟服务返回的 Windows 系统错误原文）"
)


class SimPrintBackend:
    """与 WindowsPrintBackend 同接口的模拟打印后端。"""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.submissions: List[Dict[str, Any]] = []
        self._printers: List[Tuple[str, bool, str]] = [
            (DEFAULT_PRINTER, True, "就绪"),
            (FAIL_PRINTER, False, "离线"),
        ]
        self.fail_printer = FAIL_PRINTER
        self.hidden: set = set()

    def list_printers(self, timeout: float = 20.0) -> Tuple[str, List[PrinterInfo]]:
        with self.lock:
            items = [
                PrinterInfo(name=n, is_default=d, status=s, driver="Sim Driver")
                for (n, d, s) in self._printers
                if n not in self.hidden
            ]
            default = next((p.name for p in items if p.is_default), "")
            return default, items

    def print_file(self, path: str, printer: str, copies: int = 1) -> PrintOutcome:
        copies = max(1, min(9, int(copies)))
        default, items = self.list_printers()
        names = [p.name for p in items]
        target = printer or default
        if not target:
            return PrintOutcome(False, "电脑端未设置默认打印机，请在 Windows 设置中选择默认打印机", "sim")
        if target not in names:
            return PrintOutcome(False, f"打印机不存在：{target}", "sim")
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            return PrintOutcome(False, f"读取待打印文件失败：{exc}", "sim")
        record = {
            "filename": os.path.basename(path),
            "printer": target,
            "copies": copies,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "is_default": target == default,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        with self.lock:
            self.submissions.append(record)
        if target == self.fail_printer:
            return PrintOutcome(False, SIM_FAIL_MESSAGE, "printto")
        note = "模拟打印后端提交"
        if copies > 1:
            note += f"，共 {copies} 份"
        return PrintOutcome(True, f"已提交打印队列（{note}）", "sim")


class State:
    def __init__(self, store: DataStore, backend: SimPrintBackend) -> None:
        self.store = store
        self.backend = backend
        self.lock = threading.Lock()
        self.pair_ok = 0
        self.pair_fail = 0
        self.pair_devices: List[Dict[str, Any]] = []
        self.revocations = 0

    def as_dict(self) -> Dict[str, Any]:
        with self.lock, self.backend.lock:
            default, printers = self.backend.list_printers()
            return {
                "ok": True,
                "pair_code": self.store.pair_code,
                "pair_ok": self.pair_ok,
                "pair_fail": self.pair_fail,
                "pair_devices": list(self.pair_devices),
                "revocations": self.revocations,
                "submissions": list(self.backend.submissions),
                "default_printer": default,
                "printers": [p.as_dict() for p in printers],
                "hidden": sorted(self.backend.hidden),
                "jobs": self.store.recent_jobs(20),
            }


class ControlHandler(BaseHTTPRequestHandler):
    state: State  # type: ignore[assignment]
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # 静音
        return

    def _json(self, code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        if path == "/state":
            self._json(200, self.state.as_dict())
            return
        if path == "/ping":
            self._json(200, {"ok": True})
            return
        self._json(404, {"ok": False, "error": "unknown"})

    def do_POST(self) -> None:  # noqa: N802
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        query = urllib.parse.parse_qs(parts.query)
        if path == "/revoke-tokens":
            self.state.store.revoke_tokens()
            with self.state.lock:
                self.state.revocations += 1
            self._json(200, {"ok": True, "revoked": True})
            return
        if path == "/hide-printer":
            name = (query.get("name") or [""])[0]
            if not name:
                self._json(400, {"ok": False, "error": "missing name"})
                return
            with self.state.backend.lock:
                self.state.backend.hidden.add(name)
                hidden = sorted(self.state.backend.hidden)
            self._json(200, {"ok": True, "hidden": hidden})
            return
        if path == "/show-all":
            with self.state.backend.lock:
                self.state.backend.hidden.clear()
            self._json(200, {"ok": True, "hidden": []})
            return
        self._json(404, {"ok": False, "error": "unknown"})


def main() -> int:
    parser = argparse.ArgumentParser(description="PrintBridge 互通测试：电脑端模拟服务（真实服务端代码 + 模拟打印后端）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--udp-port", type=int, default=UDP_PORT)
    parser.add_argument("--control-port", type=int, default=8799)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--pair-code", default="246810")
    parser.add_argument("--no-udp", action="store_true")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    logger = logging.getLogger("printbridge")

    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = data_dir / "config.json"
    if not cfg_path.exists():
        cfg_path.write_text(
            json.dumps({"port": args.port, "pair_code": args.pair_code}, ensure_ascii=False), encoding="utf-8"
        )

    store = DataStore(data_dir, port_override=args.port)
    backend = SimPrintBackend()
    state = State(store, backend)

    original_pair = store.pair

    def tracked_pair(code: str, device: str) -> Tuple[bool, Optional[str]]:
        ok, token = original_pair(code, device)
        with state.lock:
            if ok:
                state.pair_ok += 1
            else:
                state.pair_fail += 1
            state.pair_devices.append({"ok": ok, "device": device, "time": time.strftime("%H:%M:%S")})
        logger.info("配对%s：device=%s", "成功" if ok else "失败（配对码错误）", device)
        return ok, token

    store.pair = tracked_pair  # type: ignore[method-assign]

    service = PrintBridgeService(
        store=store,
        backend=backend,
        host="0.0.0.0",
        port=args.port,
        udp_port=args.udp_port,
        enable_udp=not args.no_udp,
        logger=logger,
    )
    try:
        service.start()
    except Exception as exc:  # PortInUseError 等
        print(f"SIM_PC_ERROR {exc}", flush=True)
        return 2

    ctl = ThreadingHTTPServer(("127.0.0.1", args.control_port), ControlHandler)
    ctl.daemon_threads = True
    ControlHandler.state = state
    threading.Thread(target=ctl.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True, name="control").start()

    stop = threading.Event()

    def _on_signal(signum, frame):  # noqa: ARG001
        stop.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except Exception:
                pass

    print(
        f"SIM_PC_READY http={service.http_port} udp={service.udp_port} udp_ok={int(service.udp_ok)} "
        f"control={args.control_port} pair_code={store.pair_code} data_dir={data_dir}",
        flush=True,
    )
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        ctl.shutdown()
        ctl.server_close()
        service.stop()
    print("SIM_PC_STOPPED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
