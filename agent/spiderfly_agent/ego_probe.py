"""Read-only Ego connectivity check. Never create a space or inspect a page."""
from pathlib import Path
import shutil
import subprocess
import threading
import time

import psutil


CHECK_INTERVAL = 60
MAX_AGE = 90
_CHECK = "if (Array.isArray(await listTaskSpaces())) console.log('SPIDERFLY_EGO_OK')"


def check_ego() -> str:
    cli = shutil.which("ego-browser.exe")
    if not cli:
        installed = Path.home() / ".local/share/ego/active_version_dir/ego-browser.exe"
        if not installed.is_file():
            return "missing"
        cli = str(installed)
    # Do not wake up a browser that the user closed.
    if not any((proc.info["name"] or "").lower() == "ego.exe"
               for proc in psutil.process_iter(["name"])):
        return "stopped"
    result = subprocess.run(
        [cli, "nodejs", "-e", _CHECK], stdin=subprocess.DEVNULL,
        # On Windows Ego Lite can send Node's console.log to stderr.
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=5,
    )
    if result.returncode == 0 and b"SPIDERFLY_EGO_OK" in result.stdout.splitlines():
        return "ready"
    return "unreachable"


class EgoProbe:
    """Only the heartbeat thread starts checks. A slow CLI cannot delay a lease."""

    def __init__(self):
        self._result = None
        self._thread = None

    def _check(self):
        try:
            status = check_ego()
        except Exception:
            # No command output, exception text or browser metadata leaves the machine.
            status = "unreachable"
        self._result = (time.monotonic(), status)

    def refresh(self):
        if self._thread and self._thread.is_alive():
            return
        if self._result and time.monotonic() - self._result[0] < CHECK_INTERVAL:
            return
        self._thread = threading.Thread(target=self._check, name="ego-check", daemon=True)
        try:
            self._thread.start()
        except RuntimeError:
            self._result = (time.monotonic(), "unreachable")

    def status(self):
        result = self._result
        return result[1] if result and time.monotonic() - result[0] < MAX_AGE else None
