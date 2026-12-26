# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs

datas = [('assets', 'assets')]
binaries = []
datas += collect_data_files('pymupdf')
binaries += collect_dynamic_libs('pymupdf')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['pymupdf', 'PyQt6.QtSvg', 'mask_processor', 'pdf_engine', 'canvas_view', 'huggingface_worker', 'proxy_client', 'hwid', 'license_manager', 'license_dialog', 'trial_dialog', 'theme', 'ui_icons', 'updater', 'analytics'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['onnxruntime', 'pymupdf_layout', 'pymupdf4llm', 'huggingface_hub', 'networkx', 'flatbuffers', 'protobuf', 'tqdm', 'tabulate'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ReFill',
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
    icon=['assets/app_icon.ico'],
)
