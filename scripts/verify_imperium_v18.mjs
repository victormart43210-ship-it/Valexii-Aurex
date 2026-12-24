/**
 * V18 Imperium — Node Visual Engine Verification & Benchmark Harness (surface layer).
 *
 * Verifies:
 *   1. Canonical scene contract (9 districts, 6 context themes, WCAG AA contrast)
 *   2. Single-source camera, boundary clamping, semantic zoom tiers (MACRO/MESO/MICRO)
 *   3. Greedy bounding-box label decluttering
 *   4. Renderer profile selection & automatic fail-safe fallback (context loss, software renderer, RAM breaker, Three.js hold)
 *   5. Bitemporal replay isolation (zero future leakage, late-ingested hold, before/after diff)
 *   6. Event-driven 8-stage intelligence pathway receipt verifier (rejects stale/cross-op/forged/simulated)
 *   7. Predictive Ghost exact 0.00 financial delta isolation
 *   8. Real ELK.js (0.12.2) + Cytoscape.js (3.35.1) benchmarks at 50/150, 150/450, and 500/1500
 *   9. Oversized graph (>500 nodes / >1500 edges) hard-cap enforcement
 *
 * Honest scope: verifies real Node execution ONLY. Retains BROWSER_UNOBSERVED explicitly.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");

const contractUrl = pathToFileURL(path.join(repoRoot, "dispater-web/scene-contract.mjs")).href;
const engineUrl = pathToFileURL(path.join(repoRoot, "dispater-web/imperium-graph-engine.mjs")).href;

const {
  CANONICAL_SCENE_CONTRACT_SCHEMA,
  CANONICAL_DISTRICTS,
  CONTEXT_ENVIRONMENTS,
  MODEL_PATHWAY_STAGES,
  MODEL_ACTIVITY_STATES,
  DORMANT_MODEL_CATALOG,
  clampDpr,
  createSceneCamera,
  clampCameraBounds,
  semanticZoomTier,
  worldToScreen,
  declutterLabels,
  selectRendererProfile,
  computeBitemporalReplayState,
  verifyIntelligenceEventReceipt,
  verifyGhostIsolation,
  verifyDesignSystemContrast,
  buildCanonicalSceneContractSpec,
} = await import(contractUrl);

const {
  MAX_VISIBLE_NODES,
  MAX_VISIBLE_EDGES,
  applyGraphResourceBudget,
  runOmnivisionLayout,
  createImperiumGraphController,
} = await import(engineUrl);

// Verify vendor hashes before execution
const manifest = JSON.parse(fs.readFileSync(path.join(repoRoot, "vendor/VERIFIED_VENDOR_MANIFEST.json"), "utf8"));
const vendorVerified = {};
for (const entry of manifest.entries) {
  const full = path.join(repoRoot, "vendor", entry.filename);
  const raw = fs.readFileSync(full);
  const sha = crypto.createHash("sha256").update(raw).digest("hex");
  if (sha !== entry.sha256 || raw.length !== entry.bytes) {
    throw new Error(`VENDOR_TAMPER_DETECTED: ${entry.filename}`);
  }
  vendorVerified[entry.id] = {
    version: entry.version,
    sha256: sha,
    bytes: raw.length,
    spdx_license: entry.spdx_license,
    verified: true,
  };
}

const cytoscape = require(path.join(repoRoot, "vendor/cytoscape.min.js"));
const ELK = require(path.join(repoRoot, "vendor/elk.bundled.js"));

// 1. Canonical contract & WCAG AA contrast audit
const contrast = verifyDesignSystemContrast();
if (!contrast.all_pass) throw new Error("WCAG_AA_CONTRAST_FAILED: " + JSON.stringify(contrast));
if (CANONICAL_DISTRICTS.length !== 9) throw new Error("Expected 9 canonical districts");
if (Object.keys(CONTEXT_ENVIRONMENTS).length !== 6) throw new Error("Expected 6 context environments");
if (MODEL_PATHWAY_STAGES.length !== 8) throw new Error("Expected 8 pathway stages");
if (MODEL_ACTIVITY_STATES.length !== 10) throw new Error("Expected 10 model activity states");

// 2. Camera, DPR clamp, semantic zoom, worldToScreen, decluttering
const dprCheck = clampDpr(3.5) === 2 && clampDpr(1.25) === 1.25 && clampDpr(Number.NaN) === 1;
const cam = clampCameraBounds(createSceneCamera({ zoom: 99, panX: 99999, pitch: -9 }), { width: 1280, height: 720 });
const cameraClampedOk = cam.zoom === 3.5 && cam.pitch === -1.35 && cam.panX <= 1600;
const tiersOk =
  semanticZoomTier(0.6) === "MACRO" &&
  semanticZoomTier(1.0) === "MESO" &&
  semanticZoomTier(1.8) === "MICRO";
const projA = worldToScreen([0, 0, 0], createSceneCamera({ zoom: 1.0 }), { width: 1280, height: 720 });
const projB = worldToScreen([0, 0, 0], createSceneCamera({ zoom: 1.0 }), { width: 1280, height: 720 });
const singleSourceOk = projA.x === projB.x && projA.y === projB.y && Number.isFinite(projA.depth);

const decluttered = declutterLabels(
  [
    { id: "a", text: "FINDING A", x: 200, y: 200, width: 90, height: 12, priority: 80 },
    { id: "b", text: "COLLIDE B", x: 208, y: 202, width: 90, height: 12, priority: 30 },
    { id: "c", text: "FAR C", x: 500, y: 300, width: 90, height: 12, priority: 50 },
    { id: "off", text: "OFFSCREEN", x: -300, y: 100, width: 50, height: 12, priority: 10 },
  ],
  { viewport: { width: 1280, height: 720 } }
);
const declutterOk = decluttered.visible_count === 2 && decluttered.omitted_ids.includes("b") && decluttered.omitted_ids.includes("off");

// 3. Renderer profile selection & fallback checks
const fbContextLost = selectRendererProfile({ requestedProfile: "CYTOSCAPE_ELK_GRAPH", contextLost: true, vendorCytoscapeAvailable: true, vendorElkAvailable: true });
const fbSoftware = selectRendererProfile({ requestedProfile: "CYTOSCAPE_ELK_GRAPH", softwareRenderer: true, vendorCytoscapeAvailable: true, vendorElkAvailable: true });
const fbRam = selectRendererProfile({ requestedProfile: "CYTOSCAPE_ELK_GRAPH", availableRamMiB: 200, vendorCytoscapeAvailable: true, vendorElkAvailable: true });
const fbThreeHold = selectRendererProfile({ requestedProfile: "THREEJS_WEBGL2", threeJsVerified: true, webgl2Available: true, availableRamMiB: 680 });
const selCyto = selectRendererProfile({ requestedProfile: "CYTOSCAPE_ELK_GRAPH", vendorCytoscapeAvailable: true, vendorElkAvailable: true, availableRamMiB: 700, devicePixelRatio: 2.5 });
const fallbackChecksOk =
  fbContextLost.active_renderer === "CANVAS2D_ORTHOGRAPHIC" &&
  fbContextLost.fallback_reason === "GPU_CONTEXT_LOST" &&
  fbSoftware.fallback_reason === "SOFTWARE_RENDERER_DETECTED" &&
  fbRam.fallback_reason === "RAM_HARD_BREAKER" &&
  fbThreeHold.fallback_reason === "RESOURCE_HOLD_FOR_DELL" &&
  selCyto.active_renderer === "CYTOSCAPE_ELK_GRAPH" &&
  selCyto.active_graphics_contexts === 1 &&
  selCyto.dpr_cap === 2;

// 4. Bitemporal replay isolation & before/after diff
const sampleEvents = [
  { event_id: "E1", event_date: "2026-10-01", ingested_date: "2026-10-05", event_state: "OBSERVED_EVENT" },
  { event_id: "E2", event_date: "2026-10-10", ingested_date: "2026-10-29", event_state: "DISPUTED_EVENT" },
  { event_id: "E3", event_date: "2026-12-31", ingested_date: "2026-10-01", event_state: "SCHEDULED_EVENT" },
  { event_id: "E4", event_date: "", ingested_date: "2026-10-12", event_state: "MISSING_RECORD" },
];
const rep1 = computeBitemporalReplayState(sampleEvents, "2026-10-15");
const rep2 = computeBitemporalReplayState(sampleEvents, "2026-11-01", "2026-10-15");
const bitemporalOk =
  rep1.visible_event_count === 1 &&
  rep1.late_ingested_held_count === 1 &&
  rep1.future_scheduled_count === 1 &&
  rep1.unresolved_count === 1 &&
  rep2.visible_event_count === 2 &&
  rep2.diff.added_event_ids.length === 1 &&
  rep2.diff.added_event_ids[0] === "E2";

// 5. Event-driven intelligence receipt verification
const digestOk = "a".repeat(64);
const baseCtx = { expectedOperationId: "op-v18", expectedDiagnosticRef: "diag-v18", lastSequence: 2, liveInferenceAllowed: false, allowSimulatedForTests: false };
const evDetOk = verifyIntelligenceEventReceipt({ operation_id: "op-v18", diagnostic_ref: "diag-v18", stage: "governed_retrieval", activity_state: "DETERMINISTIC_FALLBACK", sequence: 3, receipt_sha256: digestOk, provenance: "DETERMINISTIC_STAGE_RECEIPT" }, baseCtx);
const evStale = verifyIntelligenceEventReceipt({ operation_id: "op-v18", diagnostic_ref: "diag-v18", stage: "governed_retrieval", activity_state: "DETERMINISTIC_FALLBACK", sequence: 2, receipt_sha256: digestOk }, baseCtx);
const evCrossOp = verifyIntelligenceEventReceipt({ operation_id: "op-OTHER", diagnostic_ref: "diag-v18", stage: "governed_retrieval", activity_state: "DETERMINISTIC_FALLBACK", sequence: 3, receipt_sha256: digestOk }, baseCtx);
const evForged = verifyIntelligenceEventReceipt({ operation_id: "op-v18", diagnostic_ref: "diag-v18", stage: "governed_retrieval", activity_state: "DETERMINISTIC_FALLBACK", sequence: 3, receipt_sha256: digestOk, forged: true }, baseCtx);
const evSimLiveBlocked = verifyIntelligenceEventReceipt({ operation_id: "op-v18", diagnostic_ref: "diag-v18", stage: "active_model_and_adapter", activity_state: "INFERENCE_OBSERVED", sequence: 3, receipt_sha256: digestOk, provenance: "SIMULATED_TEST_EVENT" }, baseCtx);
const evLlmLockHold = verifyIntelligenceEventReceipt({ operation_id: "op-v18", diagnostic_ref: "diag-v18", stage: "active_model_and_adapter", activity_state: "INFERENCE_OBSERVED", sequence: 3, receipt_sha256: digestOk, provenance: "GENUINE_MODEL_RECEIPT" }, baseCtx);
const eventChecksOk =
  evDetOk.accepted === true &&
  evDetOk.animate_llm === false &&
  evStale.reason === "STALE_OR_REPLAYED_SEQUENCE" &&
  evCrossOp.reason === "CROSS_OPERATION_EVENT_REJECTED" &&
  evForged.reason === "FORGED_EVENT_REJECTED" &&
  evSimLiveBlocked.reason === "SIMULATED_EVENT_BLOCKED_IN_LIVE_MODE" &&
  evLlmLockHold.reason === "LIVE_INFERENCE_LOCK_HOLD";

// 6. Ghost isolation verification
const ghostOk = verifyGhostIsolation({ ghost_financial_delta_usd: "0.00", confirmed_recovery_usd: "0.00", financial_authority: "NONE" });
const ghostBad = verifyGhostIsolation({ ghost_financial_delta_usd: "125.00", confirmed_recovery_usd: "0.00", financial_authority: "NONE" });
const ghostChecksOk = ghostOk.isolated === true && ghostBad.isolated === false;

// 7. Scale benchmarks (50/150, 150/450, 500/1500)
function buildGraph(targetNodes, targetEdges, groupCount) {
  const groups = [];
  for (let g = 0; g < groupCount; g += 1) {
    groups.push({ id: `grp:${String(g).padStart(3, "0")}`, label: `District ${g}`, parent: g === 0 ? null : "grp:000" });
  }
  const leafCount = Math.max(1, targetNodes - groupCount);
  const nodes = [];
  for (let i = 0; i < leafCount; i += 1) {
    nodes.push({
      id: `node:${String(i).padStart(4, "0")}`,
      label: `Entity ${i}`,
      group: `grp:${String(i % groupCount).padStart(3, "0")}`,
      kind: i % 5 === 0 ? "finding" : "module",
      layer: ["intake", "audit", "gate", "surface"][i % 4],
      observation_class: "OBSERVED_ARTIFACT",
    });
  }
  const edges = [];
  const seen = new Set();
  let eid = 0;
  outer: for (let step = 1; step < leafCount; step += 1) {
    for (let i = 0; i < leafCount; i += 1) {
      if (edges.length >= targetEdges) break outer;
      const j = (i + step) % leafCount;
      if (i === j) continue;
      const key = `${i}->${j}`;
      if (seen.has(key)) continue;
      seen.add(key);
      edges.push({
        id: `edge:${String(eid++).padStart(5, "0")}`,
        source: nodes[i].id,
        target: nodes[j].id,
        relation: step === 1 ? "PIPELINE_FLOW" : "DEPENDS_ON",
        evidence_class: eid % 4 === 0 ? "inferred" : "observed",
      });
    }
  }
  return { groups, nodes, edges };
}

function pct(arr, p) {
  if (!arr.length) return 0;
  const s = [...arr].sort((a, b) => a - b);
  const idx = Math.min(s.length - 1, Math.max(0, Math.ceil((p / 100) * s.length) - 1));
  return Math.round(s[idx] * 100) / 100;
}

const benchmarkTiers = [
  { label: "50_150", nodes: 50, edges: 150, groups: 5, runs: 3 },
  { label: "150_450", nodes: 150, edges: 450, groups: 9, runs: 3 },
  { label: "500_1500", nodes: 500, edges: 1500, groups: 12, runs: 2 },
];

const benchmarks = {};
for (const tier of benchmarkTiers) {
  const g = buildGraph(tier.nodes, tier.edges, tier.groups);
  const elkTimes = [];
  const cytoTimes = [];
  const fbTimes = [];
  let elkLayoutSha = null;
  let positionedCount = 0;
  let cytoNodes = 0;
  let cytoEdges = 0;

  for (let r = 0; r < tier.runs; r += 1) {
    const t0 = performance.now();
    const elkRes = await runOmnivisionLayout(g, { ELK, direction: "RIGHT" });
    elkTimes.push(performance.now() - t0);
    if (!elkLayoutSha) {
      elkLayoutSha = crypto.createHash("sha256").update(JSON.stringify(elkRes.nodes)).digest("hex");
      positionedCount = elkRes.positioned_count;
    }

    const t1 = performance.now();
    const fbRes = await runOmnivisionLayout(g, {});
    fbTimes.push(performance.now() - t1);
    if (fbRes.engine !== "CANVAS2D_FALLBACK") throw new Error("Fallback engine mismatch");

    const t2 = performance.now();
    const cy = createImperiumGraphController(g, { cytoscape, headless: true });
    cytoTimes.push(performance.now() - t2);
    cytoNodes = cy.nodeCount();
    cytoEdges = cy.edgeCount();
    cy.destroy();
  }

  benchmarks[tier.label] = {
    source_groups: g.groups.length,
    source_leaf_nodes: g.nodes.length,
    source_total_incl_groups: g.groups.length + g.nodes.length,
    source_edges: g.edges.length,
    sample_count: tier.runs,
    elk_positioned_count: positionedCount,
    elk_layout_sha256: elkLayoutSha,
    elk_p50_ms: pct(elkTimes, 50),
    elk_p95_ms: pct(elkTimes, 95),
    canvas2d_fallback_p50_ms: pct(fbTimes, 50),
    canvas2d_fallback_p95_ms: pct(fbTimes, 95),
    cytoscape_init_p50_ms: pct(cytoTimes, 50),
    cytoscape_init_p95_ms: pct(cytoTimes, 95),
    cytoscape_nodes: cytoNodes,
    cytoscape_edges: cytoEdges,
  };
}

// 8. Over-budget cap check
const gOver = buildGraph(770, 2200, 20);
const overBudget = applyGraphResourceBudget(gOver);
const overCapOk =
  overBudget.budget.visible_total_incl_groups <= MAX_VISIBLE_NODES &&
  overBudget.budget.visible_edges <= MAX_VISIBLE_EDGES &&
  overBudget.budget.cap_applied === true;

const allChecksPassed =
  contrast.all_pass &&
  dprCheck &&
  cameraClampedOk &&
  tiersOk &&
  singleSourceOk &&
  declutterOk &&
  fallbackChecksOk &&
  bitemporalOk &&
  eventChecksOk &&
  ghostChecksOk &&
  overCapOk;

const receipt = {
  schema: "valexii.surface.v18_imperium_node_receipt.v1",
  contract_schema: CANONICAL_SCENE_CONTRACT_SCHEMA,
  node_version: process.version,
  browser_status: "BROWSER_UNOBSERVED",
  vendor_verified: vendorVerified,
  checks: {
    wcag_aa_contrast_all_6: contrast.all_pass,
    dpr_clamp_le_2: dprCheck,
    camera_bounds_clamped: cameraClampedOk,
    semantic_zoom_tiers: tiersOk,
    single_source_projection: singleSourceOk,
    label_decluttering: declutterOk,
    renderer_fallbacks_all_ok: fallbackChecksOk,
    bitemporal_no_future_leakage_and_diff: bitemporalOk,
    intelligence_event_receipt_guards: eventChecksOk,
    ghost_financial_isolation: ghostChecksOk,
    over_500_1500_cap_enforced: overCapOk,
  },
  contrast_audit: contrast,
  dormant_model_catalog_count: DORMANT_MODEL_CATALOG.length,
  fallback_receipts: {
    context_lost: fbContextLost,
    software_renderer: fbSoftware,
    ram_breaker: fbRam,
    threejs_hold: fbThreeHold,
    cytoscape_selected: selCyto,
  },
  event_verification_receipts: {
    deterministic_ok: evDetOk,
    stale_rejected: evStale,
    cross_op_rejected: evCrossOp,
    forged_rejected: evForged,
    simulated_blocked_live: evSimLiveBlocked,
    llm_lock_hold: evLlmLockHold,
  },
  benchmarks,
  over_budget_cap: overBudget.budget,
  memory: {
    rss_mib: Math.round((process.memoryUsage().rss / (1024 * 1024)) * 100) / 100,
    peak_rss_mib: Math.round(((process.resourceUsage().maxRSS * 1024) / (1024 * 1024)) * 100) / 100,
  },
  canonical_spec: buildCanonicalSceneContractSpec(),
  all_checks_passed: allChecksPassed,
};

console.log(JSON.stringify(receipt, null, 2));
if (!allChecksPassed) {
  process.exitCode = 1;
}
