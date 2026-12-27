"""Thread-safe native folder picker backed by a single dedicated tkinter thread."""

from __future__ import annotations

import os
import queue
import threading
from pathlib import Path

from .paths import get_static_dir

_REQUEST_QUEUE: queue.Queue[tuple[str | None, str, queue.Queue[tuple[bool, str | Exception]]]] = queue.Queue()
_WORKER_LOCK = threading.Lock()
_WORKER_THREAD: threading.Thread | None = None


def _run_dialog(initial_dir: str | None, title: str) -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as exc:
        raise RuntimeError(
            "Native folder picker unavailable because tkinter is not installed."
        ) from exc

    start_dir: str | None = None
    if initial_dir and initial_dir.strip():
        candidate = Path(initial_dir.strip()).expanduser()
        if candidate.is_dir():
            start_dir = str(candidate)
        elif candidate.parent.is_dir():
            start_dir = str(candidate.parent)

    root = tk.Tk()
    try:
        root.withdraw()
        try:
            ico_path = get_static_dir() / "app.ico"
            if ico_path.is_file():
                root.iconbitmap(str(ico_path))
        except Exception:
            pass
        try:
            root.attributes("-topmost", True)
        except tk.TclError:
            pass
        root.update()
        kwargs = {
            "title": title,
            "mustexist": True,
            "parent": root,
        }
        if start_dir:
            kwargs["initialdir"] = start_dir
        selected = filedialog.askdirectory(**kwargs)
        if not selected:
            return ""
        return os.path.normpath(selected)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def _worker_loop() -> None:
    while True:
        initial_dir, title, reply_q = _REQUEST_QUEUE.get()
        try:
            result = _run_dialog(initial_dir, title)
            reply_q.put((True, result))
        except Exception as exc:
            reply_q.put((False, exc))


def _ensure_worker() -> None:
    global _WORKER_THREAD
    with _WORKER_LOCK:
        if _WORKER_THREAD is None or not _WORKER_THREAD.is_alive():
            _WORKER_THREAD = threading.Thread(
                target=_worker_loop,
                name="bodyslide-audit-folder-picker",
                daemon=True,
            )
            _WORKER_THREAD.start()


def pick_folder(
    initial_dir: str | None = None,
    title: str = "Select Mod Organizer 2 (MO2) Instance Folder",
) -> str:
    """Open a native directory picker dialog and return the chosen path or ''."""
    _ensure_worker()
    reply_q: queue.Queue[tuple[bool, str | Exception]] = queue.Queue(maxsize=1)
    _REQUEST_QUEUE.put((initial_dir, title, reply_q))
    ok, payload = reply_q.get()
    if ok:
        return str(payload)
    raise payload  # type: ignore[misc]
