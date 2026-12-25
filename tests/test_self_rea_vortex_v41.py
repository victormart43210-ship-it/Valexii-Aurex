#!/usr/bin/env python3
"""Operation Implosion (V41) — stdlib + pytest verification suite.

Covers:
1. 100% full-system Self-REA (172/172 aurex/ modules, PARTIAL_COVERAGE_HOLD on unreadable module).
2. Circular import detection via Tarjan SCC (explicitly excluding `if TYPE_CHECKING:` blocks).
3. Tach / ArchUnit-style 4-layer boundary validator (`intake -> audit -> gate -> surface`,
   forbidding reverse edges, `intake -> surface`, and `surface -> database` gate bypass).
4. Cross-stack HTML <-> Python `/api/imperium/...` route contract verification (live + dead route fixture).
5. Universal external-system polyglot REA scanner (Python, JS/TS, Go, Rust, Java; read-only, bounded, symlink-safe).
6. 5 permissive OptiPlex hooks (`tach`, `scip`, `stack_graphs`, `archunit`, `archi`; zero GPL/AGPL).
7. Viktor Schauberger centripetal vortex exact `Decimal` geometry (`r(theta) = a / (theta + c)`),
   crimson `CENTRIFUGAL_TURBULENCE` eddies (`#EF4444`), Brain Trust placement advisor, and
   hypothetical move simulator (`ADVISORY_ONLY`, `AUTO_APPLY_ALLOWED=False`, `ZERO_DISK_WRITE=True`).
8. Unconditional stdlib live loopback `ThreadingHTTPServer` test hitting `/api/imperium/self-rea-vortex`
   (default + `?module_id=...&target_layer=...` what-if, 200 OK, `X-Payload-SHA256`, 400 HPP/invalid,
   403 bad Origin, 405 POST).
9. UI, security, and hard locks (`node --check`, zero `innerHTML`, zero external URLs, zero gradients,
   `#monday-brief-panel` and `#rea-brain-trust-panel` closed by default, zero visible `EMET`,
   `3D | 4D` only, `aurex/` 172/172 manifest match, 3-key `_DISPATER_WEB_ALLOWLIST`).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_self_rea_scanner import (
    EXTERNAL_SYSTEM_REA_SCHEMA,
    FULL_SYSTEM_SELF_REA_SCHEMA,
    SELF_REA_ADAPTER_HOOKS_SCHEMA,
    SelfREAScanError,
    build_self_rea_adapter_hooks,
    run_full_system_self_rea,
    scan_external_system_architecture,
    verify_cross_stack_routes,
)
from aurex.surface_visual_projection import (
    SELF_REA_MOVE_SIM_SCHEMA,
    SELF_REA_VORTEX_SCHEMA,
    build_self_rea_vortex_payload,
    simulate_hypothetical_module_move,
)
from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    _GET_ONLY_ROUTES,
    make_visual_handler,
)

HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")
GRADIENT_RE = re.compile(r"(?i)(?:linear|radial|conic)-gradient\s*\(")


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        raise AssertionError(f"Float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_no_floats(v, f"{path}[{i}]")


def _assert_governance_locks(locks: dict[str, Any]) -> None:
    assert locks["PRODUCTION"] == "HOLD"
    assert locks["FINANCIAL_AUTHORITY"] == "NONE"
    assert locks["COMPLIANCE_AUTHORITY"] == "NONE"
    assert locks["LIVE_INFERENCE"] == "HOLD"
    assert locks["MNEMOSYNE_TIER2"] == "LOCKED"
    assert locks["STATUS"] == "ADVISORY_ONLY"
    assert locks["PERMITTED_EFFECT"] == "NONE"
    assert locks["AUTO_APPLY_ALLOWED"] is False
    assert locks["AUTO_CLEAR_ALLOWED"] is False
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Missing inline <script> block"
    return m.group(1)


class TestSelfREAVortexV41(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.full_report = run_full_system_self_rea(ROOT)

    def test_01_full_system_172_of_172_coverage(self) -> None:
        rep = self.full_report
        self.assertEqual(rep["schema"], FULL_SYSTEM_SELF_REA_SCHEMA)
        self.assertEqual(rep["discovered_count"], 172)
        self.assertEqual(rep["scanned_count"], 172)
        self.assertEqual(rep["unreadable_count"], 0)
        self.assertEqual(rep["coverage_ratio"], "172/172")
        self.assertEqual(rep["coverage_pct"], "100.00")
        self.assertTrue(rep["coverage_complete"])
        self.assertEqual(rep["coverage_status"], "COMPLETE")
        self.assertTrue(rep["truncation_removed"])
        self.assertFalse(rep["AUTO_APPLY_ALLOWED"])
        self.assertEqual(rep["RECOVERY_USD"], "0.00")
        self.assertEqual(len(rep["scan_sha256"]), 64)
        self.assertEqual(sum(rep["layer_counts"].values()), 172)
        _assert_no_floats(rep)
        _assert_governance_locks(rep["governance_locks"])

        # Temp fixture with unreadable syntax-error module -> PARTIAL_COVERAGE_HOLD
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "aurex").mkdir()
            (root / "aurex" / "good.py").write_text("x = 1\n", encoding="utf-8")
            (root / "aurex" / "broken.py").write_text("def oops(:\n", encoding="utf-8")
            partial = run_full_system_self_rea(root)
            self.assertEqual(partial["coverage_ratio"], "1/2")
            self.assertEqual(partial["coverage_status"], "PARTIAL_COVERAGE_HOLD")
            self.assertFalse(partial["coverage_complete"])
            self.assertEqual(partial["unreadable_paths"], ["aurex/broken.py"])

    def test_02_circular_imports_and_type_checking_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "aurex").mkdir()
            # Real runtime cycle: alpha <-> beta
            (root / "aurex" / "alpha.py").write_text("import aurex.beta\n", encoding="utf-8")
            (root / "aurex" / "beta.py").write_text("import aurex.alpha\n", encoding="utf-8")
            # TYPE_CHECKING-only pseudo-cycle: gamma <-> delta (MUST NOT be flagged)
            (root / "aurex" / "gamma.py").write_text(
                "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import aurex.delta\n",
                encoding="utf-8",
            )
            (root / "aurex" / "delta.py").write_text(
                "import typing\nif typing.TYPE_CHECKING:\n    from aurex import gamma\n",
                encoding="utf-8",
            )
            rep = run_full_system_self_rea(root)
            circ = rep["circular_imports"]
            self.assertEqual(circ["scc_count"], 1)
            self.assertEqual(circ["cycle_count"], 1)
            self.assertEqual(circ["sccs"][0], ["aurex/alpha.py", "aurex/beta.py"])
            self.assertEqual(circ["type_checking_blocks_ignored_count"], 2)

    def test_03_layer_boundary_violations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "aurex").mkdir()
            (root / "aurex" / "database.py").write_text("DB = True\n", encoding="utf-8")
            (root / "aurex" / "intake_a.py").write_text("import aurex.surface_b\n", encoding="utf-8")
            (root / "aurex" / "surface_b.py").write_text("import aurex.database\nimport aurex.gate_c\n", encoding="utf-8")
            (root / "aurex" / "gate_c.py").write_text("OK = True\n", encoding="utf-8")
            rep = run_full_system_self_rea(root)
            lv = rep["layer_violations"]
            kinds = {f["violation_kind"] for f in lv["findings"]}
            self.assertIn("FORBIDDEN_LAYER_SKIP", kinds)
            self.assertIn("DATABASE_GATE_BYPASS", kinds)
            for f in lv["findings"]:
                self.assertEqual(f["code"], "LAYER_VIOLATION_HOLD")
                self.assertEqual(f["hold_state"], "HOLD")

    def test_04_cross_stack_route_verification(self) -> None:
        live = verify_cross_stack_routes(ROOT)
        self.assertEqual(live["route_health"], "HEALTHY")
        self.assertTrue(live["all_html_routes_verified"])
        self.assertEqual(live["dead_route_count"], 0)
        self.assertIn("/api/imperium/self-rea-vortex", live["verified_routes"])
        self.assertGreaterEqual(live["verified_count"], 25)

        # Dead route fixture
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "demo").mkdir()
            (root / "aurex").mkdir()
            (root / "demo" / "dispater_surface_visual.html").write_text(
                "fetch('/api/imperium/live-ok'); fetch('/api/imperium/dead-ghost');",
                encoding="utf-8",
            )
            (root / "aurex" / "surface_visual_server.py").write_text(
                '_GET_ONLY_ROUTES = frozenset({"/api/imperium/live-ok"})\n',
                encoding="utf-8",
            )
            dead_rep = verify_cross_stack_routes(root)
            self.assertEqual(dead_rep["route_health"], "DEAD_ROUTE_HOLD")
            self.assertFalse(dead_rep["all_html_routes_verified"])
            self.assertEqual(dead_rep["dead_html_routes"], ["/api/imperium/dead-ghost"])

    def test_05_external_system_polyglot_rea_scanner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "intake").mkdir()
            (root / "audit").mkdir()
            (root / "gate").mkdir()
            (root / "surface").mkdir()
            (root / "intake" / "loader.py").write_text("import audit.core\n", encoding="utf-8")
            (root / "audit" / "core.py").write_text("X = 1\n", encoding="utf-8")
            (root / "surface" / "ui.ts").write_text("import { api } from '../gate/policy';\n", encoding="utf-8")
            (root / "gate" / "policy.ts").write_text("export const api = 1;\n", encoding="utf-8")
            (root / "audit" / "worker.go").write_text('package audit\nimport "fmt"\n', encoding="utf-8")
            (root / "audit" / "engine.rs").write_text("use std::collections::HashMap;\n", encoding="utf-8")
            (root / "gate" / "Guard.java").write_text("import java.util.List;\nclass Guard {}\n", encoding="utf-8")

            # Add symlink that must be skipped safely
            target_outside = root / "outside_secret.py"
            symlink_path = root / "surface" / "evil_link.py"
            try:
                os.symlink(target_outside, symlink_path)
            except OSError:
                pass

            ext = scan_external_system_architecture(root, max_files=200)
            self.assertEqual(ext["schema"], EXTERNAL_SYSTEM_REA_SCHEMA)
            self.assertTrue(ext["read_only"])
            self.assertEqual(ext["coverage_status"], "COMPLETE")
            self.assertEqual(ext["normalized_formats"], ["SCIP", "STACK_GRAPHS", "ARCHIMATE"])
            for lang in ("python", "typescript", "go", "rust", "java"):
                self.assertGreaterEqual(ext["language_counts"].get(lang, 0), 1)
            self.assertEqual(ext["edge_count"], 2)  # loader->core (py), ui->policy (ts)
            self.assertEqual(ext["layer_violations"]["violation_count"], 1)  # surface->gate reverse edge
            self.assertFalse(ext["AUTO_APPLY_ALLOWED"])
            _assert_no_floats(ext)

            # Bounded max_files enforcement
            capped = scan_external_system_architecture(root, max_files=3)
            self.assertEqual(capped["scanned_count"], 3)
            self.assertTrue(capped["scan_truncated"])
            self.assertEqual(capped["coverage_status"], "PARTIAL_COVERAGE_HOLD")

            with self.assertRaises(SelfREAScanError):
                scan_external_system_architecture(root, max_files=0)

    def test_06_five_permissive_optiplex_hooks_zero_gpl(self) -> None:
        reg = build_self_rea_adapter_hooks()
        self.assertEqual(reg["schema"], SELF_REA_ADAPTER_HOOKS_SCHEMA)
        self.assertEqual(reg["hook_count"], 5)
        self.assertTrue(reg["gpl_agpl_rejected"])
        expected = {
            "tach": "MIT",
            "scip": "Apache-2.0",
            "stack_graphs": "MIT/Apache-2.0",
            "archunit": "Apache-2.0",
            "archi": "MIT",
        }
        actual = {h["hook_id"]: h["spdx_license"] for h in reg["hooks"]}
        self.assertEqual(actual, expected)
        for h in reg["hooks"]:
            self.assertEqual(h["status"], "ABSENT_HOOK_ONLY")
            self.assertFalse(h["enabled"])
            self.assertTrue(h["gpl_agpl_rejected"])
            self.assertEqual(h["execution_authority"], "NONE")
            self.assertNotIn("GPL", h["spdx_license"].upper())

    def test_07_schauberger_vortex_decimal_and_move_simulation(self) -> None:
        payload = build_self_rea_vortex_payload(repo_root=ROOT, scan_report=self.full_report)
        self.assertEqual(payload["schema"], SELF_REA_VORTEX_SCHEMA)
        self.assertEqual(payload["coverage_ratio"], "172/172")
        self.assertEqual(len(payload["vortex_nodes"]), 172)
        self.assertGreater(len(payload["vortex_spine"]), 10)
        self.assertEqual(payload["vortex_formula"], "r(theta) = a / (theta + c)")
        self.assertTrue(payload["ADVISORY_ONLY"])
        self.assertFalse(payload["AUTO_APPLY_ALLOWED"])
        self.assertTrue(payload["ZERO_DISK_WRITE"])
        self.assertEqual(payload["RECOVERY_USD"], "0.00")
        _assert_no_floats(payload)
        _assert_governance_locks(payload["governance_locks"])

        # Centripetal shrinking radius: intake > audit > gate > surface
        radii = payload["layer_mean_radii"]
        self.assertGreater(Decimal(radii["intake"]), Decimal(radii["audit"]))
        self.assertGreater(Decimal(radii["audit"]), Decimal(radii["gate"]))
        self.assertGreater(Decimal(radii["gate"]), Decimal(radii["surface"]))

        # Crimson centrifugal turbulence eddies
        self.assertGreater(payload["turbulence_eddy_count"], 0)
        for eddy in payload["turbulence_eddies"]:
            self.assertEqual(eddy["status"], "CENTRIFUGAL_TURBULENCE")
            self.assertEqual(eddy["color"], "#EF4444")

        # Verify hypothetical move simulation does NOT mutate disk
        db_path = ROOT / "aurex" / "database.py"
        before_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
        sim = simulate_hypothetical_module_move(
            "aurex/database.py",
            "intake",
            scan_report=self.full_report,
        )
        after_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
        self.assertEqual(before_sha, after_sha)
        self.assertEqual(sim["schema"], SELF_REA_MOVE_SIM_SCHEMA)
        self.assertFalse(sim["AUTO_APPLY_ALLOWED"])
        self.assertTrue(sim["ZERO_DISK_WRITE"])
        self.assertEqual(sim["module_id"], "aurex/database.py")
        self.assertEqual(sim["target_layer"], "intake")
        self.assertTrue(Decimal(sim["turbulence_delta"]).is_finite())
        self.assertTrue(Decimal(sim["coupling_delta"]).is_finite())
        _assert_no_floats(sim)

        with self.assertRaises(ValueError):
            simulate_hypothetical_module_move("aurex/database.py", "invalid_layer", scan_report=self.full_report)

    def test_08_live_loopback_http_route_unconditional(self) -> None:
        self.assertIn("/api/imperium/self-rea-vortex", _GET_ONLY_ROUTES)
        handler_cls = make_visual_handler(target_root=ROOT)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _req(method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                conn.request(method, path, headers=headers or {})
                resp = conn.getresponse()
                body = resp.read()
                hdrs = {k.lower(): v for k, v in resp.getheaders()}
                return resp.status, hdrs, body
            finally:
                conn.close()

        try:
            # Default 200 OK + X-Payload-SHA256
            st, hdrs, body = _req("GET", "/api/imperium/self-rea-vortex")
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("x-payload-sha256"), hashlib.sha256(body).hexdigest())
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed["schema"], SELF_REA_VORTEX_SCHEMA)
            self.assertEqual(parsed["coverage_ratio"], "172/172")
            self.assertIsNone(parsed["move_simulation"])
            _assert_no_floats(parsed)
            _assert_governance_locks(parsed["governance_locks"])

            # What-if mode 200 OK
            st2, hdrs2, body2 = _req("GET", "/api/imperium/self-rea-vortex?module_id=aurex/database.py&target_layer=intake")
            self.assertEqual(st2, 200)
            self.assertEqual(hdrs2.get("x-payload-sha256"), hashlib.sha256(body2).hexdigest())
            parsed2 = json.loads(body2.decode("utf-8"))
            self.assertIsNotNone(parsed2["move_simulation"])
            self.assertFalse(parsed2["move_simulation"]["AUTO_APPLY_ALLOWED"])
            self.assertEqual(parsed2["move_simulation"]["target_layer"], "intake")

            # HPP duplicate param -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/self-rea-vortex?module_id=aurex/a.py&module_id=aurex/b.py&target_layer=gate")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/self-rea-vortex?module_id=aurex/database.py&target_layer=gate&target_layer=audit")[0],
                400,
            )
            # Partial / invalid params -> 400
            self.assertEqual(_req("GET", "/api/imperium/self-rea-vortex?module_id=aurex/database.py")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/self-rea-vortex?module_id=aurex/database.py&target_layer=bogus")[0], 400)
            # Bad Origin -> 403
            self.assertEqual(
                _req("GET", "/api/imperium/self-rea-vortex", headers={"Origin": "https://evil.example"})[0],
                403,
            )
            # POST -> 405
            self.assertEqual(_req("POST", "/api/imperium/self-rea-vortex")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_09_ui_v41_hooks_security_and_hard_locks(self) -> None:
        html = HTML_PATH.read_text("utf-8")
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS_LITERAL, "")))
        self.assertIsNone(GRADIENT_RE.search(html))
        self.assertNotIn("innerHTML", html)

        # 3D | 4D only
        mode_group = re.search(r'<div\b[^>]*\bid="obsidian-mode-group"[^>]*>.*?</div>', html, re.S)
        self.assertIsNotNone(mode_group)
        self.assertEqual(re.findall(r'data-obsidian-mode="([^"]+)"', mode_group.group(0)), ["3D", "4D"])

        # #monday-brief-panel and #rea-brain-trust-panel closed/hidden by default
        for pid in ("monday-brief-panel", "rea-brain-trust-panel"):
            m = re.search(rf'<section\b[^>]*\bid="{pid}"[^>]*>', html)
            self.assertIsNotNone(m, f"Missing #{pid}")
            self.assertIn("hidden", m.group(0))
            self.assertNotIn('class="open"', m.group(0))

        # Vortex Flow toggle inside #cad-view-popover
        cad_pop = re.search(r'<section\b[^>]*\bid="cad-view-popover"[^>]*>.*?</section>', html, re.S)
        self.assertIsNotNone(cad_pop)
        self.assertIn('id="btn-toggle-vortex-flow"', cad_pop.group(0))

        # Required V41 JS tokens
        for tok in (
            "/api/imperium/self-rea-vortex",
            "v41VortexState",
            "fetchSelfReaVortexPayload",
            "runV41MoveSimulation",
            "renderVortexCanvas2d",
            "Simulate Move",
            "ZERO_DISK_WRITE",
            "Promise.allSettled([",
        ):
            self.assertIn(tok, html, f"Missing V41 token: {tok}")

        # Zero visible EMET
        for line_no, line in enumerate(html.splitlines(), start=1):
            if "EMET" in line:
                is_comment = line.lstrip().startswith("//")
                is_internal_check = "lp.status === 'EMET_LEDGER_REPLAY'" in line
                self.assertTrue(
                    is_comment or is_internal_check,
                    f"Unexpected visible EMET reference at line {line_no}: {line.strip()}",
                )

        # node --check syntax check
        node = shutil.which("node")
        self.assertIsNotNone(node)
        js = _extract_inline_script(html)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed:\n{chk.stderr}")
        finally:
            js_path.unlink(missing_ok=True)

        # Manifest 172/172 lock + 3-key allowlist
        manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
        approved = set(manifest["approved_modules"])
        actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py")}
        self.assertEqual(len(approved), 172)
        self.assertEqual(len(actual), 172)
        self.assertEqual(actual, approved)
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertEqual(
            set(_DISPATER_WEB_ALLOWLIST),
            {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"},
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
