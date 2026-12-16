# PyInstaller spec: two programs sharing one folder.
#   windowseat.exe     command line (setup, tests, troubleshooting, the admin helper)
#   WindowseatApp.exe  the app: tray, hotkey, floating bar, cards, main window (no console)
# Build: pyinstaller --noconfirm --clean installer/windowseat.spec

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs, copy_metadata

ROOT = Path(SPECPATH).parent
hidden = ["tiktoken_ext.openai_public", "boto3", "azure.identity", "google.auth", "keyring.backends.null"]
if sys.platform == "win32":
    hidden += ["keyring.backends.Windows", "win32ctypes.core", "pynput.keyboard._win32", "pynput.mouse._win32"]
datas, binaries = [], []
for package in ("tiktoken_ext", "faster_whisper"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hidden += h
binaries += collect_dynamic_libs("ctranslate2") + collect_dynamic_libs("onnxruntime") + \
    collect_dynamic_libs("_sounddevice_data")
datas += collect_data_files("_sounddevice_data") + copy_metadata("keyring") + copy_metadata("mcp")
excludes = ["pandas", "matplotlib", "tkinter", "IPython", "pytest", "PySide6.QtWebEngineCore",
            "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml",
            "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization"]


def analysis(script):
    return Analysis([str(ROOT / "installer" / script)], pathex=[str(ROOT)], binaries=binaries, datas=datas,
                    hiddenimports=hidden, hookspath=[str(ROOT / "installer" / "hooks")], excludes=excludes)


cli = analysis("entry.py")
app = analysis("entry_app.py")
cli_exe = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name="windowseat", console=True)
app_exe = EXE(PYZ(app.pure), app.scripts, [], exclude_binaries=True, name="WindowseatApp", console=False)
COLLECT(cli_exe, cli.binaries, cli.datas, app_exe, app.binaries, app.datas, name="windowseat")
