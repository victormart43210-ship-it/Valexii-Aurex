# Operation Clean Boot (V38.2) — Root-Cause & Fix Summary

## Summary
Resolved the initial page-load stall where `demo/dispater_surface_visual.html` remained stuck on `LOADING...` / `LOADING mesa_october...`, `MORPH: SYNCING...`, and an empty `4D PULSE` telemetry strip.

## Root Causes (Evidence Before Edits)

### 1. Fatal JavaScript Temporal Dead Zone (TDZ) `ReferenceError` on Initial Boot
- **Observed crash (Node.js VM boot probe before patching):**
  ```text
  ReferenceError: Cannot access 'reanaTelemetryState' before initialization
      at renderUPlotTelemetryStrip (dispater_surface_visual.html:3817:21)
      at resize (dispater_surface_visual.html:1656:5)
      at dispater_surface_visual.html:8233:1
  ```
- **Mechanism:** Synchronous top-level `resize()` (`demo/dispater_surface_visual.html:8233`) calls `renderUPlotTelemetryStrip()` (`line 1656`), which evaluated `typeof reanaTelemetryState !== 'undefined'` (`line 3817`) before `const reanaTelemetryState = { ... }` was initialized (`line 10454`). In ES6+, `typeof` does not protect against the TDZ of a `const` declaration later in the same script scope.
- **Impact:** Aborted the entire inline `<script>` synchronously at line 8233 before `initWebGLRenderer()`, `loadDataset('mesa_october')` (`line 8239`), `wireV22UnifiedCommandRail()`, `wireAnastylosisV37()` / `fetchAdaptiveMorphology()`, and `wireAerospaceReanaV38()` / `fetchReanaTelemetryBundle()` could execute.

### 2. Latent TDZ `ReferenceError` Guards (Same Pattern)
- `resize()` (`line 1647`) checked `typeof webglState !== 'undefined'` before `const webglState` (`line 2871`).
- `syncWebGLScene()` (`line 3491`) and Canvas2D `render()` (`line 4155`) checked `typeof anastylosisState !== 'undefined'` before `const anastylosisState` (`line 10255`).

### 3. Silent `SYNCING...` Hangs & Missing `AbortController` Timeouts
- `fetchAdaptiveMorphology()` and `fetchReanaTelemetryBundle()` converted non-OK HTTP responses to `null` and returned early without invoking `renderAdaptiveMorphologyBadge(null)` / `renderMondayMorningBrief(null)`, leaving `MORPH: SYNCING...` and `SYNCING` stuck on non-200 responses.
- `fetchSceneJson()`, `loadCanonicalSceneContract()`, `fetchV22UnifiedWorkspace()`, `fetchAdaptiveMorphology()`, and `fetchReanaTelemetryBundle()` lacked per-fetch `AbortController` timeout guards.

### 4. Scenario Fallback & Morphology Mapping
- `loadScenario()` lacked the read-only HTTP `422` structural fallback to `/api/sax-os/rea-scene?lens=generic` that `loadDataset()` already used when `openpyxl`/`pypdf` are absent in stdlib-only sandboxes.
- `resolveMorphologyDataset()` ignored `state.scenario`, so switching to `scenario:permian_iron_hold` kept the previous dataset's morphology/telemetry instead of mapping to `basin_ridge` (`LINEAR_CORRIDOR_SPINE`).
- Dataset-change listeners used racy `setTimeout(..., 150/160)` timers instead of triggering refresh immediately after scene hydration state updates.

## Live Loopback Endpoint Probe Findings (Before Patch)
Probed with Python stdlib `LoopbackThreadingHTTPServer`:

| Endpoint | HTTP | Latency | Notes |
| --- | ---: | ---: | --- |
| `GET /` | 200 | 93.4 ms | `483,405 B` HTML |
| `GET /api/scene?dataset=mesa_october` | 422 | 10.8 ms | `openpyxl/pypdf absent` (stdlib-only env) |
| `GET /api/scene?dataset=mesa_revised` | 422 | 2.1 ms | `openpyxl/pypdf absent` |
| `GET /api/scene?scenario=permian_iron_hold` | 422 | 7.9 ms | `openpyxl/pypdf absent` |
| `GET /api/sax-os/rea-scene?lens=generic` | 200 | 1,773.9 ms | `23` entities (structural fallback) |
| `GET /api/imperium/adaptive-morphology?dataset=mesa_october&format=json` | 200 | 608.4 ms | `TERRACED_STRATIGRAPHY` |
| `GET /api/imperium/adaptive-morphology?dataset=mesa_revised&format=json` | 200 | 61.8 ms | `TERRACED_STRATIGRAPHY` |
| `GET /api/imperium/adaptive-morphology?dataset=basin_ridge&format=json` | 200 | 7.6 ms | `LINEAR_CORRIDOR_SPINE` |
| `GET /api/imperium/reana-telemetry?dataset=mesa_october&format=json` | 200 | 59.1 ms | `overall_limit_state=CRITICAL` |
| `GET /api/imperium/reana-telemetry?dataset=mesa_revised&format=json` | 200 | 79.3 ms | `overall_limit_state=CRITICAL` |
| `GET /api/imperium/reana-telemetry?dataset=basin_ridge&format=json` | 200 | 12.8 ms | `overall_limit_state=CRITICAL` |
| `GET /api/imperium/scene-contract` | 200 | 77.1 ms | `20` keys |
| `GET /api/xaeli/status` | 200 | 3.4 ms | `16` keys |
| `GET /api/imperium/unified-workspace?as_of=2025-10-31&context=business` | 200 | 11,153.1 ms | Slow boot-time secondary endpoint |

### Non-Boot Optional-Dependency Findings (Not Modified)
These endpoints are **not** invoked during initial boot, and returned errors solely due to missing optional packages in the stdlib-only sandbox:
- `/api/imperium/graph-projection` and `/api/imperium/sarif-summary`: `ModuleNotFoundError: No module named 'jsonschema'`
- `/api/imperium/predictive-amelioration`: `ModuleNotFoundError: No module named 'networkx'`
- `/api/imperium/model-intelligence`: `ModuleNotFoundError: No module named 'pydantic'`
- `/api/xaeli/retrieve`: HTTP `400` (`UPSTREAM_RUNTIME_ABSENT: duckdb is not installed`)
- `/vendor/*`: HTTP `404` (`UNAVAILABLE_OPTIONAL_VENDOR`, handled gracefully offline)

## Fixes Applied (`demo/dispater_surface_visual.html`)
1. **Eliminated all 3 TDZ `ReferenceError` hazards** by exposing `webglState`, `anastylosisState`, and `reanaTelemetryState` via `window.*` (preserving exact `const` declarations required by existing tests) and reading `window.webglState`, `window.anastylosisState`, and `window.reanaTelemetryState` at early call sites.
2. **Added `fetchJsonWithTimeout(url, opts, timeoutMs)`** combining optional caller `AbortSignal` with a per-fetch `AbortController` timeout:
   - `fetchSceneJson()`: `10,000 ms` timeout (transitions out of `LOADING ...` to `ERROR: Request timed out (10s)` if stalled).
   - `fetchAdaptiveMorphology()`, `fetchReanaTelemetryBundle()`, `loadCanonicalSceneContract()`: `6,000 ms` timeout.
   - `fetchV22UnifiedWorkspace()`: `15,000 ms` timeout.
3. **Decoupled secondary boot hydration via `Promise.allSettled`** in `bootSecondaryHydrationV38_2()` and `refreshSecondaryPanelsV38_2()` so slow or failing secondary endpoints never block primary 3D/4D scene hydration (`READY · mesa_october` or `HOLD · FALLBACK (...)`).
4. **Guaranteed non-stuck fallback badges**:
   - `fetchAdaptiveMorphology()` always calls `renderAdaptiveMorphologyBadge(null, reason)` on non-OK HTTP, JSON parse error, timeout, or network failure (`MORPH: HOLD (HTTP_500)` / `MORPH: HOLD (TIMEOUT)` / `MORPH: HOLD (OFFLINE)`).
   - `fetchReanaTelemetryBundle()` always calls `renderMondayMorningBrief(null, reason)` and refreshes `renderUPlotTelemetryStrip()`.
   - `wireAerospaceReanaV38()` renders the 4D Pulse strip immediately during boot so `4D PULSE · t0..t3` is populated even before remote telemetry resolves.
5. **Added HTTP `422` structural fallback to `loadScenario()`** for `dispater`-lens scenarios (`permian_iron_hold`, `hostile_intake_quarantine`) and mapped them to `basin_ridge` inside `resolveMorphologyDataset()`, replacing racy `setTimeout(..., 150/160)` listeners with deterministic `refreshSecondaryPanelsV38_2()` calls.

## Regression Verification
- Added `tests/test_boot_hydration_v38_2.py` (live loopback endpoint checks, `node --check`, nominal Node.js boot/switch harness, secondary-failure resilience harness, hard-lock checks).
- Kept `aurex/` strictly at **172/172** modules (zero files added, modified, renamed, or deleted in `aurex/`).
- Hard locks preserved: `_DISPATER_WEB_ALLOWLIST` (3 keys), `3D | 4D` only, `#monday-brief-panel` hidden by default, zero visible `EMET`, zero `innerHTML`, zero external URLs/CDNs, exact `Decimal` math, zero `git commit`/`git push`.
