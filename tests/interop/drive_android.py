#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""云端互通验证：用 adb + uiautomator 驱动真实的「打印助手」APK，与电脑端模拟服务交互。

宿主机（GitHub Actions ubuntu runner）：
  - pc_sim_server.py 提供真实的 PrintBridge 服务端（HTTP 8765 / UDP 45679 / 控制口 8799）
  - Android 模拟器通过 10.0.2.2:8765 访问宿主机服务

本脚本只依赖标准库 + adb；每一步都做软断言并截图/保存界面树，最后输出
report.md / report.json，任何一项失败都会以非 0 退出（工作流变红）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

APP_PKG = "com.printbridge.app"
APP_ACTIVITY = "com.printbridge.app/.MainActivity"
NON_PICKER_PKGS = {APP_PKG, "", "android", "com.android.systemui", "com.android.launcher3"}


def is_picker_node(n: "Node") -> bool:
    return n.pkg not in NON_PICKER_PKGS
ADDR = "10.0.2.2:8765"
DEFAULT_PRINTER = "模拟激光打印机 MFP"
DEFAULT_PRINTER_ITEM = "模拟激光打印机 MFP（默认） · 就绪"
FAIL_PRINTER = "模拟喷墨打印机"
FAIL_PRINTER_ITEM = "模拟喷墨打印机 · 离线"
FILE_MAIN = "季度 报告 (终稿).txt"
FILE_SECOND = "第二 文件 (2).txt"
FILE_BIG = "超大 文件 (105MB).txt"
FILE_MID = "较大 文件 (60MB).txt"
FILE_EXE = "工具 程序 (x).exe"
MAIN_CONTENT = "PrintBridge 互通测试：季度 报告 (终稿)\n中文 空格 (括号) 文件名与内容都应原样到达电脑端。\n"
SECOND_CONTENT = "PrintBridge 互通测试：第二个文件（多选上传用）。\n"


class StepError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


def info(msg: str) -> None:
    print(f"[INFO] {msg}", flush=True)


class Adb:
    def __init__(self) -> None:
        self.serial = (os.environ.get("ANDROID_SERIAL") or "").strip()

    def run(self, *args: str, timeout: int = 90, binary: bool = False):
        cmd = ["adb"] + (["-s", self.serial] if self.serial else []) + list(args)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        if binary:
            return proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace")
        return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")

    def shell(self, cmd: str, timeout: int = 90) -> str:
        rc, out, err = self.run("shell", cmd, timeout=timeout)
        if rc != 0 and err:
            info(f"adb shell 返回 {rc}: {cmd[:80]} -> {err.strip()[:200]}")
        return out


class Node:
    __slots__ = ("text", "desc", "cls", "pkg", "clickable", "enabled", "bounds", "checked")

    def __init__(self, el: ET.Element) -> None:
        a = el.attrib
        self.text = a.get("text", "") or ""
        self.desc = a.get("content-desc", "") or ""
        self.cls = a.get("class", "") or ""
        self.pkg = a.get("package", "") or ""
        self.clickable = a.get("clickable") == "true"
        self.enabled = a.get("enabled", "true") != "false"
        self.checked = a.get("checked") == "true"
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", a.get("bounds", ""))
        self.bounds = tuple(int(v) for v in m.groups()) if m else (0, 0, 0, 0)

    @property
    def center(self):
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2

    @property
    def visible(self) -> bool:
        x1, y1, x2, y2 = self.bounds
        return x2 - x1 > 4 and y2 - y1 > 4

    def __repr__(self) -> str:
        return f"<{self.cls.split('.')[-1]} text={self.text[:40]!r} desc={self.desc[:30]!r} {self.bounds}>"


class Ui:
    def __init__(self, adb: Adb, out_dir: Path) -> None:
        self.adb = adb
        self.out_dir = out_dir
        self.dumps = out_dir / "dumps"
        self.screens = out_dir / "screens"
        self.dumps.mkdir(parents=True, exist_ok=True)
        self.screens.mkdir(parents=True, exist_ok=True)
        self._snap_no = 0
        self.size = self._screen_size()

    def _screen_size(self):
        out = self.adb.shell("wm size")
        m = re.search(r"(\d+)x(\d+)", out)
        return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

    # ---------------------------------------------------------------- 基础操作
    def nodes(self, retries: int = 5):
        last = ""
        for _ in range(retries):
            rc, out, err = self.adb.run("shell", "uiautomator dump /sdcard/pb_ui.xml", timeout=60)
            last = out + err
            if "ERROR" not in out and "could not" not in out.lower():
                break
            time.sleep(0.7)
        rc, raw, err = self.adb.run("exec-out", "cat", "/sdcard/pb_ui.xml", timeout=60)
        raw = raw.strip()
        if not raw.startswith("<?xml") and not raw.startswith("<hierarchy"):
            # 兜底：按文本方式再取一次
            rc, txt, err = self.adb.run("shell", "cat /sdcard/pb_ui.xml", timeout=60)
            raw = txt.strip()
            if not raw.startswith("<?xml") and not raw.startswith("<hierarchy"):
                raise StepError(f"读取界面树失败：{raw[:200]} / {err[:200]}")
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        idx = raw.find("<hierarchy")
        if idx > 0:
            raw = raw[idx:]
        root = ET.fromstring(raw)
        return [Node(el) for el in root.iter("node")]

    def dump_xml(self) -> str:
        rc, out, err = self.adb.run("shell", "cat /sdcard/pb_ui.xml", timeout=60)
        return out

    def snapshot(self, name: str):
        self._snap_no += 1
        fn = f"{self._snap_no:02d}_{name}"
        try:
            self.adb.run("shell", "uiautomator dump /sdcard/pb_ui.xml", timeout=60)
            rc, raw, _ = self.adb.run("exec-out", "cat", "/sdcard/pb_ui.xml", timeout=60)
            if isinstance(raw, str):
                raw = raw.encode("utf-8", "replace")
            if rc == 0 and raw.strip():
                (self.dumps / f"{fn}.xml").write_bytes(raw)
        except Exception as exc:  # 截图/转储失败不影响断言
            info(f"保存界面树 {fn} 失败：{exc}")
        try:
            rc, png, _ = self.adb.run("exec-out", "screencap -p", timeout=60, binary=True)
            if rc == 0 and png.startswith(b"\x89PNG"):
                (self.screens / f"{fn}.png").write_bytes(png)
        except Exception as exc:
            info(f"保存截图 {fn} 失败：{exc}")
        return fn

    def tap(self, node: Node, why: str = "") -> None:
        x, y = node.center
        if not node.bounds[2] or (x <= 0 and y <= 0):
            raise StepError(f"节点不可点击：{node!r}")
        self.adb.shell(f"input tap {x} {y}")
        time.sleep(0.55)

    def tap_text(self, text: str, cls: str = "", contains: bool = True, must: bool = True) -> bool:
        nodes = self.nodes()
        node = first(nodes, text=text, cls=cls, contains=contains)
        if node is None:
            if must:
                raise StepError(f"界面上找不到文字「{text}」")
            return False
        self.tap(node)
        return True

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 350) -> None:
        self.adb.shell(f"input swipe {x1} {y1} {x2} {y2} {ms}")
        time.sleep(0.45)

    def swipe_up(self) -> None:
        w, h = self.size
        self.swipe(w // 2, int(h * 0.78), w // 2, int(h * 0.32))

    def swipe_down(self) -> None:
        w, h = self.size
        self.swipe(w // 2, int(h * 0.36), w // 2, int(h * 0.80))

    def hide_ime(self) -> None:
        try:
            out = self.adb.shell("dumpsys input_method | grep -E 'mInputShown|mIsInputViewShown'")
            if "mInputShown=true" in out:
                self.adb.shell("input keyevent 4")
                time.sleep(0.5)
        except Exception:
            pass

    # ---------------------------------------------------------------- 查找等待
    def wait(self, pred, what: str, timeout: float = 15.0, interval: float = 0.6):
        deadline = time.time() + timeout
        last_nodes = []
        while time.time() < deadline:
            try:
                last_nodes = self.nodes()
            except StepError:
                time.sleep(interval)
                continue
            for n in last_nodes:
                if pred(n):
                    return n
            time.sleep(interval)
        raise StepError(f"等待「{what}」超时（{timeout}s）")

    def find_scroll(self, pred, what: str, max_swipes: int = 12):
        """查找满足条件的节点：先在当前位置找，找不到回到顶部再向下滚动查找。"""
        def match(nodes):
            for n in nodes:
                if pred(n) and n.visible and 0 <= n.center[1] <= self.size[1]:
                    return n
            return None

        node = match(self.nodes())
        if node is not None:
            return node, self.nodes()
        self.scroll_top()
        for i in range(max_swipes + 1):
            try:
                nodes = self.nodes()
            except StepError:
                time.sleep(0.6)
                continue
            node = match(nodes)
            if node is not None:
                return node, nodes
            if i < max_swipes:
                self.swipe_up()
        raise StepError(f"滚动查找「{what}」失败")

    def collect_texts(self, max_swipes: int = 4) -> str:
        """收集当前屏幕以及向下滚动若干屏后的所有文字（用于检查下方卡片/列表内容）。"""
        seen = []
        prev_len = -1
        for _ in range(max_swipes + 1):
            try:
                nodes = self.nodes()
            except StepError:
                time.sleep(0.5)
                continue
            for n in nodes:
                if n.text and n.text not in seen:
                    seen.append(n.text)
            if len(seen) == prev_len:
                break
            prev_len = len(seen)
            self.swipe_up()
        return "\n".join(seen)

    def scroll_top(self, times: int = 6) -> None:
        for _ in range(times):
            self.swipe_down()


def first(nodes, text: str = "", cls: str = "", contains: bool = True, pkg: str = "", desc: str = ""):
    for n in nodes:
        if text:
            if contains and text not in n.text:
                continue
            if not contains and n.text != text:
                continue
        if cls and cls not in n.cls:
            continue
        if pkg and n.pkg != pkg:
            continue
        if desc and desc not in n.desc:
            continue
        return n
    return None


def all_nodes(nodes, text: str = "", cls: str = "", contains: bool = True, pkg: str = ""):
    out = []
    for n in nodes:
        if text:
            if contains and text not in n.text:
                continue
            if not contains and n.text != text:
                continue
        if cls and cls not in n.cls:
            continue
        if pkg and n.pkg != pkg:
            continue
        out.append(n)
    return out


def has_text(nodes, text: str, pkg: str = "", contains: bool = True) -> bool:
    return first(nodes, text=text, pkg=pkg, contains=contains) is not None


class Driver:
    def __init__(self, ui: Ui, server: str, pair_code: str, out_dir: Path) -> None:
        self.ui = ui
        self.adb = ui.adb
        self.server = server.rstrip("/")
        self.pair_code = pair_code
        self.out_dir = out_dir
        self.checks = []
        self.notes = []
        self.discovery_found = False

    # -------------------------------------------------------------- 结果记录
    def check(self, name: str, cond: bool, detail: str = "") -> bool:
        ok = bool(cond)
        self.checks.append({"name": name, "ok": ok, "detail": detail})
        line = ("[PASS] " if ok else "[FAIL] ") + name + (f" — {detail}" if detail else "")
        log(line)
        return ok

    def note(self, text: str) -> None:
        self.notes.append(text)
        info(text)

    def state(self):
        with urllib.request.urlopen(self.server + "/state", timeout=10) as r:
            return json.load(r)

    def revoke_tokens(self):
        req = urllib.request.Request(self.server + "/revoke-tokens", data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    def ctl_post(self, path: str):
        req = urllib.request.Request(self.server + path, data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    # -------------------------------------------------------------- 应用操作
    def start_app(self) -> None:
        """启动 App 并等首帧。模拟器软件渲染很慢时 `am start -W` 可能超时，
        此时退回不带 -W 的启动，由后续的界面等待判定是否真的启动成功。"""
        try:
            self.adb.shell(f"am start -W -n {APP_ACTIVITY}", timeout=150)
        except subprocess.TimeoutExpired:
            info("am start -W 超时，改为不等待首帧直接启动并继续等待界面")
            self.adb.shell(f"am start -n {APP_ACTIVITY}", timeout=30)

    def launch(self) -> None:
        self.adb.shell(f"am force-stop {APP_PKG}")
        time.sleep(0.4)
        self.start_app()
        self.ui.wait(lambda n: has_text([n], "① 连接电脑"), "App 主界面", 45)

    def edit_texts(self, nodes=None):
        nodes = nodes if nodes is not None else self.ui.nodes()
        return [n for n in all_nodes(nodes, cls="android.widget.EditText", pkg=APP_PKG) if n.visible]

    def type_into(self, node: Node, text: str, clear: bool = True) -> None:
        self.ui.tap(node)
        time.sleep(0.4)
        if clear:
            self.adb.shell("input keyevent 123")
            self.adb.shell("input keyevent 67 67 67 67 67 67 67 67 67 67 67 67")
            time.sleep(0.2)
        self.adb.shell("input text " + shlex.quote(text))
        time.sleep(0.4)
        self.ui.hide_ime()
        time.sleep(0.3)

    def tap_button(self, text: str, contains: bool = False) -> None:
        node, _ = self.ui.find_scroll(
            lambda n: n.cls.endswith("Button") and n.text and (text in n.text if contains else n.text == text),
            f"按钮「{text}」",
        )
        self.ui.tap(node)

    def scroll_to_button(self, text: str) -> Node:
        node, _ = self.ui.find_scroll(
            lambda n: n.cls.endswith("Button") and n.text and text in n.text, f"按钮「{text}」"
        )
        return node

    def tap_spinner(self, index: int, expected_item: str) -> None:
        """点开第 index 个 Spinner（0=打印机，1=份数），在弹窗里选 expected_item。"""
        # 先回到页面顶部，保证「打印机」和「份数」两个下拉框都在可视范围内，避免把份数框当成打印机框
        self.ui.scroll_top()
        spinners = []
        for attempt in range(14):
            nodes = self.ui.nodes()
            spinners = [n for n in all_nodes(nodes, cls="android.widget.Spinner", pkg=APP_PKG) if n.visible]
            if len(spinners) > index:
                break
            self.ui.swipe_up()
        if len(spinners) <= index:
            raise StepError(f"找不到第 {index + 1} 个下拉框（当前 {len(spinners)} 个）")
        self.ui.tap(spinners[index])
        time.sleep(0.7)
        self.ui.wait(lambda n: n.text == expected_item, f"下拉选项「{expected_item}」", 6, 0.4)
        nodes = self.ui.nodes()
        node = first(nodes, text=expected_item, contains=False, pkg=APP_PKG)
        if node is None:
            raise StepError(f"下拉选项「{expected_item}」未找到")
        self.ui.tap(node)
        time.sleep(0.6)

    # -------------------------------------------------------------- 文件选择器
    def _open_drawer(self) -> None:
        nodes = self.ui.nodes()
        for n in nodes:
            d = (n.desc or "").lower()
            if "show roots" in d or "open navigation" in d or "navigation drawer" in d or "打开导航" in (n.desc or ""):
                self.ui.tap(n)
                time.sleep(0.9)
                return

    def _tap_picker_item(self, predicate, what: str, max_swipes: int = 4) -> bool:
        for _ in range(max_swipes + 1):
            nodes = self.ui.nodes()
            for n in nodes:
                if is_picker_node(n) and predicate(n):
                    self.ui.tap(n)
                    time.sleep(1.0)
                    return True
            self.ui.swipe_up()
        return False

    def _goto_downloads_root(self) -> None:
        self._open_drawer()
        ok = self._tap_picker_item(lambda n: n.text in ("Downloads", "下载"), "侧栏 Downloads")
        if not ok:
            self.note("文件选择器侧栏未找到 Downloads 项")

    def _goto_device_root(self) -> bool:
        self._open_drawer()
        ok = self._tap_picker_item(
            lambda n: any(k in n.text for k in ("emulator", "sdk_gphone", "Android SDK", "x86_64", "Pixel")),
            "侧栏内部存储",
        )
        if not ok:
            return False
        time.sleep(0.6)
        return self._tap_picker_item(lambda n: n.text == "Download", "Download 目录")

    def _find_file_node(self, name: str):
        nodes = self.ui.nodes()
        for n in nodes:
            if is_picker_node(n) and n.text and (n.text == name or n.text.startswith(name) or name.startswith(n.text)):
                return n
        # 某些机型对长文件名截断显示
        short = name[:8]
        for n in nodes:
            if is_picker_node(n) and n.text and n.text.startswith(short):
                return n
        return None

    def pick_files(self, names, multi: bool = False) -> None:
        self.tap_button("选择文件（可多选）")
        time.sleep(1.2)
        self.ui.wait(lambda n: is_picker_node(n), "系统文件选择器", 12, 0.5)
        time.sleep(0.6)

        node = self._find_file_node(names[0])
        if node is None:
            self._goto_downloads_root()
            node = self._find_file_node(names[0])
        if node is None:
            # 兜底：从内部存储根目录进入 Download 文件夹
            if self._goto_device_root():
                node = self._find_file_node(names[0])
        if node is None:
            self.ui.snapshot("picker_missing_" + names[0][:6])
            raise StepError(f"系统文件选择器里找不到文件「{names[0]}」（已截图与保存界面树）")

        if not multi:
            self.ui.tap(node)
            time.sleep(1.2)
            self.ui.find_scroll(lambda n: n.pkg == APP_PKG and n.text and "已选择" in n.text, "返回 App 并显示已选择文件", 6)
            time.sleep(0.4)
            return

        # 多选：长按第一个 → 点第二个 → 点右上角确认
        x, y = node.center
        self.adb.shell(f"input swipe {x} {y} {x} {y} 900")
        time.sleep(0.9)
        node2 = self._find_file_node(names[1])
        if node2 is None:
            self.ui.snapshot("picker_multiselect_missing_" + names[1][:6])
            raise StepError(f"多选时找不到第二个文件「{names[1]}」")
        self.ui.tap(node2)
        time.sleep(0.7)
        nodes = self.ui.nodes()
        action = None
        for n in nodes:
            t = (n.text or "") + "|" + (n.desc or "")
            if any(k in t for k in ("Select", "SELECT", "Open", "OPEN", "Done", "DONE", "选择", "确定", "打开")) and is_picker_node(n):
                if n.cls.endswith("Button") or n.clickable:
                    action = n
                    break
        if action is None:
            self.ui.snapshot("picker_multiselect_no_action")
            raise StepError("多选后找不到文件选择器的确认按钮")
        self.ui.tap(action)
        time.sleep(1.2)
        self.ui.find_scroll(lambda n: n.pkg == APP_PKG and n.text and "已选择 2 个文件" in n.text, "返回 App 并显示已选择 2 个文件", 6)
        time.sleep(0.4)

    def close_picker_if_open(self) -> None:
        """如果系统文件选择器还停在前台，按返回键退回 App，避免后续步骤在错误的界面里操作。"""
        try:
            nodes = self.ui.nodes()
        except StepError:
            return
        if any(is_picker_node(n) for n in nodes):
            self.adb.shell("input keyevent 4")
            time.sleep(1.0)
            try:
                nodes = self.ui.nodes()
                if any(is_picker_node(n) for n in nodes):
                    self.adb.shell("input keyevent 4")
                    time.sleep(1.0)
            except StepError:
                pass

    def clear_files(self) -> None:
        self.tap_button("清空")
        time.sleep(0.4)

    # ---------------------------------------------------------------- 场景步骤
    def run(self) -> int:
        fatal = False
        try:
            self.stage_launch_and_discovery()
            self.stage_connect_and_pair()
            self.stage_restart_persistence()
            self.stage_print_success()
            self.stage_non_default_failure()
            self.stage_auto_repair()
            self.stage_missing_printer_large_upload()
            self.stage_unsupported_and_oversize()
            self.stage_multiselect()
            self.stage_discovery_tap()
        except StepError as exc:
            fatal = True
            self.check("测试流程未中断地跑完", False, f"中断原因：{exc}")
            log(traceback.format_exc())
        except Exception as exc:  # noqa: BLE001
            fatal = True
            self.check("测试流程未中断地跑完", False, f"异常：{type(exc).__name__}: {exc}")
            log(traceback.format_exc())
        finally:
            try:
                self.ui.snapshot("final")
            except Exception:
                pass
            self.write_report()
        passed = sum(1 for c in self.checks if c["ok"])
        failed = sum(1 for c in self.checks if not c["ok"])
        log(f"[RESULT] 互通测试：{passed} 项通过，{failed} 项失败" + ("（流程中途中断）" if fatal else ""))
        return 0 if failed == 0 else 1

    # ---- 1. 启动与自动发现
    def stage_launch_and_discovery(self) -> None:
        self.launch()
        self.ui.snapshot("launch")
        try:
            hint_node = self.ui.wait(
                lambda n: n.pkg == APP_PKG and n.cls.endswith("TextView")
                and ("未发现电脑" in n.text or "发现 " in n.text and "台电脑" in n.text),
                "自动发现结束",
                14,
            )
            hint = hint_node.text
        except StepError as exc:
            hint = ""
            self.check("打开 App 后自动发现流程结束并给出提示", False, str(exc))
        else:
            self.check("打开 App 后自动发现流程结束并给出提示", True, hint[:80])
        found = "发现 " in hint and "台电脑" in hint and "未发现" not in hint
        self.discovery_found = found
        self.note(f"模拟器内 UDP 自动发现结果：{'发现电脑' if found else '未发现电脑'}")
        if found:
            self.check("打开 App 自动发现：UDP 45679 广播得到电脑端应答并列出电脑", True, hint[:60])
        else:
            self.note("模拟器处于 QEMU 用户态 NAT（10.0.2.x）；若这里没发现电脑，可能是模拟器网络不转发广播，"
                      "后续改用「手动填 IP」继续验证，并在末尾单独复测自动发现点击连接。")

    # ---- 2. 手动连接 + 错码 + 正确码
    def stage_connect_and_pair(self) -> None:
        ets = self.edit_texts()
        if len(ets) != 1:
            raise StepError(f"主界面应只有 1 个地址输入框，实际 {len(ets)} 个")
        self.type_into(ets[0], ADDR)
        self.ui.snapshot("address_typed")
        self.tap_button("连接")
        self.ui.wait(lambda n: n.text and "6 位配对码" in n.text and n.pkg == APP_PKG, "提示输入配对码", 12)
        nodes = self.ui.nodes()
        need_texts = [n.text for n in nodes if "请输入电脑端显示的 6 位配对码" in n.text]
        self.check("手动输入 IP:端口 后 ping 成功并出现配对码输入区", bool(need_texts), (need_texts[0] if need_texts else "")[:70])
        self.ui.snapshot("need_pair")

        # 错误配对码
        ets = self.edit_texts()
        if len(ets) < 2:
            raise StepError("配对面板已出现，但找不到配对码输入框")
        self.type_into(ets[1], "000000")
        self.ui.snapshot("wrong_code_typed")
        self.tap_button("配对")
        self.ui.wait(lambda n: n.text and "配对码错误" in n.text and n.pkg == APP_PKG, "配对码错误提示", 10)
        nodes = self.ui.nodes()
        wrong_msgs = [n.text for n in nodes if "配对码错误" in n.text and n.pkg == APP_PKG]
        self.check("错误配对码：手机端显示中文错误提示", bool(wrong_msgs), (wrong_msgs[0] if wrong_msgs else "")[:60])
        st = self.state()
        self.check("错误配对码：电脑端记录 1 次配对失败", st["pair_fail"] == 1 and st["pair_ok"] == 0,
                   f"pair_fail={st['pair_fail']} pair_ok={st['pair_ok']}")
        self.ui.snapshot("wrong_code_rejected")

        # 正确配对码（先清空输入框）
        ets = self.edit_texts()
        self.type_into(ets[1], self.pair_code)
        self.tap_button("配对")
        self.ui.wait(lambda n: n.text and "已配对，重启 App 免再配对" in n.text and n.pkg == APP_PKG, "配对成功", 14)
        self.ui.find_scroll(lambda n: n.text and f"系统默认打印机：{DEFAULT_PRINTER}" in n.text and n.pkg == APP_PKG, "打印机列表就绪", 6)
        time.sleep(0.4)
        self.ui.snapshot("connected")
        texts = self.ui.collect_texts(4)
        self.check("正确配对码：手机端进入已配对状态", "已配对，重启 App 免再配对" in texts)
        self.check("手机端显示电脑端返回的默认打印机与台数", f"系统默认打印机：{DEFAULT_PRINTER}" in texts and "共 2 台" in texts)
        spinner_txt = next((t for t in texts.splitlines() if DEFAULT_PRINTER in t), "")
        self.check("打印机下拉框默认选中电脑端默认打印机", DEFAULT_PRINTER in spinner_txt and "（默认）" in spinner_txt, spinner_txt[:80])

        st = self.state()
        devs = [d for d in st["pair_devices"] if d["ok"]]
        self.check("电脑端记录配对成功 1 次并带手机型号", st["pair_ok"] == 1 and len(devs) == 1,
                   f"pair_ok={st['pair_ok']}, device={devs[0]['device'] if devs else '—'}")

    # ---- 3. 重启免配对
    def stage_restart_persistence(self) -> None:
        before = self.state()
        self.adb.shell(f"am force-stop {APP_PKG}")
        time.sleep(0.6)
        self.start_app()
        self.ui.wait(lambda n: n.text and "已配对，重启 App 免再配对" in n.text and n.pkg == APP_PKG, "重启后自动连接", 30)
        self.ui.snapshot("restart_auto_connected")
        texts = self.ui.collect_texts(4)
        self.check("杀掉 App 重开：用保存的 token 自动连接，无需再配对", "已配对，重启 App 免再配对" in texts and "6 位配对码" not in texts)
        after = self.state()
        self.check("重启免配对：电脑端未产生新的配对请求", after["pair_ok"] == before["pair_ok"],
                   f"pair_ok {before['pair_ok']} -> {after['pair_ok']}")

    # ---- 4. 正常打印（中文/空格/括号文件名，2 份）
    def stage_print_success(self) -> None:
        before = self.state()
        self.pick_files([FILE_MAIN])
        texts = self.ui.collect_texts(2)
        self.check("SAF 选文件后 App 显示文件名", "已选择 1 个文件" in texts and FILE_MAIN in texts,
                   next((t for t in texts.splitlines() if FILE_MAIN in t), "")[:70])
        self.ui.snapshot("file_selected")

        # 份数改成 2
        self.tap_spinner(1, "2 份")
        nodes = self.ui.nodes()
        self.check("份数下拉框可切换为 2 份", has_text(nodes, "2 份", pkg=APP_PKG, contains=False))

        self.tap_button("开始打印")
        self.ui.wait(lambda n: n.text and "本次共 1 个文件" in n.text and n.pkg == APP_PKG, "打印完成汇总", 40)
        self.ui.snapshot("print_success")
        texts = self.ui.collect_texts(5)
        self.check("打印成功：手机端显示本次成功 1 个、失败 0 个", "成功 1 个，失败 0 个" in texts)
        self.check("打印成功：文件行显示电脑端返回的「已提交打印队列」", "已提交打印队列（模拟打印后端提交，共 2 份）" in texts)
        self.check("打印成功：最近打印记录出现该文件（带 ✔）", f"✔ {FILE_MAIN}" in texts,
                   f"✔ {FILE_MAIN}")
        self.check("打印成功：最近打印记录显示打印机/份数/结果", f"打印机：{DEFAULT_PRINTER}　份数：2" in texts and "结果：已提交打印队列" in texts)

        st = self.state()
        subs = st["submissions"]
        self.check("电脑端只收到 1 次打印提交", len(subs) == len(before["submissions"]) + 1,
                   f"{len(before['submissions'])} -> {len(subs)}")
        last = subs[-1]
        self.check("电脑端收到的文件名保留中文/空格/括号", last["filename"].endswith(FILE_MAIN), last["filename"])
        self.check("电脑端收到正确份数 2 与默认打印机", last["copies"] == 2 and last["printer"] == DEFAULT_PRINTER,
                   f"copies={last['copies']} printer={last['printer']}")
        local_sha = hashlib.sha256(MAIN_CONTENT.encode("utf-8")).hexdigest()
        self.check("电脑端收到的文件字节与手机端所选文件完全一致（SHA256）", last["sha256"] == local_sha,
                   f"size={last['size']} sha={last['sha256'][:12]}…")

    # ---- 5. 指定非默认打印机 + 系统错误原文
    def stage_non_default_failure(self) -> None:
        before = self.state()
        self.tap_spinner(0, FAIL_PRINTER_ITEM)
        self.ui.snapshot("non_default_selected")
        nodes = self.ui.nodes()
        texts = "\n".join(n.text for n in nodes)
        self.check("打印机下拉框可切换到非默认打印机", FAIL_PRINTER_ITEM in texts or (f"{FAIL_PRINTER} · 离线" in texts), FAIL_PRINTER)
        self.tap_button("开始打印")
        self.ui.wait(lambda n: n.text and "本次共 1 个文件" in n.text and "失败 1 个" in n.text and n.pkg == APP_PKG,
                     "非默认打印机打印失败汇总", 40)
        self.ui.snapshot("print_failed")
        texts = self.ui.collect_texts(5)
        nodes = self.ui.nodes()
        fail_line = next((t for t in texts.splitlines() if t.startswith("✘ 打印失败")), "")
        self.check("非默认打印机失败：手机端显示电脑端回传的系统错误原文",
                   "错误码 1801" in texts and "打印机名称无效" in texts, fail_line[:100])
        self.check("失败任务的最近打印记录带 ✘ 与错误结果", f"✘ {FILE_MAIN}" in texts and "结果：调用系统打印接口（printto）失败" in texts)
        st = self.state()
        subs = st["submissions"]
        self.check("电脑端收到提交到非默认打印机的请求", len(subs) == len(before["submissions"]) + 1 and subs[-1]["printer"] == FAIL_PRINTER,
                   f"printer={subs[-1]['printer']}")
        self.check("失败任务也写入电脑端任务记录", bool(st["jobs"]) and st["jobs"][0]["ok"] is False and st["jobs"][0]["printer"] == FAIL_PRINTER)

    # ---- 6. 电脑端清空 token 后，手机端 401 自动用保存的配对码重配
    def stage_auto_repair(self) -> None:
        before = self.state()
        self.revoke_tokens()
        self.tap_button("刷新")
        self.ui.find_scroll(
            lambda n: n.text and ("已刷新打印机列表" in n.text or "刷新打印机失败" in n.text) and n.pkg == APP_PKG,
            "自动重配后刷新结果",
            8,
        )
        time.sleep(0.4)
        self.ui.snapshot("auto_repaired")
        self.ui.scroll_top()
        texts = self.ui.collect_texts(6)
        self.check("电脑端 token 失效（401）后，手机端自动用保存的配对码重配并恢复", "已刷新打印机列表（共 2 台）" in texts
                   and "已配对，重启 App 免再配对" in texts)
        st = self.state()
        self.check("电脑端确认收到 1 次自动重配请求", st["pair_ok"] == before["pair_ok"] + 1,
                   f"pair_ok {before['pair_ok']} -> {st['pair_ok']}")

        # 把打印机切回默认，便于后续步骤
        self.tap_spinner(0, DEFAULT_PRINTER_ITEM)
        nodes = self.ui.nodes()
        self.check("重新配对后可继续切换打印机", any(DEFAULT_PRINTER in n.text for n in nodes))

    # ---- 6b. 大文件上传过程中目标打印机在电脑端消失（404 提前拒绝）
    def stage_missing_printer_large_upload(self) -> None:
        before = self.state()
        self.clear_files()
        self.pick_files([FILE_MID])
        self.tap_spinner(0, FAIL_PRINTER_ITEM)
        self.ctl_post("/hide-printer?name=" + urllib.parse.quote(FAIL_PRINTER))
        self.ui.snapshot("missing_printer_selected")
        print_btn = self.scroll_to_button("开始打印")  # 先把按钮滚到可视范围，计时只算点击之后
        started = time.time()
        self.ui.tap(print_btn)
        self.ui.wait(lambda n: n.text and "本次共 1 个文件" in n.text and "失败" in n.text and n.pkg == APP_PKG,
                     "目标打印机消失后打印结束", 90)
        elapsed = time.time() - started
        self.ui.snapshot("missing_printer_result")
        self.ui.scroll_top()
        texts = self.ui.collect_texts(6)
        row = next((t for t in texts.splitlines() if t.startswith("✘") and ("打印机" in t or "上传" in t or "打印失败" in t or "中断" in t)), "")
        self.check("目标打印机在电脑端已不存在：手机端给出「打印机不存在」中文提示", "打印机不存在" in texts and FAIL_PRINTER in texts, row[:120])
        self.check("目标打印机消失后快速失败（不上传 60MB、10 秒内给出结果）", elapsed < 10, f"耗时 {elapsed:.1f}s")
        st = self.state()
        self.check("未生成打印提交与任务记录（电脑端未收到该文件体）",
                   len(st["submissions"]) == len(before["submissions"]) and len(st["jobs"]) == len(before["jobs"]),
                   f"submissions {len(before['submissions'])}->{len(st['submissions'])}, jobs {len(before['jobs'])}->{len(st['jobs'])}")
        self.ctl_post("/show-all")
        self.tap_spinner(0, DEFAULT_PRINTER_ITEM)
        self.clear_files()

    # ---- 7. 不支持类型（本地预检）与超大文件
    def stage_unsupported_and_oversize(self) -> None:
        # 不支持的类型：选择器里可能看不到 .exe（被 MIME 过滤），看到就测
        before = self.state()
        self.clear_files()
        try:
            self.pick_files([FILE_EXE])
            selected = True
        except StepError as exc:
            selected = False
            try:
                self.ui.snapshot("exe_picker_state")
            except Exception:
                pass
            self.close_picker_if_open()
            self.note(f"系统文件选择器未提供 .exe 文件（可能被支持的 MIME 类型过滤），跳过不支持类型的界面用例：{str(exc)[:80]}")
        if selected:
            self.ui.snapshot("exe_selected")
            self.tap_button("开始打印")
            self.ui.wait(lambda n: n.text and "不支持的文件类型" in n.text and n.pkg == APP_PKG, "不支持类型提示", 15)
            self.ui.snapshot("exe_rejected")
            texts = self.ui.collect_texts(2)
            msg = next((t for t in texts.splitlines() if "不支持的文件类型" in t), "")
            self.check("不支持的类型：手机端直接给出中文提示且不上传", "不支持的文件类型" in texts and ".exe" in texts, msg[:90])
            st = self.state()
            self.check("不支持的类型：电脑端未收到该文件", len(st["submissions"]) == len(before["submissions"]))
            self.clear_files()

        # 超大文件（105MB > 100MB）
        before = self.state()
        self.pick_files([FILE_BIG])
        nodes = self.ui.nodes()
        self.check("超过 100MB 的文件可被选中并显示大小", has_text(nodes, "MB", pkg=APP_PKG, contains=True),
                   next((n.text for n in nodes if n.text.endswith("MB")), "")[:40])
        self.ui.snapshot("big_selected")
        self.tap_button("开始打印")
        self.ui.wait(lambda n: n.text and "文件过大" in n.text and n.pkg == APP_PKG, "文件过大提示", 20)
        self.ui.snapshot("big_rejected")
        texts = self.ui.collect_texts(2)
        msg = next((t for t in texts.splitlines() if "文件过大" in t), "")
        self.check("超过 100MB：手机端给出中文提示且不上传", "文件过大" in texts and "超过 100MB 限制" in texts, msg[:90])
        st = self.state()
        self.check("超过 100MB：电脑端未收到该文件", len(st["submissions"]) == len(before["submissions"]))
        self.clear_files()

    # ---- 8. 多选文件
    def stage_multiselect(self) -> None:
        self.pick_files([FILE_MAIN, FILE_SECOND], multi=True)
        self.ui.snapshot("multiselect_done")
        texts = self.ui.collect_texts(2)
        self.check("SAF 可多选：一次选中 2 个文件并逐个列出", "已选择 2 个文件" in texts and FILE_MAIN in texts and FILE_SECOND in texts)

    # ---- 9. 清除数据后重新走「自动发现 → 点选电脑」路径
    def stage_discovery_tap(self) -> None:
        self.adb.shell(f"am force-stop {APP_PKG}")
        self.adb.shell(f"pm clear {APP_PKG}")
        time.sleep(0.6)
        for attempt in range(2):
            self.start_app()
            try:
                self.ui.wait(lambda n: has_text([n], "① 连接电脑"), "App 主界面", 45)
                break
            except StepError:
                if attempt == 1:
                    raise
                self.note("清除数据后首次冷启动 45 秒内未出现主界面，强制停止后重试一次")
                self.adb.shell(f"am force-stop {APP_PKG}")
                time.sleep(1.0)
        try:
            hint_node = self.ui.wait(
                lambda n: n.pkg == APP_PKG and n.cls.endswith("TextView")
                and ("未发现电脑" in n.text or ("发现 " in n.text and "台电脑" in n.text)),
                "自动发现结束",
                20,
            )
        except StepError as exc:
            self.check("清除数据后重新自动发现电脑", False, str(exc))
            return
        self.ui.snapshot("rediscover")
        hint = hint_node.text
        if "未发现电脑" in hint:
            self.check("清除数据后重新自动发现电脑", False, hint[:60])
            return
        self.check("清除数据后重新自动发现电脑", True, hint[:50])
        nodes = self.ui.nodes()
        row = first(nodes, text="连接 ›", contains=False, pkg=APP_PKG) or first(nodes, text="10.0.2.2:8765", contains=True, pkg=APP_PKG)
        if row is None:
            raise StepError("发现了电脑但找不到可点击的设备行")
        self.ui.tap(row)
        self.ui.wait(lambda n: n.pkg == APP_PKG and n.text and "请输入电脑端显示的 6 位配对码" in n.text, "点击设备后进入配对", 20)
        nodes = self.ui.nodes()
        addr_ok = any(n.cls.endswith("EditText") and n.text == "10.0.2.2:8765" for n in nodes) or any(
            "已连接 10.0.2.2:8765" in n.text for n in nodes
        )
        self.check("点击自动发现的电脑：自动填入地址并进入配对（无需手输 IP）", addr_ok,
                   next((n.text for n in nodes if "已连接 10.0.2.2:8765" in n.text), "")[:70])
        self.ui.snapshot("discovery_tap_pair")

    # -------------------------------------------------------------- 输出报告
    def write_report(self) -> None:
        passed = sum(1 for c in self.checks if c["ok"])
        failed = sum(1 for c in self.checks if not c["ok"])
        data = {
            "passed": passed,
            "failed": failed,
            "checks": self.checks,
            "notes": self.notes,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (self.out_dir / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = [
            "# PrintBridge 手机端 ↔ 电脑端 云端互通验证报告",
            "",
            f"- 时间：{data['time']}",
            f"- 结果：**{passed} 项通过，{failed} 项失败**",
            "- 手机端：真实 APK（本仓库同提交源码构建，Android 14 / API 34 模拟器）",
            "- 电脑端：`tests/interop/pc_sim_server.py`（复用真实 PrintBridge 服务端代码，仅把 Windows 打印调用换成模拟后端）",
            "- 模拟器访问电脑端：`10.0.2.2:8765`",
            "",
            "## 检查项",
            "",
            "| # | 结果 | 检查项 | 说明 |",
            "| --- | --- | --- | --- |",
        ]
        for i, c in enumerate(self.checks, 1):
            mark = "✅" if c["ok"] else "❌"
            detail = c["detail"].replace("|", "\\|").replace("\n", " ")[:140]
            lines.append(f"| {i} | {mark} | {c['name']} | {detail} |")
        if self.notes:
            lines += ["", "## 备注与观察", ""]
            lines += [f"- {n}" for n in self.notes]
        lines += ["", "## 产物", "", "- `screens/`：操作过程截图（按步骤编号）", "- `dumps/`：对应 UI 界面树 XML", "- `server/`：电脑端模拟服务日志、任务记录与最终状态"]
        (self.out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def prepare_files(files_dir: Path, out_dir: Path) -> None:
    files_dir.mkdir(parents=True, exist_ok=True)
    (files_dir / FILE_MAIN).write_text(MAIN_CONTENT, encoding="utf-8")
    (files_dir / FILE_SECOND).write_text(SECOND_CONTENT, encoding="utf-8")
    big = files_dir / FILE_BIG
    with open(big, "wb") as fp:
        fp.truncate(105 * 1024 * 1024)
    mid = files_dir / FILE_MID
    with open(mid, "wb") as fp:
        chunk = b"B" * (1024 * 1024)
        for _ in range(60):
            fp.write(chunk)
    exe = files_dir / FILE_EXE
    with open(exe, "wb") as fp:
        fp.write(b"MZ" + b"\x00" * 1022)


def push_files(adb: Adb, files_dir: Path, names) -> None:
    for name in names:
        rc, out, err = adb.run("push", str(files_dir / name), "/sdcard/Download/" + name, timeout=300)
        log(f"[INFO] adb push {name}: rc={rc} {out.strip()[:80]} {err.strip()[:80]}")
    # 触发媒体库扫描，尽量让 DocumentsUI 的 Downloads 根目录直接显示这些文件
    for name in names:
        encoded = urllib.parse.quote("/sdcard/Download/" + name)
        adb.shell(
            f'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "file://{encoded}" >/dev/null 2>&1; '
            f'content call --uri content://media --method scan_file --arg "/sdcard/Download/{name}" >/dev/null 2>&1'
        )
        time.sleep(0.4)
    time.sleep(1.2)
    out = adb.shell("ls -l /sdcard/Download/")
    log("[INFO] 模拟器 Download 目录：\n" + out.strip())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--server", default="http://127.0.0.1:8799")
    ap.add_argument("--pair-code", default="246810")
    args = ap.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    adb = Adb()
    rc, out, err = adb.run("wait-for-device", timeout=120)
    log(f"[INFO] wait-for-device rc={rc}")
    for _ in range(60):
        boot = adb.shell("getprop sys.boot_completed").strip()
        if boot == "1":
            break
        time.sleep(2)
    adb.shell("settings put global window_animation_scale 0; settings put global transition_animation_scale 0; settings put global animator_duration_scale 0")
    # 软件渲染的模拟器上系统桌面容易 ANR，弹窗会盖住被测 App 并让 uiautomator 只看到弹窗；隐藏系统错误弹窗
    adb.shell("settings put global hide_error_dialogs 1; settings put secure anr_show_background 0")
    adb.shell("am broadcast -a android.intent.action.CLOSE_SYSTEM_DIALOGS >/dev/null 2>&1 || true")
    adb.shell("input keyevent 82")
    adb.shell("wm dismiss-keyguard || true")
    log("[INFO] " + adb.shell("getprop ro.build.version.release").strip() + " / " + adb.shell("getprop ro.product.model").strip())

    files_dir = out_dir / "files"
    prepare_files(files_dir, out_dir)
    push_files(adb, files_dir, [FILE_MAIN, FILE_SECOND, FILE_MID, FILE_BIG, FILE_EXE])

    ui = Ui(adb, out_dir)
    driver = Driver(ui, args.server, args.pair_code, out_dir)
    return driver.run()


if __name__ == "__main__":
    raise SystemExit(main())
