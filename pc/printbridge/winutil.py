# -*- coding: utf-8 -*-
"""Windows 杂项：单实例互斥体、防火墙规则、开机自启。"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from typing import Tuple

CREATE_NO_WINDOW = 0x08000000
ERROR_ALREADY_EXISTS = 183

_mutex_handle = None


def acquire_single_instance(name: str = "Local\\PrintBridge_SingleInstance_v1") -> bool:
    """创建命名互斥体；已有实例时返回 False。句柄保存在模块级防止被回收。"""
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, 0, name)
        err = ctypes.get_last_error()
        if not handle:
            return True
        if err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
            return False
        _mutex_handle = handle
        return True
    except Exception:
        # 极端情况下不因互斥体问题阻止启动
        return True


def release_single_instance() -> None:
    global _mutex_handle
    if _mutex_handle and os.name == "nt":
        try:
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(_mutex_handle))
        except Exception:
            pass
        _mutex_handle = None


def _run_netsh(args: list) -> subprocess.CompletedProcess:
    kwargs = {"capture_output": True, "timeout": 15, "check": False}
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run(["netsh"] + args, **kwargs)


def _decode_console(data: bytes) -> str:
    if not data:
        return ""
    for encoding in ("mbcs", "utf-8", "gbk"):
        try:
            return data.decode(encoding, errors="replace").strip()
        except Exception:
            continue
    return data.decode("utf-8", errors="replace").strip()


def ensure_firewall_rules(http_port: int, udp_port: int) -> Tuple[bool, str]:
    """尝试添加入站放行规则；已存在则视为成功。返回 (是否已放行, 说明)。"""
    if os.name != "nt":
        return False, "当前系统不是 Windows，请自行放行对应端口。"
    manual = (
        f"未能自动添加 Windows 防火墙入站规则（通常是因为没有管理员权限）。"
        f"请手动放行：控制面板 → Windows Defender 防火墙 → 高级设置 → 入站规则 → 新建规则 → 端口 → TCP {http_port}；"
        f"再为 UDP {udp_port} 添加一条规则；或右键本程序“以管理员身份运行”一次。"
    )
    try:
        all_ok = True
        messages = []
        for proto, port in (("TCP", http_port), ("UDP", udp_port)):
            rule_name = f"PrintBridge {proto} {port}"
            shown = _run_netsh(
                ["advfirewall", "firewall", "show", "rule", f"name={rule_name}"]
            )
            if shown.returncode == 0 and (shown.stdout or b"").strip():
                messages.append(f"{proto} {port} 已放行")
                continue
            added = _run_netsh(
                [
                    "advfirewall",
                    "firewall",
                    "add",
                    "rule",
                    f"name={rule_name}",
                    "dir=in",
                    "action=allow",
                    "protocol=" + proto,
                    f"localport={port}",
                    "profile=any",
                    "enable=yes",
                ]
            )
            if added.returncode == 0:
                messages.append(f"{proto} {port} 已添加放行规则")
            else:
                all_ok = False
                detail = _decode_console((added.stderr or b"") + b" " + (added.stdout or b""))
                messages.append(f"{proto} {port} 添加失败：{detail or 'netsh 返回错误'}")
        if all_ok:
            return True, "；".join(messages)
        return False, manual + " 详情：" + "；".join(messages)
    except Exception as exc:
        return False, manual + f" 详情：{exc}"


AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE = "PrintBridge"


def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
    python_exe = sys.executable
    pythonw = os.path.join(os.path.dirname(python_exe), "pythonw.exe")
    if os.path.exists(pythonw):
        python_exe = pythonw
    return f'"{os.path.abspath(python_exe)}" "{script}"'


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
            value, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE)
            return bool(value)
    except OSError:
        return False


def set_autostart(enabled: bool) -> Tuple[bool, str]:
    if os.name != "nt":
        return False, "仅 Windows 支持开机自启"
    try:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_VALUE, 0, winreg.REG_SZ, autostart_command())
                return True, "已开启开机自启"
            try:
                winreg.DeleteValue(key, AUTOSTART_VALUE)
            except FileNotFoundError:
                pass
            return True, "已关闭开机自启"
    except Exception as exc:
        return False, f"设置开机自启失败：{exc}"
