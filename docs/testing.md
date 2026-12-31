# RC5 dashboard checks

## PERF-001

The dashboard has no recurring idle poll. A scan runs on the server. The browser suspends its progress loop when visibility is unknown or hidden, aborts an outstanding check or delay and requests status on return. Listeners are scoped to one attempt. Browser-owned pages have no native window handshake.

Measurements from headless Edge in two fresh contexts using the same fixture and the RC4 and RC5 Windows executables. The browser performance counters measure renderer task time and used JS heap. Active covers the scan click through two animation frames after results appeared. One sample per state is a smoke check only.

| Build | State | Wall time (ms) | Renderer task time (ms) | JS heap end (MiB) |
|---|---|---:|---:|---:|
| RC4 | Visible idle | 1508 | 2 | 2.1 |
| RC5 | Visible idle | 1513 | 5 | 2.2 |
| RC4 | Fixture scan | 355 | 82 | 2.7 |
| RC5 | Fixture scan | 335 | 65 | 2.4 |

Bringing a different tab to the front in this headless browser left the first page reporting visible. A separate visibility simulation during a real fixture scan produced zero progress requests over the hidden interval and one on return. The automated lifecycle test also verifies in-flight cancellation. Operating-system minimise behaviour and full process tree performance remain unmeasured.

## Large profile comparison

A subsequent read-only JOJ comparison of RC4 and RC5 covered 3,960 enabled mods and 6,634 unique output targets. The full reports and exact-separator reports matched after excluding scan ID and duration. The final paired scans took 25.489 s and 25.520 s respectively. RC5 full scans ranged from 21.987 s to 45.384 s. The cause of the slower run is unknown. Ignore and Restore used a disposable profile copy.

## Functional checks

29 Python and 8 JavaScript regression tests passed. The JavaScript suite includes a local asset manifest check. DovahDesign v1.0.0 passed its upstream npm test suite. The RC5 executable ran against a disposable fixture with no browser console errors or warnings. All five font faces loaded and all three font notices returned HTTP 200.
