"""
PotholeAI Root Launcher
Allows running `python app.py` directly from the project root.
Add `--mobile` to also launch the Cloudflare tunnel for mobile access.
"""
import sys
import subprocess
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
BACKEND_APP = BACKEND_DIR / "app.py"

if __name__ == "__main__":
    if "--mobile" in sys.argv or "-m" in sys.argv:
        launcher = ROOT_DIR / "start_mobile.py"
        py = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
        sys.exit(subprocess.call([py, str(launcher)]))

    if VENV_PYTHON.exists():
        cmd = [str(VENV_PYTHON), str(BACKEND_APP)] + sys.argv[1:]
        sys.exit(subprocess.call(cmd, cwd=str(BACKEND_DIR)))
    else:
        import os
        import runpy
        os.chdir(str(BACKEND_DIR))
        sys.path.insert(0, str(BACKEND_DIR))
        runpy.run_path(str(BACKEND_APP), run_name="__main__")
