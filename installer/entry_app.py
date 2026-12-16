"""PyInstaller entry point for WindowseatApp.exe (no console window)."""

import os
import sys

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from windowseat.ui.app import gui_entry  # noqa: E402

if __name__ == "__main__":
    sys.exit(gui_entry())
