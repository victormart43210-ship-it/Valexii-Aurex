/**
 * IMPERIUM Dual-Environment Graph & Hierarchical Layout Engine (surface layer).
 *
 * Executes authentic optional upstream libraries when provided:
 *   - Eclipse Layout Kernel (elkjs 0.12.2, EPL-2.0) for OMNIVISION compound layout
 *   - Cytoscape.js (3.35.1, MIT) for IMPERIUM interactive relationship inspection
 *
 * Falls back cleanly to deterministic Canvas2D grid coordinates when optional
 * upstream libraries are absent. Zero CDN, zero eval, zero DOM innerHTML.
 */

export const ENGINE_SCHEMA = "valexii.imperium.graph_engine.v1";
export const MAX_VISIBLE_NODES = 500;
export const MAX_VISIBLE_EDGES = 1500;
export const DEFAULT_LAYOUT_CACHE_MAX_ENTRIES = 16;
export const EDGE_BUDGET_RATIONALE =
  "Bounded to 1500 visible edges (avg degree <= 3.0 at the 500-node cap) to keep ELK layered routing and Cytoscape rendering deterministic and within low-RAM browser/Node budgets.";

/**
 * Create a bounded LRU digest-keyed layout cache with finite-coordinate
 * integrity verification on every read so corrupt entries never enter rendering.
 * @param {{ maxEntries?: number }} [options]
 */
export function createBoundedLayoutCache(options = {}) {
  const maxEntries = Math.max(1, Math.min(64, Number(options.maxEntries ?? DEFAULT_LAYOUT_CACHE_MAX_ENTRIES)));
  const store = new Map();
  let hits = 0;
  let misses = 0;
  let evictions = 0;
  let rejectedCorrupt = 0;

  function entriesValid(entry) {
    if (!entry || typeof entry !== "object" || !Array.isArray(entry.nodes)) return false;
    for (const n of entry.nodes) {
      if (!n || typeof n !== "object") return false;
      if (
        typeof n.x !== "number" || !Number.isFinite(n.x) || Math.abs(n.x) > 1e6 ||
        typeof n.y !== "number" || !Number.isFinite(n.y) || Math.abs(n.y) > 1e6 ||
        typeof n.width !== "number" || !Number.isFinite(n.width) || n.width <= 0 ||
        typeof n.height !== "number" || !Number.isFinite(n.height) || n.height <= 0
      ) {
        return false;
      }
    }
    return true;
  }

  return {
    get(cacheKey) {
      const key = String(cacheKey || "");
      if (!key || !store.has(key)) {
        misses += 1;
        return null;
      }
      const val = store.get(key);
      if (!entriesValid(val)) {
        store.delete(key);
        rejectedCorrupt += 1;
        return null;
      }
      // Refresh LRU ordering
      store.delete(key);
      store.set(key, val);
      hits += 1;
      return {
        ...val,
        nodes: val.nodes.map((n) => ({ ...n })),
      };
    },
    set(cacheKey, payload) {
      const key = String(cacheKey || "");
      if (!key || !payload || typeof payload !== "object") return false;
      if (store.has(key)) store.delete(key);
      while (store.size >= maxEntries) {
        const oldestKey = store.keys().next().value;
        store.delete(oldestKey);
        evictions += 1;
      }
      store.set(key, {
        cache_key: key,
        nodes: Array.isArray(payload.nodes) ? payload.nodes.map((n) => ({ ...n })) : [],
        width: Number.isFinite(payload.width) ? payload.width : 320,
        height: Number.isFinite(payload.height) ? payload.height : 120,
        edge_count: Number.isFinite(payload.edge_count) ? payload.edge_count : 0,
      });
      return true;
    },
    clear() {
      store.clear();
    },
    stats() {
      return { max_entries: maxEntries, entries: store.size, hits, misses, evictions, rejected_corrupt: rejectedCorrupt };
    },
  };
}

/**
 * Monotonic async layout sequence coordinator preventing stale out-of-order
 * layout results from overwriting newer filter/zoom/topology requests.
 */
export function createLayoutCoordinator() {
  let seq = 0;
  return {
    nextToken() {
      seq += 1;
      return seq;
    },
    isCurrent(token) {
      return token === seq;
    },
    currentToken() {
      return seq;
    },
  };
}

/**
 * Compute a deterministic FNV-1a/SHA-like 64-bit hex fingerprint usable in both
 * Node and browser without requiring Node's crypto module or async SubtleCrypto.
 * @param {string} text
 * @returns {string}
 */
export function deterministicFingerprintHex(text) {
  let h1 = 0x811c9dc5;
  let h2 = 0xcbf29ce4;
  const s = String(text || "");
  for (let i = 0; i < s.length; i += 1) {
    const ch = s.charCodeAt(i);
    h1 ^= ch;
    h1 = Math.imul(h1, 0x01000193) >>> 0;
    h2 ^= ch + (i & 0xff);
    h2 = Math.imul(h2, 0x85ebca6b) >>> 0;
  }
  return h1.toString(16).padStart(8, "0") + h2.toString(16).padStart(8, "0");
}

/**
 * Bind graph identity, renderer version, and layout settings into one cache key.
 * @param {object} projection
 * @param {string} rendererVersion
 * @param {object} [layoutSettings]
 * @returns {string}
 */
export function computePresetCacheKey(projection, rendererVersion, layoutSettings = {}) {
  const nodes = Array.isArray(projection?.nodes) ? [...projection.nodes] : [];
  const edges = Array.isArray(projection?.edges) ? [...projection.edges] : [];
  const groups = Array.isArray(projection?.groups) ? [...projection.groups] : [];
  const idParts = [
    "G:" + groups.map((g) => `${normalizeEntityId(g.id)}:${normalizeEntityId(g.parent)}`).sort().join(","),
    "N:" + nodes.map((n) => normalizeEntityId(n.id)).sort().join(","),
    "E:" + edges.map((e) => `${normalizeEntityId(e.source)}->${normalizeEntityId(e.target)}:${normalizeEntityId(e.relation)}`).sort().join(","),
    "R:" + String(rendererVersion || "unknown"),
    "S:" + JSON.stringify(layoutSettings || {}),
  ].join("|");
  return `preset:${deterministicFingerprintHex(idParts)}:${nodes.length}:${edges.length}`;
}

/**
 * Validate cached/precomputed preset coordinates fail-closed.
 * Rejects stale keys, malformed structures, missing IDs, and non-finite coords.
 * @param {object} preset
 * @param {string} expectedCacheKey
 * @param {Iterable<string>} [requiredNodeIds]
 * @returns {{ valid: boolean, reason: string, positions: Array<object> }}
 */
export function validatePresetCoordinates(preset, expectedCacheKey, requiredNodeIds = []) {
  if (!preset || typeof preset !== "object") {
    return { valid: false, reason: "MALFORMED_PRESET", positions: [] };
  }
  if (typeof preset.cache_key !== "string" || preset.cache_key !== expectedCacheKey) {
    return { valid: false, reason: "STALE_PRESET_KEY", positions: [] };
  }
  if (!Array.isArray(preset.nodes)) {
    return { valid: false, reason: "MISSING_PRESET_NODES", positions: [] };
  }
  const seen = new Set();
  const clean = [];
  for (const item of preset.nodes) {
    if (!item || typeof item !== "object") {
      return { valid: false, reason: "MALFORMED_NODE_ENTRY", positions: [] };
    }
    const id = normalizeEntityId(item.id);
    if (!id || seen.has(id)) {
      return { valid: false, reason: "INVALID_OR_DUPLICATE_NODE_ID", positions: [] };
    }
    const x = item.x;
    const y = item.y;
    const w = item.width ?? 120;
    const h = item.height ?? 36;
    if (
      typeof x !== "number" || !Number.isFinite(x) || Math.abs(x) > 1e6 ||
      typeof y !== "number" || !Number.isFinite(y) || Math.abs(y) > 1e6 ||
      typeof w !== "number" || !Number.isFinite(w) || w <= 0 || w > 1e5 ||
      typeof h !== "number" || !Number.isFinite(h) || h <= 0 || h > 1e5
    ) {
      return { valid: false, reason: "NON_FINITE_OR_OUT_OF_BOUNDS_COORDINATE", positions: [] };
    }
    seen.add(id);
    clean.push({ id, x, y, width: w, height: h, depth: Number.isFinite(item.depth) ? item.depth : 0 });
  }
  for (const reqId of requiredNodeIds) {
    if (!seen.has(normalizeEntityId(reqId))) {
      return { valid: false, reason: "INCOMPLETE_PRESET_COVERAGE", positions: [] };
    }
  }
  return { valid: true, reason: "OK", positions: clean };
}

/**
 * Enforce hard visible node (<=500 incl. displayed compound groups) and edge
 * (<=1500) budgets BEFORE passing data to ELK or Cytoscape.
 * Repeated expansion requests can NEVER bypass this cap.
 *
 * @param {object} projection
 * @param {{ maxNodes?: number, maxEdges?: number, collapsedGroups?: Iterable<string> }} [options]
 * @returns {{
 *   boundedProjection: object,
 *   budget: {
 *     max_visible_nodes: number,
 *     max_visible_edges: number,
 *     edge_budget_rationale: string,
 *     total_source_groups: number,
 *     total_source_nodes: number,
 *     total_source_edges: number,
 *     visible_groups: number,
 *     visible_nodes: number,
 *     visible_total_incl_groups: number,
 *     visible_edges: number,
 *     omitted_node_count: number,
 *     omitted_group_count: number,
 *     omitted_edge_count: number,
 *     cap_applied: boolean,
 *     collapsed_for_budget: string[],
 *   }
 * }}
 */
export function applyGraphResourceBudget(projection, options = {}) {
  const maxNodes = Math.max(1, Math.min(MAX_VISIBLE_NODES, Number(options.maxNodes ?? MAX_VISIBLE_NODES)));
  const maxEdges = Math.max(0, Math.min(MAX_VISIBLE_EDGES, Number(options.maxEdges ?? MAX_VISIBLE_EDGES)));
  const collapsed = new Set(options.collapsedGroups || []);

  const srcGroups = [...(Array.isArray(projection?.groups) ? projection.groups : [])]
    .filter((g) => g && normalizeEntityId(g.id))
    .sort((a, b) => String(a.id).localeCompare(String(b.id)));
  const srcNodes = [...(Array.isArray(projection?.nodes) ? projection.nodes : [])]
    .filter((n) => n && normalizeEntityId(n.id))
    .sort((a, b) => String(a.id).localeCompare(String(b.id)));
  const srcEdges = [...(Array.isArray(projection?.edges) ? projection.edges : [])]
    .filter((e) => e && normalizeEntityId(e.id))
    .sort((a, b) => String(a.id).localeCompare(String(b.id)));

  // Cap displayed compound groups first so groups + leaf nodes ALWAYS <= maxNodes
  const maxGroups = Math.min(srcGroups.length, Math.max(0, Math.floor(maxNodes * 0.25)));
  const keptGroups = srcGroups.slice(0, maxGroups);
  const keptGroupIds = new Set(keptGroups.map((g) => normalizeEntityId(g.id)));
  const omittedGroupCount = Math.max(0, srcGroups.length - keptGroups.length);

  // Determine which groups are hidden by user collapse
  const groupParent = new Map(keptGroups.map((g) => [normalizeEntityId(g.id), g.parent ? normalizeEntityId(g.parent) : null]));
  function isHiddenByCollapse(gid) {
    let cur = gid;
    const seen = new Set();
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      if (collapsed.has(cur)) return true;
      cur = groupParent.get(cur) || null;
    }
    return false;
  }

  const leafBudget = Math.max(0, maxNodes - keptGroups.length);
  const collapsedForBudget = [];
  const keptNodes = [];
  const keptNodeIds = new Set();
  const hiddenByCollapseCount = { n: 0 };

  for (const n of srcNodes) {
    const nid = normalizeEntityId(n.id);
    const gid = n.group ? normalizeEntityId(n.group) : null;
    if (gid && keptGroupIds.has(gid) && isHiddenByCollapse(gid)) {
      hiddenByCollapseCount.n += 1;
      continue;
    }
    if (keptNodes.length >= leafBudget) {
      if (gid && keptGroupIds.has(gid) && !collapsedForBudget.includes(gid)) {
        collapsedForBudget.push(gid);
      }
      continue;
    }
    keptNodes.push(gid && !keptGroupIds.has(gid) ? { ...n, group: null } : n);
    keptNodeIds.add(nid);
  }

  const keptEdges = [];
  for (const e of srcEdges) {
    const s = normalizeEntityId(e.source);
    const t = normalizeEntityId(e.target);
    if (!keptNodeIds.has(s) || !keptNodeIds.has(t)) continue;
    if (keptEdges.length >= maxEdges) break;
    keptEdges.push(e);
  }

  const omittedNodeCount = Math.max(0, srcNodes.length - keptNodes.length);
  const omittedEdgeCount = Math.max(0, srcEdges.length - keptEdges.length);
  const capApplied =
    omittedNodeCount > hiddenByCollapseCount.n ||
    omittedGroupCount > 0 ||
    omittedEdgeCount > 0 ||
    collapsedForBudget.length > 0;

  return {
    boundedProjection: {
      ...(projection && typeof projection === "object" ? projection : {}),
      groups: keptGroups,
      nodes: keptNodes,
      edges: keptEdges,
    },
    budget: {
      max_visible_nodes: maxNodes,
      max_visible_edges: maxEdges,
      edge_budget_rationale: EDGE_BUDGET_RATIONALE,
      total_source_groups: srcGroups.length,
      total_source_nodes: srcNodes.length,
      total_source_edges: srcEdges.length,
      visible_groups: keptGroups.length,
      visible_nodes: keptNodes.length,
      visible_total_incl_groups: keptGroups.length + keptNodes.length,
      visible_edges: keptEdges.length,
      omitted_node_count: omittedNodeCount,
      omitted_group_count: omittedGroupCount,
      omitted_edge_count: omittedEdgeCount,
      cap_applied: capApplied,
      collapsed_for_budget: collapsedForBudget.sort(),
    },
  };
}

/**
 * Normalize an entity ID deterministically without mutating semantic identity.
 * @param {string} id
 * @returns {string}
 */
export function normalizeEntityId(id) {
  return String(id || "").trim();
}

/**
 * Build deterministic compound ELK graph from /api/imperium/graph-projection.
 * Supports expandable/collapsible groups via collapsedGroups Set/Array.
 *
 * @param {object} projection
 * @param {{ collapsedGroups?: Iterable<string>, direction?: "RIGHT"|"DOWN"|"LEFT"|"UP" }} [options]
 * @returns {object}
 */
export function buildOmnivisionElkGraph(projection, options = {}) {
  const collapsed = new Set(options.collapsedGroups || []);
  const direction = options.direction || "RIGHT";
  const groups = Array.isArray(projection?.groups) ? projection.groups : [];
  const nodes = Array.isArray(projection?.nodes) ? projection.nodes : [];
  const edges = Array.isArray(projection?.edges) ? projection.edges : [];

  const groupMap = new Map();
  for (const g of [...groups].sort((a, b) => String(a.id).localeCompare(String(b.id)))) {
    const gid = normalizeEntityId(g.id);
    if (!gid) continue;
    groupMap.set(gid, {
      id: gid,
      labels: [{ text: String(g.label || gid) }],
      layoutOptions: {
        "elk.padding": "[top=28,left=16,bottom=16,right=16]",
      },
      _parent: g.parent ? normalizeEntityId(g.parent) : null,
      _collapsed: collapsed.has(gid),
      children: [],
    });
  }

  // Track which groups are hidden inside a collapsed ancestor
  function isHiddenByCollapse(groupId) {
    let cur = groupId;
    const seen = new Set();
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      const entry = groupMap.get(cur);
      if (!entry) return false;
      if (entry._collapsed) return true;
      cur = entry._parent;
    }
    return false;
  }

  const visibleNodeIds = new Set();
  const nodeGroupRedirect = new Map();

  for (const n of [...nodes].sort((a, b) => String(a.id).localeCompare(String(b.id)))) {
    const nid = normalizeEntityId(n.id);
    const gid = n.group ? normalizeEntityId(n.group) : null;
    if (!nid) continue;
    if (gid && isHiddenByCollapse(gid)) {
      // Redirect edges from collapsed children to highest collapsed ancestor
      let redirect = gid;
      let cur = gid;
      while (cur) {
        const entry = groupMap.get(cur);
        if (!entry) break;
        if (entry._collapsed) redirect = cur;
        cur = entry._parent;
      }
      nodeGroupRedirect.set(nid, redirect);
      continue;
    }
    visibleNodeIds.add(nid);
    const leaf = {
      id: nid,
      width: Math.max(120, Math.min(260, String(n.label || nid).length * 7 + 28)),
      height: 36,
      labels: [{ text: String(n.label || nid) }],
    };
    const targetParent = gid && groupMap.has(gid) ? groupMap.get(gid) : null;
    if (targetParent) {
      targetParent.children.push(leaf);
    }
  }

  const roots = [];
  for (const [gid, entry] of groupMap.entries()) {
    const p = entry._parent;
    if (entry._collapsed) {
      entry.width = 180;
      entry.height = 48;
      entry.children = [];
    }
    const clean = {
      id: entry.id,
      labels: entry.labels,
      layoutOptions: entry.layoutOptions,
    };
    if (entry._collapsed) {
      clean.width = 180;
      clean.height = 48;
    } else {
      clean.children = entry.children;
    }
    groupMap.get(gid)._clean = clean;
  }

  for (const entry of groupMap.values()) {
    const p = entry._parent;
    if (p && groupMap.has(p)) {
      const parentEntry = groupMap.get(p);
      if (!parentEntry._collapsed) {
        parentEntry._clean.children.push(entry._clean);
      }
    } else {
      roots.push(entry._clean);
    }
  }

  // Filter & deduplicate edges to visible nodes/collapsed anchors
  const elkEdges = [];
  const seenEdgeKeys = new Set();
  for (const e of [...edges].sort((a, b) => String(a.id).localeCompare(String(b.id)))) {
    const srcRaw = normalizeEntityId(e.source);
    const dstRaw = normalizeEntityId(e.target);
    const src = visibleNodeIds.has(srcRaw) ? srcRaw : nodeGroupRedirect.get(srcRaw) || null;
    const dst = visibleNodeIds.has(dstRaw) ? dstRaw : nodeGroupRedirect.get(dstRaw) || null;
    if (!src || !dst || src === dst) continue;
    const dedupKey = `${src}->${dst}:${e.relation || "REL"}`;
    if (seenEdgeKeys.has(dedupKey)) continue;
    seenEdgeKeys.add(dedupKey);
    elkEdges.push({
      id: normalizeEntityId(e.id),
      sources: [src],
      targets: [dst],
    });
  }

  return {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": direction,
      "elk.hierarchyHandling": "INCLUDE_CHILDREN",
      "elk.spacing.nodeNode": "20",
      "elk.layered.spacing.nodeNodeBetweenLayers": "48",
    },
    children: roots,
    edges: elkEdges,
  };
}

/**
 * Compute deterministic fallback grid layout when optional elkjs is absent.
 * @param {object} elkGraph
 * @returns {object}
 */
export function fallbackCanvas2DLayout(elkGraph) {
  const positioned = [];
  let row = 0;
  function visit(node, depth, col) {
    positioned.push({
      id: node.id,
      x: col * 220,
      y: row * 56,
      width: node.width || 160,
      height: node.height || 36,
      depth,
    });
    row += 1;
    if (Array.isArray(node.children)) {
      for (const ch of node.children) {
        visit(ch, depth + 1, col + 1);
      }
    }
  }
  for (const ch of elkGraph.children || []) {
    visit(ch, 0, 0);
  }
  return {
    schema: ENGINE_SCHEMA,
    engine: "CANVAS2D_FALLBACK",
    upstream_executed: false,
    positioned_count: positioned.length,
    nodes: positioned,
    width: Math.max(320, ...positioned.map((n) => n.x + n.width)),
    height: Math.max(120, ...positioned.map((n) => n.y + n.height)),
  };
}

/**
 * Run OMNIVISION hierarchical layout using authentic ELK.js when provided,
 * otherwise fall back cleanly to Canvas2D deterministic coordinates.
 *
 * @param {object} projection
 * @param {{ ELK?: Function, collapsedGroups?: Iterable<string>, direction?: string }} [options]
 * @returns {Promise<object>}
 */
export async function runOmnivisionLayout(projection, options = {}) {
  const isCancelled = typeof options.isCancelled === "function" ? options.isCancelled : () => false;
  if (isCancelled()) {
    return {
      schema: ENGINE_SCHEMA,
      engine: "CANCELLED_STALE_REQUEST",
      upstream_executed: false,
      preset_used: false,
      cache_hit: false,
      cancelled: true,
      positioned_count: 0,
      nodes: [],
    };
  }
  const { boundedProjection, budget } = applyGraphResourceBudget(projection, {
    maxNodes: options.maxNodes,
    maxEdges: options.maxEdges,
    collapsedGroups: options.collapsedGroups,
  });
  const elkGraph = buildOmnivisionElkGraph(boundedProjection, options);
  const ELKCtor = options.ELK;
  const rendererVersion = String(options.rendererVersion || (typeof ELKCtor === "function" ? "elkjs@0.12.2" : "CANVAS2D_FALLBACK"));
  const layoutSettings = { direction: options.direction || "RIGHT", maxNodes: budget.max_visible_nodes, maxEdges: budget.max_visible_edges };
  const cacheKey = computePresetCacheKey(boundedProjection, rendererVersion, layoutSettings);
  const layoutCache = options.layoutCache && typeof options.layoutCache.get === "function" ? options.layoutCache : null;

  // Bounded digest-keyed cache hit avoids repeating expensive ELK runs
  if (layoutCache) {
    const cached = layoutCache.get(cacheKey);
    if (cached) {
      if (isCancelled()) {
        return {
          schema: ENGINE_SCHEMA,
          engine: "CANCELLED_STALE_REQUEST",
          upstream_executed: false,
          preset_used: false,
          cache_hit: true,
          cancelled: true,
          cache_key: cacheKey,
          positioned_count: 0,
          nodes: [],
          budget,
        };
      }
      return {
        schema: ENGINE_SCHEMA,
        engine: "LAYOUT_CACHE_VERIFIED",
        upstream_executed: false,
        preset_used: false,
        cache_hit: true,
        cancelled: false,
        cache_key: cacheKey,
        positioned_count: cached.nodes.length,
        edge_count: cached.edge_count,
        width: cached.width,
        height: cached.height,
        nodes: cached.nodes,
        budget,
      };
    }
  }

  // Use validated preset coordinates if supplied (and strictly reject stale/malformed/non-finite presets)
  let presetRejectionReason = null;
  if (options.preset) {
    const requiredIds = [];
    function collectIds(node) {
      if (node.id !== "root") requiredIds.push(node.id);
      for (const ch of node.children || []) collectIds(ch);
    }
    collectIds(elkGraph);
    const check = validatePresetCoordinates(options.preset, cacheKey, requiredIds);
    if (check.valid) {
      const xs = check.positions.map((n) => n.x + n.width);
      const ys = check.positions.map((n) => n.y + n.height);
      const width = xs.length ? Math.max(320, ...xs) : 320;
      const height = ys.length ? Math.max(120, ...ys) : 120;
      if (layoutCache) {
        layoutCache.set(cacheKey, { nodes: check.positions, width, height, edge_count: elkGraph.edges.length });
      }
      return {
        schema: ENGINE_SCHEMA,
        engine: "PRESET_CACHED_VERIFIED",
        upstream_executed: false,
        preset_used: true,
        cache_hit: false,
        cancelled: false,
        cache_key: cacheKey,
        positioned_count: check.positions.length,
        edge_count: elkGraph.edges.length,
        width,
        height,
        nodes: check.positions,
        budget,
      };
    }
    presetRejectionReason = check.reason;
  }

  if (typeof ELKCtor !== "function") {
    const fb = fallbackCanvas2DLayout(elkGraph);
    return {
      ...fb,
      cache_key: cacheKey,
      preset_used: false,
      cache_hit: false,
      cancelled: false,
      preset_rejection_reason: presetRejectionReason,
      budget,
    };
  }
  const elk = new ELKCtor();
  const laidOut = await elk.layout(elkGraph);
  if (isCancelled()) {
    return {
      schema: ENGINE_SCHEMA,
      engine: "CANCELLED_STALE_REQUEST",
      upstream_executed: true,
      preset_used: false,
      cache_hit: false,
      cancelled: true,
      cache_key: cacheKey,
      positioned_count: 0,
      nodes: [],
      budget,
    };
  }
  const flatNodes = [];
  let nonFiniteFound = false;
  function flatten(node, depth) {
    if (node.id !== "root") {
      const x = node.x ?? 0;
      const y = node.y ?? 0;
      const width = node.width ?? 0;
      const height = node.height ?? 0;
      if (
        ![x, y, width, height].every((v) => typeof v === "number" && Number.isFinite(v)) ||
        Math.abs(x) > 1e6 ||
        Math.abs(y) > 1e6 ||
        width <= 0 ||
        height <= 0 ||
        width > 1e5 ||
        height > 1e5
      ) {
        nonFiniteFound = true;
      }
      flatNodes.push({ id: node.id, x, y, width, height, depth });
    }
    for (const ch of node.children || []) {
      flatten(ch, depth + 1);
    }
  }
  flatten(laidOut, 0);
  if (nonFiniteFound) {
    const fb = fallbackCanvas2DLayout(elkGraph);
    return {
      ...fb,
      cache_key: cacheKey,
      preset_used: false,
      cache_hit: false,
      cancelled: false,
      preset_rejection_reason: "ELK_NON_FINITE_COORDINATE",
      budget,
    };
  }
  const edgeCount = Array.isArray(laidOut.edges) ? laidOut.edges.length : 0;
  const outWidth = laidOut.width ?? 0;
  const outHeight = laidOut.height ?? 0;
  if (layoutCache) {
    layoutCache.set(cacheKey, { nodes: flatNodes, width: outWidth, height: outHeight, edge_count: edgeCount });
  }
  return {
    schema: ENGINE_SCHEMA,
    engine: "ELKJS_LAYERED_HIERARCHICAL",
    upstream_executed: true,
    preset_used: false,
    cache_hit: false,
    cancelled: false,
    preset_rejection_reason: presetRejectionReason,
    cache_key: cacheKey,
    positioned_count: flatNodes.length,
    edge_count: edgeCount,
    width: outWidth,
    height: outHeight,
    nodes: flatNodes,
    graph: laidOut,
    budget,
  };
}

/**
 * Build Cytoscape.js element list preserving observed vs inferred distinctions.
 * @param {object} projection
 * @returns {Array<object>}
 */
export function buildImperiumCytoscapeElements(projection) {
  const nodes = Array.isArray(projection?.nodes) ? projection.nodes : [];
  const edges = Array.isArray(projection?.edges) ? projection.edges : [];
  const nodeIds = new Set();
  const elements = [];

  for (const n of [...nodes].sort((a, b) => String(a.id).localeCompare(String(b.id)))) {
    const id = normalizeEntityId(n.id);
    if (!id || nodeIds.has(id)) continue;
    nodeIds.add(id);
    elements.push({
      group: "nodes",
      data: {
        id,
        label: String(n.label || id),
        kind: String(n.kind || "node"),
        layer: String(n.layer || "audit"),
        group: String(n.group || ""),
        observation_class: String(n.observation_class || "OBSERVED_ARTIFACT"),
        source_anchor: String(n.source_anchor || ""),
        sha256: String(n.sha256 || ""),
        financial_authority: String(n.financial_authority || "NONE"),
        exposure_usd: n.exposure_usd != null ? String(n.exposure_usd) : null,
      },
      classes: String(n.kind || "node"),
    });
  }

  for (const e of [...edges].sort((a, b) => String(a.id).localeCompare(String(b.id)))) {
    const id = normalizeEntityId(e.id);
    const source = normalizeEntityId(e.source);
    const target = normalizeEntityId(e.target);
    if (!id || !nodeIds.has(source) || !nodeIds.has(target)) continue;
    const evClass = e.evidence_class === "inferred" ? "inferred" : "observed";
    elements.push({
      group: "edges",
      data: {
        id,
        source,
        target,
        relation: String(e.relation || "RELATED"),
        evidence_class: evClass,
        financial_authority: String(e.financial_authority || "NONE"),
      },
      classes: evClass,
    });
  }
  return elements;
}

/**
 * Create an interactive IMPERIUM graph controller backed by authentic Cytoscape.js
 * (headless in Node or mounted to a container in browser), with honest fallback.
 *
 * @param {object} projection
 * @param {{ cytoscape?: Function, container?: any, headless?: boolean }} [options]
 */
export function createImperiumGraphController(projection, options = {}) {
  const { boundedProjection, budget } = applyGraphResourceBudget(projection, {
    maxNodes: options.maxNodes,
    maxEdges: options.maxEdges,
    collapsedGroups: options.collapsedGroups,
  });
  const elements = buildImperiumCytoscapeElements(boundedProjection);
  const cytoFn = options.cytoscape;

  if (typeof cytoFn !== "function") {
    return {
      engine: "CANVAS2D_FALLBACK",
      upstream_executed: false,
      budget,
      nodeCount: () => elements.filter((e) => e.group === "nodes").length,
      edgeCount: () => elements.filter((e) => e.group === "edges").length,
      inspectUpstream: () => [],
      inspectDownstream: () => [],
      isolateComponent: () => ({ nodes: [], edges: [] }),
      filterEvidenceClass: (cls) =>
        elements.filter((e) => e.group === "edges" && (cls === "all" || e.data.evidence_class === cls)).length,
      getEvidenceDetail: (id) => elements.find((e) => e.group === "nodes" && e.data.id === id)?.data || null,
      shortestPath: () => [],
      destroy: () => {},
    };
  }

  const cy = cytoFn({
    container: options.container || undefined,
    headless: options.headless !== undefined ? options.headless : !options.container,
    elements,
  });

  return {
    engine: "CYTOSCAPE_JS",
    upstream_executed: true,
    version: cytoFn.version || "UNKNOWN",
    budget,
    nodeCount: () => cy.nodes().length,
    edgeCount: () => cy.edges().length,
    selectNode: (id) => {
      cy.nodes().unselect();
      const target = cy.getElementById(id);
      if (target && target.length > 0) {
        target.select();
        return target.data();
      }
      return null;
    },
    inspectUpstream: (id) => {
      const target = cy.getElementById(id);
      if (!target || target.length === 0) return [];
      return target.predecessors().nodes().map((n) => n.id()).sort();
    },
    inspectDownstream: (id) => {
      const target = cy.getElementById(id);
      if (!target || target.length === 0) return [];
      return target.successors().nodes().map((n) => n.id()).sort();
    },
    isolateComponent: (id) => {
      const target = cy.getElementById(id);
      if (!target || target.length === 0) return { nodes: [], edges: [] };
      const hood = target.closedNeighborhood();
      return {
        nodes: hood.nodes().map((n) => n.id()).sort(),
        edges: hood.edges().map((e) => e.id()).sort(),
      };
    },
    filterEvidenceClass: (cls) => {
      if (cls === "all") return cy.edges().length;
      return cy.edges(`edge.${cls}`).length;
    },
    shortestPath: (srcId, dstId) => {
      const res = cy.elements().aStar({
        root: cy.getElementById(srcId),
        goal: cy.getElementById(dstId),
        directed: true,
      });
      if (!res || !res.found) return [];
      return res.path.nodes().map((n) => n.id());
    },
    getEvidenceDetail: (id) => {
      const target = cy.getElementById(id);
      return target && target.length > 0 ? target.data() : null;
    },
    destroy: () => cy.destroy(),
  };
}
