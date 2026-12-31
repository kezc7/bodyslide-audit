"""Resilient BodySlide .osp SliderSet and SliderGroups/*.xml parser."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .mo2 import ModEntry

_ILLEGAL_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BARE_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)")

_SLIDERSET_BLOCK_RE = re.compile(
    r"<SliderSet\b([^>]*)>(.*?)</SliderSet>", re.IGNORECASE | re.DOTALL
)
_NAME_ATTR_RE = re.compile(r'\bname\s*=\s*"([^"]*)"', re.IGNORECASE)
_GENWEIGHTS_ATTR_RE = re.compile(r'\bGenWeights\s*=\s*"([^"]*)"', re.IGNORECASE)
_SLIDER_TAG_RE = re.compile(r"<Slider\b([^>]*)/?>", re.IGNORECASE)
_ZAP_ATTR_RE = re.compile(r'\bzap\s*=\s*"([^"]*)"', re.IGNORECASE)


@dataclass(slots=True)
class ParseWarning:
    mod_name: str
    rel_path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "mod_name": self.mod_name,
            "rel_path": self.rel_path,
            "message": self.message,
        }


@dataclass(slots=True)
class SliderSetEntry:
    name: str
    mod_name: str
    mod_priority: int
    separator: str | None
    osp_rel_path: str
    osp_abs_path: Path
    osp_mtime: float
    data_folder: str
    source_file: str
    output_path: str  # normalized lower-agnostic forward-slash path, no leading/trailing /
    output_file: str  # normalized without trailing .nif
    gen_weights: bool
    has_morph_sliders: bool
    slider_count: int
    zap_count: int
    source_abs_path: Path | None = None
    source_mtime: float | None = None
    groups: list[str] = field(default_factory=list)
    body_family: str = "unknown"
    gender: str = "unknown"
    shape_names: tuple[str, ...] = ()
    slider_names: tuple[str, ...] = ()
    osd_files: tuple[str, ...] = ()
    source_files: tuple[tuple[str, float], ...] = ()
    source_missing: bool = False
    source_expected_rel: str = ""

    @property
    def target_base_rel(self) -> str:
        """Relative path without _0/_1 or extension, forward slashes."""
        if self.output_path:
            return f"{self.output_path}/{self.output_file}"
        return self.output_file

    @property
    def target_key(self) -> str:
        """Lowercased collision/lookup key."""
        return self.target_base_rel.lower()

    def expected_output_files(self, require_morphs: bool = True) -> list[str]:
        base = self.target_base_rel
        files: list[str] = []
        if self.gen_weights:
            files.append(f"{base}_0.nif")
            files.append(f"{base}_1.nif")
        else:
            files.append(f"{base}.nif")
        if require_morphs and self.has_morph_sliders:
            files.append(f"{base}.tri")
        return files

    def expected_nif_files(self) -> list[str]:
        base = self.target_base_rel
        if self.gen_weights:
            return [f"{base}_0.nif", f"{base}_1.nif"]
        return [f"{base}.nif"]

    @property
    def expected_tri_file(self) -> str | None:
        if not self.has_morph_sliders:
            return None
        return f"{self.target_base_rel}.tri"


def _decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _sanitize_xml(text: str) -> str:
    text = _ILLEGAL_XML_CHARS_RE.sub("", text)
    text = _BARE_AMP_RE.sub("&amp;", text)
    return text


def load_xml_resilient(path: Path) -> tuple[ET.Element | None, str | None, str]:
    """Parse an XML file tolerating cp1252, illegal control chars, and bare '&'.

    Returns (root_or_none, warning_or_none, decoded_text).
    """
    text = _decode_bytes(path.read_bytes())
    try:
        return ET.fromstring(text), None, text
    except ET.ParseError as first_err:
        sanitized = _sanitize_xml(text)
        try:
            root = ET.fromstring(sanitized)
            return root, f"Auto-repaired malformed XML ({first_err})", text
        except ET.ParseError as second_err:
            return None, f"XML parse error: {second_err}", text


def normalize_output_path(raw: str) -> str:
    norm = raw.strip().replace("\\", "/")
    norm = re.sub(r"/+", "/", norm).strip("/")
    if norm.lower().startswith("data/"):
        norm = norm[5:].strip("/")
    return norm


def normalize_output_file(raw: str, gen_weights: bool = True) -> str:
    norm = raw.strip().replace("\\", "/")
    # BodySlide C++ appends _0.nif/_1.nif/.tri directly when GenWeights="true",
    # so only strip a trailing .nif when GenWeights="false".
    if not gen_weights and norm.lower().endswith(".nif"):
        norm = norm[:-4]
    return norm.strip()


def _parse_bool_gen_weights(value: str | None) -> bool:
    if value is None:
        return True
    low = value.strip().lower()
    if low in ("false", "0", "no"):
        return False
    return True


def _find_child_ci(elem: ET.Element, tag_lower: str) -> ET.Element | None:
    for child in elem:
        if child.tag.lower() == tag_lower:
            return child
    return None


def _get_attr_ci(elem: ET.Element, attr_lower: str, default: str | None = None) -> str | None:
    for k, v in elem.attrib.items():
        if k.lower() == attr_lower:
            return v
    return default


def _extract_tag_text_regex(block: str, tag: str) -> tuple[str, str]:
    match = re.search(
        rf"<{tag}\b([^>]*)>(.*?)</{tag}>", block, re.IGNORECASE | re.DOTALL
    )
    if not match:
        return "", ""
    return match.group(1), match.group(2).strip()


def _osd_paths(child: ET.Element, folder: str) -> tuple[str, ...]:
    folders = {s.get("target"): s.get("DataFolder", folder) for s in child.findall("Shape")}
    paths = set()
    for data in child.iter("Data"):
        target = data.get("target")
        local = data.get("local", "").lower() in ("true", "1")
        base = folder if local else folders.get(target, folder)
        match = re.match(r"(.+?\.osd)(?:/|$)", (data.text or "").strip().replace("\\", "/"), re.I)
        if match:
            paths.add((base + "/" + match[1]).replace("\\", "/").lower().lstrip("/"))
    return tuple(sorted(paths))


def parse_osp_file(
    path: Path, mod: ModEntry, rel_path: str
) -> tuple[list[SliderSetEntry], list[ParseWarning]]:
    """Parse a BodySlide .osp file into SliderSetEntry objects."""
    warnings: list[ParseWarning] = []
    entries: list[SliderSetEntry] = []

    try:
        osp_mtime = path.stat().st_mtime
    except OSError as exc:
        warnings.append(ParseWarning(mod.name, rel_path, f"Cannot stat file: {exc}"))
        return entries, warnings

    try:
        root, warn, raw_text = load_xml_resilient(path)
    except OSError as exc:
        warnings.append(ParseWarning(mod.name, rel_path, f"Cannot read file: {exc}"))
        return entries, warnings

    if warn:
        warnings.append(ParseWarning(mod.name, rel_path, warn))

    if root is not None:
        for child in root.iter():
            if child.tag.lower() != "sliderset":
                continue
            name = (_get_attr_ci(child, "name") or "").strip()
            if not name:
                continue

            df_el = _find_child_ci(child, "datafolder")
            sf_el = _find_child_ci(child, "sourcefile")
            op_el = _find_child_ci(child, "outputpath")
            of_el = _find_child_ci(child, "outputfile")

            data_folder = (df_el.text or "").strip() if df_el is not None else ""
            source_file = (sf_el.text or "").strip() if sf_el is not None else ""
            raw_out_path = (op_el.text or "").strip() if op_el is not None else ""
            raw_out_file = (of_el.text or "").strip() if of_el is not None else ""
            gen_weights = _parse_bool_gen_weights(
                _get_attr_ci(of_el, "genweights") if of_el is not None else None
            )

            output_path = normalize_output_path(raw_out_path)
            output_file = normalize_output_file(raw_out_file, gen_weights=gen_weights)
            if not output_file:
                continue
            # If OutputFile contained a subpath, merge it into output_path.
            if "/" in output_file:
                sub_dir, leaf = output_file.rsplit("/", 1)
                output_path = normalize_output_path(f"{output_path}/{sub_dir}" if output_path else sub_dir)
                output_file = leaf.strip()

            slider_count = 0
            zap_count = 0
            slider_names_list: list[str] = []
            shape_names_list: list[str] = []
            seen_sliders: set[str] = set()
            seen_shapes: set[str] = set()
            for sub in child:
                sub_tag = sub.tag.lower()
                if sub_tag == "slider":
                    slider_count += 1
                    zap_val = (_get_attr_ci(sub, "zap") or "").strip().lower()
                    if zap_val in ("true", "1", "yes"):
                        zap_count += 1
                    else:
                        s_name = (_get_attr_ci(sub, "name") or "").strip()
                        if s_name and s_name.lower() not in seen_sliders:
                            seen_sliders.add(s_name.lower())
                            slider_names_list.append(s_name)
                elif sub_tag == "shape":
                    sh_target = (_get_attr_ci(sub, "target") or "").strip()
                    if sh_target and sh_target.lower() not in seen_shapes:
                        seen_shapes.add(sh_target.lower())
                        shape_names_list.append(sh_target)
                elif sub_tag == "baseshapename":
                    bs_name = (sub.text or "").strip()
                    if bs_name and bs_name.lower() not in seen_shapes:
                        seen_shapes.add(bs_name.lower())
                        shape_names_list.append(bs_name)
            has_morph_sliders = (slider_count - zap_count) > 0

            entries.append(
                SliderSetEntry(
                    name=name,
                    mod_name=mod.name,
                    mod_priority=mod.priority,
                    separator=mod.separator,
                    osp_rel_path=rel_path,
                    osp_abs_path=path,
                    osp_mtime=osp_mtime,
                    osd_files=_osd_paths(child, data_folder),
                    data_folder=data_folder,
                    source_file=source_file,
                    output_path=output_path,
                    output_file=output_file,
                    gen_weights=gen_weights,
                    has_morph_sliders=has_morph_sliders,
                    slider_count=slider_count,
                    zap_count=zap_count,
                    shape_names=tuple(shape_names_list),
                    slider_names=tuple(slider_names_list),
                )
            )
        return entries, warnings

    # Regex fallback when XML cannot be repaired at all.
    warnings.append(ParseWarning(mod.name, rel_path, "Using regex fallback for malformed .osp"))
    for match in _SLIDERSET_BLOCK_RE.finditer(raw_text):
        attrs, body = match.group(1), match.group(2)
        name_m = _NAME_ATTR_RE.search(attrs)
        if not name_m:
            continue
        name = name_m.group(1).strip()
        if not name:
            continue

        _, data_folder = _extract_tag_text_regex(body, "DataFolder")
        _, source_file = _extract_tag_text_regex(body, "SourceFile")
        _, raw_out_path = _extract_tag_text_regex(body, "OutputPath")
        of_attrs, raw_out_file = _extract_tag_text_regex(body, "OutputFile")
        gw_m = _GENWEIGHTS_ATTR_RE.search(of_attrs)
        gen_weights = _parse_bool_gen_weights(gw_m.group(1) if gw_m else None)

        output_path = normalize_output_path(raw_out_path)
        output_file = normalize_output_file(raw_out_file, gen_weights=gen_weights)
        if not output_file:
            continue
        if "/" in output_file:
            sub_dir, leaf = output_file.rsplit("/", 1)
            output_path = normalize_output_path(f"{output_path}/{sub_dir}" if output_path else sub_dir)
            output_file = leaf.strip()

        slider_count = 0
        zap_count = 0
        slider_names_list = []
        shape_names_list = []
        seen_sliders = set()
        seen_shapes = set()
        for sm in _SLIDER_TAG_RE.finditer(body):
            slider_count += 1
            s_attrs = sm.group(1)
            zm = _ZAP_ATTR_RE.search(s_attrs)
            if zm and zm.group(1).strip().lower() in ("true", "1", "yes"):
                zap_count += 1
            else:
                sn_m = _NAME_ATTR_RE.search(s_attrs)
                if sn_m:
                    s_name = sn_m.group(1).strip()
                    if s_name and s_name.lower() not in seen_sliders:
                        seen_sliders.add(s_name.lower())
                        slider_names_list.append(s_name)
        for sh_m in re.finditer(r'<Shape\b[^>]*\btarget\s*=\s*"([^"]*)"', body, re.IGNORECASE):
            sh_target = sh_m.group(1).strip()
            if sh_target and sh_target.lower() not in seen_shapes:
                seen_shapes.add(sh_target.lower())
                shape_names_list.append(sh_target)
        has_morph_sliders = (slider_count - zap_count) > 0

        entries.append(
            SliderSetEntry(
                name=name,
                mod_name=mod.name,
                mod_priority=mod.priority,
                separator=mod.separator,
                osp_rel_path=rel_path,
                osp_abs_path=path,
                osp_mtime=osp_mtime,
                osd_files=tuple(sorted(set(
                    (data_folder + "/" + x).lower().replace("\\", "/").lstrip("/")
                    for x in re.findall(r"<Data\b[^>]*>\s*([^<]+?\.osd)(?:[\\/]|<)", body, re.I)
                ))),
                data_folder=data_folder,
                source_file=source_file,
                output_path=output_path,
                output_file=output_file,
                gen_weights=gen_weights,
                has_morph_sliders=has_morph_sliders,
                slider_count=slider_count,
                zap_count=zap_count,
                shape_names=tuple(shape_names_list),
                slider_names=tuple(slider_names_list),
            )
        )

    return entries, warnings


def parse_slider_group_file(
    path: Path, mod: ModEntry, rel_path: str
) -> tuple[dict[str, set[str]], list[ParseWarning]]:
    """Parse a BodySlide SliderGroups XML file into {member_name: {group_names}}."""
    warnings: list[ParseWarning] = []
    mapping: dict[str, set[str]] = {}

    try:
        root, warn, _ = load_xml_resilient(path)
    except OSError as exc:
        warnings.append(ParseWarning(mod.name, rel_path, f"Cannot read group file: {exc}"))
        return mapping, warnings

    if warn:
        warnings.append(ParseWarning(mod.name, rel_path, warn))
    if root is None:
        return mapping, warnings

    for child in root.iter():
        if child.tag.lower() != "group":
            continue
        group_name = (_get_attr_ci(child, "name") or "").strip()
        if not group_name:
            continue
        for member in child:
            if member.tag.lower() != "member":
                continue
            member_name = (_get_attr_ci(member, "name") or "").strip()
            if member_name:
                mapping.setdefault(member_name, set()).add(group_name)

    return mapping, warnings
