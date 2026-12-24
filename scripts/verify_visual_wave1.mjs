/**
 * Node-based functional verification harness for Track B (ELK.js + Cytoscape.js).
 *
 * Reads a graph projection JSON path passed as argv[2] (or uses a built-in
 * bounded synthetic projection when omitted) and prints a machine-readable JSON
 * verification receipt.
 *
 * Honest scope: verifies real upstream JS graph/layout execution in Node.
 * Does NOT claim browser rendering (BROWSER_UNOBSERVED when no browser exists).
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");

const engineUrl = pathToFileURL(path.join(repoRoot, "dispater-web/imperium-graph-engine.mjs")).href;
const { runOmnivisionLayout, createImperiumGraphController } = await import(engineUrl);

const cytoscape = require(path.join(repoRoot, "vendor/cytoscape.min.js"));
const ELK = require(path.join(repoRoot, "vendor/elk.bundled.js"));

const inputPath = process.argv[2];
const projection = inputPath
  ? JSON.parse(fs.readFileSync(inputPath, "utf8"))
  : {
      groups: [
        { id: "grp:valexii", label: "VALEXII", parent: null },
        { id: "grp:dispater", label: "DISPATER", parent: "grp:valexii" },
        { id: "grp:scope:runtime", label: "runtime", parent: "grp:dispater" },
      ],
      nodes: [
        { id: "layer:intake", label: "INTAKE", group: "grp:scope:runtime", kind: "architecture_layer", layer: "intake" },
        { id: "layer:audit", label: "AUDIT", group: "grp:scope:runtime", kind: "architecture_layer", layer: "audit" },
        { id: "layer:gate", label: "GATE", group: "grp:scope:runtime", kind: "architecture_layer", layer: "gate" },
        { id: "layer:surface", label: "SURFACE", group: "grp:scope:runtime", kind: "architecture_layer", layer: "surface" },
      ],
      edges: [
        { id: "e1", source: "layer:intake", target: "layer:audit", relation: "PIPELINE_FLOW", evidence_class: "observed" },
        { id: "e2", source: "layer:audit", target: "layer:gate", relation: "PIPELINE_FLOW", evidence_class: "observed" },
        { id: "e3", source: "layer:gate", target: "layer:surface", relation: "PIPELINE_FLOW", evidence_class: "inferred" },
      ],
    };

// 1. Real ELK layout execution (expanded)
const elkRun1 = await runOmnivisionLayout(projection, { ELK, direction: "RIGHT" });
const elkRun2 = await runOmnivisionLayout(projection, { ELK, direction: "RIGHT" });
const digest1 = crypto.createHash("sha256").update(JSON.stringify(elkRun1.nodes)).digest("hex");
const digest2 = crypto.createHash("sha256").update(JSON.stringify(elkRun2.nodes)).digest("hex");

// 2. Real ELK collapse/expand group check
const elkCollapsed = await runOmnivisionLayout(projection, {
  ELK,
  collapsedGroups: ["grp:capabilities"],
  direction: "RIGHT",
});

// 3. Missing-vendor fallback check
const elkFallback = await runOmnivisionLayout(projection, {});

// 4. Real Cytoscape graph operations
const ctrl = createImperiumGraphController(projection, { cytoscape, headless: true });
const downstream = ctrl.inspectDownstream("layer:intake");
const upstream = ctrl.inspectUpstream("layer:surface");
const isolated = ctrl.isolateComponent("layer:audit");
const pathRes = ctrl.shortestPath("layer:intake", "layer:surface");
const obsCount = ctrl.filterEvidenceClass("observed");
const infCount = ctrl.filterEvidenceClass("inferred");
const detail = ctrl.getEvidenceDetail("layer:audit");
const nCount = ctrl.nodeCount();
const eCount = ctrl.edgeCount();
ctrl.destroy();

// 5. Missing-vendor Cytoscape fallback
const ctrlFb = createImperiumGraphController(projection, {});

// Assertions
if (!elkRun1.upstream_executed || elkRun1.positioned_count < 4) {
  throw new Error("ELK layout failed to execute");
}
if (digest1 !== digest2) {
  throw new Error("ELK layout is not deterministic across repeated runs");
}
if (!elkFallback.engine || elkFallback.engine !== "CANVAS2D_FALLBACK" || elkFallback.upstream_executed !== false) {
  throw new Error("ELK missing-vendor fallback failed");
}
if (!ctrl.upstream_executed || nCount < 4 || eCount < 3) {
  throw new Error("Cytoscape graph engine failed");
}
if (!downstream.includes("layer:audit") || !downstream.includes("layer:gate")) {
  throw new Error("Cytoscape downstream traversal unexpected: " + JSON.stringify(downstream));
}
if (!upstream.includes("layer:intake")) {
  throw new Error("Cytoscape upstream traversal unexpected: " + JSON.stringify(upstream));
}
if (pathRes.length < 4) {
  throw new Error("Cytoscape shortestPath failed: " + JSON.stringify(pathRes));
}
if (ctrlFb.engine !== "CANVAS2D_FALLBACK" || ctrlFb.upstream_executed !== false) {
  throw new Error("Cytoscape missing-vendor fallback failed");
}

const receipt = {
  schema: "valexii.surface.visual_wave1_node_receipt.v1",
  node_version: process.version,
  qualification_labels: [
    "UPSTREAM_RUNTIME_VERIFIED",
    "FUNCTIONAL_GRAPH_ENGINE_VERIFIED",
    "BROWSER_UNOBSERVED",
  ],
  elkjs: {
    engine: elkRun1.engine,
    upstream_executed: elkRun1.upstream_executed,
    positioned_count: elkRun1.positioned_count,
    collapsed_positioned_count: elkCollapsed.positioned_count,
    deterministic_match: digest1 === digest2,
    layout_nodes_sha256: digest1,
    canvas_width: elkRun1.width,
    canvas_height: elkRun1.height,
    fallback_engine: elkFallback.engine,
  },
  cytoscape: {
    engine: ctrl.engine,
    version: cytoscape.version,
    upstream_executed: ctrl.upstream_executed,
    node_count: nCount,
    edge_count: eCount,
    observed_edges: obsCount,
    inferred_edges: infCount,
    downstream_from_intake: downstream,
    upstream_from_surface: upstream,
    isolated_audit_nodes: isolated.nodes.length,
    shortest_path_intake_to_surface: pathRes,
    audit_detail_ok: Boolean(detail && detail.id === "layer:audit"),
    fallback_engine: ctrlFb.engine,
  },
};

console.log(JSON.stringify(receipt, null, 2));
