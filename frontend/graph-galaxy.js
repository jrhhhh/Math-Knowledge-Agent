/* Layered Celestial Observatory Atlas: proportional constellation galaxies,
   real hub previews, bundled cross-domain arcs, mastery progress rings,
   camera dive transitions, live leaf filters, and dual-tone auto/manual sync. */
(() => {
  const core = window.MathGraphRenderer;
  const root = document.getElementById('graphCanvas');
  const taxonomy = window.MathGraphTaxonomy;
  if (!core || !root || !taxonomy) return;
  const NS = 'http://www.w3.org/2000/svg';

  const TONE_KEY = 'math-agent-atlas-tone';
  const DARK_SHADES = ['#38BDF8', '#A78BFA', '#34D399', '#FBBF24', '#F472B6', '#60A5FA', '#A3E635'];
  const LIGHT_SHADES = ['#1668E8', '#7C3AED', '#0D9488', '#D97706', '#DB2777', '#2563EB', '#4D7C0F'];
  const TYPE_ITEMS = [
    ['all', '全部', ''],
    ['concept', '概念', '#38BDF8'],
    ['theorem', '定理', '#F59E0B'],
    ['property', '性质', '#A78BFA'],
    ['method', '方法', '#34D399'],
  ];

  let original = { nodes: [], edges: [] };
  let colors = {};
  let path = [];
  let groups = [];
  let current = null;
  let scopeVersion = 0;
  let aiController = null;
  let aiBusy = false;
  let shown = 0;
  let lastDepth = 0;
  let progressMap = new Map();
  let progressLoaded = false;
  let progressPending = false;
  let hoverCard = null;
  let clusterBridges = new Map();
  let clusterLinks = new Map();

  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const el = (name, attrs = {}) => {
    const n = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  };

  function getStoredTone() {
    try { return localStorage.getItem(TONE_KEY) || 'auto'; } catch (_) { return 'auto'; }
  }

  function resolveTone() {
    const pref = getStoredTone();
    if (pref === 'dark' || pref === 'light') return pref;
    return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  }

  function applyAtlasTone(tone = resolveTone()) {
    const clean = tone === 'light' ? 'light' : 'dark';
    root.dataset.atlasTone = clean;
    document.dispatchEvent(new CustomEvent('atlastonechange', { detail: { tone: clean } }));
  }

  function toggleAtlasTone() {
    const next = root.dataset.atlasTone === 'light' ? 'dark' : 'light';
    try { localStorage.setItem(TONE_KEY, next); } catch (_) {}
    applyAtlasTone(next);
    if (groups.length && current) clusterView(false);
  }

  // Sync automatically with global light/dark theme unless explicitly pinned
  applyAtlasTone();
  new MutationObserver(() => {
    if (getStoredTone() === 'auto') {
      const prev = root.dataset.atlasTone;
      applyAtlasTone();
      if (prev !== root.dataset.atlasTone && groups.length && current) clusterView(false);
    }
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  function fetchProgressOnce() {
    if (progressLoaded || progressPending) return;
    progressPending = true;
    const api = window.MATH_AGENT_API || 'http://127.0.0.1:8000';
    fetch(`${api}/concepts/learning-progress`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data?.items) return;
        progressMap = new Map(data.items.map((item) => [String(item.concept_id), item]));
        progressLoaded = true;
        core.setProgressMap(progressMap);
        if (current && original.nodes.length) {
          if (groups.length) clusterView(false);
          else decorateLeaf(false);
        }
      })
      .catch(() => {})
      .finally(() => { progressPending = false; });
  }

  function drawObservatoryBackdrop(svg, width = 1200, height = 680) {
    const cx = width * 0.5;
    const cy = height * 0.5;
    const bg = el('g', { 'pointer-events': 'none', class: 'galaxy-background' });

    // Concentric precision astronomical rings & delicate polar ticks
    const maxR = Math.min(width, height) * 0.46;
    [0.34, 0.64, 0.94].forEach((ratio, idx) => {
      bg.append(el('circle', {
        cx, cy, r: (maxR * ratio).toFixed(1),
        fill: 'none',
        stroke: idx === 1 ? 'var(--atlas-grid-strong)' : 'var(--atlas-grid)',
        'stroke-width': 1,
        'stroke-dasharray': idx === 2 ? '3 6' : '',
      }));
    });

    // Subtle azimuth crosshairs
    bg.append(
      el('line', { x1: cx - maxR * 1.06, y1: cy, x2: cx + maxR * 1.06, y2: cy, stroke: 'var(--atlas-grid)', 'stroke-width': 0.8 }),
      el('line', { x1: cx, y1: cy - maxR * 1.02, x2: cx, y2: cy + maxR * 1.02, stroke: 'var(--atlas-grid)', 'stroke-width': 0.8 }),
    );

    // Deterministic star-chart dust (adapts instantaneously via CSS vars)
    let dust = '';
    let bright = '';
    for (let i = 0; i < 240; i++) {
      const seed = ((i + 7) * 2654435761) >>> 0;
      const x = seed % width;
      const y = ((seed >>> 7) * 41) % height;
      if (i % 9 === 0) bright += `M${x} ${y}h.01`;
      else dust += `M${x} ${y}h.01`;
    }
    bg.append(
      el('path', { d: dust, stroke: 'var(--atlas-star-dim)', 'stroke-width': 1.2, 'stroke-linecap': 'round' }),
      el('path', { d: bright, stroke: 'var(--atlas-star-bright)', 'stroke-width': 2.1, 'stroke-linecap': 'round' }),
    );
    svg.prepend(bg);
  }

  function ensureHoverCard() {
    if (hoverCard && root.contains(hoverCard)) return hoverCard;
    hoverCard = root.querySelector('.galaxy-hover-card');
    if (!hoverCard) {
      hoverCard = document.createElement('div');
      hoverCard.className = 'galaxy-hover-card';
      hoverCard.hidden = true;
      root.appendChild(hoverCard);
    }
    return hoverCard;
  }

  function hideHoverCard() {
    if (hoverCard) hoverCard.hidden = true;
    const svg = root.querySelector('svg.galaxy-overview');
    if (svg) {
      svg.classList.remove('has-cluster-focus');
      svg.querySelectorAll('.is-active,.is-linked').forEach((n) => n.classList.remove('is-active', 'is-linked'));
    }
  }

  function computeDegreeMap(nodeList, edgeList) {
    const idSet = new Set(nodeList.map((n) => String(n.id)));
    const deg = new Map(nodeList.map((n) => [String(n.id), 0]));
    for (const e of edgeList) {
      const s = String(e.source);
      const t = String(e.target);
      if (idSet.has(s)) deg.set(s, (deg.get(s) || 0) + 1);
      if (idSet.has(t)) deg.set(t, (deg.get(t) || 0) + 1);
    }
    return deg;
  }

  function clusterStats(group) {
    let completed = 0;
    let learning = 0;
    for (const n of group.nodes) {
      const p = progressMap.get(String(n.id));
      if (p?.status === 'completed') completed++;
      else if (p?.status === 'learning') learning++;
    }
    return { completed, learning, total: group.nodes.length, ratio: group.nodes.length ? completed / group.nodes.length : 0 };
  }

  function renderTopNav(isLeaf) {
    const bar = document.createElement('div');
    bar.className = 'galaxy-navigation';
    const layoutMode = core.getLayoutMode();
    const layoutToggle = isLeaf
      ? `<div class="atlas-segmented" role="group" aria-label="图谱布局模式">
          <button type="button" data-atlas-layout="cosmos" aria-pressed="${layoutMode === 'cosmos'}">星座网络</button>
          <button type="button" data-atlas-layout="dag" aria-pressed="${layoutMode === 'dag'}">前置脉络</button>
        </div>`
      : '';
    const crumbsHtml = [
      `<button type="button" data-galaxy-depth="0" class="${path.length === 0 ? 'is-current' : ''}">✦ 知识宇宙</button>`,
      ...path.map((item, i) => `<span>›</span><button type="button" data-galaxy-depth="${i + 1}" class="${i === path.length - 1 ? 'is-current' : ''}">${esc(item.name)}</button>`),
    ].join('');
    bar.innerHTML = `
      <div class="galaxy-crumbs">${crumbsHtml}</div>
      <div class="galaxy-navigation-actions">
        <span>${current.nodes.length} 个知识点${current.ai ? ' · AI 分类草案' : ''}</span>
        ${layoutToggle}
        <button type="button" data-galaxy-ai ${aiBusy || current.nodes.length > 180 || current.nodes.length < 4 ? 'disabled' : ''}>${aiBusy ? 'AI 正在整理…' : current.nodes.length > 180 ? '进入主题后可细分' : 'AI 细分'}</button>
      </div>
    `;
    root.prepend(bar);
  }

  function renderLeafBottomControls() {
    root.querySelector('.atlas-bottom-left')?.remove();
    const filter = core.getFilter();
    const selectedId = core.getSelectedId();
    const wrap = document.createElement('div');
    wrap.className = 'atlas-bottom-left';
    const depthControls = selectedId
      ? `<span class="atlas-filter-sep"></span>
         <button type="button" data-atlas-depth="all" aria-pressed="${filter.depth === 'all'}">全层</button>
         <button type="button" data-atlas-depth="1" aria-pressed="${filter.depth === '1'}">1跳</button>
         <button type="button" data-atlas-depth="2" aria-pressed="${filter.depth === '2'}">2跳</button>`
      : '';
    wrap.innerHTML = `
      <div class="atlas-filter-bar" role="group" aria-label="图谱筛选">
        ${TYPE_ITEMS.map(([key, label, color]) => `<button type="button" data-atlas-type="${key}" aria-pressed="${filter.type === key}">${color ? `<i style="background:${color}"></i>` : ''}${label}</button>`).join('')}
        <span class="atlas-filter-sep"></span>
        <button type="button" data-atlas-prereq aria-pressed="${filter.prereqOnly}">仅前置</button>
        ${depthControls}
      </div>
      <div class="galaxy-footer-note">拖拽平移 · 滚轮缩放 · 悬停或点击节点聚焦邻域关系</div>
    `;
    root.append(wrap);
  }

  function applyDiveClass(svg, animate) {
    if (!animate || !svg) return;
    if (path.length > lastDepth) svg.classList.add('atlas-dive-in');
    else if (path.length < lastDepth) svg.classList.add('atlas-dive-out');
  }

  function decorateLeaf(animate = true) {
    const ids = new Set(current.nodes.map((n) => String(n.id)));
    const leafEdges = original.edges.filter((e) => ids.has(String(e.source)) && ids.has(String(e.target)));
    core.setProgressMap(progressMap);
    core.render({ nodes: current.nodes, edges: leafEdges }, colors);
    const svg = root.querySelector('svg');
    if (svg) {
      const v = svg.viewBox.baseVal;
      drawObservatoryBackdrop(svg, v.width, v.height);
      svg.classList.add('galaxy-leaf');
      applyDiveClass(svg, animate);
    }
    renderTopNav(true);
    renderLeafBottomControls();
    shown = current.nodes.length;
    window.GraphExplorer?.refresh();
  }

  function clusterView(animate = true) {
    core.clear();
    hideHoverCard();
    const isLight = root.dataset.atlasTone === 'light';
    const shades = isLight ? LIGHT_SHADES : DARK_SHADES;
    const many = groups.length > 8;
    const width = 1200;
    const height = many ? Math.ceil(groups.length / 4) * 205 + 140 : 680;
    const svg = el('svg', {
      viewBox: `0 0 ${width} ${height}`,
      role: 'img',
      'aria-label': `${current.name}，${groups.length}个星系分组，共${current.nodes.length}个知识点。点击星系进入探索。`,
      class: 'galaxy-overview',
    });
    const defs = el('defs');
    svg.append(defs);
    drawObservatoryBackdrop(svg, width, height);

    // Proportional cluster radius based on sqrt(concept count)
    const counts = groups.map((g) => g.nodes.length);
    const maxCount = Math.max(1, ...counts);
    const minCount = Math.min(...counts);
    const radiiList = groups.map((g) => {
      if (groups.length === 1) return 108;
      const t = maxCount === minCount ? 0.5 : (Math.sqrt(g.nodes.length) - Math.sqrt(minCount)) / Math.max(0.001, Math.sqrt(maxCount) - Math.sqrt(minCount));
      return Math.round((many ? 48 : 54) + t * (many ? 28 : 44));
    });

    // Position clusters gracefully: dominant cluster anchors center-ish if <= 8 and clearly largest, else clean orbital ring
    const positions = groups.map((_, i) => {
      if (many) {
        return { x: 175 + (i % 4) * 283, y: 145 + Math.floor(i / 4) * 205 };
      }
      if (groups.length === 1) return { x: 600, y: 345 };
      if (groups.length >= 4 && i === 0 && counts[0] >= counts[1] * 1.45) {
        return { x: 600, y: 342 };
      }
      const hasHub = groups.length >= 4 && counts[0] >= counts[1] * 1.45;
      const ringCount = hasHub ? groups.length - 1 : groups.length;
      const ringIndex = hasHub ? i - 1 : i;
      const angle = -Math.PI / 2 + ringIndex * ((2 * Math.PI) / ringCount) + (ringCount % 2 === 0 ? Math.PI / ringCount : 0);
      return {
        x: 600 + Math.cos(angle) * (hasHub ? 410 : 395),
        y: 348 + Math.sin(angle) * (hasHub ? 202 : 196),
      };
    });

    // Compute inter-cluster bridges
    const owner = new Map();
    groups.forEach((g, i) => g.nodes.forEach((n) => owner.set(String(n.id), i)));
    clusterBridges = new Map();
    clusterLinks = new Map(groups.map((_, i) => [i, []]));
    for (const e of original.edges) {
      const a = owner.get(String(e.source));
      const b = owner.get(String(e.target));
      if (a === undefined || b === undefined || a === b) continue;
      const lo = Math.min(a, b);
      const hi = Math.max(a, b);
      const key = `${lo}:${hi}`;
      clusterBridges.set(key, (clusterBridges.get(key) || 0) + 1);
    }

    const bridgeLayer = el('g', { class: 'galaxy-bridges', 'pointer-events': 'none' });
    clusterBridges.forEach((count, key) => {
      const [a, b] = key.split(':').map(Number);
      clusterLinks.get(a).push({ other: b, count });
      clusterLinks.get(b).push({ other: a, count });
      const p = positions[a];
      const q = positions[b];
      const cx = (p.x + q.x) / 2 + (600 - (p.x + q.x) / 2) * 0.28;
      const cy = (p.y + q.y) / 2 + (345 - (p.y + q.y) / 2) * 0.28;
      const bridge = el('path', {
        d: `M${p.x.toFixed(1)} ${p.y.toFixed(1)}Q${cx.toFixed(1)} ${cy.toFixed(1)} ${q.x.toFixed(1)} ${q.y.toFixed(1)}`,
        fill: 'none',
        stroke: isLight ? '#2B78F0' : '#7AB8FF',
        'stroke-opacity': Math.min(0.45, 0.14 + Math.log2(count + 1) * 0.05),
        'stroke-width': Math.min(3.2, 0.9 + Math.log2(count + 1) * 0.42),
        class: 'galaxy-bridge',
        'data-bridge-a': a,
        'data-bridge-b': b,
      });
      const title = el('title');
      title.textContent = `${groups[a].name} ↔ ${groups[b].name}：${count} 条跨分组关系`;
      bridge.append(title);
      bridgeLayer.append(bridge);
    });
    svg.append(bridgeLayer);

    // Subtle center observatory compass title when center is open
    const hasCenterHub = !many && groups.length >= 4 && counts[0] >= counts[1] * 1.45;
    if (!many && !hasCenterHub && groups.length > 1) {
      const centerText = el('text', {
        x: 600, y: 348, 'text-anchor': 'middle',
        fill: 'var(--atlas-ink-sub)', 'font-size': 11, 'letter-spacing': 5, opacity: 0.65,
      });
      centerText.textContent = path.length ? 'CONSTELLATIONS' : 'MATHEMATICS ATLAS';
      svg.append(centerText);
    }

    const globalDeg = computeDegreeMap(original.nodes, original.edges);

    groups.forEach((group, i) => {
      const p = positions[i];
      const R = radiiList[i];
      const color = shades[i % shades.length];
      const stats = clusterStats(group);
      const gradId = `atlas-aura-${i}`;
      const grad = el('radialGradient', { id: gradId });
      grad.append(
        el('stop', { offset: '0%', 'stop-color': color, 'stop-opacity': isLight ? 0.24 : 0.34 }),
        el('stop', { offset: '58%', 'stop-color': color, 'stop-opacity': isLight ? 0.09 : 0.12 }),
        el('stop', { offset: '100%', 'stop-color': color, 'stop-opacity': 0 }),
      );
      defs.append(grad);

      const g = el('g', {
        'data-galaxy-group': i,
        role: 'button',
        tabindex: 0,
        'aria-label': `进入${group.name}，${group.nodes.length}个知识点`,
        class: 'galaxy-cluster',
      });

      // Soft volumetric halo + precision orbital ring
      g.append(
        el('circle', { cx: p.x, cy: p.y, r: R * 1.32, fill: `url(#${gradId})` }),
        el('circle', {
          cx: p.x, cy: p.y, r: R,
          fill: isLight ? 'rgba(255,255,255,0.52)' : 'rgba(10,22,45,0.44)',
          stroke: color,
          'stroke-opacity': isLight ? 0.45 : 0.52,
          'stroke-width': 1.4,
        }),
        el('circle', {
          cx: p.x, cy: p.y, r: R * 0.72,
          fill: 'none', stroke: color, 'stroke-opacity': 0.18, 'stroke-width': 0.8, 'stroke-dasharray': '2 4',
        }),
      );

      // Real SVG mastery progress arc around outer orbital ring
      if (stats.ratio > 0) {
        const arcR = R + 4.5;
        const circum = 2 * Math.PI * arcR;
        g.append(el('circle', {
          cx: p.x, cy: p.y, r: arcR,
          fill: 'none',
          stroke: '#22C55E',
          'stroke-width': 2.6,
          'stroke-linecap': 'round',
          'stroke-dasharray': `${(circum * stats.ratio).toFixed(1)} ${circum.toFixed(1)}`,
          transform: `rotate(-90 ${p.x} ${p.y})`,
        }));
      }

      // Real mini-constellation preview from top hub concepts inside this galaxy
      const topNodes = [...group.nodes]
        .sort((a, b) => (globalDeg.get(String(b.id)) || 0) - (globalDeg.get(String(a.id)) || 0))
        .slice(0, 14);
      const miniPos = new Map();
      topNodes.forEach((n, idx) => {
        const frac = idx === 0 ? 0.12 : 0.24 + Math.sqrt(idx / Math.max(1, topNodes.length)) * 0.54;
        const angle = idx * 2.39996 + i * 0.9;
        miniPos.set(String(n.id), {
          x: p.x + Math.cos(angle) * R * frac,
          y: p.y + Math.sin(angle) * R * frac,
        });
      });

      let miniEdgesPath = '';
      for (const e of original.edges) {
        const mpA = miniPos.get(String(e.source));
        const mpB = miniPos.get(String(e.target));
        if (mpA && mpB) {
          miniEdgesPath += `M${mpA.x.toFixed(1)} ${mpA.y.toFixed(1)}L${mpB.x.toFixed(1)} ${mpB.y.toFixed(1)}`;
        }
      }
      if (miniEdgesPath) {
        g.append(el('path', {
          d: miniEdgesPath,
          fill: 'none', stroke: color, 'stroke-opacity': isLight ? 0.38 : 0.42, 'stroke-width': 0.9,
        }));
      }

      topNodes.forEach((n, idx) => {
        const mp = miniPos.get(String(n.id));
        const isMain = idx < 3;
        g.append(el('circle', {
          cx: mp.x.toFixed(1),
          cy: mp.y.toFixed(1),
          r: isMain ? 3.2 : 1.9,
          fill: isMain ? (isLight ? color : '#F0F7FF') : color,
          opacity: isMain ? 0.95 : 0.72,
        }));
      });

      // Clean typography pill below the ring
      const titleY = p.y + R + 22;
      const nameText = el('text', {
        x: p.x, y: titleY, 'text-anchor': 'middle',
        fill: 'var(--atlas-ink)', 'font-size': many ? 15 : 16.5, 'font-weight': 700,
        'paint-order': 'stroke', stroke: 'var(--atlas-label-halo)', 'stroke-width': 4,
      });
      nameText.textContent = group.name;
      const countText = el('text', {
        x: p.x, y: titleY + 18, 'text-anchor': 'middle',
        fill: 'var(--atlas-ink-sub)', 'font-size': 12, 'font-weight': 500,
      });
      countText.textContent = `${group.nodes.length} 个知识点${stats.completed ? ` · ${Math.round(stats.ratio * 100)}% 掌握` : ''}`;

      g.append(
        nameText,
        countText,
        el('circle', { cx: p.x, cy: p.y + 8, r: R + 32, fill: 'transparent', class: 'cluster-hit' }),
      );
      svg.append(g);
    });

    applyDiveClass(svg, animate);
    root.replaceChildren(svg);
    renderTopNav(false);

    const mobileList = document.createElement('div');
    mobileList.className = 'galaxy-mobile-groups';
    mobileList.innerHTML = groups.map((group, i) => `<button type="button" data-galaxy-group="${i}"><i style="background:${shades[i % shades.length]}"></i><span>${esc(group.name)}</span><small>${group.nodes.length} ›</small></button>`).join('');
    root.append(mobileList);

    const bottomLeft = document.createElement('div');
    bottomLeft.className = 'atlas-bottom-left';
    bottomLeft.innerHTML = `<div class="galaxy-footer-note">${current.ai ? 'AI 细分仅为当前视图分类草案；未改写知识点或前置关系。' : '星系大小映射概念体量 · 悬停预览核心概念与跨领域关联 · 点击推进探索'}</div>`;
    root.append(bottomLeft);
    shown = groups.length;
    window.GraphExplorer?.refresh();
  }

  function showClusterHoverCard(index, event) {
    const group = groups[index];
    const svg = root.querySelector('svg.galaxy-overview');
    if (!group || !svg) return;

    const isLight = root.dataset.atlasTone === 'light';
    const shades = isLight ? LIGHT_SHADES : DARK_SHADES;
    const color = shades[index % shades.length];
    const stats = clusterStats(group);
    const links = (clusterLinks.get(index) || []).sort((a, b) => b.count - a.count);

    // Spotlight connected clusters & bridges
    svg.classList.add('has-cluster-focus');
    svg.querySelectorAll('.is-active,.is-linked').forEach((n) => n.classList.remove('is-active', 'is-linked'));
    svg.querySelector(`[data-galaxy-group="${index}"]`)?.classList.add('is-active');
    const linkedIndices = new Set(links.map((l) => l.other));
    linkedIndices.forEach((other) => {
      svg.querySelector(`[data-galaxy-group="${other}"]`)?.classList.add('is-linked');
    });
    svg.querySelectorAll('.galaxy-bridge').forEach((b) => {
      const a = Number(b.dataset.bridgeA);
      const bb = Number(b.dataset.bridgeB);
      if (a === index || bb === index) b.classList.add('is-linked');
    });

    const deg = computeDegreeMap(original.nodes, original.edges);
    const top4 = [...group.nodes]
      .sort((a, b) => (deg.get(String(b.id)) || 0) - (deg.get(String(a.id)) || 0))
      .slice(0, 4);

    const card = ensureHoverCard();
    const topBridge = links[0] ? `关联 ${esc(groups[links[0].other]?.name || '')} (${links[0].count})` : '独立学科星团';
    const pct = Math.round(stats.ratio * 100);
    card.innerHTML = `
      <div class="galaxy-hover-head">
        <strong><i style="background:${color}"></i>${esc(group.name)}</strong>
        <span>${group.nodes.length} 概念</span>
      </div>
      <div class="galaxy-hover-progress">
        <div class="galaxy-hover-progress-bar"><i style="width:${Math.max(stats.completed ? 6 : 0, pct)}%"></i></div>
        <small>已审核掌握 ${stats.completed} · 学习中 ${stats.learning}（${pct}%）</small>
      </div>
      <div class="galaxy-hover-tags">${top4.map((n) => `<span>${esc(n.name)}</span>`).join('')}</div>
      <div class="galaxy-hover-foot"><span>${topBridge}</span><b>点击进入 ↗</b></div>
    `;
    card.hidden = false;
    const box = root.getBoundingClientRect();
    const relX = event.clientX - box.left;
    const relY = event.clientY - box.top;
    const placeLeft = relX > box.width * 0.62 ? relX - card.offsetWidth - 18 : relX + 18;
    const left = Math.max(12, Math.min(box.width - card.offsetWidth - 12, placeLeft));
    const top = Math.max(58, Math.min(box.height - card.offsetHeight - 54, relY - 30));
    card.style.left = `${left}px`;
    card.style.top = `${top}px`;
  }

  function show(animate = true) {
    const started = performance.now();
    document.getElementById('graphConceptCard')?.classList.add('hidden');
    root.classList.remove('has-inspector');
    current = path.at(-1) || { name: '知识宇宙', nodes: original.nodes };
    scopeVersion++;
    aiController?.abort();
    aiController = null;
    aiBusy = false;
    groups = current.children || taxonomy.children(current, path.length);
    if (!path.length && original.nodes.length <= 90) groups = [];
    if (groups.length) clusterView(animate);
    else decorateLeaf(animate);
    lastDepth = path.length;
    root.dataset.renderer = 'galaxy-hierarchy';
    root.dataset.renderMs = (performance.now() - started).toFixed(2);
    window.GraphExplorer?.refresh();

    const renderedVersion = scopeVersion;
    queueMicrotask(() => {
      if (renderedVersion !== scopeVersion) return;
      const status = document.getElementById('graphStatus');
      const legend = document.getElementById('legend');
      if (status) {
        status.textContent = `全图 ${original.nodes.length} 个知识点 · 当前 ${groups.length ? `${groups.length} 个星系` : `${current.nodes.length} 个知识点`}`;
      }
      if (legend) {
        legend.innerHTML = groups.length
          ? '<span class="legend-ring-done">外环绿弧 = 掌握度</span><em>星系半径映射概念体量 · 跨星系光弧反映真实关联 · 点击推进探索</em>'
          : '<span class="legend-concept">概念</span><span class="legend-theorem">定理</span><span class="legend-property">性质</span><span class="legend-method">方法</span><span class="legend-ring-done">已掌握</span><span class="legend-ring-learn">学习中</span><em>点击节点聚焦邻域与详情</em>';
      }
    });
  }

  function go(index) {
    const group = groups[index];
    if (!group) return;
    hideHoverCard();
    path.push(group);
    show(true);
  }

  async function analyze() {
    if (aiBusy || current.nodes.length < 4 || current.nodes.length > 180) return;
    aiBusy = true;
    const version = scopeVersion;
    aiController = new AbortController();
    navRefresh();
    try {
      const response = await fetch(`${window.MATH_AGENT_API || 'http://127.0.0.1:8000'}/graph-navigation/suggest`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ label: current.name, concept_ids: current.nodes.map((n) => Number(n.id)) }),
        signal: aiController.signal,
      });
      const data = await response.json();
      if (version !== scopeVersion) return;
      if (!response.ok) throw Error(data.detail || 'AI 分类失败');
      const byId = new Map(current.nodes.map((n) => [Number(n.id), n]));
      current.children = data.groups.map((g) => ({
        name: g.name,
        nodes: g.concept_ids.map((id) => byId.get(id)).filter(Boolean),
        ai: true,
      }));
      current.ai = true;
      show(true);
    } catch (error) {
      if (error.name !== 'AbortError' && version === scopeVersion) window.showMessage?.(error.message);
    } finally {
      if (version === scopeVersion) { aiBusy = false; navRefresh(); }
    }
  }

  function navRefresh() {
    root.querySelector('.galaxy-navigation')?.remove();
    renderTopNav(!groups.length);
  }

  // Hover preview for macro clusters
  root.addEventListener('pointermove', (event) => {
    if (!groups.length) return;
    const cluster = event.target.closest('[data-galaxy-group]');
    if (cluster && cluster.tagName.toLowerCase() === 'g') {
      showClusterHoverCard(Number(cluster.dataset.galaxyGroup), event);
    } else if (!event.target.closest('.galaxy-hover-card')) {
      hideHoverCard();
    }
  });
  root.addEventListener('pointerleave', hideHoverCard);

  // Unified click controls for galaxy clusters, breadcrumbs, AI split, layout mode & leaf filters
  root.addEventListener('click', (event) => {
    const group = event.target.closest('[data-galaxy-group]');
    const depth = event.target.closest('[data-galaxy-depth]');
    const ai = event.target.closest('[data-galaxy-ai]');
    const layoutBtn = event.target.closest('[data-atlas-layout]');
    const typeBtn = event.target.closest('[data-atlas-type]');
    const prereqBtn = event.target.closest('[data-atlas-prereq]');
    const depthBtn = event.target.closest('[data-atlas-depth]');

    if (!group && !depth && !ai && !layoutBtn && !typeBtn && !prereqBtn && !depthBtn) return;
    event.preventDefault();
    event.stopImmediatePropagation();

    if (group) go(Number(group.dataset.galaxyGroup));
    else if (depth) { path = path.slice(0, Number(depth.dataset.galaxyDepth)); show(true); }
    else if (ai) analyze();
    else if (layoutBtn) {
      const next = layoutBtn.dataset.atlasLayout;
      if (next !== core.getLayoutMode()) {
        core.setLayoutMode(next);
        decorateLeaf(false);
        window.GraphExplorer?.refresh();
      }
    } else if (typeBtn) {
      core.setFilter({ type: typeBtn.dataset.atlasType });
      renderLeafBottomControls();
    } else if (prereqBtn) {
      core.setFilter({ prereqOnly: !core.getFilter().prereqOnly });
      renderLeafBottomControls();
    } else if (depthBtn) {
      core.setFilter({ depth: depthBtn.dataset.atlasDepth });
      renderLeafBottomControls();
    }
  }, true);

  root.addEventListener('keydown', (event) => {
    const group = event.target.closest('[data-galaxy-group]');
    if (group && ['Enter', ' '].includes(event.key)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      go(Number(group.dataset.galaxyGroup));
    }
  }, true);

  // Prevent HUD / cluster / filter clicks from starting a canvas pan drag
  root.addEventListener('pointerdown', (event) => {
    if (event.target.closest('.galaxy-navigation,.atlas-bottom-left,.atlas-hud-island,.galaxy-mobile-groups,[data-galaxy-group]')) {
      event.stopImmediatePropagation();
    }
  }, true);

  // Keep leaf depth pills in sync whenever selection changes
  document.addEventListener('atlasselectionchange', () => {
    if (!groups.length && current) renderLeafBottomControls();
  });

  window.MathGraphRenderer = {
    render(graph, palette) {
      const same = original.nodes === graph.nodes;
      original = graph;
      colors = palette || {};
      if (!same) { path = []; lastDepth = 0; }
      fetchProgressOnce();
      show(false);
    },
    refresh: core.refresh,
    selectNode: core.selectNode,
    clearSelection: core.clearSelection,
    setLayoutMode(mode) { core.setLayoutMode(mode); if (!groups.length && current) decorateLeaf(false); },
    getLayoutMode: core.getLayoutMode,
    toggleAtlasTone,
    getAtlasTone: () => root.dataset.atlasTone || resolveTone(),
    clear() {
      scopeVersion++;
      aiController?.abort();
      path = [];
      groups = [];
      current = null;
      original = { nodes: [], edges: [] };
      hideHoverCard();
      core.clear();
    },
    get stats() {
      return {
        nodes: original.nodes.length,
        edges: original.edges.length,
        visible: shown,
        groups: groups.length,
        depth: path.length,
        renderMs: Number(root.dataset.renderMs || 0),
        pendingFrame: core.stats.pendingFrame,
        aiDraft: Boolean(current?.ai),
        layoutMode: core.getLayoutMode(),
        tone: root.dataset.atlasTone || resolveTone(),
      };
    },
  };
})();
