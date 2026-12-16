"""Build the app folder with PyInstaller: python installer/build.py

Output: dist/windowseat/windowseat.exe (plus its files). Inno Setup then packs that folder
into one Windowseat-Setup.exe (see windowseat.iss).
"""

import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent

args = [
    str(ROOT / "installer" / "entry.py"),
    "--name", "windowseat",
    "--onedir",               # one folder inside the installer: starts much faster than --onefile
    "--console",              # milestone 1 is a command-line tool; the app windows come later
    "--noconfirm", "--clean",
    "--distpath", str(ROOT / "dist"),
    "--workpath", str(ROOT / "build"),
    "--specpath", str(ROOT / "build"),
    "--paths", str(ROOT),
    # LiteLLM loads providers, price lists and tokenizers at run time (hooks/hook-litellm.py).
    "--additional-hooks-dir", str(ROOT / "installer" / "hooks"),
    "--collect-all", "tiktoken_ext",
    # keyring finds its backends through package metadata.
    "--copy-metadata", "keyring",
    "--hidden-import", "tiktoken_ext.openai_public",
    # Sign-in libraries for Bedrock, Entra and Vertex, so one installer covers every platform.
    "--hidden-import", "boto3", "--hidden-import", "azure.identity", "--hidden-import", "google.auth",
    # Not needed, and large if present on the build machine.
    *[x for m in ("pandas", "matplotlib", "tkinter", "IPython", "pytest")
      for x in ("--exclude-module", m)],
]
if sys.platform == "win32":
    args += ["--hidden-import", "keyring.backends.Windows", "--hidden-import", "win32ctypes.core"]

PyInstaller.__main__.run(args)
