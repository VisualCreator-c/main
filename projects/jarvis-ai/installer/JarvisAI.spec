# -*- mode: python ; coding: utf-8 -*-
import argparse
import runpy
from pathlib import Path
from PyInstaller.utils.win32.versioninfo import (VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct, VarFileInfo, VarStruct)
from PyInstaller.utils.hooks import collect_all, collect_submodules

parser = argparse.ArgumentParser()
parser.add_argument("--onedir", action="store_true")
options = parser.parse_args()

root = Path(SPECPATH).parent
pkg = root / "src" / "jarvisai"
icon = pkg / "assets" / "JarvisAI.ico"
guard = runpy.run_path(str(root / "scripts/check_test_package.py"))
meta = runpy.run_path(str(pkg / "__init__.py"))
rc = meta["RC"]
version = VSVersionInfo(ffi=FixedFileInfo(filevers=(0,1,0,rc),prodvers=(0,1,0,rc)),
    kids=[StringFileInfo([StringTable('040904B0',[StringStruct('ProductName','JarvisAI'),
          StringStruct('FileVersion',meta['__version__']), StringStruct('ProductVersion',meta['__version__'])])]),
          VarFileInfo([VarStruct('Translation',[1033,1200])])])
datas = [(str(root/'licenses'), 'licenses'), (str(root/'THIRD_PARTY_LICENSES.md'), '.'),
         (str(icon), 'jarvisai/assets'),
         (str(root/'data/nlu'), 'data/nlu'), (str(pkg/'agent/nlu/model/intent_v1.npz'), 'jarvisai/agent/nlu/model')]
for script in ("setup_neural_voices.py", "qwen_voice_worker.py", "piper_voice_worker.py"):
    datas.append((str(root/"scripts"/script), "scripts"))
for key in sorted((pkg/'licensing/public_keys').glob('*.pub.json')):
    if key.name != 'dev-ui-preview-2026.pub.json':
        datas.append((str(key),'jarvisai/licensing/public_keys'))
for model in ('vosk-model-small-ru-0.22','vosk-model-small-en-us-0.15'):
    path = root/'build-assets/vosk'/model
    if not (path/'am/final.mdl').is_file():
        raise ValueError('Отсутствует модель Vosk: '+model)
    datas.append((str(path),'models/vosk/'+model))
hidden = ['PySide6.QtWidgets', 'PySide6.QtGui', 'PySide6.QtCore', 'win32com.client',
          'win32api', 'win32con', 'win32gui', 'pythoncom', 'win32process', 'pynvml']
binaries = []
for module in ['vosk','sounddevice','pycaw','comtypes','uiautomation','mss','rapidfuzz','psutil','send2trash']:
    extra_data, extra_bins, extra_imports = collect_all(module)
    datas.extend(extra_data)
    binaries.extend(extra_bins)
    hidden.extend(extra_imports)
a = Analysis([str(pkg/'__main__.py')], pathex=[str(root/'src')], binaries=binaries, datas=datas,
             hiddenimports=hidden, excludes=list(guard['EXCLUDES']))
for collection in (a.pure, a.datas, a.binaries):
    guard['check_names'](item[0] for item in collection)
pyz = PYZ(a.pure)
# Console subsystem preserves redirected binary pipes for --worker voice.
exe_options = dict(name='JarvisAI', console=True, hide_console='hide-early',
                   icon=str(icon), version=version, uac_admin=False, upx=False)
if options.onedir:
    exe = EXE(pyz, a.scripts, exclude_binaries=True, **exe_options)
    coll = COLLECT(exe, a.binaries, a.datas, name='JarvisAI', upx=False)
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, **exe_options)
