# -*- coding: utf-8 -*-
"""PrintBridge 电脑端入口：Tkinter 常驻界面 + 系统托盘 + 单实例 + 防火墙放行。

用法：
    python main.py              # 启动界面
    python main.py --headless   # 无界面（等同 python -m printbridge.server）
"""
from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import time
import webbrowser
from pathlib import Path

# 保证以脚本方式（含 启动.bat、PyInstaller 单文件）运行时可以导入 printbridge 包
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from printbridge import APP_NAME, APP_TITLE, VERSION  # noqa: E402
from printbridge.config import DataStore, UDP_PORT, resolve_data_dir  # noqa: E402
from printbridge.server import PortInUseError, PrintBridgeService  # noqa: E402
from printbridge.utils import get_lan_ips, setup_logging  # noqa: E402
from printbridge.winutil import (  # noqa: E402
    acquire_single_instance,
    ensure_firewall_rules,
    is_autostart_enabled,
    release_single_instance,
    set_autostart,
)

APP_TITLE_FULL = f"{APP_NAME} {APP_TITLE}"


# --------------------------------------------------------------------- helpers
def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def resource_path(*parts: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else _HERE
    return root.joinpath(*parts)


def make_icon_image(size: int = 64):
    """用 Pillow 画一个蓝色打印机图标（托盘与窗口图标共用）。"""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([1, 1, size - 2, size - 2], radius=max(4, size // 6), fill=(31, 111, 235, 255))
    white = (255, 255, 255, 255)
    # 上方进纸
    draw.rounded_rectangle(
        [size * 0.22, size * 0.12, size * 0.78, size * 0.40], radius=size * 0.03, fill=white
    )
    # 机身
    draw.rounded_rectangle(
        [size * 0.10, size * 0.36, size * 0.90, size * 0.68], radius=size * 0.07, fill=white
    )
    # 状态指示灯
    draw.ellipse([size * 0.70, size * 0.43, size * 0.79, size * 0.52], fill=(21, 128, 61, 255))
    # 出纸
    draw.rounded_rectangle(
        [size * 0.24, size * 0.56, size * 0.76, size * 0.90], radius=size * 0.03, fill=(219, 234, 254, 255)
    )
    draw.rounded_rectangle(
        [size * 0.28, size * 0.61, size * 0.72, size * 0.86], radius=size * 0.02, fill=white
    )
    for i in range(3):
        y = size * (0.67 + i * 0.06)
        draw.line(
            [size * 0.35, y, size * 0.65, y], fill=(31, 111, 235, 255), width=max(1, int(size * 0.035))
        )
    return img


def qr_matrix(data: str):
    """生成二维码矩阵（不含静区），未安装 qrcode 库时返回 None。"""
    try:
        import qrcode

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=1,
            border=0,
        )
        qr.add_data(data)
        qr.make(fit=True)
        return qr.get_matrix()
    except Exception:
        return None


def open_path(path: str) -> None:
    if os.name == "nt":
        os.startfile(path)  # type: ignore[attr-defined]
        return
    import subprocess

    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, path])


WHITE = "#ffffff"
BG = "#f3f6fb"
CARD_BORDER = "#dbe4f0"
TEXT = "#1f2937"
MUTED = "#6b7280"
PRIMARY = "#1f6feb"
OK = "#15803d"
BAD = "#b91c1c"
WARN = "#b45309"


def run_gui(args: argparse.Namespace) -> int:
    enable_dpi_awareness()

    import tkinter as tk
    from tkinter import messagebox, ttk

    def show_fatal(message: str, title: str = APP_TITLE_FULL) -> None:
        """在还没有主窗口时弹出一个临时 Tk 消息框。"""
        tmp = tk.Tk()
        tmp.withdraw()
        messagebox.showerror(title, message, parent=tmp)
        tmp.destroy()

    if not acquire_single_instance():
        show_fatal(
            f"{APP_NAME} 已经在运行。\n\n请查看屏幕右下角系统托盘中的打印机图标，或检查任务栏中已打开的窗口。",
            APP_TITLE_FULL + " - 已在运行",
        )
        return 0

    data_dir = resolve_data_dir(args.data_dir)
    frozen = bool(getattr(sys, "frozen", False))
    logger = setup_logging(data_dir, console=not frozen)
    try:
        store = DataStore(data_dir, port_override=args.port)
    except Exception as exc:  # noqa: BLE001
        show_fatal(f"初始化数据目录失败：{data_dir}\n{exc}")
        release_single_instance()
        return 3

    service = PrintBridgeService(
        store=store,
        host="0.0.0.0",
        port=store.port,
        udp_port=UDP_PORT,
        enable_udp=True,
        logger=logger,
    )
    try:
        service.start()
    except PortInUseError as exc:
        logger.error("%s", exc)
        show_fatal(str(exc), APP_TITLE_FULL + " - 启动失败")
        release_single_instance()
        return 2
    except Exception as exc:  # noqa: BLE001
        logger.exception("服务启动失败")
        show_fatal(f"服务启动失败：{type(exc).__name__}: {exc}", APP_TITLE_FULL + " - 启动失败")
        release_single_instance()
        return 3

    # ---------------------------------------------------------------- GUI 构建
    root = tk.Tk()
    root.withdraw()
    root.title(f"{APP_TITLE_FULL}  v{VERSION}")
    root.configure(bg=BG)
    root.geometry("940x800")
    root.minsize(880, 720)

    style = ttk.Style(root)
    try:
        if "vista" in style.theme_names():
            style.theme_use("vista")
        else:
            style.theme_use("clam")
    except Exception:
        pass
    style.configure("Treeview", rowheight=26, font=("Microsoft YaHei UI", 9))
    style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))
    style.configure("TButton", font=("Microsoft YaHei UI", 9))
    style.configure("TCheckbutton", background=WHITE, font=("Microsoft YaHei UI", 9))

    ui_font = ("Microsoft YaHei UI", 10)
    bold_font = ("Microsoft YaHei UI", 10, "bold")
    small_font = ("Microsoft YaHei UI", 9)

    # 窗口与托盘图标
    try:
        ico_file = resource_path("assets", "printbridge.ico")
        if ico_file.exists():
            root.iconbitmap(default=str(ico_file))
    except Exception:
        pass
    try:
        from PIL import ImageTk

        _icon_img = ImageTk.PhotoImage(make_icon_image(64))
        root.iconphoto(True, _icon_img)
    except Exception:
        _icon_img = None

    cmd_queue: "queue.Queue[str]" = queue.Queue()
    state = {
        "lan_ips": get_lan_ips() or [],
        "qr": None,
        "firewall_done": False,
        "quitting": False,
        "tray": None,
        "tray_ready": False,
        "jobs_snapshot": None,
        "printers_snapshot": None,
        "refresh_busy": False,
    }

    # ----- 顶部标题栏
    header = tk.Frame(root, bg=PRIMARY, height=64)
    header.pack(fill="x")
    header.pack_propagate(False)
    tk.Label(
        header, text=f"🖨  {APP_TITLE_FULL}", bg=PRIMARY, fg=WHITE, font=("Microsoft YaHei UI", 15, "bold")
    ).pack(side="left", padx=18, pady=12)
    status_chip = tk.Label(
        header, text="● 服务运行中", bg="#1b5fc9", fg="#d1fae5", font=bold_font, padx=12, pady=4
    )
    status_chip.pack(side="right", padx=18, pady=14)
    tk.Label(header, text=f"v{VERSION}", bg=PRIMARY, fg="#dbeafe", font=small_font).pack(
        side="right", padx=6, pady=16
    )

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=14, pady=12)

    def card(parent) -> tk.Frame:
        outer = tk.Frame(parent, bg=CARD_BORDER, bd=0, highlightthickness=0)
        inner = tk.Frame(outer, bg=WHITE)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        return outer, inner

    # ----- 卡片 1：服务信息 + 配对码
    top_card, top_inner = card(body)
    top_card.pack(fill="x", pady=(0, 10))

    left = tk.Frame(top_inner, bg=WHITE)

    def kv_row(parent, key: str, value_font=None, value_fg=TEXT, wrap: int = 0) -> tk.Label:
        row = tk.Frame(parent, bg=WHITE)
        row.pack(fill="x", pady=3)
        tk.Label(row, text=key, bg=WHITE, fg=MUTED, font=ui_font, width=14, anchor="w").pack(side="left")
        val = tk.Label(
            row, text="", bg=WHITE, fg=value_fg, font=value_font or ui_font, anchor="w",
            justify="left", wraplength=wrap or 0,
        )
        val.pack(side="left", fill="x", expand=True)
        return val

    url_var = tk.StringVar(value="")
    ips_var = tk.StringVar(value="")
    http_var = tk.StringVar(value="")
    udp_var = tk.StringVar(value="")
    row = tk.Frame(left, bg=WHITE)
    row.pack(fill="x", pady=3)
    tk.Label(row, text="访问地址", bg=WHITE, fg=MUTED, font=ui_font, width=14, anchor="w").pack(side="left")
    url_label = tk.Label(row, textvariable=url_var, bg=WHITE, fg=PRIMARY, font=("Consolas", 12, "bold"))
    url_label.pack(side="left")
    kv_row(left, "本机局域网 IP", value_font=("Consolas", 11, "bold")).configure(textvariable=ips_var)
    kv_row(left, "HTTP 端口").configure(textvariable=http_var)
    kv_row(left, "UDP 自动发现", wrap=520).configure(textvariable=udp_var)

    # 配对码
    code_row = tk.Frame(left, bg=WHITE)
    code_row.pack(fill="x", pady=(8, 2))
    tk.Label(code_row, text="6 位配对码", bg=WHITE, fg=MUTED, font=ui_font, width=14, anchor="w").pack(
        side="left"
    )
    code_var = tk.StringVar(value="")
    code_label = tk.Label(
        code_row, textvariable=code_var, bg="#eef4ff", fg="#1558c0", font=("Consolas", 28, "bold"), padx=14, pady=2
    )
    code_label.pack(side="left")
    tk.Label(
        code_row, text="  在手机 App 首次连接时输入", bg=WHITE, fg=MUTED, font=small_font
    ).pack(side="left")

    # 按钮区
    btn_row = tk.Frame(left, bg=WHITE)
    btn_row.pack(fill="x", pady=(10, 2))

    def make_btn(parent, text: str, command, primary: bool = False, width: int = 0) -> tk.Button:
        kwargs = {}
        if width:
            kwargs["width"] = width
        return tk.Button(
            parent,
            text=text,
            command=command,
            font=("Microsoft YaHei UI", 9),
            relief="flat",
            cursor="hand2",
            bg=PRIMARY if primary else "#eef3fb",
            fg=WHITE if primary else "#1f4f9e",
            activebackground="#1558c0" if primary else "#dbe8fb",
            activeforeground=WHITE if primary else "#1f4f9e",
            padx=9,
            pady=6,
            bd=0,
            highlightthickness=0,
            **kwargs,
        )

    # ----- 右侧：二维码
    right = tk.Frame(top_inner, bg=WHITE)
    right.pack(side="right", padx=16, pady=12)
    left.pack(side="left", fill="both", expand=True, padx=(16, 4), pady=12)
    qr_canvas = tk.Canvas(right, width=150, height=150, bg=WHITE, highlightthickness=1, highlightbackground="#dbe4f0")
    qr_canvas.pack()
    qr_hint = tk.Label(right, text="手机扫码一次完成地址+配对", bg=WHITE, fg=MUTED, font=small_font)
    qr_hint.pack(pady=(4, 0))

    # ----- 卡片 2：打印机
    pr_card, pr_inner = card(body)
    pr_card.pack(fill="x", pady=(0, 10))
    pr_head = tk.Frame(pr_inner, bg=WHITE)
    pr_head.pack(fill="x", padx=16, pady=(10, 2))
    tk.Label(pr_head, text="系统打印机", bg=WHITE, fg=TEXT, font=bold_font).pack(side="left")
    default_printer_var = tk.StringVar(value="")
    default_printer_label = tk.Label(pr_head, textvariable=default_printer_var, bg=WHITE, fg=OK, font=ui_font)
    default_printer_label.pack(side="left", padx=(12, 0))
    printer_list = tk.Listbox(
        pr_inner, height=5, font=("Microsoft YaHei UI", 9), bd=0, highlightthickness=0, activestyle="none",
        selectbackground="#e0eaf9", selectforeground=TEXT, bg="#fafcff", fg=TEXT,
    )
    printer_list.pack(fill="x", padx=16, pady=(2, 10))

    # ----- 卡片 3：最近打印任务
    jobs_card, jobs_inner = card(body)
    jobs_card.pack(fill="both", expand=True)
    jobs_head = tk.Frame(jobs_inner, bg=WHITE)
    jobs_head.pack(fill="x", padx=16, pady=(10, 4))
    tk.Label(jobs_head, text="最近打印任务", bg=WHITE, fg=TEXT, font=bold_font).pack(side="left")
    tk.Label(jobs_head, text="（手机提交的任务会实时出现在这里）", bg=WHITE, fg=MUTED, font=small_font).pack(
        side="left", padx=(8, 0)
    )

    tree_wrap = tk.Frame(jobs_inner, bg=WHITE)
    tree_wrap.pack(fill="both", expand=True, padx=16, pady=(0, 10))
    columns = ("time", "filename", "printer", "copies", "result")
    tree = ttk.Treeview(tree_wrap, columns=columns, show="headings", height=8)
    tree.heading("time", text="时间")
    tree.heading("filename", text="文件名")
    tree.heading("printer", text="打印机")
    tree.heading("copies", text="份数")
    tree.heading("result", text="结果")
    tree.column("time", width=140, anchor="w", stretch=False)
    tree.column("filename", width=220, anchor="w")
    tree.column("printer", width=190, anchor="w")
    tree.column("copies", width=50, anchor="center", stretch=False)
    tree.column("result", width=230, anchor="w")
    tree.tag_configure("ok", foreground=OK)
    tree.tag_configure("bad", foreground=BAD)
    ysb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=ysb.set)
    tree.pack(side="left", fill="both", expand=True)
    ysb.pack(side="right", fill="y")

    # ----- 底部状态栏
    footer = tk.Frame(root, bg=BG)
    footer.pack(fill="x", padx=16, pady=(0, 10))
    footer_var = tk.StringVar(value="")
    footer_label = tk.Label(footer, textvariable=footer_var, bg=BG, fg=MUTED, font=small_font, anchor="w", justify="left")
    footer_label.pack(side="left", fill="x", expand=True)
    autostart_var = tk.BooleanVar(value=is_autostart_enabled())
    autostart_check = ttk.Checkbutton(footer, text="开机自启", variable=autostart_var, command=lambda: None)
    autostart_check.pack(side="right")
    # 状态栏固定贴底：先让 footer 占据底部，再让 body 填充剩余空间
    footer.pack_forget()
    footer.pack(side="bottom", fill="x", padx=16, pady=(0, 10))
    body.pack_forget()
    body.pack(fill="both", expand=True, padx=14, pady=12)

    # ------------------------------------------------------------ 状态展示逻辑
    def primary_ip() -> str:
        ips = state["lan_ips"]
        return ips[0] if ips else "127.0.0.1"

    def base_url() -> str:
        port = service.http_port or store.port
        return f"http://{primary_ip()}:{port}"

    def refresh_identity() -> None:
        ips = state["lan_ips"]
        port = service.http_port or store.port
        url_var.set(base_url())
        ips_var.set("、".join(ips) if ips else "未检测到局域网地址（请检查 WiFi/网线连接）")
        http_var.set(str(port))
        if service.udp_ok:
            udp_var.set(f"{service.udp_port} 已监听（手机可自动发现）")
        else:
            udp_var.set(f"{service.udp_port} 未启用/被占用（{service.udp_error or '未知原因'}），手机可手动填 IP")
        code = store.pair_code
        code_var.set(" ".join(code))
        state["qr"] = f"printbridge://pair?host={primary_ip()}&port={port}&code={code}"
        draw_qr()

    def draw_qr() -> None:
        qr_canvas.delete("all")
        matrix = qr_matrix(state["qr"] or "")
        if not matrix:
            qr_canvas.create_text(75, 75, text="二维码组件\n不可用", fill=MUTED, font=small_font, justify="center")
            return
        n = len(matrix)
        quiet = 2
        total = n + quiet * 2
        cell = max(1, 150 // total)
        offset = (150 - cell * total) // 2
        for r, row_vals in enumerate(matrix):
            for c, val in enumerate(row_vals):
                if val:
                    x0 = offset + (c + quiet) * cell
                    y0 = offset + (r + quiet) * cell
                    qr_canvas.create_rectangle(x0, y0, x0 + cell - 1, y0 + cell - 1, fill="#0f172a", outline="")

    def set_footer(text: str, color: str = MUTED) -> None:
        footer_var.set(text)
        footer_label.configure(fg=color)

    # ----- 按钮动作
    def copy_text(value: str, hint: str) -> None:
        try:
            root.clipboard_clear()
            root.clipboard_append(value)
            root.update_idletasks()
            set_footer(hint, OK)
        except Exception as exc:  # noqa: BLE001
            set_footer(f"复制失败：{exc}", BAD)

    def do_copy_address() -> None:
        copy_text(base_url(), f"已复制访问地址：{base_url()}（可在手机浏览器打开测试页）")

    def do_copy_code() -> None:
        copy_text(store.pair_code, f"已复制配对码：{store.pair_code}")

    def do_regenerate() -> None:
        if not messagebox.askyesno(
            "重新生成配对码",
            "重新生成后，所有已配对的手机会立即失效，需要重新输入新的 6 位配对码。\n\n是否继续？",
            parent=root,
        ):
            return
        code = store.regenerate_pair_code()
        refresh_identity()
        set_footer(f"已生成新配对码 {code}，旧配对已全部失效，请在手机上重新配对。", WARN)

    def do_open_web() -> None:
        try:
            webbrowser.open(base_url() + "/")
            set_footer(f"已在浏览器打开测试页：{base_url()}/", MUTED)
        except Exception as exc:  # noqa: BLE001
            set_footer(f"无法打开浏览器：{exc}（请手动访问 {base_url()}/）", BAD)

    def do_refresh_printers(manual: bool = False) -> None:
        def worker() -> None:
            try:
                default, printers = service.get_printers(force=True)
                cmd_queue.put(("printers", (default, [(p.name, p.is_default, p.status) for p in printers], manual, "")))
            except Exception as exc:  # noqa: BLE001
                cmd_queue.put(("printers", ("", [], manual, str(exc))))

        threading.Thread(target=worker, name="refresh-printers", daemon=True).start()

    def do_view_logs() -> None:
        log_file = Path(data_dir) / "logs" / "printbridge.log"
        win = tk.Toplevel(root)
        win.title(APP_NAME + " 日志")
        win.geometry("860x520")
        win.configure(bg=BG)
        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=10, pady=8)
        text = tk.Text(win, font=("Consolas", 9), bg="#0f172a", fg="#e2e8f0", insertbackground=WHITE, wrap="none")
        text.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        def load() -> None:
            content = ""
            if log_file.exists():
                try:
                    lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                    content = "\n".join(lines[-400:])
                except Exception as exc:  # noqa: BLE001
                    content = f"读取日志失败：{exc}"
            else:
                content = f"日志文件尚未生成：{log_file}"
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("1.0", content)
            text.see("end")
            text.configure(state="disabled")

        tk.Button(bar, text="刷新", command=load, font=ui_font, padx=12, pady=4, relief="flat", bg=PRIMARY, fg=WHITE).pack(side="left")
        tk.Button(
            bar,
            text="打开日志文件夹",
            command=lambda: (Path(data_dir) / "logs").mkdir(parents=True, exist_ok=True) or open_path(str(Path(data_dir) / "logs")),
            font=ui_font, padx=12, pady=4, relief="flat", bg="#eef3fb", fg="#1f4f9e",
        ).pack(side="left", padx=8)
        tk.Label(bar, text=str(log_file), bg=BG, fg=MUTED, font=small_font).pack(side="left", padx=10)
        load()

    def do_toggle_autostart() -> None:
        want = bool(autostart_var.get())
        ok, msg = set_autostart(want)
        if ok:
            set_footer(msg + "（登录 Windows 后自动在托盘运行）", OK)
        else:
            autostart_var.set(is_autostart_enabled())
            messagebox.showwarning("开机自启", msg, parent=root)

    autostart_check.configure(command=do_toggle_autostart)

    # 按钮创建（左到右）
    make_btn(btn_row, "复制地址", do_copy_address, primary=True).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "复制配对码", do_copy_code).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "重新生成配对码", do_regenerate).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "刷新打印机", lambda: do_refresh_printers(True)).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "打开测试网页", do_open_web).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "查看日志", do_view_logs).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "退出程序", lambda: cmd_queue.put("quit")).pack(side="left")

    # ------------------------------------------------------------- 托盘与关闭
    def show_window() -> None:
        try:
            root.deiconify()
            root.lift()
            root.focus_force()
        except Exception:
            pass

    def hide_window() -> None:
        root.withdraw()

    def quit_app() -> None:
        if state["quitting"]:
            return
        state["quitting"] = True
        tray_icon = state.get("tray")
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass
        try:
            service.stop()
        except Exception:
            pass
        try:
            root.quit()
            root.destroy()
        except Exception:
            pass
        release_single_instance()

    def on_close() -> None:
        if state.get("tray_ready"):
            hide_window()
            set_footer("窗口已最小化到系统托盘，服务继续运行。双击托盘图标可重新打开。", MUTED)
            try:
                tray_icon = state.get("tray")
                if tray_icon is not None and hasattr(tray_icon, "notify"):
                    pass
            except Exception:
                pass
        else:
            # 没有托盘可用时退化为最小化，避免误关服务
            try:
                root.iconify()
            except Exception:
                pass

    root.protocol("WM_DELETE_WINDOW", on_close)

    def setup_tray() -> None:
        try:
            import pystray
            from PIL import Image

            image = make_icon_image(64)

            def on_show(icon, item):  # noqa: ARG001
                cmd_queue.put("show")

            def on_web(icon, item):  # noqa: ARG001
                cmd_queue.put("web")

            def on_quit(icon, item):  # noqa: ARG001
                cmd_queue.put("quit")

            menu = pystray.Menu(
                pystray.MenuItem("显示主窗口", on_show, default=True),
                pystray.MenuItem("打开测试网页", on_web),
                pystray.MenuItem("退出 PrintBridge", on_quit),
            )
            icon = pystray.Icon(APP_NAME, image, f"{APP_TITLE_FULL} - 正在运行", menu)
            icon.run_detached()
            state["tray"] = icon
            state["tray_ready"] = True
            logger.info("系统托盘图标已启动")
        except Exception as exc:  # noqa: BLE001
            state["tray_ready"] = False
            logger.warning("系统托盘不可用（关闭窗口将最小化到任务栏）：%s", exc)

    # ------------------------------------------------------------ 防火墙放行
    def firewall_worker() -> None:
        port = service.http_port or store.port
        ok, msg = ensure_firewall_rules(port, UDP_PORT)
        cmd_queue.put(("firewall", (ok, msg)))

    # ------------------------------------------------------------ 周期刷新
    def render_printers(default: str, printers, manual: bool, error: str) -> None:
        default_printer_var.set(
            ("系统默认打印机：" + (default or "未设置（请在 Windows 设置中选择默认打印机）"))
            if not error
            else "读取打印机失败"
        )
        default_printer_label.configure(fg=OK if (default and not error) else WARN)
        printer_list.delete(0, "end")
        if error:
            printer_list.insert("end", f"读取失败：{error}")
        elif not printers:
            printer_list.insert("end", "未检测到已安装的打印机，请先在 Windows 中添加打印机")
        else:
            for name, is_default, status in printers:
                printer_list.insert("end", f"{'★ 默认  ' if is_default else '          '}{name}    [{status}]")
        if manual:
            set_footer(f"已刷新打印机列表：共 {len(printers)} 台", OK if not error else BAD)

    def refresh_jobs() -> None:
        try:
            jobs = store.recent_jobs(20)
        except Exception:  # noqa: BLE001
            return
        signature = [(j.get("task_id"), j.get("ok"), j.get("result")) for j in jobs]
        if signature == state["jobs_snapshot"]:
            return
        state["jobs_snapshot"] = signature
        tree.delete(*tree.get_children())
        for job in jobs:
            ok = bool(job.get("ok"))
            tree.insert(
                "",
                "end",
                values=(
                    job.get("time", ""),
                    job.get("filename", ""),
                    job.get("printer", ""),
                    job.get("copies", 1),
                    ("✔ " if ok else "✘ ") + str(job.get("result", "")),
                ),
                tags=("ok" if ok else "bad",),
            )

    def poll_queue() -> None:
        try:
            while True:
                item = cmd_queue.get_nowait()
                if isinstance(item, str):
                    if item == "show":
                        show_window()
                    elif item == "quit":
                        quit_app()
                        return
                    elif item == "web":
                        do_open_web()
                    continue
                kind, payload = item
                if kind == "printers":
                    render_printers(*payload)
                elif kind == "firewall":
                    ok, msg = payload
                    state["firewall_done"] = True
                    if ok:
                        logger.info("防火墙：%s", msg)
                        set_footer(f"防火墙：{msg}", OK)
                    else:
                        logger.warning("防火墙：%s", msg)
                        set_footer("防火墙未自动放行：" + msg, WARN)
                        if not state.get("firewall_warned"):
                            state["firewall_warned"] = True
                            messagebox.showwarning(
                                "需要放行防火墙（仅首次提示）",
                                f"{msg}\n\n如果不放行，手机可能无法发现或连接这台电脑。\n放行后无需重启本程序。",
                                parent=root,
                            )
                elif kind == "ips":
                    state["lan_ips"] = payload or []
                    refresh_identity()
        except queue.Empty:
            pass
        if state["quitting"]:
            return
        refresh_jobs()
        root.after(150, poll_queue)

    def periodic_ips() -> None:
        if state["quitting"]:
            return
        def worker() -> None:
            try:
                ips = get_lan_ips() or []
            except Exception:
                ips = []
            if ips != state["lan_ips"]:
                cmd_queue.put(("ips", ips))

        threading.Thread(target=worker, daemon=True).start()
        root.after(5000, periodic_ips)

    # --------------------------------------------------------------- 启动动作
    refresh_identity()
    render_printers("", [], False, "")
    root.deiconify()
    root.update_idletasks()
    # 窗口居中
    try:
        w, h = 940, 800
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        root.geometry(f"{w}x{h}+{x}+{y}")
    except Exception:
        pass

    setup_tray()
    do_refresh_printers(False)
    threading.Thread(target=firewall_worker, name="firewall", daemon=True).start()
    refresh_jobs()

    logger.info("%s v%s 界面已启动：%s", APP_NAME, VERSION, base_url())
    root.after(150, poll_queue)
    root.after(5000, periodic_ips)
    try:
        root.mainloop()
    finally:
        if not state["quitting"]:
            quit_app()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_TITLE} 电脑端")
    parser.add_argument("--headless", action="store_true", help="无界面运行（服务器/调试模式）")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=None, help="覆盖 HTTP 端口（会写入 config.json）")
    parser.add_argument("--udp-port", type=int, default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--no-udp", action="store_true")
    parser.add_argument("--virtual-print", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--expected-printer", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.headless or args.virtual_print:
        from printbridge.server import run_headless

        if args.udp_port is None:
            args.udp_port = UDP_PORT
        if not getattr(args, "port", None):
            args.port = None
        return run_headless(args)
    return run_gui(args)


if __name__ == "__main__":
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass
    raise SystemExit(main())
