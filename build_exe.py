"""Build standalone Windows executable dist/BodySlideAudit.exe with PyInstaller."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    entry = root / "run_bodyslide_audit.py"
    static_src = root / "bodyslide_audit" / "static"
    icon_path = static_src / "app.ico"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        "BodySlideAudit",
        "--icon",
        str(icon_path),
        "--add-data",
        f"{static_src};bodyslide_audit/static",
        str(entry),
    ]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=root)
    if res.returncode != 0:
        return res.returncode

    exe_path = root / "dist" / "BodySlideAudit.exe"
    if exe_path.is_file():
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"\nBuilt standalone exe: {exe_path} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
