"""Bundle LiteLLM's code and data, but not its proxy server's web UI (large, unused here)."""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

hiddenimports = collect_submodules("litellm")
datas = collect_data_files("litellm", excludes=["proxy/_experimental/**", "**/*.pyc"]) + copy_metadata("litellm")
