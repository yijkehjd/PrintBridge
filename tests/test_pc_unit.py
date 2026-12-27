# -*- coding: utf-8 -*-
"""电脑端单元测试（纯标准库）：文件名清洗、持久化、打印动词/回退逻辑。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
PC_DIR = ROOT / "pc"
if str(PC_DIR) not in sys.path:
    sys.path.insert(0, str(PC_DIR))

from printbridge.config import DataStore, resolve_data_dir  # noqa: E402
from printbridge.printers import (  # noqa: E402
    PrintOutcome,
    PrinterInfo,
    WindowsPrintBackend,
)
from printbridge.utils import ALLOWED_EXTS, file_ext, sanitize_filename  # noqa: E402


class SanitizeTests(unittest.TestCase):
    def test_keeps_chinese_space_parentheses(self):
        self.assertEqual(sanitize_filename("季度 报告 (最终版).pdf"), "季度 报告 (最终版).pdf")

    def test_strips_path_traversal_windows_and_posix(self):
        self.assertEqual(sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(sanitize_filename("..\\..\\Windows\\win.ini"), "win.ini")
        self.assertEqual(sanitize_filename("C:\\Users\\张三\\桌面\\合同 (1).docx"), "合同 (1).docx")
        self.assertEqual(sanitize_filename("..\\..\\季度 总结 (1).txt"), "季度 总结 (1).txt")

    def test_replaces_invalid_chars(self):
        result = sanitize_filename('a<b>c:d"e|f?g*h.txt')
        self.assertNotRegex(result, r'[<>:"|?*]')
        self.assertTrue(result.endswith(".txt"))

    def test_reserved_device_names(self):
        self.assertEqual(sanitize_filename("CON.txt"), "_CON.txt")
        self.assertEqual(sanitize_filename("nul"), "_nul")
        self.assertEqual(sanitize_filename("COM1.pdf"), "_COM1.pdf")

    def test_empty_and_dots(self):
        self.assertEqual(sanitize_filename(""), "file")
        self.assertEqual(sanitize_filename("..."), "file")
        self.assertEqual(sanitize_filename("   .pdf"), "file.pdf")

    def test_long_name_keeps_extension(self):
        raw = "很长的中文文件名" * 40 + ".docx"
        result = sanitize_filename(raw)
        self.assertLessEqual(len(result), 120)
        self.assertTrue(result.endswith(".docx"))

    def test_allowed_extensions(self):
        for ext in (".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".webp", ".doc", ".docx", ".xls", ".xlsx", ".txt"):
            self.assertIn(ext, ALLOWED_EXTS)
        self.assertEqual(file_ext("A.PDF"), ".pdf")
        self.assertNotIn(".exe", ALLOWED_EXTS)


class DataStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.store = DataStore(self.data_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pair_code_is_six_digits_and_persisted(self):
        code = self.store.pair_code
        self.assertRegex(code, r"^\d{6}$")
        cfg = json.loads((self.data_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["pair_code"], code)
        reloaded = DataStore(self.data_dir)
        self.assertEqual(reloaded.pair_code, code)

    def test_pair_wrong_code_and_token_flow(self):
        ok, token = self.store.pair("000000" if self.store.pair_code != "000000" else "111111", "测试手机")
        self.assertFalse(ok)
        self.assertIsNone(token)
        ok, token = self.store.pair(self.store.pair_code, "测试手机")
        self.assertTrue(ok)
        self.assertEqual(len(token or ""), 64)
        self.assertRegex(token or "", r"^[0-9a-f]{64}$")
        self.assertTrue(self.store.verify_token(token or ""))
        self.assertFalse(self.store.verify_token("0" * 64))
        # token 不以明文写入 config.json
        raw = (self.data_dir / "config.json").read_text(encoding="utf-8")
        self.assertNotIn(token or "", raw)

    def test_regenerate_invalidates_all_tokens(self):
        _, token1 = self.store.pair(self.store.pair_code, "手机A")
        _, token2 = self.store.pair(self.store.pair_code, "手机B")
        self.assertTrue(self.store.verify_token(token1 or ""))
        old_code = self.store.pair_code
        new_code = self.store.regenerate_pair_code()
        self.assertRegex(new_code, r"^\d{6}$")
        self.assertNotEqual(new_code, old_code)
        self.assertFalse(self.store.verify_token(token1 or ""))
        self.assertFalse(self.store.verify_token(token2 or ""))
        self.assertEqual(self.store.config["tokens"], [])
        # 旧配对码（若与新码不同）失效，新码可用
        _, token3 = self.store.pair(new_code, "手机C")
        self.assertTrue(self.store.verify_token(token3 or ""))

    def test_jobs_are_newest_first_and_limited(self):
        for i in range(25):
            self.store.add_job(f"t{i}", f"f{i}.pdf", "打印机", 1, 10, True, "已提交打印队列")
        jobs = self.store.recent_jobs(20)
        self.assertEqual(len(jobs), 20)
        self.assertEqual(jobs[0]["task_id"], "t24")
        self.assertEqual(jobs[-1]["task_id"], "t5")
        self.assertTrue(jobs[0]["ok"])
        reloaded = DataStore(self.data_dir)
        self.assertEqual(len(reloaded.recent_jobs(20)), 20)

    def test_spool_cleanup_keeps_latest_n(self):
        spool = self.data_dir / "spool"
        paths = []
        for i in range(8):
            p = spool / f"2026010100000{i}-abcd_file{i}.pdf"
            p.write_bytes(b"x")
            os.utime(p, (1000 + i, 1000 + i))
            paths.append(p)
        self.store.cleanup_spool(keep=3)
        remaining = sorted(p.name for p in spool.iterdir())
        expected = sorted(p.name for p in paths[-3:])
        self.assertEqual(remaining, expected)

    def test_spool_cleanup_removes_stale_part_files(self):
        part = self.data_dir / "spool" / "old.pdf.part"
        part.write_bytes(b"x")
        old = 1000
        os.utime(part, (old, old))
        self.store.cleanup_spool(keep=30)
        self.assertFalse(part.exists())


class FakeBackend(WindowsPrintBackend):
    """替换 ShellExecuteEx 与 SetDefaultPrinter，验证动词顺序与回退。"""

    default_restore_delay = 0

    def __init__(self, default="默认打印机", printers=("默认打印机", "二号 打印机", "三号打印机")):
        self.default = default
        self.printers = list(printers)
        self.calls: List[Tuple[str, str, Optional[str]]] = []
        self.set_calls: List[str] = []
        # 按动词给出一串预设结果；取完最后一个后重复最后一个
        self.shell_results: Dict[str, List[Tuple[bool, int, str]]] = {}
        self.set_result: Tuple[bool, str] = (True, "")

    def list_printers(self, timeout: float = 20.0):
        infos = [PrinterInfo(name=n, is_default=(n == self.default and bool(self.default)), status="就绪") for n in self.printers]
        return self.default, infos

    def _shell_execute(self, verb: str, file_path: str, params: Optional[str]):
        self.calls.append((verb, os.path.basename(file_path), params))
        seq = self.shell_results.get(verb) or self.shell_results.get("*") or [(True, 0, "")]
        idx = min(sum(1 for c in self.calls if c[0] == verb) - 1, len(seq) - 1)
        return seq[idx]

    def _set_default(self, printer_name: str):
        self.set_calls.append(printer_name)
        if self.set_result[0]:
            self.default = printer_name
        return self.set_result


class PrintFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "季度 报告 (最终版).docx"
        self.path.write_bytes(b"dummy")
        self.str_path = str(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_printer_uses_print_verb(self):
        backend = FakeBackend()
        out = backend.print_file(self.str_path, "默认打印机", 1)
        self.assertTrue(out.ok)
        self.assertEqual(out.message, "已提交打印队列")
        self.assertEqual([(c[0], c[2]) for c in backend.calls], [("print", None)])
        self.assertEqual(backend.set_calls, [])

    def test_non_default_prefers_printto(self):
        backend = FakeBackend()
        out = backend.print_file(self.str_path, "二号 打印机", 1)
        self.assertTrue(out.ok)
        self.assertEqual([(c[0], c[2]) for c in backend.calls], [("printto", '"二号 打印机"')])
        self.assertEqual(backend.set_calls, [])
        self.assertIn("已提交打印队列", out.message)
        self.assertIn("printto", out.message)

    def test_non_default_printto_failure_falls_back_and_restores(self):
        backend = FakeBackend()
        backend.shell_results = {
            "printto": [(False, 1155, "No application is associated with the specified file")],
            "print": [(True, 0, "")],
        }
        out = backend.print_file(self.str_path, "二号 打印机", 1)
        self.assertTrue(out.ok, out.message)
        self.assertIn("已提交打印队列", out.message)
        self.assertIn("临时切换默认打印机", out.message)
        self.assertIn("已恢复原默认打印机：默认打印机", out.message)
        self.assertEqual([c[0] for c in backend.calls], ["printto", "print"])
        self.assertEqual(backend.set_calls, ["二号 打印机", "默认打印机"])
        self.assertEqual(backend.default, "默认打印机")

    def test_fallback_print_failure_returns_system_error_and_restores(self):
        backend = FakeBackend()
        backend.shell_results = {
            "printto": [(False, 1155, "No application is associated with the specified file")],
            "print": [(False, 5, "Access is denied.")],
        }
        out = backend.print_file(self.str_path, "二号 打印机", 1)
        self.assertFalse(out.ok)
        self.assertIn("Access is denied.", out.message)
        self.assertIn("错误码 5", out.message)
        self.assertEqual(backend.set_calls, ["二号 打印机", "默认打印机"])
        self.assertEqual(backend.default, "默认打印机")

    def test_restore_failure_is_reported(self):
        backend = FakeBackend()
        backend.shell_results = {"printto": [(False, 1155, "no verb")], "print": [(True, 0, "")]}

        def fake_set(name: str):
            backend.set_calls.append(name)
            if name == "默认打印机" and len(backend.set_calls) > 1:
                return False, "错误码 5：拒绝访问。"
            backend.default = name
            return True, ""

        backend._set_default = fake_set  # type: ignore[method-assign]
        out = backend.print_file(self.str_path, "二号 打印机", 1)
        self.assertTrue(out.ok)
        self.assertIn("恢复原默认打印机 默认打印机 失败", out.message)
        self.assertIn("拒绝访问", out.message)

    def test_no_handler_message_for_docx(self):
        backend = FakeBackend(default="")
        backend.shell_results = {
            "printto": [(False, 1155, "No application is associated with the specified file for this operation.")]
        }
        out = backend.print_file(self.str_path, "二号 打印机", 1)
        self.assertFalse(out.ok)
        self.assertIn("未检测到可打印 .docx 的程序，请安装 Word/WPS 或将文件另存为 PDF", out.message)
        self.assertIn("No application is associated", out.message)

    def test_unknown_printer(self):
        backend = FakeBackend()
        out = backend.print_file(self.str_path, "不存在的打印机", 1)
        self.assertFalse(out.ok)
        self.assertIn("打印机不存在", out.message)
        self.assertEqual(backend.calls, [])

    def test_copies_submit_multiple_times(self):
        backend = FakeBackend()
        out = backend.print_file(self.str_path, "默认打印机", 3)
        self.assertTrue(out.ok)
        self.assertIn("已提交打印队列", out.message)
        self.assertIn("共 3 份", out.message)
        self.assertEqual([c[0] for c in backend.calls], ["print", "print", "print"])

    def test_partial_copies_failure_reports_progress(self):
        backend = FakeBackend()
        backend.shell_results = {"print": [(True, 0, ""), (False, 5, "Access is denied.")]}
        out = backend.print_file(self.str_path, "默认打印机", 3)
        self.assertFalse(out.ok)
        self.assertIn("已提交 1/3 份", out.message)
        self.assertIn("第 2 份失败", out.message)
        self.assertIn("Access is denied.", out.message)

    def test_default_empty_with_explicit_printer_falls_back_impossible(self):
        backend = FakeBackend(default="")
        backend.shell_results = {"printto": [(False, 1155, "no verb")]}
        out = backend.print_file(self.str_path, "二号 打印机", 1)
        self.assertFalse(out.ok)
        self.assertIn("没有默认打印机", out.message)

    def test_lowercase_uppercase_extension_not_checked_by_backend(self):
        # 扩展名校验在 HTTP 层完成；后端只负责打印，不按型号/类型分支
        path = Path(self.tmp.name) / "A.PDF"
        path.write_bytes(b"%PDF-1.4\n")
        backend = FakeBackend()
        out = backend.print_file(str(path), "默认打印机", 1)
        self.assertTrue(out.ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
