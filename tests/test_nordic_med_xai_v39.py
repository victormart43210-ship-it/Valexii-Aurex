#!/usr/bin/env python3
"""Operation Nordic-Med Clarity (V39) — stdlib + pytest verification suite.

Covers:
1. All 5 university XAI outputs across authorized datasets:
   - Tsetlin Machine propositional IF...AND...THEN clauses with POSITIVE/NEGATED polarities
   - shapr conditional Shapley exact Decimal contributions summing strictly to 100.00
   - NTNU CBR precedent matching across all 4 archetypes with exact Decimal similarity (0.00..100.00)
   - LORE_sa factual + actionable counterfactuals with AUTO_CLEAR_ALLOWED=False
   - RAWGraphs SVG-ready vector band/node spec using strict 5-color semantic palette
2. 5 permissive OptiPlex adapter hooks (tsetlin_machine MIT, shapr MIT, ntnu_cbr Open-Source,
   lore_sa MIT, rawgraphs Apache-2.0) with status="ABSENT_HOOK_ONLY" and gpl_agpl_rejected=True.
3. Unconditional stdlib live loopback ThreadingHTTPServer test hitting
   GET /api/imperium/nordic-med-xai (200 OK, X-Payload-SHA256, 400 HPP dup param,
   400 invalid dataset/date, 403 bad Origin, 405 POST).
4. UI & security invariants on demo/dispater_surface_visual.html:
   - node --check passes on extracted inline <script>
   - zero innerHTML in V39 code (and entire file)
   - zero external URLs/CDNs/fonts (excluding SVG namespace URI)
   - #monday-brief-panel and #nordic-xai-panel closed/hidden by default
   - zero visible EMET, 3D | 4D only, non-blocking Promise.allSettled hydration
   - aurex/ strictly 172/172 manifest match, _DISPATER_WEB_ALLOWLIST strictly 3 keys
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    NORDIC_MED_ADAPTER_HOOKS_SCHEMA,
    NORDIC_MED_XAI_SCHEMA,
    build_nordic_med_adapter_hooks,
    build_nordic_med_xai_bundle,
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
ALLOWED_PALETTE = frozenset({"#22C55E", "#38BDF8", "#F59E0B", "#EF4444", "#64748B"})
ALLOWED_ARCHETYPES = frozenset(
    {
        "UNBILLED_TICKET_PRECEDENT",
        "DISGUISED_DUPLICATE_PRECEDENT",
        "DOT_396_EXPIRY_PRECEDENT",
        "RATE_CREEP_PRECEDENT",
    }
)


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
    assert locks["AUTO_CLEAR_ALLOWED"] is False
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Missing inline <script> block in demo/dispater_surface_visual.html"
    return m.group(1)


class TestNordicMedXaiV39(unittest.TestCase):
    def test_01_five_university_xai_outputs_exact_decimal(self) -> None:
        for ds in ("mesa_october", "mesa_revised", "basin_ridge", "iron_ledger_clean"):
            bundle = build_nordic_med_xai_bundle(dataset=ds, as_of_date="2026-10-15", root_dir=ROOT)
            self.assertEqual(bundle["schema"], NORDIC_MED_XAI_SCHEMA)
            self.assertEqual(bundle["dataset"], ds)
            self.assertFalse(bundle["AUTO_CLEAR_ALLOWED"])
            self.assertEqual(bundle["RECOVERY_USD"], "0.00")
            self.assertEqual(len(bundle["bundle_sha256"]), 64)
            self.assertTrue(len(bundle["plain_english_summary"]) > 20)
            _assert_no_floats(bundle)
            _assert_governance_locks(bundle["governance_locks"])

            # 2) shapr exact Decimal aggregate summing strictly to 100.00
            shapr = bundle["shapr_attribution"]
            contrib = shapr["contributions"]
            self.assertEqual(
                set(contrib.keys()),
                {"missing_evidence", "rate_variance", "dot_expiry", "duplicate_signature"},
            )
            agg_sum = sum((Decimal(v) for v in contrib.values()), Decimal("0.00"))
            self.assertEqual(agg_sum, Decimal("100.00"), f"shapr aggregate != 100.00 for {ds}: {contrib}")
            self.assertEqual(shapr["sum_pct"], "100.00")

            # 5) RAWGraphs SVG-ready vector explanation spec
            rg = bundle["rawgraphs_spec"]
            self.assertEqual(rg["total_exposure_usd"], bundle["total_exposure_usd"])
            self.assertEqual(rg["total_exposure_cents"], bundle["total_exposure_cents"])
            self.assertTrue(set(rg["palette"]).issubset(ALLOWED_PALETTE))
            band_sum = sum((Decimal(b["share_pct"]) for b in rg["factor_bands"]), Decimal("0.00"))
            self.assertEqual(band_sum, Decimal("100.00"))
            band_cents_sum = sum(int(b["exposure_cents"]) for b in rg["factor_bands"])
            self.assertEqual(band_cents_sum, bundle["total_exposure_cents"])
            for band in rg["factor_bands"]:
                self.assertIn(band["color"], ALLOWED_PALETTE)
            for node in rg["nodes"]:
                self.assertIn(node["color"], ALLOWED_PALETTE)

            # Per-finding checks: 1) Tsetlin, 2) shapr, 3) NTNU CBR, 4) LORE_sa
            self.assertGreater(len(bundle["explanations"]), 0, f"Expected explanations for {ds}")
            for exp in bundle["explanations"]:
                self.assertFalse(exp["auto_clear_allowed"])

                # Tsetlin Machine propositional clause
                tm = exp["tsetlin_clause"]
                self.assertTrue(tm["clause_text"].startswith("IF "))
                self.assertIn(" THEN ", tm["clause_text"])
                self.assertIn(tm["polarity"], ("POSITIVE", "NEGATED"))
                self.assertGreater(len(tm["literals"]), 0)
                for lit in tm["literals"]:
                    self.assertIn(lit["polarity"], ("POSITIVE", "NEGATED"))

                # shapr per-finding exact Decimal sum == 100.00
                item_sum = sum((Decimal(v) for v in exp["shapr_contributions"].values()), Decimal("0.00"))
                self.assertEqual(item_sum, Decimal("100.00"))

                # NTNU CBR precedent match
                prec = exp["ntnu_precedent"]
                self.assertIn(prec["archetype_id"], ALLOWED_ARCHETYPES)
                sim = Decimal(prec["similarity_pct"])
                self.assertGreaterEqual(sim, Decimal("0.00"))
                self.assertLessEqual(sim, Decimal("100.00"))
                self.assertIn("Matches prior pattern", prec["plain_english_analogy"])

                # LORE_sa factual + actionable counterfactual
                lore = exp["lore_sa"]
                self.assertTrue(len(lore["factual"]["summary"]) > 0)
                cf = lore["counterfactual"]
                self.assertTrue(len(cf["what_changes_outcome"]) > 10)
                self.assertTrue(cf["eligible_for_human_reverification"])
                self.assertFalse(cf["AUTO_CLEAR_ALLOWED"])
                self.assertFalse(cf["auto_clear_allowed"])

    def test_02_permissive_optiplex_hooks_zero_gpl_agpl(self) -> None:
        hooks = build_nordic_med_adapter_hooks()
        self.assertEqual(hooks["schema"], NORDIC_MED_ADAPTER_HOOKS_SCHEMA)
        self.assertFalse(hooks["upstream_integrated"])
        self.assertFalse(hooks["cdn_allowed"])
        self.assertTrue(hooks["gpl_agpl_rejected"])
        self.assertEqual(hooks["execution_authority"], "NONE")

        by_id = {a["id"]: a for a in hooks["adapters"]}
        expected = {
            "tsetlin_machine": "MIT",
            "shapr": "MIT",
            "ntnu_cbr": "Open-Source",
            "lore_sa": "MIT",
            "rawgraphs": "Apache-2.0",
        }
        self.assertEqual(set(by_id.keys()), set(expected.keys()))
        for aid, lic in expected.items():
            item = by_id[aid]
            self.assertEqual(item["spdx_license"], lic)
            self.assertEqual(item["status"], "ABSENT_HOOK_ONLY")
            self.assertFalse(item["enabled"])
            self.assertFalse(item["install_on_chromebook"])
            self.assertFalse(item["cdn_allowed"])
            self.assertTrue(item["gpl_agpl_rejected"])
            self.assertNotIn("GPL", item["spdx_license"].upper())

    def test_03_determinism_across_repeated_calls(self) -> None:
        a = build_nordic_med_xai_bundle(dataset="mesa_october", as_of_date="2026-10-15", root_dir=ROOT)
        b = build_nordic_med_xai_bundle(dataset="mesa_october", as_of_date="2026-10-15", root_dir=ROOT)
        self.assertEqual(a["bundle_sha256"], b["bundle_sha256"])
        c = build_nordic_med_xai_bundle(dataset="basin_ridge", as_of_date="2026-10-15", root_dir=ROOT)
        self.assertNotEqual(a["bundle_sha256"], c["bundle_sha256"])

    def test_04_live_loopback_http_nordic_med_xai_unconditional(self) -> None:
        self.assertIn("/api/imperium/nordic-med-xai", _GET_ONLY_ROUTES)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), make_visual_handler(target_root=ROOT))
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            time.sleep(0.05)

            def _req(method: str, path: str, headers: dict[str, str] | None = None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    conn.request(method, path, body=(b"{}" if method == "POST" else None), headers=headers or {})
                    resp = conn.getresponse()
                    raw = resp.read()
                    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
                finally:
                    conn.close()

            # 200 OK + X-Payload-SHA256 + zero floats + locks
            code, hdrs, body = _req("GET", "/api/imperium/nordic-med-xai?dataset=mesa_october&as_of_date=2026-10-15")
            self.assertEqual(code, 200)
            self.assertIn("application/json", hdrs["content-type"])
            self.assertEqual(hdrs["x-payload-sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual(hdrs["x-content-type-options"], "nosniff")
            payload = json.loads(body.decode("utf-8"))
            self.assertEqual(payload["schema"], NORDIC_MED_XAI_SCHEMA)
            self.assertEqual(payload["dataset"], "mesa_october")
            self.assertEqual(payload["shapr_attribution"]["sum_pct"], "100.00")
            _assert_no_floats(payload)
            _assert_governance_locks(payload["governance_locks"])

            # Default query parameters work
            code2, hdrs2, body2 = _req("GET", "/api/imperium/nordic-med-xai")
            self.assertEqual(code2, 200)
            self.assertEqual(hdrs2["x-payload-sha256"], hashlib.sha256(body2).hexdigest())

            # HPP duplicate param -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/nordic-med-xai?dataset=mesa_october&dataset=basin_ridge")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/nordic-med-xai?as_of_date=2026-10-15&as_of_date=2026-10-16")[0],
                400,
            )
            # Invalid dataset / date -> 400
            self.assertEqual(_req("GET", "/api/imperium/nordic-med-xai?dataset=unknown_ds")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/nordic-med-xai?as_of_date=not-a-date")[0], 400)
            # Bad Origin -> 403
            self.assertEqual(
                _req("GET", "/api/imperium/nordic-med-xai?dataset=mesa_october", headers={"Origin": "https://evil.example"})[0],
                403,
            )
            # POST -> 405
            self.assertEqual(_req("POST", "/api/imperium/nordic-med-xai")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_05_ui_explainer_security_and_locks(self) -> None:
        html = HTML_PATH.read_text("utf-8")
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS_LITERAL, "")))
        self.assertIsNone(GRADIENT_RE.search(html))
        self.assertNotIn("innerHTML", html)

        # 3D | 4D only
        mode_group = re.search(r'<div\b[^>]*\bid="obsidian-mode-group"[^>]*>.*?</div>', html, re.S)
        self.assertIsNotNone(mode_group)
        self.assertEqual(re.findall(r'data-obsidian-mode="([^"]+)"', mode_group.group(0)), ["3D", "4D"])

        # Both #monday-brief-panel and #nordic-xai-panel stay closed/hidden by default
        brief_m = re.search(r'<section\b[^>]*\bid="monday-brief-panel"[^>]*>', html)
        self.assertIsNotNone(brief_m)
        self.assertIn("hidden", brief_m.group(0))
        self.assertNotIn('class="open"', brief_m.group(0))

        xai_m = re.search(r'<section\b[^>]*\bid="nordic-xai-panel"[^>]*>', html)
        self.assertIsNotNone(xai_m)
        self.assertIn("hidden", xai_m.group(0))
        self.assertNotIn('class="open"', xai_m.group(0))

        btn_m = re.search(r'<button\b[^>]*\bid="btn-nordic-explain"[^>]*>', html)
        self.assertIsNotNone(btn_m)
        self.assertIn('aria-expanded="false"', btn_m.group(0))

        # Required V39 containers & non-blocking boot hydration
        for tok in (
            'id="nordic-xai-summary"',
            'id="nordic-xai-svg-mount"',
            'id="nordic-xai-legend"',
            'id="nordic-xai-precedent"',
            'id="nordic-xai-tsetlin"',
            'id="nordic-xai-lore"',
            "/api/imperium/nordic-med-xai",
            "Promise.allSettled([",
            "fetchNordicMedXaiBundle()",
        ):
            self.assertIn(tok, html, f"Missing V39 UI token: {tok}")

        # Zero innerHTML in V39 JS
        v39_start = html.index("/* ===== V39 Operation Nordic-Med Clarity:")
        v39_js = html[v39_start:]
        self.assertNotIn("innerHTML", v39_js)
        self.assertIn("createElementNS", v39_js)

        # Zero visible EMET outside comments and internal status check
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
        self.assertIsNotNone(node, "node required for JS syntax check")
        js = _extract_inline_script(html)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed:\n{chk.stderr}")
        finally:
            js_path.unlink(missing_ok=True)

    def test_06_hard_locks_manifest_and_allowlist(self) -> None:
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
