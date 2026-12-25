# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files

datas = []
datas += collect_data_files('kobodl')
datas += collect_data_files('webview')

hiddenimports = [
    'kobodl.gui_main',
    'kobodl.app',
    'kobodl.downloader',
    'mutagen.id3',
    'webview.platforms.cocoa',
]

icon_path = 'docs/app-icon.icns' if os.path.isfile('docs/app-icon.icns') else None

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
    [],
    exclude_binaries=True,
    name='KoboDownloader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='KoboDownloader',
)

app = BUNDLE(
    coll,
    name='KoboDownloader.app',
    icon=icon_path,
    bundle_identifier='com.abujordan.kobodownloader',
    info_plist={
        'CFBundleName': 'Kobo Downloader',
        'CFBundleDisplayName': 'Kobo Downloader',
        'CFBundleShortVersionString': '0.16.0',
        'NSHighResolutionCapable': True,
    },
)
