"""Local HTTP dashboard server for BodySlide Audit."""

from __future__ import annotations

import json
import threading
import time
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from . import baseline
from .classifier import ScanConfig
from .exporter import DEFAULT_HELPER_MOD_NAME, export_needs_build_mod
from .folder_picker import pick_folder
from .ignores import load_ignores, load_last_mo2_dir, save_last_mo2_dir, update_ignores
from .mo2 import load_profile, parse_mo2_ini
from .paths import get_static_dir
from .renamer import rename_slider_set
from .scanner import AuditReport, group_warnings, report_view, run_audit

_STATIC_DIR = get_static_dir()
_ASSET_TYPES = {".css": "text/css", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
                ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}
_ASSETS = {"/" + p.relative_to(_STATIC_DIR).as_posix(): p for p in _STATIC_DIR.rglob("*")
           if p.is_file() and p.suffix in _ASSET_TYPES}
_ASSETS["/favicon.ico"] = _STATIC_DIR / "app.ico"


def dashboard_payload(report: AuditReport) -> dict:
    """Only send scoped rows, keeping all choices in a visible conflict."""
    payload = report.to_dict()
    collisions = [c for c in report.collisions if c["in_separator_filter"]]
    keys = {c["target_key"] for c in collisions}
    payload.update(
        items=[i for i in report.items if i["in_separator_filter"] or i["target_key"] in keys],
        collisions=collisions,
        followers=[f for f in report.followers if f["in_separator_filter"]],
        unconverted_armors=[a for a in report.unconverted_armors if a["in_separator_filter"]],
        duplicate_names=[g for g in report.duplicate_names if g["in_separator_filter"]],
        warning_files=group_warnings(report.warnings),
    )
    del payload["ungrouped"]  # Derived from the selected collision choices.
    return payload


class AuditServerState:
    def __init__(
        self,
        initial_mo2_dir: str | None = None,
        ignore_store_path: Path | None = None,
        folder_picker: Callable[[str | None], str] = pick_folder,
    ) -> None:
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.scan_id = ""
        self.baseline_dir = ignore_store_path.parent / "baselines" if ignore_store_path else None
        self.initial_mo2_dir = initial_mo2_dir or ""
        self.ignore_store_path = ignore_store_path
        self.folder_picker = folder_picker
        self.last_report: AuditReport | None = None
        self.last_mods_dir: Path | None = None
        self.ignores = {}
        self.scan_jobs: dict[str, dict[str, Any]] = {}


class AuditHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, handler_class, state: AuditServerState) -> None:
        self.state = state
        super().__init__(server_address, handler_class)


class AuditRequestHandler(BaseHTTPRequestHandler):
    server: AuditHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # Keep terminal output quiet.

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/" or path == "/index.html":
            index_file = _STATIC_DIR / "index.html"
            if not index_file.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "index.html missing"})
                return
            data = index_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path in _ASSETS:
            asset = _ASSETS[path]
            if not asset.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset missing"})
                return
            data = asset.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", _ASSET_TYPES[asset.suffix])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/state":
            with self.server.state.lock:
                initial_dir = self.server.state.initial_mo2_dir
                store_path = self.server.state.ignore_store_path
                has_report = self.server.state.last_report is not None
            if not initial_dir:
                initial_dir = load_last_mo2_dir(store_path=store_path)
            self._send_json(
                HTTPStatus.OK,
                {
                    "initial_mo2_dir": initial_dir,
                    "has_report": has_report,
                },
            )
            return
        if path == "/api/scan/status":
            qs = parse_qs(parsed.query)
            job_id = (qs.get("job_id") or [""])[0].strip()
            if not job_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "job_id is required"})
                return
            with self.server.state.lock:
                job = self.server.state.scan_jobs.get(job_id)
                snapshot = dict(job) if job is not None else None
            if snapshot is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown scan job"})
                return
            snapshot["elapsed_ms"] = int((time.perf_counter() - snapshot.pop("started_at")) * 1000)
            self._send_json(HTTPStatus.OK, snapshot)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if self.headers.get_content_type() != "application/json":
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected JSON."})
            return
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Use the local dashboard."})
            return
        try:
            body = self._read_json_body()
            if not isinstance(body, dict):
                raise ValueError("Expected an object.")
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
            return

        if path == "/api/discover":
            self._handle_discover(body)
        elif path == "/api/browse":
            self._handle_browse(body)
        elif path == "/api/scan":
            self._handle_scan_start(body, synchronous=True)
        elif path == "/api/scan/start":
            self._handle_scan_start(body)
        elif path in ("/api/view", "/api/export", "/api/rename-sliderset", "/api/baseline"):
            state = self.server.state
            with state.write_lock:
                with state.lock:
                    valid = state.scan_id == body.get("scan_id") and state.last_report is not None
                if not valid:
                    self._send_json(HTTPStatus.CONFLICT, {"error": "This scan expired. Scan again before writing."})
                    return
                if path == "/api/view":
                    self._handle_view(body)
                elif path == "/api/export":
                    self._handle_export(body)
                elif path == "/api/rename-sliderset":
                    self._handle_rename_sliderset(body)
                else:
                    try:
                        path_saved = baseline.confirm(state.last_report, state.baseline_dir)
                        baseline.compare(state.last_report, state.baseline_dir)
                        self._send_json(HTTPStatus.OK, {"path": str(path_saved)})
                    except (OSError, ValueError) as error:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        elif path == "/api/ignores":
            with self.server.state.write_lock:
                self._handle_ignores(body)
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def _handle_browse(self, body: dict[str, Any]) -> None:
        initial_dir = (body.get("initial_dir") or "").strip() or None
        try:
            selected = self.server.state.folder_picker(initial_dir)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        self._send_json(
            HTTPStatus.OK,
            {
                "path": selected or "",
                "cancelled": not bool(selected),
            },
        )

    def _handle_discover(self, body: dict[str, Any]) -> None:
        mo2_dir = (body.get("mo2_dir") or "").strip()
        if not mo2_dir:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "mo2_dir is required"})
            return
        requested_profile = (body.get("profile_name") or "").strip() or None
        try:
            instance = parse_mo2_ini(mo2_dir)
            profile = load_profile(instance, requested_profile)
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        enabled_names = [m.name for m in profile.mods if m.enabled and not m.unmanaged]
        save_last_mo2_dir(instance.mo2_dir, store_path=self.server.state.ignore_store_path)
        ignores = load_ignores(
            instance.mo2_dir,
            profile.profile_name,
            store_path=self.server.state.ignore_store_path,
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "mo2_dir": str(instance.mo2_dir),
                "mods_dir": str(instance.mods_dir),
                "overwrite_dir": str(instance.overwrite_dir),
                "overwrite_exists": instance.overwrite_dir.is_dir(),
                "profiles": instance.profiles,
                "selected_profile": profile.profile_name,
                "auto_output_mods": profile.auto_output_mods,
                "auto_postprocess_mods": profile.auto_postprocess_mods,
                "enabled_mods": enabled_names,
                "separators": profile.separators,
                "ignores": ignores,
            },
        )

    def _handle_scan_start(self, body: dict[str, Any], synchronous: bool = False) -> None:
        job_id = uuid.uuid4().hex
        state = self.server.state
        with state.write_lock, state.lock:
            state.scan_id = job_id
            state.last_report = None
            state.last_mods_dir = None
        mo2_dir = (body.get("mo2_dir") or "").strip()
        if not mo2_dir:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "mo2_dir is required"})
            return
        profile_name = (body.get("profile_name") or "").strip() or None

        try:
            instance = parse_mo2_ini(mo2_dir)
            profile = load_profile(instance, profile_name)
            output_mods = body.get("output_mods")
            if output_mods is None:
                output_mods = list(profile.auto_output_mods)
            store_path = self.server.state.ignore_store_path
            save_last_mo2_dir(instance.mo2_dir, store_path=store_path)
            if "ignore_keywords" in body and isinstance(body["ignore_keywords"], list):
                ignores = update_ignores(
                    instance.mo2_dir,
                    profile.profile_name,
                    set_keywords=body["ignore_keywords"],
                    store_path=store_path,
                )
            else:
                ignores = load_ignores(
                    instance.mo2_dir,
                    profile.profile_name,
                    store_path=store_path,
                )
            cfg = ScanConfig(
                include_3ba=bool(body.get("include_3ba", True)),
                include_cbbe_fallback=bool(body.get("include_cbbe_fallback", True)),
                include_tng=bool(body.get("include_tng", True)),
                include_himbo=bool(body.get("include_himbo", True)),
                include_sos=bool(body.get("include_sos", False)),
                include_male_vanilla=bool(body.get("include_male_vanilla", True)),
                include_unknown=bool(body.get("include_unknown", True)),
                require_morphs=bool(body.get("require_morphs", True)),
                check_stale=bool(body.get("check_stale", False)),
                ignore_keywords=list(ignores["keywords"]),
                ignored_targets=set(ignores["targets"]),
                ignored_mods=set(ignores["mods"]),
                output_mods=list(output_mods),
                postprocess_mods=list(body.get("postprocess_mods", profile.auto_postprocess_mods)),
                include_overwrite=bool(body.get("include_overwrite", True)),
                separator_filter=(body.get("separator_filter") or "").strip() or None,
                separator_mode=(body.get("separator_mode") or "all").strip(),
            )
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        with state.lock:
            for old_id in list(state.scan_jobs):
                if state.scan_jobs[old_id]["state"] != "running":
                    del state.scan_jobs[old_id]
            self.server.state.scan_jobs[job_id] = {
                "job_id": job_id,
                "state": "running",
                "phase": "starting",
                "percent": 0.0,
                "message": "Starting scan...",
                "current": 0,
                "total": 0,
                "detail": "",
                "started_at": time.perf_counter(),
            }

        def _worker() -> None:
            def _on_progress(info: dict[str, Any]) -> None:
                with self.server.state.lock:
                    job = self.server.state.scan_jobs.get(job_id)
                    if job is not None and job["state"] == "running":
                        job.update(info)

            try:
                report = run_audit(
                    instance,
                    profile_name=profile.profile_name,
                    config=cfg,
                    profile_data=profile,
                    progress_cb=_on_progress,
                )
                baseline.compare(report, state.baseline_dir)
                payload = dashboard_payload(report) if body.get("dashboard") else report.to_dict()
                payload["scan_id"] = job_id
                payload["ignores"] = ignores
                with self.server.state.lock:
                    if state.scan_id != job_id:
                        raise ValueError("Scan superseded by a newer request.")
                    state.last_report = report
                    state.ignores = ignores
                    state.last_mods_dir = instance.mods_dir
                    job = self.server.state.scan_jobs.get(job_id)
                    if job is not None:
                        job.update(
                            {
                                "state": "done",
                                "phase": "done",
                                "percent": 100.0,
                                "message": f"Scan complete in {report.scan_duration_ms} ms",
                                "detail": "",
                                "report": payload,
                            }
                        )
            except Exception as exc:
                with self.server.state.lock:
                    job = self.server.state.scan_jobs.get(job_id)
                    if job is not None:
                        job.update(
                            {
                                "state": "error",
                                "phase": "error",
                                "message": "Scan failed",
                                "error": str(exc),
                            }
                        )

        if synchronous:
            _worker()
            with state.lock:
                job = state.scan_jobs.pop(job_id, {})
            if "report" in job:
                self._send_json(HTTPStatus.OK, job["report"])
            else:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": job.get("error", "Scan expired.")})
            return
        threading.Thread(target=_worker, name=f"audit-scan-{job_id}", daemon=True).start()
        self._send_json(HTTPStatus.OK, {"job_id": job_id})

    def _handle_view(self, body: dict[str, Any]) -> None:
        state = self.server.state
        current = state.last_report
        ignores = state.ignores
        action = body.get("action")
        mode, selected = current.separator_mode, current.separator_filter
        try:
            if action == "separator":
                mode = str(body.get("separator_mode", "all"))
                selected = str(body.get("separator_filter") or "").strip() or None
            elif action in ("ignore_target", "restore_target"):
                key = body.get("value")
                if not any(i["target_key"] == key and (i["in_separator_filter"] or
                           any(c["in_separator_filter"] for c in i["candidates"])) for i in current.items):
                    raise ValueError("Select a target from the current view.")
                stored = load_ignores(current.mo2_dir, current.profile_name, state.ignore_store_path)
                if stored != ignores:
                    raise ValueError("Preferences have changed. Scan again.")
                ignores = update_ignores(
                    current.mo2_dir, current.profile_name, store_path=state.ignore_store_path,
                    add_target=key if action == "ignore_target" else None,
                    remove_target=key if action == "restore_target" else None,
                )
            else:
                raise ValueError("Unknown view action.")
            view = report_view(current, mode, selected, ignores["targets"], ignores["mods"])
            if action == "separator":
                result = dashboard_payload(view)
            else:
                # Only this target and its related groups can have changed.
                result = {
                    "item": next(i for i in view.items if i["target_key"] == key),
                    "duplicate_names": [g for g in view.duplicate_names if g["in_separator_filter"]],
                    "summary": view.summary, "baseline": view.baseline,
                }
        except (ValueError, OSError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        with state.lock:
            state.last_report = view
            state.ignores = ignores
            state.scan_jobs.pop(state.scan_id, None)
            state.scan_id = uuid.uuid4().hex
            result.update(scan_id=state.scan_id, ignores=ignores)
        self._send_json(HTTPStatus.OK, result)

    def _handle_ignores(self, body: dict[str, Any]) -> None:
        mo2_dir = (body.get("mo2_dir") or "").strip()
        profile_name = (body.get("profile_name") or "").strip()
        if not mo2_dir or not profile_name:
            with self.server.state.lock:
                rep = self.server.state.last_report
            if rep is not None:
                mo2_dir = mo2_dir or rep.mo2_dir
                profile_name = profile_name or rep.profile_name
        if not mo2_dir or not profile_name:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "mo2_dir and profile_name are required."})
            return

        action = (body.get("action") or "").strip()
        value = body.get("value")
        store_path = self.server.state.ignore_store_path

        try:
            if action == "ignore_target":
                ignores = update_ignores(mo2_dir, profile_name, add_target=str(value or ""), store_path=store_path)
            elif action == "restore_target":
                ignores = update_ignores(mo2_dir, profile_name, remove_target=str(value or ""), store_path=store_path)
            elif action == "ignore_mod":
                ignores = update_ignores(mo2_dir, profile_name, add_mod=str(value or ""), store_path=store_path)
            elif action == "restore_mod":
                ignores = update_ignores(mo2_dir, profile_name, remove_mod=str(value or ""), store_path=store_path)
            elif action == "set_keywords":
                kws = value if isinstance(value, list) else []
                ignores = update_ignores(mo2_dir, profile_name, set_keywords=kws, store_path=store_path)
            else:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Unknown action: {action}"})
                return
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        # Legacy preference-only clients must rescan before exporting.
        with self.server.state.lock:
            self.server.state.scan_id = ""
            self.server.state.last_report = None
        self._send_json(HTTPStatus.OK, {"ignores": ignores})

    def _handle_rename_sliderset(self, body: dict[str, Any]) -> None:
        with self.server.state.lock:
            report = self.server.state.last_report
            mods_dir = self.server.state.last_mods_dir

        if report is None or mods_dir is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Run a scan before renaming."})
            return

        osp_abs_path = (body.get("osp_abs_path") or "").strip()
        old_name = str(body.get("old_name") or "")
        target_key = (body.get("target_key") or "").strip()
        new_name = str(body.get("new_name") or "")
        update_mod_groups = bool(body.get("update_mod_groups", True))

        if not osp_abs_path or not old_name or not target_key or not new_name:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "osp_abs_path, old_name, target_key, and new_name are required."},
            )
            return

        if not any(
            Path(e["osp_abs_path"]) == Path(osp_abs_path)
            and e["name"] == old_name and e["target_key"] == target_key
            and e["in_separator_filter"] and not e["user_ignored"] and not e["excluded"]
            for group in report.duplicate_names for e in group["entries"]
        ):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Select a duplicate from this scan."})
            return
        existing_names_lower = report.project_names
        try:
            result = rename_slider_set(
                osp_abs_path=osp_abs_path,
                old_name=old_name,
                target_key=target_key,
                new_name=new_name,
                mo2_mods_dir=mods_dir,
                existing_names_lower=existing_names_lower,
                update_mod_groups=update_mod_groups,
            )
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        with self.server.state.lock:
            self.server.state.last_report = None
        self._send_json(HTTPStatus.OK, result.to_dict())

    def _handle_export(self, body: dict[str, Any]) -> None:
        with self.server.state.lock:
            report = self.server.state.last_report
            mods_dir = self.server.state.last_mods_dir

        if report is None or mods_dir is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Run a scan before exporting."})
            return

        helper_mod_name = (body.get("helper_mod_name") or DEFAULT_HELPER_MOD_NAME).strip()
        selected_targets = body.get("selected_targets")
        collision_overrides = body.get("collision_overrides") or {}

        try:
            result = export_needs_build_mod(
                report=report,
                mo2_mods_dir=mods_dir,
                helper_mod_name=helper_mod_name,
                selected_targets=selected_targets,
                collision_overrides=collision_overrides,
            )
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.OK, result.to_dict())


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    initial_mo2_dir: str | None = None,
    fallback_ports: int = 10,
    ignore_store_path: Path | None = None,
    folder_picker: Callable[[str | None], str] = pick_folder,
) -> AuditHTTPServer:
    """Create a ThreadingHTTPServer, auto-incrementing port if busy (unless port=0)."""
    state = AuditServerState(
        initial_mo2_dir=initial_mo2_dir,
        ignore_store_path=ignore_store_path,
        folder_picker=folder_picker,
    )
    if port == 0:
        return AuditHTTPServer((host, 0), AuditRequestHandler, state)
    last_err: OSError | None = None
    for offset in range(fallback_ports + 1):
        try:
            return AuditHTTPServer((host, port + offset), AuditRequestHandler, state)
        except OSError as exc:
            last_err = exc
    raise last_err or OSError(f"Could not bind to {host}:{port}")


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    initial_mo2_dir: str | None = None,
) -> None:
    server = create_server(host=host, port=port, initial_mo2_dir=initial_mo2_dir)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"BodySlide Audit dashboard running at {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()
