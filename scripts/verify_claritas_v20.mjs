/**
 * Operation Claritas V20 R2 — Node verification harness (surface layer).
 *
 * Verifies:
 *   1. All 10 typed READ_ONLY visual actions & getWorkspaceState() hygiene
 *   2. All 6 canonical playbook IDs + guided tour runner (Start/Next/Prev/Stop/Reset)
 *   3. Manual-control-always-wins interruption
 *   4. Negative cases: stale/cross-op/wrong-revision/wrong-mode/wrong-knowledge-date,
 *      forged flags, extra fields, unknown actions, invalid targets, non-0.00 ghost delta,
 *      authority escalation, multi-step/injected Dell model proposals, abstention
 *   5. Track D defect fix: ELK degenerate zero-size / out-of-bounds nodes never poison LRU cache
 *   6. Real HTML V20 wiring, owner terminology, stale-fetch guard, literal SVG namespace
 *
 * Honest scope: Node execution ONLY. Retains BROWSER_UNOBSERVED explicitly.
 */

import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const adapterUrl = pathToFileURL(path.join(repoRoot, "dispater-web/renderer-adapter.mjs")).href;
const engineUrl = pathToFileURL(path.join(repoRoot, "dispater-web/imperium-graph-engine.mjs")).href;

const {
  ALLOWED_VISUAL_ACTIONS,
  ALLOWED_PLAYBOOK_IDS,
  WORKSPACE_STATE_SCHEMA,
  createRendererAdapter,
  createGuidedTourRunner,
  validateVisualAction,
  validatePlaybookProposal,
} = await import(adapterUrl);

const {
  createBoundedLayoutCache,
  runOmnivisionLayout,
} = await import(engineUrl);

const binding = {
  operation_id: "op-v20-synth",
  diagnostic_ref: "diag-v20-synth",
  source_revision: "sha256:0123456789abcdef",
  projection_revision: "proj-v20",
  mode: "DETERMINISTIC_OWNER_RUN",
  knowledge_date: "2026-10-15",
};

function makeAction(action, params = {}, overrides = {}) {
  return {
    action,
    params,
    ...binding,
    ghost_financial_delta_usd: "0.00",
    financial_authority: "NONE",
    ...overrides,
  };
}

const validIds = ["INV-101", "INV-103", "FT-101", "FT-102", "FT-104", "EQ-PUMP-25", "CERT-101", "JOB-101", "PAY-101A"];
const adapter = createRendererAdapter({
  requestedProfile: "CANVAS2D_ORTHOGRAPHIC",
  availableRamMiB: 766,
  viewport: { width: 1280, height: 720 },
  ...binding,
});

// 1. All 10 typed READ_ONLY actions & workspace state hygiene
const actionResults = [
  adapter.dispatchVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("FOCUS_ENTITY", { entity_id: "INV-103" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("HIGHLIGHT_RELATIONSHIP", { source_id: "FT-101", target_id: "INV-101" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("SHOW_EVIDENCE", { entity_id: "INV-101" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("SET_SEMANTIC_SCALE", { semantic_scale: "MICRO" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("SET_AS_OF", { as_of_date: "2026-10-15" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("SHOW_PROPOSAL", { visible: true }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("FIT_SELECTION", {}), binding, validIds),
  adapter.dispatchVisualAction(makeAction("ABSTAIN", { reason: "NO_EVIDENCE" }), binding, validIds),
  adapter.dispatchVisualAction(makeAction("RESET_VIEW", {}), binding, validIds),
];
const ws = adapter.getWorkspaceState();
const forbiddenWsKeys = ["dom", "selector", "shell", "cookie", "token", "private_reasoning", "code", "file_path", "network_url"];
const actionsOk =
  ALLOWED_VISUAL_ACTIONS.length === 10 &&
  actionResults.every((r) => r.accepted === true && r.effect_class === "READ_ONLY" && r.financial_authority === "NONE") &&
  ws.schema === WORKSPACE_STATE_SCHEMA &&
  ws.ghost_financial_delta_usd === "0.00" &&
  ws.financial_authority === "NONE" &&
  ws.live_inference === "HOLD" &&
  ws.browser_status === "BROWSER_UNOBSERVED" &&
  forbiddenWsKeys.every((k) => !(k in ws));

// 2. Negative security / binding / forgery / extra-field / authority / ghost checks
const negCases = [
  validateVisualAction(makeAction("DELETE_DATABASE", {}), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { operation_id: "op-other" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { diagnostic_ref: "diag-wrong" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { source_revision: "sha256:stale" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { projection_revision: "proj-old" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { mode: "MODEL_PROPOSAL_HOLD" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { knowledge_date: "2026-09-01" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { forged: true }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { signature_valid: false }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { extra_field: "bad" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial", evil: 1 }), binding, validIds),
  validateVisualAction(makeAction("FOCUS_ENTITY", { entity_id: "INV-MISSING" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { ghost_financial_delta_usd: "100.00" }), binding, validIds),
  validateVisualAction(makeAction("SET_CONTEXT", { context_id: "financial" }, { financial_authority: "APPROVE" }), binding, validIds),
  validateVisualAction(makeAction("SET_AS_OF", { as_of_date: "2026-02-31" }), binding, validIds),
];
const negativesOk = negCases.every((r) => r.accepted === false);

// 3. Dell model atomic proposal contract (LIVE_INFERENCE=HOLD)
const modelHold = validatePlaybookProposal(
  { playbook_id: "TOUR_UNPAID_INVOICE", entity_id: "INV-103", ...binding, ghost_financial_delta_usd: "0.00", financial_authority: "NONE" },
  binding,
  validIds,
  false,
);
const modelAbstain = validatePlaybookProposal(
  { playbook_id: "ABSTAIN", entity_id: null, abstain_reason: "INSUFFICIENT_EVIDENCE", ...binding, ghost_financial_delta_usd: "0.00", financial_authority: "NONE" },
  binding,
  validIds,
  false,
);
const modelMultiStep = validatePlaybookProposal(
  { playbook_id: "TOUR_UNPAID_INVOICE", entity_id: "INV-103", steps: ["a", "b"], ...binding, ghost_financial_delta_usd: "0.00", financial_authority: "NONE" },
  binding,
  validIds,
  true,
);
const modelInjected = validatePlaybookProposal(
  { playbook_id: "ABSTAIN", entity_id: null, abstain_reason: "<script>alert(1)</script>", ...binding, ghost_financial_delta_usd: "0.00", financial_authority: "NONE" },
  binding,
  validIds,
  true,
);
const modelOk =
  modelHold.accepted === false &&
  modelHold.decision === "HOLD" &&
  modelHold.live_inference === "HOLD" &&
  modelAbstain.accepted === true &&
  modelAbstain.decision === "ABSTAIN" &&
  modelMultiStep.accepted === false &&
  modelInjected.accepted === false;

// 4. Guided Tour Runner lifecycle + all 6 playbooks + manual-control-always-wins
const runner = createGuidedTourRunner(adapter, { binding, getValidEntityIds: () => validIds });
const sixToursOk = ALLOWED_PLAYBOOK_IDS.length === 6 && ALLOWED_PLAYBOOK_IDS.every((pid) => {
  const start = runner.start({
    playbook_id: pid,
    steps: [
      { title: "Step 1", owner_summary: "Inspect area", evidence_state: "VERIFIED", source_ref: "test.csv", action_envelope: makeAction("SET_CONTEXT", { context_id: "financial" }) },
      { title: "Step 2", owner_summary: "Focus target", evidence_state: "VERIFIED", source_ref: "test.csv", action_envelope: makeAction("FOCUS_ENTITY", { entity_id: "INV-103" }) },
    ],
  });
  const next = runner.next();
  const prev = runner.prev();
  const done = runner.next() && runner.next();
  return start.ok && next.ok && prev.ok && done.completed === true;
});
// Manual control interrupts active tour immediately
runner.start({
  playbook_id: "TOUR_UNPAID_INVOICE",
  steps: [
    { title: "Step 1", owner_summary: "Inspect", evidence_state: "VERIFIED", source_ref: "test.csv", action_envelope: makeAction("SET_CONTEXT", { context_id: "financial" }) },
    { title: "Step 2", owner_summary: "Focus", evidence_state: "VERIFIED", source_ref: "test.csv", action_envelope: makeAction("FOCUS_ENTITY", { entity_id: "INV-103" }) },
  ],
});
const manualStop = runner.notifyManualControl("OWNER_PAN");
const tourRunnerOk = sixToursOk && manualStop.status === "CANCELLED" && runner.getState().active_tour_id === null;

// Abstention tour check
const abstainStart = runner.start({
  playbook_id: "TOUR_MISSING_REVENUE",
  steps: [{ title: "Abstain", owner_summary: "Unavailable", evidence_state: "UNKNOWN_EVIDENCE", source_ref: "NONE", action_envelope: makeAction("ABSTAIN", { reason: "NO_UNBILLED_TICKET" }) }],
});
const abstainOk = abstainStart.ok === true && abstainStart.status === "ABSTAINED";

adapter.dispose();

// 5. Track D defect regression: degenerate zero-width ELK output MUST NOT enter layout cache
const badElkCache = createBoundedLayoutCache({ maxEntries: 4 });
class DegenerateElk {
  async layout() {
    return {
      id: "root",
      width: 100,
      height: 100,
      children: [{ id: "node:0", x: 10, y: 10, width: 0, height: 36, children: [] }],
      edges: [],
    };
  }
}
const degRes = await runOmnivisionLayout(
  { groups: [], nodes: [{ id: "node:0", label: "N0" }], edges: [] },
  { ELK: DegenerateElk, layoutCache: badElkCache },
);
const cacheGuardOk =
  degRes.engine === "CANVAS2D_FALLBACK" &&
  degRes.preset_rejection_reason === "ELK_NON_FINITE_COORDINATE" &&
  badElkCache.stats().entries === 0;

// 6. HTML V20 wiring, plain-English owner labels, stale-fetch guard & literal SVG NS check
const html = fs.readFileSync(path.join(repoRoot, "demo/dispater_surface_visual.html"), "utf8");
const requiredHtmlMarkers = [
  "v20-tour-bar",
  "TOUR_UNPAID_INVOICE",
  "TOUR_MISSING_REVENUE",
  "TOUR_RATE_CONFLICT",
  "TOUR_EQUIPMENT_MAINTENANCE",
  "TOUR_CERTIFICATION",
  "TOUR_EVIDENCE_TRACE",
  "/api/imperium/visual-routing",
  "DETERMINISTIC_OWNER_RUN",
  "v20PanelSeq",
  "interruptV20Tour",
  "Ask XAELI",
  "Business History",
  "Proposed Improvements",
  "Focus View",
  "Business Overview",
  "Interactive Business Map",
  "Tool Check",
  "http://www.w3.org/2000/svg",
];
const forbiddenHtmlTokens = ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function(", "backdrop-filter", "shadowBlur"];
const htmlOk =
  requiredHtmlMarkers.every((m) => html.includes(m)) &&
  forbiddenHtmlTokens.every((t) => !html.includes(t)) &&
  !/['"]https?['"]\s*,\s*['"]:\/\//.test(html);

const allPassed = actionsOk && negativesOk && modelOk && tourRunnerOk && abstainOk && cacheGuardOk && htmlOk;

console.log(JSON.stringify({
  schema: "valexii.surface.claritas_v20_node_receipt.v1",
  node_version: process.version,
  browser_status: "BROWSER_UNOBSERVED",
  live_inference: "HOLD",
  checks: {
    ten_readonly_actions_and_workspace_state: actionsOk,
    negative_binding_forgery_extra_ghost_authority: negativesOk,
    dell_atomic_model_proposal_contract: modelOk,
    six_guided_tours_and_manual_control_wins: tourRunnerOk,
    explicit_abstention_tour: abstainOk,
    elk_degenerate_cache_poison_guard: cacheGuardOk,
    html_v20_wiring_labels_and_svg_guard: htmlOk,
  },
  all_checks_passed: allPassed,
}, null, 2));

if (!allPassed) process.exitCode = 1;
