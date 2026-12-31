"""Mod Organizer 2 (MO2) instance, profile, priority, and separator loader."""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path

_BYTEARRAY_RE = re.compile(r"^@ByteArray\((.*)\)$", re.DOTALL)
_OUTPUT_KEYWORDS = ("output", "build", "generated", "meshes")


@dataclass(slots=True)
class MO2Instance:
    mo2_dir: Path
    base_dir: Path
    mods_dir: Path
    profiles_dir: Path
    overwrite_dir: Path
    selected_profile: str | None = None
    profiles: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ModEntry:
    name: str
    priority: int  # 0 = lowest (top of MO2 left pane), larger = higher (wins VFS)
    enabled: bool
    unmanaged: bool
    separator: str | None
    path: Path
    is_overwrite: bool = False


@dataclass(slots=True)
class ProfileData:
    instance: MO2Instance
    profile_name: str
    mods: list[ModEntry]  # Visual top-to-bottom order (priority ascending)
    separators: list[str]  # Visual top-to-bottom order (cleaned names without _separator)
    auto_output_mods: list[str]
    auto_postprocess_mods: list[str] = field(default_factory=list)

    @property
    def enabled_mods(self) -> list[ModEntry]:
        return [m for m in self.mods if m.enabled and not m.unmanaged and m.path.is_dir()]


def _strip_bytearray(value: str) -> str:
    value = value.strip()
    match = _BYTEARRAY_RE.match(value)
    if match:
        return match.group(1)
    return value


def _read_text_fallback(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _parse_ini_sections(ini_text: str) -> dict[str, dict[str, str]]:
    """Parse ModOrganizer.ini safely even when duplicate/unusual Qt keys exist."""
    sections: dict[str, dict[str, str]] = {}
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # preserve case
    try:
        parser.read_string(ini_text)
        for sec in parser.sections():
            sections[sec.lower()] = {k.lower(): v for k, v in parser.items(sec)}
        return sections
    except configparser.Error:
        current = ""
        for line in ini_text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(";") or stripped.startswith("#"):
                continue
            if stripped.startswith("[") and stripped.endswith("]"):
                current = stripped[1:-1].strip().lower()
                sections.setdefault(current, {})
            elif "=" in stripped and current:
                k, v = stripped.split("=", 1)
                sections.setdefault(current, {})[k.strip().lower()] = v.strip()
        return sections


def _resolve_mo2_path(raw_value: str | None, base_dir: Path, default_path: Path) -> Path:
    if not raw_value:
        return default_path
    cleaned = _strip_bytearray(raw_value).strip().strip('"')
    if not cleaned:
        return default_path
    cleaned = cleaned.replace("%BASE_DIR%", str(base_dir))
    cleaned = cleaned.replace("/", "\\") if "\\" in str(base_dir) else cleaned.replace("\\", "/")
    path = Path(cleaned)
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def parse_mo2_ini(mo2_dir: str | Path) -> MO2Instance:
    """Parse an MO2 directory and its optional ModOrganizer.ini."""
    root = Path(mo2_dir).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"MO2 directory not found: {root}")

    ini_path = root / "ModOrganizer.ini"
    sections: dict[str, dict[str, str]] = {}
    if ini_path.is_file():
        sections = _parse_ini_sections(_read_text_fallback(ini_path))

    settings = sections.get("settings", {})
    general = sections.get("general", {})

    raw_base = settings.get("base_directory") or general.get("base_directory")
    base_dir = _resolve_mo2_path(raw_base, root, root)

    mods_dir = _resolve_mo2_path(settings.get("mod_directory"), base_dir, base_dir / "mods")
    profiles_dir = _resolve_mo2_path(
        settings.get("profiles_directory"), base_dir, base_dir / "profiles"
    )
    overwrite_dir = _resolve_mo2_path(
        settings.get("overwrite_directory"), base_dir, base_dir / "overwrite"
    )

    selected_profile: str | None = None
    raw_profile = general.get("selected_profile") or settings.get("selected_profile")
    if raw_profile:
        val = _strip_bytearray(raw_profile).strip()
        if val:
            selected_profile = val

    profiles: list[str] = []
    if profiles_dir.is_dir():
        for child in sorted(profiles_dir.iterdir(), key=lambda p: p.name.lower()):
            if child.is_dir() and (child / "modlist.txt").is_file():
                profiles.append(child.name)

    if selected_profile and selected_profile not in profiles:
        # Case-insensitive match fallback
        ci_map = {p.lower(): p for p in profiles}
        selected_profile = ci_map.get(selected_profile.lower(), profiles[0] if profiles else None)
    elif not selected_profile and profiles:
        selected_profile = profiles[0]

    return MO2Instance(
        mo2_dir=root,
        base_dir=base_dir,
        mods_dir=mods_dir,
        profiles_dir=profiles_dir,
        overwrite_dir=overwrite_dir,
        selected_profile=selected_profile,
        profiles=profiles,
    )


def detect_output_mods(mods: list[ModEntry]) -> list[str]:
    """Auto-detect likely BodySlide output mods among enabled mods."""
    detected: list[str] = []
    for mod in mods:
        if not mod.enabled or mod.unmanaged or mod.is_overwrite:
            continue
        low = mod.name.lower()
        if low.startswith("bodyslide audit") or "needs build" in low:
            continue
        if ("bodyslide" in low and any(kw in low for kw in _OUTPUT_KEYWORDS)) or (
            "bs output" in low
        ) or ("bs_output" in low) or ("bs-output" in low):
            detected.append(mod.name)
    return detected


def detect_postprocess_mods(mods: list[ModEntry]) -> list[str]:
    """Auto-detect shader post-processor output mods (e.g. ParallaxGen / PGPatcher)."""
    detected: list[str] = []
    for mod in mods:
        if not mod.enabled or mod.unmanaged or mod.is_overwrite:
            continue
        low = mod.name.lower()
        if (
            "parallaxgen" in low
            or "pgpatcher" in low
            or ("pbr" in low and "output" in low)
            or ("complex material" in low and "output" in low)
        ):
            detected.append(mod.name)
    return detected


def load_profile(instance: MO2Instance, profile_name: str | None = None) -> ProfileData:
    """Load an MO2 profile's modlist.txt preserving visual priority and separators.

    MO2 stores modlist.txt in reverse order of the left pane:
      - Line 1 in modlist.txt = bottom of left pane = highest priority (wins conflicts)
      - Last line in modlist.txt = top of left pane = lowest priority
    Separators appear as `-<Name>_separator` (or occasionally `+<Name>_separator`).
    """
    chosen = profile_name or instance.selected_profile
    if not chosen:
        if not instance.profiles:
            raise FileNotFoundError(
                f"No MO2 profiles with modlist.txt found in: {instance.profiles_dir}"
            )
        chosen = instance.profiles[0]

    if chosen not in instance.profiles:
        raise ValueError(f"Unknown MO2 profile: {chosen}")
    modlist_path = instance.profiles_dir / chosen / "modlist.txt"
    if not modlist_path.is_file():
        raise FileNotFoundError(f"Profile modlist.txt not found: {modlist_path}")

    raw_lines = _read_text_fallback(modlist_path).splitlines()
    entries = [line.strip() for line in raw_lines if line.strip() and not line.strip().startswith("#")]
    # Reverse so we walk visually top-to-bottom: priority 0 = lowest, higher wins.
    entries.reverse()

    mods: list[ModEntry] = []
    separators: list[str] = []
    current_separator: str | None = None
    priority = 0

    for line in entries:
        prefix = line[0]
        if prefix not in ("+", "-", "*"):
            continue
        name = line[1:].strip()
        if not name:
            continue

        if name in (".", "..") or Path(name).name != name:
            raise ValueError(f"Invalid mod folder: {name}")

        # Detect separators BEFORE filtering disabled mods.
        if name.endswith("_separator"):
            sep_label = name[: -len("_separator")].strip()
            if sep_label:
                current_separator = sep_label
                if sep_label not in separators:
                    separators.append(sep_label)
            continue

        enabled = prefix == "+"
        unmanaged = prefix == "*"
        mods.append(
            ModEntry(
                name=name,
                priority=priority,
                enabled=enabled,
                unmanaged=unmanaged,
                separator=current_separator,
                path=instance.mods_dir / name,
                is_overwrite=False,
            )
        )
        priority += 1

    auto_outputs = detect_output_mods(mods)
    auto_postprocess = detect_postprocess_mods(mods)
    return ProfileData(
        instance=instance,
        profile_name=chosen,
        mods=mods,
        separators=separators,
        auto_output_mods=auto_outputs,
        auto_postprocess_mods=auto_postprocess,
    )
