from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    if getattr(sys, "frozen", False):
        root_dir = Path(sys.executable).resolve().parent
    else:
        root_dir = Path(__file__).resolve().parent

    os.chdir(root_dir)
    venv_python = root_dir / "backend" / ".venv" / "Scripts" / "pythonw.exe"
    if not venv_python.exists():
        venv_python = root_dir / "backend" / ".venv" / "Scripts" / "python.exe"

    desktop_script = root_dir / "desktop_app.py"
    if venv_python.exists() and desktop_script.exists():
        subprocess.Popen([str(venv_python), str(desktop_script)], cwd=str(root_dir))
        return

    start_bat = root_dir / "START.bat"
    if start_bat.exists():
        subprocess.Popen(["cmd", "/c", str(start_bat)], cwd=str(root_dir))


if __name__ == "__main__":
    main()
