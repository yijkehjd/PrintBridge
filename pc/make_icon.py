# -*- coding: utf-8 -*-
"""生成程序图标：assets/printbridge.ico 与 assets/printbridge.png。

图标由代码绘制（不把二进制图片提交进仓库），打包前运行：
    python make_icon.py
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from main import make_icon_image  # noqa: E402


def main() -> int:
    # Windows 控制台/CI 可能是 cp1252，中文输出前先切到 UTF-8，避免 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    out = HERE / "assets"
    out.mkdir(exist_ok=True)
    img = make_icon_image(256)
    img.save(out / "printbridge.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    img.save(out / "printbridge.png")
    ico = out / "printbridge.ico"
    print(f"已生成图标：{ico}（{ico.stat().st_size} bytes）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
