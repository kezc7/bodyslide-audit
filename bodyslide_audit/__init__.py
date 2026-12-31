"""MO2 + OBody (3BA / TNG) BodySlide audit and helper-mod export tool."""

__version__ = "0.2.0"

from .classifier import ScanConfig, classify_slider_set, rank_slider_set
from .exporter import ExportResult, export_needs_build_mod, export_report_json
from .mo2 import MO2Instance, ModEntry, ProfileData, detect_output_mods, load_profile, parse_mo2_ini
from .scanner import AuditReport, run_audit

__all__ = [
    "__version__",
    "AuditReport",
    "ExportResult",
    "MO2Instance",
    "ModEntry",
    "ProfileData",
    "ScanConfig",
    "classify_slider_set",
    "detect_output_mods",
    "export_needs_build_mod",
    "export_report_json",
    "load_profile",
    "parse_mo2_ini",
    "rank_slider_set",
    "run_audit",
]
