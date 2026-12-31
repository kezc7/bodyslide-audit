"""Command-line interface for BodySlide Audit (MO2 + OBody + 3BA + TNG)."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from . import baseline
from .classifier import ScanConfig
from .exporter import DEFAULT_HELPER_MOD_NAME, export_needs_build_mod, export_report_json
from .mo2 import load_profile, parse_mo2_ini
from .scanner import run_audit
from .server import run_server


def _print_summary(report) -> None:
    s = report.summary
    print(f"Profile: {report.profile_name} ({report.scan_duration_ms} ms)")
    print(f"Output mods: {', '.join(report.output_mods) or '(none)'}" + (" + Overwrite" if report.include_overwrite else ""))
    if report.postprocess_mods:
        print(f"Post-process mods (ignored for shadowing): {', '.join(report.postprocess_mods)}")
    if report.separator_filter and report.separator_mode != "all":
        print(f"Separator filter: {report.separator_mode} -> {report.separator_filter}")
    print("-" * 60)
    print(f"Enabled mods scanned : {s['enabled_mods']}")
    print(f"Total SliderSets     : {s['total_slidersets']} ({s['relevant_slidersets']} relevant, {s['ignored_slidersets']} ignored)")
    print(f"Unique targets shown : {s['unique_targets']}")
    print(f"  MISSING_OUTPUT     : {s['missing_output']}")
    print(f"  MISSING_MORPH (.tri): {s['missing_morph']}")
    print(f"  SHADOWED_BY_MOD    : {s['shadowed']}")
    print(f"  STALE              : {s['stale']}")
    print(f"  BROKEN_SOURCE      : {s.get('broken_source', 0)}")
    print(f"  BUILT_OK           : {s['built_ok']}")
    print(f"Collisions           : {s['collisions']}")
    print(f"Duplicate names (dif): {s.get('duplicate_names', 0)} ({s.get('duplicate_names_total', 0)} total)")
    print(f"Follower rows to check: {s['followers_missing_morph']} / {s['followers_total']}")
    print(f"Unconverted mods     : {s['unconverted_mods']} ({s['unconverted_meshes']} meshes)")
    print(f"Orphaned output files: {s['orphans']}")
    print(f"Ungrouped SliderSets : {s['ungrouped']}")
    print(f"XML / parse warnings : {s['warning_files']} files, {s['warnings']} messages")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bodyslide-audit",
        description="Audit MO2 BodySlide outputs for OBody (Zeroed Sliders + .tri) with 3BA & TNG.",
    )
    sub = parser.add_subparsers(dest="command")

    serve_p = sub.add_parser("serve", help="Launch the local web dashboard (default).")
    serve_p.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1).")
    serve_p.add_argument("--port", type=int, default=8765, help="Port (default: 8765).")
    serve_p.add_argument("--no-browser", action="store_true", help="Do not auto-open the browser.")
    serve_p.add_argument("--mo2-dir", help="Optional MO2 folder to pre-fill and discover.")

    scan_p = sub.add_parser("scan", help="Run a CLI scan and optionally export the helper mod.")
    scan_p.add_argument("--mo2-dir", required=True, help="Path to MO2 instance folder.")
    scan_p.add_argument("--profile", help="MO2 profile name (defaults to selected_profile).")
    scan_p.add_argument("--output-mod", action="append", dest="output_mods", help="Output mod name (repeatable; auto-detected if omitted).")
    scan_p.add_argument("--no-overwrite", action="store_true", help="Do not treat MO2 Overwrite as an output folder.")
    scan_p.add_argument("--from-separator", help="Filter results to mods at/below this MO2 separator.")
    scan_p.add_argument("--exact-separator", help="Filter results to mods directly under this MO2 separator.")
    scan_p.add_argument("--no-morphs", action="store_true", help="Do not require .tri morphs (disables OBody check).")
    scan_p.add_argument("--check-stale", action="store_true", help="Flag outputs whose source .osp/ShapeData mtime is newer (off by default).")
    scan_p.add_argument("--ignore-stale", action="store_true", help="No-op (stale checking is off by default).")
    scan_p.add_argument("--ignore-keyword", action="append", dest="ignore_keywords", default=[], help="Ignore SliderSets matching this keyword (repeatable).")
    scan_p.add_argument("--no-cbbe-fallback", action="store_true", help="Ignore plain CBBE SliderSets.")
    scan_p.add_argument("--no-himbo", action="store_true", help="Ignore HIMBO SliderSets.")
    scan_p.add_argument("--include-sos", action="store_true", help="Include SOS SliderSets.")
    scan_p.add_argument("--no-unknown", action="store_true", help="Ignore unclassified body SliderSets.")
    scan_p.add_argument("--save-baseline", action="store_true", help="Confirm this scan as the profile baseline.")
    scan_p.add_argument("--changes-only", action="store_true", help="Limit helper export to changed build targets.")
    scan_p.add_argument("--export", action="store_true", help="Export [AUTO] Needs Build helper mod.")
    scan_p.add_argument("--helper-mod", default=DEFAULT_HELPER_MOD_NAME, help="Name of exported MO2 helper mod.")
    scan_p.add_argument("--json", dest="json_out", help="Write full audit report JSON to this path.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list:
        args_list = ["serve"]
    args = parser.parse_args(args_list)

    if args.command == "serve":
        run_server(
            host=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            initial_mo2_dir=args.mo2_dir,
        )
        return 0

    if args.command == "scan":
        instance = parse_mo2_ini(args.mo2_dir)
        profile = load_profile(instance, args.profile)
        output_mods = args.output_mods if args.output_mods else list(profile.auto_output_mods)

        sep_filter = None
        sep_mode = "all"
        if args.from_separator:
            sep_filter = args.from_separator
            sep_mode = "from_separator_down"
        elif args.exact_separator:
            sep_filter = args.exact_separator
            sep_mode = "exact"

        cfg = ScanConfig(
            include_cbbe_fallback=not args.no_cbbe_fallback,
            include_himbo=not args.no_himbo,
            include_sos=args.include_sos,
            include_unknown=not args.no_unknown,
            require_morphs=not args.no_morphs,
            check_stale=bool(args.check_stale and not args.ignore_stale),
            ignore_keywords=list(args.ignore_keywords or []),
            output_mods=output_mods,
            postprocess_mods=list(profile.auto_postprocess_mods),
            include_overwrite=not args.no_overwrite,
            separator_filter=sep_filter,
            separator_mode=sep_mode,
        )
        is_tty = sys.stdout.isatty()
        last_len = [0]

        def _cli_progress(info: dict) -> None:
            if not is_tty:
                return
            pct = int(round(info.get("percent", 0)))
            msg = str(info.get("message", ""))
            detail = str(info.get("detail", ""))
            line = f"[{pct:3d}%] {msg}" + (f" ({detail})" if detail else "")
            line = line[:110]
            pad = max(0, last_len[0] - len(line))
            sys.stdout.write("\r" + line + (" " * pad))
            sys.stdout.flush()
            last_len[0] = len(line)

        report = run_audit(
            instance,
            profile_name=profile.profile_name,
            config=cfg,
            profile_data=profile,
            progress_cb=_cli_progress if is_tty else None,
        )
        if is_tty and last_len[0] > 0:
            sys.stdout.write("\r" + (" " * last_len[0]) + "\r")
            sys.stdout.flush()
        baseline.compare(report)
        _print_summary(report)
        print(f"Variant review       : {report.summary['variant_mismatch']} possible mismatches, {report.summary['variant_unverified']} uncertain")
        if "changed" in report.baseline:
            print(f"Since baseline       : {report.baseline['changed']} targets, {report.baseline['followers']} follower entries")
            for i in report.items:
                if i["in_separator_filter"] and i.get("changes"):
                    print(f"  {i['name']} ({i['status']}) - {', '.join(i['changes'])}")
        elif args.changes_only:
            parser.error(report.baseline.get("warning", "First save a baseline."))
        elif "warning" in report.baseline:
            print(report.baseline["warning"])
        if args.save_baseline:
            print("Saved baseline:", baseline.confirm(report))

        if args.json_out:
            json_path = export_report_json(report, args.json_out)
            print(f"\nSaved JSON report to: {json_path}")

        if args.export:
            selected = [i["target_key"] for i in report.items if i["needs_build"] and i["in_separator_filter"]
                        and (not args.changes_only or i.get("changes"))]
            if not selected:
                print("No eligible builds. Existing helper left unchanged.")
                return 0
            res = export_needs_build_mod(
                report=report,
                mo2_mods_dir=instance.mods_dir,
                helper_mod_name=args.helper_mod,
                selected_targets=selected,
            )
            print(f"\nExported helper mod XML: {res.xml_path}")
            print(f"Total unique SliderSets: {res.total_members}")
            for g_name, count in res.group_counts.items():
                print(f"  {g_name}: {count}")
            print("\nNext steps:")
            for idx, step in enumerate(res.instructions, 1):
                print(f"  {idx}. {step}")
        return 0

    parser.print_help()
    return 1
