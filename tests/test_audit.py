"""Unit and integration tests for bodyslide-audit."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from bodyslide_audit.classifier import ScanConfig
from bodyslide_audit.cli import main as cli_main
from bodyslide_audit.exporter import GROUP_3BA, GROUP_ALL, GROUP_MALE, GROUP_MORPHS, export_needs_build_mod
from bodyslide_audit.ignores import load_ignores, load_last_mo2_dir, save_last_mo2_dir, update_ignores
from bodyslide_audit.mo2 import load_profile, parse_mo2_ini
from bodyslide_audit.renamer import rename_slider_set
from bodyslide_audit.scanner import run_audit
from bodyslide_audit.server import create_server


def _write(path: Path, text: str, encoding: str = "utf-8", mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _write_bin(path: Path, data: bytes = b"nif", mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _build_fixture(root: Path) -> Path:
    """Create a realistic synthetic MO2 instance covering all audit scenarios."""
    mo2_dir = root / "MO2"
    mods = mo2_dir / "mods"
    prof_dir = mo2_dir / "profiles" / "OBody 3BA"
    overwrite = mo2_dir / "overwrite"
    prof_dir.mkdir(parents=True, exist_ok=True)
    overwrite.mkdir(parents=True, exist_ok=True)

    now = time.time()
    old_t = now - 3600
    new_t = now - 10

    _write(
        mo2_dir / "ModOrganizer.ini",
        "[General]\n"
        "selected_profile=@ByteArray(OBody 3BA)\n"
        "[Settings]\n"
        "base_directory=%BASE_DIR%\n"
        "mod_directory=%BASE_DIR%/mods\n"
        "profiles_directory=%BASE_DIR%/profiles\n"
        "overwrite_directory=%BASE_DIR%/overwrite\n",
    )

    # modlist.txt is REVERSED relative to MO2 visual left pane (top line = highest priority).
    modlist_visual_top_to_bottom = [
        "-Base Framework_separator",
        "+Armor Base CBBE",
        "+Armor BHUNP Only",
        "+BodySlide Output",
        "-My Additions_separator",
        "+Armor 3BA Patch",
        "+TNG Male Outfit",
        "+Static Helm Zap Only",
        "+Malformed & CP1252 Mod",
        "+Shadowing Mod",
        "+Stale Armor Mod",
        "+Built OK Outfit",
        "+Follower Missing Tri",
        "+Follower With Tri",
        "+Unconverted Armor Mod",
        "+Covered By Conversion",
        "+Separate 3BA Conversion",
        "-Disabled Old Mod",
    ]
    _write(prof_dir / "modlist.txt", "\n".join(reversed(modlist_visual_top_to_bottom)) + "\n")

    # 1. Armor Base CBBE + Armor 3BA Patch -> collision on armor/fancy/cuirass, 3BA should win & MISSING_OUTPUT.
    _write(
        mods / "Armor Base CBBE" / "CalienteTools/BodySlide/SliderSets/fancy.osp",
        """<?xml version="1.0" encoding="UTF-8"?>
<SliderSetInfo version="1">
  <SliderSet name="Fancy Cuirass CBBE">
    <DataFolder>FancyCBBE</DataFolder>
    <SourceFile>cuirass.nif</SourceFile>
    <OutputPath>meshes\\armor\\fancy</OutputPath>
    <OutputFile GenWeights="true">cuirass</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write(
        mods / "Armor 3BA Patch" / "CalienteTools/BodySlide/SliderSets/fancy_3ba.osp",
        """<?xml version="1.0" encoding="UTF-8"?>
<SliderSetInfo version="1">
  <SliderSet name="Fancy Cuirass 3BA">
    <DataFolder>Fancy3BA</DataFolder>
    <SourceFile>cuirass.nif</SourceFile>
    <OutputPath>Data\\meshes\\armor\\fancy</OutputPath>
    <OutputFile GenWeights="true">cuirass</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write(
        mods / "Armor 3BA Patch" / "CalienteTools/BodySlide/SliderGroups/FancyGroups.xml",
        """<?xml version="1.0" encoding="UTF-8"?>
<SliderGroups>
  <Group name="3BA Armors">
    <Member name="Fancy Cuirass 3BA"/>
  </Group>
</SliderGroups>""",
    )
    # Prebuilt non-output mesh in base mod so has_prebuilt_in_vfs is True.
    _write_bin(mods / "Armor Base CBBE" / "meshes/armor/fancy/cuirass_0.nif", mtime=old_t)
    _write_bin(mods / "Armor Base CBBE" / "meshes/armor/fancy/cuirass_1.nif", mtime=old_t)

    # 2. BHUNP-only outfit -> should be ignored (not in relevant items).
    _write(
        mods / "Armor BHUNP Only" / "CalienteTools/BodySlide/SliderSets/bhunp_only.osp",
        """<SliderSetInfo>
  <SliderSet name="Only BHUNP Dress">
    <DataFolder>OnlyBHUNP</DataFolder>
    <SourceFile>dress.nif</SourceFile>
    <OutputPath>meshes\\armor\\bhunp</OutputPath>
    <OutputFile GenWeights="true">dress</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
    )
    _write_bin(mods / "Armor BHUNP Only" / "meshes/armor/bhunp/dress_0.nif", mtime=old_t)
    _write_bin(mods / "Armor BHUNP Only" / "meshes/armor/bhunp/dress_1.nif", mtime=old_t)

    # 3. TNG Male Outfit -> built NIFs in output, MISSING .tri morph -> MISSING_MORPH.
    _write(
        mods / "TNG Male Outfit" / "CalienteTools/BodySlide/SliderSets/tng_tunic.osp",
        """<SliderSetInfo>
  <SliderSet name="Ranger Tunic TNG">
    <DataFolder>RangerTNG</DataFolder>
    <SourceFile>tunic.nif</SourceFile>
    <OutputPath>meshes\\clothes\\rangertng</OutputPath>
    <OutputFile GenWeights="true">tunic</OutputFile>
    <Slider name="Muscle" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write_bin(mods / "BodySlide Output" / "meshes/clothes/rangertng/tunic_0.nif", mtime=now)
    _write_bin(mods / "BodySlide Output" / "meshes/clothes/rangertng/tunic_1.nif", mtime=now)

    # 4. Static Helm with GenWeights="false" and ZAP-ONLY slider -> BUILT_OK even without .tri!
    _write(
        mods / "Static Helm Zap Only" / "CalienteTools/BodySlide/SliderSets/helm.osp",
        """<SliderSetInfo>
  <SliderSet name="Static Knight Helm 3BA">
    <DataFolder>KnightHelm</DataFolder>
    <SourceFile>helm.nif</SourceFile>
    <OutputPath>meshes\\armor\\knighthelm</OutputPath>
    <OutputFile GenWeights="false">helm</OutputFile>
    <Slider name="HideVisor" zap="true" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write_bin(mods / "BodySlide Output" / "meshes/armor/knighthelm/helm.nif", mtime=now)

    # 5. Malformed XML with unescaped & and cp1252 byte -> should still parse with warning.
    _write(
        mods / "Malformed & CP1252 Mod" / "CalienteTools/BodySlide/SliderSets/bad.osp",
        "<SliderSetInfo>\n"
        '  <SliderSet name="Rock & Roll Jacket 3BA">\n'
        "    <DataFolder>Rock&Roll</DataFolder>\n"
        "    <SourceFile>jacket.nif</SourceFile>\n"
        "    <OutputPath>meshes\\armor\\rock</OutputPath>\n"
        '    <OutputFile GenWeights="true">jacket</OutputFile>\n'
        '    <Slider name="Café" />\n'
        "  </SliderSet>\n"
        "</SliderSetInfo>\n",
        encoding="cp1252",
        mtime=old_t,
    )

    # 6. Shadowed output: built in BodySlide Output, overridden by mod below it.
    _write(
        mods / "Shadowing Mod" / "CalienteTools/BodySlide/SliderSets/cloak.osp",
        """<SliderSetInfo>
  <SliderSet name="Travel Cloak 3BA">
    <DataFolder>Cloak</DataFolder>
    <SourceFile>cloak.nif</SourceFile>
    <OutputPath>meshes\\armor\\cloak</OutputPath>
    <OutputFile GenWeights="true">cloak</OutputFile>
    <Slider name="Weight" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write_bin(mods / "BodySlide Output" / "meshes/armor/cloak/cloak_0.nif", mtime=now)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/cloak/cloak_1.nif", mtime=now)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/cloak/cloak.tri", mtime=now)
    _write_bin(mods / "Shadowing Mod" / "meshes/armor/cloak/cloak_0.nif", mtime=now)

    # 7. Stale armor: ShapeData newer than built output.
    _write(
        mods / "Stale Armor Mod" / "CalienteTools/BodySlide/SliderSets/stale.osp",
        """<SliderSetInfo>
  <SliderSet name="Stale Coat 3BA">
    <DataFolder>StaleCoat</DataFolder>
    <SourceFile>coat.nif</SourceFile>
    <OutputPath>meshes\\armor\\stalecoat</OutputPath>
    <OutputFile GenWeights="true">coat</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write_bin(mods / "Stale Armor Mod" / "CalienteTools/BodySlide/ShapeData/StaleCoat/coat.nif", mtime=new_t)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/stalecoat/coat_0.nif", mtime=old_t)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/stalecoat/coat_1.nif", mtime=old_t)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/stalecoat/coat.tri", mtime=old_t)

    # 8. Built OK outfit with SliderGroup.
    _write(
        mods / "Built OK Outfit" / "CalienteTools/BodySlide/SliderSets/ok.osp",
        """<SliderSetInfo>
  <SliderSet name="Ready Boots 3BA">
    <DataFolder>ReadyBoots</DataFolder>
    <SourceFile>boots.nif</SourceFile>
    <OutputPath>meshes\\armor\\readyboots</OutputPath>
    <OutputFile GenWeights="true">boots</OutputFile>
    <Slider name="Ankles" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )
    _write(
        mods / "Built OK Outfit" / "CalienteTools/BodySlide/SliderGroups/Ready.xml",
        '<SliderGroups><Group name="Ready"><Member name="Ready Boots 3BA"/></Group></SliderGroups>',
    )
    _write_bin(mods / "BodySlide Output" / "meshes/armor/readyboots/boots_0.nif", mtime=now)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/readyboots/boots_1.nif", mtime=now)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/readyboots/boots.tri", mtime=now)

    # 9. Standalone followers (one missing .tri, one with .tri).
    _write_bin(mods / "Follower Missing Tri" / "meshes/actors/character/SeranaCustom/femalebody_0.nif")
    _write_bin(mods / "Follower Missing Tri" / "meshes/actors/character/SeranaCustom/femalebody_1.nif")
    _write_bin(mods / "Follower With Tri" / "meshes/actors/character/LydiaCustom/femalebody_0.nif")
    _write_bin(mods / "Follower With Tri" / "meshes/actors/character/LydiaCustom/femalebody_1.nif")
    _write_bin(mods / "Follower With Tri" / "meshes/actors/character/LydiaCustom/femalebody.tri")

    # 10. Unconverted armor mod vs armor mod covered by separate conversion mod.
    _write_bin(mods / "Unconverted Armor Mod" / "meshes/armor/unconv/plate_0.nif")
    _write_bin(mods / "Unconverted Armor Mod" / "meshes/armor/unconv/plate_1.nif")
    _write_bin(mods / "Unconverted Armor Mod" / "meshes/armor/unconv/plate_gnd.nif")
    _write_bin(mods / "Covered By Conversion" / "meshes/armor/covered/tunic_0.nif")
    _write_bin(mods / "Covered By Conversion" / "meshes/armor/covered/tunic_1.nif")
    _write(
        mods / "Separate 3BA Conversion" / "CalienteTools/BodySlide/SliderSets/cov3ba.osp",
        """<SliderSetInfo>
  <SliderSet name="Covered Tunic 3BA">
    <DataFolder>Covered</DataFolder>
    <SourceFile>tunic.nif</SourceFile>
    <OutputPath>meshes\\armor\\covered</OutputPath>
    <OutputFile GenWeights="true">tunic</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        mtime=old_t,
    )

    # 11. Orphaned file in BodySlide Output (no enabled .osp targets it).
    _write_bin(mods / "BodySlide Output" / "meshes/armor/deletedmod/old_0.nif", mtime=old_t)
    _write_bin(mods / "BodySlide Output" / "meshes/armor/deletedmod/old.tri", mtime=old_t)

    # Matching ShapeData source .nif files for valid synthetic SliderSets above.
    for mod_name, rel_nif in [
        ("Armor Base CBBE", "FancyCBBE/cuirass.nif"),
        ("Armor 3BA Patch", "Fancy3BA/cuirass.nif"),
        ("Armor BHUNP Only", "OnlyBHUNP/dress.nif"),
        ("TNG Male Outfit", "RangerTNG/tunic.nif"),
        ("Static Helm Zap Only", "KnightHelm/helm.nif"),
        ("Malformed & CP1252 Mod", "Rock&Roll/jacket.nif"),
        ("Shadowing Mod", "Cloak/cloak.nif"),
        ("Built OK Outfit", "ReadyBoots/boots.nif"),
        ("Separate 3BA Conversion", "Covered/tunic.nif"),
    ]:
        _write_bin(mods / mod_name / "CalienteTools/BodySlide/ShapeData" / rel_nif, mtime=old_t)

    return mo2_dir


class BodySlideAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.mo2_dir = _build_fixture(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mo2_ini_priority_and_separators(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        self.assertEqual(inst.selected_profile, "OBody 3BA")
        self.assertEqual(inst.profiles, ["OBody 3BA"])
        prof = load_profile(inst)
        self.assertEqual(prof.auto_output_mods, ["BodySlide Output"])
        self.assertEqual(prof.separators, ["Base Framework", "My Additions"])

        by_name = {m.name: m for m in prof.mods}
        self.assertLess(by_name["Armor Base CBBE"].priority, by_name["Armor 3BA Patch"].priority)
        self.assertEqual(by_name["Armor Base CBBE"].separator, "Base Framework")
        self.assertEqual(by_name["Armor 3BA Patch"].separator, "My Additions")
        self.assertFalse(by_name["Disabled Old Mod"].enabled)

        # Helper mod should never be auto-detected as a BodySlide output mod.
        from bodyslide_audit.mo2 import ModEntry, detect_output_mods
        sample_mods = [
            ModEntry("BodySlide Audit - Needs Build", 10, True, False, None, self.root),
            ModEntry("My Custom Needs Build Group", 11, True, False, None, self.root),
            ModEntry("[NoDelete] BodySlide Output", 12, True, False, None, self.root),
        ]
        self.assertEqual(detect_output_mods(sample_mods), ["[NoDelete] BodySlide Output"])

    def test_full_audit_rules(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        cfg = ScanConfig(output_mods=list(prof.auto_output_mods), require_morphs=True, check_stale=True)
        report = run_audit(inst, profile_name=prof.profile_name, config=cfg, profile_data=prof)

        items = {i["target_key"]: i for i in report.items}

        # Collision: 3BA beats CBBE
        fancy = items["meshes/armor/fancy/cuirass"]
        self.assertTrue(fancy["is_collision"])
        self.assertEqual(fancy["name"], "Fancy Cuirass 3BA")
        self.assertEqual(fancy["body_family"], "3ba")
        self.assertEqual(fancy["status"], "MISSING_OUTPUT")
        self.assertTrue(fancy["has_prebuilt_in_vfs"])
        self.assertEqual(fancy["groups"], ["3BA Armors"])

        # BHUNP ignored
        self.assertNotIn("meshes/armor/bhunp/dress", items)
        self.assertGreaterEqual(report.summary["ignored_slidersets"], 1)

        # TNG missing .tri
        tng = items["meshes/clothes/rangertng/tunic"]
        self.assertEqual(tng["body_family"], "tng")
        self.assertEqual(tng["status"], "MISSING_MORPH")
        self.assertEqual(tng["missing_tri"], "meshes/clothes/rangertng/tunic.tri")

        # Static zap-only helm -> BUILT_OK (no false MISSING_MORPH!)
        helm = items["meshes/armor/knighthelm/helm"]
        self.assertFalse(helm["has_morph_sliders"])
        self.assertEqual(helm["status"], "BUILT_OK")

        # Malformed cp1252 & unescaped '&' recovered with warning
        rock = items["meshes/armor/rock/jacket"]
        self.assertEqual(rock["name"], "Rock & Roll Jacket 3BA")
        self.assertGreaterEqual(len(report.warnings), 1)

        # Shadowed output
        cloak = items["meshes/armor/cloak/cloak"]
        self.assertEqual(cloak["status"], "SHADOWED_BY_MOD")
        self.assertEqual(cloak["shadowed_by"], ["Shadowing Mod"])

        # Stale output
        stale = items["meshes/armor/stalecoat/coat"]
        self.assertEqual(stale["status"], "STALE")

        # Built OK
        ok = items["meshes/armor/readyboots/boots"]
        self.assertEqual(ok["status"], "BUILT_OK")

        # Followers audit
        foll = {f["mod_name"]: f for f in report.followers}
        self.assertEqual(foll["Follower Missing Tri"]["status"], "MISSING_OBODY_MORPH")
        self.assertEqual(foll["Follower With Tri"]["status"], "OK")

        # Unconverted armors: Unconverted flagged, Covered NOT flagged, BHUNP flagged with other-body note
        unconv = {u["mod_name"]: u for u in report.unconverted_armors}
        self.assertIn("Unconverted Armor Mod", unconv)
        self.assertNotIn("Covered By Conversion", unconv)
        self.assertIn("Armor BHUNP Only", unconv)
        self.assertTrue(unconv["Armor BHUNP Only"]["has_ignored_body_osp"])

        # Orphans detected
        orphan_paths = {o["rel_path"].lower() for o in report.orphans}
        self.assertIn("meshes/armor/deletedmod/old_0.nif", orphan_paths)
        self.assertIn("meshes/armor/deletedmod/old.tri", orphan_paths)

    def test_separator_filter_preserves_collisions(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        cfg = ScanConfig(
            output_mods=list(prof.auto_output_mods),
            separator_filter="My Additions",
            separator_mode="from_separator_down",
        )
        report = run_audit(inst, profile_name=prof.profile_name, config=cfg, profile_data=prof)
        # Fancy Cuirass 3BA is under My Additions, and its collision with Armor Base CBBE is still detected!
        cols = {c["target_key"]: c for c in report.collisions}
        self.assertIn("meshes/armor/fancy/cuirass", cols)
        self.assertEqual(len(cols["meshes/armor/fancy/cuirass"]["candidates"]), 2)

    def test_export_helper_mod_and_overrides(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        cfg = ScanConfig(output_mods=list(prof.auto_output_mods))
        report = run_audit(inst, profile_name=prof.profile_name, config=cfg, profile_data=prof)

        res = export_needs_build_mod(
            report=report,
            mo2_mods_dir=inst.mods_dir,
            helper_mod_name="Test Helper Mod",
            collision_overrides={"meshes/armor/fancy/cuirass": "Fancy Cuirass CBBE"},
        )
        self.assertTrue(res.xml_path.is_file())
        self.assertTrue(res.meta_ini_path.is_file())

        tree = ET.parse(res.xml_path)
        groups = {
            g.attrib["name"]: [m.attrib["name"] for m in g.findall("Member")]
            for g in tree.getroot().findall("Group")
        }
        self.assertIn("Fancy Cuirass CBBE", groups[GROUP_3BA])
        self.assertIn("Rock & Roll Jacket 3BA", groups[GROUP_3BA])
        self.assertIn("Ranger Tunic TNG", groups[GROUP_MALE])
        self.assertIn("Ranger Tunic TNG", groups[GROUP_MORPHS])
        self.assertNotIn("Ready Boots 3BA", groups[GROUP_ALL])
        self.assertNotIn("Static Knight Helm 3BA", groups[GROUP_ALL])

    def test_cli_scan_and_export(self) -> None:
        json_out = self.root / "report.json"
        rc = cli_main(
            [
                "scan",
                "--mo2-dir",
                str(self.mo2_dir),
                "--from-separator",
                "My Additions",
                "--export",
                "--helper-mod",
                "CLI Helper",
                "--json",
                str(json_out),
            ]
        )
        self.assertEqual(rc, 0)
        self.assertTrue(json_out.is_file())
        data = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(data["profile_name"], "OBody 3BA")
        self.assertTrue(
            (self.mo2_dir / "mods" / "CLI Helper" / "CalienteTools/BodySlide/SliderGroups/_AutoNeedsBuild.xml").is_file()
        )

    def test_http_server_endpoints(self) -> None:
        server = create_server(host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{base}/") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn(b"BodySlide", resp.read())

            with urllib.request.urlopen(f"{base}/favicon.ico") as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 0)

            with urllib.request.urlopen(f"{base}/icon.png") as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 0)

            def post(endpoint: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"{base}{endpoint}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read().decode("utf-8"))

            disc = post("/api/discover", {"mo2_dir": str(self.mo2_dir)})
            self.assertEqual(disc["selected_profile"], "OBody 3BA")
            self.assertIn("BodySlide Output", disc["auto_output_mods"])

            scan = post("/api/scan", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            self.assertGreaterEqual(scan["summary"]["needs_build"], 4)

            exp = post("/api/export", {"helper_mod_name": "Web Helper"})
            self.assertTrue(Path(exp["xml_path"]).is_file())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_genweights_preserves_dot_nif_and_parallaxgen_passthrough(self) -> None:
        now = time.time()
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        prof_path.write_text("+JOJ - ParallaxGen Output\n+DotNif Mod\n" + prof_path.read_text(encoding="utf-8"), encoding="utf-8")

        _write(
            mods / "DotNif Mod" / "CalienteTools/BodySlide/SliderSets/dotnif.osp",
            """<SliderSetInfo>
  <SliderSet name="DotNif Gauntlets 3BA">
    <DataFolder>DotNif</DataFolder>
    <SourceFile>gauntlets.nif</SourceFile>
    <OutputPath>meshes\\armor\\dotnif</OutputPath>
    <OutputFile GenWeights="true">1stPersonGauntlets.nif</OutputFile>
    <Slider name="Wrist" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "BodySlide Output" / "meshes/armor/dotnif/1stPersonGauntlets.nif_0.nif", mtime=now)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/dotnif/1stPersonGauntlets.nif_1.nif", mtime=now)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/dotnif/1stPersonGauntlets.nif.tri", mtime=now)

        # ParallaxGen Output sits below BodySlide Output, overriding a built mesh and adding architecture mesh.
        _write_bin(mods / "JOJ - ParallaxGen Output" / "meshes/armor/readyboots/boots_0.nif", mtime=now)
        _write_bin(mods / "JOJ - ParallaxGen Output" / "meshes/architecture/whiterun/wall.nif", mtime=now)

        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        self.assertIn("JOJ - ParallaxGen Output", prof.auto_postprocess_mods)

        cfg = ScanConfig(
            output_mods=list(prof.auto_output_mods),
            postprocess_mods=list(prof.auto_postprocess_mods),
        )
        report = run_audit(inst, profile_name=prof.profile_name, config=cfg, profile_data=prof)
        items = {i["target_key"]: i for i in report.items}

        # .nif suffix preserved when GenWeights="true"
        dotnif = items["meshes/armor/dotnif/1stpersongauntlets.nif"]
        self.assertEqual(dotnif["status"], "BUILT_OK")

        # ParallaxGen Output does not shadow Ready Boots 3BA and does not create orphan alerts
        self.assertEqual(items["meshes/armor/readyboots/boots"]["status"], "BUILT_OK")
        orphan_paths = {o["rel_path"].lower() for o in report.orphans}
        self.assertNotIn("meshes/architecture/whiterun/wall.nif", orphan_paths)

    def test_progress_callback_and_browse_and_async_scan(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        events: list[dict] = []
        run_audit(
            inst,
            profile_name=prof.profile_name,
            config=ScanConfig(output_mods=list(prof.auto_output_mods)),
            profile_data=prof,
            progress_cb=events.append,
        )
        self.assertGreaterEqual(len(events), 4)
        pcts = [e["percent"] for e in events]
        self.assertEqual(pcts, sorted(pcts))
        self.assertEqual(pcts[-1], 100.0)
        phases = {e["phase"] for e in events}
        self.assertIn("scanning_mods", phases)
        self.assertIn("parsing_osps", phases)
        self.assertIn("analyzing", phases)
        self.assertIn("done", phases)

        # Last MO2 dir persistence
        store_path = self.root / "ignores_meta.json"
        save_last_mo2_dir(self.mo2_dir, store_path=store_path)
        self.assertEqual(load_last_mo2_dir(store_path=store_path), str(self.mo2_dir))

        # Browse (picked + cancelled) and async scan polling
        pick_responses = iter([str(self.mo2_dir), ""])
        server = create_server(
            host="127.0.0.1",
            port=0,
            ignore_store_path=store_path,
            folder_picker=lambda _init: next(pick_responses),
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"

            def post(endpoint: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"{base}{endpoint}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read().decode("utf-8"))

            with urllib.request.urlopen(f"{base}/api/state") as resp:
                st_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(st_data["initial_mo2_dir"], str(self.mo2_dir))

            picked = post("/api/browse", {"initial_dir": ""})
            self.assertFalse(picked["cancelled"])
            self.assertEqual(picked["path"], str(self.mo2_dir))

            cancelled = post("/api/browse", {"initial_dir": str(self.mo2_dir)})
            self.assertTrue(cancelled["cancelled"])
            self.assertEqual(cancelled["path"], "")

            job = post("/api/scan/start", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            job_id = job["job_id"]
            deadline = time.time() + 10
            final_status = None
            while time.time() < deadline:
                with urllib.request.urlopen(f"{base}/api/scan/status?job_id={job_id}") as resp:
                    status_data = json.loads(resp.read().decode("utf-8"))
                if status_data["state"] == "done":
                    final_status = status_data
                    break
                self.assertNotEqual(status_data["state"], "error", status_data.get("error"))
                time.sleep(0.05)

            self.assertIsNotNone(final_status)
            self.assertEqual(final_status["percent"], 100.0)
            self.assertIn("report", final_status)
            self.assertGreaterEqual(final_status["report"]["summary"]["unique_targets"], 1)

            exp = post("/api/export", {"helper_mod_name": "Async Export Helper"})
            self.assertTrue(Path(exp["xml_path"]).is_file())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_duplicate_names_detection_and_safe_renamer(self) -> None:
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        prof_path.write_text(
            "+Kurone Nina\n+Nether Ninara\n+VCE Dup\n" + prof_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        # Cross-mod duplicate name: Nina Outfit 3BA -> 2 different outputs
        _write(
            mods / "Kurone Nina" / "CalienteTools/BodySlide/SliderSets/nina.osp",
            """<SliderSetInfo>
  <SliderSet name="Nina Outfit 3BA">
    <DataFolder>KuroneNina</DataFolder>
    <SourceFile>nina.nif</SourceFile>
    <OutputPath>meshes\\Nina Outfit Meshes</OutputPath>
    <OutputFile GenWeights="true">deze-tg-1</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "Kurone Nina" / "CalienteTools/BodySlide/ShapeData/KuroneNina/nina.nif")
        _write(
            mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderSets/nws_nina.osp",
            """<SliderSetInfo>
  <SliderSet name="Nina Outfit 3BA">
    <DataFolder>NWSNina</DataFolder>
    <SourceFile>nws.nif</SourceFile>
    <OutputPath>meshes\\actors\\character\\NWS_Nina\\Outfit</OutputPath>
    <OutputFile GenWeights="true">nwsNinaOutfit</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "Nether Ninara" / "CalienteTools/BodySlide/ShapeData/NWSNina/nws.nif")
        _write(
            mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderGroups/Ninara.xml",
            '<SliderGroups><Group name="Ninara 3BA"><Member name="Nina Outfit 3BA"/></Group></SliderGroups>',
        )

        # Same-file case-only duplicate: 0VCE_04f_SimpleOutfit vs 0VCE_04f_Simpleoutfit
        vce_osp = mods / "VCE Dup" / "CalienteTools/BodySlide/SliderSets/vce.osp"
        _write(
            vce_osp,
            """<SliderSetInfo>
  <SliderSet name="0VCE_04f_SimpleOutfit">
    <DataFolder>VCE</DataFolder>
    <SourceFile>vce_f.nif</SourceFile>
    <OutputPath>meshes\\vce\\f</OutputPath>
    <OutputFile GenWeights="true">0VCE_04f_SimpleOutfit</OutputFile>
    <Slider name="Weight" />
  </SliderSet>
  <SliderSet name="0VCE_04f_Simpleoutfit">
    <DataFolder>VCE</DataFolder>
    <SourceFile>vce_m.nif</SourceFile>
    <OutputPath>meshes\\vce\\f</OutputPath>
    <OutputFile GenWeights="true">0VCE_04m_Simpleoutfit</OutputFile>
    <Slider name="Weight" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "VCE Dup" / "CalienteTools/BodySlide/ShapeData/VCE/vce_f.nif")
        _write_bin(mods / "VCE Dup" / "CalienteTools/BodySlide/ShapeData/VCE/vce_m.nif")

        # 1. Scan detects both duplicate-name conflicts with unique suggestions.
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        report = run_audit(inst, profile_name=prof.profile_name, config=ScanConfig(output_mods=list(prof.auto_output_mods)), profile_data=prof)
        dups = {d["name_lower"]: d for d in report.duplicate_names}
        self.assertIn("nina outfit 3ba", dups)
        self.assertTrue(dups["nina outfit 3ba"]["different_targets"])
        self.assertIn("0vce_04f_simpleoutfit", dups)
        self.assertTrue(dups["0vce_04f_simpleoutfit"]["different_targets"])
        self.assertGreaterEqual(report.summary["duplicate_names"], 2)

        items = {i["target_key"]: i for i in report.items}
        self.assertTrue(items["meshes/actors/character/nws_nina/outfit/nwsninaoutfit"]["duplicate_name_conflict"])

        # 2. Surgical same-file rename changes ONLY the targeted block and creates .bak.
        res_vce = rename_slider_set(
            osp_abs_path=vce_osp,
            old_name="0VCE_04f_Simpleoutfit",
            target_key="meshes/vce/f/0vce_04m_simpleoutfit",
            new_name="0VCE_04f_Simpleoutfit (typo dup)",
            mo2_mods_dir=inst.mods_dir,
        )
        self.assertTrue(Path(res_vce.osp_path + ".bak").is_file())
        vce_text = vce_osp.read_text(encoding="utf-8")
        self.assertIn('name="0VCE_04f_SimpleOutfit"', vce_text)
        self.assertIn('name="0VCE_04f_Simpleoutfit (typo dup)"', vce_text)

        # 3. Rejects path outside MO2 mods folder & duplicate name.
        outside = self.root / "outside.osp"
        _write(outside, "<SliderSetInfo></SliderSetInfo>")
        with self.assertRaises(ValueError):
            rename_slider_set(outside, "A", "b", "C", inst.mods_dir)

        # 4. HTTP POST /api/rename-sliderset renames Ninara + updates SliderGroups XML.
        server = create_server(host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"

            def post(endpoint: str, payload: dict) -> tuple[int, dict]:
                req = urllib.request.Request(
                    f"{base}{endpoint}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as err:
                    return err.code, json.loads(err.read().decode("utf-8"))

            code, _ = post("/api/scan", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            self.assertEqual(code, 200)

            nina_osp = mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderSets/nws_nina.osp"
            # Rejects renaming to an already-existing name
            bad_code, _ = post(
                "/api/rename-sliderset",
                {
                    "osp_abs_path": str(nina_osp),
                    "old_name": "Nina Outfit 3BA",
                    "target_key": "meshes/actors/character/nws_nina/outfit/nwsninaoutfit",
                    "new_name": "Ready Boots 3BA",
                },
            )
            self.assertEqual(bad_code, 400)

            ok_code, ok_body = post(
                "/api/rename-sliderset",
                {
                    "osp_abs_path": str(nina_osp),
                    "old_name": "Nina Outfit 3BA",
                    "target_key": "meshes/actors/character/nws_nina/outfit/nwsninaoutfit",
                    "new_name": "NWS Nina Outfit 3BA",
                },
            )
            self.assertEqual(ok_code, 200)
            self.assertEqual(len(ok_body["modified_files"]), 2)  # .osp + SliderGroups .xml
            grp_xml = (mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderGroups/Ninara.xml").read_text(encoding="utf-8")
            self.assertIn('name="NWS Nina Outfit 3BA"', grp_xml)

            # Re-scan confirms zero duplicate-name conflicts remain!
            _, rescan = post("/api/scan", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            self.assertEqual(rescan["summary"]["duplicate_names"], 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_ube_filtering_and_directions(self) -> None:
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        existing = prof_path.read_text(encoding="utf-8")
        prof_path.write_text("+UBE Test Pack\n" + existing, encoding="utf-8")

        _write(
            mods / "UBE Test Pack" / "CalienteTools/BodySlide/SliderSets/ube_pack.osp",
            """<SliderSetInfo>
  <SliderSet name="Armor UBE 2.0">
    <DataFolder>UbeArmor</DataFolder>
    <SourceFile>armor.nif</SourceFile>
    <OutputPath>meshes\\armor\\ube_a</OutputPath>
    <OutputFile GenWeights="true">armor</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
  <SliderSet name="Mystery Outfit">
    <DataFolder>Mystery</DataFolder>
    <SourceFile>UBE_body.nif</SourceFile>
    <OutputPath>meshes\\actors\\character\\UBE\\mystery</OutputPath>
    <OutputFile GenWeights="true">mystery</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
  <SliderSet name="Corset 3BA to UBE">
    <DataFolder>Corset</DataFolder>
    <SourceFile>corset.nif</SourceFile>
    <OutputPath>meshes\\armor\\ube_corset</OutputPath>
    <OutputFile GenWeights="true">corset</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
  <SliderSet name="Jacket UBE to 3BA">
    <DataFolder>Jacket</DataFolder>
    <SourceFile>jacket.nif</SourceFile>
    <OutputPath>meshes\\armor\\ube_to_3ba</OutputPath>
    <OutputFile GenWeights="true">jacket</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        )

        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        report = run_audit(inst, profile_name=prof.profile_name, config=ScanConfig(output_mods=list(prof.auto_output_mods)), profile_data=prof)
        items = {i["target_key"]: i for i in report.items}

        self.assertNotIn("meshes/armor/ube_a/armor", items)
        self.assertNotIn("meshes/actors/character/ube/mystery/mystery", items)
        self.assertNotIn("meshes/armor/ube_corset/corset", items)
        self.assertIn("meshes/armor/ube_to_3ba/jacket", items)
        self.assertEqual(items["meshes/armor/ube_to_3ba/jacket"]["body_family"], "3ba")

    def test_broken_source_detection_and_collision_avoidance(self) -> None:
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        prof_path.write_text("+Broken Source Test\n" + prof_path.read_text(encoding="utf-8"), encoding="utf-8")

        _write(
            mods / "Broken Source Test" / "CalienteTools/BodySlide/SliderSets/broken_cases.osp",
            """<SliderSetInfo>
  <SliderSet name="Blacksted Prototype Gauntlets HIMBO">
    <DataFolder>Blacksted Prototype Gauntlets HIMBO</DataFolder>
    <SourceFile>Blacksted Prototype Gauntlets HIMBO.nif</SourceFile>
    <OutputPath>meshes\\armor\\blacksted\\proto</OutputPath>
    <OutputFile GenWeights="true">BVGauntletsMD</OutputFile>
    <Slider name="Muscle" />
  </SliderSet>
  <SliderSet name="Prototype Blacksted Gauntlets HIMBO">
    <DataFolder>Prototype Blacksted Gauntlets HIMBO</DataFolder>
    <SourceFile>Prototype Blacksted Gauntlets HIMBO.nif</SourceFile>
    <OutputPath>meshes\\armor\\blacksted\\proto</OutputPath>
    <OutputFile GenWeights="true">BVGauntletsMD</OutputFile>
    <Slider name="Muscle" />
  </SliderSet>
  <SliderSet name="Lonely Broken Stockings 3BA">
    <DataFolder>Luna</DataFolder>
    <SourceFile>StockingsTR.nif</SourceFile>
    <OutputPath>meshes\\armor\\luna</OutputPath>
    <OutputFile GenWeights="true">stockingsTR</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
  <SliderSet name="Relative SliderSet Source 3BA">
    <DataFolder>../SliderSets</DataFolder>
    <SourceFile>rel_item.nif</SourceFile>
    <OutputPath>meshes\\armor\\relsrc</OutputPath>
    <OutputFile GenWeights="true">rel_item</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        )
        # Valid ShapeData only for Prototype Blacksted Gauntlets HIMBO; rel_item.nif lives in SliderSets/.
        _write_bin(
            mods
            / "Broken Source Test"
            / "CalienteTools/BodySlide/ShapeData/Prototype Blacksted Gauntlets HIMBO/Prototype Blacksted Gauntlets HIMBO.nif"
        )
        _write_bin(
            mods / "Broken Source Test" / "CalienteTools/BodySlide/SliderSets/rel_item.nif"
        )

        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        report = run_audit(
            inst,
            profile_name=prof.profile_name,
            config=ScanConfig(output_mods=list(prof.auto_output_mods)),
            profile_data=prof,
        )
        items = {i["target_key"]: i for i in report.items}

        # Collision automatically prefers valid-source Prototype Blacksted Gauntlets HIMBO
        proto = items["meshes/armor/blacksted/proto/bvgauntletsmd"]
        self.assertEqual(proto["name"], "Prototype Blacksted Gauntlets HIMBO")
        self.assertEqual(proto["status"], "MISSING_OUTPUT")
        self.assertFalse(proto["source_missing"])
        broken_cand = next(c for c in proto["candidates"] if c["name"] == "Blacksted Prototype Gauntlets HIMBO")
        self.assertTrue(broken_cand["source_missing"])

        # Standalone missing ShapeData -> BROKEN_SOURCE, excluded from needs_build and export
        lonely = items["meshes/armor/luna/stockingstr"]
        self.assertEqual(lonely["status"], "BROKEN_SOURCE")
        self.assertFalse(lonely["needs_build"])
        self.assertEqual(report.summary["broken_source"], 1)

        res = export_needs_build_mod(report, inst.mods_dir, helper_mod_name="Broken Filter Helper")
        all_members = {m.attrib["name"] for m in ET.parse(res.xml_path).getroot().findall(".//Member")}
        self.assertNotIn("Lonely Broken Stockings 3BA", all_members)
        self.assertIn("Prototype Blacksted Gauntlets HIMBO", all_members)

        # ../SliderSets/rel_item.nif resolves cleanly (NOT BROKEN_SOURCE)
        rel_item = items["meshes/armor/relsrc/rel_item"]
        self.assertEqual(rel_item["status"], "MISSING_OUTPUT")
        self.assertFalse(rel_item["source_missing"])

    def test_multi_option_detects_built_variant_and_natural_tiebreak(self) -> None:
        now = time.time()
        old_t = now - 3600
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        prof_path.write_text("+Kev Multi Option\n" + prof_path.read_text(encoding="utf-8"), encoding="utf-8")

        # Built variant: ve1 (older mtime, GenWeights=true). Unbuilt variant: ve2 (newer mtime, GenWeights=false).
        _write(
            mods / "Kev Multi Option" / "CalienteTools/BodySlide/SliderSets/kev_ve1.osp",
            """<SliderSetInfo>
  <SliderSet name="Kev body - ve1">
    <DataFolder>Kev</DataFolder>
    <SourceFile>kev1.nif</SourceFile>
    <OutputPath>meshes\\armor\\kev</OutputPath>
    <OutputFile GenWeights="true">body</OutputFile>
    <Shape target="KevBody_V1" />
    <Slider name="V1_Waist" />
  </SliderSet>
</SliderSetInfo>""",
            mtime=old_t,
        )
        _write(
            mods / "Kev Multi Option" / "CalienteTools/BodySlide/SliderSets/kev_ve2.osp",
            """<SliderSetInfo>
  <SliderSet name="Kev body - ve2">
    <DataFolder>Kev</DataFolder>
    <SourceFile>kev2.nif</SourceFile>
    <OutputPath>meshes\\armor\\kev</OutputPath>
    <OutputFile GenWeights="false">body</OutputFile>
    <Shape target="KevBody_V2" />
    <Slider name="V2_Waist" />
  </SliderSet>
</SliderSetInfo>""",
            mtime=now,
        )
        # Unbuilt multi-option pair: natural tie-break should pick ve1 before ve2.
        _write(
            mods / "Kev Multi Option" / "CalienteTools/BodySlide/SliderSets/kev_unbuilt.osp",
            """<SliderSetInfo>
  <SliderSet name="Kev boots - ve2">
    <DataFolder>Kev</DataFolder>
    <SourceFile>boots2.nif</SourceFile>
    <OutputPath>meshes\\armor\\kevboots</OutputPath>
    <OutputFile GenWeights="true">boots</OutputFile>
    <Slider name="Ankles" />
  </SliderSet>
  <SliderSet name="Kev boots - ve1">
    <DataFolder>Kev</DataFolder>
    <SourceFile>boots1.nif</SourceFile>
    <OutputPath>meshes\\armor\\kevboots</OutputPath>
    <OutputFile GenWeights="true">boots</OutputFile>
    <Slider name="Ankles" />
  </SliderSet>
</SliderSetInfo>""",
            mtime=old_t,
        )

        # Write built output matching ve1 shapes and slider names (ASCII fallback format).
        _write_bin(mods / "Kev Multi Option" / "CalienteTools/BodySlide/ShapeData/Kev/boots1.nif", mtime=old_t)
        _write_bin(mods / "Kev Multi Option" / "CalienteTools/BodySlide/ShapeData/Kev/boots2.nif", mtime=old_t)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/kev/body_0.nif", b"FAKE_NIF KevBody_V1", mtime=now)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/kev/body_1.nif", b"FAKE_NIF KevBody_V1", mtime=now)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/kev/body.tri", b"FAKE_TRI KevBody_V1 V1_Waist", mtime=now)

        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        report = run_audit(inst, profile_name=prof.profile_name, config=ScanConfig(output_mods=list(prof.auto_output_mods)), profile_data=prof)
        items = {i["target_key"]: i for i in report.items}
        cols = {c["target_key"]: c for c in report.collisions}

        kev = items["meshes/armor/kev/body"]
        self.assertEqual(kev["name"], "Kev body - ve1")
        self.assertEqual(kev["status"], "BUILT_OK")
        self.assertFalse(kev["needs_build"])
        self.assertTrue(kev["is_same_mod"])
        self.assertEqual(kev["detected_built_name"], "Kev body - ve1")
        ve1_cand = next(c for c in cols["meshes/armor/kev/body"]["candidates"] if c["name"] == "Kev body - ve1")
        self.assertTrue(ve1_cand["is_built_match"])

        boots = items["meshes/armor/kevboots/boots"]
        self.assertEqual(boots["name"], "Kev boots - ve1")
        self.assertEqual(boots["status"], "MISSING_OUTPUT")

        # Built same-mod collision should not count as actionable collision.
        self.assertLess(report.summary["collisions_actionable"], report.summary["collisions"])

    def test_check_stale_false_and_ignore_keywords_and_store(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)

        # check_stale=False (default) turns Stale Coat 3BA into BUILT_OK.
        cfg_no_stale = ScanConfig(output_mods=list(prof.auto_output_mods))
        report = run_audit(inst, profile_name=prof.profile_name, config=cfg_no_stale, profile_data=prof)
        items = {i["target_key"]: i for i in report.items}
        self.assertEqual(items["meshes/armor/stalecoat/coat"]["status"], "BUILT_OK")

        # ignore_keywords hides matching SliderSets.
        cfg_kw = ScanConfig(output_mods=list(prof.auto_output_mods), ignore_keywords=["Rock & Roll"])
        report_kw = run_audit(inst, profile_name=prof.profile_name, config=cfg_kw, profile_data=prof)
        self.assertNotIn("meshes/armor/rock/jacket", {i["target_key"] for i in report_kw.items})

        # Persistent ignore store + /api/ignores + export exclusion.
        store_path = self.root / "ignores.json"
        update_ignores(self.mo2_dir, prof.profile_name, add_target="meshes/armor/fancy/cuirass", store_path=store_path)
        loaded = load_ignores(self.mo2_dir, prof.profile_name, store_path=store_path)
        self.assertIn("meshes/armor/fancy/cuirass", loaded["targets"])

        server = create_server(host="127.0.0.1", port=0, ignore_store_path=store_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"

            def post(endpoint: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"{base}{endpoint}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read().decode("utf-8"))

            scan = post("/api/scan", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            fancy = next(i for i in scan["items"] if i["target_key"] == "meshes/armor/fancy/cuirass")
            self.assertTrue(fancy["user_ignored"])
            self.assertFalse(fancy["needs_build"])
            self.assertEqual(scan["summary"]["user_ignored"], 1)

            exp = post("/api/export", {"helper_mod_name": "Ignore Export Helper"})
            tree = ET.parse(exp["xml_path"])
            all_members = {m.attrib["name"] for m in tree.getroot().findall(".//Member")}
            self.assertNotIn("Fancy Cuirass 3BA", all_members)

            restored = post(
                "/api/ignores",
                {"action": "restore_target", "value": "meshes/armor/fancy/cuirass"},
            )
            self.assertNotIn("meshes/armor/fancy/cuirass", restored["ignores"]["targets"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_genweights_preserves_dot_nif_and_parallaxgen_passthrough(self) -> None:
        now = time.time()
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        prof_path.write_text("+JOJ - ParallaxGen Output\n+DotNif Mod\n" + prof_path.read_text(encoding="utf-8"), encoding="utf-8")

        _write(
            mods / "DotNif Mod" / "CalienteTools/BodySlide/SliderSets/dotnif.osp",
            """<SliderSetInfo>
  <SliderSet name="DotNif Gauntlets 3BA">
    <DataFolder>DotNif</DataFolder>
    <SourceFile>gauntlets.nif</SourceFile>
    <OutputPath>meshes\\armor\\dotnif</OutputPath>
    <OutputFile GenWeights="true">1stPersonGauntlets.nif</OutputFile>
    <Slider name="Wrist" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "BodySlide Output" / "meshes/armor/dotnif/1stPersonGauntlets.nif_0.nif", mtime=now)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/dotnif/1stPersonGauntlets.nif_1.nif", mtime=now)
        _write_bin(mods / "BodySlide Output" / "meshes/armor/dotnif/1stPersonGauntlets.nif.tri", mtime=now)

        # ParallaxGen Output sits below BodySlide Output, overriding a built mesh and adding architecture mesh.
        _write_bin(mods / "JOJ - ParallaxGen Output" / "meshes/armor/readyboots/boots_0.nif", mtime=now)
        _write_bin(mods / "JOJ - ParallaxGen Output" / "meshes/architecture/whiterun/wall.nif", mtime=now)

        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        self.assertIn("JOJ - ParallaxGen Output", prof.auto_postprocess_mods)

        cfg = ScanConfig(
            output_mods=list(prof.auto_output_mods),
            postprocess_mods=list(prof.auto_postprocess_mods),
        )
        report = run_audit(inst, profile_name=prof.profile_name, config=cfg, profile_data=prof)
        items = {i["target_key"]: i for i in report.items}

        # .nif suffix preserved when GenWeights="true"
        dotnif = items["meshes/armor/dotnif/1stpersongauntlets.nif"]
        self.assertEqual(dotnif["status"], "BUILT_OK")

        # ParallaxGen Output does not shadow Ready Boots 3BA and does not create orphan alerts
        self.assertEqual(items["meshes/armor/readyboots/boots"]["status"], "BUILT_OK")
        orphan_paths = {o["rel_path"].lower() for o in report.orphans}
        self.assertNotIn("meshes/architecture/whiterun/wall.nif", orphan_paths)

    def test_progress_callback_and_browse_and_async_scan(self) -> None:
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        events: list[dict] = []
        run_audit(
            inst,
            profile_name=prof.profile_name,
            config=ScanConfig(output_mods=list(prof.auto_output_mods)),
            profile_data=prof,
            progress_cb=events.append,
        )
        self.assertGreaterEqual(len(events), 4)
        pcts = [e["percent"] for e in events]
        self.assertEqual(pcts, sorted(pcts))
        self.assertEqual(pcts[-1], 100.0)
        phases = {e["phase"] for e in events}
        self.assertIn("scanning_mods", phases)
        self.assertIn("parsing_osps", phases)
        self.assertIn("analyzing", phases)
        self.assertIn("done", phases)

        # Last MO2 dir persistence
        store_path = self.root / "ignores_meta.json"
        save_last_mo2_dir(self.mo2_dir, store_path=store_path)
        self.assertEqual(load_last_mo2_dir(store_path=store_path), str(self.mo2_dir))

        # Browse (picked + cancelled) and async scan polling
        pick_responses = iter([str(self.mo2_dir), ""])
        server = create_server(
            host="127.0.0.1",
            port=0,
            ignore_store_path=store_path,
            folder_picker=lambda _init: next(pick_responses),
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"

            def post(endpoint: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"{base}{endpoint}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read().decode("utf-8"))

            with urllib.request.urlopen(f"{base}/api/state") as resp:
                st_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(st_data["initial_mo2_dir"], str(self.mo2_dir))

            picked = post("/api/browse", {"initial_dir": ""})
            self.assertFalse(picked["cancelled"])
            self.assertEqual(picked["path"], str(self.mo2_dir))

            cancelled = post("/api/browse", {"initial_dir": str(self.mo2_dir)})
            self.assertTrue(cancelled["cancelled"])
            self.assertEqual(cancelled["path"], "")

            job = post("/api/scan/start", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            job_id = job["job_id"]
            deadline = time.time() + 10
            final_status = None
            while time.time() < deadline:
                with urllib.request.urlopen(f"{base}/api/scan/status?job_id={job_id}") as resp:
                    status_data = json.loads(resp.read().decode("utf-8"))
                if status_data["state"] == "done":
                    final_status = status_data
                    break
                self.assertNotEqual(status_data["state"], "error", status_data.get("error"))
                time.sleep(0.05)

            self.assertIsNotNone(final_status)
            self.assertEqual(final_status["percent"], 100.0)
            self.assertIn("report", final_status)
            self.assertGreaterEqual(final_status["report"]["summary"]["unique_targets"], 1)

            exp = post("/api/export", {"helper_mod_name": "Async Export Helper"})
            self.assertTrue(Path(exp["xml_path"]).is_file())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_duplicate_names_detection_and_safe_renamer(self) -> None:
        mods = self.mo2_dir / "mods"
        prof_path = self.mo2_dir / "profiles" / "OBody 3BA" / "modlist.txt"
        prof_path.write_text(
            "+Kurone Nina\n+Nether Ninara\n+VCE Dup\n" + prof_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        # Cross-mod duplicate name: Nina Outfit 3BA -> 2 different outputs
        _write(
            mods / "Kurone Nina" / "CalienteTools/BodySlide/SliderSets/nina.osp",
            """<SliderSetInfo>
  <SliderSet name="Nina Outfit 3BA">
    <DataFolder>KuroneNina</DataFolder>
    <SourceFile>nina.nif</SourceFile>
    <OutputPath>meshes\\Nina Outfit Meshes</OutputPath>
    <OutputFile GenWeights="true">deze-tg-1</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "Kurone Nina" / "CalienteTools/BodySlide/ShapeData/KuroneNina/nina.nif")
        _write(
            mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderSets/nws_nina.osp",
            """<SliderSetInfo>
  <SliderSet name="Nina Outfit 3BA">
    <DataFolder>NWSNina</DataFolder>
    <SourceFile>nws.nif</SourceFile>
    <OutputPath>meshes\\actors\\character\\NWS_Nina\\Outfit</OutputPath>
    <OutputFile GenWeights="true">nwsNinaOutfit</OutputFile>
    <Slider name="Breasts" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "Nether Ninara" / "CalienteTools/BodySlide/ShapeData/NWSNina/nws.nif")
        _write(
            mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderGroups/Ninara.xml",
            '<SliderGroups><Group name="Ninara 3BA"><Member name="Nina Outfit 3BA"/></Group></SliderGroups>',
        )

        # Same-file case-only duplicate: 0VCE_04f_SimpleOutfit vs 0VCE_04f_Simpleoutfit
        vce_osp = mods / "VCE Dup" / "CalienteTools/BodySlide/SliderSets/vce.osp"
        _write(
            vce_osp,
            """<SliderSetInfo>
  <SliderSet name="0VCE_04f_SimpleOutfit">
    <DataFolder>VCE</DataFolder>
    <SourceFile>vce_f.nif</SourceFile>
    <OutputPath>meshes\\vce\\f</OutputPath>
    <OutputFile GenWeights="true">0VCE_04f_SimpleOutfit</OutputFile>
    <Slider name="Weight" />
  </SliderSet>
  <SliderSet name="0VCE_04f_Simpleoutfit">
    <DataFolder>VCE</DataFolder>
    <SourceFile>vce_m.nif</SourceFile>
    <OutputPath>meshes\\vce\\f</OutputPath>
    <OutputFile GenWeights="true">0VCE_04m_Simpleoutfit</OutputFile>
    <Slider name="Weight" />
  </SliderSet>
</SliderSetInfo>""",
        )
        _write_bin(mods / "VCE Dup" / "CalienteTools/BodySlide/ShapeData/VCE/vce_f.nif")
        _write_bin(mods / "VCE Dup" / "CalienteTools/BodySlide/ShapeData/VCE/vce_m.nif")

        # 1. Scan detects both duplicate-name conflicts with unique suggestions.
        inst = parse_mo2_ini(self.mo2_dir)
        prof = load_profile(inst)
        report = run_audit(inst, profile_name=prof.profile_name, config=ScanConfig(output_mods=list(prof.auto_output_mods)), profile_data=prof)
        dups = {d["name_lower"]: d for d in report.duplicate_names}
        self.assertIn("nina outfit 3ba", dups)
        self.assertTrue(dups["nina outfit 3ba"]["different_targets"])
        self.assertIn("0vce_04f_simpleoutfit", dups)
        self.assertTrue(dups["0vce_04f_simpleoutfit"]["different_targets"])
        self.assertGreaterEqual(report.summary["duplicate_names"], 2)

        items = {i["target_key"]: i for i in report.items}
        self.assertTrue(items["meshes/actors/character/nws_nina/outfit/nwsninaoutfit"]["duplicate_name_conflict"])

        # 2. Surgical same-file rename changes ONLY the targeted block and creates .bak.
        res_vce = rename_slider_set(
            osp_abs_path=vce_osp,
            old_name="0VCE_04f_Simpleoutfit",
            target_key="meshes/vce/f/0vce_04m_simpleoutfit",
            new_name="0VCE_04f_Simpleoutfit (typo dup)",
            mo2_mods_dir=inst.mods_dir,
        )
        self.assertTrue(Path(res_vce.osp_path + ".bak").is_file())
        vce_text = vce_osp.read_text(encoding="utf-8")
        self.assertIn('name="0VCE_04f_SimpleOutfit"', vce_text)
        self.assertIn('name="0VCE_04f_Simpleoutfit (typo dup)"', vce_text)

        # 3. Rejects path outside MO2 mods folder & duplicate name.
        outside = self.root / "outside.osp"
        _write(outside, "<SliderSetInfo></SliderSetInfo>")
        with self.assertRaises(ValueError):
            rename_slider_set(outside, "A", "b", "C", inst.mods_dir)

        # 4. HTTP POST /api/rename-sliderset renames Ninara + updates SliderGroups XML.
        server = create_server(host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"

            def post(endpoint: str, payload: dict) -> tuple[int, dict]:
                req = urllib.request.Request(
                    f"{base}{endpoint}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as err:
                    return err.code, json.loads(err.read().decode("utf-8"))

            code, _ = post("/api/scan", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            self.assertEqual(code, 200)

            nina_osp = mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderSets/nws_nina.osp"
            # Rejects renaming to an already-existing name
            bad_code, _ = post(
                "/api/rename-sliderset",
                {
                    "osp_abs_path": str(nina_osp),
                    "old_name": "Nina Outfit 3BA",
                    "target_key": "meshes/actors/character/nws_nina/outfit/nwsninaoutfit",
                    "new_name": "Ready Boots 3BA",
                },
            )
            self.assertEqual(bad_code, 400)

            ok_code, ok_body = post(
                "/api/rename-sliderset",
                {
                    "osp_abs_path": str(nina_osp),
                    "old_name": "Nina Outfit 3BA",
                    "target_key": "meshes/actors/character/nws_nina/outfit/nwsninaoutfit",
                    "new_name": "NWS Nina Outfit 3BA",
                },
            )
            self.assertEqual(ok_code, 200)
            self.assertEqual(len(ok_body["modified_files"]), 2)  # .osp + SliderGroups .xml
            grp_xml = (mods / "Nether Ninara" / "CalienteTools/BodySlide/SliderGroups/Ninara.xml").read_text(encoding="utf-8")
            self.assertIn('name="NWS Nina Outfit 3BA"', grp_xml)

            # Re-scan confirms zero duplicate-name conflicts remain!
            _, rescan = post("/api/scan", {"mo2_dir": str(self.mo2_dir), "output_mods": ["BodySlide Output"]})
            self.assertEqual(rescan["summary"]["duplicate_names"], 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
