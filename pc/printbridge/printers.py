# -*- coding: utf-8 -*-
"""Windows 打印能力封装。

- 打印机列表：PowerShell CIM (Win32_Printer) 查询，失败时回退 winspool。
- 默认打印机：ShellExecuteExW + "print" 动词。
- 指定非默认打印机：优先 "printto"；失败则临时 SetDefaultPrinterW 后 "print"，
  无论结果如何都恢复原默认打印机。
- 不使用任何打印机型号专用 SDK，全部走 Windows 已安装的驱动与文件关联。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .utils import clean_error_text, file_ext, no_handler_message

CREATE_NO_WINDOW = 0x08000000
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_FLAG_NO_UI = 0x00000400
SEE_MASK_NOASYNC = 0x00000100
SW_SHOWNORMAL = 1


class PrinterError(RuntimeError):
    """打印机枚举或打印失败。"""


@dataclass
class PrinterInfo:
    name: str
    is_default: bool = False
    status: str = "未知"
    driver: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "default": self.is_default,
            "status": self.status,
        }


@dataclass
class PrintOutcome:
    ok: bool
    message: str
    method: str = ""


@dataclass
class _SingleResult:
    ok: bool
    notes: List[str] = field(default_factory=list)
    error: str = ""
    method: str = ""


def _is_windows() -> bool:
    return os.name == "nt"


def format_win_error(code: int) -> str:
    """取 Windows 系统错误原文（中文系统为中文，英文系统为英文）。"""
    if not code:
        return "未知系统错误"
    msg = ""
    try:
        msg = ctypes.FormatError(int(code))
    except Exception:
        msg = ""
    msg = clean_error_text(msg)
    if not msg:
        msg = f"Windows 系统错误 {code}"
    return msg


def _map_printer_status(status_code: object, offline: bool) -> str:
    if offline:
        return "离线"
    mapping = {
        1: "其他",
        2: "未知",
        3: "就绪",
        4: "打印中",
        5: "预热中",
        6: "已停止",
        7: "离线",
    }
    try:
        return mapping.get(int(status_code), f"状态 {int(status_code)}")
    except (TypeError, ValueError):
        return "未知"


def _run_hidden(args: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    kwargs: Dict[str, object] = {
        "capture_output": True,
        "timeout": timeout,
        "check": False,
    }
    if _is_windows():
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run(list(args), **kwargs)


def _query_printers_powershell(timeout: float = 20.0) -> Tuple[str, List[PrinterInfo]]:
    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$items = @(Get-CimInstance Win32_Printer | Where-Object { $_.Name } | ForEach-Object {"
        " [PSCustomObject]@{ Name=[string]$_.Name; Default=[bool]$_.Default; "
        "PrinterStatus=[int]$_.PrinterStatus; WorkOffline=[bool]$_.WorkOffline; "
        "DriverName=[string]$_.DriverName } });"
        "if ($items.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject $items -Compress -Depth 3 }"
    )
    completed = _run_hidden(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        timeout=timeout,
    )
    stdout = (completed.stdout or b"").decode("utf-8", errors="replace").lstrip("\ufeff").strip()
    stderr = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
    if completed.returncode != 0 and not stdout:
        raise PrinterError(stderr or f"PowerShell 退出码 {completed.returncode}")
    if not stdout:
        # 没有任何打印机时，某些 PowerShell 版本不输出内容
        return "", []
    data = json.loads(stdout)
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise PrinterError("打印机列表返回格式异常")
    printers: List[PrinterInfo] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        if not name:
            continue
        is_default = bool(item.get("Default"))
        status = _map_printer_status(item.get("PrinterStatus"), bool(item.get("WorkOffline")))
        printers.append(
            PrinterInfo(
                name=name,
                is_default=is_default,
                status=status,
                driver=str(item.get("DriverName") or ""),
            )
        )
    default = next((p.name for p in printers if p.is_default), "")
    if not default:
        default = _get_default_printer_winspool()
        if default:
            for p in printers:
                p.is_default = p.name.casefold() == default.casefold()
    else:
        for p in printers:
            p.is_default = p.name.casefold() == default.casefold()
    printers.sort(key=lambda p: (not p.is_default, p.name.casefold()))
    return default, printers


def _get_default_printer_winspool() -> str:
    if not _is_windows():
        return ""
    try:
        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        fn = winspool.GetDefaultPrinterW
        fn.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
        fn.restype = ctypes.c_int
        size = ctypes.c_uint32(0)
        fn(None, ctypes.byref(size))
        if size.value <= 1:
            return ""
        buf = ctypes.create_unicode_buffer(size.value)
        if not fn(buf, ctypes.byref(size)):
            return ""
        return buf.value
    except Exception:
        return ""


def _enum_printers_winspool() -> Tuple[str, List[PrinterInfo]]:
    if not _is_windows():
        return "", []
    try:
        from ctypes import wintypes

        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        winspool.EnumPrintersW.argtypes = [
            wintypes.DWORD,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        winspool.EnumPrintersW.restype = wintypes.BOOL

        class PRINTER_INFO_4W(ctypes.Structure):
            _fields_ = [
                ("pPrinterName", wintypes.LPWSTR),
                ("pServerName", wintypes.LPWSTR),
                ("Attributes", wintypes.DWORD),
            ]

        flags = 2 | 4  # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        needed = wintypes.DWORD(0)
        returned = wintypes.DWORD(0)
        winspool.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(needed), ctypes.byref(returned))
        if needed.value == 0:
            return _get_default_printer_winspool(), []
        buffer = ctypes.create_string_buffer(needed.value)
        ok = winspool.EnumPrintersW(
            flags, None, 4, buffer, needed.value, ctypes.byref(needed), ctypes.byref(returned)
        )
        if not ok:
            raise PrinterError(f"EnumPrinters 失败：{format_win_error(ctypes.get_last_error())}")
        array = ctypes.cast(buffer, ctypes.POINTER(PRINTER_INFO_4W))
        default = _get_default_printer_winspool()
        result: List[PrinterInfo] = []
        for i in range(returned.value):
            name = str(array[i].pPrinterName or "").strip()
            if not name:
                continue
            result.append(
                PrinterInfo(
                    name=name,
                    is_default=bool(default) and name.casefold() == default.casefold(),
                    status="就绪",
                )
            )
        result.sort(key=lambda p: (not p.is_default, p.name.casefold()))
        return default, result
    except PrinterError:
        raise
    except Exception as exc:
        raise PrinterError(str(exc)) from exc


def list_printers_windows(timeout: float = 20.0) -> Tuple[str, List[PrinterInfo]]:
    """返回 (默认打印机名称或空串, 打印机列表)。"""
    if not _is_windows():
        raise PrinterError("当前操作系统不是 Windows，无法读取系统打印机")
    errors: List[str] = []
    try:
        return _query_printers_powershell(timeout=timeout)
    except Exception as exc:
        errors.append(f"PowerShell 查询失败：{exc}")
    try:
        return _enum_printers_winspool()
    except Exception as exc:
        errors.append(f"winspool 查询失败：{exc}")
    raise PrinterError("；".join(errors) or "无法读取系统打印机列表")


class _SHELLEXECUTEINFOW(ctypes.Structure):
    if _is_windows():
        from ctypes import wintypes

        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]
    else:  # pragma: no cover - 非 Windows 占位
        _fields_ = [("cbSize", ctypes.c_ulong)]


class WindowsPrintBackend:
    """真实打印后端：调用 Windows Shell 打印动词。"""

    # 临时切换默认打印机后，留一点时间给打印处理程序读取默认值再恢复
    default_restore_delay = 1.2

    def list_printers(self, timeout: float = 20.0) -> Tuple[str, List[PrinterInfo]]:
        return list_printers_windows(timeout=timeout)

    # ------------------------------------------------------------ 可替换底层
    def _shell_execute(self, verb: str, file_path: str, params: Optional[str]) -> Tuple[bool, int, str]:
        """调用 ShellExecuteExW。返回 (是否成功, 错误码, 系统错误原文)。"""
        if not _is_windows():
            return False, 50, "当前系统不是 Windows，无法调用系统打印接口"
        try:
            from ctypes import wintypes

            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            fn = shell32.ShellExecuteExW
            fn.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
            fn.restype = wintypes.BOOL

            sei = _SHELLEXECUTEINFOW()
            sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
            sei.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI | SEE_MASK_NOASYNC
            sei.hwnd = None
            sei.lpVerb = verb
            sei.lpFile = str(file_path)
            sei.lpParameters = params
            sei.lpDirectory = None
            sei.nShow = SW_SHOWNORMAL

            ctypes.set_last_error(0)
            ok = bool(fn(ctypes.byref(sei)))
            if ok:
                if sei.hProcess:
                    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                    kernel32.CloseHandle(sei.hProcess)
                return True, 0, ""
            code = int(ctypes.get_last_error())
            return False, code, format_win_error(code)
        except Exception as exc:
            return False, -1, f"{type(exc).__name__}: {exc}"

    def _set_default(self, printer_name: str) -> Tuple[bool, str]:
        """设置 Windows 默认打印机。返回 (是否成功, 错误说明)。"""
        if not _is_windows():
            return False, "当前系统不是 Windows"
        try:
            from ctypes import wintypes

            winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
            fn = winspool.SetDefaultPrinterW
            fn.argtypes = [wintypes.LPWSTR]
            fn.restype = wintypes.BOOL
            ctypes.set_last_error(0)
            if fn(str(printer_name)):
                return True, ""
            code = int(ctypes.get_last_error())
            return False, f"错误码 {code}：{format_win_error(code)}"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    # --------------------------------------------------------------- 单向打印
    @staticmethod
    def _failure_text(ext: str, code: int, raw: str, verb: str) -> str:
        raw_text = clean_error_text(raw) or "未知系统错误"
        # 1155 ERROR_NO_ASSOCIATION：没有关联程序或该程序未注册对应动词
        if code in (31, 1155, 1156, 1157) or code == -1:
            return no_handler_message(ext, code, raw_text)
        verb_text = "print" if verb == "print" else "printto"
        return f"调用系统打印接口（{verb_text}）失败（错误码 {code}）：{raw_text}"

    def _print_single(
        self, path: str, target: str, default: str, ext: str
    ) -> _SingleResult:
        is_default = bool(default) and target.casefold() == default.casefold()

        if is_default:
            ok, code, raw = self._shell_execute("print", path, None)
            if ok:
                return _SingleResult(ok=True, method="print")
            return _SingleResult(
                ok=False,
                error=self._failure_text(ext, code, raw, "print"),
                method="print",
            )

        # 指定了非默认打印机（或系统没有默认打印机时指定了打印机）
        ok, code, raw = self._shell_execute("printto", path, f'"{target}"')
        if ok:
            return _SingleResult(ok=True, notes=["已通过 printto 指定打印机"], method="printto")

        printto_error = self._failure_text(ext, code, raw, "printto")
        if not default:
            return _SingleResult(
                ok=False,
                error=f"{printto_error}；系统当前没有默认打印机，无法使用临时切换方式",
                method="printto",
            )

        # 回退：临时切换默认打印机 -> print -> 恢复默认打印机
        switched, switch_err = self._set_default(target)
        if not switched:
            return _SingleResult(
                ok=False,
                error=f"{printto_error}；临时切换默认打印机失败（{switch_err}）",
                method="printto",
            )

        print_ok = False
        print_code = 0
        print_raw = ""
        try:
            print_ok, print_code, print_raw = self._shell_execute("print", path, None)
            if self.default_restore_delay > 0:
                time.sleep(self.default_restore_delay)
        finally:
            restored, restore_err = self._set_default(default)

        if print_ok:
            notes = ["已通过临时切换默认打印机完成"]
            if restored:
                notes.append(f"已恢复原默认打印机：{default}")
            else:
                notes.append(f"注意：恢复原默认打印机 {default} 失败（{restore_err}），请手动检查")
            return _SingleResult(ok=True, notes=notes, method="fallback")

        second_error = self._failure_text(ext, print_code, print_raw, "print")
        if not restored:
            restore_note = f"；另外恢复原默认打印机 {default} 失败（{restore_err}）"
        else:
            restore_note = "；已恢复原默认打印机"
        return _SingleResult(
            ok=False,
            error=f"{printto_error}；临时切换默认打印机后重试仍失败：{second_error}{restore_note}",
            method="fallback",
        )

    def print_file(self, path: str, printer: str, copies: int = 1) -> PrintOutcome:
        if not os.path.isfile(path):
            return PrintOutcome(False, f"待打印文件不存在：{os.path.basename(path)}")
        copies = max(1, min(9, int(copies)))
        try:
            default, printers = self.list_printers()
        except Exception as exc:
            return PrintOutcome(False, f"读取打印机列表失败：{exc}")

        names = [p.name for p in printers]
        if not printer:
            if not default:
                return PrintOutcome(False, "电脑端未设置默认打印机，请在 Windows 设置中选择默认打印机")
            printer = default
        if printer not in names:
            return PrintOutcome(False, f"打印机不存在：{printer}")

        ext = file_ext(path)
        done = 0
        last: Optional[_SingleResult] = None
        for index in range(copies):
            result = self._print_single(path, printer, default, ext)
            if not result.ok:
                prefix = f"已提交 {done}/{copies} 份；第 {index + 1} 份失败：" if copies > 1 else ""
                return PrintOutcome(False, prefix + result.error, result.method)
            done += 1
            last = result

        notes: List[str] = []
        if copies > 1:
            notes.append(f"共 {copies} 份")
        if last:
            notes.extend(last.notes)
        message = "已提交打印队列"
        if notes:
            message += "（" + "；".join(notes) + "）"
        return PrintOutcome(True, message, last.method if last else "print")


class VirtualPrintBackend:
    """CI 虚拟打印后端。

    打印机列表来自真实的 Windows 系统（含 Microsoft Print to PDF 虚拟打印机），
    但对打印请求只做校验并记录为"已提交打印队列"，不真正弹出保存对话框。
    仅在显式传入 --virtual-print（CI 自测）时使用，生产运行永远不会启用。
    """

    def __init__(self, expected_printer: str = ""):
        self.real = WindowsPrintBackend()
        self.expected_printer = expected_printer
        self._lock = threading.Lock()
        self.submissions: List[Dict[str, object]] = []

    def list_printers(self, timeout: float = 20.0) -> Tuple[str, List[PrinterInfo]]:
        return self.real.list_printers(timeout=timeout)

    def print_file(self, path: str, printer: str, copies: int = 1) -> PrintOutcome:
        copies = max(1, min(9, int(copies)))
        if not os.path.isfile(path):
            return PrintOutcome(False, f"待打印文件不存在：{os.path.basename(path)}", "virtual")
        try:
            default, printers = self.list_printers()
        except Exception as exc:
            return PrintOutcome(False, f"读取打印机列表失败：{exc}", "virtual")
        if not printer:
            printer = default
        names = {p.name for p in printers}
        if not printer or printer not in names:
            return PrintOutcome(False, f"打印机不存在：{printer}", "virtual")
        if self.expected_printer and printer.casefold() != self.expected_printer.casefold():
            return PrintOutcome(
                False,
                f"CI 虚拟打印仅允许提交到 {self.expected_printer}，收到：{printer}",
                "virtual",
            )
        with self._lock:
            self.submissions.append(
                {
                    "path": path,
                    "printer": printer,
                    "copies": copies,
                    "size": os.path.getsize(path),
                    "time": time.time(),
                }
            )
        note = f"虚拟打印机提交，共 {copies} 份" if copies > 1 else "虚拟打印机提交"
        return PrintOutcome(True, f"已提交打印队列（{note}）", "virtual")
