"""Persistent per-profile ignore list (targets, mods, keywords) for BodySlide Audit."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Iterable

from .storage import atomic_write
from .paths import get_app_dir

DEFAULT_IGNORE_STORE = get_app_dir() / "bodyslide_audit_ignores.json"
_META_KEY = "__meta__"
_LOCK = threading.Lock()


def _profile_key(mo2_dir: str | Path, profile_name: str) -> str:
    return f"{Path(mo2_dir).expanduser().resolve()}::{profile_name}".lower()


def _empty_entry() -> dict[str, list[str]]:
    return {"targets": [], "mods": [], "keywords": []}


def _read_store(path: Path) -> dict[str, dict[str, list[str]]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_store(path: Path, data: dict[str, dict[str, list[str]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(data, indent=2, sort_keys=True).encode())


def _normalize_entry(raw: object) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return _empty_entry()
    out: dict[str, list[str]] = {}
    for field in ("targets", "mods", "keywords"):
        vals = raw.get(field)
        if isinstance(vals, list):
            seen: set[str] = set()
            cleaned: list[str] = []
            for v in vals:
                if not isinstance(v, str):
                    continue
                s = v.strip()
                if s and s.lower() not in seen:
                    seen.add(s.lower())
                    cleaned.append(s)
            out[field] = sorted(cleaned, key=str.lower)
        else:
            out[field] = []
    return out


def load_ignores(
    mo2_dir: str | Path,
    profile_name: str,
    store_path: str | Path | None = None,
) -> dict[str, list[str]]:
    """Return normalized ignore entry {'targets': [], 'mods': [], 'keywords': []}."""
    path = Path(store_path) if store_path is not None else DEFAULT_IGNORE_STORE
    key = _profile_key(mo2_dir, profile_name)
    with _LOCK:
        store = _read_store(path)
        return _normalize_entry(store.get(key))


def update_ignores(
    mo2_dir: str | Path,
    profile_name: str,
    *,
    add_target: str | None = None,
    remove_target: str | None = None,
    add_mod: str | None = None,
    remove_mod: str | None = None,
    set_keywords: Iterable[str] | None = None,
    store_path: str | Path | None = None,
) -> dict[str, list[str]]:
    """Update and persist the ignore list for an MO2 profile."""
    path = Path(store_path) if store_path is not None else DEFAULT_IGNORE_STORE
    key = _profile_key(mo2_dir, profile_name)
    with _LOCK:
        store = _read_store(path)
        entry = _normalize_entry(store.get(key))

        if add_target and add_target.strip():
            target = add_target.strip().lower()
            if target not in {t.lower() for t in entry["targets"]}:
                entry["targets"].append(target)
        if remove_target and remove_target.strip():
            target = remove_target.strip().lower()
            entry["targets"] = [t for t in entry["targets"] if t.lower() != target]

        if add_mod and add_mod.strip():
            mod = add_mod.strip()
            if mod.lower() not in {m.lower() for m in entry["mods"]}:
                entry["mods"].append(mod)
        if remove_mod and remove_mod.strip():
            mod = remove_mod.strip().lower()
            entry["mods"] = [m for m in entry["mods"] if m.lower() != mod]

        if set_keywords is not None:
            entry["keywords"] = [k.strip() for k in set_keywords if isinstance(k, str) and k.strip()]

        entry = _normalize_entry(entry)
        store[key] = entry
        _write_store(path, store)
        return entry


def load_last_mo2_dir(store_path: str | Path | None = None) -> str:
    """Return the last browsed/discovered MO2 folder path, or ''."""
    path = Path(store_path) if store_path is not None else DEFAULT_IGNORE_STORE
    with _LOCK:
        store = _read_store(path)
        meta = store.get(_META_KEY)
        if isinstance(meta, dict):
            val = meta.get("last_mo2_dir")
            if isinstance(val, str):
                return val.strip()
    return ""


def save_last_mo2_dir(mo2_dir: str | Path, store_path: str | Path | None = None) -> str:
    """Persist the last used MO2 folder path inside the ignore store metadata."""
    cleaned = str(mo2_dir).strip()
    if not cleaned:
        return ""
    path = Path(store_path) if store_path is not None else DEFAULT_IGNORE_STORE
    with _LOCK:
        store = _read_store(path)
        meta = store.get(_META_KEY)
        if not isinstance(meta, dict):
            meta = {}
        meta["last_mo2_dir"] = cleaned
        store[_META_KEY] = meta  # type: ignore[assignment]
        _write_store(path, store)
    return cleaned
