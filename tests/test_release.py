"""Release regression cases. All writes stay in disposable instances."""

import json
import os
from pathlib import Path
from struct import pack
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from bodyslide_audit import baseline, export_needs_build_mod, parse_mo2_ini, run_audit, ScanConfig
from bodyslide_audit.exporter import DEFAULT_HELPER_MOD_NAME
from bodyslide_audit.morphs import bodytri_links, read_tri_strings
from bodyslide_audit.renamer import rename_slider_set
from bodyslide_audit.server import create_server
from test_audit import _write, _write_bin, _build_fixture


def nif(link="actors/character/character assets/femalebody.tri", attached=True):
    def string(value):
        return pack("<I", len(value)) + value.encode()
    header = b"Gamebryo File Format, Version 20.2.0.7\n" + pack("<IBIII", 0x14020007, 1, 12, 2, 100)
    types = b"\0\0\0" + pack("<H", 2) + string("BSTriShape") + string("NiStringExtraData")
    shape = pack("<III", 0, int(attached), 1)
    return (header + types + pack("<HHIIII", 0, 1, len(shape), 8, 2, 100)
            + string("BODYTRI") + string(link) + pack("<I", 0) + shape + pack("<II", 0, 1))


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mo = _build_fixture(self.root)
        self.inst = parse_mo2_ini(self.mo)
        self.mods = self.inst.mods_dir
        self.ml = self.mo / "profiles/OBody 3BA/modlist.txt"
        self.base = self.mods / "Armor Base CBBE/CalienteTools/BodySlide"
        self.extra = self.mods / "Armor 3BA Patch/CalienteTools/BodySlide"
        self.osp = self.extra / "SliderSets/fancy_3ba.osp"
        self.group = self.extra / "SliderGroups/FancyGroups.xml"
        self.key = "meshes/armor/fancy/cuirass"
        self.output = self.mods / "BodySlide Output"

    def row(self, report):
        return next(i for i in report.items if i["target_key"] == self.key)

    def test_binary_tri(self):
        def shape(name, morph, n, stride):
            return (bytes([len(name)]) + name + pack("<HB", 1, len(morph)) + morph
                    + pack("<fH", 1, n) + bytes(stride * n))
        tri = (b"PIRT\x02\x00" + shape(b"Body", b"Waist", 40000, 8)
               + shape(b"Coat", b"Chest", 1, 8) + b"\x01\x00" + shape(b"Body", b"UV", 2, 6))
        file = _write_bin(self.root / "file.tri", tri)
        self.assertEqual(read_tri_strings(file), {"body", "waist", "coat", "chest", "uv"})
        file.write_bytes(tri[:-1])
        self.assertEqual(read_tri_strings(file), set())

    def test_shared_tri_and_override(self):
        path = "meshes/actors/character/SeranaCustom/femalebody"
        for suffix in ("_0.nif", "_1.nif"):
            _write_bin(self.mods / "Unconverted Armor Mod" / (path + suffix), nif())
        _write_bin(self.output / "meshes/actors/character/character assets/femalebody.tri")
        rows = {f["mod_name"]: f for f in run_audit(self.inst).followers}
        self.assertNotIn("Follower Missing Tri", rows)
        self.assertEqual(rows["Unconverted Armor Mod"]["status"], "OK")
        self.assertEqual(rows["Unconverted Armor Mod"]["body_meshes"][0]["references"][0]["status"], "SHARED_TRI")
        file = _write_bin(self.mods / "Unconverted Armor Mod" / (path + "_0.nif"), nif(attached=False))
        self.assertEqual(bodytri_links(file), set())
        _write_bin(self.output / (path + ".tri"))
        self.assertIn("NO_BODYTRI", [f["status"] for f in run_audit(self.inst).followers])
        file.write_bytes(nif("absent.tri"))
        self.assertIn("UNRESOLVED_TRI", [f["status"] for f in run_audit(self.inst).followers])

    def test_variant_mismatch_and_unknown(self):
        for osp, name in [(self.osp, "ExtraShape"), (self.base / "SliderSets/fancy.osp", "PackShape")]:
            _write(osp, osp.read_text().replace("<Slider name=", f'<Shape target="{name}"/><Slider name='))
        for ext in ("_0.nif", "_1.nif", ".tri"):
            _write_bin(self.output / (self.key + ext), b"\0PackShape\0")
        row = self.row(run_audit(self.inst))
        self.assertEqual(row["status"], "VARIANT_MISMATCH")
        self.assertEqual(row["detected_built_name"], "Fancy Cuirass CBBE")
        self.assertFalse(row["needs_build"])
        for ext in ("_0.nif", "_1.nif"):
            _write_bin(self.output / (self.key + ext))
        self.assertEqual(self.row(run_audit(self.inst))["status"], "VARIANT_UNVERIFIED")

    def test_override_and_broken(self):
        _write(self.osp, self.osp.read_text().replace("cuirass.nif", "missing.nif"))
        report = run_audit(self.inst)
        self.assertEqual(self.row(report)["body_family"], "cbbe")
        with self.assertRaises(ValueError):
            export_needs_build_mod(report, self.mods, selected_targets=[self.key],
                                   collision_overrides={self.key: "Fancy Cuirass 3BA"})
        self.assertFalse((self.mods / DEFAULT_HELPER_MOD_NAME).exists())

    def test_shadow_and_ambiguous(self):
        _write(self.base / "SliderSets/other.osp", self.osp.read_text().replace("armor", "clothes"))
        report = run_audit(self.inst)
        self.assertTrue(self.row(report)["duplicate_name_conflict"])
        result = export_needs_build_mod(report, self.mods)
        names = {m.get("name") for m in ET.parse(result.xml_path).iter("Member")}
        self.assertNotIn("Fancy Cuirass 3BA", names)
        self.assertNotIn("Travel Cloak 3BA", names)
        for key in [self.key, "meshes/armor/cloak/cloak"]:
            with self.assertRaises(ValueError):
                export_needs_build_mod(report, self.mods, selected_targets=[key])

    def test_helper_destination_and_refresh(self):
        report = run_audit(self.inst)
        for name in ("BodySlide Output", "..", ".", "Armor Base CBBE", "sub/dir"):
            with self.assertRaises(ValueError):
                export_needs_build_mod(report, self.mods, name)
        path = export_needs_build_mod(report, self.mods).xml_path
        original = path.read_bytes()
        with self.assertRaises(ValueError):
            export_needs_build_mod(report, self.mods, selected_targets=[])
        self.assertEqual(original, path.read_bytes())
        export_needs_build_mod(report, self.mods, selected_targets=[self.key])
        self.assertNotEqual(original, path.read_bytes())

    def test_separator(self):
        cfg = ScanConfig(separator_mode="from_separator_down", separator_filter="wrong")
        with self.assertRaises(ValueError):
            run_audit(self.inst, config=cfg)
        cfg.separator_mode = "exact"
        cfg.separator_filter = "Base Framework"
        report = run_audit(self.inst, config=cfg)
        result = export_needs_build_mod(report, self.mods, selected_targets=[self.key],
                                        collision_overrides={self.key: "Fancy Cuirass CBBE"})
        self.assertEqual(result.total_members, 1)
        self.assertIn("Fancy Cuirass CBBE", result.xml_path.read_text())

    def test_osd(self):
        osp = self.mods / "Built OK Outfit/CalienteTools/BodySlide/SliderSets/ok.osp"
        _write(osp, osp.read_text().replace('/>\n  </SliderSet>', r'><Data local="true">x.osd\Ankles</Data></Slider></SliderSet>'), mtime=10)
        osd = _write_bin(osp.parents[1] / "ShapeData/ReadyBoots/x.osd", mtime=2100000000)
        cfg = ScanConfig(output_mods=["BodySlide Output"], check_stale=True)
        def status():
            return next(i["status"] for i in run_audit(self.inst, config=cfg).items if i["name"] == "Ready Boots 3BA")
        self.assertEqual(status(), "STALE")
        osd.rename(osd.with_name("unrelated.osd"))
        self.assertEqual(status(), "BUILT_OK")

    def test_rename_rollback(self):
        orig = self.osp.read_bytes()
        before = self.group.read_bytes()
        def rename(new):
            return rename_slider_set(self.osp, "Fancy Cuirass 3BA", self.key, new, self.mods)
        replace = os.replace
        def fail_second(src, dest):
            if dest == self.group:
                raise OSError("simulated write error")
            return replace(src, dest)
        with patch("bodyslide_audit.storage.os.replace", fail_second), self.assertRaises(OSError):
            rename("New Name")
        self.assertEqual(self.osp.read_bytes(), orig)
        self.assertEqual(self.group.read_bytes(), before)
        self.group.write_bytes(before.replace(b"Armors", b"Armors\xe9"))
        with self.assertRaises(UnicodeEncodeError):
            rename("Greek \u03a9")
        self.assertEqual(self.osp.read_bytes(), orig)
        result = rename("Safe Name")
        self.assertEqual(len(result.backup_files), 2)
        self.assertTrue(all(p.endswith(".1.bak") for p in result.backup_files))

    def test_baseline_and_helper_feedback(self):
        _write(self.extra / "SliderSets/HIMBO.osp", self.osp.read_text().replace("Fancy Cuirass 3BA", "Jacket").replace(">cuirass<", ">jacket<"))
        report = run_audit(self.inst)
        path = baseline.confirm(report, self.root)
        saved = path.read_bytes()
        export_needs_build_mod(report, self.mods)
        _write(self.ml, "+" + DEFAULT_HELPER_MOD_NAME + "\n" + self.ml.read_text())
        after = run_audit(self.inst)
        baseline.compare(after, self.root)
        self.assertEqual(after.baseline["changed"], 0)
        self.assertEqual(next(i["body_family"] for i in after.items if i["name"] == "Jacket"), "himbo")
        _write(self.extra / "SliderSets/new.osp", self.osp.read_text().replace("Fancy Cuirass", "Gloves").replace(">cuirass<", ">gloves<"))
        after = run_audit(self.inst)
        baseline.compare(after, self.root)
        self.assertEqual(after.baseline["changed"], 1)
        self.assertEqual(path.read_bytes(), saved)
        after.profile_name = "Other"
        baseline.compare(after, self.root)
        self.assertFalse(after.baseline["exists"])

    def test_stale_browser_session(self):
        server = create_server(port=0, ignore_store_path=self.root / "prefs.json")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def post(route, **data):
            req = Request(f"http://127.0.0.1:{server.server_port}/api/{route}",
                          json.dumps(data).encode(), {"Content-Type":"application/json"})
            with urlopen(req) as response:
                return json.load(response)
        first = post("scan", mo2_dir=str(self.mo))
        second = _build_fixture(self.root / "second")
        current = post("scan", mo2_dir=str(second))
        for route in ("export", "rename-sliderset", "baseline"):
            with self.assertRaises(HTTPError) as ctx:
                post(route, scan_id=first["scan_id"])
            self.assertEqual(ctx.exception.code, 409)
        self.assertFalse((second / "mods" / DEFAULT_HELPER_MOD_NAME).exists())
        self.assertTrue(Path(post("baseline", scan_id=current["scan_id"])["path"]).exists())
        with self.assertRaises(HTTPError):
            post("scan", mo2_dir=str(self.root / "invalid"))
        with self.assertRaises(HTTPError):
            post("export", scan_id=current["scan_id"])

    def test_diagnostic_counts_follow_scope_and_ignores(self):
        cfg = ScanConfig(output_mods=["BodySlide Output"], ignored_targets={self.key},
                         ignored_mods={"Follower With Tri", "Unconverted Armor Mod"},
                         separator_mode="exact", separator_filter="My Additions")
        report = run_audit(self.inst, config=cfg)
        self.assertEqual(report.summary["collisions"], 0)
        self.assertEqual(report.summary["followers_total"], 1)
        self.assertEqual(report.summary["orphans"], 0)
        self.assertTrue(report.warnings)
        self.assertEqual(report.summary["unconverted_mods"], 0)
        cfg.separator_filter = "Base Framework"
        report = run_audit(self.inst, config=cfg)
        self.assertEqual(report.summary["orphans"], 2)
        self.assertEqual(report.summary["warnings"], 0)

    def test_all_unconverted_meshes_reach_the_dashboard(self):
        folder = self.mods / "Unconverted Armor Mod/meshes/armor/unconv"
        for n in range(101):
            _write_bin(folder / f"extra{n}_1.nif")
        report = run_audit(self.inst)
        mod = next(u for u in report.unconverted_armors if u["mod_name"] == "Unconverted Armor Mod")
        self.assertGreater(mod["mesh_count"], 100)
        self.assertEqual(mod["mesh_count"], len(mod["meshes"]))

    def test_dismissed_duplicate_stays_as_context_only(self):
        duplicate = self.extra / "SliderSets/another.osp"
        _write(duplicate, self.osp.read_text().replace(">cuirass<", ">second<"))
        cfg = ScanConfig(ignored_targets={self.key})
        report = run_audit(self.inst, config=cfg)
        self.assertEqual(report.summary["duplicate_names"], 1)
        self.assertEqual(sum(e["user_ignored"] for e in report.duplicate_names[0]["entries"]), 1)
        cfg.ignored_targets.add("meshes/armor/fancy/second")
        report = run_audit(self.inst, config=cfg)
        self.assertEqual(report.summary["duplicate_names_total"], 0)
        self.assertFalse(report.duplicate_names[0]["has_visible_entry"])

    def test_cache_filters_and_dismissals_do_not_scan_or_bypass_export_checks(self):
        server = create_server(port=0, ignore_store_path=self.root / "prefs.json")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(route, **data):
            req = Request(f"http://127.0.0.1:{server.server_port}/api/{route}",
                          json.dumps(data).encode(), {"Content-Type": "application/json"})
            with urlopen(req, timeout=5) as response:
                return json.load(response)

        original = post("scan", mo2_dir=str(self.mo), dashboard=True)
        with patch("bodyslide_audit.server.run_audit", side_effect=AssertionError("Unexpected rescan")):
            hidden = post("view", scan_id=original["scan_id"], action="ignore_target", value=self.key)
            self.assertTrue(hidden["item"]["user_ignored"])
            self.assertTrue(all(c["user_ignored"] for c in hidden["item"]["candidates"]))
            self.assertEqual(hidden["summary"]["needs_build"], original["summary"]["needs_build"] - 1)
            for token, expected in [(original["scan_id"], 409), (hidden["scan_id"], 400)]:
                with self.assertRaises(HTTPError) as err:
                    post("export", scan_id=token, selected_targets=[self.key])
                self.assertEqual(err.exception.code, expected)
            self.assertFalse((self.mods / DEFAULT_HELPER_MOD_NAME).exists())
            restored = post("view", scan_id=hidden["scan_id"], action="restore_target", value=self.key)
            self.assertEqual(restored["summary"], original["summary"])
            with self.assertRaises(HTTPError):
                post("view", scan_id=restored["scan_id"], action="separator",
                     separator_mode="exact", separator_filter="not real")
            token = restored["scan_id"]
            for mode, label in [("exact", "Base Framework"), ("from_separator_down", "My Additions"),
                                ("exact", "My Additions"), ("all", None)]:
                data = post("view", scan_id=token, action="separator", separator_mode=mode, separator_filter=label)
                token = data["scan_id"]
                cfg = ScanConfig(output_mods=original["output_mods"], separator_mode=mode, separator_filter=label)
                fresh = run_audit(self.inst, config=cfg)
                if label != "Base Framework":
                    baseline.compare(fresh, self.root / "baselines")
                self.assertEqual(data["summary"], fresh.summary)
                self.assertEqual(data["orphans"], fresh.orphans)
                self.assertEqual(data["warnings"], fresh.warnings)
                self.assertEqual(len(data["warning_files"]), fresh.summary["warning_files"])
                self.assertEqual([i for i in data["items"] if i["in_separator_filter"]],
                                 [i for i in fresh.items if i["in_separator_filter"]])
                if label == "Base Framework":
                    self.assertLess(len(data["items"]), len(original["items"]))
                    with self.assertRaises(HTTPError):
                        post("export", scan_id=token, selected_targets=[self.key])
                    saved = post("baseline", scan_id=token)
                    snapshot = json.loads(Path(saved["path"]).read_bytes())
                    self.assertEqual(len(snapshot["targets"]), len(original["items"]))
            self.assertEqual(data["baseline"]["changed"], 0)
            self.assertEqual(data["summary"], original["summary"])
            self.assertEqual(post("export", scan_id=token, selected_targets=[self.key])["total_members"], 1)

    def test_warning_files_by_provider_and_path(self):
        from bodyslide_audit.scanner import group_warnings
        warnings = [{"mod_name":mod, "rel_path":path, "message":msg} for mod,path,msg in [
            ("Armor", "SliderSets/a.osp", "Parse error"),
            ("ARMOR", "slidersets\\A.OSP", "Fallback"),
            ("Other", "SliderSets/a.osp", "Other provider"),
        ]]
        groups = group_warnings(warnings)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["messages"], ["Parse error", "Fallback"])
