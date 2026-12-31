"""Explicit per-instance, per-profile snapshots of the whole scanned inventory."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .paths import get_app_dir
from .scanner import AuditReport
from .storage import atomic_write


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _path(report: AuditReport, directory: Path | None) -> Path:
    folder = directory or get_app_dir() / "bodyslide_baselines"
    return folder / (_digest([report.mo2_dir.casefold(), report.profile_name.casefold()]) + ".json")


def _snapshot(report: AuditReport) -> dict:
    return {
        "version": 1,
        "profile": report.profile_name,
        "instance": report.mo2_dir,
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mods": report.inventory["mods"],
        "scope": _digest([report.config, sorted(report.output_mods),
                          sorted(report.postprocess_mods), report.include_overwrite]),
        "targets": {
            i["target_key"]: {
                "project": _digest(report.inventory["projects"][i["target_key"]]),
                "preferred": [i["mod_name"], i["name"]],
                "matched": i["detected_built_name"],
                "providers": i["file_winners"],
                "status": i["status"],
            }
            for i in report.items
        },
        "followers": {f["mod_name"]: _digest(f["body_meshes"]) for f in report.followers},
    }


def compare(report: AuditReport, directory: Path | None = None) -> None:
    path = _path(report, directory)
    report.baseline = {"exists": False}
    if not path.is_file():
        return
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        current = _snapshot(report)
        if previous["version"] != 1 or previous["scope"] != current["scope"]:
            report.baseline = {"exists": True, "warning": "Scan options differ from the baseline. Restore them or confirm a new baseline."}
            return
        old = previous["targets"]
        for item in report.items:
            key = item["target_key"]
            now = current["targets"][key]
            was = old.get(key)
            changes = []
            if not was:
                changes.append("New project")
            else:
                if was["project"] != now["project"]:
                    changes.append("Project or source changed")
                if was["preferred"] != now["preferred"]:
                    changes.append("Preferred project changed")
                if was["providers"] != now["providers"]:
                    changes.append("File winner changed")
                if was["matched"] != now["matched"]:
                    changes.append("Detected variant changed")
                if was["status"] != now["status"]:
                    changes.append(f'Previously {was["status"]}')
            item["changes"] = changes
        for f in report.followers:
            name = f["mod_name"]
            f["changed"] = previous["followers"].get(name) != current["followers"][name]
        report.baseline = {
            "exists": True, "date": previous["date"],
            "new_mods": sorted(set(current["mods"]) - set(previous["mods"])),
            "removed_mods": sorted(set(previous["mods"]) - set(current["mods"])),
            "removed_targets": sorted(set(old) - set(current["targets"])),
            "changed": sum(bool(i["changes"]) and i["in_separator_filter"] and not i["user_ignored"] for i in report.items),
            "followers": sum(f["changed"] and f["in_separator_filter"] and not f["user_ignored"] for f in report.followers),
        }
    except (KeyError, TypeError, AttributeError, OSError, ValueError):
        report.baseline = {"exists": True, "warning": "Cannot read this baseline. Check the file before replacing it."}


def confirm(report: AuditReport, directory: Path | None = None) -> Path:
    if not report.items:
        raise ValueError("Cannot save an empty scan as a baseline.")
    path = _path(report, directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(_snapshot(report), ensure_ascii=False).encode())
    return path
