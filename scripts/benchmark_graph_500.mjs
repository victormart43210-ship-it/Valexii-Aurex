/**
 * Mandatory Proof-Gate 2: 500-node hierarchical graph scale, resource budget,
 * preset validation, and >500-node cap enforcement benchmark (real ELK + Cytoscape).
 *
 * Uses ONLY local verified vendor assets:
 *   - vendor/cytoscape.min.js (3.35.1, MIT)
 *   - vendor/elk.bundled.js (0.12.2, EPL-2.0 OR GPL-3.0-or-later)
 *
 * Honest scope: verifies real Node execution. Does NOT claim browser rendering.
 * Keeps BROWSER_UNOBSERVED explicitly.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");

// Verify vendor manifest hashes before execution
const manifest = JSON.parse(fs.readFileSync(path.join(repoRoot, "vendor/VERIFIED_VENDOR_MANIFEST.json"), "utf8"));
const vendorChecks = {};
for (const entry of manifest.entries) {
  const full = path.join(repoRoot, "vendor", entry.filename);
  const raw = fs.readFileSync(full);
  const sha = crypto.createHash("sha256").update(raw).digest("hex");
  if (sha !== entry.sha256 || raw.length !== entry.bytes) {
    throw new Error(`VENDOR_TAMPER_DETECTED: ${entry.filename}`);
  }
  vendorChecks[entry.id] = { version: entry.version, sha256: sha, bytes: raw.length, license: entry.spdx_license, verified: true };
}

const engineUrl = pathToFileURL(path.join(repoRoot, "dispater-web/imperium-graph-engine.mjs")).href;
const {
  MAX_VISIBLE_NODES,
  MAX_VISIBLE_EDGES,
  EDGE_BUDGET_RATIONALE,
  applyGraphResourceBudget,
  runOmnivisionLayout,
  createImperiumGraphController,
} = await import(engineUrl);

const cytoscape = require(path.join(repoRoot, "vendor/cytoscape.min.js"));
const ELK = require(path.join(repoRoot, "vendor/elk.bundled.js"));

function buildSyntheticHierarchicalGraph(leafCount, groupCount, extraEdgesPerNode = 1) {
  const groups = [];
  for (let g = 0; g < groupCount; g += 1) {
    groups.push({
      id: `grp:${String(g).padStart(3, "0")}`,
      label: `Group ${g}`,
      parent: g === 0 ? null : `grp:${String(Math.floor((g - 1) / 3)).padStart(3, "0")}`,
    });
  }
  const nodes = [];
  for (let i = 0; i < leafCount; i += 1) {
    const gid = `grp:${String(i % groupCount).padStart(3, "0")}`;
    nodes.push({
      id: `node:${String(i).padStart(4, "0")}`,
      label: `Entity ${i}`,
      group: gid,
      kind: i % 5 === 0 ? "finding" : "module",
      layer: ["intake", "audit", "gate", "surface"][i % 4],
      observation_class: "OBSERVED_ARTIFACT",
    });
  }
  const edges = [];
  let eid = 0;
  for (let i = 0; i < leafCount - 1; i += 1) {
    edges.push({
      id: `edge:${String(eid++).padStart(5, "0")}`,
      source: nodes[i].id,
      target: nodes[i + 1].id,
      relation: "PIPELINE_FLOW",
      evidence_class: i % 4 === 0 ? "inferred" : "observed",
    });
    for (let k = 1; k <= extraEdgesPerNode; k += 1) {
      const tgt = (i + 7 * k) % leafCount;
      if (tgt !== i) {
        edges.push({
          id: `edge:${String(eid++).padStart(5, "0")}`,
          source: nodes[i].id,
          target: nodes[tgt].id,
          relation: "DEPENDS_ON",
          evidence_class: "observed",
        });
      }
    }
  }
  return { groups, nodes, edges };
}

function allCoordsFinite(nodes) {
  return nodes.every(
    (n) =>
      Number.isFinite(n.x) &&
      Number.isFinite(n.y) &&
      Number.isFinite(n.width) &&
      Number.isFinite(n.height)
  );
}

// 1. Exact 500 total visible nodes (12 compound groups + 488 leaves = 500 total)
const g500 = buildSyntheticHierarchicalGraph(488, 12, 1);
const tElk0 = performance.now();
const elk1 = await runOmnivisionLayout(g500, { ELK, direction: "RIGHT" });
const elk1Ms = Math.round((performance.now() - tElk0) * 100) / 100;

const tElk1 = performance.now();
const elk2 = await runOmnivisionLayout(g500, { ELK, direction: "RIGHT" });
const elk2Ms = Math.round((performance.now() - tElk1) * 100) / 100;

const sha1 = crypto.createHash("sha256").update(JSON.stringify(elk1.nodes)).digest("hex");
const sha2 = crypto.createHash("sha256").update(JSON.stringify(elk2.nodes)).digest("hex");
const deterministicMatch = sha1 === sha2;

// Collapse & expansion behavior
const elkCollapsed = await runOmnivisionLayout(g500, { ELK, collapsedGroups: ["grp:001", "grp:002"], direction: "RIGHT" });

// Preset layout reconstruction (valid, stale, malformed, non-finite)
const validPreset = { cache_key: elk1.cache_key, nodes: elk1.nodes };
const presetValidRes = await runOmnivisionLayout(g500, { ELK, preset: validPreset, direction: "RIGHT" });

const stalePreset = { cache_key: "preset:stale:0:0", nodes: elk1.nodes };
const presetStaleFb = await runOmnivisionLayout(g500, { preset: stalePreset, rendererVersion: "elkjs@0.12.2", direction: "RIGHT" });

const nanPreset = {
  cache_key: elk1.cache_key,
  nodes: elk1.nodes.map((n, i) => (i === 0 ? { ...n, x: Number.NaN } : n)),
};
const presetNanFb = await runOmnivisionLayout(g500, { preset: nanPreset, rendererVersion: "elkjs@0.12.2", direction: "RIGHT" });

const malformedPreset = { cache_key: elk1.cache_key, nodes: "bad" };
const presetMalFb = await runOmnivisionLayout(g500, { preset: malformedPreset, rendererVersion: "elkjs@0.12.2", direction: "RIGHT" });

// Cytoscape 500-node initialization
const tCy0 = performance.now();
const cy = createImperiumGraphController(g500, { cytoscape, headless: true });
const cyInitMs = Math.round((performance.now() - tCy0) * 100) / 100;
const cyNodes = cy.nodeCount();
const cyEdges = cy.edgeCount();
const cyObs = cy.filterEvidenceClass("observed");
const cyInf = cy.filterEvidenceClass("inferred");
const cyDetailOk = Boolean(cy.getEvidenceDetail("node:0000")?.id === "node:0000");
cy.destroy();

// 2. Oversized graph (>500 nodes: 750 leaves + 20 groups = 770 total, ~2200 edges)
// Verify cap BEFORE passing to renderers, and verify repeated expansion cannot bypass cap.
const gOver = buildSyntheticHierarchicalGraph(750, 20, 2);
const b1 = applyGraphResourceBudget(gOver, { collapsedGroups: ["grp:001"] });
const b2 = applyGraphResourceBudget(gOver, { collapsedGroups: [] }); // attempt full expansion
const cyOver = createImperiumGraphController(gOver, { cytoscape, headless: true, collapsedGroups: [] });
const cyOverNodes = cyOver.nodeCount();
const cyOverEdges = cyOver.edgeCount();
cyOver.destroy();

const peakRssMiB = Math.round((process.memoryUsage().rss / (1024 * 1024)) * 100) / 100;
const maxRssBytes = process.resourceUsage().maxRSS * 1024;
const maxRssMiB = Math.round((maxRssBytes / (1024 * 1024)) * 100) / 100;

const checksPassed =
  elk1.upstream_executed &&
  deterministicMatch &&
  allCoordsFinite(elk1.nodes) &&
  elk1.budget.visible_total_incl_groups <= MAX_VISIBLE_NODES &&
  elkCollapsed.positioned_count < elk1.positioned_count &&
  presetValidRes.preset_used === true &&
  presetValidRes.engine === "PRESET_CACHED_VERIFIED" &&
  presetStaleFb.preset_used === false &&
  presetStaleFb.preset_rejection_reason === "STALE_PRESET_KEY" &&
  presetNanFb.preset_used === false &&
  presetNanFb.preset_rejection_reason === "NON_FINITE_OR_OUT_OF_BOUNDS_COORDINATE" &&
  presetMalFb.preset_used === false &&
  presetMalFb.preset_rejection_reason === "MISSING_PRESET_NODES" &&
  cy.upstream_executed &&
  cyNodes === 488 &&
  cyDetailOk &&
  b2.budget.visible_total_incl_groups <= MAX_VISIBLE_NODES &&
  b2.budget.omitted_node_count > 0 &&
  b2.budget.cap_applied === true &&
  cyOverNodes <= MAX_VISIBLE_NODES &&
  cyOverEdges <= MAX_VISIBLE_EDGES;

const receipt = {
  schema: "valexii.surface.graph_500_benchmark.v1",
  node_version: process.version,
  vendor_verified: vendorChecks,
  hard_limits: {
    max_visible_nodes_incl_groups: MAX_VISIBLE_NODES,
    max_visible_edges: MAX_VISIBLE_EDGES,
    edge_budget_rationale: EDGE_BUDGET_RATIONALE,
  },
  graph_500_run: {
    source_groups: g500.groups.length,
    source_leaf_nodes: g500.nodes.length,
    source_edges: g500.edges.length,
    elk_positioned_count: elk1.positioned_count,
    elk_collapsed_positioned_count: elkCollapsed.positioned_count,
    elk_run1_ms: elk1Ms,
    elk_run2_ms: elk2Ms,
    elk_deterministic_match: deterministicMatch,
    elk_layout_sha256: sha1,
    elk_all_coords_finite: allCoordsFinite(elk1.nodes),
    elk_canvas_size: { width: elk1.width, height: elk1.height },
    cytoscape_init_ms: cyInitMs,
    cytoscape_nodes: cyNodes,
    cytoscape_edges: cyEdges,
    cytoscape_observed_edges: cyObs,
    cytoscape_inferred_edges: cyInf,
    cytoscape_entity_identity_ok: cyDetailOk,
  },
  preset_validation: {
    valid_preset_engine: presetValidRes.engine,
    valid_preset_used: presetValidRes.preset_used,
    stale_preset_reason: presetStaleFb.preset_rejection_reason,
    nan_preset_reason: presetNanFb.preset_rejection_reason,
    malformed_preset_reason: presetMalFb.preset_rejection_reason,
  },
  oversized_graph_cap_enforcement: {
    source_groups: gOver.groups.length,
    source_leaf_nodes: gOver.nodes.length,
    source_total_incl_groups: gOver.groups.length + gOver.nodes.length,
    source_edges: gOver.edges.length,
    collapsed_visible_total: b1.budget.visible_total_incl_groups,
    expanded_visible_total: b2.budget.visible_total_incl_groups,
    expanded_visible_edges: b2.budget.visible_edges,
    omitted_node_count: b2.budget.omitted_node_count,
    omitted_edge_count: b2.budget.omitted_edge_count,
    collapsed_for_budget_count: b2.budget.collapsed_for_budget.length,
    cap_applied: b2.budget.cap_applied,
    cytoscape_enforced_nodes: cyOverNodes,
    cytoscape_enforced_edges: cyOverEdges,
    cap_bypass_prevented: b2.budget.visible_total_incl_groups <= MAX_VISIBLE_NODES && cyOverNodes <= MAX_VISIBLE_NODES,
  },
  memory: {
    current_rss_mib: peakRssMiB,
    peak_rss_mib: maxRssMiB,
  },
  browser_verification: "BROWSER_UNOBSERVED",
  all_checks_passed: checksPassed,
};

console.log(JSON.stringify(receipt, null, 2));
if (!checksPassed) {
  process.exitCode = 1;
}
