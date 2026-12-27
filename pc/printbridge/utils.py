# -*- coding: utf-8 -*-
"""通用工具：路径、文件名清洗、网络地址、日志。"""
from __future__ import annotations

import logging
import logging.handlers
import os
import re
import socket
import sys
from pathlib import Path
from typing import Iterable, List

APP_NAME = "PrintBridge"
VERSION = "1.0.0"

ALLOWED_EXTS = {
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".bmp",
    ".webp",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".txt",
}

EXT_HINTS = {
    ".pdf": "请安装可打印 PDF 的程序（如 Microsoft Edge、Adobe Acrobat Reader）",
    ".doc": "请安装 Word/WPS 或将文件另存为 PDF",
    ".docx": "请安装 Word/WPS 或将文件另存为 PDF",
    ".xls": "请安装 Excel/WPS 或将文件另存为 PDF",
    ".xlsx": "请安装 Excel/WPS 或将文件另存为 PDF",
    ".txt": "请确认系统记事本可用，或将文件另存为 PDF",
    ".jpg": "请安装图片查看器，或将图片另存为 PDF",
    ".jpeg": "请安装图片查看器，或将图片另存为 PDF",
    ".png": "请安装图片查看器，或将图片另存为 PDF",
    ".bmp": "请安装图片查看器，或将图片另存为 PDF",
    ".webp": "请安装支持 WEBP 的图片查看器，或将图片转换为 JPG/PNG/PDF",
}

_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_MULTI_SPACE = re.compile(r"\s+")


def clean_error_text(text: str) -> str:
    """压缩错误信息里的换行与多余空白，便于单行展示。"""
    return _MULTI_SPACE.sub(" ", (text or "").replace("\r", " ").replace("\n", " ")).strip()


def sanitize_filename(raw: str, max_len: int = 120) -> str:
    """清洗上传文件名：防路径穿越、去掉非法字符，保留中文与空格。

    - 只取最后一个路径片段（同时处理 / 与 \\）
    - 去掉 Windows 非法字符和控制字符
    - 去掉首尾空格与点，避免生成隐藏文件或 ../
    - 规避 CON/NUL 等保留设备名
    - 限制长度但保留扩展名
    """
    if not raw:
        return "file"
    # 规范化并只保留最后一段，防目录穿越
    value = raw.replace("\\", "/").split("/")[-1]
    value = _INVALID_CHARS.sub("_", value)
    value = value.strip().rstrip(". ")
    if not value or value in (".", ".."):
        return "file"
    if value.startswith("."):
        # ".pdf" 这类只有扩展名的隐藏文件，补一个基础名
        stripped = value.lstrip(". ")
        if not stripped:
            return "file"
        value = ("file." + stripped) if "." not in stripped else stripped

    stem, ext = os.path.splitext(value)
    # 去掉扩展名后可能残留的首尾点/空格
    stem = stem.strip().rstrip(". ")
    ext = ext.strip()
    if not stem:
        stem = "file"
    if stem.upper() in _WIN_RESERVED:
        stem = f"_{stem}"
    if len(ext) > 16:
        # 异常长扩展名不当作扩展名，整体当文件名
        stem, ext = value, ""

    budget = max(8, max_len - len(ext))
    if len(stem) > budget:
        stem = stem[:budget].rstrip(". ")
        if not stem:
            stem = "file"
    return (stem + ext) or "file"


def file_ext(filename: str) -> str:
    return os.path.splitext(filename)[1].lower()


def unsupported_type_message(ext: str) -> str:
    shown = ext if ext else "（无扩展名）"
    return (
        f"不支持的文件类型：{shown}。支持 PDF、JPG/JPEG/PNG/BMP/WEBP、"
        "DOC/DOCX、XLS/XLSX、TXT。"
    )


def no_handler_message(ext: str, code: int, raw_error: str) -> str:
    hint = EXT_HINTS.get(ext, "请安装可打印该类型文件的程序，或另存为 PDF")
    base = f"未检测到可打印 {ext or '该类型'} 的程序，{hint}"
    if raw_error:
        return f"{base}（系统错误 {code}：{clean_error_text(raw_error)}）"
    return f"{base}（系统错误码 {code}）"


def format_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} KB"
    return f"{num / (1024 * 1024):.1f} MB"


def get_lan_ips() -> List[str]:
    """返回本机可能的局域网 IPv4 地址，最可能可达的排在前面。"""
    found: List[str] = []

    def add(ip: str) -> None:
        if not ip or ip.startswith("127.") or ip.startswith("169.254.") or ip == "0.0.0.0":
            return
        if ip not in found:
            found.append(ip)

    # 通过一次 UDP "connect" 获取默认路由出口地址（不会真的发包）
    for target in (("192.168.1.1", 9), ("10.0.0.1", 9), ("8.8.8.8", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.2)
            sock.connect(target)
            add(sock.getsockname()[0])
        except OSError:
            pass
        finally:
            sock.close()

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except OSError:
        pass

    def rank(ip: str) -> tuple:
        if ip.startswith("192.168."):
            group = 0
        elif ip.startswith("10."):
            group = 1
        elif ip.startswith("172."):
            try:
                second = int(ip.split(".")[1])
                group = 2 if 16 <= second <= 31 else 5
            except (ValueError, IndexError):
                group = 5
        else:
            group = 5
        return (group, ip)

    rest = sorted([ip for ip in found[1:]], key=rank)
    return found[:1] + rest


def setup_logging(data_dir: Path, console: bool = False) -> logging.Logger:
    """配置滚动日志：data/logs/printbridge.log，单文件 1MB，保留 5 份。"""
    log_dir = Path(data_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("printbridge")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "printbridge.log", maxBytes=1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)
    if console and sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        stream.setLevel(logging.INFO)
        logger.addHandler(stream)
    return logger
