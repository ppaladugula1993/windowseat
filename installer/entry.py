"""PyInstaller entry point for windowseat.exe."""

import os
import sys

# Use the price list bundled in the installer: faster start, no download at launch.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from windowseat.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
