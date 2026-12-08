# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for RB C-File Organizer (macOS .app BUNDLE & Windows .exe)."""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = [
    (str(SRC / "rb_organizer" / "ui"), "rb_organizer/ui"),
    (str(ROOT / "rules"), "rules"),
]
binaries = []
hiddenimports = []

for base_pkg in ("webview", "pymupdf"):
    d, b, h = collect_all(base_pkg)
    datas += d
    binaries += b
    hiddenimports += h

if sys.platform == "darwin":
    for mod in ("objc", "Foundation", "Quartz", "Vision", "AppKit", "Cocoa", "WebKit"):
        hiddenimports += collect_submodules(mod)
elif sys.platform == "win32":
    for pkg in ("pythonnet", "clr_loader"):
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    for mod in (
        "winrt.system",
        "winrt.runtime",
        "winrt.windows.foundation",
        "winrt.windows.foundation.collections",
        "winrt.windows.media.ocr",
        "winrt.windows.graphics.imaging",
        "winrt.windows.storage.streams",
        "winrt.windows.globalization",
    ):
        hiddenimports += collect_submodules(mod)
    binaries += collect_dynamic_libs("winrt")

a = Analysis(
    [str(SRC / "rb_organizer" / "app.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="RB C-File Organizer",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="RB C-File Organizer",
    )
    app = BUNDLE(
        coll,
        name="RB C-File Organizer.app",
        bundle_identifier="com.rb.cfileorganizer",
        info_plist={
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="RB C-File Organizer",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
    )
