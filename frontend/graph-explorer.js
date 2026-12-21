/* Native inline pan/zoom, floating Apple-Maps-style HUD island,
   dual-tone canvas toggle, and seamless fullscreen explorer. */
(() => {
  const canvas = $('graphCanvas');
  const card = $('graphConceptCard');
  if (!canvas || !card) return;

  const originalParent = canvas.parentNode;
  const canvasNext = canvas.nextSibling;
  const cardParent = card.parentNode;

  const dialog = document.createElement('dialog');
  dialog.id = 'graphExplorer';
  dialog.setAttribute('aria-labelledby', 'graphExplorerTitle');
  dialog.innerHTML = `
    <header>
      <div><span>MATHEMATICS ATLAS</span><h2 id="graphExplorerTitle">沉浸探索知识宇宙</h2></div>
      <button type="button" id="closeGraphExplorer" aria-label="退出全屏探索">✕</button>
    </header>
    <div class="orbit-toolbar">
      <button id="orbitZoomOut" aria-label="缩小图谱">−</button>
      <output id="orbitZoom" aria-live="polite">100%</output>
      <button id="orbitZoomIn" aria-label="放大图谱">＋</button>
      <button id="orbitFit" data-ui-icon="grid">居中</button>
    </div>
    <div id="orbitStage"></div>
  `;
  document.body.appendChild(dialog);

  const openButton = document.createElement('button');
  openButton.id = 'openGraphExplorer';
  openButton.type = 'button';
  openButton.dataset.uiIcon = 'eye';
  openButton.textContent = '全屏探索';
  document.querySelector('#graph .graph-tools')?.prepend(openButton);

  // Floating Glass HUD Control Island inside #graphCanvas
  const hud = document.createElement('div');
  hud.className = 'atlas-hud-island';
  hud.setAttribute('role', 'toolbar');
  hud.setAttribute('aria-label', '知识图谱画布控制');
  hud.innerHTML = `
    <button type="button" data-hud-zoom="out" aria-label="缩小" title="缩小 (−)">−</button>
    <span class="atlas-hud-zoom" id="atlasHudZoom">100%</span>
    <button type="button" data-hud-zoom="in" aria-label="放大" title="放大 (+)">＋</button>
    <button type="button" data-hud-fit title="重置视角 (0)">居中</button>
    <span class="atlas-hud-div"></span>
    <button type="button" data-hud-tone title="切换星盘浅色/深空底色">深空星窗</button>
    <button type="button" data-hud-fullscreen title="切换全屏沉浸探索">全屏</button>
  `;
  canvas.appendChild(hud);

  let svg = null;
  let base = null;
  let view = null;
  let drag = null;
  let moved = false;
  let touches = new Map();
  let pinch = null;
  let applyFrame = 0;

  const percent = () => (base && view ? Math.round((base.w / view.w) * 100) : 100);

  function syncHudLabels() {
    const tone = canvas.dataset.atlasTone === 'light' ? 'light' : 'dark';
    const toneBtn = hud.querySelector('[data-hud-tone]');
    if (toneBtn) {
      toneBtn.textContent = tone === 'light' ? '深空星空' : '冰川星盘';
      toneBtn.title = tone === 'light' ? '切换为沉浸深空星空' : '切换为浅色冰川星盘';
    }
    const fsBtn = hud.querySelector('[data-hud-fullscreen]');
    if (fsBtn) fsBtn.textContent = dialog.open ? '退出全屏' : '全屏';
  }

  function bindSvg() {
    svg = canvas.querySelector('svg');
    if (!svg) { base = null; view = null; return false; }
    const b = svg.viewBox.baseVal;
    if (!b || !b.width) return false;
    base = { x: b.x, y: b.y, w: b.width, h: b.height };
    view = { ...base };
    const zoomEl = $('atlasHudZoom');
    if (zoomEl) zoomEl.textContent = '100%';
    const orbitZoom = $('orbitZoom');
    if (orbitZoom) orbitZoom.textContent = '100%';
    return true;
  }

  function apply() {
    if (applyFrame) return;
    applyFrame = requestAnimationFrame(() => {
      applyFrame = 0;
      if (!svg || !view) return;
      svg.setAttribute('viewBox', `${view.x.toFixed(2)} ${view.y.toFixed(2)} ${view.w.toFixed(2)} ${view.h.toFixed(2)}`);
      window.MathCosmosFX?.syncView();
      const pct = `${percent()}%`;
      const hudZoom = $('atlasHudZoom');
      if (hudZoom) hudZoom.textContent = pct;
      const orbitZoom = $('orbitZoom');
      if (orbitZoom) orbitZoom.textContent = pct;
    });
  }

  function fit() {
    if (!svg || !base) return;
    view = { ...base };
    apply();
  }

  function zoom(factor, anchor = { x: 0.5, y: 0.5 }) {
    if (!svg || !base || !view) {
      if (!bindSvg()) return;
    }
    const scale = Math.max(0.35, Math.min(5.5, (base.w / view.w) * factor));
    const w = base.w / scale;
    const h = base.h / scale;
    view = {
      x: view.x + (view.w - w) * anchor.x,
      y: view.y + (view.h - h) * anchor.y,
      w,
      h,
    };
    apply();
  }

  function closeFullscreen() {
    if (dialog.open) dialog.close();
  }

  function restoreFromFullscreen() {
    cancelAnimationFrame(applyFrame);
    applyFrame = 0;
    drag = null;
    touches.clear();
    pinch = null;
    originalParent.insertBefore(canvas, canvasNext);
    cardParent.appendChild(card);
    card.classList.add('hidden');
    dialog.classList.remove('has-inspector');
    canvas.classList.remove('orbit-expanded');
    syncHudLabels();
    fit();
    openButton.focus();
  }

  function openFullscreen() {
    if (dialog.open) return;
    if (!canvas.querySelector('svg')) {
      showMessage('当前没有可展开的图谱，请先查询知识点。');
      return;
    }
    card.classList.add('hidden');
    dialog.classList.remove('has-inspector');
    $('orbitStage').appendChild(canvas);
    dialog.appendChild(card);
    canvas.classList.add('orbit-expanded');
    dialog.showModal();
    syncHudLabels();
    fit();
    $('closeGraphExplorer')?.focus();
  }

  // HUD island button actions
  hud.addEventListener('click', (event) => {
    event.stopPropagation();
    const zoomBtn = event.target.closest('[data-hud-zoom]');
    if (zoomBtn) { zoom(zoomBtn.dataset.hudZoom === 'in' ? 1.25 : 0.8); return; }
    if (event.target.closest('[data-hud-fit]')) { fit(); return; }
    if (event.target.closest('[data-hud-tone]')) { window.MathGraphRenderer?.toggleAtlasTone?.(); syncHudLabels(); return; }
    if (event.target.closest('[data-hud-fullscreen]')) {
      if (dialog.open) closeFullscreen();
      else openFullscreen();
    }
  });

  openButton.onclick = openFullscreen;
  $('closeGraphExplorer').onclick = closeFullscreen;
  $('orbitFit').onclick = fit;
  $('orbitZoomIn').onclick = () => zoom(1.25);
  $('orbitZoomOut').onclick = () => zoom(0.8);
  dialog.addEventListener('close', restoreFromFullscreen);
  document.addEventListener('atlastonechange', syncHudLabels);
  document.addEventListener('workspacechange', (event) => {
    if (dialog.open && event.detail.view !== 'graph') closeFullscreen();
  });

  // Inline & fullscreen wheel zoom anchored at cursor
  canvas.addEventListener('wheel', (event) => {
    if (!svg) bindSvg();
    if (!svg || !view) return;
    event.preventDefault();
    const r = svg.getBoundingClientRect();
    const unit = Math.max(view.w / r.width, view.h / r.height);
    const w = view.w / unit;
    const h = view.h / unit;
    zoom(Math.exp(-event.deltaY * 0.0014), {
      x: Math.max(0, Math.min(1, (event.clientX - r.left - (r.width - w) / 2) / w)),
      y: Math.max(0, Math.min(1, (event.clientY - r.top - (r.height - h) / 2) / h)),
    });
  }, { passive: false });

  // Inline & fullscreen pointer pan + touch pinch
  canvas.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    if (event.target.closest('.atlas-hud-island,.galaxy-navigation,.atlas-bottom-left,.galaxy-mobile-groups')) return;
    if (!svg) bindSvg();
    if (!svg || !view) return;
    moved = false;
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (touches.size === 2) {
      const [a, b] = [...touches.values()];
      pinch = { distance: Math.hypot(a.x - b.x, a.y - b.y) };
      drag = null;
      canvas.setPointerCapture(event.pointerId);
      return;
    }
    const onInteractive = Boolean(event.target.closest('[data-graph-node-id],[data-galaxy-group]'));
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, view: { ...view }, onInteractive };
    if (!onInteractive) canvas.setPointerCapture(event.pointerId);
    canvas.classList.add('atlas-panning', 'orbit-dragging');
  });

  canvas.addEventListener('pointermove', (event) => {
    if (!svg || !view) return;
    if (touches.has(event.pointerId)) touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch && touches.size === 2) {
      const [a, b] = [...touches.values()];
      const distance = Math.hypot(a.x - b.x, a.y - b.y);
      if (distance && pinch.distance) zoom(distance / pinch.distance);
      pinch.distance = distance;
      moved = true;
      return;
    }
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (Math.hypot(dx, dy) > 4) {
      moved = true;
      if (drag.onInteractive && !canvas.hasPointerCapture(event.pointerId)) {
        canvas.setPointerCapture(event.pointerId);
      }
    }
    if (!moved) return;
    const r = svg.getBoundingClientRect();
    const unit = Math.max(view.w / r.width, view.h / r.height);
    view = { ...view, x: drag.view.x - dx * unit, y: drag.view.y - dy * unit };
    apply();
  });

  const endDrag = (event) => {
    touches.delete(event.pointerId);
    pinch = null;
    drag = null;
    canvas.classList.remove('atlas-panning', 'orbit-dragging');
  };
  canvas.addEventListener('pointerup', endDrag);
  canvas.addEventListener('pointercancel', endDrag);

  // Suppress accidental click right after dragging; click on blank clears spotlight/selection
  canvas.addEventListener('click', (event) => {
    if (moved) {
      moved = false;
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    if (!event.target.closest('[data-graph-node-id],[data-galaxy-group],.atlas-hud-island,.galaxy-navigation,.atlas-bottom-left,.galaxy-mobile-groups')) {
      window.MathGraphRenderer?.clearSelection?.();
    }
  }, true);

  // Keyboard shortcuts when inside fullscreen or focused on graph
  const handleKeyZoom = (event) => {
    if (event.target.closest('input,textarea,select')) return;
    if (event.key === '+' || event.key === '=') { event.preventDefault(); zoom(1.25); }
    else if (event.key === '-') { event.preventDefault(); zoom(0.8); }
    else if (event.key === '0') { event.preventDefault(); fit(); }
  };
  dialog.addEventListener('keydown', handleKeyZoom);

  syncHudLabels();

  window.GraphExplorer = {
    refresh() {
      bindSvg();
      if (!canvas.contains(hud)) canvas.appendChild(hud);
      syncHudLabels();
      window.MathCosmosFX?.syncView();
    },
    open: openFullscreen,
    close: closeFullscreen,
    fit,
    zoom,
  };
})();
