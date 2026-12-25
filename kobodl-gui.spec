# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = []
datas += collect_data_files('kobodl')
datas += collect_data_files('webview')

hiddenimports = [
    'kobodl.gui_main',
    'kobodl.app',
    'kobodl.downloader',
    'mutagen.id3',
    'webview.platforms.edgechromium',
    'webview.platforms.winforms',
]
hiddenimports += collect_submodules('clr_loader')
hiddenimports += collect_submodules('pythonnet')

icon_path = 'docs/app-icon.ico' if os.path.isfile('docs/app-icon.ico') else None

a = Analysis(
    ['kobodl/gui_main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='KoboDownloader-windows',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)
