"""Safe surgical SliderSet renamer with .bak backups and verification."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .mo2 import ModEntry
from .osp import normalize_output_file, normalize_output_path, parse_osp_file

_SLIDERSET_BLOCK_RE = re.compile(
    r"(<SliderSet\b)([^>]*)(>.*?</SliderSet>)", re.IGNORECASE | re.DOTALL
)
_NAME_ATTR_RE = re.compile(r'(\bname\s*=\s*)(["\'])(.*?)\2', re.IGNORECASE | re.DOTALL)
_GENWEIGHTS_ATTR_RE = re.compile(r'\bGenWeights\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)
_MEMBER_TAG_RE = re.compile(r"(<Member\b)([^>]*)(/?>)", re.IGNORECASE | re.DOTALL)


@dataclass(slots=True)
class RenameResult:
    old_name: str
    new_name: str
    osp_path: str
    modified_files: list[str] = field(default_factory=list)
    backup_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_name": self.old_name,
            "new_name": self.new_name,
            "osp_path": self.osp_path,
            "modified_files": self.modified_files,
            "backup_files": self.backup_files,
        }


def _decode_preserving_encoding(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "latin-1"


def _extract_block_target_key(body: str) -> str:
    op_m = re.search(r"<OutputPath\b[^>]*>(.*?)</OutputPath>", body, re.IGNORECASE | re.DOTALL)
    of_m = re.search(r"<OutputFile\b([^>]*)>(.*?)</OutputFile>", body, re.IGNORECASE | re.DOTALL)
    raw_op = html.unescape(op_m.group(1)).strip() if op_m else ""
    raw_of = html.unescape(of_m.group(2)).strip() if of_m else ""
    of_attrs = of_m.group(1) if of_m else ""
    gw_m = _GENWEIGHTS_ATTR_RE.search(of_attrs)
    gen_weights = True
    if gw_m and gw_m.group(1).strip().lower() in ("false", "0", "no"):
        gen_weights = False

    out_path = normalize_output_path(raw_op)
    out_file = normalize_output_file(raw_of, gen_weights=gen_weights)
    if not out_file:
        return ""
    if "/" in out_file:
        sub_dir, leaf = out_file.rsplit("/", 1)
        out_path = normalize_output_path(f"{out_path}/{sub_dir}" if out_path else sub_dir)
        out_file = leaf.strip()
    return (f"{out_path}/{out_file}" if out_path else out_file).lower()


def _write_backup_once(path: Path, raw_bytes: bytes) -> Path | None:
    bak_path = path.with_suffix(path.suffix + ".bak")
    if not bak_path.exists():
        bak_path.write_bytes(raw_bytes)
        return bak_path
    return None


def _escape_attr_value(val: str, quote: str) -> str:
    if quote == "'":
        return xml_escape(val, {"'": "&apos;"})
    return xml_escape(val, {'"': "&quot;"})


def _find_owning_mod_dir(osp_path: Path, mods_dir: Path) -> Path | None:
    try:
        rel = osp_path.relative_to(mods_dir)
    except ValueError:
        return None
    if len(rel.parts) < 2:
        return None
    return mods_dir / rel.parts[0]


def _mod_still_has_name(mod_dir: Path, name: str) -> bool:
    ss_dir = mod_dir / "CalienteTools" / "BodySlide" / "SliderSets"
    if not ss_dir.is_dir():
        return False
    dummy_mod = ModEntry(
        name=mod_dir.name,
        priority=0,
        enabled=True,
        unmanaged=False,
        separator=None,
        path=mod_dir,
    )
    for osp_file in ss_dir.rglob("*.osp"):
        entries, _ = parse_osp_file(osp_file, dummy_mod, str(osp_file.relative_to(mod_dir)))
        if any(e.name == name for e in entries):
            return True
    return False


def rename_slider_set(
    osp_abs_path: str | Path,
    old_name: str,
    target_key: str,
    new_name: str,
    mo2_mods_dir: str | Path,
    existing_names_lower: set[str] | None = None,
    update_mod_groups: bool = True,
) -> RenameResult:
    """Surgically rename one <SliderSet name='...'> entry matching (old_name, target_key).

    Creates a .bak backup before editing, preserves original encoding and XML formatting,
    verifies the resulting .osp parses with the new name, and updates sibling SliderGroups
    XML files inside the same mod only if no other SliderSet in that mod still uses old_name.
    """
    mods_dir = Path(mo2_mods_dir).expanduser().resolve()
    osp_path = Path(osp_abs_path).expanduser().resolve()

    try:
        osp_path.relative_to(mods_dir)
    except ValueError as exc:
        raise ValueError(f"Refusing to edit file outside MO2 mods folder: {osp_path}") from exc

    if not osp_path.is_file() or osp_path.suffix.lower() != ".osp":
        raise ValueError(f"Target .osp file not found: {osp_path}")

    old_clean = old_name
    new_clean = new_name.strip()
    if not new_clean:
        raise ValueError("New SliderSet name cannot be empty.")
    if any(ord(ch) < 32 for ch in new_clean):
        raise ValueError("New SliderSet name cannot contain control characters or newlines.")
    if new_clean == old_clean:
        raise ValueError("New SliderSet name must differ from the current name.")
    if existing_names_lower is not None and new_clean.lower() in existing_names_lower:
        raise ValueError(f"Another SliderSet already uses the name '{new_clean}'.")

    raw_bytes = osp_path.read_bytes()
    text, encoding = _decode_preserving_encoding(raw_bytes)
    want_target = target_key.strip().lower()

    matched_span: tuple[int, int] | None = None
    replacement_text = ""

    for m in _SLIDERSET_BLOCK_RE.finditer(text):
        prefix, attrs, body = m.group(1), m.group(2), m.group(3)
        name_m = _NAME_ATTR_RE.search(attrs)
        if not name_m:
            continue
        found_name = html.unescape(name_m.group(3)).strip()
        if found_name != old_clean.strip():
            continue
        found_target = _extract_block_target_key(body)
        if found_target != want_target:
            continue
        if matched_span is not None:
            raise ValueError(
                f"Multiple SliderSets in {osp_path.name} match both name '{old_clean}' and target '{want_target}'."
            )
        quote = name_m.group(2)
        escaped_new = _escape_attr_value(new_clean, quote)
        new_attrs = (
            attrs[: name_m.start()]
            + f"{name_m.group(1)}{quote}{escaped_new}{quote}"
            + attrs[name_m.end() :]
        )
        matched_span = (m.start(), m.end())
        replacement_text = f"{prefix}{new_attrs}{body}"

    if matched_span is None:
        raise ValueError(
            f"Could not find SliderSet '{old_clean}' targeting '{want_target}' inside {osp_path.name}."
        )

    new_text = text[: matched_span[0]] + replacement_text + text[matched_span[1] :]
    bak_path = _write_backup_once(osp_path, raw_bytes)
    osp_path.write_bytes(new_text.encode(encoding))

    # Verify the modified .osp parses and contains the renamed entry.
    dummy_mod = ModEntry(
        name=osp_path.parent.name,
        priority=0,
        enabled=True,
        unmanaged=False,
        separator=None,
        path=osp_path.parent,
    )
    verified_entries, _ = parse_osp_file(osp_path, dummy_mod, osp_path.name)
    ok = any(e.name == new_clean and e.target_key == want_target for e in verified_entries)
    if not ok:
        # Restore original file immediately.
        osp_path.write_bytes(raw_bytes)
        raise RuntimeError(f"Post-write verification failed for {osp_path.name}; original file restored.")

    modified_files = [str(osp_path)]
    backup_files = [str(bak_path)] if bak_path is not None else []

    if update_mod_groups:
        mod_dir = _find_owning_mod_dir(osp_path, mods_dir)
        if mod_dir is not None and not _mod_still_has_name(mod_dir, old_clean.strip()):
            sg_dir = mod_dir / "CalienteTools" / "BodySlide" / "SliderGroups"
            if sg_dir.is_dir():
                for xml_file in sorted(sg_dir.rglob("*.xml")):
                    try:
                        xml_raw = xml_file.read_bytes()
                        xml_text, xml_enc = _decode_preserving_encoding(xml_raw)
                    except OSError:
                        continue
                    changed = False

                    def _replace_member(mm: re.Match[str]) -> str:
                        nonlocal changed
                        m_prefix, m_attrs, m_suffix = mm.group(1), mm.group(2), mm.group(3)
                        nm = _NAME_ATTR_RE.search(m_attrs)
                        if not nm:
                            return mm.group(0)
                        if html.unescape(nm.group(3)).strip() != old_clean.strip():
                            return mm.group(0)
                        changed = True
                        q = nm.group(2)
                        esc_val = _escape_attr_value(new_clean, q)
                        updated_attrs = (
                            m_attrs[: nm.start()]
                            + f"{nm.group(1)}{q}{esc_val}{q}"
                            + m_attrs[nm.end() :]
                        )
                        return f"{m_prefix}{updated_attrs}{m_suffix}"

                    updated_xml = _MEMBER_TAG_RE.sub(_replace_member, xml_text)
                    if changed:
                        xml_bak = _write_backup_once(xml_file, xml_raw)
                        xml_file.write_bytes(updated_xml.encode(xml_enc))
                        modified_files.append(str(xml_file))
                        if xml_bak is not None:
                            backup_files.append(str(xml_bak))

    return RenameResult(
        old_name=old_clean,
        new_name=new_clean,
        osp_path=str(osp_path),
        modified_files=modified_files,
        backup_files=backup_files,
    )
