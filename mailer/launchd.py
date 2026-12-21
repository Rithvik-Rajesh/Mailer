"""Registers the menu bar app as a macOS login item (a user LaunchAgent)."""
from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

from .config import find_config

LABEL = "local.mailer.menubar"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def install(executable: Path, start_now: bool = True) -> str:
    config = find_config()
    logs = config.parent / "data"
    logs.mkdir(exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(executable), "run"],
        "WorkingDirectory": str(config.parent),
        "EnvironmentVariables": {"MAILER_CONFIG": str(config)},
        "RunAtLoad": True,
        "KeepAlive": False,  # if you quit it, it stays quit until next login
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
        "ProcessType": "Interactive",
    }))
    if not start_now:
        return f"Installed. Mailer will start at your next login. Plist: {PLIST}"
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{LABEL}"], capture_output=True)
    r = subprocess.run(["launchctl", "bootstrap", domain, str(PLIST)], capture_output=True, text=True)
    if r.returncode != 0:
        return f"Wrote {PLIST}, but launchctl failed: {r.stderr.strip()}"
    return f"Installed. Mailer will start at login (and is starting now). Plist: {PLIST}"


def uninstall(stop: bool = True) -> str:
    if stop:
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    if PLIST.exists():
        PLIST.unlink()
        return f"Removed {PLIST}"
    return "No login item was installed."
