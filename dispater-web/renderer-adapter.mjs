/**
 * Canonical 3D/2.75D Industrial Renderer Adapter (surface layer).
 *
 * Unifies Canvas2D orthographic/isometric industrial world (default, zero deps),
 * Cytoscape.js/ELK.js graph semantics (opt-in local vendor), and gated optional
 * Three.js WebGL2 (RESOURCE_HOLD_FOR_DELL when RAM < 1280 MiB or unvendored).
 *
 * Strictly enforces:
 *   - Single active graphics context (never runs dual GPU + Canvas loops)
 *   - Camera/picking single-source transforms via scene-contract.mjs
 *   - GPU context loss & restore preserving selection, filter, context & financials
 *   - Clean disposal of listeners and state on reset/teardown
 *   - Zero external dependencies, zero CDN, zero eval, zero financial mutation
 *
 * FINANCIAL_AUTHORITY=NONE | PRODUCTION=HOLD | LIVE_INFERENCE=HOLD.
 */

import {
  CANONICAL_DISTRICTS,
  CONTEXT_ENVIRONMENTS,
  DETERMINISTIC_CONDUIT_STAGES,
  DORMANT_MODEL_CATALOG,
  EVIDENCE_STATE_VISUALS,
  GOVERNANCE_LOCKS,
  clampCameraBounds,
  clampDpr,
  computeViewportFrustumBounds,
  createSceneCamera,
  getEvidenceStateVisual,
  screenToWorld,
  selectRendererProfile,
  semanticZoomTier,
  worldToScreen,
} from "./scene-contract.mjs";

export { DETERMINISTIC_CONDUIT_STAGES, EVIDENCE_STATE_VISUALS, getEvidenceStateVisual };

export const RENDERER_ADAPTER_SCHEMA = "valexii.surface.renderer_adapter.v1";
export const WORKSPACE_STATE_SCHEMA = "valexii.surface.workspace_state.v1";
export const VISUAL_ACTION_SCHEMA = "valexii.surface.visual_action.v1";
export const MODEL_PLAYBOOK_PROPOSAL_SCHEMA = "valexii.surface.model_playbook_proposal.v1";

export const ALLOWED_VISUAL_ACTIONS = Object.freeze([
  "SET_CONTEXT",
  "FOCUS_ENTITY",
  "HIGHLIGHT_RELATIONSHIP",
  "SHOW_EVIDENCE",
  "SET_SEMANTIC_SCALE",
  "SET_AS_OF",
  "SHOW_PROPOSAL",
  "FIT_SELECTION",
  "RESET_VIEW",
  "ABSTAIN",
]);

export const ALLOWED_PLAYBOOK_IDS = Object.freeze([
  "TOUR_UNPAID_INVOICE",
  "TOUR_MISSING_REVENUE",
  "TOUR_RATE_CONFLICT",
  "TOUR_EQUIPMENT_MAINTENANCE",
  "TOUR_CERTIFICATION",
  "TOUR_EVIDENCE_TRACE",
]);

const ACTION_SET = new Set(ALLOWED_VISUAL_ACTIONS);
const PLAYBOOK_SET = new Set(ALLOWED_PLAYBOOK_IDS);
const SCALE_SET = new Set(["MACRO", "MESO", "MICRO"]);
const MODE_SET = new Set(["DETERMINISTIC_OWNER_RUN", "READ_ONLY_INSPECTION", "MODEL_PROPOSAL_HOLD"]);
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const SAFE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;

const BASE_ENVELOPE_KEYS = new Set([
  "schema",
  "action",
  "params",
  "operation_id",
  "diagnostic_ref",
  "source_revision",
  "projection_revision",
  "mode",
  "knowledge_date",
  "ghost_financial_delta_usd",
  "financial_authority",
  "forged",
  "signature_valid",
]);

const REQUIRED_ACTION_PARAMS = Object.freeze({
  SET_CONTEXT: Object.freeze(["context_id"]),
  FOCUS_ENTITY: Object.freeze(["entity_id"]),
  HIGHLIGHT_RELATIONSHIP: Object.freeze(["source_id", "target_id"]),
  SHOW_EVIDENCE: Object.freeze(["entity_id"]),
  SET_SEMANTIC_SCALE: Object.freeze(["semantic_scale"]),
  SET_AS_OF: Object.freeze(["as_of_date"]),
  SHOW_PROPOSAL: Object.freeze(["visible"]),
  FIT_SELECTION: Object.freeze([]),
  RESET_VIEW: Object.freeze([]),
  ABSTAIN: Object.freeze(["reason"]),
});

const FORBIDDEN_MODEL_TOKENS = Object.freeze([
  "<script",
  "javascript:",
  "document.",
  "window.",
  "queryselector",
  "innerhtml",
  "eval(",
  "function(",
  "fetch(",
  "xmlhttprequest",
  "subprocess",
  "rm -rf",
  "http://",
  "https://",
]);

function isValidIsoDate(raw) {
  if (typeof raw !== "string" || !ISO_DATE_RE.test(raw.trim())) return false;
  const dt = new Date(`${raw.trim()}T00:00:00Z`);
  return Number.isFinite(dt.getTime()) && dt.toISOString().slice(0, 10) === raw.trim();
}

/**
 * Validate one typed READ_ONLY visual action envelope fail-closed.
 * Rejects extra fields, unknown actions, forged flags, stale/cross-op/wrong-revision
 * bindings, invalid targets, non-0.00 ghost delta, and authority escalation.
 */
export function validateVisualAction(rawAction, expectedBinding = {}, validEntityIds = null) {
  if (!rawAction || typeof rawAction !== "object" || Array.isArray(rawAction)) {
    return { accepted: false, reason: "ACTION_MUST_BE_OBJECT" };
  }
  const extra = Object.keys(rawAction).filter((k) => !BASE_ENVELOPE_KEYS.has(k)).sort();
  if (extra.length) {
    return { accepted: false, reason: `EXTRA_FIELDS_REJECTED:${extra.join(",")}` };
  }
  if (rawAction.forged === true || rawAction.signature_valid === false) {
    return { accepted: false, reason: "FORGED_ACTION_REJECTED" };
  }
  const action = rawAction.action;
  if (typeof action !== "string" || !ACTION_SET.has(action)) {
    return { accepted: false, reason: "UNKNOWN_ACTION" };
  }
  for (const field of ["operation_id", "diagnostic_ref", "source_revision", "projection_revision"]) {
    const exp = String(expectedBinding[field] || "");
    const got = String(rawAction[field] || "");
    if (!exp || got !== exp) {
      return { accepted: false, reason: `BINDING_MISMATCH:${field}` };
    }
  }
  const expMode = String(expectedBinding.mode || "DETERMINISTIC_OWNER_RUN");
  const gotMode = String(rawAction.mode || "");
  if (gotMode !== expMode || !MODE_SET.has(gotMode)) {
    return { accepted: false, reason: "BINDING_MISMATCH:mode" };
  }
  if (!isValidIsoDate(expectedBinding.knowledge_date) || rawAction.knowledge_date !== expectedBinding.knowledge_date) {
    return { accepted: false, reason: "BINDING_MISMATCH:knowledge_date" };
  }
  if (String(rawAction.ghost_financial_delta_usd || "") !== "0.00") {
    return { accepted: false, reason: "NON_ZERO_GHOST_DELTA_REJECTED" };
  }
  if (String(rawAction.financial_authority || "") !== "NONE") {
    return { accepted: false, reason: "AUTHORITY_ESCALATION_REJECTED" };
  }
  const params = rawAction.params;
  if (!params || typeof params !== "object" || Array.isArray(params)) {
    return { accepted: false, reason: "PARAMS_MUST_BE_OBJECT" };
  }
  const reqKeys = REQUIRED_ACTION_PARAMS[action];
  const reqSet = new Set(reqKeys);
  const extraParams = Object.keys(params).filter((k) => !reqSet.has(k)).sort();
  const missingParams = reqKeys.filter((k) => !(k in params)).sort();
  if (extraParams.length) return { accepted: false, reason: `EXTRA_PARAM_FIELDS_REJECTED:${extraParams.join(",")}` };
  if (missingParams.length) return { accepted: false, reason: `MISSING_PARAM_FIELDS:${missingParams.join(",")}` };

  const allowset = validEntityIds ? new Set([...validEntityIds].map(String)) : null;

  if (action === "SET_CONTEXT") {
    if (typeof params.context_id !== "string" || !CONTEXT_ENVIRONMENTS[params.context_id]) {
      return { accepted: false, reason: "INVALID_CONTEXT_ID" };
    }
  } else if (action === "FOCUS_ENTITY" || action === "SHOW_EVIDENCE") {
    if (typeof params.entity_id !== "string" || !SAFE_ID_RE.test(params.entity_id)) {
      return { accepted: false, reason: "INVALID_ENTITY_ID" };
    }
    if (allowset && !allowset.has(params.entity_id)) {
      return { accepted: false, reason: "UNKNOWN_TARGET_ENTITY" };
    }
  } else if (action === "HIGHLIGHT_RELATIONSHIP") {
    if (
      typeof params.source_id !== "string" || !SAFE_ID_RE.test(params.source_id) ||
      typeof params.target_id !== "string" || !SAFE_ID_RE.test(params.target_id)
    ) {
      return { accepted: false, reason: "INVALID_RELATIONSHIP_IDS" };
    }
    if (allowset && (!allowset.has(params.source_id) || !allowset.has(params.target_id))) {
      return { accepted: false, reason: "UNKNOWN_RELATIONSHIP_TARGET" };
    }
  } else if (action === "SET_SEMANTIC_SCALE") {
    if (typeof params.semantic_scale !== "string" || !SCALE_SET.has(params.semantic_scale)) {
      return { accepted: false, reason: "INVALID_SEMANTIC_SCALE" };
    }
  } else if (action === "SET_AS_OF") {
    if (!isValidIsoDate(params.as_of_date)) {
      return { accepted: false, reason: "INVALID_AS_OF_DATE" };
    }
  } else if (action === "SHOW_PROPOSAL") {
    if (typeof params.visible !== "boolean") {
      return { accepted: false, reason: "INVALID_PROPOSAL_VISIBILITY" };
    }
  } else if (action === "ABSTAIN") {
    if (typeof params.reason !== "string" || !params.reason.trim() || params.reason.length > 160) {
      return { accepted: false, reason: "INVALID_ABSTAIN_REASON" };
    }
  }

  return {
    accepted: true,
    reason: "VALID_READ_ONLY_ACTION",
    action,
    params: { ...params },
    effect_class: "READ_ONLY",
    financial_authority: "NONE",
    ghost_financial_delta_usd: "0.00",
  };
}

/**
 * Validate optional Dell-only local model atomic routing proposal.
 * Allows strictly ONE playbook_id + ONE canonical entity_id OR ABSTAIN.
 * Never silently repairs an invalid model claim.
 */
export function validatePlaybookProposal(rawProposal, expectedBinding = {}, validEntityIds = [], liveInferenceAllowed = false) {
  if (!rawProposal || typeof rawProposal !== "object" || Array.isArray(rawProposal)) {
    return { accepted: false, decision: "REJECTED", reason: "PROPOSAL_MUST_BE_OBJECT", live_inference: "HOLD" };
  }
  const allowed = new Set([
    "schema",
    "playbook_id",
    "entity_id",
    "abstain_reason",
    "operation_id",
    "diagnostic_ref",
    "source_revision",
    "projection_revision",
    "mode",
    "knowledge_date",
    "ghost_financial_delta_usd",
    "financial_authority",
  ]);
  const extra = Object.keys(rawProposal).filter((k) => !allowed.has(k)).sort();
  if (extra.length) {
    return { accepted: false, decision: "REJECTED", reason: `EXTRA_FIELDS_REJECTED:${extra.join(",")}`, live_inference: "HOLD" };
  }
  for (const field of ["operation_id", "diagnostic_ref", "source_revision", "projection_revision"]) {
    if (String(rawProposal[field] || "") !== String(expectedBinding[field] || "")) {
      return { accepted: false, decision: "REJECTED", reason: `BINDING_MISMATCH:${field}`, live_inference: "HOLD" };
    }
  }
  if (!isValidIsoDate(expectedBinding.knowledge_date) || rawProposal.knowledge_date !== expectedBinding.knowledge_date) {
    return { accepted: false, decision: "REJECTED", reason: "BINDING_MISMATCH:knowledge_date", live_inference: "HOLD" };
  }
  if (String(rawProposal.ghost_financial_delta_usd || "") !== "0.00") {
    return { accepted: false, decision: "REJECTED", reason: "NON_ZERO_GHOST_DELTA_REJECTED", live_inference: "HOLD" };
  }
  if (String(rawProposal.financial_authority || "") !== "NONE") {
    return { accepted: false, decision: "REJECTED", reason: "AUTHORITY_ESCALATION_REJECTED", live_inference: "HOLD" };
  }
  const blob = JSON.stringify(rawProposal).toLowerCase();
  for (const tok of FORBIDDEN_MODEL_TOKENS) {
    if (blob.includes(tok)) {
      return { accepted: false, decision: "REJECTED", reason: `FORBIDDEN_TOKEN:${tok}`, live_inference: "HOLD" };
    }
  }
  const pb = rawProposal.playbook_id;
  if (pb === "ABSTAIN") {
    if (typeof rawProposal.abstain_reason !== "string" || !rawProposal.abstain_reason.trim() || rawProposal.abstain_reason.length > 160) {
      return { accepted: false, decision: "REJECTED", reason: "INVALID_ABSTAIN_REASON", live_inference: "HOLD" };
    }
    if (rawProposal.entity_id !== null && rawProposal.entity_id !== undefined && rawProposal.entity_id !== "") {
      return { accepted: false, decision: "REJECTED", reason: "ABSTAIN_MUST_NOT_TARGET_ENTITY", live_inference: "HOLD" };
    }
    return { accepted: true, decision: "ABSTAIN", playbook_id: "ABSTAIN", entity_id: null, execution_allowed: false, live_inference: "HOLD", reason: "VALID_ABSTENTION" };
  }
  if (typeof pb !== "string" || !PLAYBOOK_SET.has(pb)) {
    return { accepted: false, decision: "REJECTED", reason: "UNKNOWN_PLAYBOOK_ID", live_inference: "HOLD" };
  }
  if (typeof rawProposal.entity_id !== "string" || !SAFE_ID_RE.test(rawProposal.entity_id)) {
    return { accepted: false, decision: "REJECTED", reason: "INVALID_ENTITY_ID", live_inference: "HOLD" };
  }
  if (!new Set([...validEntityIds].map(String)).has(rawProposal.entity_id)) {
    return { accepted: false, decision: "REJECTED", reason: "UNKNOWN_TARGET_ENTITY", live_inference: "HOLD" };
  }
  if (!liveInferenceAllowed) {
    return {
      accepted: false,
      decision: "HOLD",
      playbook_id: pb,
      entity_id: rawProposal.entity_id,
      execution_allowed: false,
      live_inference: "HOLD",
      reason: "MODEL_DIRECTED_EXECUTION_HOLD_PENDING_DELL_TRUST_QUALIFICATION",
    };
  }
  return {
    accepted: true,
    decision: "PROPOSAL_ONLY_REQUIRES_OWNER_CONFIRMATION",
    playbook_id: pb,
    entity_id: rawProposal.entity_id,
    execution_allowed: false,
    live_inference: "QUALIFIED_REQUIRED",
    reason: "ATOMIC_PROPOSAL_SCHEMA_VALID",
  };
}

/**
 * Create a bounded deterministic guided tour runner over a renderer adapter.
 * Manual user control ALWAYS wins: calling notifyManualControl() cancels
 * any running tour immediately without mutating financial state.
 */
export function createGuidedTourRunner(adapter, options = {}) {
  let binding = {
    operation_id: String(options.binding?.operation_id || "op-standalone"),
    diagnostic_ref: String(options.binding?.diagnostic_ref || "diag-standalone"),
    source_revision: String(options.binding?.source_revision || "rev-unknown"),
    projection_revision: String(options.binding?.projection_revision || "proj-v20"),
    mode: String(options.binding?.mode || "DETERMINISTIC_OWNER_RUN"),
    knowledge_date: isValidIsoDate(options.binding?.knowledge_date) ? options.binding.knowledge_date : "2026-10-15",
  };
  let activeTour = null;
  let stepIndex = 0;
  let status = "IDLE";
  let lastResult = null;
  const maxSteps = Math.max(1, Math.min(12, Number(options.maxSteps) || 12));

  function validEntitySet() {
    if (typeof options.getValidEntityIds === "function") return options.getValidEntityIds();
    return null;
  }

  function applyCurrentStep() {
    if (!activeTour || !Array.isArray(activeTour.steps) || !activeTour.steps.length) {
      status = "ABSTAINED";
      return { ok: false, status, reason: "EMPTY_TOUR_STEPS" };
    }
    const step = activeTour.steps[stepIndex];
    const check = adapter.dispatchVisualAction(step.action_envelope, binding, validEntitySet());
    lastResult = {
      playbook_id: activeTour.playbook_id,
      step_index: stepIndex,
      step_count: activeTour.steps.length,
      step_title: step.title,
      owner_summary: step.owner_summary,
      evidence_state: step.evidence_state,
      source_ref: step.source_ref,
      dispatch: check,
      execution_mode: "DETERMINISTIC_OWNER_RUN",
    };
    if (!check.accepted) {
      status = "REJECTED";
      return { ok: false, status, ...lastResult };
    }
    if (check.action === "ABSTAIN") {
      status = "ABSTAINED";
    } else {
      status = "RUNNING";
    }
    return { ok: true, status, ...lastResult };
  }

  return {
    setBinding(nextBinding = {}) {
      binding = { ...binding, ...nextBinding };
      return { ...binding };
    },
    start(tour) {
      if (!tour || typeof tour !== "object" || !PLAYBOOK_SET.has(tour.playbook_id)) {
        status = "REJECTED";
        return { ok: false, status, reason: "UNKNOWN_PLAYBOOK_ID" };
      }
      if (!Array.isArray(tour.steps) || tour.steps.length === 0 || tour.steps.length > maxSteps) {
        status = "REJECTED";
        return { ok: false, status, reason: "INVALID_TOUR_STEP_COUNT" };
      }
      activeTour = tour;
      stepIndex = 0;
      return applyCurrentStep();
    },
    next() {
      if (!activeTour || (status !== "RUNNING" && status !== "ABSTAINED")) {
        return { ok: false, status, reason: "NO_ACTIVE_TOUR" };
      }
      if (stepIndex + 1 >= activeTour.steps.length) {
        status = "COMPLETED";
        return { ok: true, status, playbook_id: activeTour.playbook_id, step_index: stepIndex, completed: true };
      }
      stepIndex += 1;
      return applyCurrentStep();
    },
    prev() {
      if (!activeTour || (status !== "RUNNING" && status !== "COMPLETED" && status !== "ABSTAINED")) {
        return { ok: false, status, reason: "NO_ACTIVE_TOUR" };
      }
      stepIndex = Math.max(0, stepIndex - 1);
      return applyCurrentStep();
    },
    stop(reason = "OWNER_STOPPED") {
      activeTour = null;
      stepIndex = 0;
      status = "CANCELLED";
      lastResult = { reason: String(reason), execution_mode: "DETERMINISTIC_OWNER_RUN" };
      return { ok: true, status, reason: String(reason) };
    },
    notifyManualControl(source = "MANUAL_USER_INPUT") {
      if (status === "RUNNING" || status === "ABSTAINED") {
        return this.stop(`MANUAL_CONTROL_WINS:${String(source)}`);
      }
      return { ok: true, status, reason: "NO_TOUR_INTERRUPTED" };
    },
    reset() {
      activeTour = null;
      stepIndex = 0;
      status = "IDLE";
      lastResult = null;
      const res = adapter.resetCamera();
      return { ok: true, status, camera: res };
    },
    getState() {
      return {
        status,
        active_tour_id: activeTour ? activeTour.playbook_id : null,
        active_step_index: stepIndex,
        step_count: activeTour && Array.isArray(activeTour.steps) ? activeTour.steps.length : 0,
        last_result: lastResult,
        execution_mode: "DETERMINISTIC_OWNER_RUN",
        model_directed_execution: "HOLD",
      };
    },
  };
}

/**
 * Build original procedural industrial 2.75D world geometry from the 9 canonical
 * districts and central company core. Encodes real relationships and qualification
 * states; NEVER invents facility geography, assets, or financial magnitude.
 *
 * @param {{ exploded?: boolean, contextId?: string, filterText?: string }} [options]
 */
export function buildIndustrialWorldGeometry(options = {}) {
  const exploded = Boolean(options.exploded);
  const rawCtx = String(options.contextId || "business");
  const context = CONTEXT_ENVIRONMENTS[rawCtx] || CONTEXT_ENVIRONMENTS.business;
  const filterQ = String(options.filterText || "").trim().toLowerCase();
  const rawScale = String(options.scaleTier || "MESO").toUpperCase();
  const scaleTier = SCALE_SET.has(rawScale) ? rawScale : "MESO";
  const scaleSpread = scaleTier === "MACRO" ? 0.88 : scaleTier === "MICRO" ? 1.18 : 1.0;
  const explodeFactor = (exploded ? 1.48 : 1.0) * scaleSpread;
  const stageDigests = options.stageDigests && typeof options.stageDigests === "object" ? options.stageDigests : {};
  const districtCounts = options.districtCounts && typeof options.districtCounts === "object" ? options.districtCounts : {};

  const core = Object.freeze({
    id: "core:company_hub",
    label: "COMPANY CORE",
    layer: "audit",
    housing: "octagonal_machined_core",
    world_xyz: Object.freeze([0, 0, 0.35]),
    radius: 0.92,
    accent: context.accent,
    financial_authority: "NONE",
    state_visual: getEvidenceStateVisual("VERIFIED"),
    ports: Object.freeze([
      { id: "port:core:intake", direction: "in", layer: "intake", offset: [-0.85, 0, 0.15] },
      { id: "port:core:gate", direction: "out", layer: "gate", offset: [0, -0.85, 0.15] },
      { id: "port:core:surface", direction: "out", layer: "surface", offset: [0.85, 0, 0.15] },
    ]),
  });

  const districts = CANONICAL_DISTRICTS.map((d, idx) => {
    const lx = Number(d.logical_xy?.x) || 0;
    const ly = Number(d.logical_xy?.y) || 0;
    const isGhost = d.id === "district:amelioration";
    const isGate = d.layer === "gate";
    const baseZ = isGhost ? 0.55 : isGate ? 0.42 : 0.18;
    const wx = Math.round(lx * explodeFactor * 2.2 * 1000) / 1000;
    const wy = Math.round(ly * explodeFactor * 2.2 * 1000) / 1000;
    const wz = Math.round((exploded ? baseZ + 0.35 : baseZ) * 1000) / 1000;
    const matchText = `${d.id} ${d.branch} ${d.label} ${d.layer} ${d.housing}`.toLowerCase();
    const visible = !filterQ || matchText.includes(filterQ);
    const qualState = isGhost
      ? "PROPOSED_GHOST"
      : isGate
        ? "OWNER_APPROVAL_REQUIRED"
        : d.id === "district:finances"
          ? "VERIFIED"
          : "VERIFIED";
    const density = Math.max(1, Number(districtCounts[d.id]) || (d.canonical_refs ? d.canonical_refs.length : 1));
    return {
      id: d.id,
      index: idx,
      branch: d.branch,
      label: d.label,
      layer: d.layer,
      housing: d.housing,
      accent: d.accent,
      dashed: isGhost,
      visible,
      canonical_refs: d.canonical_refs,
      world_xyz: [wx, wy, wz],
      plate_height: isGate ? 0.44 : isGhost ? 0.22 : 0.32,
      port_id: `port:${d.id}:hub`,
      density,
      qualification_state: isGhost ? "PROPOSED_GHOST" : "SYNTHETIC_DEMO",
      state_visual: getEvidenceStateVisual(qualState),
    };
  });

  const conduits = districts.map((d) => ({
    id: `conduit:core->${d.id}`,
    source_id: core.id,
    target_id: d.id,
    from_xyz: core.world_xyz,
    to_xyz: d.world_xyz,
    dashed: d.dashed,
    color: d.accent,
    visible: d.visible,
  }));

  // V22: Interactive Exploded Assembly Ports connecting evidence chains across MACRO/MESO/MICRO
  const chainDefs = [
    { id: "chain:field_ticket", label: "Field Ticket", district_id: "district:operations", layer: "intake", state: "VERIFIED", slot: -2 },
    { id: "chain:invoice", label: "Invoice", district_id: "district:records", layer: "intake", state: "OWNER_APPROVAL_REQUIRED", slot: -1 },
    { id: "chain:payment", label: "Payment", district_id: "district:finances", layer: "audit", state: "VERIFIED", slot: 0 },
    { id: "chain:rate_card", label: "Rate Card", district_id: "district:audit_readiness", layer: "gate", state: "OBSERVED_DEFECT", slot: 1 },
    { id: "chain:knowledge_lesson", label: "Knowledge Lesson", district_id: "district:amelioration", layer: "surface", state: "PROPOSED_GHOST", slot: 2 },
  ];
  const chainStep = (exploded ? 2.4 : 1.7) * scaleSpread;
  const chainY = exploded ? -3.4 : -2.6;
  const chainZ = exploded ? 0.85 : 0.45;
  const evidenceChainPorts = chainDefs.map((c, idx) => ({
    id: c.id,
    label: c.label,
    district_id: c.district_id,
    layer: c.layer,
    order: idx,
    scale_tier: scaleTier,
    exploded,
    world_xyz: [Math.round(c.slot * chainStep * 1000) / 1000, chainY, chainZ],
    next_id: idx + 1 < chainDefs.length ? chainDefs[idx + 1].id : null,
    state_visual: getEvidenceStateVisual(c.state),
  }));

  // V22: Deterministic 5-stage Evidence Signal Conduits (illuminate ONLY with verified SHA-256 digests)
  const evidenceConduits = DETERMINISTIC_CONDUIT_STAGES.map((st, idx) => {
    const rawDigest = stageDigests[st.id];
    const verifiedDigest = typeof rawDigest === "string" && /^[a-f0-9]{64}$/i.test(rawDigest) ? rawDigest.toLowerCase() : null;
    const prev = idx > 0 ? DETERMINISTIC_CONDUIT_STAGES[idx - 1] : null;
    const sx = exploded ? st.x * 1.2 : st.x;
    return {
      id: `evidence_conduit:${st.id}`,
      stage: st.id,
      label: st.label,
      layer: st.layer,
      accent: st.accent,
      from_xyz: prev ? [exploded ? prev.x * 1.2 : prev.x, prev.y, prev.z] : null,
      to_xyz: [sx, st.y, st.z],
      stage_sha256: verifiedDigest,
      illuminated: Boolean(verifiedDigest),
      fake_llm_pulse: false,
      state_visual: getEvidenceStateVisual(verifiedDigest ? "VERIFIED" : "UNKNOWN_EVIDENCE"),
    };
  });

  const ports = [
    ...core.ports.map((p) => ({
      id: p.id,
      parent_id: core.id,
      layer: p.layer,
      world_xyz: [
        core.world_xyz[0] + p.offset[0],
        core.world_xyz[1] + p.offset[1],
        core.world_xyz[2] + p.offset[2],
      ],
    })),
    ...districts.map((d) => ({
      id: d.port_id,
      parent_id: d.id,
      layer: d.layer,
      world_xyz: [d.world_xyz[0] * 0.86, d.world_xyz[1] * 0.86, d.world_xyz[2]],
    })),
  ];

  return {
    schema: RENDERER_ADAPTER_SCHEMA,
    context,
    exploded,
    scale_tier: scaleTier,
    core,
    districts,
    conduits,
    ports,
    evidence_chain_ports: evidenceChainPorts,
    evidence_conduits: evidenceConduits,
    evidence_state_visuals: EVIDENCE_STATE_VISUALS,
    dormant_models: DORMANT_MODEL_CATALOG,
    governance_locks: GOVERNANCE_LOCKS,
  };
}

/**
 * Create a single-active-context renderer adapter managing camera, selection,
 * context staging, filter state, exploded assembly, overview mini-map, GPU
 * context loss/restoration, and deterministic disposal.
 *
 * @param {object} [options]
 */
export function createRendererAdapter(options = {}) {
  const listeners = new Set();
  let disposed = false;
  let contextLost = Boolean(options.contextLost);
  let viewport = {
    width: Math.max(1, Number(options.viewport?.width) || 1280),
    height: Math.max(1, Number(options.viewport?.height) || 720),
  };
  let capabilities = {
    requestedProfile: String(options.requestedProfile || "CANVAS2D_ORTHOGRAPHIC"),
    availableRamMiB: Number.isFinite(options.availableRamMiB) ? options.availableRamMiB : null,
    webgl2Available: Boolean(options.webgl2Available),
    softwareRenderer: Boolean(options.softwareRenderer),
    threeJsVerified: Boolean(options.threeJsVerified),
    vendorCytoscapeAvailable: Boolean(options.vendorCytoscapeAvailable),
    vendorElkAvailable: Boolean(options.vendorElkAvailable),
    devicePixelRatio: clampDpr(options.devicePixelRatio || 1),
  };

  let profile = selectRendererProfile({ ...capabilities, contextLost });
  let camera = createSceneCamera(options.initialCamera || {});
  let contextId = CONTEXT_ENVIRONMENTS[options.contextId] ? options.contextId : "business";
  let selectedId = options.selectedId ? String(options.selectedId) : null;
  let filterText = String(options.filterText || "");
  let exploded = Boolean(options.exploded);
  let highlightedRelationship = null;
  let evidencePanelOpen = false;
  let proposalsVisible = false;
  let asOfDate = isValidIsoDate(options.asOfDate) ? options.asOfDate : "2026-10-15";
  let routingBinding = {
    operation_id: String(options.operation_id || "op-standalone"),
    diagnostic_ref: String(options.diagnostic_ref || "diag-standalone"),
    source_revision: String(options.source_revision || "rev-unknown"),
    projection_revision: String(options.projection_revision || "proj-v20"),
    mode: String(options.mode || "DETERMINISTIC_OWNER_RUN"),
    knowledge_date: asOfDate,
  };
  let financialSummary = {
    observed_exposure_usd: "0.00",
    ghost_financial_delta_usd: "0.00",
    confirmed_recovery_usd: "0.00",
    financial_authority: "NONE",
  };
  const history = [];

  let stageDigests = options.stageDigests && typeof options.stageDigests === "object" ? { ...options.stageDigests } : {};
  let districtCounts = options.districtCounts && typeof options.districtCounts === "object" ? { ...options.districtCounts } : {};

  function miniMapCamera(mapSize) {
    const mw = Math.max(40, Number(mapSize?.width) || 160);
    const mh = Math.max(40, Number(mapSize?.height) || 100);
    const zoom = exploded ? 0.44 : 0.62;
    return {
      mw,
      mh,
      camTopDown: createSceneCamera({ yaw: 0, pitch: 0, zoom, target: [0, 0, 0] }),
    };
  }

  function ensureAlive() {
    if (disposed) throw new Error("RENDERER_ADAPTER_DISPOSED");
  }

  function emit(eventName, detail = {}) {
    for (const fn of listeners) {
      try {
        fn(eventName, detail);
      } catch {
        // Isolate observer failures from adapter state integrity.
      }
    }
  }

  function recordHistory(entry) {
    history.push(entry);
    if (history.length > 32) history.shift();
  }

  return {
    schema: RENDERER_ADAPTER_SCHEMA,

    onChange(fn) {
      if (typeof fn === "function") listeners.add(fn);
      return () => listeners.delete(fn);
    },

    getStatus() {
      return {
        schema: RENDERER_ADAPTER_SCHEMA,
        disposed,
        context_lost: contextLost,
        active_renderer: disposed ? "DISPOSED" : profile.active_renderer,
        fallback_triggered: profile.fallback_triggered,
        fallback_reason: profile.fallback_reason,
        active_graphics_contexts: disposed ? 0 : profile.active_graphics_contexts,
        threejs_status: profile.threejs_status,
        pixijs_status: profile.pixijs_status,
        dpr_cap: profile.dpr_cap,
        zoom_tier: semanticZoomTier(camera.zoom),
        browser_status: "BROWSER_UNOBSERVED",
      };
    },

    getSnapshot() {
      return {
        context_id: contextId,
        selected_id: selectedId,
        filter_text: filterText,
        exploded,
        camera: { ...camera, target: [...camera.target] },
        viewport: { ...viewport },
        zoom_tier: semanticZoomTier(camera.zoom),
        financial_summary: { ...financialSummary },
        status: this.getStatus(),
      };
    },

    getWorkspaceState() {
      return {
        schema: WORKSPACE_STATE_SCHEMA,
        operation_id: routingBinding.operation_id,
        diagnostic_ref: routingBinding.diagnostic_ref,
        source_revision: routingBinding.source_revision,
        projection_revision: routingBinding.projection_revision,
        knowledge_date: asOfDate,
        mode: routingBinding.mode,
        context_id: contextId,
        semantic_scale: semanticZoomTier(camera.zoom),
        selected_entity_id: selectedId,
        highlighted_relationship: highlightedRelationship ? { ...highlightedRelationship } : null,
        evidence_panel_open: evidencePanelOpen,
        proposals_visible: proposalsVisible,
        ghost_financial_delta_usd: "0.00",
        confirmed_recovery_usd: "0.00",
        financial_authority: "NONE",
        compliance_authority: "NONE",
        live_inference: "HOLD",
        browser_status: "BROWSER_UNOBSERVED",
      };
    },

    setRoutingBinding(nextBinding = {}) {
      ensureAlive();
      routingBinding = {
        operation_id: String(nextBinding.operation_id || routingBinding.operation_id),
        diagnostic_ref: String(nextBinding.diagnostic_ref || routingBinding.diagnostic_ref),
        source_revision: String(nextBinding.source_revision || routingBinding.source_revision),
        projection_revision: String(nextBinding.projection_revision || routingBinding.projection_revision),
        mode: MODE_SET.has(String(nextBinding.mode || "")) ? String(nextBinding.mode) : routingBinding.mode,
        knowledge_date: isValidIsoDate(nextBinding.knowledge_date) ? nextBinding.knowledge_date : routingBinding.knowledge_date,
      };
      if (isValidIsoDate(nextBinding.knowledge_date)) asOfDate = nextBinding.knowledge_date;
      return { ...routingBinding };
    },

    dispatchVisualAction(rawAction, expectedBinding = routingBinding, validEntityIds = null) {
      ensureAlive();
      const check = validateVisualAction(rawAction, expectedBinding, validEntityIds);
      if (!check.accepted) {
        emit("visual_action_rejected", check);
        return check;
      }
      const { action, params } = check;
      if (action === "SET_CONTEXT") {
        this.setContext(params.context_id);
      } else if (action === "FOCUS_ENTITY") {
        this.selectEntity(params.entity_id);
        camera = clampCameraBounds({ ...camera, zoom: Math.max(camera.zoom, 1.42) }, viewport);
        emit("camera", { camera: { ...camera, target: [...camera.target] }, zoom_tier: semanticZoomTier(camera.zoom) });
      } else if (action === "HIGHLIGHT_RELATIONSHIP") {
        highlightedRelationship = { source_id: params.source_id, target_id: params.target_id };
        emit("highlight_relationship", { ...highlightedRelationship });
      } else if (action === "SHOW_EVIDENCE") {
        this.selectEntity(params.entity_id);
        evidencePanelOpen = true;
        emit("show_evidence", { entity_id: params.entity_id });
      } else if (action === "SET_SEMANTIC_SCALE") {
        const z = params.semantic_scale === "MACRO" ? 0.65 : params.semantic_scale === "MICRO" ? 1.55 : 0.96;
        camera = clampCameraBounds({ ...camera, zoom: z }, viewport);
        emit("camera", { camera: { ...camera, target: [...camera.target] }, zoom_tier: semanticZoomTier(camera.zoom) });
      } else if (action === "SET_AS_OF") {
        asOfDate = params.as_of_date;
        routingBinding = { ...routingBinding, knowledge_date: asOfDate };
        emit("as_of", { as_of_date: asOfDate });
      } else if (action === "SHOW_PROPOSAL") {
        proposalsVisible = Boolean(params.visible);
        emit("proposals_visible", { visible: proposalsVisible });
      } else if (action === "FIT_SELECTION") {
        this.fitToSelection();
      } else if (action === "RESET_VIEW") {
        highlightedRelationship = null;
        evidencePanelOpen = false;
        proposalsVisible = false;
        this.resetCamera();
      } else if (action === "ABSTAIN") {
        emit("abstain", { reason: params.reason });
      }
      recordHistory({ type: "visual_action", action, params });
      return {
        ...check,
        workspace_state: this.getWorkspaceState(),
      };
    },

    getWorld() {
      return buildIndustrialWorldGeometry({
        exploded,
        contextId,
        filterText,
        scaleTier: semanticZoomTier(camera.zoom),
        stageDigests,
        districtCounts,
      });
    },

    setStageDigests(digests = {}) {
      ensureAlive();
      const next = {};
      if (digests && typeof digests === "object") {
        for (const st of DETERMINISTIC_CONDUIT_STAGES) {
          const val = digests[st.id];
          if (typeof val === "string" && /^[a-f0-9]{64}$/i.test(val)) {
            next[st.id] = val.toLowerCase();
          }
        }
      }
      stageDigests = next;
      emit("stage_digests", { ...stageDigests });
      return { ...stageDigests };
    },

    setDistrictCounts(counts = {}) {
      ensureAlive();
      districtCounts = counts && typeof counts === "object" ? { ...counts } : {};
      emit("district_counts", { ...districtCounts });
      return { ...districtCounts };
    },

    getEvidenceStateVisual(rawState) {
      return getEvidenceStateVisual(rawState);
    },

    setViewport(nextViewport) {
      ensureAlive();
      viewport = {
        width: Math.max(1, Number(nextViewport?.width) || viewport.width),
        height: Math.max(1, Number(nextViewport?.height) || viewport.height),
      };
      camera = clampCameraBounds(camera, viewport);
      emit("viewport", viewport);
      return { ...viewport };
    },

    setContext(nextContextId) {
      ensureAlive();
      const key = String(nextContextId || "business");
      if (!CONTEXT_ENVIRONMENTS[key]) return contextId;
      contextId = key;
      recordHistory({ type: "context", value: contextId });
      emit("context", { context_id: contextId });
      return contextId;
    },

    setFilter(nextFilter) {
      ensureAlive();
      filterText = String(nextFilter || "");
      emit("filter", { filter_text: filterText });
      return filterText;
    },

    selectEntity(id) {
      ensureAlive();
      selectedId = id ? String(id) : null;
      recordHistory({ type: "select", value: selectedId });
      emit("select", { selected_id: selectedId });
      return selectedId;
    },

    setExploded(nextExploded) {
      ensureAlive();
      exploded = Boolean(nextExploded);
      emit("exploded", { exploded });
      return exploded;
    },

    setFinancialSummary(summary = {}) {
      ensureAlive();
      // Preserve financial authority lock and zero-ghost contract strictly.
      financialSummary = {
        observed_exposure_usd: typeof summary.observed_exposure_usd === "string" ? summary.observed_exposure_usd : financialSummary.observed_exposure_usd,
        ghost_financial_delta_usd: summary.ghost_financial_delta_usd === "0.00" ? "0.00" : financialSummary.ghost_financial_delta_usd,
        confirmed_recovery_usd: summary.confirmed_recovery_usd === "0.00" ? "0.00" : financialSummary.confirmed_recovery_usd,
        financial_authority: "NONE",
      };
      return { ...financialSummary };
    },

    updateCamera(patch = {}) {
      ensureAlive();
      camera = clampCameraBounds({ ...camera, ...patch }, viewport);
      emit("camera", { camera: { ...camera, target: [...camera.target] }, zoom_tier: semanticZoomTier(camera.zoom) });
      return { ...camera, target: [...camera.target] };
    },

    fitToSelection() {
      ensureAlive();
      const world = this.getWorld();
      const found = world.districts.find((d) => d.id === selectedId);
      const target = found ? [...found.world_xyz] : [0, 0, 0.2];
      camera = clampCameraBounds({ ...camera, target, zoom: found ? 1.45 : 0.92, panX: 0, panY: 0 }, viewport);
      emit("camera", { camera: { ...camera, target: [...camera.target] }, fit_target: selectedId || "core:company_hub" });
      return { ...camera, target: [...camera.target] };
    },

    resetCamera() {
      ensureAlive();
      camera = createSceneCamera({});
      emit("camera", { camera: { ...camera, target: [...camera.target] }, reset: true });
      return { ...camera, target: [...camera.target] };
    },

    searchDistricts(query) {
      const q = String(query || "").trim().toLowerCase();
      const world = this.getWorld();
      if (!q) return world.districts;
      return world.districts.filter((d) =>
        `${d.id} ${d.branch} ${d.label} ${d.layer} ${d.housing}`.toLowerCase().includes(q)
      );
    },

    getBreadcrumbs() {
      const crumbs = [
        { level: "MACRO", id: "core:company_hub", label: "VALEXII / DISPATER" },
        { level: "CONTEXT", id: `ctx:${contextId}`, label: CONTEXT_ENVIRONMENTS[contextId].label },
      ];
      if (selectedId) {
        const hit = CANONICAL_DISTRICTS.find((d) => d.id === selectedId);
        crumbs.push({
          level: semanticZoomTier(camera.zoom),
          id: selectedId,
          label: hit ? hit.label : selectedId,
        });
      }
      return crumbs;
    },

    projectOverviewMiniMap(mapSize = { width: 160, height: 100 }) {
      const { mw, mh, camTopDown } = miniMapCamera(mapSize);
      const world = this.getWorld();
      const items = world.districts.map((d) => {
        const p = worldToScreen(d.world_xyz, camTopDown, { width: mw, height: mh });
        return {
          id: d.id,
          label: d.label,
          x: Math.round(Math.max(4, Math.min(mw - 4, p.x)) * 100) / 100,
          y: Math.round(Math.max(4, Math.min(mh - 4, p.y)) * 100) / 100,
          raw_x: Math.round(p.x * 1000) / 1000,
          raw_y: Math.round(p.y * 1000) / 1000,
          density: d.density || 1,
          selected: d.id === selectedId,
          accent: d.accent,
          badge: d.state_visual?.badge || "[MISSING]",
          shape: d.state_visual?.shape || "square_dashed_hollow",
        };
      });
      const frustumWorld = computeViewportFrustumBounds(camera, viewport);
      const frustumPts = frustumWorld.corners_world.map((pt) => {
        const mp = worldToScreen(pt, camTopDown, { width: mw, height: mh });
        return {
          x: Math.round(Math.max(0, Math.min(mw, mp.x)) * 100) / 100,
          y: Math.round(Math.max(0, Math.min(mh, mp.y)) * 100) / 100,
        };
      });
      const fx = frustumPts.map((p) => p.x);
      const fy = frustumPts.map((p) => p.y);
      return {
        width: mw,
        height: mh,
        exploded,
        dpr_cap: profile.dpr_cap,
        camera_zoom: camera.zoom,
        viewport: { ...viewport },
        items,
        frustum_bounds: {
          corners_map: frustumPts,
          min_x: Math.min(...fx),
          max_x: Math.max(...fx),
          min_y: Math.min(...fy),
          max_y: Math.max(...fy),
        },
        evidence_conduit_count: world.evidence_conduits.filter((c) => c.illuminated).length,
      };
    },

    invertMiniMapPointToCamera(point, mapSize = { width: 160, height: 100 }) {
      ensureAlive();
      const { mw, mh, camTopDown } = miniMapCamera(mapSize);
      const clampedX = Math.max(0, Math.min(mw, Number(point?.x) || 0));
      const clampedY = Math.max(0, Math.min(mh, Number(point?.y) || 0));
      const worldPt = screenToWorld({ x: clampedX, y: clampedY }, camTopDown, { width: mw, height: mh }, 0);
      camera = clampCameraBounds(
        {
          ...camera,
          target: [worldPt[0], worldPt[1], camera.target[2]],
          panX: 0,
          panY: 0,
        },
        viewport,
      );
      emit("camera", { camera: { ...camera, target: [...camera.target] }, source: "MINIMAP_CLICK_TO_PAN" });
      return {
        world_target: worldPt,
        camera: { ...camera, target: [...camera.target] },
        projected_back: worldToScreen([worldPt[0], worldPt[1], 0], camTopDown, { width: mw, height: mh }),
      };
    },

    handleContextLost() {
      if (disposed) return this.getStatus();
      contextLost = true;
      profile = selectRendererProfile({ ...capabilities, contextLost: true });
      emit("context_lost", this.getStatus());
      return this.getStatus();
    },

    handleContextRestored() {
      if (disposed) return this.getStatus();
      contextLost = false;
      profile = selectRendererProfile({ ...capabilities, contextLost: false });
      emit("context_restored", this.getStatus());
      return this.getStatus();
    },

    switchRendererProfile(requestedProfile) {
      ensureAlive();
      capabilities = { ...capabilities, requestedProfile: String(requestedProfile || "CANVAS2D_ORTHOGRAPHIC") };
      profile = selectRendererProfile({ ...capabilities, contextLost });
      emit("renderer_profile", this.getStatus());
      return this.getStatus();
    },

    dispose() {
      if (disposed) return;
      disposed = true;
      listeners.clear();
      history.length = 0;
    },
  };
}
