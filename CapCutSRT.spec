# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for CapCut SRT.
- macOS: onedir + .app 번들 (빠른 실행)
- Windows: onefile (단일 .exe, 배포 간편)
"""
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

hiddenimports = []
hiddenimports += collect_submodules('qtawesome')
hiddenimports += collect_submodules('ctranslate2')
hiddenimports += collect_submodules('faster_whisper')
hiddenimports += collect_submodules('onnxruntime')
hiddenimports += collect_submodules('tokenizers')
hiddenimports += collect_submodules('av')
hiddenimports += collect_submodules('PIL')
hiddenimports += collect_submodules('librosa')
hiddenimports += collect_submodules('soundfile')
hiddenimports += collect_submodules('audioread')
hiddenimports += collect_submodules('numpy')
hiddenimports += collect_submodules('fontTools')
# keyring: 백엔드가 동적으로 로드되므로 명시적으로 포함해야 번들에서 동작.
hiddenimports += collect_submodules('keyring')
hiddenimports += ['keyring.backends.macOS', 'keyring.backends.Windows',
                  'keyring.backends.SecretService', 'keyring.backends.chainer']
hiddenimports += ['huggingface_hub', 'imageio_ffmpeg', 'lazy_loader', 'pooch',
                  'sklearn.utils._typedefs', 'sklearn.neighbors._partition_nodes']

datas = [('app.ico', '.')]
# 자막/렌더용 번들 폰트 — 프로젝트 fonts/ 안의 폰트를 앱에 포함 (런타임 _MEIPASS/fonts 에서 로드)
import os
if os.path.isdir('fonts'):
    datas += [('fonts', 'fonts')]
# qtawesome: 폰트(.ttf) 파일이 datas에 포함되어야 아이콘이 렌더링됨
datas += collect_data_files('qtawesome')
datas += collect_data_files('faster_whisper')
datas += collect_data_files('ctranslate2')
datas += collect_data_files('onnxruntime')
datas += collect_data_files('av')
datas += collect_data_files('PIL')
datas += collect_data_files('librosa')
datas += collect_data_files('imageio_ffmpeg')  # 번들 ffmpeg 바이너리

binaries = []
binaries += collect_dynamic_libs('ctranslate2')
binaries += collect_dynamic_libs('onnxruntime')
binaries += collect_dynamic_libs('av')
binaries += collect_dynamic_libs('soundfile')

a = Analysis(
    ['gui.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # librosa는 scipy에 의존하므로 scipy를 제외하면 안 됨.
    excludes=['tkinter', 'matplotlib', 'pandas', 'IPython', 'notebook'],
    noarchive=False,
)
pyz = PYZ(a.pure)

if IS_WINDOWS:
    # Windows: 단일 .exe 파일로 빌드 (onefile)
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name='CapCutSRT',
        icon='app.ico',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
else:
    # macOS/Linux: 폴더 구조 (onedir)
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name='CapCutSRT',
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
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name='CapCutSRT',
    )
    if IS_MAC:
        app = BUNDLE(
            coll,
            name='CapCutSRT.app',
            icon='app.icns',
            bundle_identifier='com.toolb.capcutsrt',
            info_plist={
                'CFBundleShortVersionString': '1.0.0',
                'CFBundleVersion': '1.0.0',
                'NSHighResolutionCapable': 'True',
                'LSMinimumSystemVersion': '11.0',
                'NSRequiresAquaSystemAppearance': False,
            },
        )
