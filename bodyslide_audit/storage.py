"""Local file replacements and rollback for edits to installed projects."""

import os
import tempfile
from pathlib import Path


def atomic_write(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def commit_edits(edits: dict[Path, tuple[bytes, bytes]]) -> list[str]:
    backups = []
    for path, (original, _) in edits.items():
        number = 0
        while True:
            backup = path.with_name(path.name + (f".{number}" if number else "") + ".bak")
            try:
                with backup.open("xb") as out:
                    out.write(original)
                backups.append(str(backup))
                break
            except FileExistsError:
                number += 1
    changed = []
    try:
        for path, (original, replacement) in edits.items():
            if path.read_bytes() != original:
                raise ValueError(f"{path} changed during rename. Rescan.")
            atomic_write(path, replacement)
            changed.append(path)
            if path.read_bytes() != replacement:
                raise OSError(f"Verification failed for {path}")
    except Exception as error:
        failed = []
        for path in reversed(changed):
            try:
                atomic_write(path, edits[path][0])
            except OSError:
                failed.append(str(path))
        if failed:
            raise RuntimeError(f"Restore failed for {failed}. Recover from {backups}") from error
        raise
    return backups
