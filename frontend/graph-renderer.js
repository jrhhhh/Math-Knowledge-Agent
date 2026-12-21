/* Precision Celestial Atlas Renderer: deterministic topology force layout,
   prerequisite DAG flow, curved directed edges, Obsidian-style focus spotlight,
   semantic zoom labels, live filters, and mastery halo rings. Zero idle rAF. */
(() => {
  const root = document.getElementById('graphCanvas');
  if (!root) return;
  const NS = 'http://www.w3.org/2000/svg';

  const RELATION_LABELS = {
    prerequisite: '前置知识',
    supports: '支撑理解',
    defines: '定义',
    property_of: '性质',
    uses: '使用',
    equivalent_to: '等价',
    generalizes: '推广',
    specializes: '特化',
    related: '相关',
  };

  const TYPE_PALETTE = {
    concept: '#38BDF8',
    theorem: '#F59E0B',
    property: '#A78BFA',
    method: '#34D399',
  };

  let svg = null;
  let nodes = [];
  let edges = [];
  let byId = new Map();
  let points = new Map();
  let radii = new Map();
  let adjacent = new Map();
  let ranked = [];
  let base = null;
  let focusedId = null;
  let selectedId = null;
  let frame = 0;
  let revision = 0;
  let layoutMode = 'cosmos'; // 'cosmos' | 'dag'
  let progressMap = new Map();
  let filterState = { type: 'all', prereqOnly: false, depth: 'all' };
  let lastGraph = null;
  let lastColors = TYPE_PALETTE;
  let edgeTooltip = null;
  let stageMeta = [];

  const el = (name, attrs = {}) => {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  };

  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function ensureEdgeTooltip() {
    if (edgeTooltip && root.contains(edgeTooltip)) return edgeTooltip;
    edgeTooltip = root.querySelector('.atlas-edge-tooltip');
    if (!edgeTooltip) {
      edgeTooltip = document.createElement('div');
      edgeTooltip.className = 'atlas-edge-tooltip';
      edgeTooltip.hidden = true;
      root.appendChild(edgeTooltip);
    }
    return edgeTooltip;
  }

  function hideEdgeTooltip() {
    if (edgeTooltip) edgeTooltip.hidden = true;
  }

  function relationStyle(rel) {
    if (rel === 'prerequisite') return { stroke: 'var(--atlas-edge-prereq)', width: 1.75, dash: '', marker: 'atlas-arrow-prereq' };
    if (rel === 'defines' || rel === 'property_of') return { stroke: 'var(--atlas-edge-struct)', width: 1.4, dash: '5 3', marker: 'atlas-arrow-struct' };
    if (rel === 'equivalent_to' || rel === 'generalizes' || rel === 'specializes') return { stroke: 'var(--atlas-edge-equiv)', width: 1.5, dash: '', marker: 'atlas-arrow-equiv' };
    return { stroke: 'var(--atlas-edge)', width: 1.25, dash: '', marker: 'atlas-arrow-muted' };
  }

  function computeRadii() {
    radii = new Map();
    const single = nodes.length <= 2;
    for (const node of nodes) {
      const sid = String(node.id);
      const deg = (adjacent.get(sid) || []).length;
      const r = single ? 13 : deg >= 5 ? 13.5 : deg >= 2 ? 10 : 7.5;
      radii.set(sid, r);
    }
  }

  function computeForceLayout() {
    stageMeta = [];
    const n = nodes.length;
    const width = Math.max(1080, Math.round(Math.sqrt(n) * 150) + 260);
    const height = Math.max(660, Math.round(Math.sqrt(n) * 105) + 220);
    const cx = width / 2;
    const cy = height / 2;
    const pos = new Map();

    if (n === 1) {
      pos.set(String(nodes[0].id), { x: cx, y: cy });
      return { width, height, pos };
    }
    if (n === 2) {
      pos.set(String(nodes[0].id), { x: cx - 150, y: cy });
      pos.set(String(nodes[1].id), { x: cx + 150, y: cy });
      return { width, height, pos };
    }

    const spread = Math.min(width, height) * 0.36;
    ranked.forEach((node, idx) => {
      const sid = String(node.id);
      const r = idx === 0 && (adjacent.get(sid)?.length || 0) > 0 ? 18 : spread * Math.sqrt((idx + 0.6) / n);
      const angle = idx * 2.399963229728653;
      pos.set(sid, { x: cx + Math.cos(angle) * r * 1.22, y: cy + Math.sin(angle) * r * 0.88, vx: 0, vy: 0 });
    });

    const ids = ranked.map((node) => String(node.id));
    const iters = n <= 40 ? 115 : n <= 90 ? 78 : 44;
    const repulseK = n <= 35 ? 19000 : 14500;
    const idealLen = n <= 20 ? 155 : n <= 50 ? 128 : 108;
    const minSep = n <= 40 ? 84 : 66;

    for (let step = 0; step < iters; step++) {
      const cool = 1 - step / (iters + 8);
      const maxDisp = 36 * cool + 2;

      for (let i = 0; i < ids.length; i++) {
        const a = pos.get(ids[i]);
        for (let j = i + 1; j < ids.length; j++) {
          const b = pos.get(ids[j]);
          let dx = a.x - b.x;
          let dy = a.y - b.y;
          let distSq = dx * dx + dy * dy;
          if (distSq < 1) {
            dx = ((i * 17 + j * 31) % 7) - 3 || 1;
            dy = ((i * 13 + j * 23) % 7) - 3 || -1;
            distSq = dx * dx + dy * dy;
          }
          const dist = Math.sqrt(distSq);
          let force = repulseK / (distSq + 160);
          if (dist < minSep) force += (minSep - dist) * 0.28;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx += fx; a.vy += fy;
          b.vx -= fx; b.vy -= fy;
        }
      }

      for (const edge of edges) {
        const a = pos.get(String(edge.source));
        const b = pos.get(String(edge.target));
        if (!a || !b) continue;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const weight = edge.relation === 'prerequisite' ? 0.052 : 0.036;
        const pull = (dist - idealLen) * weight;
        const fx = (dx / dist) * pull;
        const fy = (dy / dist) * pull;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }

      for (const sid of ids) {
        const p = pos.get(sid);
        p.vx += (cx - p.x) * 0.018;
        p.vy += (cy - p.y) * 0.028;
        const mag = Math.hypot(p.vx, p.vy) || 1;
        const clamped = Math.min(mag, maxDisp);
        p.x += (p.vx / mag) * clamped;
        p.y += (p.vy / mag) * clamped;
        p.vx *= 0.28;
        p.vy *= 0.28;
      }
    }

    // Fit nicely inside padded canvas bounds so nothing clips under HUD bars
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const p of pos.values()) {
      if (p.x < minX) minX = p.x;
      if (p.x > maxX) maxX = p.x;
      if (p.y < minY) minY = p.y;
      if (p.y > maxY) maxY = p.y;
    }
    const padX = 110;
    const padTop = 94;
    const padBottom = 104;
    const spanX = Math.max(120, maxX - minX);
    const spanY = Math.max(100, maxY - minY);
    const availW = width - padX * 2;
    const availH = height - padTop - padBottom;
    const scale = Math.min(availW / spanX, availH / spanY, 1.35);
    const midX = (minX + maxX) / 2;
    const midY = (minY + maxY) / 2;
    const targetCy = padTop + availH / 2;

    for (const [sid, p] of pos.entries()) {
      pos.set(sid, {
        x: cx + (p.x - midX) * scale,
        y: targetCy + (p.y - midY) * scale,
      });
    }

    return { width, height, pos };
  }

  function computeDagLayout() {
    const n = nodes.length;
    const ids = nodes.map((node) => String(node.id));
    const prereqEdges = edges.filter((e) => e.relation === 'prerequisite');
    const dirEdges = prereqEdges.length ? prereqEdges : edges;

    const outgoing = new Map(ids.map((id) => [id, []]));
    const incoming = new Map(ids.map((id) => [id, []]));
    for (const e of dirEdges) {
      const s = String(e.source);
      const t = String(e.target);
      if (s === t || !outgoing.has(s) || !outgoing.has(t)) continue;
      outgoing.get(s).push(t);
      incoming.get(t).push(s);
    }

    // Break cycles deterministically via DFS state coloring
    const state = new Map();
    const safeOut = new Map(ids.map((id) => [id, []]));
    const dfs = (u) => {
      state.set(u, 1);
      for (const v of outgoing.get(u) || []) {
        if (state.get(v) === 1) continue; // back-edge skipped
        safeOut.get(u).push(v);
        if (!state.has(v)) dfs(v);
      }
      state.set(u, 2);
    };
    const orderedIds = [...ids].sort((a, b) => (incoming.get(a).length - incoming.get(b).length) || a.localeCompare(b));
    orderedIds.forEach((id) => { if (!state.has(id)) dfs(id); });

    // Topological longest-path layer assignment
    const inDeg = new Map(ids.map((id) => [id, 0]));
    for (const outs of safeOut.values()) {
      for (const v of outs) inDeg.set(v, (inDeg.get(v) || 0) + 1);
    }
    const queue = orderedIds.filter((id) => inDeg.get(id) === 0);
    const layer = new Map(ids.map((id) => [id, 0]));
    let head = 0;
    while (head < queue.length) {
      const u = queue[head++];
      const lu = layer.get(u) || 0;
      for (const v of safeOut.get(u) || []) {
        if (lu + 1 > (layer.get(v) || 0)) layer.set(v, lu + 1);
        inDeg.set(v, inDeg.get(v) - 1);
        if (inDeg.get(v) === 0) queue.push(v);
      }
    }

    const columns = new Map();
    for (const id of ids) {
      const col = layer.get(id) || 0;
      if (!columns.has(col)) columns.set(col, []);
      columns.get(col).push(id);
    }
    const colKeys = [...columns.keys()].sort((a, b) => a - b);

    // Order nodes inside each column by average parent Y to minimize edge crossings
    const pos = new Map();
    const maxColSize = Math.max(1, ...[...columns.values()].map((arr) => arr.length));
    const colWidth = Math.max(210, Math.min(280, Math.round(980 / Math.max(1, colKeys.length))));
    const width = Math.max(1080, colKeys.length * colWidth + 180);
    const height = Math.max(680, maxColSize * 84 + 230);
    const startX = (width - (colKeys.length - 1) * colWidth) / 2;
    const padTop = 128;
    const padBottom = 124;
    const usableH = height - padTop - padBottom;

    stageMeta = [];
    const stageNames = colKeys.length === 1
      ? ['独立概念']
      : colKeys.map((_, idx) => (
        idx === 0 ? '基础前置'
          : idx === colKeys.length - 1 ? '核心结论'
            : `推导层 ${idx + 1}`
      ));

    colKeys.forEach((col, idx) => {
      const colIds = columns.get(col);
      if (idx > 0) {
        colIds.sort((a, b) => {
          const avg = (nid) => {
            const parents = (incoming.get(nid) || []).map((pid) => pos.get(pid)?.y).filter(Number.isFinite);
            return parents.length ? parents.reduce((s, v) => s + v, 0) / parents.length : height / 2;
          };
          return avg(a) - avg(b) || String(byId.get(a)?.name || a).localeCompare(String(byId.get(b)?.name || b), 'zh-CN');
        });
      } else {
        colIds.sort((a, b) => (safeOut.get(b).length - safeOut.get(a).length) || String(byId.get(a)?.name || a).localeCompare(String(byId.get(b)?.name || b), 'zh-CN'));
      }
      const x = startX + idx * colWidth;
      stageMeta.push({ x, width: colWidth - 26, top: 72, height: height - 156, label: `L${idx + 1} · ${stageNames[idx]}`, count: colIds.length });
      const stepY = colIds.length === 1 ? 0 : usableH / (colIds.length - 1);
      colIds.forEach((id, rIdx) => {
        const y = colIds.length === 1 ? padTop + usableH / 2 : padTop + rIdx * stepY;
        pos.set(id, { x, y });
      });
    });

    return { width, height, pos };
  }

  function buildEdgePath(edge, a, b, pairIndex, pairTotal) {
    const rA = radii.get(String(edge.source)) || 9;
    const rB = radii.get(String(edge.target)) || 9;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const dist = Math.hypot(dx, dy) || 1;
    const ux = dx / dist;
    const uy = dy / dist;

    const sx = a.x + ux * (rA + 3);
    const sy = a.y + uy * (rA + 3);
    const tx = b.x - ux * (rB + 7);
    const ty = b.y - uy * (rB + 7);

    if (layoutMode === 'dag' && Math.abs(dx) > 40) {
      const bend = Math.min(120, Math.abs(tx - sx) * 0.45);
      const dir = tx >= sx ? 1 : -1;
      return `M${sx.toFixed(1)} ${sy.toFixed(1)}C${(sx + bend * dir).toFixed(1)} ${sy.toFixed(1)} ${(tx - bend * dir).toFixed(1)} ${ty.toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)}`;
    }

    const curveBase = pairTotal > 1
      ? (pairIndex - (pairTotal - 1) / 2) * 34
      : Math.min(28, dist * 0.11);
    const mx = (sx + tx) / 2 - uy * curveBase;
    const my = (sy + ty) / 2 + ux * curveBase;
    return `M${sx.toFixed(1)} ${sy.toFixed(1)}Q${mx.toFixed(1)} ${my.toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)}`;
  }

  function getNeighborhood(id) {
    const sid = String(id);
    const hop1 = new Set(adjacent.get(sid) || []);
    const hop2 = new Set();
    for (const nb of hop1) {
      for (const n2 of adjacent.get(nb) || []) {
        if (n2 !== sid && !hop1.has(n2)) hop2.add(n2);
      }
    }
    return { hop1, hop2 };
  }

  function applySpotlightAndFilters() {
    if (!svg) return;
    const activeId = focusedId || selectedId;
    const hasFocus = Boolean(activeId);
    const { hop1, hop2 } = hasFocus ? getNeighborhood(activeId) : { hop1: new Set(), hop2: new Set() };

    svg.classList.toggle('has-focus', hasFocus);

    const depthLimit = selectedId && filterState.depth !== 'all' ? Number(filterState.depth) : 0;
    const depthOrigin = selectedId ? getNeighborhood(selectedId) : null;

    svg.querySelectorAll('.fast-graph-node').forEach((nodeEl) => {
      const nid = nodeEl.dataset.graphNodeId;
      const node = byId.get(nid);
      const typeMismatch = filterState.type !== 'all' && (node?.type || 'concept') !== filterState.type;
      let depthMismatch = false;
      if (depthLimit && selectedId) {
        if (nid !== selectedId) {
          if (depthLimit === 1) depthMismatch = !depthOrigin.hop1.has(nid);
          else if (depthLimit === 2) depthMismatch = !depthOrigin.hop1.has(nid) && !depthOrigin.hop2.has(nid);
        }
      }
      nodeEl.classList.toggle('is-filtered-out', typeMismatch || depthMismatch);
      nodeEl.classList.toggle('is-focus', hasFocus && nid === activeId);
      nodeEl.classList.toggle('is-hop1', hasFocus && hop1.has(nid));
      nodeEl.classList.toggle('is-hop2', hasFocus && hop2.has(nid));
    });

    svg.querySelectorAll('.atlas-edge').forEach((edgeEl) => {
      const s = edgeEl.dataset.edgeSrc;
      const t = edgeEl.dataset.edgeTgt;
      const rel = edgeEl.dataset.edgeRel;
      const sNode = byId.get(s);
      const tNode = byId.get(t);
      const typeMismatch = filterState.type !== 'all' && ((sNode?.type || 'concept') !== filterState.type || (tNode?.type || 'concept') !== filterState.type);
      const relMismatch = filterState.prereqOnly && rel !== 'prerequisite';
      let depthMismatch = false;
      if (depthLimit && selectedId) {
        const allow = new Set([selectedId, ...depthOrigin.hop1, ...(depthLimit >= 2 ? depthOrigin.hop2 : [])]);
        depthMismatch = !allow.has(s) || !allow.has(t);
      }
      edgeEl.classList.toggle('is-filtered-out', typeMismatch || relMismatch || depthMismatch);
      const isDirect = hasFocus && (s === activeId || t === activeId);
      edgeEl.classList.toggle('is-focus', isDirect);
    });

    window.MathCosmosFX?.setLeafFocus(activeId || null, hasFocus ? hop1 : null);
    drawLabels();
  }

  function drawLabels() {
    frame = 0;
    if (!svg?.isConnected || !root.getClientRects().length || !base) return;
    const v = svg.viewBox.baseVal;
    if (!v || !v.width) return;
    const scale = base.width / v.width;
    const rect = svg.getBoundingClientRect();
    const pixels = Math.max(0.01, Math.min(rect.width / v.width, rect.height / v.height));

    const activeId = focusedId || selectedId;
    const { hop1 } = activeId ? getNeighborhood(activeId) : { hop1: new Set() };

    const visible = ranked.filter((n) => {
      const p = points.get(String(n.id));
      return p && p.x >= v.x - 40 && p.x <= v.x + v.width + 40 && p.y >= v.y - 30 && p.y <= v.y + v.height + 30;
    });

    // Prioritize focused node & 1-hop neighbors first, then hubs
    const prioritized = [...visible].sort((a, b) => {
      const sa = String(a.id);
      const sb = String(b.id);
      const pa = sa === activeId ? 3 : hop1.has(sa) ? 2 : 0;
      const pb = sb === activeId ? 3 : hop1.has(sb) ? 2 : 0;
      return pb - pa;
    });

    const limit = nodes.length <= 45 ? 50 : scale > 1.8 ? 110 : scale > 1.15 ? 48 : 22;
    const labelsGroup = svg.querySelector('.fast-graph-labels');
    if (!labelsGroup) return;
    const fragment = document.createDocumentFragment();
    const occupied = [];

    for (const node of prioritized) {
      const sid = String(node.id);
      const nodeEl = svg.querySelector(`[data-graph-node-id="${CSS.escape(sid)}"]`);
      if (nodeEl?.classList.contains('is-filtered-out')) continue;

      const p = points.get(sid);
      const r = radii.get(sid) || 9;
      const name = String(node.name || node.id);
      const label = name.length > 16 ? `${name.slice(0, 15)}…` : name;
      const isHi = sid === activeId || hop1.has(sid);
      const fontSizePx = isHi ? 12.5 : 11;
      const textWidth = [...label].reduce((sum, ch) => sum + (ch.charCodeAt(0) > 255 ? fontSizePx : fontSizePx * 0.56), 0);
      const screenX = p.x * pixels;
      const screenY = (p.y + r) * pixels + 15;
      const box = {
        left: screenX - textWidth / 2 - 6,
        right: screenX + textWidth / 2 + 6,
        top: screenY - fontSizePx - 2,
        bottom: screenY + 4,
      };
      if (!isHi && occupied.some((b) => box.left < b.right && box.right > b.left && box.top < b.bottom && box.bottom > b.top)) continue;
      occupied.push(box);

      const text = el('text', {
        x: p.x,
        y: p.y + r + 15 / pixels,
        'text-anchor': 'middle',
        'font-size': fontSizePx / pixels,
        class: activeId && !isHi ? 'is-dim' : '',
      });
      text.textContent = label;
      fragment.append(text);
      if (fragment.childNodes.length >= limit) break;
    }
    labelsGroup.replaceChildren(fragment);
  }

  function refresh() {
    if (!frame) frame = requestAnimationFrame(drawLabels);
  }

  const observer = new MutationObserver(refresh);

  function highlight(id) {
    focusedId = id ? String(id) : null;
    applySpotlightAndFilters();
  }

  function selectNode(id) {
    selectedId = id ? String(id) : null;
    svg?.querySelectorAll('.fast-graph-node.is-selected').forEach((n) => n.classList.remove('is-selected'));
    if (selectedId) {
      svg?.querySelector(`[data-graph-node-id="${CSS.escape(selectedId)}"]`)?.classList.add('is-selected');
    } else if (filterState.depth !== 'all') {
      filterState.depth = 'all';
    }
    focusedId = selectedId;
    applySpotlightAndFilters();
    document.dispatchEvent(new CustomEvent('atlasselectionchange', { detail: { selectedId } }));
  }

  function addArrowMarkers(defs) {
    const specs = [
      ['atlas-arrow-prereq', 'var(--atlas-edge-prereq)'],
      ['atlas-arrow-struct', 'var(--atlas-edge-struct)'],
      ['atlas-arrow-equiv', 'var(--atlas-edge-equiv)'],
      ['atlas-arrow-muted', 'var(--atlas-edge)'],
    ];
    for (const [id, fill] of specs) {
      const marker = el('marker', {
        id,
        viewBox: '0 0 10 10',
        refX: '8.5',
        refY: '5',
        markerWidth: '6',
        markerHeight: '6',
        orient: 'auto',
      });
      marker.append(el('path', { d: 'M1 1.8L8.8 5L1 8.2L3 5Z', fill }));
      defs.append(marker);
    }
    // Radiant white-hot star core gradients for each concept type
    for (const [type, color] of Object.entries(lastColors)) {
      const grad = el('radialGradient', { id: `atlas-star-${type}`, cx: '38%', cy: '36%', r: '64%' });
      grad.append(
        el('stop', { offset: '0%', 'stop-color': '#FFFFFF', 'stop-opacity': 1 }),
        el('stop', { offset: '38%', 'stop-color': color, 'stop-opacity': 0.98 }),
        el('stop', { offset: '100%', 'stop-color': color, 'stop-opacity': 0.65 }),
      );
      defs.append(grad);
    }
  }

  function render(graph, colors) {
    const started = performance.now();
    revision++;
    observer.disconnect();
    cancelAnimationFrame(frame);
    frame = 0;
    hideEdgeTooltip();

    lastGraph = graph;
    lastColors = { ...TYPE_PALETTE, ...(colors || {}) };
    nodes = graph.nodes || [];
    byId = new Map(nodes.map((node) => [String(node.id), node]));
    adjacent = new Map(nodes.map((node) => [String(node.id), []]));
    edges = (graph.edges || []).filter((e) => byId.has(String(e.source)) && byId.has(String(e.target)) && String(e.source) !== String(e.target));

    edges.forEach((e) => {
      const s = String(e.source);
      const t = String(e.target);
      if (!adjacent.get(s).includes(t)) adjacent.get(s).push(t);
      if (!adjacent.get(t).includes(s)) adjacent.get(t).push(s);
    });

    ranked = [...nodes].sort((a, b) => (adjacent.get(String(b.id)).length - adjacent.get(String(a.id)).length) || String(a.id).localeCompare(String(b.id)));
    computeRadii();

    const layout = layoutMode === 'dag' ? computeDagLayout() : computeForceLayout();
    points = layout.pos;
    base = { width: layout.width, height: layout.height };

    svg = el('svg', {
      viewBox: `0 0 ${base.width} ${base.height}`,
      role: 'img',
      'aria-label': `数学知识图谱，${nodes.length}个节点，${edges.length}条关系；可拖拽平移、滚轮缩放、点击节点查看详情`,
      class: 'fast-graph',
    });
    svg.dataset.baseW = String(base.width);
    svg.dataset.baseH = String(base.height);

    const defs = el('defs');
    addArrowMarkers(defs);
    svg.append(defs);

    // Subtle DAG column stage guides when in prerequisite flow mode
    if (layoutMode === 'dag' && stageMeta.length) {
      const stages = el('g', { class: 'dag-stages', 'pointer-events': 'none' });
      for (const stage of stageMeta) {
        stages.append(
          el('rect', {
            x: stage.x - stage.width / 2,
            y: stage.top,
            width: stage.width,
            height: stage.height,
            rx: 16,
            fill: 'var(--atlas-stage-bg)',
            stroke: 'var(--atlas-stage-border)',
            'stroke-width': 1,
          }),
        );
        const title = el('text', {
          x: stage.x,
          y: stage.top + 22,
          'text-anchor': 'middle',
          fill: 'var(--atlas-ink-sub)',
          'font-size': 11.5,
          'font-weight': 600,
        });
        title.textContent = `${stage.label} (${stage.count})`;
        stages.append(title);
      }
      svg.append(stages);
    }

    // Group edges between same unordered node pair so parallel/bidirectional arcs separate cleanly
    const pairMap = new Map();
    edges.forEach((edge, idx) => {
      const a = String(edge.source);
      const b = String(edge.target);
      const key = a < b ? `${a}|${b}` : `${b}|${a}`;
      if (!pairMap.has(key)) pairMap.set(key, []);
      pairMap.get(key).push(idx);
    });

    const edgeGroup = el('g', { class: 'fast-graph-edges' });
    edges.forEach((edge, idx) => {
      const s = String(edge.source);
      const t = String(edge.target);
      const a = points.get(s);
      const b = points.get(t);
      if (!a || !b) return;
      const key = s < t ? `${s}|${t}` : `${t}|${s}`;
      const bucket = pairMap.get(key);
      const pairIdx = bucket.indexOf(idx);
      const d = buildEdgePath(edge, a, b, pairIdx, bucket.length);
      const style = relationStyle(edge.relation || 'related');
      const g = el('g', {
        class: 'atlas-edge',
        'data-edge-src': s,
        'data-edge-tgt': t,
        'data-edge-rel': edge.relation || 'related',
      });
      const pathAttrs = {
        d,
        fill: 'none',
        stroke: style.stroke,
        'stroke-width': style.width * 0.85,
        'stroke-opacity': 0.8,
        'marker-end': `url(#${style.marker})`,
        'vector-effect': 'non-scaling-stroke',
      };
      if (style.dash) pathAttrs['stroke-dasharray'] = style.dash;
      g.append(
        el('path', {
          d,
          fill: 'none',
          stroke: style.stroke,
          'stroke-width': style.width * 3.1,
          'stroke-opacity': 0.16,
          'stroke-linecap': 'round',
          'vector-effect': 'non-scaling-stroke',
          class: 'atlas-edge-glow',
        }),
        el('path', pathAttrs),
        el('path', { d, fill: 'none', stroke: 'transparent', 'stroke-width': 13, class: 'atlas-edge-hit' }),
      );
      edgeGroup.append(g);
    });
    svg.append(edgeGroup);

    const nodeGroup = el('g', { class: 'fast-graph-nodes' });
    const fragment = document.createDocumentFragment();
    const fxStars = [];
    nodes.forEach((node) => {
      const sid = String(node.id);
      const p = points.get(sid);
      const r = radii.get(sid) || 9;
      const nodeType = lastColors[node.type] ? node.type : 'concept';
      const fill = lastColors[nodeType] || lastColors.concept;
      const deg = (adjacent.get(sid) || []).length;
      const progress = progressMap.get(sid);
      fxStars.push({ id: sid, x: p.x, y: p.y, r, color: fill, isHub: deg >= 3 || nodes.length <= 3 });

      const g = el('g', {
        'data-graph-node-id': node.id,
        role: 'button',
        tabindex: 0,
        'aria-label': `查看知识点：${node.name}`,
        class: 'fast-graph-node',
      });
      const title = el('title');
      title.textContent = `${node.name}${node.field ? ` · ${node.field}` : ''}`;

      // Tilted celestial orbital ring for verified mastery / learning progress
      if (progress?.status === 'completed') {
        g.append(el('ellipse', {
          cx: p.x, cy: p.y, rx: r + 8.5, ry: r * 0.48 + 3.2,
          transform: `rotate(-24 ${p.x} ${p.y})`,
          fill: 'none', stroke: '#34D399', 'stroke-width': 1.7, opacity: 0.9,
        }));
      } else if (progress?.status === 'learning') {
        g.append(el('ellipse', {
          cx: p.x, cy: p.y, rx: r + 8.5, ry: r * 0.48 + 3.2,
          transform: `rotate(-24 ${p.x} ${p.y})`,
          fill: 'none', stroke: '#FBBF24', 'stroke-width': 1.5, 'stroke-dasharray': '3.5 2.5', opacity: 0.88,
        }));
      }

      // Luminous glowing star core (white-hot nucleus fading to jewel starlight)
      const starR = Math.max(4.8, r * 0.72);
      g.append(
        el('circle', { cx: p.x, cy: p.y, r: starR + 5.5, fill, opacity: 0.14 }),
        el('circle', {
          cx: p.x, cy: p.y, r: starR,
          fill: `url(#atlas-star-${nodeType})`,
          stroke: 'rgba(255,255,255,0.45)', 'stroke-width': 0.8, class: 'node-core',
        }),
        el('circle', { cx: p.x, cy: p.y, r: Math.max(2, starR * 0.36), fill: '#FFFFFF', opacity: 0.92, 'pointer-events': 'none' }),
        el('circle', { cx: p.x, cy: p.y, r: r + 13, fill: 'transparent' }),
        title,
      );
      fragment.append(g);
    });
    nodeGroup.append(fragment);
    svg.append(nodeGroup, el('g', { class: 'fast-graph-labels', 'pointer-events': 'none' }));

    // Mount SVG cleanly without destroying the backing Canvas sky layer
    root.querySelectorAll(':scope > :not(canvas.cosmos-sky-canvas):not(.atlas-hud-island)').forEach((child) => child.remove());
    root.appendChild(svg);
    window.MathCosmosFX?.attach();
    window.MathCosmosFX?.setLeaf(fxStars);

    observer.observe(svg, { attributes: true, attributeFilter: ['viewBox'] });
    if (selectedId && !byId.has(selectedId)) selectedId = null;
    if (selectedId) selectNode(selectedId);
    else applySpotlightAndFilters();

    root.dataset.renderMs = (performance.now() - started).toFixed(2);
    root.dataset.renderer = layoutMode === 'dag' ? 'dag-flow' : 'topology-force';
    root.dataset.revision = revision;
  }

  // Event delegation on #graphCanvas for nodes and edges
  root.addEventListener('pointerover', (event) => {
    const nodeTarget = event.target.closest('[data-graph-node-id]');
    if (nodeTarget) {
      hideEdgeTooltip();
      highlight(nodeTarget.dataset.graphNodeId);
      return;
    }
    const edgeEl = event.target.closest('.atlas-edge');
    if (edgeEl && !edgeEl.classList.contains('is-filtered-out')) {
      const tip = ensureEdgeTooltip();
      const sName = byId.get(edgeEl.dataset.edgeSrc)?.name || edgeEl.dataset.edgeSrc;
      const tName = byId.get(edgeEl.dataset.edgeTgt)?.name || edgeEl.dataset.edgeTgt;
      const relLabel = RELATION_LABELS[edgeEl.dataset.edgeRel] || edgeEl.dataset.edgeRel;
      tip.innerHTML = `${esc(sName)}<em>—${esc(relLabel)}→</em>${esc(tName)}`;
      const box = root.getBoundingClientRect();
      tip.hidden = false;
      const left = Math.max(12, Math.min(box.width - tip.offsetWidth - 12, event.clientX - box.left - tip.offsetWidth / 2));
      const top = Math.max(54, event.clientY - box.top - 36);
      tip.style.left = `${left}px`;
      tip.style.top = `${top}px`;
    }
  });

  root.addEventListener('pointerout', (event) => {
    if (event.target.closest('[data-graph-node-id]') && !event.relatedTarget?.closest?.('[data-graph-node-id]')) {
      highlight(selectedId);
    }
    if (event.target.closest('.atlas-edge') && !event.relatedTarget?.closest?.('.atlas-edge')) {
      hideEdgeTooltip();
    }
  });

  root.addEventListener('focusin', (event) => {
    const target = event.target.closest('[data-graph-node-id]');
    if (target) highlight(target.dataset.graphNodeId);
  });
  root.addEventListener('focusout', () => highlight(selectedId));

  function activate(event) {
    const target = event.target.closest('[data-graph-node-id]');
    if (!target) return;
    if (event.type === 'keydown' && !['Enter', ' '].includes(event.key)) return;
    if (event.type === 'keydown') event.preventDefault();
    const node = byId.get(target.dataset.graphNodeId);
    if (node) {
      selectNode(node.id);
      window.openGraphConceptCard?.(node);
    }
  }
  root.addEventListener('click', activate);
  root.addEventListener('keydown', activate);
  new ResizeObserver(refresh).observe(root);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { cancelAnimationFrame(frame); frame = 0; } else refresh();
  });
  document.addEventListener('workspacechange', refresh);

  window.MathGraphRenderer = {
    render,
    refresh,
    selectNode,
    clearSelection() { selectNode(null); },
    setLayoutMode(nextMode) {
      const clean = nextMode === 'dag' ? 'dag' : 'cosmos';
      if (clean === layoutMode) return;
      layoutMode = clean;
      if (lastGraph && nodes.length) render(lastGraph, lastColors);
    },
    getLayoutMode() { return layoutMode; },
    setFilter(patch = {}) {
      filterState = { ...filterState, ...patch };
      applySpotlightAndFilters();
    },
    getFilter() { return { ...filterState }; },
    setProgressMap(map) {
      progressMap = map instanceof Map ? map : new Map();
    },
    getSelectedId() { return selectedId; },
    clear() {
      observer.disconnect();
      cancelAnimationFrame(frame);
      frame = 0;
      svg = null;
      nodes = [];
      edges = [];
      byId.clear();
      points.clear();
      radii.clear();
      adjacent.clear();
      ranked = [];
      selectedId = null;
      focusedId = null;
      hideEdgeTooltip();
    },
    get stats() {
      return {
        nodes: nodes.length,
        edges: edges.length,
        labels: svg?.querySelector('.fast-graph-labels')?.childElementCount || 0,
        renderMs: Number(root.dataset.renderMs || 0),
        pendingFrame: Boolean(frame),
        layoutMode,
      };
    },
  };
})();
