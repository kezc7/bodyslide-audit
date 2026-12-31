"""Fast VFS scanner and audit engine for MO2 + OBody (3BA + TNG)."""

from __future__ import annotations

import os
import posixpath
import re
import struct
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from .classifier import (
    ScanConfig,
    classify_slider_set,
    family_score,
    is_family_enabled,
    matches_ignore_keywords,
    natural_name_key,
)
from .morphs import bodytri_links, read_tri_strings as _read_tri_strings
from .mo2 import MO2Instance, ModEntry, ProfileData, load_profile
from .osp import ParseWarning, SliderSetEntry, parse_osp_file, parse_slider_group_file

_MTIME_TOLERANCE = 2.0  # NTFS/FAT granularity buffer
_RE_WEIGHT_SUFFIX = re.compile(r"_[01]\.nif$", re.IGNORECASE)
_RE_CUSTOM_BODY_FILE = re.compile(
    r"^(femalebody|malebody|femalehands|malehands|femalefeet|malefeet)_[01]\.nif$",
    re.IGNORECASE,
)
_RE_ASCII_RUN = re.compile(rb"[A-Za-z0-9_ \-\.]{3,80}")
_EXCLUDED_ARMOR_TOKENS = (
    "_gnd",
    "_go.nif",
    "go.nif",
    "1stperson",
    "firstperson",
    "weapon",
    "shield",
)


@dataclass(slots=True)
class VfsFile:
    mod_name: str
    priority: int
    abs_path: Path
    mtime: float
    is_output_mod: bool
    is_postprocess_mod: bool = False


@dataclass(slots=True)
class AuditReport:
    mo2_dir: str
    profile_name: str
    output_mods: list[str]
    postprocess_mods: list[str]
    include_overwrite: bool
    separators: list[str]
    separator_filter: str | None
    separator_mode: str
    scan_duration_ms: int
    config: dict[str, Any]
    summary: dict[str, int]
    items: list[dict[str, Any]]
    collisions: list[dict[str, Any]]
    duplicate_names: list[dict[str, Any]]
    followers: list[dict[str, Any]]
    unconverted_armors: list[dict[str, Any]]
    orphans: list[dict[str, Any]]
    ungrouped: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    project_names: set[str] = field(default_factory=set)
    baseline: dict[str, Any] = field(default_factory=dict)
    inventory: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mo2_dir": self.mo2_dir,
            "profile_name": self.profile_name,
            "output_mods": self.output_mods,
            "postprocess_mods": self.postprocess_mods,
            "include_overwrite": self.include_overwrite,
            "separators": self.separators,
            "separator_filter": self.separator_filter,
            "separator_mode": self.separator_mode,
            "scan_duration_ms": self.scan_duration_ms,
            "config": self.config,
            "summary": self.summary,
            "items": self.items,
            "collisions": self.collisions,
            "duplicate_names": self.duplicate_names,
            "followers": self.followers,
            "unconverted_armors": self.unconverted_armors,
            "orphans": self.orphans,
            "ungrouped": self.ungrouped,
            "warnings": self.warnings,
            "baseline": self.baseline,
        }


def _find_subdir_ci(parent: Path, name: str) -> Path | None:
    """Case-insensitive single-level directory lookup."""
    target = name.lower()
    try:
        with os.scandir(parent) as it:
            for entry in it:
                if entry.name.lower() == target and entry.is_dir():
                    return Path(entry.path)
    except OSError:
        return None
    return None


def _walk_files(root: Path, extensions: tuple[str, ...] | None = None):
    """Fast recursive os.scandir yielding (rel_posix_path, abs_path, mtime)."""
    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        current, rel_prefix = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((Path(entry.path), rel))
                        elif entry.is_file(follow_symlinks=False):
                            if extensions is not None and not entry.name.lower().endswith(extensions):
                                continue
                            mtime = entry.stat(follow_symlinks=False).st_mtime
                            yield rel, Path(entry.path), mtime
                    except OSError:
                        continue
        except OSError:
            continue


def _build_separator_matcher(
    separators: list[str], selected: str | None, mode: str
):
    if mode == "all":
        return lambda _sep: True
    labels = [s.lower() for s in separators]
    if not selected or selected.lower() not in labels:
        raise ValueError("Choose an existing separator for this profile.")
    if mode == "exact":
        return lambda sep: (sep or "").lower() == selected.lower()
    if mode == "from_separator_down":
        allowed = set(labels[labels.index(selected.lower()):])
        return lambda sep: (sep or "").lower() in allowed
    raise ValueError("Unknown separator mode.")


def _extract_ascii_strings(data: bytes) -> set[str]:
    out: set[str] = set()
    for m in _RE_ASCII_RUN.finditer(data):
        s = m.group(0).decode("ascii", errors="ignore").strip().lower()
        if s:
            out.add(s)
    return out


def _read_nif_strings(path: Path) -> set[str]:
    """Read Skyrim SE NIF header string table, falling back to ASCII runs."""
    try:
        with path.open("rb") as fh:
            data = fh.read(262144)
    except OSError:
        return set()

    if data.startswith(b"Gamebryo File Format"):
        try:
            nl = data.find(b"\n")
            if nl != -1:
                pos = nl + 1
                _ver, endian, user_ver, num_blocks, user_ver2 = struct.unpack_from("<IBIII", data, pos)
                pos += 17
                # Only parse little-endian Skyrim-style NIF headers (user_ver == 12).
                if endian == 1 and user_ver == 12 and num_blocks < 100000:
                    # 3 exportInfo shortstrings (uint8 length including optional null).
                    for _ in range(3):
                        ln = data[pos]
                        pos += 1 + ln
                    num_block_types = struct.unpack_from("<H", data, pos)[0]
                    pos += 2
                    for _ in range(num_block_types):
                        ln = struct.unpack_from("<I", data, pos)[0]
                        pos += 4 + ln
                    pos += num_blocks * 2  # blockTypeIndex (uint16)
                    pos += num_blocks * 4  # blockSize (uint32)
                    num_strings, _max_str_len = struct.unpack_from("<II", data, pos)
                    pos += 8
                    if num_strings < 100000:
                        strings: set[str] = set()
                        for _ in range(num_strings):
                            if pos + 4 > len(data):
                                break
                            ln = struct.unpack_from("<I", data, pos)[0]
                            pos += 4
                            if ln > 2048 or pos + ln > len(data):
                                break
                            val = data[pos : pos + ln].decode("utf-8", errors="ignore").strip("\x00 ").lower()
                            pos += ln
                            if val:
                                strings.add(val)
                        if strings:
                            return strings
        except (struct.error, IndexError, ValueError):
            pass

    return _extract_ascii_strings(data[:131072])


def _evaluate_candidate(
    cand: SliderSetEntry,
    mesh_output_winner: dict[str, VfsFile],
    mesh_vfs_winner: dict[str, VfsFile],
    cfg: ScanConfig,
) -> dict[str, Any]:
    """Compute build status and file diagnostics for one SliderSet candidate."""
    expected_nifs = cand.expected_nif_files()
    expected_tri = cand.expected_tri_file if cfg.require_morphs else None

    missing_nifs = [p for p in expected_nifs if p.lower() not in mesh_output_winner]
    missing_tri = (
        expected_tri
        if (expected_tri is not None and expected_tri.lower() not in mesh_output_winner)
        else None
    )
    has_prebuilt_in_vfs = all(p.lower() in mesh_vfs_winner for p in expected_nifs)
    nifs_present = not missing_nifs
    tri_present = (expected_tri is None) or (missing_tri is None)

    shadowed_by: list[str] = []
    built_mtimes: list[float] = []
    output_owners: list[str] = []

    winners = {}
    check_files = list(expected_nifs)
    if expected_tri is not None:
        check_files.append(expected_tri)
    for rel_p in check_files:
        lk = rel_p.lower()
        vfs_file = mesh_vfs_winner.get(lk)
        winners[lk] = vfs_file.mod_name if vfs_file else None
        if lk in mesh_output_winner:
            out_file = mesh_output_winner[lk]
            vfs_file = mesh_vfs_winner[lk]
            built_mtimes.append(out_file.mtime)
            if out_file.mod_name not in output_owners:
                output_owners.append(out_file.mod_name)
            if not vfs_file.is_output_mod and not vfs_file.is_postprocess_mod and vfs_file.mod_name not in shadowed_by:
                shadowed_by.append(vfs_file.mod_name)

    source_mtime = max(
        [cand.osp_mtime] + ([cand.source_mtime] if cand.source_mtime is not None else [])
    )

    if shadowed_by:
        status = "SHADOWED_BY_MOD"
    elif missing_nifs:
        status = "MISSING_OUTPUT"
    elif missing_tri is not None:
        status = "MISSING_MORPH"
    elif cfg.check_stale and built_mtimes and source_mtime > (min(built_mtimes) + _MTIME_TOLERANCE):
        status = "STALE"
    else:
        status = "BUILT_OK"

    if cand.source_missing:
        status = "BROKEN_SOURCE"

    return {
        "status": status,
        "missing_nifs": missing_nifs,
        "missing_tri": missing_tri,
        "has_prebuilt_in_vfs": has_prebuilt_in_vfs,
        "nifs_present": nifs_present,
        "tri_present": tri_present,
        "shadowed_by": shadowed_by,
        "output_owners": output_owners,
        "file_winners": winners,
        "built_mtimes": built_mtimes,
        "source_mtime": source_mtime,
    }


def _score_candidate_against_built(
    cand: SliderSetEntry,
    built_nif_strings: set[str],
    built_tri_strings: set[str],
    common_shapes: set[str] | None = None,
    common_sliders: set[str] | None = None,
) -> float:
    """Compute [0.0, 1.0] overlap score between a candidate's shapes/sliders and built files.

    When multiple candidates share most shapes (e.g. 'full feature' vs 'flat crotch'),
    weighting distinctive shapes/sliders avoids denominator bias.
    """
    distinct_parts: list[tuple[float, float]] = []
    if cand.shape_names and built_nif_strings:
        cand_shapes = {s.lower() for s in cand.shape_names}
        d_shapes = cand_shapes - (common_shapes or set())
        if d_shapes:
            hit = sum(1 for s in d_shapes if s in built_nif_strings)
            distinct_parts.append((0.7, hit / len(d_shapes)))
    if cand.slider_names and built_tri_strings:
        cand_sliders = {s.lower() for s in cand.slider_names}
        d_sliders = cand_sliders - (common_sliders or set())
        if d_sliders:
            hit = sum(1 for s in d_sliders if s in built_tri_strings)
            distinct_parts.append((0.3, hit / len(d_sliders)))
    if distinct_parts:
        total_w = sum(w for w, _ in distinct_parts)
        return sum(w * v for w, v in distinct_parts) / total_w

    weights: list[float] = []
    if cand.shape_names and built_nif_strings:
        cand_shapes = {s.lower() for s in cand.shape_names}
        hit = sum(1 for s in cand_shapes if s in built_nif_strings)
        weights.append(hit / len(cand_shapes))
    if cand.slider_names and built_tri_strings:
        cand_sliders = {s.lower() for s in cand.slider_names}
        hit = sum(1 for s in cand_sliders if s in built_tri_strings)
        weights.append(hit / len(cand_sliders))
    if not weights:
        return 0.0
    return sum(weights) / len(weights)


def _serialize_candidate(
    entry: SliderSetEntry,
    candidate_status: str | None = None,
    is_built_match: bool = False,
    match_score: float = 0.0,
) -> dict[str, Any]:
    return {
        "name": entry.name,
        "mod_name": entry.mod_name,
        "mod_priority": entry.mod_priority,
        "separator": entry.separator,
        "osp_rel_path": entry.osp_rel_path,
        "body_family": entry.body_family,
        "gender": entry.gender,
        "groups": entry.groups,
        "gen_weights": entry.gen_weights,
        "has_morph_sliders": entry.has_morph_sliders,
        "slider_count": entry.slider_count,
        "zap_count": entry.zap_count,
        "candidate_status": candidate_status,
        "is_built_match": is_built_match,
        "match_score": round(match_score, 3),
        "source_missing": entry.source_missing,
        "source_expected_rel": entry.source_expected_rel,
    }


def _strip_weight_or_ext(rel_lower: str) -> str:
    if rel_lower.endswith("_0.nif") or rel_lower.endswith("_1.nif"):
        return rel_lower[:-6]
    if rel_lower.endswith(".nif") or rel_lower.endswith(".tri"):
        return rel_lower[:-4]
    return rel_lower


def _audit_followers(
    enabled_mods: list[ModEntry],
    output_mod_set: set[str],
    mesh_vfs_winner: dict[str, VfsFile],
    owners: dict[str, str],
) -> list[dict[str, Any]]:
    """Resolve linked morphs on the effective loose meshes for each custom body."""
    results: list[dict[str, Any]] = []
    for mod in enabled_mods:
        if mod.is_overwrite or mod.name.lower() in output_mod_set:
            continue
        meshes_dir = _find_subdir_ci(mod.path, "meshes")
        if not meshes_dir:
            continue
        actors_dir = _find_subdir_ci(meshes_dir, "actors")
        if not actors_dir:
            continue
        char_dir = _find_subdir_ci(actors_dir, "character")
        if not char_dir:
            continue

        body_groups: dict[str, dict[str, Any]] = {}
        for rel, _, _ in _walk_files(char_dir, (".nif",)):
            parts = rel.lower().split("/")
            if parts[0] in ("character assets", "character assets female"):
                continue
            if not _RE_CUSTOM_BODY_FILE.match(parts[-1]):
                continue
            key = "meshes/actors/character/" + rel.lower()
            winning = mesh_vfs_winner.get(key)
            if not winning or owners.get(key) != mod.name:
                continue
            base = _strip_weight_or_ext(key)
            info = body_groups.setdefault(base, {
                "base_path": base, "nif_files": [], "tri_path": base + ".tri",
                "tri_provider": None, "references": [], "has_tri": True,
            })
            info["nif_files"].append(parts[-1])
            links = bodytri_links(winning.abs_path)
            for link in sorted(links or {""}):
                tri = link.replace("\\", "/").lower().removeprefix("data/").removeprefix("meshes/")
                tri_key = posixpath.normpath("meshes/" + tri)
                provider = mesh_vfs_winner.get(tri_key) if tri.endswith(".tri") else None
                if links is None:
                    state = "UNVERIFIED"
                elif not links:
                    state = "NO_BODYTRI"
                elif not provider:
                    state = "UNRESOLVED_TRI"
                else:
                    state = "CUSTOM_TRI" if tri_key == base + ".tri" else "SHARED_TRI"
                info["references"].append({
                    "mesh": parts[-1], "winner": winning.mod_name, "status": state,
                    "path": tri_key if link else None, "provider": provider.mod_name if provider else None,
                })
                if not provider:
                    info["has_tri"] = False
                else:
                    info["tri_path"] = tri_key
                    info["tri_provider"] = provider.mod_name

        if not body_groups:
            continue

        mesh_entries = list(body_groups.values())
        states = {r["status"] for m in mesh_entries for r in m["references"]}
        missing_tri_count = sum(not m["has_tri"] for m in mesh_entries)
        status = next((k for k in ("UNRESOLVED_TRI", "NO_BODYTRI", "UNVERIFIED") if k in states), "OK")

        results.append(
            {
                "mod_name": mod.name,
                "mod_priority": mod.priority,
                "separator": mod.separator,
                "status": status,
                "missing_tri_count": missing_tri_count,
                "body_meshes": mesh_entries,
                "note": {
                    "UNRESOLVED_TRI": "Referenced TRI not found in loose files. Check archives and conversion paths.",
                    "NO_BODYTRI": "No attached BODYTRI found on at least one mesh. Check for a conversion.",
                    "UNVERIFIED": "Mesh format unreadable or unsupported. Verify manually.",
                    "OK": "Linked morph files found. In-game compatibility is unverified.",
                }[status],
            }
        )

    results.sort(key=lambda r: (0 if r["status"] != "OK" else 1, r["mod_name"].lower()))
    return results


def _audit_unconverted_armors(
    enabled_mods: list[ModEntry],
    output_mod_set: set[str],
    mesh_vfs_winner: dict[str, VfsFile],
    relevant_targets: set[str],
    ignored_targets_map: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """Find armor/clothing mods shipping _0/_1.nif meshes without any relevant .osp."""
    results: list[dict[str, Any]] = []
    for mod in enabled_mods:
        if mod.is_overwrite or mod.name.lower() in output_mod_set:
            continue
        meshes_dir = _find_subdir_ci(mod.path, "meshes")
        if not meshes_dir:
            continue

        uncovered: dict[str, dict[str, Any]] = {}
        for category in ("armor", "clothes"):
            cat_dir = _find_subdir_ci(meshes_dir, category)
            if not cat_dir:
                continue
            for rel, _abs_path, _mtime in _walk_files(cat_dir, (".nif",)):
                rel_lower = rel.lower()
                if not _RE_WEIGHT_SUFFIX.search(rel_lower):
                    continue
                if any(tok in rel_lower for tok in _EXCLUDED_ARMOR_TOKENS):
                    continue
                full_rel_lower = f"meshes/{category}/{rel_lower}"
                if mesh_vfs_winner.get(full_rel_lower) and mesh_vfs_winner[full_rel_lower].mod_name != mod.name:
                    continue
                base_lower = _strip_weight_or_ext(full_rel_lower)
                if base_lower in relevant_targets:
                    continue
                base_display = f"meshes/{category}/{rel[:-6]}"
                tri_key = f"{base_lower}.tri"
                has_tri = tri_key in mesh_vfs_winner
                ignored_fams = sorted(set(ignored_targets_map.get(base_lower, [])))
                entry = uncovered.setdefault(
                    base_lower,
                    {
                        "base_path": base_display,
                        "has_prebuilt_tri": has_tri,
                        "ignored_body_osps": ignored_fams,
                    },
                )
                if has_tri:
                    entry["has_prebuilt_tri"] = True

        if not uncovered:
            continue

        meshes_list = [v for _, v in sorted(uncovered.items())]
        has_any_ignored_osp = any(bool(m["ignored_body_osps"]) for m in meshes_list)
        all_have_tri = all(m["has_prebuilt_tri"] for m in meshes_list)
        results.append(
            {
                "mod_name": mod.name,
                "mod_priority": mod.priority,
                "separator": mod.separator,
                "mesh_count": len(meshes_list),
                "meshes_with_tri": sum(1 for m in meshes_list if m["has_prebuilt_tri"]),
                "all_have_tri": all_have_tri,
                "has_ignored_body_osp": has_any_ignored_osp,
                "meshes": meshes_list,
                "truncated": False,
            }
        )

    results.sort(key=lambda r: (-r["mesh_count"], r["mod_name"].lower()))
    return results


def _audit_orphans(
    output_files_seen: list[tuple[str, str, Path]],
    all_osp_targets: set[str],
) -> list[dict[str, Any]]:
    """Read-only report of .nif/.tri files in output mods matching no enabled .osp."""
    orphans: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for mod_name, rel_path, _abs_path in output_files_seen:
        rel_lower = rel_path.lower()
        base_lower = _strip_weight_or_ext(rel_lower)
        if base_lower in all_osp_targets:
            continue
        key = (mod_name.lower(), rel_lower)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        orphans.append(
            {
                "output_mod": mod_name,
                "rel_path": rel_path,
                "base_path": base_lower,
                "kind": "tri" if rel_lower.endswith(".tri") else "nif",
            }
        )
    orphans.sort(key=lambda o: (o["output_mod"].lower(), o["rel_path"].lower()))
    return orphans


def run_audit(
    instance: MO2Instance,
    profile_name: str | None = None,
    config: ScanConfig | None = None,
    profile_data: ProfileData | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> AuditReport:
    """Run a full MO2 + BodySlide + OBody audit."""
    started = time.perf_counter()
    last_emit_time = [0.0]

    def _emit(
        phase: str,
        percent: float,
        message: str,
        current: int = 0,
        total: int = 0,
        detail: str = "",
        force: bool = False,
    ) -> None:
        if progress_cb is None:
            return
        now = time.perf_counter()
        if not force and (now - last_emit_time[0]) < 0.06:
            return
        last_emit_time[0] = now
        progress_cb(
            {
                "phase": phase,
                "percent": round(max(0.0, min(100.0, percent)), 1),
                "message": message,
                "current": current,
                "total": total,
                "detail": detail,
            }
        )

    _emit("scanning_mods", 1.0, "Loading MO2 profile...", force=True)
    profile = profile_data or load_profile(instance, profile_name)
    cfg = config or ScanConfig(
        output_mods=list(profile.auto_output_mods),
        postprocess_mods=list(profile.auto_postprocess_mods),
    )

    output_mod_set = {name.lower() for name in cfg.output_mods}
    postprocess_mod_set = {name.lower() for name in cfg.postprocess_mods}
    enabled_mods = list(profile.enabled_mods)
    missing_outputs = output_mod_set - {m.name.lower() for m in enabled_mods}
    if missing_outputs:
        raise ValueError("Output mod unavailable. Check the profile and rediscover: " + ", ".join(sorted(missing_outputs)))

    # Optionally treat Overwrite as the highest-priority VFS layer and output target.
    all_vfs_mods: list[ModEntry] = list(enabled_mods)
    if cfg.include_overwrite and instance.overwrite_dir.is_dir():
        max_prio = (enabled_mods[-1].priority + 1) if enabled_mods else 0
        all_vfs_mods.append(
            ModEntry(
                name="Overwrite",
                priority=max_prio,
                enabled=True,
                unmanaged=False,
                separator=None,
                path=instance.overwrite_dir,
                is_overwrite=True,
            )
        )

    _build_separator_matcher(
        profile.separators, cfg.separator_filter, cfg.separator_mode
    )

    warnings: list[ParseWarning] = []
    # VFS maps (keys are lowercased forward-slash relative paths)
    osp_vfs: dict[str, tuple[ModEntry, str, Path]] = {}
    helper_names: set[str] = set()
    group_vfs: dict[str, tuple[ModEntry, str, Path]] = {}
    shapedata_vfs: dict[str, tuple[Path, float]] = {}
    bs_nif_vfs: dict[str, tuple[Path, float]] = {}
    mesh_vfs_winner: dict[str, VfsFile] = {}
    body_owners: dict[str, str] = {}
    mesh_output_winner: dict[str, VfsFile] = {}
    output_files_seen: list[tuple[str, str, Path]] = []

    total_vfs_mods = max(1, len(all_vfs_mods))
    for mod_idx, mod in enumerate(all_vfs_mods, 1):
        is_output = mod.is_overwrite or (mod.name.lower() in output_mod_set)
        is_postprocess = (not is_output) and (mod.name.lower() in postprocess_mod_set)
        _emit(
            "scanning_mods",
            2.0 + 53.0 * (mod_idx / total_vfs_mods),
            f"Scanning MO2 mods ({mod_idx}/{len(all_vfs_mods)})...",
            current=mod_idx,
            total=len(all_vfs_mods),
            detail=mod.name,
            force=(mod_idx == 1 or mod_idx == len(all_vfs_mods)),
        )

        # 1. CalienteTools/BodySlide
        ct_dir = _find_subdir_ci(mod.path, "CalienteTools")
        if ct_dir:
            bs_dir = _find_subdir_ci(ct_dir, "BodySlide")
            if bs_dir:
                ss_dir = _find_subdir_ci(bs_dir, "SliderSets")
                if ss_dir:
                    for rel, abs_path, mtime in _walk_files(ss_dir, (".osp", ".nif")):
                        rel_low = rel.lower()
                        if rel_low.endswith(".osp"):
                            osp_vfs[rel_low] = (mod, f"CalienteTools/BodySlide/SliderSets/{rel}", abs_path)
                        else:
                            bs_nif_vfs[f"slidersets/{rel_low}"] = (abs_path, mtime)

                sg_dir = _find_subdir_ci(bs_dir, "SliderGroups")
                if sg_dir:
                    for rel, abs_path, _mtime in _walk_files(sg_dir, (".xml",)):
                        if rel.lower() == "_autoneedsbuild.xml":
                            helper_names.add(mod.name)
                            continue
                        group_vfs[rel.lower()] = (mod, f"CalienteTools/BodySlide/SliderGroups/{rel}", abs_path)

                sd_dir = _find_subdir_ci(bs_dir, "ShapeData")
                if sd_dir:
                    for rel, abs_path, mtime in _walk_files(sd_dir, (".nif", ".osd")):
                        rel_low = rel.lower()
                        shapedata_vfs[rel_low] = (abs_path, mtime)
                        if rel_low.endswith(".nif"):
                            bs_nif_vfs[f"shapedata/{rel_low}"] = (abs_path, mtime)

        # 2. meshes/
        meshes_dir = _find_subdir_ci(mod.path, "meshes")
        if meshes_dir:
            for rel, abs_path, mtime in _walk_files(meshes_dir, (".nif", ".tri")):
                full_rel = f"meshes/{rel}"
                key = full_rel.lower()
                vfs_entry = VfsFile(
                    mod_name=mod.name,
                    priority=mod.priority,
                    abs_path=abs_path,
                    mtime=mtime,
                    is_output_mod=is_output,
                    is_postprocess_mod=is_postprocess,
                )
                mesh_vfs_winner[key] = vfs_entry
                if not is_output and not is_postprocess and _RE_CUSTOM_BODY_FILE.match(key.rsplit("/", 1)[-1]):
                    body_owners[key] = mod.name
                if is_output:
                    mesh_output_winner[key] = vfs_entry
                    output_files_seen.append((mod.name, full_rel, abs_path))

    # Parse winning SliderGroups XMLs (merged across all active group XML files).
    member_groups: dict[str, set[str]] = {}
    sorted_groups = sorted(group_vfs.items(), key=lambda kv: kv[1][0].priority)
    total_groups = max(1, len(sorted_groups))
    _emit(
        "parsing_groups",
        55.0,
        f"Parsing SliderGroups ({len(sorted_groups)} XML files)...",
        current=0,
        total=len(sorted_groups),
        force=True,
    )
    for g_idx, (_key, (mod, rel_path, abs_path)) in enumerate(sorted_groups, 1):
        grp_map, grp_warns = parse_slider_group_file(abs_path, mod, rel_path)
        warnings.extend(grp_warns)
        for member_name, grp_names in grp_map.items():
            member_groups.setdefault(member_name, set()).update(grp_names)
        _emit(
            "parsing_groups",
            55.0 + 7.0 * (g_idx / total_groups),
            f"Parsing SliderGroups ({g_idx}/{len(sorted_groups)})...",
            current=g_idx,
            total=len(sorted_groups),
            detail=mod.name,
        )

    # Parse winning .osp files.
    all_entries: list[SliderSetEntry] = []
    sorted_osps = sorted(osp_vfs.items(), key=lambda kv: kv[1][0].priority)
    total_osps = max(1, len(sorted_osps))
    _emit(
        "parsing_osps",
        62.0,
        f"Parsing BodySlide .osp files (0/{len(sorted_osps)})...",
        current=0,
        total=len(sorted_osps),
        force=True,
    )
    for o_idx, (_key, (mod, rel_path, abs_path)) in enumerate(sorted_osps, 1):
        entries, osp_warns = parse_osp_file(abs_path, mod, rel_path)
        warnings.extend(osp_warns)
        for entry in entries:
            entry.groups = sorted(member_groups.get(entry.name, set()))
            # Resolve ShapeData / SliderSets source .nif path (handles ../SliderSets/... too).
            if entry.source_file:
                raw_rel = (
                    f"shapedata/{entry.data_folder}/{entry.source_file}"
                    if entry.data_folder
                    else f"shapedata/{entry.source_file}"
                ).replace("\\", "/")
                norm_rel = posixpath.normpath(raw_rel).lstrip("/")
                entry.source_expected_rel = f"CalienteTools/BodySlide/{norm_rel}"
                sd_hit = bs_nif_vfs.get(norm_rel.lower())
                if sd_hit is not None:
                    entry.source_abs_path, entry.source_mtime = sd_hit
                    entry.source_missing = False
                else:
                    entry.source_missing = True
            else:
                entry.source_missing = True
            sources = [(str(abs_path), entry.osp_mtime)]
            if entry.source_abs_path:
                sources.append((str(entry.source_abs_path), entry.source_mtime))
            for osd in entry.osd_files:
                hit = shapedata_vfs.get(posixpath.normpath(osd))
                if hit:
                    sources.append((str(hit[0]), hit[1]))
                    entry.source_mtime = max(entry.source_mtime or 0, hit[1])
            entry.source_files = tuple(sources)
            classify_slider_set(entry)
            all_entries.append(entry)
        _emit(
            "parsing_osps",
            62.0 + 16.0 * (o_idx / total_osps),
            f"Parsing BodySlide .osp files ({o_idx}/{len(sorted_osps)})...",
            current=o_idx,
            total=len(sorted_osps),
            detail=mod.name,
        )

    # Track ALL targets (including ignored families) for orphan/unconverted diagnostics.
    all_osp_targets: set[str] = {e.target_key for e in all_entries}
    ignored_targets_map: dict[str, list[str]] = {}
    relevant_entries: list[SliderSetEntry] = []
    ignored_count = 0

    for entry in all_entries:
        if is_family_enabled(entry.body_family, cfg) and not matches_ignore_keywords(
            entry, cfg.ignore_keywords
        ):
            relevant_entries.append(entry)
        else:
            ignored_count += 1
            ignored_targets_map.setdefault(entry.target_key, []).append(entry.body_family)

    name_targets: dict[str, set[str]] = {}
    for entry in all_entries:
        name_targets.setdefault(entry.name.lower(), set()).add(entry.target_key)
    ambiguous = {name for name, targets in name_targets.items() if len(targets) > 1}

    candidate_statuses: dict[int, str] = {}

    # Group relevant SliderSets by target_key for collision detection & ranking.
    grouped_targets: dict[str, list[SliderSetEntry]] = {}
    for entry in relevant_entries:
        grouped_targets.setdefault(entry.target_key, []).append(entry)

    relevant_targets: set[str] = set(grouped_targets.keys())
    items: list[dict[str, Any]] = []
    collisions: list[dict[str, Any]] = []
    sorted_target_keys = sorted(grouped_targets.keys())
    total_targets = max(1, len(sorted_target_keys))
    _emit(
        "analyzing",
        78.0,
        f"Analyzing targets & built variants (0/{len(sorted_target_keys)})...",
        current=0,
        total=len(sorted_target_keys),
        force=True,
    )
    for t_idx, target_key in enumerate(sorted_target_keys, 1):
        raw_candidates = grouped_targets[target_key]
        _emit(
            "analyzing",
            78.0 + 14.0 * (t_idx / total_targets),
            f"Analyzing targets & built variants ({t_idx}/{len(sorted_target_keys)})...",
            current=t_idx,
            total=len(sorted_target_keys),
            detail=target_key,
        )
        eval_map: dict[int, dict[str, Any]] = {
            id(c): _evaluate_candidate(c, mesh_output_winner, mesh_vfs_winner, cfg)
            for c in raw_candidates
        }
        score_map: dict[int, float] = {id(c): 0.0 for c in raw_candidates}
        match_map: dict[int, bool] = {id(c): False for c in raw_candidates}

        is_collision = len(raw_candidates) > 1
        detected_built_name: str | None = None

        if is_collision:
            # Inspect built output files on disk only when multiple candidates compete.
            built_nif_strings: set[str] = set()
            built_tri_strings: set[str] = set()
            nif_read_done = False
            tri_read_done = False

            for cand in raw_candidates:
                if not nif_read_done:
                    for p in cand.expected_nif_files():
                        hit = mesh_output_winner.get(p.lower())
                        if hit is not None:
                            built_nif_strings = _read_nif_strings(hit.abs_path)
                            nif_read_done = True
                            break
                if not tri_read_done and cand.expected_tri_file:
                    hit = mesh_output_winner.get(cand.expected_tri_file.lower())
                    if hit is not None:
                        built_tri_strings = _read_tri_strings(hit.abs_path)
                        tri_read_done = True

            shape_sets = [{s.lower() for s in c.shape_names} for c in raw_candidates]
            slider_sets = [{s.lower() for s in c.slider_names} for c in raw_candidates]
            common_shapes = set.intersection(*shape_sets) if all(shape_sets) else set()
            common_sliders = set.intersection(*slider_sets) if all(slider_sets) else set()
            for cand in raw_candidates:
                score_map[id(cand)] = _score_candidate_against_built(
                    cand,
                    built_nif_strings,
                    built_tri_strings,
                    common_shapes=common_shapes,
                    common_sliders=common_sliders,
                )

            present = [c for c in raw_candidates if eval_map[id(c)]["nifs_present"]]
            ranked = sorted(present, key=lambda c: score_map[id(c)], reverse=True)
            detected = None
            if len(ranked) == 1:
                detected = ranked[0]
            elif len(ranked) > 1:
                best, other = (score_map[id(c)] for c in ranked[:2])
                if best >= 0.5 and best - other >= 0.15:
                    detected = ranked[0]
            if detected:
                detected_built_name = detected.name
                match_map[id(detected)] = True
            for c in present:
                ev = eval_map[id(c)]
                if ev["status"] == "BUILT_OK" and c is not detected:
                    ev["status"] = "VARIANT_MISMATCH" if detected else "VARIANT_UNVERIFIED"

            candidates = sorted(
                raw_candidates,
                key=lambda c: (
                    1 if c.source_missing else 0,
                    -family_score(c.body_family),
                    -(1 if eval_map[id(c)]["status"] == "BUILT_OK" else 0),
                    -(1 if match_map[id(c)] else 0),
                    -round(score_map[id(c)], 4),
                    -(1 if eval_map[id(c)]["nifs_present"] else 0),
                    -(1 if eval_map[id(c)]["tri_present"] else 0),
                    -c.mod_priority,
                    -(1 if c.has_morph_sliders else 0),
                    natural_name_key(c.name),
                ),
            )
        else:
            candidates = raw_candidates

        for entry in raw_candidates:
            candidate_statuses[id(entry)] = eval_map[id(entry)]["status"]
        winner = candidates[0]
        win_eval = eval_map[id(winner)]
        status = win_eval["status"]
        missing_nifs = win_eval["missing_nifs"]
        missing_tri = win_eval["missing_tri"]
        has_prebuilt_in_vfs = win_eval["has_prebuilt_in_vfs"]
        shadowed_by = win_eval["shadowed_by"]
        output_owners = win_eval["output_owners"]
        built_mtimes = win_eval["built_mtimes"]
        source_mtime = win_eval["source_mtime"]

        serialized_cands = (
            [
                _serialize_candidate(
                    c,
                    candidate_status=eval_map[id(c)]["status"],
                    is_built_match=match_map[id(c)],
                    match_score=score_map[id(c)],
                )
                for c in candidates
            ]
            if is_collision
            else []
        )

        is_same_mod = len({c.mod_name.lower() for c in candidates}) == 1 if is_collision else True

        for candidate, entry in zip(serialized_cands, candidates):
            ev = eval_map[id(entry)]
            candidate.update({k: ev[k] for k in (
                "missing_nifs", "missing_tri", "has_prebuilt_in_vfs", "shadowed_by", "file_winners"
            )})
            candidate["duplicate_name_conflict"] = entry.name.lower() in ambiguous

        item_dict: dict[str, Any] = {
            "target_key": target_key,
            "target_base_rel": winner.target_base_rel,
            "name": winner.name,
            "mod_name": winner.mod_name,
            "mod_priority": winner.mod_priority,
            "separator": winner.separator,
            "osp_rel_path": winner.osp_rel_path,
            "body_family": winner.body_family,
            "gender": winner.gender,
            "groups": winner.groups,
            "gen_weights": winner.gen_weights,
            "has_morph_sliders": winner.has_morph_sliders,
            "slider_count": winner.slider_count,
            "zap_count": winner.zap_count,
            "status": status,
            "missing_nifs": missing_nifs,
            "missing_tri": missing_tri,
            "has_prebuilt_in_vfs": has_prebuilt_in_vfs,
            "shadowed_by": shadowed_by,
            "output_owners": output_owners,
            "source_mtime": source_mtime,
            "file_winners": win_eval["file_winners"],
            "oldest_built_mtime": min(built_mtimes) if built_mtimes else None,
            "is_collision": is_collision,
            "is_same_mod": is_same_mod,
            "detected_built_name": detected_built_name,
            "source_missing": winner.source_missing,
            "source_expected_rel": winner.source_expected_rel,
            "candidates": serialized_cands,
        }
        items.append(item_dict)

        if is_collision:
            collisions.append(
                {
                    "target_key": target_key,
                    "target_base_rel": winner.target_base_rel,
                    "recommended_winner": winner.name,
                    "recommended_mod": winner.mod_name,
                    "detected_built_name": detected_built_name,
                    "is_same_mod": is_same_mod,
                    "status": status,
                    "candidates": serialized_cands,
                }
            )

    _emit("auditing_extras", 93.0, "Auditing standalone followers (OBody .tri)...", force=True)
    followers = _audit_followers(enabled_mods, output_mod_set, mesh_vfs_winner, body_owners)
    _emit("auditing_extras", 96.0, "Checking armor mods missing 3BA/TNG conversions...", force=True)
    unconverted_armors = _audit_unconverted_armors(
        enabled_mods,
        output_mod_set,
        mesh_vfs_winner,
        relevant_targets,
        ignored_targets_map,
    )
    _emit("auditing_extras", 98.5, "Checking orphaned output files...", force=True)
    orphans = _audit_orphans(output_files_seen, all_osp_targets)

    # Detect duplicate SliderSet names (BodySlide indexes by name and silently drops dupes).
    by_name_lower: dict[str, list[SliderSetEntry]] = {}
    for entry in all_entries:
        by_name_lower.setdefault(entry.name.lower(), []).append(entry)

    all_names_lower: set[str] = {e.name.lower() for e in all_entries}
    reserved_suggestions: set[str] = set(all_names_lower)

    def _short_mod_tag(mod_name: str) -> str:
        cleaned = re.sub(r"^\s*\[[^\]]+\]\s*", "", mod_name).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if len(cleaned) > 22:
            cleaned = cleaned[:22].rstrip(" -_.")
        return cleaned or mod_name[:22]

    def _unique_suggestion(base_name: str) -> str:
        cand = base_name.strip()
        if cand.lower() not in reserved_suggestions:
            reserved_suggestions.add(cand.lower())
            return cand
        n = 2
        while f"{cand} {n}".lower() in reserved_suggestions:
            n += 1
        out = f"{cand} {n}"
        reserved_suggestions.add(out.lower())
        return out

    duplicate_names: list[dict[str, Any]] = []
    actionable_dup_map: dict[str, list[dict[str, Any]]] = {}
    for name_low, entries in by_name_lower.items():
        if len(entries) < 2:
            continue
        different_targets = len({e.target_key for e in entries}) > 1
        distinct_families = len({e.body_family for e in entries}) == len(entries)
        distinct_mods = len({e.mod_name.lower() for e in entries}) == len(entries)
        distinct_files = len({e.output_file.lower() for e in entries}) == len(entries)

        serialized_dup_entries: list[dict[str, Any]] = []
        for e in sorted(entries, key=lambda x: (-x.mod_priority, x.mod_name.lower(), x.target_key)):
            if distinct_families and e.body_family != "unknown":
                tag = e.body_family.upper()
            elif distinct_mods:
                tag = _short_mod_tag(e.mod_name)
            elif distinct_files:
                tag = e.output_file
            else:
                parent_leaf = e.output_path.rsplit("/", 1)[-1] if e.output_path else e.output_file
                tag = parent_leaf[:22]
            suggestion = _unique_suggestion(f"{e.name} ({tag})")
            active = id(e) in candidate_statuses
            serialized_dup_entries.append(
                {
                    "name": e.name,
                    "mod_name": e.mod_name,
                    "mod_priority": e.mod_priority,
                    "separator": e.separator,
                    "osp_rel_path": e.osp_rel_path,
                    "osp_abs_path": str(e.osp_abs_path),
                    "target_key": e.target_key,
                    "target_base_rel": e.target_base_rel,
                    "body_family": e.body_family,
                    "groups": e.groups,
                    "source_missing": e.source_missing,
                    "status": candidate_statuses.get(id(e), "EXCLUDED"),
                    "excluded": not active,
                    "suggested_new_name": suggestion,
                }
            )

        dup_group = {
            "name_lower": name_low,
            "display_name": entries[0].name,
            "different_targets": different_targets,
            "entries": serialized_dup_entries,
        }
        duplicate_names.append(dup_group)
        if different_targets:
            actionable_dup_map[name_low] = serialized_dup_entries

    duplicate_names.sort(key=lambda d: (0 if d["different_targets"] else 1, d["name_lower"]))

    for item_dict in items:
        dup_list = actionable_dup_map.get(item_dict["name"].lower())
        if dup_list:
            item_dict["duplicate_name_conflict"] = True
            item_dict["duplicate_name_others"] = [
                f"{e['mod_name']} -> {e['target_base_rel']}"
                for e in dup_list
                if e["target_key"] != item_dict["target_key"]
            ]
        else:
            item_dict["duplicate_name_conflict"] = False
            item_dict["duplicate_name_others"] = []

    report = AuditReport(
        mo2_dir=str(instance.mo2_dir),
        profile_name=profile.profile_name,
        output_mods=list(cfg.output_mods),
        postprocess_mods=list(cfg.postprocess_mods),
        include_overwrite=cfg.include_overwrite,
        separators=list(profile.separators),
        separator_filter=cfg.separator_filter,
        separator_mode=cfg.separator_mode,
        scan_duration_ms=0,
        config={
            "include_3ba": cfg.include_3ba,
            "include_cbbe_fallback": cfg.include_cbbe_fallback,
            "include_tng": cfg.include_tng,
            "include_himbo": cfg.include_himbo,
            "include_sos": cfg.include_sos,
            "include_male_vanilla": cfg.include_male_vanilla,
            "include_unknown": cfg.include_unknown,
            "require_morphs": cfg.require_morphs,
            "check_stale": cfg.check_stale,
            "ignore_keywords": list(cfg.ignore_keywords),
        },
        summary={
            "enabled_mods": len(enabled_mods),
            "total_slidersets": len(all_entries),
            "relevant_slidersets": len(relevant_entries),
            "ignored_slidersets": ignored_count,
        },
        items=items,
        collisions=collisions,
        duplicate_names=duplicate_names,
        followers=followers,
        unconverted_armors=unconverted_armors,
        orphans=[], ungrouped=[], warnings=[],
        project_names=all_names_lower,
        inventory={
            "mod_separators": {m.name: m.separator for m in all_vfs_mods},
            "warnings": [w.to_dict() for w in warnings],
            "orphans": orphans,
            "mods": [m.name for m in enabled_mods if m.name not in helper_names],
            "projects": {key: sorted((e.mod_name, e.osp_rel_path, e.name, e.body_family, e.source_files)
                                      for e in entries) for key, entries in grouped_targets.items()},
        },
    )
    report = report_view(report, cfg.separator_mode, cfg.separator_filter, cfg.ignored_targets, cfg.ignored_mods)
    report.scan_duration_ms = int((time.perf_counter() - started) * 1000)
    _emit("done", 100.0, f"Scan complete in {report.scan_duration_ms} ms", force=True)
    return report


def group_warnings(warnings):
    files = {}
    for w in warnings:
        key = (w["mod_name"].casefold(), w["rel_path"].replace("\\", "/").casefold())
        if key not in files:
            files[key] = {"mod_name": w["mod_name"], "rel_path": w["rel_path"], "messages": []}
        files[key]["messages"].append(w["message"])
    return list(files.values())


def report_view(report: AuditReport, mode: str, selected: str | None,
                ignored_targets, ignored_mods) -> AuditReport:
    """Reapply visibility to a complete inventory without touching the filesystem."""
    matches = _build_separator_matcher(report.separators, selected, mode)
    targets = {t.lower() for t in ignored_targets}
    mods = {m.lower() for m in ignored_mods}

    def scoped(row, key=None):
        return dict(row, in_separator_filter=matches(row["separator"]),
                    user_ignored=key in targets or row["mod_name"].lower() in mods)

    items = []
    by_target = {}
    by_mod = defaultdict(dict)
    ungrouped = []
    for original in report.items:
        key = original["target_key"]
        item = scoped(original, key)
        item["candidates"] = [scoped(c, key) for c in original["candidates"]]
        item["needs_build"] = (item["status"] in ("MISSING_OUTPUT", "MISSING_MORPH", "STALE")
                               and not item["user_ignored"] and not item["duplicate_name_conflict"])
        items.append(item)
        by_target[key] = by_mod[item["mod_name"]][key] = item
        if not item["groups"] and not item["user_ignored"]:
            ungrouped.append({k: item[k] for k in ("name", "mod_name", "separator", "body_family",
                                                   "status", "target_base_rel", "in_separator_filter")})

    collisions = []
    for col in report.collisions:
        item = by_target[col["target_key"]]
        choices = item["candidates"]
        collisions.append(dict(col, candidates=choices, user_ignored=item["user_ignored"],
                               in_separator_filter=any(c["in_separator_filter"] for c in choices)))

    duplicate_names = []
    for group in report.duplicate_names:
        entries = [scoped(e, e["target_key"]) for e in group["entries"]]
        duplicate_names.append(dict(group, entries=entries,
            in_separator_filter=any(e["in_separator_filter"] for e in entries),
            has_visible_entry=any(e["in_separator_filter"] and not e["user_ignored"] and not e["excluded"]
                                  for e in entries)))

    followers = [scoped(f) for f in report.followers]
    for f in followers:
        projects = by_mod[f["mod_name"]].copy()
        for mesh in f["body_meshes"]:
            key = mesh["base_path"].lower()
            if key in by_target:
                projects[key] = by_target[key]
        names = [i["name"] for i in projects.values() if i["needs_build"] and i["in_separator_filter"]]
        f.update(osp_count=len(projects), unbuilt_osps=names, unbuilt_osp_count=len(names))
    unconverted_armors = [scoped(u) for u in report.unconverted_armors]
    visible = {mod for mod, sep in report.inventory["mod_separators"].items()
               if matches(sep) and mod.lower() not in mods}
    orphans = [o for o in report.inventory["orphans"]
               if o["output_mod"] in visible and o["base_path"] not in targets]
    warnings = [w for w in report.inventory["warnings"] if w["mod_name"] in visible]
    warning_files = group_warnings(warnings)
    filtered_items = [i for i in items if i["in_separator_filter"]]
    filtered_collisions = [c for c in collisions if c["in_separator_filter"] and not c["user_ignored"]]
    filtered_duplicates = [d for d in duplicate_names if d["has_visible_entry"]]
    filtered_followers = [f for f in followers if f["in_separator_filter"] and not f["user_ignored"]]
    filtered_unconverted = [u for u in unconverted_armors if u["in_separator_filter"] and not u["user_ignored"]]
    filtered_ungrouped = [g for g in ungrouped if g["in_separator_filter"]]

    status_counts = Counter(i["status"] for i in filtered_items if not i["user_ignored"])
    user_ignored_count = len(filtered_items) - sum(status_counts.values())
    summary = {
        **report.summary,
        "user_ignored": user_ignored_count,
        "unique_targets": len(filtered_items),
        "needs_build": sum(1 for i in filtered_items if i["needs_build"]),
        "missing_output": status_counts["MISSING_OUTPUT"],
        "missing_morph": status_counts["MISSING_MORPH"],
        "shadowed": status_counts["SHADOWED_BY_MOD"],
        "stale": status_counts["STALE"],
        "broken_source": status_counts["BROKEN_SOURCE"],
        "variant_mismatch": status_counts["VARIANT_MISMATCH"],
        "variant_unverified": status_counts["VARIANT_UNVERIFIED"],
        "built_ok": status_counts["BUILT_OK"],
        "collisions": len(filtered_collisions),
        "collisions_actionable": sum(
            1
            for c in filtered_collisions
            if c["status"] != "BUILT_OK" and not c["user_ignored"]
        ),
        "duplicate_names": sum(1 for d in filtered_duplicates if d["different_targets"]),
        "duplicate_names_total": len(filtered_duplicates),
        "followers_total": len(filtered_followers),
        "followers_missing_morph": sum(
            1 for f in filtered_followers if f["status"] != "OK"
        ),
        "unconverted_mods": len(filtered_unconverted),
        "unconverted_meshes": sum(u["mesh_count"] for u in filtered_unconverted),
        "orphans": len(orphans),
        "ungrouped": len(filtered_ungrouped),
        "warnings": len(warnings),
        "warning_files": len(warning_files),
    }

    baseline = report.baseline.copy()
    if "changed" in baseline:
        baseline["changed"] = sum(bool(i.get("changes")) and not i["user_ignored"] for i in filtered_items)
        baseline["followers"] = sum(bool(f.get("changed")) for f in filtered_followers)
    return replace(report, separator_mode=mode, separator_filter=selected, summary=summary,
                   items=items, collisions=collisions, duplicate_names=duplicate_names,
                   followers=followers, unconverted_armors=unconverted_armors, orphans=orphans,
                   warnings=warnings, ungrouped=ungrouped, baseline=baseline)
