# BodySlide Audit 0.2.0

## What changed since 0.1.0

Save a baseline before adding followers or armour to a modlist. After installation, rediscover the profile and scan it again. **Review changes** shows new projects, changed sources and different winning files. Expand **Profile changes** to see which followers changed. **Select changed builds only** replaces the current selection with eligible builds that changed since the baseline.

You can still scan without a baseline. If you already added your mods, try **Exact separator only** to focus on your additions. Check the export total before building. Narrowing a search leaves previous selections in place.

## DovahDesign 1.0.0

- Find profile and separator choices beside **Scan Modlist**. **Scan options** collapses after a successful scan. Open it again to review output mods, body families and checks.
- Use the summary buttons or **Audit results** to choose a list. **File details** expands the full output diagnostics for a project.
- The new application icon, local fonts and About dialog ship with the dashboard. Look under About for version details, support and font licences.
- Hidden browser tabs pause scan progress requests. The local scan continues and the dashboard catches up on return.

## Faster dashboard controls

- **Ignore** and **Restore** update the current scan immediately. Ignoring a project removes it from the selection. Restoring it leaves it unchecked.
- Switch separators to filter the last scan. The selection resets to eligible builds in that scope and collision choices reset. Use **Scan Modlist** after changing files or MO2 priorities.
- Large lists show 100 entries per page. Badges count all matches. **Select page** and **Select all matching** both add to the existing selection. Check the export bar for selections on other pages or hidden by filters.
- XML warnings now show one row per affected file with all its messages. The badge counts files and the heading also gives the message count.
- A dismissed or out-of-scope entry can still explain a conflict. These entries appear as read-only context. Find dismissed targets under **Ignored by user** on the first tab.

## Comparing scans

The baseline covers all scanned targets even if you use a separator. Changes to body filters, keywords, output folders or other scan rules may require restoring those options to make a fair comparison. Save an updated baseline only when you're satisfied with the current state.

Command-line users can save a baseline with `--save-baseline` and later export just the changed builds with `--changes-only --export`.

## Fixes for existing users

- Project, conflict and follower badges track their filtered lists. Shadowed outputs, orphaned files, broken sources, XML warnings and ungrouped projects have separate counts.
- The variant reader now reads BodySlide binary TRI records. Different and uncertain variants are flagged for review.
- The follower view follows attached BODYTRI references, including shared files, and shows the winning provider.
- Complete output files hidden by another mod stay out of automatic builds. Review the winning files in **Shadowed & Orphans**.
- The scanner ignores its own helper groups during classification. Referenced OSD timestamps count when stale checking is enabled.
- Any enabled mod can be selected as an output. An invalid separator stops the scan.
- Expired scans cannot export or rename. Conflicting project names, unavailable sources and unrelated helper destinations are blocked.
- Rename still edits installed source files. The dashboard asks first, checks the proposed files, creates fresh backups and attempts rollback if a write fails. A game or mod manager update may replace edited files.

## Installing or upgrading

Close the previous server, extract the ZIP to a writable tools folder outside MO2 and run BodySlideAudit.exe directly. Keep the old release until you've tested this one. To carry over your preferences, copy your existing bodyslide_audit_ignores.json beside the new executable. Keep the bodyslide_baselines folder too if you have one. The release includes no user settings or baselines.

A recognised 0.1.0 helper can be refreshed. If you have customised its metadata or XML, export to a fresh folder name and enable only the intended helper. An empty selection leaves the old helper untouched. Always check which groups are active before using Batch Build.

## Limits

The audit examines loose files. It cannot inspect BSA contents, confirm which preset you used or verify morphs in game. Variant matches are estimates. The baseline uses source paths and timestamps and may miss replacements that preserve timestamps. Unmatched files are for review only. Keep the dashboard local and close its console when finished.
