# -*- coding: utf-8 -*-
"""PrintBridge 电脑端端到端自测（纯标准库，无第三方依赖）。

流程：启动真实 HTTP/UDP 服务子进程 -> ping -> 错配对码 403 -> 正确配对得 token
-> 取打印机 -> 上传文件打印（虚拟提交，打印机列表来自真实 Windows）-> 查任务记录。
CI 中通过 --virtual-print 使用虚拟打印后端；--printer 指定 Microsoft Print to PDF。

用法：
    python tests/selftest.py
    python tests/selftest.py --printer "Microsoft Print to PDF" -v
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
PC_DIR = ROOT / "pc"
if str(PC_DIR) not in sys.path:
    sys.path.insert(0, str(PC_DIR))

from printbridge.config import UDP_PORT  # noqa: E402

DISCOVERY_MAGIC = b"PRINTBRIDGE_DISCOVER_V1"


class SelfTestError(RuntimeError):
    pass


class Checker:
    def __init__(self, verbose: bool = False):
        self.verbose = verbose
        self.passed = 0

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"[PASS] {name}" + (f" — {detail}" if (detail and self.verbose) else ""), flush=True)
            return
        print(f"[FAIL] {name}" + (f" — {detail}" if detail else ""), flush=True)
        raise SelfTestError(f"{name}: {detail}")

    def info(self, text: str) -> None:
        print(f"[INFO] {text}", flush=True)


def free_tcp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def pick_udp_port() -> int:
    """优先用标准发现端口 45679；被占用时退回临时端口，保证测试不因环境失败。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("0.0.0.0", UDP_PORT))
        return UDP_PORT
    except OSError:
        pass
    finally:
        sock.close()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def encode_header(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def http_call(
    port: int,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    timeout: float = 20.0,
) -> Tuple[int, Dict[str, Any], bytes, Dict[str, str]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        status = resp.status
    finally:
        conn.close()
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, ValueError):
        data = {}
    return status, data, raw, resp_headers


def http_headers_only(
    port: int,
    method: str,
    path: str,
    headers: Dict[str, str],
    timeout: float = 15.0,
) -> Tuple[int, Dict[str, Any], bytes]:
    """只发送请求头、不发送请求体，用于验证服务端在读体前就拒绝大文件/非法类型。"""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.putrequest(method, path, skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, str(value))
        conn.endheaders()
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status
    finally:
        conn.close()
    try:
        data = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, ValueError):
        data = {}
    return status, data, raw


def is_cn_error(data: Dict[str, Any]) -> bool:
    err = data.get("error")
    return data.get("ok") is False and isinstance(err, str) and any("\u4e00" <= ch <= "\u9fff" for ch in err)


def start_server(port: int, udp_port: int, data_dir: Path, expected_printer: str) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(PC_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [
        sys.executable,
        "-m",
        "printbridge.server",
        "--headless",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--udp-port",
        str(udp_port),
        "--data-dir",
        str(data_dir),
        "--virtual-print",
    ]
    if expected_printer:
        cmd += ["--expected-printer", expected_printer]
    creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    proc = subprocess.Popen(
        cmd,
        cwd=str(PC_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )
    deadline = time.time() + 35.0
    last_error = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            output = proc.stdout.read() if proc.stdout else ""
            raise SelfTestError(f"服务进程提前退出（退出码 {proc.returncode}）：\n{output}")
        try:
            status, data, _, _ = http_call(port, "GET", "/api/ping", timeout=2.0)
            if status == 200 and data.get("ok"):
                return proc
            last_error = f"HTTP {status} {data}"
        except (OSError, http.client.HTTPException) as exc:
            last_error = repr(exc)
        time.sleep(0.3)
    try:
        proc.terminate()
    except Exception:
        pass
    output = ""
    try:
        output = proc.communicate(timeout=5)[0]
    except Exception:
        pass
    raise SelfTestError(f"等待服务启动超时：{last_error}\n{output}")


def stop_server(proc: Optional[subprocess.Popen]) -> str:
    if proc is None:
        return ""
    output = ""
    try:
        if proc.poll() is None:
            proc.terminate()
        try:
            output = proc.communicate(timeout=8)[0] or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            output = proc.communicate(timeout=5)[0] or ""
    except Exception:
        pass
    return output


def run_selftest(args: argparse.Namespace) -> int:
    c = Checker(verbose=args.verbose)
    port = args.port or free_tcp_port()
    udp_port = args.udp_port or pick_udp_port()
    tmp_root = Path(tempfile.mkdtemp(prefix="pb_selftest_"))
    data_dir = tmp_root / "data"
    proc: Optional[subprocess.Popen] = None
    ok = False
    printer = ""
    try:
        c.info(f"临时数据目录：{data_dir}")
        c.info(f"HTTP 端口：{port}，UDP 发现端口：{udp_port}")
        proc = start_server(port, udp_port, data_dir, args.printer or "")

        # ---------------------------------------------------------- 1. ping
        status, data, raw, headers = http_call(port, "GET", "/api/ping")
        c.check("GET /api/ping 返回 200", status == 200, f"status={status} body={raw[:200]!r}")
        c.check(
            "ping 返回服务名/版本/配对要求",
            data.get("ok") is True
            and data.get("service") == "PrintBridge"
            and bool(data.get("version"))
            and data.get("pair_required") is True,
            str(data),
        )
        c.check("ping 不泄露配对码", "pair_code" not in data and "code" not in data, str(data))

        cfg_path = data_dir / "config.json"
        for _ in range(30):
            if cfg_path.exists():
                break
            time.sleep(0.1)
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        pair_code = str(cfg["pair_code"])
        c.check("配对码为 6 位数字并已持久化", len(pair_code) == 6 and pair_code.isdigit(), pair_code)

        # ---------------------------------------------------------- 2. 网页测试页
        status, _, html, headers = http_call(port, "GET", "/")
        c.check("GET / 返回网页测试页", status == 200 and "text/html" in headers.get("content-type", ""), f"status={status}")
        c.check("测试页含中文标题", "PrintBridge 打印助手".encode("utf-8") in html, f"len={len(html)}")

        # ---------------------------------------------------------- 3. 错误配对码 -> 403
        wrong_code = "000000" if pair_code != "000000" else "111111"
        status, data, raw, _ = http_call(
            port,
            "POST",
            "/api/pair",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"code": wrong_code, "device": "自测脚本"}).encode("utf-8"),
        )
        c.check("错误配对码返回 403", status == 403, f"status={status} body={raw[:200]!r}")
        c.check("错误配对码返回中文 error 且 ok=false", is_cn_error(data) and "配对码" in data.get("error", ""), str(data))

        # ---------------------------------------------------------- 4. 正确配对 -> token
        status, data, raw, _ = http_call(
            port,
            "POST",
            "/api/pair",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"code": pair_code, "device": "自测脚本 手机 (Android 14)"}).encode("utf-8"),
        )
        c.check("正确配对码返回 200", status == 200, f"status={status} body={raw[:200]!r}")
        token = str(data.get("token", ""))
        c.check("token 为 32 字节随机 hex（64 位）", len(token) == 64 and all(ch in "0123456789abcdef" for ch in token), token[:12] + "...")

        # ---------------------------------------------------------- 5. 鉴权
        status, data, _, _ = http_call(port, "GET", "/api/printers")
        c.check("无 token 访问 /api/printers 返回 401", status == 401 and is_cn_error(data), f"status={status} {data}")
        status, data, _, _ = http_call(port, "GET", "/api/printers", headers={"X-Token": "f" * 64})
        c.check("错误 token 访问 /api/printers 返回 401", status == 401 and is_cn_error(data), f"status={status} {data}")

        # ---------------------------------------------------------- 6. 取打印机
        status, data, raw, _ = http_call(port, "GET", "/api/printers", headers={"X-Token": token})
        c.check("GET /api/printers 返回 200", status == 200 and data.get("ok") is True, f"status={status} body={raw[:200]!r}")
        printers = data.get("printers") or []
        names = [str(p.get("name", "")) for p in printers]
        c.info("系统已安装打印机：" + ("、".join(f"{p.get('name')}{'（默认）' if p.get('default') else ''}" for p in printers) or "（空）"))
        c.check("读取到至少一台系统打印机", len(printers) >= 1, f"printers={names}")
        c.check(
            "打印机条目包含名称/是否默认/状态",
            all(isinstance(p.get("name"), str) and isinstance(p.get("default"), bool) and bool(p.get("status")) for p in printers),
            str(printers),
        )
        status, data_fresh, raw_fresh, _ = http_call(port, "GET", "/api/printers?fresh=1", headers={"X-Token": token})
        c.check(
            "GET /api/printers?fresh=1 跳过缓存重新枚举并返回 200",
            status == 200 and data_fresh.get("ok") is True and isinstance(data_fresh.get("printers"), list),
            f"status={status} body={raw_fresh[:200]!r}",
        )

        if args.printer:
            c.check(
                f"存在指定打印机：{args.printer}",
                args.printer in names,
                f"已安装：{names}",
            )
            printer = args.printer
        elif "Microsoft Print to PDF" in names:
            printer = "Microsoft Print to PDF"
        elif data.get("default_printer") in names:
            printer = str(data["default_printer"])
        else:
            printer = names[0]
        c.info(f"自测选用打印机：{printer}")

        # ---------------------------------------------------------- 7. 初始任务记录为空
        status, data, _, _ = http_call(port, "GET", "/api/jobs", headers={"X-Token": token})
        c.check("GET /api/jobs 初始返回空列表", status == 200 and data.get("jobs") == [], str(data))

        # ---------------------------------------------------------- 8. 拒绝场景（读体前拒绝）
        status, data, _ = http_headers_only(
            port,
            "POST",
            "/api/print",
            {
                "X-Token": token,
                "X-File-Name": encode_header("病毒 程序.exe"),
                "X-Copies": "1",
                "Content-Length": "4",
            },
        )
        c.check("不支持的类型返回 415", status == 415 and is_cn_error(data) and "不支持" in data.get("error", ""), f"status={status} {data}")

        status, data, _ = http_headers_only(
            port,
            "POST",
            "/api/print",
            {
                "X-Token": token,
                "X-File-Name": encode_header("报告.pdf"),
                "X-Printer": encode_header("不存在的打印机"),
                "X-Copies": "1",
                "Content-Length": "4",
            },
        )
        c.check("打印机不存在返回 404", status == 404 and is_cn_error(data) and "打印机不存在" in data.get("error", ""), f"status={status} {data}")

        status, data, _ = http_headers_only(
            port,
            "POST",
            "/api/print",
            {
                "X-Token": token,
                "X-File-Name": encode_header("超大 文件.pdf"),
                "X-Printer": encode_header(printer),
                "X-Copies": "1",
                "Content-Length": str(200 * 1024 * 1024),
            },
        )
        c.check(
            "200MB 文件返回 413",
            status == 413 and is_cn_error(data) and "文件过大" in data.get("error", "") and "100MB" in data.get("error", ""),
            f"status={status} {data}",
        )

        status, data, _ = http_headers_only(
            port,
            "POST",
            "/api/print",
            {
                "X-Token": token,
                "X-File-Name": encode_header("报告.pdf"),
                "X-Printer": encode_header(printer),
                "X-Copies": "0",
                "Content-Length": "4",
            },
        )
        c.check("份数超出 1~9 返回 400", status == 400 and is_cn_error(data), f"status={status} {data}")

        # ---------------------------------------------------------- 9. 上传打印（中文/空格/括号，2 份）
        filename1 = "季度 报告 (最终版).pdf"
        payload1 = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
        status, data, raw, _ = http_call(
            port,
            "POST",
            "/api/print",
            headers={
                "X-Token": token,
                "X-File-Name": encode_header(filename1),
                "X-Printer": encode_header(printer),
                "X-Copies": "2",
                "Content-Type": "application/octet-stream",
            },
            body=payload1,
        )
        c.check("上传打印返回 200", status == 200 and data.get("ok") is True, f"status={status} body={raw[:300]!r}")
        c.check("打印返回 taskId", bool(data.get("taskId")), str(data.get("taskId")))
        c.check("中文/空格/括号文件名原样保留", data.get("filename") == filename1, str(data.get("filename")))
        c.check("打印返回的打印机正确", data.get("printer") == printer, str(data.get("printer")))
        c.check("打印返回份数为 2", data.get("copies") == 2, str(data.get("copies")))
        c.check("打印消息为已提交打印队列", "已提交打印队列" in str(data.get("message", "")), str(data.get("message")))
        task1 = str(data.get("taskId", ""))
        spool1 = data_dir / "spool" / f"{task1}_{filename1}"
        c.check("上传内容已完整落盘到 spool", spool1.exists() and spool1.read_bytes() == payload1, str(spool1))
        c.check("spool 中无残留 .part 文件", not any(p.name.endswith(".part") for p in (data_dir / "spool").iterdir()), "")

        # ---------------------------------------------------------- 10. 路径穿越文件名清洗
        filename2_raw = "..\\..\\季度 总结 (1).txt"
        filename2_expected = "季度 总结 (1).txt"
        payload2 = "打印测试：中文、空格、括号、路径穿越防护。\n".encode("utf-8")
        status, data, raw, _ = http_call(
            port,
            "POST",
            "/api/print",
            headers={
                "X-Token": token,
                "X-File-Name": encode_header(filename2_raw),
                "X-Printer": encode_header(printer),
                "X-Copies": "1",
            },
            body=payload2,
        )
        c.check("路径穿越文件名的上传返回 200", status == 200 and data.get("ok") is True, f"status={status} body={raw[:300]!r}")
        c.check("路径穿越被清洗，中文与括号保留", data.get("filename") == filename2_expected, str(data.get("filename")))
        task2 = str(data.get("taskId", ""))
        spool2 = data_dir / "spool" / f"{task2}_{filename2_expected}"
        c.check("清洗后的文件保存在 spool 内", spool2.exists() and spool2.read_bytes() == payload2, str(spool2))
        c.check("spool 目录外未被写入穿越文件", not (tmp_root / "季度 总结 (1).txt").exists() and not (data_dir / "季度 总结 (1).txt").exists(), "")
        c.check("spool 中所有文件都是普通安全文件名", all(".." not in p.name and "/" not in p.name and "\\" not in p.name for p in (data_dir / "spool").iterdir()), "")

        # ---------------------------------------------------------- 11. 扩展名大小写不敏感
        filename3 = "发票 2026 (3月).PDF"
        status, data, raw, _ = http_call(
            port,
            "POST",
            "/api/print",
            headers={
                "X-Token": token,
                "X-File-Name": encode_header(filename3),
                "X-Printer": encode_header(printer),
                "X-Copies": "1",
            },
            body=b"%PDF-1.4\n%%EOF\n",
        )
        c.check("大写扩展名 .PDF 正常打印", status == 200 and data.get("ok") is True and data.get("filename") == filename3, f"status={status} body={raw[:200]!r}")
        task3 = str(data.get("taskId", ""))

        # ---------------------------------------------------------- 12. 查任务记录
        status, data, raw, _ = http_call(port, "GET", "/api/jobs", headers={"X-Token": token})
        jobs: List[Dict[str, Any]] = data.get("jobs") or []
        c.check("GET /api/jobs 返回 200", status == 200 and data.get("ok") is True, f"status={status} body={raw[:200]!r}")
        c.check("任务记录包含 3 条打印记录", len(jobs) == 3, f"len={len(jobs)}")
        if jobs:
            c.check("最新任务排在最前", jobs[0].get("task_id") == task3, f"first={jobs[0].get('task_id')} expect={task3}")
            c.check(
                "任务记录字段完整",
                all(k in jobs[0] for k in ("task_id", "filename", "printer", "copies", "time", "ok", "result")),
                str(jobs[0]),
            )
            c.check("任务记录内容正确", jobs[0].get("filename") == filename3 and jobs[0].get("printer") == printer and jobs[0].get("ok") is True and "已提交打印队列" in str(jobs[0].get("result")), str(jobs[0]))
            by_id = {str(j.get("task_id")): j for j in jobs}
            c.check("2 份打印记录 ok=true 且份数为 2", by_id.get(task1, {}).get("ok") is True and by_id.get(task1, {}).get("copies") == 2, str(by_id.get(task1)))
            c.check("路径穿越任务记录文件名已清洗", by_id.get(task2, {}).get("filename") == filename2_expected, str(by_id.get(task2)))

        # ---------------------------------------------------------- 13. UDP 自动发现
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.settimeout(3.0)
        try:
            udp.sendto(DISCOVERY_MAGIC, ("127.0.0.1", udp_port))
            reply, _addr = udp.recvfrom(4096)
            info = json.loads(reply.decode("utf-8"))
        finally:
            udp.close()
        c.check("UDP 45679/测试端口 收到发现响应", isinstance(info, dict), str(info))
        c.check(
            "UDP 响应包含服务名与正确 HTTP 端口",
            info.get("service") == "PrintBridge" and int(info.get("http_port", -1)) == port,
            str(info),
        )
        c.check("UDP 响应不包含配对码", "pair_code" not in info and "code" not in info, str(info))

        # ---------------------------------------------------------- 14. 日志落盘
        log_file = data_dir / "logs" / "printbridge.log"
        c.check("日志文件已生成", log_file.exists() and log_file.stat().st_size > 0, str(log_file))

        ok = True
        print(f"[RESULT] 自测全部通过：{c.passed} 项检查", flush=True)
        return 0
    except SelfTestError as exc:
        print(f"[RESULT] 自测失败：{exc}", flush=True)
        return 1
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        print(f"[RESULT] 自测异常：{type(exc).__name__}: {exc}", flush=True)
        return 1
    finally:
        output = stop_server(proc)
        if output:
            print("--- 电脑端服务日志（尾部）---", flush=True)
            for line in output.strip().splitlines()[-25:]:
                print("  " + line, flush=True)
        shutil.rmtree(tmp_root, ignore_errors=True)
        if ok:
            print("[DONE] 服务已停止，临时数据已清理。", flush=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PrintBridge 电脑端端到端自测")
    parser.add_argument("--printer", default="", help="指定必须使用的打印机名称（CI 用 Microsoft Print to PDF）")
    parser.add_argument("--port", type=int, default=0, help="HTTP 端口，默认自动选择空闲端口")
    parser.add_argument("--udp-port", type=int, default=0, help="UDP 端口，默认 45679（被占用则自动选择）")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    return run_selftest(args)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    raise SystemExit(main())
