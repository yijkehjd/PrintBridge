# -*- coding: utf-8 -*-
"""局域网 HTTP 打印服务 + UDP 自动发现响应。"""
from __future__ import annotations

import argparse
import http.server
import json
import logging
import os
import secrets
import signal
import socket
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import APP_NAME, VERSION
from .config import UDP_PORT, DataStore, resolve_data_dir
from .printers import (
    PrintOutcome,
    PrinterError,
    PrinterInfo,
    VirtualPrintBackend,
    WindowsPrintBackend,
)
from .utils import (
    ALLOWED_EXTS,
    file_ext,
    format_size,
    sanitize_filename,
    setup_logging,
    unsupported_type_message,
)
from .web import INDEX_HTML

MAX_UPLOAD = 100 * 1024 * 1024  # 100 MB
DISCOVERY_MAGIC = b"PRINTBRIDGE_DISCOVER"
AUTH_ERROR = "未配对或配对已失效，请重新输入电脑端显示的 6 位配对码"


class ApiError(Exception):
    def __init__(self, status: int, message: str, close: bool = False, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.close = close
        self.extra = extra or {}


class PortInUseError(RuntimeError):
    pass


class DiscoveryResponder(threading.Thread):
    """监听 UDP 45679，收到发现请求时回复服务名、端口等（不包含配对码）。"""

    def __init__(self, service: "PrintBridgeService", host: str = "0.0.0.0", port: int = UDP_PORT):
        super().__init__(name="udp-discovery", daemon=True)
        self.service = service
        self.host = host
        self.port = int(port)
        self.ready = threading.Event()
        self.error: Optional[str] = None
        self._stop_event = threading.Event()
        self._sock: Optional[socket.socket] = None

    def run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            sock.settimeout(0.4)
            self._sock = sock
            self.ready.set()
        except OSError as exc:
            self.error = str(exc)
            self.ready.set()
            return

        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if data.strip().upper().startswith(DISCOVERY_MAGIC):
                try:
                    payload = json.dumps(self.service.discovery_payload(), ensure_ascii=False).encode("utf-8")
                    sock.sendto(payload, addr)
                except Exception:
                    continue
        try:
            sock.close()
        except OSError:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        try:
            if self._sock is not None:
                self._sock.close()
        except OSError:
            pass


class PrintBridgeHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32
    # Windows 上不复用地址，确保端口被占用时能立即发现并提示
    allow_reuse_address = os.name != "nt"

    def __init__(self, server_address, handler_cls, service: "PrintBridgeService"):
        self.service = service
        self.logger = service.logger
        super().__init__(server_address, handler_cls)


class PrintBridgeService:
    def __init__(
        self,
        store: DataStore,
        backend: Any = None,
        host: str = "0.0.0.0",
        port: Optional[int] = None,
        udp_port: int = UDP_PORT,
        enable_udp: bool = True,
        logger: Optional[logging.Logger] = None,
    ):
        self.store = store
        self.backend = backend or WindowsPrintBackend()
        self.host = host
        self.requested_port = port
        self.udp_port = int(udp_port)
        self.enable_udp = enable_udp
        self.logger = logger or logging.getLogger("printbridge")
        self.httpd: Optional[PrintBridgeHTTPServer] = None
        self.http_port: Optional[int] = None
        self._http_thread: Optional[threading.Thread] = None
        self.udp: Optional[DiscoveryResponder] = None
        self.udp_ok = False
        self.udp_error = ""
        self._printer_lock = threading.Lock()
        self._printer_cache: Optional[Tuple[float, str, List[PrinterInfo]]] = None
        self._running = False

    # ------------------------------------------------------------------ start
    def start_http(self) -> None:
        port = int(self.requested_port if self.requested_port is not None else self.store.port)
        try:
            httpd = PrintBridgeHTTPServer((self.host, port), PrintRequestHandler, self)
        except OSError as exc:
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            if code in (48, 98, 10013, 10048):
                raise PortInUseError(
                    f"端口 {port} 已被占用，服务无法启动。请关闭占用该端口的程序，"
                    f"或修改 {self.store.config_path} 中的 port（例如 8766）后重启；"
                    "修改端口后手机可手动填写 电脑IP:新端口，自动发现也会自动返回新端口。"
                ) from exc
            raise
        self.httpd = httpd
        self.http_port = int(httpd.server_address[1])
        self._http_thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, name="http-server", daemon=True
        )
        self._http_thread.start()
        self._running = True
        self.logger.info("HTTP 服务已启动：http://%s:%s/", self.host, self.http_port)

    def start_udp(self) -> None:
        if not self.enable_udp:
            self.udp_ok = False
            self.udp_error = "已禁用"
            return
        self.udp = DiscoveryResponder(self, host="0.0.0.0", port=self.udp_port)
        self.udp.start()
        self.udp.ready.wait(2.0)
        if self.udp.error:
            self.udp_ok = False
            self.udp_error = self.udp.error
            self.logger.warning("UDP 自动发现端口 %s 绑定失败：%s（不影响手动填 IP 打印）", self.udp_port, self.udp.error)
        else:
            self.udp_ok = True
            self.logger.info("UDP 自动发现已监听：%s", self.udp_port)

    def start(self) -> None:
        self.start_http()
        self.start_udp()

    def stop(self) -> None:
        if self.udp is not None:
            self.udp.stop()
            if self.udp.is_alive():
                self.udp.join(timeout=1.5)
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
            except Exception:
                pass
            try:
                self.httpd.server_close()
            except Exception:
                pass
        if self._http_thread is not None and self._http_thread.is_alive():
            self._http_thread.join(timeout=2.0)
        self._running = False
        self.logger.info("服务已停止")

    @property
    def running(self) -> bool:
        return bool(self._running and self.httpd is not None)

    def discovery_payload(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "service": APP_NAME,
            "version": VERSION,
            "name": socket.gethostname(),
            "http_port": int(self.http_port or self.requested_port or self.store.port),
            "udp_port": self.udp_port,
            "pair_required": True,
        }

    # --------------------------------------------------------------- printers
    def get_printers(self, force: bool = False, ttl: float = 4.0) -> Tuple[str, List[PrinterInfo]]:
        with self._printer_lock:
            now = time.time()
            if not force and self._printer_cache is not None and now - self._printer_cache[0] < ttl:
                _, default, printers = self._printer_cache
                return default, [PrinterInfo(p.name, p.is_default, p.status, p.driver) for p in printers]
            default, printers = self.backend.list_printers()
            self._printer_cache = (now, default, [PrinterInfo(p.name, p.is_default, p.status, p.driver) for p in printers])
            return default, printers

    def invalidate_printer_cache(self) -> None:
        with self._printer_lock:
            self._printer_cache = None


class PrintRequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"PrintBridge/{VERSION}"
    sys_version = ""
    server: PrintBridgeHTTPServer

    # ---------------------------------------------------------------- helpers
    @property
    def service(self) -> PrintBridgeService:
        return self.server.service

    @property
    def store(self) -> DataStore:
        return self.server.service.store

    @property
    def logger(self) -> logging.Logger:
        return self.server.logger

    def address_string(self) -> str:  # 避免反向 DNS 拖慢请求
        return str(self.client_address[0])

    def log_message(self, fmt: str, *args: Any) -> None:
        try:
            self.logger.info("%s %s", self.address_string(), fmt % args)
        except Exception:
            pass

    def _send(self, status: int, body: bytes, content_type: str, close: bool = False) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _send_json(self, status: int, payload: Dict[str, Any], close: bool = False) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", close=close)

    def _error(self, status: int, message: str, close: bool = False, extra: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"ok": False, "error": message}
        if extra:
            payload.update(extra)
        self._send_json(status, payload, close=close)

    def _read_json_body(self, limit: int = 16384) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ApiError(411, "缺少 Content-Length 请求头")
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            raise ApiError(400, "Content-Length 无效")
        if length < 0:
            raise ApiError(400, "Content-Length 无效")
        if length > limit:
            raise ApiError(413, "请求体过大", close=True)
        data = self.rfile.read(length) if length else b""
        if len(data) != length:
            raise ApiError(400, "请求体不完整")
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "请求体不是有效的 JSON")
        if not isinstance(parsed, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return parsed

    def _require_token(self) -> str:
        token = (self.headers.get("X-Token") or "").strip()
        if not token or not self.store.verify_token(token):
            raise ApiError(401, AUTH_ERROR)
        return token

    @staticmethod
    def _unquote_header(value: Optional[str]) -> str:
        if not value:
            return ""
        try:
            return urllib.parse.unquote(value, encoding="utf-8", errors="replace")
        except Exception:
            return value

    # -------------------------------------------------------------------- GET
    def do_GET(self) -> None:  # noqa: N802
        try:
            path = urllib.parse.urlsplit(self.path).path
            if path in ("/", "/index.html"):
                self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if path == "/api/ping":
                self._handle_ping()
                return
            if path == "/api/printers":
                self._require_token()
                self._handle_printers()
                return
            if path == "/api/jobs":
                self._require_token()
                self._handle_jobs()
                return
            if path.startswith("/api/"):
                raise ApiError(404, "接口不存在")
            raise ApiError(404, "页面不存在")
        except ApiError as exc:
            self._error(exc.status, exc.message, close=exc.close, extra=exc.extra)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as exc:  # pragma: no cover - 兜底
            self.logger.exception("GET 处理异常")
            self._error(500, f"服务器内部错误：{type(exc).__name__}: {exc}")

    def _handle_ping(self) -> None:
        self._send_json(
            200,
            {
                "ok": True,
                "service": APP_NAME,
                "version": VERSION,
                "name": socket.gethostname(),
                "pair_required": True,
                "http_port": int(self.service.http_port or self.store.port),
            },
        )

    def _handle_printers(self) -> None:
        # ?fresh=1：跳过几秒钟的打印机列表缓存重新枚举（手机端上传前校验目标打印机时使用）
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        fresh = str(query.get("fresh", ["0"])[0]).lower() in ("1", "true", "yes")
        try:
            default, printers = self.service.get_printers(force=fresh)
        except Exception as exc:
            raise ApiError(500, f"读取系统打印机列表失败：{exc}")
        self._send_json(
            200,
            {
                "ok": True,
                "default_printer": default or "",
                "printers": [p.as_dict() for p in printers],
            },
        )

    def _handle_jobs(self) -> None:
        jobs = self.store.recent_jobs(20)
        self._send_json(200, {"ok": True, "jobs": jobs, "count": len(jobs)})

    # ------------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        try:
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/pair":
                self._handle_pair()
                return
            if path == "/api/print":
                self._handle_print()
                return
            if path.startswith("/api/"):
                raise ApiError(404, "接口不存在")
            raise ApiError(404, "页面不存在")
        except ApiError as exc:
            self._error(exc.status, exc.message, close=exc.close, extra=exc.extra)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as exc:  # pragma: no cover - 兜底
            self.logger.exception("POST 处理异常")
            self._error(500, f"服务器内部错误：{type(exc).__name__}: {exc}", close=True)

    def _handle_pair(self) -> None:
        data = self._read_json_body()
        code = str(data.get("code", "")).strip()
        device = str(data.get("device", "未知设备")).strip()[:80] or "未知设备"
        if not code:
            raise ApiError(400, "请提供电脑端显示的 6 位配对码")
        ok, token = self.store.pair(code, device)
        if not ok or not token:
            self.logger.info("配对失败：来自 %s 的配对码错误", self.address_string())
            raise ApiError(403, "配对码错误，请查看电脑端 PrintBridge 窗口显示的 6 位配对码")
        self.logger.info("配对成功：%s（%s）", device, self.address_string())
        self._send_json(
            200,
            {"ok": True, "token": token, "service": APP_NAME, "version": VERSION},
        )

    def _save_upload(self, task_id: str, filename: str, length: int) -> Path:
        final_path = self.store.spool_file_path(task_id, filename)
        part_path = final_path.with_name(final_path.name + ".part")
        spool_root = self.store.spool_dir.resolve()
        if spool_root not in final_path.resolve().parents:
            raise OSError("非法的保存路径")
        try:
            remaining = int(length)
            with open(part_path, "wb") as fp:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ConnectionAbortedError("客户端提前断开，上传未完成")
                    fp.write(chunk)
                    remaining -= len(chunk)
                fp.flush()
            os.replace(part_path, final_path)
            return final_path
        except Exception:
            try:
                part_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _handle_print(self) -> None:
        self._require_token()

        raw_name = self._unquote_header(self.headers.get("X-File-Name"))
        if not raw_name.strip():
            raise ApiError(400, "缺少文件名（X-File-Name 请求头）")
        filename = sanitize_filename(raw_name)
        ext = file_ext(filename)
        if ext not in ALLOWED_EXTS:
            raise ApiError(415, unsupported_type_message(ext), close=True)

        copies_text = (self.headers.get("X-Copies") or "1").strip()
        try:
            copies = int(copies_text)
        except ValueError:
            raise ApiError(400, "份数必须为 1~9 的整数", close=True)
        if copies < 1 or copies > 9:
            raise ApiError(400, "份数必须为 1~9 的整数", close=True)

        requested_printer = self._unquote_header(self.headers.get("X-Printer")).strip()
        if len(requested_printer) > 260:
            raise ApiError(400, "打印机名称过长", close=True)

        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(411, "缺少 Content-Length，无法接收文件", close=True)
        try:
            length = int(raw_length)
        except ValueError:
            raise ApiError(400, "Content-Length 无效", close=True)
        if length < 0:
            raise ApiError(400, "Content-Length 无效", close=True)
        if length > MAX_UPLOAD:
            raise ApiError(
                413,
                f"文件过大：{filename} 为 {format_size(length)}，超过 100MB 限制",
                close=True,
            )

        # 上传前先校验目标打印机，避免传完 100MB 才报错
        try:
            default, printers = self.service.get_printers(force=True)
        except Exception as exc:
            raise ApiError(500, f"读取系统打印机列表失败：{exc}", close=True)
        names = [p.name for p in printers]
        if requested_printer:
            if requested_printer not in names:
                raise ApiError(404, f"打印机不存在：{requested_printer}", close=True)
            target_printer = requested_printer
        else:
            if not default:
                raise ApiError(
                    404,
                    "电脑端未设置默认打印机：请在 Windows 设置中选择默认打印机，或在手机端指定一台打印机",
                    close=True,
                )
            target_printer = default

        task_id = datetime.now().strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(4)
        try:
            saved_path = self._save_upload(task_id, filename, length)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self.logger.warning("上传中断：%s（%s），已清理临时文件", filename, self.address_string())
            self.close_connection = True
            return
        except OSError as exc:
            message = f"保存上传文件失败：{exc}"
            self.store.add_job(task_id, filename, target_printer, copies, length, False, message)
            raise ApiError(500, message, close=True)

        try:
            try:
                outcome: PrintOutcome = self.service.backend.print_file(str(saved_path), target_printer, copies)
                if not isinstance(outcome, PrintOutcome):
                    outcome = PrintOutcome(bool(outcome), "已提交打印队列" if outcome else "打印失败")
            except Exception as exc:
                outcome = PrintOutcome(False, f"调用打印接口异常：{type(exc).__name__}: {exc}")
            self.store.add_job(
                task_id, filename, target_printer, copies, length, outcome.ok, outcome.message
            )
            if outcome.ok:
                self.logger.info(
                    "打印任务 %s 成功：%s -> %s x%s", task_id, filename, target_printer, copies
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "taskId": task_id,
                        "filename": filename,
                        "printer": target_printer,
                        "copies": copies,
                        "message": outcome.message,
                    },
                )
            else:
                self.logger.warning(
                    "打印任务 %s 失败：%s -> %s x%s：%s",
                    task_id, filename, target_printer, copies, outcome.message,
                )
                self._error(
                    500,
                    outcome.message,
                    extra={
                        "taskId": task_id,
                        "filename": filename,
                        "printer": target_printer,
                        "copies": copies,
                    },
                )
        finally:
            try:
                self.store.cleanup_spool(protect={str(saved_path)} if "saved_path" in locals() else None)
            except Exception:
                pass


# ---------------------------------------------------------------------- main
def run_headless(args: argparse.Namespace) -> int:
    # 窗口模式（PyInstaller --windowed）下 sys.stdout/stderr 可能为 None，先兜底
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except OSError:
                pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    data_dir = resolve_data_dir(args.data_dir)
    logger = setup_logging(data_dir, console=True)
    store = DataStore(data_dir, port_override=args.port)
    if args.udp_port is not None:
        udp_port = int(args.udp_port)
    else:
        udp_port = UDP_PORT
    backend: Any
    if args.virtual_print:
        backend = VirtualPrintBackend(expected_printer=args.expected_printer or "")
        logger.info("使用 CI 虚拟打印后端（仅校验并记录提交，不弹保存对话框）")
    else:
        backend = WindowsPrintBackend()
    service = PrintBridgeService(
        store=store,
        backend=backend,
        host=args.host,
        port=store.port,
        udp_port=udp_port,
        enable_udp=not args.no_udp,
        logger=logger,
    )
    try:
        service.start()
    except PortInUseError as exc:
        logger.error("%s", exc)
        print(f"PRINTBRIDGE_ERROR {exc}", flush=True)
        return 2
    except Exception as exc:
        logger.exception("服务启动失败")
        print(f"PRINTBRIDGE_ERROR 服务启动失败：{exc}", flush=True)
        return 3

    stop_event = threading.Event()

    def _handle_signal(signum, frame):  # noqa: ARG001
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except Exception:
                pass

    print(
        f"PRINTBRIDGE_READY port={service.http_port} udp_port={service.udp_port} "
        f"udp_ok={int(service.udp_ok)} data_dir={data_dir}",
        flush=True,
    )
    logger.info("PrintBridge %s 已就绪：HTTP %s，UDP %s（%s）", VERSION, service.http_port, service.udp_port, "可用" if service.udp_ok else "不可用")
    try:
        while not stop_event.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PrintBridge 电脑端服务（无界面模式）")
    parser.add_argument("--host", default="0.0.0.0", help="HTTP 监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=None, help="覆盖 HTTP 端口（会写入 config.json）")
    parser.add_argument("--udp-port", type=int, default=None, help="UDP 发现端口，默认 45679")
    parser.add_argument("--data-dir", default=None, help="数据目录，默认 程序目录/data")
    parser.add_argument("--no-udp", action="store_true", help="不启动 UDP 自动发现")
    parser.add_argument("--virtual-print", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--expected-printer", default="", help=argparse.SUPPRESS)
    parser.add_argument("--headless", action="store_true", help="无界面运行（测试/服务器模式）")
    args = parser.parse_args(argv)
    return run_headless(args)


if __name__ == "__main__":
    raise SystemExit(main())
