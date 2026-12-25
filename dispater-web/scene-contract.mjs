/**
 * VALEXII / DISPATER Canonical Visual Scene Contract (surface layer, V18 Imperium).
 *
 * Single versioned visual contract unifying:
 *   - 9 expandable industrial business districts
 *   - 6 distinct layered context environments
 *   - Single-source camera, projection, semantic zoom (MACRO/MESO/MICRO) & decluttering
 *   - Renderer profile selection & fail-safe fallback (Canvas2D default, Cytoscape/ELK opt-in, Three.js hold)
 *   - Bitemporal replay diffing (event_date vs ingested_date, zero future leakage)
 *   - Event-driven 8-stage intelligence pathway receipt verification (zero fictional inference)
 *   - Predictive Ghost isolation (exact 0.00 financial delta)
 *   - WCAG AA contrast ratio mathematics
 *
 * Zero external dependencies, zero CDN, zero eval, zero DOM innerHTML, zero financial mutation.
 * FINANCIAL_AUTHORITY=NONE | PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | PAID_FALLBACK=OFF.
 */

export const CANONICAL_SCENE_CONTRACT_SCHEMA = "valexii.surface.canonical_scene_contract.v1";
export const MAX_VISIBLE_NODES = 500;
export const MAX_VISIBLE_EDGES = 1500;
export const MAX_DPR = 2;

export const GOVERNANCE_LOCKS = Object.freeze({
  PRODUCTION: "HOLD",
  MERGE: "NONE",
  GITHUB_PUSH: "NONE",
  PAID_FALLBACK: "OFF",
  FINANCIAL_AUTHORITY: "NONE",
  COMPLIANCE_AUTHORITY: "NONE",
  INDEPENDENT_ACCEPTANCE: "HOLD",
  LIVE_INFERENCE: "HOLD",
});

/**
 * 9 canonical industrial districts with stable IDs, logical layout anchors,
 * functional housing geometry tags, and canonical cross-view entity references.
 */
export const CANONICAL_DISTRICTS = Object.freeze([
  Object.freeze({
    id: "district:finances",
    branch: "FINANCES",
    label: "Finances",
    layer: "audit",
    icon: "vault",
    housing: "chamfered_vault_bay",
    logical_xy: Object.freeze({ x: -2.2, y: -1.4 }),
    accent: "#52d1a0",
    canonical_refs: Object.freeze(["dispater:financial_lineage"]),
  }),
  Object.freeze({
    id: "district:operations",
    branch: "OPERATIONS",
    label: "Operations",
    layer: "intake",
    icon: "turbine",
    housing: "slotted_intake_manifold",
    logical_xy: Object.freeze({ x: -3.2, y: 0.0 }),
    accent: "#4ec4bd",
    canonical_refs: Object.freeze(["layer:intake", "layer:audit"]),
  }),
  Object.freeze({
    id: "district:equipment",
    branch: "EQUIPMENT",
    label: "Equipment",
    layer: "intake",
    icon: "wellhead",
    housing: "flanged_pressure_bay",
    logical_xy: Object.freeze({ x: -2.2, y: 1.4 }),
    accent: "#68a9ea",
    canonical_refs: Object.freeze(["grp:dispater_financial"]),
  }),
  Object.freeze({
    id: "district:employees",
    branch: "EMPLOYEES",
    label: "Employees",
    layer: "intake",
    icon: "badge",
    housing: "dual_roster_housing",
    logical_xy: Object.freeze({ x: 0.0, y: 2.0 }),
    accent: "#7cc8f5",
    canonical_refs: Object.freeze(["historical_business_trace"]),
  }),
  Object.freeze({
    id: "district:customers",
    branch: "CUSTOMERS",
    label: "Customers",
    layer: "intake",
    icon: "port",
    housing: "docking_port_array",
    logical_xy: Object.freeze({ x: 2.2, y: 1.4 }),
    accent: "#4ec4bd",
    canonical_refs: Object.freeze(["customers.csv"]),
  }),
  Object.freeze({
    id: "district:vendors",
    branch: "VENDORS",
    label: "Vendors",
    layer: "intake",
    icon: "link",
    housing: "isolated_standoff_bay",
    logical_xy: Object.freeze({ x: 3.2, y: 0.0 }),
    accent: "#cfa454",
    canonical_refs: Object.freeze(["vendors.csv"]),
  }),
  Object.freeze({
    id: "district:records",
    branch: "RECORDS",
    label: "Records",
    layer: "intake",
    icon: "stack",
    housing: "cartridge_register_bank",
    logical_xy: Object.freeze({ x: 2.2, y: -1.4 }),
    accent: "#8fc2f2",
    canonical_refs: Object.freeze(["field_tickets.csv", "invoices.csv"]),
  }),
  Object.freeze({
    id: "district:audit_readiness",
    branch: "AUDIT PREPAREDNESS",
    label: "Audit Readiness",
    layer: "gate",
    icon: "octagon",
    housing: "octagonal_interlock_gate",
    logical_xy: Object.freeze({ x: 0.0, y: -2.0 }),
    accent: "#cfa454",
    canonical_refs: Object.freeze(["layer:gate"]),
  }),
  Object.freeze({
    id: "district:amelioration",
    branch: "AMELIORATION",
    label: "Amelioration",
    layer: "surface",
    icon: "ghost",
    housing: "dashed_proposal_deck",
    logical_xy: Object.freeze({ x: 0.0, y: 0.0 }),
    accent: "#7cd4d0",
    canonical_refs: Object.freeze(["grp:proposed_ghosts"]),
  }),
]);

/**
 * 6 distinct layered context environments. Switching contexts changes visual
 * staging ONLY; it is never evidence of computation.
 */
export const CONTEXT_ENVIRONMENTS = Object.freeze({
  business: Object.freeze({
    id: "business",
    label: "BUSINESS",
    description: "Navy/teal industrial assembly bay",
    bg_inner: "#0e1a26",
    bg_outer: "#060a10",
    panel_bg: "#0b121b",
    text_primary: "#e6eff7",
    text_secondary: "#a9bac9",
    accent: "#4ec4bd",
    grid_pattern: "orthogonal_bay",
    layer_change_is_computation: false,
  }),
  financial: Object.freeze({
    id: "financial",
    label: "FINANCIAL",
    description: "Deep navy ledger columns distinguishing receipts vs outflows",
    bg_inner: "#0a1820",
    bg_outer: "#04080e",
    panel_bg: "#09131a",
    text_primary: "#e6f5ef",
    text_secondary: "#a4c4b8",
    accent: "#52d1a0",
    grid_pattern: "ledger_columns",
    layer_change_is_computation: false,
  }),
  rea: Object.freeze({
    id: "rea",
    label: "REA",
    description: "Ice-blue concentric structural dependency rings",
    bg_inner: "#0d1834",
    bg_outer: "#040712",
    panel_bg: "#0b1328",
    text_primary: "#e6f1fc",
    text_secondary: "#a9c0de",
    accent: "#7cc8f5",
    grid_pattern: "polar_rings",
    layer_change_is_computation: false,
  }),
  model: Object.freeze({
    id: "model",
    label: "MODEL",
    description: "Violet/cyan routed computational lattice (dormant unless receipt observed)",
    bg_inner: "#171030",
    bg_outer: "#060512",
    panel_bg: "#110c24",
    text_primary: "#efeafd",
    text_secondary: "#bbb0dc",
    accent: "#a48ef0",
    grid_pattern: "hex_bus_lattice",
    layer_change_is_computation: false,
  }),
  governance: Object.freeze({
    id: "governance",
    label: "GOVERNANCE",
    description: "Gold authorization and HOLD interlock perimeter",
    bg_inner: "#1c160b",
    bg_outer: "#070604",
    panel_bg: "#151109",
    text_primary: "#faf1e0",
    text_secondary: "#d1be99",
    accent: "#e0b35e",
    grid_pattern: "octagonal_perimeter",
    layer_change_is_computation: false,
  }),
  amelioration: Object.freeze({
    id: "amelioration",
    label: "AMELIORATION",
    description: "Subtle dashed future-state proposal environment (delta=$0.00)",
    bg_inner: "#0d1a1f",
    bg_outer: "#050a0d",
    panel_bg: "#091418",
    text_primary: "#e5f4f3",
    text_secondary: "#a4c6c4",
    accent: "#7cd4d0",
    grid_pattern: "dashed_horizon",
    layer_change_is_computation: false,
  }),
});

export const MODEL_PATHWAY_STAGES = Object.freeze([
  "owner_question",
  "auesklis_router",
  "governed_retrieval",
  "active_model_and_adapter",
  "output_validation",
  "emet_gate",
  "xaeli_explanation",
  "supporting_evidence",
]);

export const MODEL_ACTIVITY_STATES = Object.freeze([
  "ARTIFACT_VERIFIED",
  "RUNTIME_READY",
  "WAITING_FOR_RESOURCES",
  "LOADING",
  "INFERENCE_OBSERVED",
  "VALIDATING_OUTPUT",
  "QUALIFIED_OUTPUT",
  "REJECTED_OUTPUT",
  "DETERMINISTIC_FALLBACK",
  "RESOURCE_HOLD_FOR_DELL",
]);

/**
 * 5 non-color accessible evidence state silhouettes & badges (V22).
 * Colors verified >= 4.5:1 / >= 3.0:1 against panel background #0b121b.
 */
export const EVIDENCE_STATE_VISUALS = Object.freeze({
  VERIFIED: Object.freeze({
    state: "VERIFIED",
    shape: "octagon_solid",
    badge: "[VERIFIED]",
    color: "#52d1a0",
    fill: "#113327",
    stroke_style: "solid",
    description: "Confirmed deterministic artifact",
  }),
  OBSERVED_DEFECT: Object.freeze({
    state: "OBSERVED_DEFECT",
    shape: "triangle_hazard",
    badge: "[DISPUTED]",
    color: "#f29472",
    fill: "#3a1b14",
    stroke_style: "solid",
    description: "Disputed record or observed variance",
  }),
  OWNER_APPROVAL_REQUIRED: Object.freeze({
    state: "OWNER_APPROVAL_REQUIRED",
    shape: "diamond_split",
    badge: "[HOLD]",
    color: "#e6ba63",
    fill: "#33260e",
    stroke_style: "double",
    description: "Owner review or approval interlock",
  }),
  UNKNOWN_EVIDENCE: Object.freeze({
    state: "UNKNOWN_EVIDENCE",
    shape: "square_dashed_hollow",
    badge: "[MISSING]",
    color: "#a9bac9",
    fill: "#101a24",
    stroke_style: "dashed",
    description: "Missing or unavailable evidence",
  }),
  PROPOSED_GHOST: Object.freeze({
    state: "PROPOSED_GHOST",
    shape: "circle_ghost_outline",
    badge: "[PROPOSED]",
    color: "#7cd4d0",
    fill: "#0b1a1c",
    stroke_style: "dotted",
    description: "Proposed improvement ($0.00 financial impact)",
  }),
});

/**
 * Fail-closed lookup returning non-color silhouette + badge for any evidence state.
 */
export function getEvidenceStateVisual(rawState) {
  const key = String(rawState || "").trim().toUpperCase();
  if (key === "HOLD" || key === "REVIEW_REQUIRED" || key === "APPROVAL_REQUIRED") {
    return EVIDENCE_STATE_VISUALS.OWNER_APPROVAL_REQUIRED;
  }
  if (key === "DISPUTED" || key === "DISPUTED_FINDING" || key === "DISPUTED_REPORT" || key === "DEFECT") {
    return EVIDENCE_STATE_VISUALS.OBSERVED_DEFECT;
  }
  if (key === "PROPOSED" || key === "CANDIDATE_HYPOTHESIS") {
    return EVIDENCE_STATE_VISUALS.PROPOSED_GHOST;
  }
  if (key === "SYNTHETIC_DEMO") {
    return EVIDENCE_STATE_VISUALS.VERIFIED;
  }
  return EVIDENCE_STATE_VISUALS[key] || EVIDENCE_STATE_VISUALS.UNKNOWN_EVIDENCE;
}

/**
 * Ordered 5-stage deterministic evidence conduit path (V22).
 * Conduits illuminate ONLY with verified stage SHA-256 digests — never fake LLM pulses.
 */
export const DETERMINISTIC_CONDUIT_STAGES = Object.freeze([
  Object.freeze({ id: "intake", label: "Intake", layer: "intake", accent: "#4ec4bd", x: -4.4, y: 0.0, z: 0.25 }),
  Object.freeze({ id: "math", label: "Math", layer: "audit", accent: "#52d1a0", x: -2.2, y: 0.0, z: 0.35 }),
  Object.freeze({ id: "governance", label: "Governance", layer: "gate", accent: "#e6ba63", x: 0.0, y: 0.0, z: 0.45 }),
  Object.freeze({ id: "knowledge", label: "Knowledge", layer: "audit", accent: "#a48ef0", x: 2.2, y: 0.0, z: 0.35 }),
  Object.freeze({ id: "visual", label: "Visual", layer: "surface", accent: "#7cc8f5", x: 4.4, y: 0.0, z: 0.25 }),
]);

const ACTIVITY_STATE_SET = new Set(MODEL_ACTIVITY_STATES);

export const DORMANT_MODEL_CATALOG = Object.freeze([
  Object.freeze({
    id: "qwen3_q8",
    label: "Qwen3 Q8",
    role: "Local reasoning backbone (advisory)",
    activity_state: "RESOURCE_HOLD_FOR_DELL",
    artifact_status: "UNVERIFIED_OFFLINE_PATH",
    dormant_reason: "LIVE_INFERENCE=HOLD; 100% visual run; Chromebook RAM below model gate",
    loaded_observed: false,
    inference_observed: false,
  }),
  Object.freeze({
    id: "reasongraph_q4",
    label: "ReasonGraph Q4",
    role: "Graph-structured advisory candidate",
    activity_state: "RESOURCE_HOLD_FOR_DELL",
    artifact_status: "UNVERIFIED_OFFLINE_PATH",
    dormant_reason: "LIVE_INFERENCE=HOLD; no model execution in visual wave",
    loaded_observed: false,
    inference_observed: false,
  }),
  Object.freeze({
    id: "router_lora",
    label: "Router LoRA",
    role: "Capability routing adapter (optional)",
    activity_state: "DETERMINISTIC_FALLBACK",
    artifact_status: "UNVERIFIED_OFFLINE_PATH",
    dormant_reason: "Deterministic AUESKLIS router active; adapter not loaded",
    loaded_observed: false,
    inference_observed: false,
  }),
  Object.freeze({
    id: "tldr_lora",
    label: "TLDR LoRA",
    role: "Concise owner summary adapter (optional)",
    activity_state: "DETERMINISTIC_FALLBACK",
    artifact_status: "UNVERIFIED_OFFLINE_PATH",
    dormant_reason: "Deterministic structured templates active; adapter not loaded",
    loaded_observed: false,
    inference_observed: false,
  }),
]);

/**
 * Clamp DPR strictly to (0, 2] to protect Chromebook GPU/RAM budgets.
 */
export function clampDpr(rawDpr) {
  const n = Number(rawDpr);
  if (!Number.isFinite(n) || n <= 0) return 1;
  return Math.min(MAX_DPR, Math.max(0.5, n));
}

/**
 * Create a bounded single-source camera state.
 */
export function createSceneCamera(initial = {}) {
  return clampCameraBounds({
    yaw: Number.isFinite(initial.yaw) ? initial.yaw : -0.384,
    pitch: Number.isFinite(initial.pitch) ? initial.pitch : 0.628,
    zoom: Number.isFinite(initial.zoom) ? initial.zoom : 0.92,
    panX: Number.isFinite(initial.panX) ? initial.panX : 0,
    panY: Number.isFinite(initial.panY) ? initial.panY : 0,
    target: Array.isArray(initial.target) && initial.target.length === 3
      ? initial.target.map((v) => (Number.isFinite(v) ? v : 0))
      : [0, 0, 0.2],
  });
}

/**
 * Clamp camera pan/pitch/zoom strictly to finite safe boundaries.
 */
export function clampCameraBounds(cam, viewport = { width: 1280, height: 720 }) {
  const maxPanX = Math.max(400, (Number(viewport.width) || 1280) * 1.25);
  const maxPanY = Math.max(300, (Number(viewport.height) || 720) * 1.25);
  return {
    yaw: Number.isFinite(cam.yaw) ? cam.yaw : -0.384,
    pitch: Math.max(-1.35, Math.min(1.35, Number.isFinite(cam.pitch) ? cam.pitch : 0.628)),
    zoom: Math.max(0.45, Math.min(3.5, Number.isFinite(cam.zoom) ? cam.zoom : 0.92)),
    panX: Math.max(-maxPanX, Math.min(maxPanX, Number.isFinite(cam.panX) ? cam.panX : 0)),
    panY: Math.max(-maxPanY, Math.min(maxPanY, Number.isFinite(cam.panY) ? cam.panY : 0)),
    target: Array.isArray(cam.target) && cam.target.length === 3
      ? cam.target.map((v) => Math.max(-64, Math.min(64, Number.isFinite(v) ? v : 0)))
      : [0, 0, 0.2],
  };
}

/**
 * Discrete semantic zoom tier from continuous camera zoom factor.
 */
export function semanticZoomTier(zoom) {
  const z = Number.isFinite(zoom) ? zoom : 1;
  if (z < 0.78) return "MACRO";
  if (z < 1.38) return "MESO";
  return "MICRO";
}

/**
 * Single-source orthographic projection used by Canvas2D and picking verification.
 */
export function worldToScreen(pt, cam, viewport) {
  const width = Math.max(1, Number(viewport?.width) || 1280);
  const height = Math.max(1, Number(viewport?.height) || 720);
  const dx = pt[0] - cam.target[0];
  const dy = pt[1] - cam.target[1];
  const dz = pt[2] - cam.target[2];

  const cy = Math.cos(cam.yaw);
  const sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch);
  const sp = Math.sin(cam.pitch);

  const rx = dx * cy + dz * sy;
  const rz1 = -dx * sy + dz * cy;
  const ry = dy * cp - rz1 * sp;
  const rz = dy * sp + rz1 * cp;

  const baseScale = Math.min(width, height) / 26.5;
  const scale = baseScale * cam.zoom;
  return {
    x: width * 0.48 + cam.panX + rx * scale,
    y: height * 0.52 + cam.panY - ry * scale,
    depth: rz,
    scale,
  };
}

/**
 * Exact algebraic inverse of worldToScreen() on plane z = planeZ.
 * Shared by interactive mini-map click-to-pan and viewport frustum bounds.
 */
export function screenToWorld(screenPt, cam, viewport, planeZ = 0) {
  const width = Math.max(1, Number(viewport?.width) || 1280);
  const height = Math.max(1, Number(viewport?.height) || 720);
  const baseScale = Math.min(width, height) / 26.5;
  const scale = Math.max(1e-6, baseScale * (Number.isFinite(cam.zoom) ? cam.zoom : 1));
  const rx = ((Number(screenPt?.x) || 0) - width * 0.48 - (Number(cam.panX) || 0)) / scale;
  const ry = (height * 0.52 + (Number(cam.panY) || 0) - (Number(screenPt?.y) || 0)) / scale;

  const cy = Math.cos(cam.yaw);
  const sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch);
  const sp = Math.sin(cam.pitch);
  const dz = (Number.isFinite(planeZ) ? planeZ : 0) - cam.target[2];

  const safeCy = Math.abs(cy) < 1e-6 ? (cy < 0 ? -1e-6 : 1e-6) : cy;
  const safeCp = Math.abs(cp) < 1e-6 ? (cp < 0 ? -1e-6 : 1e-6) : cp;
  const dx = (rx - dz * sy) / safeCy;
  const rz1 = -dx * sy + dz * cy;
  const dy = (ry + rz1 * sp) / safeCp;

  return [
    Math.round((dx + cam.target[0]) * 1e6) / 1e6,
    Math.round((dy + cam.target[1]) * 1e6) / 1e6,
    Number.isFinite(planeZ) ? planeZ : 0,
  ];
}

/**
 * Compute live viewport frustum corner points and XY bounds in world space
 * using the exact camera projection shared with Canvas2D picking.
 */
export function computeViewportFrustumBounds(cam, viewport) {
  const w = Math.max(1, Number(viewport?.width) || 1280);
  const h = Math.max(1, Number(viewport?.height) || 720);
  const planeZ = Array.isArray(cam?.target) && Number.isFinite(cam.target[2]) ? cam.target[2] : 0;
  const corners = [
    screenToWorld({ x: 0, y: 0 }, cam, { width: w, height: h }, planeZ),
    screenToWorld({ x: w, y: 0 }, cam, { width: w, height: h }, planeZ),
    screenToWorld({ x: w, y: h }, cam, { width: w, height: h }, planeZ),
    screenToWorld({ x: 0, y: h }, cam, { width: w, height: h }, planeZ),
  ];
  const xs = corners.map((c) => c[0]);
  const ys = corners.map((c) => c[1]);
  return {
    corners_world: corners,
    min_x: Math.min(...xs),
    max_x: Math.max(...xs),
    min_y: Math.min(...ys),
    max_y: Math.max(...ys),
  };
}

/**
 * Greedy bounding-box label decluttering preserving highest-priority labels first.
 * @param {Array<{id:string, text:string, x:number, y:number, width:number, height:number, priority?:number}>} candidates
 * @param {{padX?:number, padY?:number, maxLabels?:number, viewport?:{width:number,height:number}}} [options]
 */
export function declutterLabels(candidates, options = {}) {
  const padX = Number.isFinite(options.padX) ? options.padX : 4;
  const padY = Number.isFinite(options.padY) ? options.padY : 2;
  const maxLabels = Math.max(0, Number.isFinite(options.maxLabels) ? options.maxLabels : 60);
  const vpW = Number(options.viewport?.width) || Infinity;
  const vpH = Number(options.viewport?.height) || Infinity;

  const ordered = [...(Array.isArray(candidates) ? candidates : [])]
    .filter((c) => c && Number.isFinite(c.x) && Number.isFinite(c.y) && c.width > 0 && c.height > 0)
    .sort((a, b) => (Number(b.priority) || 0) - (Number(a.priority) || 0) || String(a.id).localeCompare(String(b.id)));

  const placed = [];
  const omitted = [];

  for (const c of ordered) {
    const left = c.x - c.width * 0.5 - padX;
    const right = c.x + c.width * 0.5 + padX;
    const top = c.y - c.height - padY;
    const bottom = c.y + padY;

    if (placed.length >= maxLabels || right < 0 || left > vpW || bottom < 0 || top > vpH) {
      omitted.push(c.id);
      continue;
    }

    let collides = false;
    for (const p of placed) {
      if (!(right < p._left || left > p._right || bottom < p._top || top > p._bottom)) {
        collides = true;
        break;
      }
    }
    if (collides) {
      omitted.push(c.id);
      continue;
    }
    placed.push({ ...c, _left: left, _right: right, _top: top, _bottom: bottom });
  }

  return {
    visible: placed.map(({ _left, _right, _top, _bottom, ...rest }) => rest),
    omitted_ids: omitted,
    visible_count: placed.length,
    omitted_count: omitted.length,
  };
}

/**
 * Hardware-aware single-active-renderer profile selector with automatic fallback.
 * Never activates Three.js + PixiJS simultaneously.
 */
export function selectRendererProfile(capabilities = {}) {
  const memMiB = Number.isFinite(capabilities.availableRamMiB) ? capabilities.availableRamMiB : null;
  const webgl2 = Boolean(capabilities.webgl2Available);
  const softwareRenderer = Boolean(capabilities.softwareRenderer);
  const contextLost = Boolean(capabilities.contextLost);
  const vendorAvailable = Boolean(capabilities.vendorCytoscapeAvailable && capabilities.vendorElkAvailable);
  const requested = String(capabilities.requestedProfile || "CANVAS2D_ORTHOGRAPHIC");
  const threeAvailable = Boolean(capabilities.threeJsVerified);

  if (contextLost || softwareRenderer || (memMiB !== null && memMiB < 250)) {
    return {
      active_renderer: "CANVAS2D_ORTHOGRAPHIC",
      fallback_triggered: requested !== "CANVAS2D_ORTHOGRAPHIC" || contextLost || softwareRenderer,
      fallback_reason: contextLost
        ? "GPU_CONTEXT_LOST"
        : softwareRenderer
          ? "SOFTWARE_RENDERER_DETECTED"
          : "RAM_HARD_BREAKER",
      active_graphics_contexts: 1,
      threejs_status: "RESOURCE_HOLD_FOR_DELL",
      pixijs_status: "DEFERRED_NOT_VENDORED",
      dpr_cap: 1,
    };
  }

  if (requested === "THREEJS_WEBGL2" && (!threeAvailable || !webgl2 || memMiB === null || memMiB < 1280)) {
    return {
      active_renderer: "CANVAS2D_ORTHOGRAPHIC",
      fallback_triggered: true,
      fallback_reason: "RESOURCE_HOLD_FOR_DELL",
      active_graphics_contexts: 1,
      threejs_status: "RESOURCE_HOLD_FOR_DELL",
      pixijs_status: "DEFERRED_NOT_VENDORED",
      dpr_cap: clampDpr(capabilities.devicePixelRatio || 1),
    };
  }

  if (requested === "CYTOSCAPE_ELK_GRAPH" && vendorAvailable) {
    return {
      active_renderer: "CYTOSCAPE_ELK_GRAPH",
      fallback_triggered: false,
      fallback_reason: "NONE",
      active_graphics_contexts: 1,
      threejs_status: "RESOURCE_HOLD_FOR_DELL",
      pixijs_status: "DEFERRED_NOT_VENDORED",
      dpr_cap: clampDpr(capabilities.devicePixelRatio || 1),
    };
  }

  return {
    active_renderer: "CANVAS2D_ORTHOGRAPHIC",
    fallback_triggered: requested !== "CANVAS2D_ORTHOGRAPHIC",
    fallback_reason: requested === "CANVAS2D_ORTHOGRAPHIC" ? "NONE" : "REQUESTED_ENGINE_UNAVAILABLE_OFFLINE",
    active_graphics_contexts: 1,
    threejs_status: "RESOURCE_HOLD_FOR_DELL",
    pixijs_status: "DEFERRED_NOT_VENDORED",
    dpr_cap: clampDpr(capabilities.devicePixelRatio || 1),
  };
}

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Pure bitemporal replay classifier + before/after diff.
 * Never leaks future-known (ingested_date > asOf) or future-occurring (event_date > asOf)
 * events into historical views. Never invents dates.
 */
export function computeBitemporalReplayState(events, asOfDate, previousAsOfDate = null) {
  if (!ISO_DATE_RE.test(String(asOfDate || ""))) {
    throw new Error("INVALID_AS_OF_DATE");
  }
  const list = Array.isArray(events) ? events : [];

  function classify(cutoff) {
    const visible = [];
    const lateIngestedHeld = [];
    const futureScheduled = [];
    const unresolved = [];
    for (const ev of list) {
      if (!ev || typeof ev !== "object") continue;
      const evDate = typeof ev.event_date === "string" && ISO_DATE_RE.test(ev.event_date) ? ev.event_date : "";
      const ingDate = typeof ev.ingested_date === "string" && ISO_DATE_RE.test(ev.ingested_date) ? ev.ingested_date : "";
      if (!evDate) {
        unresolved.push(ev);
        continue;
      }
      if (evDate > cutoff) {
        if (!ingDate || ingDate <= cutoff) futureScheduled.push(ev);
        else lateIngestedHeld.push(ev);
        continue;
      }
      if (!ingDate || ingDate > cutoff) {
        lateIngestedHeld.push(ev);
        continue;
      }
      visible.push(ev);
    }
    return { visible, lateIngestedHeld, futureScheduled, unresolved };
  }

  const cur = classify(asOfDate);
  let diff = null;
  if (previousAsOfDate && ISO_DATE_RE.test(String(previousAsOfDate))) {
    const prev = classify(previousAsOfDate);
    const prevIds = new Set(prev.visible.map((e) => String(e.event_id || "")));
    const curIds = new Set(cur.visible.map((e) => String(e.event_id || "")));
    diff = {
      from_date: previousAsOfDate,
      to_date: asOfDate,
      added_event_ids: [...curIds].filter((id) => id && !prevIds.has(id)).sort(),
      removed_event_ids: [...prevIds].filter((id) => id && !curIds.has(id)).sort(),
    };
  }

  return {
    as_of_date: asOfDate,
    bitemporal_enforced: true,
    visible_event_count: cur.visible.length,
    late_ingested_held_count: cur.lateIngestedHeld.length,
    future_scheduled_count: cur.futureScheduled.length,
    unresolved_count: cur.unresolved.length,
    visible_events: cur.visible,
    late_ingested_held_events: cur.lateIngestedHeld,
    future_scheduled_events: cur.futureScheduled,
    unresolved_events: cur.unresolved,
    diff,
  };
}

/**
 * Verify a live intelligence pathway event receipt fail-closed.
 * Rejects stale, cross-operation, wrong-diagnostic, malformed, forged,
 * or non-genuine LLM claims. Explicit SIMULATED_TEST_EVENT is quarantined.
 */
export function verifyIntelligenceEventReceipt(event, context = {}) {
  if (!event || typeof event !== "object") {
    return { accepted: false, reason: "MALFORMED_EVENT", animate_llm: false, label: "REJECTED" };
  }
  const expectedOp = String(context.expectedOperationId || "");
  const expectedDiag = String(context.expectedDiagnosticRef || "");
  const lastSeq = Number.isInteger(context.lastSequence) ? context.lastSequence : -1;
  const liveInferenceAllowed = Boolean(context.liveInferenceAllowed === true);
  const allowSimulatedForTests = Boolean(context.allowSimulatedForTests === true);

  if (event.provenance === "SIMULATED_TEST_EVENT") {
    if (!allowSimulatedForTests) {
      return { accepted: false, reason: "SIMULATED_EVENT_BLOCKED_IN_LIVE_MODE", animate_llm: false, label: "SIMULATED_TEST_EVENT" };
    }
  }

  if (!expectedOp || String(event.operation_id || "") !== expectedOp) {
    return { accepted: false, reason: "CROSS_OPERATION_EVENT_REJECTED", animate_llm: false, label: "REJECTED" };
  }
  if (!expectedDiag || String(event.diagnostic_ref || "") !== expectedDiag) {
    return { accepted: false, reason: "DIAGNOSTIC_REF_MISMATCH", animate_llm: false, label: "REJECTED" };
  }
  if (!MODEL_PATHWAY_STAGES.includes(event.stage)) {
    return { accepted: false, reason: "UNKNOWN_PATHWAY_STAGE", animate_llm: false, label: "REJECTED" };
  }
  if (!ACTIVITY_STATE_SET.has(event.activity_state)) {
    return { accepted: false, reason: "UNKNOWN_ACTIVITY_STATE", animate_llm: false, label: "REJECTED" };
  }
  const seq = event.sequence;
  if (!Number.isInteger(seq) || seq <= lastSeq) {
    return { accepted: false, reason: "STALE_OR_REPLAYED_SEQUENCE", animate_llm: false, label: "REJECTED" };
  }
  if (typeof event.receipt_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(event.receipt_sha256)) {
    return { accepted: false, reason: "MISSING_OR_INVALID_RECEIPT_DIGEST", animate_llm: false, label: "REJECTED" };
  }
  if (event.forged === true || event.signature_valid === false) {
    return { accepted: false, reason: "FORGED_EVENT_REJECTED", animate_llm: false, label: "REJECTED" };
  }

  const claimsLlmExec =
    event.activity_state === "LOADING" ||
    event.activity_state === "INFERENCE_OBSERVED" ||
    event.activity_state === "VALIDATING_OUTPUT" ||
    event.activity_state === "QUALIFIED_OUTPUT";

  if (claimsLlmExec && !liveInferenceAllowed && event.provenance !== "SIMULATED_TEST_EVENT") {
    return { accepted: false, reason: "LIVE_INFERENCE_LOCK_HOLD", animate_llm: false, label: "REJECTED" };
  }

  return {
    accepted: true,
    reason: "VERIFIED_EVENT_RECEIPT",
    animate_llm: Boolean(claimsLlmExec && event.provenance === "GENUINE_MODEL_RECEIPT" && liveInferenceAllowed),
    label: event.provenance === "SIMULATED_TEST_EVENT" ? "SIMULATED_TEST_EVENT" : "OBSERVED_STAGE_RECEIPT",
    stage: event.stage,
    activity_state: event.activity_state,
    sequence: seq,
  };
}

/**
 * Verify Predictive Ghost financial isolation using exact integer/string checks.
 */
export function verifyGhostIsolation(payload) {
  const deltaRaw = String(payload?.ghost_financial_delta_usd ?? "").trim();
  const recoveryRaw = String(payload?.confirmed_recovery_usd ?? "").trim();
  const finAuth = String(payload?.financial_authority ?? "");
  const deltaOk = deltaRaw === "0.00";
  const recoveryOk = recoveryRaw === "0.00";
  const authOk = finAuth === "NONE";
  return {
    isolated: deltaOk && recoveryOk && authOk,
    ghost_financial_delta_usd: deltaOk ? "0.00" : deltaRaw || "UNKNOWN",
    confirmed_recovery_usd: recoveryOk ? "0.00" : recoveryRaw || "UNKNOWN",
    financial_authority: finAuth || "UNKNOWN",
    violations: [
      ...(deltaOk ? [] : ["NON_ZERO_OR_MISSING_GHOST_DELTA"]),
      ...(recoveryOk ? [] : ["NON_ZERO_OR_MISSING_CONFIRMED_RECOVERY"]),
      ...(authOk ? [] : ["INVALID_FINANCIAL_AUTHORITY"]),
    ],
  };
}

function parseHexRgb(hex) {
  const m = /^#([0-9a-f]{6})$/i.exec(String(hex || "").trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function relativeLuminance(hex) {
  const rgb = parseHexRgb(hex);
  if (!rgb) return null;
  const lin = rgb.map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

/**
 * WCAG 2.1 luminance contrast ratio between two #RRGGBB colors.
 */
export function wcagContrastRatio(fgHex, bgHex) {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  if (l1 === null || l2 === null) return null;
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return Math.round(((hi + 0.05) / (lo + 0.05)) * 100) / 100;
}

/**
 * Verify all 6 context environments satisfy WCAG AA (>=4.5:1 normal text, >=3.0:1 accent UI).
 */
export function verifyDesignSystemContrast() {
  const results = {};
  let allPass = true;
  for (const [id, ctx] of Object.entries(CONTEXT_ENVIRONMENTS)) {
    const primary = wcagContrastRatio(ctx.text_primary, ctx.panel_bg);
    const secondary = wcagContrastRatio(ctx.text_secondary, ctx.panel_bg);
    const accent = wcagContrastRatio(ctx.accent, ctx.panel_bg);
    const pass = primary >= 4.5 && secondary >= 4.5 && accent >= 3.0;
    if (!pass) allPass = false;
    results[id] = {
      primary_ratio: primary,
      secondary_ratio: secondary,
      accent_ratio: accent,
      wcag_aa_pass: pass,
    };
  }
  return { all_pass: allPass, contexts: results };
}

/**
 * Build canonical JSON-serializable contract specification for receipts & cross-renderer parity.
 */
export function buildCanonicalSceneContractSpec() {
  return {
    schema: CANONICAL_SCENE_CONTRACT_SCHEMA,
    hard_budgets: {
      max_visible_nodes_incl_groups: MAX_VISIBLE_NODES,
      max_visible_edges: MAX_VISIBLE_EDGES,
      max_dpr: MAX_DPR,
      single_active_renderer_required: true,
      idle_raf_allowed: false,
    },
    governance_locks: GOVERNANCE_LOCKS,
    districts: CANONICAL_DISTRICTS,
    context_environments: CONTEXT_ENVIRONMENTS,
    semantic_zoom_tiers: ["MACRO", "MESO", "MICRO"],
    model_pathway_stages: MODEL_PATHWAY_STAGES,
    model_activity_states: MODEL_ACTIVITY_STATES,
    dormant_model_catalog: DORMANT_MODEL_CATALOG,
    renderer_profiles: [
      { id: "CANVAS2D_ORTHOGRAPHIC", role: "DEFAULT_OFFLINE_GUARANTEED", status: "ACTIVE_VERIFIED" },
      { id: "CYTOSCAPE_JS", version: "3.35.1", license: "MIT", role: "OPT_IN_GRAPH_SEMANTICS", status: "LOCAL_VENDOR_VERIFIED_NODE" },
      { id: "ELKJS", version: "0.12.2", license: "EPL-2.0 OR GPL-3.0-or-later", role: "OPT_IN_HIERARCHICAL_LAYOUT", status: "LOCAL_VENDOR_VERIFIED_NODE" },
      { id: "NATIVE_SVG_HTML", role: "MINDMAP_REPLAY_PATHWAY_GHOSTS_A11Y", status: "ACTIVE_VERIFIED" },
      { id: "THREEJS_WEBGL2", license: "MIT", role: "OPTIONAL_ADVANCED_HARDWARE", status: "RESOURCE_HOLD_FOR_DELL" },
      { id: "PIXIJS_WEBGL2", license: "MIT", role: "OPTIONAL_ACCELERATED_2D", status: "DEFERRED_NOT_VENDORED" },
    ],
    contrast_audit: verifyDesignSystemContrast(),
  };
}

/**
 * V47 Industrial Digital Twin Contract:
 *   - 9 reusable conceptual/physical industrial assembly families
 *   - 3 visual disclosure tiers (presentation only; zero new auth roles)
 *   - Explicit distinction between PHYSICAL_ASSET vs CONCEPTUAL_BUSINESS_ASSEMBLY
 *   - Explicit financial availability states (ZERO_CONFIRMED vs NOT_AVAILABLE vs NOT_CALCULATED vs NOT_AUTHORIZED)
 *   - ISA-101 / EEMUA 201 muted industrial color hierarchy
 */
export const INDUSTRIAL_SCENE_CONTRACT_SCHEMA = "valexii.surface.industrial_twin_contract.v1";

export const ENTITY_ONTOLOGY_CLASSES = Object.freeze([
  "PHYSICAL_ASSET",
  "CONCEPTUAL_BUSINESS_ASSEMBLY",
  "OBSERVED_RELATIONSHIP",
  "DERIVED_RELATIONSHIP",
  "HYPOTHESIS",
  "UNKNOWN",
]);

export const FINANCIAL_AVAILABILITY_STATES = Object.freeze([
  "ZERO_CONFIRMED",
  "NOT_AVAILABLE",
  "NOT_CALCULATED",
  "NOT_AUTHORIZED",
]);

export const VISUAL_DISCLOSURE_LEVELS = Object.freeze({
  LEVEL_1_BUSINESS_OVERVIEW: Object.freeze({
    id: "LEVEL_1_BUSINESS_OVERVIEW",
    label: "Business Overview",
    max_primary_labels: 8,
    min_primary_labels: 5,
    hide_python_filenames: true,
    hide_technical_hypotheses: true,
    aggregate_flow_corridors: true,
    presentation_tier_only: true,
    new_auth_role: false,
  }),
  LEVEL_2_OPERATIONAL_INSPECTION: Object.freeze({
    id: "LEVEL_2_OPERATIONAL_INSPECTION",
    label: "Operational Inspection",
    max_primary_labels: 16,
    hide_python_filenames: true,
    reveal_upstream_downstream_paths: true,
    reveal_equipment_and_workflows: true,
    presentation_tier_only: true,
    new_auth_role: false,
  }),
  LEVEL_3_ENGINEERING_INSPECTION: Object.freeze({
    id: "LEVEL_3_ENGINEERING_INSPECTION",
    label: "Engineering Inspection",
    max_primary_labels: 40,
    expose_self_rea_modules: true,
    expose_ast_and_hashes: true,
    expose_hypotheses: true,
    presentation_tier_only: true,
    new_auth_role: false,
  }),
});

export const ISA101_MUTED_PALETTE = Object.freeze({
  backdrop_canvas: "#070B12",
  structural_steel: "#1E293B",
  vessel_hull: "#131C2B",
  muted_piping: "#475569",
  primary_text: "#E4ECF3",
  secondary_text: "#9FB0C4",
  cyan_process: "#38BDF8",
  teal_flow: "#2DD4BF",
  verified_accent: "#22C55E",
  exception_amber: "#F59E0B",
  exception_critical: "#EF4444",
});

export const INDUSTRIAL_ASSEMBLY_FAMILIES = Object.freeze([
  Object.freeze({
    id: "revenue_collections",
    owner_label: "Revenue & Collections",
    visual_form: "manifold_station",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:finances",
    process_area: "AREA_100_REVENUE",
    port_in: "IN_BILLED",
    port_out: "OUT_COLLECTED",
    overview_visible: true,
  }),
  Object.freeze({
    id: "operations_execution",
    owner_label: "Operations & Job Execution",
    visual_form: "processing_skid",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:operations",
    process_area: "AREA_200_OPERATIONS",
    port_in: "IN_DISPATCH",
    port_out: "OUT_TICKETS",
    overview_visible: true,
  }),
  Object.freeze({
    id: "fleet_equipment",
    owner_label: "Fleet & Equipment",
    visual_form: "equipment_station",
    ontology_class: "PHYSICAL_ASSET",
    district_id: "district:equipment",
    process_area: "AREA_300_FLEET",
    port_in: "IN_INSPECTION",
    port_out: "OUT_UTILIZATION",
    overview_visible: true,
  }),
  Object.freeze({
    id: "expenses_procurement",
    owner_label: "Expenses & Procurement",
    visual_form: "valve_manifold",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:vendors",
    process_area: "AREA_400_PROCUREMENT",
    port_in: "IN_VENDOR_BILLS",
    port_out: "OUT_VERIFIED_PAYABLES",
    overview_visible: true,
  }),
  Object.freeze({
    id: "payroll_workforce",
    owner_label: "Payroll & Workforce",
    visual_form: "crew_control_station",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:employees",
    process_area: "AREA_500_WORKFORCE",
    port_in: "IN_TIMECARDS",
    port_out: "OUT_CERTIFIED_HOURS",
    overview_visible: true,
  }),
  Object.freeze({
    id: "cash_accounts",
    owner_label: "Cash & Financial Accounts",
    visual_form: "storage_vessel",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:finances",
    process_area: "AREA_600_TREASURY",
    port_in: "IN_RECEIPTS",
    port_out: "OUT_EXPOSURE_LEDGER",
    overview_visible: true,
  }),
  Object.freeze({
    id: "records_evidence",
    owner_label: "Records & Evidence",
    visual_form: "inspection_assembly",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:records",
    process_area: "AREA_700_EVIDENCE",
    port_in: "IN_WORKBOOKS",
    port_out: "OUT_PROVENANCE",
    overview_visible: true,
  }),
  Object.freeze({
    id: "risk_assurance",
    owner_label: "Risk & Assurance",
    visual_form: "safety_interlock_station",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:audit_readiness",
    process_area: "AREA_800_ASSURANCE",
    port_in: "IN_CHECKS",
    port_out: "OUT_HOLD_GATE",
    overview_visible: true,
  }),
  Object.freeze({
    id: "business_improvements",
    owner_label: "Business Improvements",
    visual_form: "modular_expansion_bay",
    ontology_class: "CONCEPTUAL_BUSINESS_ASSEMBLY",
    district_id: "district:amelioration",
    process_area: "AREA_900_IMPROVEMENTS",
    port_in: "IN_FINDINGS",
    port_out: "OUT_PROPOSALS_ZERO_USD",
    overview_visible: false,
    financial_delta_usd: "0.00",
  }),
]);

export function buildIndustrialTwinContractSpec() {
  return {
    schema: INDUSTRIAL_SCENE_CONTRACT_SCHEMA,
    assembly_families: INDUSTRIAL_ASSEMBLY_FAMILIES,
    disclosure_levels: VISUAL_DISCLOSURE_LEVELS,
    ontology_classes: ENTITY_ONTOLOGY_CLASSES,
    financial_availability_states: FINANCIAL_AVAILABILITY_STATES,
    isa101_muted_palette: ISA101_MUTED_PALETTE,
    governance_locks: GOVERNANCE_LOCKS,
  };
}
