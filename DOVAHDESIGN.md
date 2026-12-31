# DovahDesign adoption record — BodySlide Audit

| Field | Value |
|---|---|
| Version | 1.0.0 (v1.0.0) |
| Source commit | `ca2cba0ee4f0fff3ea8f91dbc9f03f04ebb15827` |
| Package SHA-256 | `0028e64f68d7722c53b57f39ed86305e2831d58f69f2c4b95659118b88f4fa80` |
| Product | BodySlide Audit 0.2.0 |
| Adoption | Level 2 · 2026-12-31 |
| Accent | Default `color.accent.primary` (#00D9FF) |

## Unmodified package files

All source paths below are relative to the DovahDesign checkout. The destination is `bodyslide_audit/static/dovah/` followed by the same path. [Asset inventory](docs/design/assets.json) records the exact lengths and hashes. The dashboard test checks each one.

| Source path | SHA-256 |
|---|---|
| `assets/fonts/OFL-JetBrainsMono.txt` | `403581b69dac5cff4079205e01c6b467e56af449ecbd7247693ddb1baafa005b` |
| `assets/fonts/OFL-Oxanium.txt` | `062fa183baec494d989d5d848f78a5466a537033c40f1b7651c19ca5d140ab7c` |
| `assets/fonts/OFL-Rajdhani.txt` | `078e327eb00525214cdce9780cfdf156141f137f1a095bec9798f470703d7d2d` |
| `assets/fonts/jetbrains-mono-latin-wght-normal.woff2` | `18be452724bfdc236c074ca94a249a7f41a86752c7d04ab258ce9ed5651f6a7e` |
| `assets/fonts/oxanium-latin-wght-normal.woff2` | `3aa555c528430aab19bb2693dc206bab557767d3082dba66400784c9cc90cfbb` |
| `assets/fonts/rajdhani-latin-500-normal.woff2` | `23afdb9b5b89b878fab04d80cc30bf41bb4f3f7e8be88e5f16a7cc7671cdb2dc` |
| `assets/fonts/rajdhani-latin-600-normal.woff2` | `433a7007e4747a02a790167a6efa2625855f013970ba49b9b739a5d3db8b2601` |
| `assets/fonts/rajdhani-latin-700-normal.woff2` | `5b7e4a6f97163c2636724d4de90304fc895653dcfe64c67a7a22f26331ca5c5f` |
| `implementations/css/dovah-fonts.css` | `349814421a888740b00abee59a293359011ab9380dcaf84a84d93fc612989713` |
| `implementations/css/dovah-tokens.css` | `1616ccdc5d94f1e9acf6fa7be6e1d00398f84ff15fa355b6934e4accd2acb0cd` |
| `implementations/css/dovah.css` | `0846caaa75e060261bcd1df4fcbc96af0f646da36068ca1dcbbb8d89a1db9da4` |

## Product decisions and deviations

- The owner requested application of DovahDesign to BodySlide Audit. The identity manifest has no dedicated entry. The existing name follows the non-Dovah wordmark rule with the A DOVAH APPLICATION endorsement. Default cyan and the original slider and check glyph are proposals for this product, pending owner review.
- The icon masters in `bodyslide_audit/static/audit.svg` and `audit-small.svg` implement the geometric family tile in the visual identity specification. Edge rendered the PNGs at 16, 20, 24, 32, 40, 48, 64, 128 and 256 px for the Windows icon. The small master covers sizes through 40 px. [Banner source](docs/design/banner.html) uses the same tile and local typography.
- The browser and local server remain standalone. No installer, tray or native window chrome is added. The application keeps standard browser focus, disclosure, checkbox and dialog semantics. File diagnostics use disclosure and the results navigation moves above the table on narrower screens.
- The system browser owns its visibility. There is no native window host to report minimise state. See [lifecycle verification](docs/testing.md). The proof is limited to the web lifecycle.
- The MIT notice applies to the project code. Fonts retain their respective OFL notices. No independent licence or redistribution grant for the DovahDesign assets is asserted here.

## Evidence

The [0.2.0 gallery](docs/nexus/0.2.0/screenshots/README.md) shows the packaged dashboard with the MO2 instance path masked. Earlier comparison captures remain local. Edge ran the packaged executables with the same disposable MO2 fixture using device scales 1 and 1.5. See the [compliance review](docs/design-compliance.md). No independent certification is claimed.
