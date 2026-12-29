"""Start the app with one command:  python run.py  (add --no-browser to stay in the terminal).

The first run creates the Python environment, installs packages and builds the web app.
"""
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
VENV = BACKEND / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS, STAMP = BACKEND / "requirements.txt", VENV / "requirements.sha256"
BUILT = FRONTEND / "dist" / "index.html"


def fingerprint(requirements: Path) -> str:
    return hashlib.sha256(requirements.read_bytes()).hexdigest()


def needs_install(requirements: Path, stamp: Path) -> bool:
    return not stamp.exists() or stamp.read_text() != fingerprint(requirements)


def needs_build(source: Path, built: Path) -> bool:
    if not built.exists():
        return True
    newest = max((f.stat().st_mtime for f in source.rglob("*") if f.is_file()), default=0)
    return newest > built.stat().st_mtime


def step(text: str) -> None:
    print(f"\n> {text}", flush=True)


def prepare_python() -> None:
    if not PYTHON.exists():
        step("Creating a private Python environment")
        venv.create(VENV, with_pip=True)
    if needs_install(REQUIREMENTS, STAMP):
        step("Installing packages (a few minutes, first time only)")
        if subprocess.call([PYTHON, "-m", "pip", "install", "-q", "-r", REQUIREMENTS]):
            sys.exit("The packages could not be installed. Check your internet connection and try again.")
        STAMP.write_text(fingerprint(REQUIREMENTS))


def prepare_web_app() -> None:
    if not needs_build(FRONTEND / "src", BUILT):
        return
    npm = shutil.which("npm")
    if not npm:
        if BUILT.exists():
            step("Node.js was not found, so the web app built earlier is used")
            return
        sys.exit("Node.js is needed to build the web app the first time: https://nodejs.org")
    step("Building the web app")
    if not (FRONTEND / "node_modules").exists() and subprocess.call([npm, "install"], cwd=FRONTEND):
        sys.exit("The web app packages could not be installed.")
    if subprocess.call([npm, "run", "build"], cwd=FRONTEND):
        sys.exit("The web app could not be built. The message above says why.")


def open_when_ready(url: str, browser: bool) -> None:
    for _ in range(120):
        try:
            urllib.request.urlopen(url, timeout=2).close()
        except OSError:
            time.sleep(0.5)
            continue
        print(f"\n  The app is ready: {url}\n  Press Ctrl+C here to stop it.\n", flush=True)
        if browser:
            webbrowser.open(url)
        return


def main() -> None:
    if sys.version_info < (3, 12):
        sys.exit("Python 3.12 or newer is needed: https://www.python.org/downloads/")
    port = int(os.environ.get("PORT", "8000"))
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            sys.exit(f"Port {port} is already in use. Stop the other copy, or set PORT to another number.")
    prepare_python()
    prepare_web_app()
    step("Starting the app")
    browser = "--no-browser" not in sys.argv
    threading.Thread(target=open_when_ready, args=(f"http://localhost:{port}", browser), daemon=True).start()
    try:
        subprocess.call([PYTHON, "-m", "uvicorn", "app.main:app", "--app-dir", BACKEND,
                         "--host", "127.0.0.1", "--port", str(port)], cwd=ROOT)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
