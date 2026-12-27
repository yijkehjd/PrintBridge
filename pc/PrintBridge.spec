# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：单文件、无控制台窗口的 PrintBridge.exe。"""
from pathlib import Path

ROOT = Path(SPECPATH)
ICON = ROOT / "assets" / "printbridge.ico"

datas = []
if ICON.exists():
    datas.append((str(ICON), "assets"))

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "pystray._win32",
        "pystray._util",
        "PIL._tkinter_finder",
        "qrcode",
        "qrcode.image",
        "qrcode.constants",
        "qrcode.util",
        "qrcode.base",
        "qrcode.main",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numpy", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PrintBridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON) if ICON.exists() else None,
)
