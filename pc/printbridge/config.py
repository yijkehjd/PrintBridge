# -*- coding: utf-8 -*-
"""持久化存储：配置、配对码、token、打印任务记录、spool 清理。"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import secrets
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_PORT = 8765
UDP_PORT = 45679
DEFAULT_SPOOL_KEEP = 30
MAX_JOBS_STORED = 300
MAX_TOKENS = 40


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def app_dir() -> Path:
    """程序所在目录：打包后是 exe 所在目录，源码运行是 pc/ 目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _ensure_writable_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    probe = path / f".write_test_{os.getpid()}"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink()


def resolve_data_dir(explicit: Optional[str] = None) -> Path:
    """数据目录优先顺序：参数/环境变量 > 程序目录/data > LOCALAPPDATA/PrintBridge/data。"""
    env_dir = explicit or os.environ.get("PRINTBRIDGE_DATA_DIR") or ""
    if env_dir:
        path = Path(env_dir).expanduser().resolve()
        _ensure_writable_dir(path)
        return path

    preferred = app_dir() / "data"
    try:
        _ensure_writable_dir(preferred)
        return preferred
    except OSError:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        fallback = Path(base) / "PrintBridge" / "data"
        _ensure_writable_dir(fallback)
        return fallback


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _new_pair_code() -> str:
    return str(100000 + secrets.randbelow(900000))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DataStore:
    """线程安全的本地数据存储。"""

    def __init__(self, data_dir: Path, port_override: Optional[int] = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.spool_dir = self.data_dir / "spool"
        self.logs_dir = self.data_dir / "logs"
        self.spool_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.jobs_path = self.data_dir / "jobs.json"
        self._lock = threading.RLock()
        self._config = self._load_or_create_config(port_override)
        self._jobs = self._load_jobs()
        self.cleanup_spool()

    # ------------------------------------------------------------------ config
    def _default_config(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "port": DEFAULT_PORT,
            "pair_code": _new_pair_code(),
            "tokens": [],
            "spool_keep": DEFAULT_SPOOL_KEEP,
        }

    def _load_or_create_config(self, port_override: Optional[int]) -> Dict[str, Any]:
        cfg = self._default_config()
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except (OSError, ValueError):
                # 配置损坏时备份后重建，避免服务无法启动
                try:
                    self.config_path.replace(self.data_dir / f"config.broken.{int(time.time())}.json")
                except OSError:
                    pass
        elif self.config_path.exists():
            pass
        self._normalize_config(cfg)
        if port_override:
            cfg["port"] = int(port_override)
        atomic_write_json(self.config_path, cfg)
        return cfg

    def _normalize_config(self, cfg: Dict[str, Any]) -> None:
        try:
            port = int(cfg.get("port", DEFAULT_PORT))
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        if not (1 <= port <= 65535):
            port = DEFAULT_PORT
        cfg["port"] = port

        code = str(cfg.get("pair_code", ""))
        if not (len(code) == 6 and code.isdigit()):
            cfg["pair_code"] = _new_pair_code()
        else:
            cfg["pair_code"] = code

        tokens = cfg.get("tokens")
        if not isinstance(tokens, list):
            tokens = []
        cleaned = []
        for item in tokens:
            if isinstance(item, dict) and isinstance(item.get("token_hash"), str) and len(item["token_hash"]) == 64:
                cleaned.append(item)
        cfg["tokens"] = cleaned[-MAX_TOKENS:]

        try:
            keep = int(cfg.get("spool_keep", DEFAULT_SPOOL_KEEP))
        except (TypeError, ValueError):
            keep = DEFAULT_SPOOL_KEEP
        cfg["spool_keep"] = max(5, min(500, keep))

    def _save_config(self) -> None:
        atomic_write_json(self.config_path, self._config)

    @property
    def config(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)

    @property
    def port(self) -> int:
        with self._lock:
            return int(self._config["port"])

    @port.setter
    def port(self, value: int) -> None:
        value = int(value)
        if not (1 <= value <= 65535):
            raise ValueError("端口必须在 1~65535 之间")
        with self._lock:
            self._config["port"] = value
            self._save_config()

    @property
    def pair_code(self) -> str:
        with self._lock:
            return str(self._config["pair_code"])

    @property
    def spool_keep(self) -> int:
        with self._lock:
            return int(self._config["spool_keep"])

    # ------------------------------------------------------------------ pairing
    def pair(self, code: str, device: str) -> Tuple[bool, Optional[str]]:
        """校验配对码；成功返回 (True, 明文 token)，失败返回 (False, None)。"""
        code = (code or "").strip()
        with self._lock:
            ok = hmac.compare_digest(code.encode("utf-8"), self.pair_code.encode("utf-8"))
            if not ok:
                return False, None
            token = secrets.token_hex(32)
            entry = {
                "token_hash": _token_hash(token),
                "device": (device or "未知设备").strip()[:80] or "未知设备",
                "created_at": now_str(),
            }
            tokens = list(self._config.get("tokens", []))
            tokens.append(entry)
            self._config["tokens"] = tokens[-MAX_TOKENS:]
            self._save_config()
            return True, token

    def verify_token(self, token: str) -> bool:
        if not token or len(token) != 64:
            return False
        digest = _token_hash(token)
        with self._lock:
            for item in self._config.get("tokens", []):
                stored = str(item.get("token_hash", ""))
                if len(stored) == 64 and hmac.compare_digest(digest, stored):
                    return True
        return False

    def regenerate_pair_code(self) -> str:
        """重置配对码，同时让全部旧 token 失效。"""
        with self._lock:
            code = _new_pair_code()
            self._config["pair_code"] = code
            self._config["tokens"] = []
            self._save_config()
            return code

    def revoke_tokens(self) -> None:
        with self._lock:
            self._config["tokens"] = []
            self._save_config()

    # -------------------------------------------------------------------- jobs
    def _load_jobs(self) -> List[Dict[str, Any]]:
        if not self.jobs_path.exists():
            return []
        try:
            loaded = json.loads(self.jobs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                return [j for j in loaded if isinstance(j, dict)][-MAX_JOBS_STORED:]
        except (OSError, ValueError):
            pass
        return []

    def _save_jobs(self) -> None:
        atomic_write_json(self.jobs_path, self._jobs)

    def add_job(
        self,
        task_id: str,
        filename: str,
        printer: str,
        copies: int,
        size: int,
        ok: bool,
        result: str,
    ) -> Dict[str, Any]:
        job = {
            "task_id": task_id,
            "filename": filename,
            "printer": printer,
            "copies": int(copies),
            "size": int(size),
            "time": now_str(),
            "ok": bool(ok),
            "result": result,
        }
        with self._lock:
            self._jobs.append(job)
            self._jobs = self._jobs[-MAX_JOBS_STORED:]
            self._save_jobs()
        return dict(job)

    def recent_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            items = self._jobs[-max(1, limit):]
            return [dict(j) for j in reversed(items)]

    def recent_jobs_gui(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.recent_jobs(limit)

    # ------------------------------------------------------------------- spool
    def spool_file_path(self, task_id: str, filename: str) -> Path:
        return self.spool_dir / f"{task_id}_{filename}"

    def cleanup_spool(self, keep: Optional[int] = None, protect: Optional[set] = None) -> None:
        """只保留最近 N 份 spool 文件，删除更早的；.part 临时文件一并清理。"""
        keep_count = self.spool_keep if keep is None else max(0, int(keep))
        protected = {str(p) for p in (protect or set())}
        keep_names = set()
        entries: List[Tuple[float, Path]] = []
        try:
            for path in self.spool_dir.iterdir():
                if not path.is_file():
                    continue
                if str(path) in protected:
                    continue
                if path.name.endswith(".part"):
                    try:
                        if time.time() - path.stat().st_mtime > 3600:
                            path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    continue
                try:
                    entries.append((path.stat().st_mtime, path))
                except OSError:
                    continue
        except OSError:
            return
        entries.sort(key=lambda x: x[0], reverse=True)
        for _, path in entries[:keep_count]:
            keep_names.add(path.name)
        for _, path in entries[keep_count:]:
            if str(path) in protected or path.name in keep_names:
                continue
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
