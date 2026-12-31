# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for TankerWatch (one-folder build).

    pip install pyinstaller
    pyinstaller tankerwatch.spec

Produces dist/TankerWatch/TankerWatch.exe (or ./TankerWatch on Linux/macOS) with the web/ front-end
and config.example.yaml bundled next to the executable. The app reads/writes config.yaml and data/
relative to the executable, so copy the whole folder.
"""
import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

block_cipher = None
ROOT = os.path.abspath(SPECPATH)

hidden = []
hidden += collect_submodules("tankerwatch")
hidden += collect_submodules("uvicorn")          # loops/protocols are selected by string name at runtime
hidden += collect_submodules("websockets")
hidden += collect_submodules("aiosqlite")
hidden += collect_submodules("yfinance")
hidden += ["pydantic", "pydantic_core", "yaml", "httpx", "anyio", "sniffio", "h11", "multipart"]
# zoneinfo needs the IANA database; Windows has none, so the ``tzdata`` package must travel with the build
# (Donald's finding 5: pandas/yfinance market-hours code raised ZoneInfoNotFoundError in the frozen app).
hidden += ["tzdata", "zoneinfo"]
for optional in ("webview", "ib_insync", "alpaca"):
    try:
        __import__(optional)
        hidden += collect_submodules(optional)
    except Exception:
        pass

datas = [
    (os.path.join(ROOT, "web"), "web"),
    (os.path.join(ROOT, "config.example.yaml"), "."),
    (os.path.join(ROOT, "tankerwatch", "analytics", "berths_2022.json"), os.path.join("tankerwatch", "analytics")),
]
if os.path.isdir(os.path.join(ROOT, "docs")):
    datas.append((os.path.join(ROOT, "docs"), "docs"))
for pkg in ("yfinance", "pandas", "numpy", "tzdata"):
    try:
        datas += collect_data_files(pkg, include_py_files=(pkg == "tzdata"))
    except Exception:
        pass

a = Analysis(
    [os.path.join(ROOT, "app.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "IPython", "notebook", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TankerWatch",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,                    # keep a console so Ctrl-C and logs work; set False for a silent window
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "web", "icons", "tankerwatch.ico") if os.path.exists(os.path.join(ROOT, "web", "icons", "tankerwatch.ico")) else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TankerWatch",
)
