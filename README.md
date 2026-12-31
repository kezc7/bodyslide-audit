![BodySlide Audit for Skyrim SE and AE](nexus_banner_1300x372.png)

# BodySlide Audit

Find missing BodySlide builds and OBody morphs in a Skyrim SE/AE Mod Organizer 2 profile. Save a baseline before adding outfits or followers, then export a BodySlide group for just the changed projects that need building.

**[Download 0.2.0 for Windows x64](https://github.com/kezc7/bodyslide-audit/releases/download/v0.2.0/BodySlideAudit-0.2.0-portable-x64.zip)** · [Release notes](RELEASE-NOTES.md) · [Screenshot gallery](docs/nexus/0.2.0/screenshots/README.md)

Extract the ZIP into a writable tools folder outside MO2 and run `BodySlideAudit.exe` directly. The dashboard opens in your browser. The portable build includes its runtime. Running from source requires Python 3.10+ and uses only the standard library for scanning.

![BodySlide Audit 0.2.0 showing the build queue and profile comparison](docs/nexus/0.2.0/screenshots/01-Build-queue.png)

## 0.2.0

The local dashboard uses [DovahDesign 1.0.0](DOVAHDESIGN.md). Styles, icons and fonts are bundled for offline use. The About dialog provides version information, font licences and a link to GitHub support. The dashboard talks to its local server. Open the support link only when you want to visit GitHub.

After scanning, reopen **Scan options** to check output mods, body families and morph rules. Choose a section under **Audit results** or select a summary count. Expand **File details** to inspect individual paths. Progress checks pause while the browser tab is hidden and resume when it returns. The server continues an active scan.

**Upgrading from 0.1.0** — Close the old server before launching the new executable. Extract to a writable folder. To carry over existing ignores and your last instance, keep the existing `bodyslide_audit_ignores.json` beside the executable. The first baseline is optional. The exporter recognises existing audit helpers by their generated meta.ini notes and group names. If those have been edited, choose a fresh helper name. Enable only the intended helper at a time.

**Scanning** reads the selected profile, projects and loose assets. The dashboard stores local preferences. Export writes a separate helper. **Rename** explicitly edits the installed project and matching sibling groups in place after confirmation. Each affected file gets a fresh backup. Keep backups until you have checked BodySlide. No operation enables mods or edits modlist.txt.

### Reading dashboard counts

Each badge counts the rows or groups in the view it opens. Search and body filters apply to project status tiles and the project list. The other tabs have separate filters. The project tab changes from **Needs Build** to **Projects** when you choose a different status. Choose **Ignored by user** to restore a dismissed target.

Collisions, duplicate names and followers initially show issues to review. Use their dropdowns to see all groups or followers. An ignored or out-of-scope entry can still explain a conflict with an active project. Those entries are labelled and cannot be selected or renamed. Separator filters apply to the mod that owns each XML warning or orphaned file.

Large lists show 100 entries per page. Badges count all matches. **Select page** checks the eligible projects on the current page. **Select all matching** checks eligible projects across every page. Both add to your existing selection. To start over, click **Clear selection**. The export bar separates selections on other pages from those hidden by filters.

**Ignore**, **Restore** and separator changes reuse the last scan in memory. Ignoring a target removes it from the export queue. Restoring a target leaves it unchecked. Switching separators resets the queue to eligible builds for the new scope and clears collision overrides. Search, status, body and page changes preserve selections. Run **Scan Modlist** after changing files or priorities. Rediscover the profile if the enabled mod list or output locations change.

The XML badge counts affected files by provider and path. The heading also counts individual messages. Each file has one row with all of its messages. JSON reports retain individual warnings under `warnings` and count affected files under `summary.warning_files`.

### After adding followers or armour

1. Discover your MO2 instance and verify the active profile and output mods. Use the search box to add any enabled mod with a custom output name.
2. Scan your known-good setup and select **Save baseline**. This records the entire scanned profile, including any existing issues. A separator only narrows the displayed results.
3. After installing mods, rediscover the profile and scan again with the same family, output, morph and stale settings.
4. Use **Review changes** to see new projects, changed sources, different winning providers and status changes. Check changed followers and variant warnings separately. **Select changed builds only** replaces your selection with changed projects that qualify for automatic building.
5. Export, build in BodySlide and rescan. Use **Update baseline** only when satisfied. Scans never update it automatically.

Snapshots live in `bodyslide_baselines/` alongside the program. They compare project identities, winning source paths and timestamps, output providers, variant evidence and follower links. They cannot detect every same-timestamp content replacement, identify the preset used, prove morph compatibility or inspect BSA contents. The report has no save-game dependency. Treat unmatched output files as review suggestions.

## What It Checks

- **Missing Output (`MISSING_OUTPUT`)**: Active 3BA/TNG/HIMBO/CBBE SliderSets whose `_0.nif` / `_1.nif` (or `.nif` when `GenWeights="false"`) do not exist in your BodySlide output mod(s).
- **Missing OBody Morphs (`MISSING_MORPH`)**: Built `.nif`s exist in output, the SliderSet has non-zap morph sliders, but the sibling `.tri` file is missing (so OBody can't morph them). Zap-only/static SliderSets are ignored so you don't get false positives.
- **Shadowed Outputs (`SHADOWED_BY_MOD`)**: Built files exist in your output mod, but an enabled non-output mod placed *below* it in MO2 wins VFS and hides the BodySlide output. Shader post-processors like **ParallaxGen / PGPatcher Output** are auto-detected and ignored for shadowing and orphan checks.
- **Broken `.osp` (`BROKEN_SOURCE`)**: Detects SliderSets whose `ShapeData` (or relative `../SliderSets/...`) source `.nif` is missing, automatically prefers valid-source alternatives in collisions, and excludes broken entries from `_AutoNeedsBuild.xml` exports.
- **Duplicate SliderSet Names (In-App Safe Renamer)**: Flags duplicate SliderSet names across your entire modlist (where BodySlide silently drops one!), suggests unique replacements, and lets you rename them in-app with automatic `.bak` backups and sibling `SliderGroups/*.xml` updates.
- **Stale Builds (`STALE`)**: Source `.osp` or `ShapeData` mesh/osd is newer than the built output.
- **Collisions**: Multiple relevant SliderSets targeting the exact same output mesh path (e.g., plain CBBE vs 3BA conversion). Automatically recommends the winner (3BA > CBBE, TNG > HIMBO, then higher MO2 priority) and lets you override it with radio buttons before exporting.
- **Standalone followers** follow attached BODYTRI links on winning custom body, hands and feet meshes. Shared and dedicated TRI references are distinguished from missing links, unresolved loose files and unreadable meshes.
- **Missing Conversions**: Flags armor/clothing mods shipping `_0.nif`/`_1.nif` meshes with no matching active 3BA/TNG `.osp` (noting if they already ship `.tri` or only have an ignored body like BHUNP/TBD).
- **Orphaned Output Files**: Read-only report of `.nif`/`.tri` files sitting in your output mod(s) that match no enabled `.osp`.
- Filters out BHUNP/UNP/TBD/COCO/**UBE** (including `3BA to UBE` and `meshes/.../UBE/...` paths; keeps `UBE to 3BA`) and ranks **3BA > CBBE fallback** and **TNG > HIMBO > vanilla male**, flagging duplicate-output **collisions**.
- **Variant review** compares NIF and binary TRI names. Possible mismatches and uncertain matches stay out of automatic exports. Review before manually selecting projects. A presence check alone does not verify preset or morph compatibility.
- **Priority conflicts** show per-file winners. Resolve the intended priority separately. Broken, dismissed, ambiguous and shadowed selections are blocked. Empty exports leave any previous helper unchanged.
- **Persistent Ignore List & Keywords**: Dismiss specific targets or add extra ignore keywords per MO2 profile (saved in `bodyslide_audit_ignores.json`), and toggle stale-timestamp checking off if needed.
- **Ungrouped SliderSets & XML Parse Warnings**: Tolerates `cp1252`, illegal control chars, and unescaped `&` in `.osp`/`.xml` files.

## Quick Start (Standalone `.exe` or Web Dashboard)

Run **`BodySlideAudit.exe`** from the extracted release folder (no Python install needed — keeps `bodyslide_audit_ignores.json` right beside the `.exe`), or run from source:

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
5. Check the selected project count and click **Export helper XML**.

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
- `--check-stale` (opt in to timestamp checks for project, source NIF and referenced OSD files)
- `--save-baseline` (confirm the current scan) and `--changes-only --export` (export changed build targets)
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
7. Rescan and review remaining priority and variant warnings. Search filters alone do not clear prior selections.

### Dashboard integrations

Export, rename, baseline and `/api/view` require the latest report's scan_id. Each successful view change returns a new scan_id. Use it for subsequent actions. The dashboard requests a scoped response using `dashboard: true`. The default scan API still returns the complete inventory. A newer scan, failed rescan or successful rename expires the old result. Refresh the dashboard if an old tab reports an expired scan. Keep the server local.

## Running Tests

```powershell
python -m unittest discover -s tests -v
node --test tests/dashboard.test.cjs
```

Node.js is only needed for the dashboard tests.
