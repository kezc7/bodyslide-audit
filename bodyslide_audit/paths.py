"""Runtime path helpers supporting both source checkout and PyInstaller exe."""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """Return True when running from a PyInstaller-frozen executable."""
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """Return the persistent directory where user data (ignore JSON) lives.

    When frozen via PyInstaller --onefile, this is the folder containing the
    .exe — never sys._MEIPASS, which is deleted on exit.
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_static_dir() -> Path:
    """Return the directory containing bundled web UI static assets."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")) / "bodyslide_audit" / "static"
    return Path(__file__).resolve().parent / "static"
