"""Body family classifier and collision ranking for 3BA + TNG + OBody."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .osp import SliderSetEntry


def _tok_re(*patterns: str) -> re.Pattern[str]:
    joined = "|".join(patterns)
    return re.compile(rf"(?:^|[^a-z0-9])(?:{joined})(?:[^a-z0-9]|$)", re.IGNORECASE)


_RE_3BA = _tok_re(r"3ba", r"3bbb", r"3bav\d*", r"cbbe\s*3ba", r"cbbe\s*3bbb", r"cbpc\s*3ba")
_RE_TNG = _tok_re(r"tng", r"the\s+new\s+gentleman", r"new\s+gentleman")
_RE_HIMBO = _tok_re(r"himbo")
_RE_SOS = _tok_re(r"sos", r"schlongs?", r"sam\s*light", r"savrenx\s*sam")
_RE_IGNORED_FEMALE = _tok_re(
    r"ube\d*",
    r"ultimate\s+body\s+enhancer",
    r"cosio(?:hd)?",
    r"unp\s*blessed",
    r"hgec",
    r"dimonized",
    r"bhunp",
    r"uunp",
    r"unp",
    r"unpb",
    r"unpbo",
    r"unpc",
    r"7base",
    r"7b",
    r"tbd",
    r"touched\s+by\s+dibella",
    r"coco",
    r"seraphim",
    r"dreamgirl",
    r"fusion\s+girl",
    r"jane\s+bod",
    r"janebod",
    r"cbbe\s*smp",
    r"atomic\s+beauty",
)
_RE_TO_UBE = re.compile(r"(?:^|[^a-z0-9])(?:to|for)\s+ube\d*(?:[^a-z0-9]|$)", re.IGNORECASE)
_RE_TO_3BA = re.compile(r"(?:^|[^a-z0-9])(?:to|for)\s+3ba\b", re.IGNORECASE)
_RE_NATURAL_SPLIT = re.compile(r"(\d+)")
_RE_CBBE = _tok_re(r"cbbe", r"caliente")
_RE_MALE_HINT = _tok_re(r"vanilla\s+male", r"male\s+body", r"male\s+hands", r"male\s+feet", r"male\s+outfit", r"male")
_RE_FEMALE_HINT = _tok_re(r"female", r"fem", r"woman", r"women", r"girl")

_FAMILY_GENDER = {
    "3ba": "female",
    "cbbe": "female",
    "ignored_female": "female",
    "tng": "male",
    "himbo": "male",
    "sos": "male",
    "male_vanilla": "male",
    "unknown": "unknown",
}


@dataclass(slots=True)
class ScanConfig:
    include_3ba: bool = True
    include_cbbe_fallback: bool = True
    include_tng: bool = True
    include_himbo: bool = True
    include_sos: bool = False
    include_male_vanilla: bool = True
    include_unknown: bool = True
    require_morphs: bool = True
    check_stale: bool = False
    ignore_keywords: list[str] = field(default_factory=list)
    ignored_targets: set[str] = field(default_factory=set)
    ignored_mods: set[str] = field(default_factory=set)
    output_mods: list[str] = field(default_factory=list)
    postprocess_mods: list[str] = field(default_factory=list)
    include_overwrite: bool = True
    separator_filter: str | None = None
    separator_mode: str = "all"  # "all" | "exact" | "from_separator_down"


def _classify_text(text: str) -> str:
    """Classify a single signal string into a body family."""
    if not text:
        return "unknown"
    # Directional conversions: "3BA to UBE" -> ignored_female; "UBE to 3BA" -> 3ba.
    if _RE_TO_UBE.search(text):
        return "ignored_female"
    if _RE_TO_3BA.search(text):
        return "3ba"
    # Check 3BA before generic CBBE or CBBE SMP.
    if _RE_3BA.search(text):
        return "3ba"
    if _RE_TNG.search(text):
        return "tng"
    if _RE_HIMBO.search(text):
        return "himbo"
    if _RE_IGNORED_FEMALE.search(text):
        return "ignored_female"
    if _RE_CBBE.search(text):
        return "cbbe"
    if _RE_SOS.search(text):
        return "sos"
    if _RE_MALE_HINT.search(text) and not _RE_FEMALE_HINT.search(text):
        return "male_vanilla"
    return "unknown"


def classify_slider_set(entry: SliderSetEntry) -> tuple[str, str]:
    """Classify a SliderSet's (body_family, gender).

    Strong signals (SliderSet name, SliderGroups, .osp filename, DataFolder,
    output_path, source_file) are inspected first; the owning mod name is only
    used as a fallback if all strong signals return unknown.
    """
    osp_stem = PurePosixPath(entry.osp_rel_path).stem
    strong_signals = [
        entry.name,
        " | ".join(entry.groups),
        osp_stem,
        entry.data_folder,
        entry.output_path,
        entry.source_file,
    ]
    for signal in strong_signals:
        family = _classify_text(signal)
        if family != "unknown":
            entry.body_family = family
            entry.gender = _FAMILY_GENDER[family]
            return family, entry.gender

    family = _classify_text(entry.mod_name)
    entry.body_family = family
    entry.gender = _FAMILY_GENDER[family]
    return family, entry.gender


def matches_ignore_keywords(entry: SliderSetEntry, keywords: list[str]) -> bool:
    """Return True if any non-empty keyword matches the SliderSet metadata."""
    cleaned = [kw.strip().lower() for kw in keywords if kw and kw.strip()]
    if not cleaned:
        return False
    haystack = " | ".join(
        [
            entry.name,
            " ".join(entry.groups),
            entry.osp_rel_path,
            entry.output_path,
            entry.mod_name,
        ]
    ).lower()
    return any(kw in haystack for kw in cleaned)


def family_score(family: str) -> int:
    """Return numeric priority score for a body family (higher wins)."""
    family_scores = {
        "3ba": 100,
        "tng": 100,
        "himbo": 85,
        "cbbe": 70,
        "sos": 60,
        "male_vanilla": 50,
        "unknown": 20,
        "ignored_female": 0,
    }
    return family_scores.get(family, 10)


def natural_name_key(name: str) -> tuple[tuple[int, int | str], ...]:
    """Natural ascending sort key so 've1' < 've2' < 've10'."""
    parts = _RE_NATURAL_SPLIT.split(name.lower())
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return tuple(key)


def is_family_enabled(family: str, config: ScanConfig) -> bool:
    if family == "3ba":
        return config.include_3ba
    if family == "cbbe":
        return config.include_cbbe_fallback
    if family == "tng":
        return config.include_tng
    if family == "himbo":
        return config.include_himbo
    if family == "sos":
        return config.include_sos
    if family == "male_vanilla":
        return config.include_male_vanilla
    if family == "unknown":
        return config.include_unknown
    return False  # ignored_female or anything else


def rank_slider_set(entry: SliderSetEntry, config: ScanConfig | None = None) -> tuple[int, int, int, str]:
    """Return comparable ranking tuple (higher wins) for collision resolution.

    Note: for ascending natural tie-breaking (so 've1' beats 've2'), callers
    should sort ascending using `family_score`, `-mod_priority`, and
    `natural_name_key(entry.name)`.
    """
    fam_score = family_score(entry.body_family)
    morph_bonus = 1 if entry.has_morph_sliders else 0
    return (fam_score, entry.mod_priority, morph_bonus, entry.name.lower())
