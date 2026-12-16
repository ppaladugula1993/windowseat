"""Milestone 2 check on a real Windows desktop: open Notepad and type "hello" through Windows-MCP.

Run by CI on the Windows runner (no AI model involved): python installer/ci_hands_check.py
"""

import subprocess
import sys
import time

from windowseat.hands import Hands


def main() -> int:
    hands = Hands(timeout=120)
    hands.start()
    print("Windows-MCP tools:", ", ".join(hands.tool_names))
    print(hands.call("App", {"mode": "launch", "name": "Notepad"}))
    time.sleep(4)
    hands.call("Snapshot", {})
    editors = [e for e in hands.screen.elements.values() if e.kind in ("document", "edit")
               and "notepad" in hands.screen.text.lower()]
    print("Windows:", hands.screen.windows[:3], "editors:", [(e.label, e.name) for e in editors][:5])
    if not editors:
        print(hands.screen.text[:3000])
        return 1
    result = hands.call("Type", {"label": editors[0].label, "text": "hello"})
    print(result)
    hands.call("Snapshot", {})
    ok = "hello" in result.lower() or "hello" in hands.screen.text.lower()
    hands.close()
    subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)
    print("MILESTONE 2 CHECK:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
