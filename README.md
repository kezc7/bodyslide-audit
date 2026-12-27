![BodySlide Audit](nexus_banner_1300x372.png)

# BodySlide Audit (MO2 + OBody + 3BA / TNG)

Zero-dependency Python 3.10+ CLI and local web dashboard that audits a Mod Organizer 2 (MO2) Skyrim SE/AE modlist to find exactly what still needs to be built in BodySlide for **OBody (Zeroed Sliders + `.tri` morphs)**, **CBBE 3BA**, and **TNG** (plus optional HIMBO).

It never modifies your modpack's existing `BodySlide Output` folder or `modlist.txt`. Instead, it exports a separate small MO2 helper mod (`BodySlide Audit - Needs Build`) containing `_AutoNeedsBuild.xml` SliderGroups.

## What It Checks

- **Missing Output (`MISSING_OUTPUT`)**: Active 3BA/TNG/HIMBO/CBBE SliderSets whose `_0.nif` / `_1.nif` (or `.nif` when `GenWeights="false"`) do not exist in your BodySlide output mod(s).
- **Missing OBody Morphs (`MISSING_MORPH`)**: Built `.nif`s exist in output, the SliderSet has non-zap morph sliders, but the sibling `.tri` file is missing (so OBody can't morph them). Zap-only/static SliderSets are ignored so you don't get false positives.
- **Shadowed Outputs (`SHADOWED_BY_MOD`)**: Built files exist in your output mod, but an enabled non-output mod placed *below* it in MO2 wins VFS and hides the BodySlide output. Shader post-processors like **ParallaxGen / PGPatcher Output** are auto-detected and ignored for shadowing and orphan checks.
- **Broken `.osp` (`BROKEN_SOURCE`)**: Detects SliderSets whose `ShapeData` (or relative `../SliderSets/...`) source `.nif` is missing, automatically prefers valid-source alternatives in collisions, and excludes broken entries from `_AutoNeedsBuild.xml` exports.
- **Duplicate SliderSet Names (In-App Safe Renamer)**: Flags duplicate SliderSet names across your entire modlist (where BodySlide silently drops one!), suggests unique replacements, and lets you safely rename them in-app with automatic `.bak` backups and sibling `SliderGroups/*.xml` updates.
- **Stale Builds (`STALE`)**: Source `.osp` or `ShapeData` mesh/osd is newer than the built output.
- **Collisions**: Multiple relevant SliderSets targeting the exact same output mesh path (e.g., plain CBBE vs 3BA conversion). Automatically recommends the winner (3BA > CBBE, TNG > HIMBO, then higher MO2 priority) and lets you override it with radio buttons before exporting.
- **Standalone Followers (OBody)**: Flags enabled follower mods with custom body meshes (`femalebody_0/1.nif`, `malebody_0/1.nif`, hands, feet) that are missing sibling `.tri` files, and lists any unbuilt outfit SliderSets belonging to that follower.
- **Missing Conversions**: Flags armor/clothing mods shipping `_0.nif`/`_1.nif` meshes with no matching active 3BA/TNG `.osp` (noting if they already ship `.tri` or only have an ignored body like BHUNP/TBD).
- **Orphaned Output Files**: Read-only report of `.nif`/`.tri` files sitting in your output mod(s) that match no enabled `.osp`.
- Filters out BHUNP/UNP/TBD/COCO/**UBE** (including `3BA to UBE` and `meshes/.../UBE/...` paths; keeps `UBE to 3BA`) and ranks **3BA > CBBE fallback** and **TNG > HIMBO > vanilla male**, flagging duplicate-output **collisions**.
- **Built-Variant Detection**: When a mod ships multiple options targeting the same output mesh (e.g. `Kev body - ve1` and `Kev body - ve2`), fingerprints the built `.nif` header string table and BodySlide `.tri` shape/morph names to detect which variant is actually built on disk instead of flagging the unbuilt alternate. Falls back to natural ascending name order (`ve1` before `ve2`).
- **Persistent Ignore List & Keywords**: Dismiss specific targets or add extra ignore keywords per MO2 profile (saved in `bodyslide_audit_ignores.json`), and toggle stale-timestamp checking off if needed.
- **Ungrouped SliderSets & XML Parse Warnings**: Tolerates `cp1252`, illegal control chars, and unescaped `&` in `.osp`/`.xml` files.

## Quick Start (Standalone `.exe` or Web Dashboard)

Download **`BodySlideAudit.exe`** from **GitHub Releases** (no Python install needed — keeps `bodyslide_audit_ignores.json` right beside the `.exe`), or run from source:

```powershell
python run_bodyslide_audit.py
```

To rebuild the standalone `.exe` (requires PyInstaller):
```powershell
python build_exe.py
```

Optional flags:
```powershell
BodySlideAudit.exe serve --port 8765 --mo2-dir "D:\Modlists\MySkyrimPack\MO2"
```

1. Click **Browse...** to pick your MO2 instance folder (it remembers your last folder automatically).
2. Pick your profile, verify the auto-detected **Output Mods**, and optionally filter to **From separator downward** (e.g., your added followers/armours separator).
3. Click **Scan Modlist** and watch the live progress bar (phase, mod count, elapsed time).
4. Review **Needs Build**, resolve any **Collisions**, check **Followers (OBody)** and **Missing Conversions**.
5. Click **Export `[AUTO] Needs Build` XML**.

## Quick Start (CLI)

```powershell
python run_bodyslide_audit.py scan --mo2-dir "D:\Modlists\MyPack\MO2" --from-separator "My Additions" --export
```

Other useful flags:
- `--profile "Default"`
- `--output-mod "BodySlide Output"` (repeatable)
- `--no-overwrite`
- `--exact-separator "Added Armors"`
- `--no-himbo` / `--include-sos` / `--no-cbbe-fallback` / `--no-unknown` / `--no-morphs`
- `--ignore-stale` (ignore newer `.osp`/ShapeData timestamps)
- `--ignore-keyword "ube"` (repeatable extra keyword filter)
- `--helper-mod "BodySlide Audit - Needs Build"`
- `--json report.json`

## BodySlide + OBody Workflow After Exporting

1. Press **F5** in MO2 and enable **`BodySlide Audit - Needs Build`**.
2. Launch **BodySlide** from MO2.
3. Select Preset: **`Zeroed Sliders`** and **tick `Build Morphs`**.
4. Filter Group to **`[AUTO] Needs Build - 3BA`** → click **Batch Build**.
5. Filter Group to **`[AUTO] Needs Build - TNG & Male`** → click **Batch Build**.
6. If **`[AUTO] Needs Build - Unclassified`** is non-empty, inspect and build those too.
7. Re-run BodySlide Audit to confirm everything turns `BUILT_OK`.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
