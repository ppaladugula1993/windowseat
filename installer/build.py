"""Build the app folder: python installer/build.py

Output: dist/windowseat/ with windowseat.exe and WindowseatApp.exe. Inno Setup then packs that
folder into one Windowseat-Setup.exe (see windowseat.iss). The CI copies uv into dist/windowseat/uv/
so Windows-MCP can be set up without anything else installed.
"""

from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent

PyInstaller.__main__.run([
    str(ROOT / "installer" / "windowseat.spec"), "--noconfirm", "--clean",
    "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
])
