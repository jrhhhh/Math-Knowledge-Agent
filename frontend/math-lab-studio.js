/* Math Lab Interactive Studio Layer:
   - Direction 1: Desmos curve-snap crosshair, direct on-canvas drag for x₀ & vector v
     (with eigenvector snap), and click-to-type exact parameter values (supports pi/2, e, fractions).
   - Direction 2: 3Blue1Brown I -> A matrix morph slider/play, h -> 0 secant-to-tangent
     convergence, Riemann refinement, Taylor/series/SVD auto-play, and 2D wheel zoom/pan.
   - Direction 3: Curated intuition & counterexample scenario cards, high-res SVG/PNG export,
     and one-click Save Experiment to Study Notes. */
(() => {
  const $ = (id) => document.getElementById(id);
  const root = $('math-lab');
  const plot = $('labPlot');
  if (!root || !plot || !window.MathLabAPI) return;

  const NS = 'http://www.w3.org/2000/svg';
  const API = window.MATH_AGENT_API || 'http://127.0.0.1:8000';
  const fmt = (v) => (v == null || !Number.isFinite(v) ? '—' : Number(v.toPrecision(5)).toString());
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /* ------------------------------------------------------------------
     Safe math constant parser for click-to-type exact slider values
     (supports numbers, pi, e, unary +/-, and +, -, *, / — zero eval)
     ------------------------------------------------------------------ */
  function parseConstantExpr(raw) {
    const src = String(raw || '').trim().toLowerCase().replace(/π/g, 'pi').replace(/\s+/g, '');
    if (!src || src.length > 40) return NaN;
    const tokens = src.match(/(?:\d+(?:\.\d+)?|\.\d+|pi|e|[+\-*/()])/g);
    if (!tokens || tokens.join('') !== src) return NaN;
    let i = 0;
    function parseExpr() {
      let val = parseTerm();
      while (tokens[i] === '+' || tokens[i] === '-') {
        const op = tokens[i++];
        const rhs = parseTerm();
        val = op === '+' ? val + rhs : val - rhs;
      }
      return val;
    }
    function parseTerm() {
      let val = parseFactor();
      while (tokens[i] === '*' || tokens[i] === '/') {
        const op = tokens[i++];
        const rhs = parseFactor();
        val = op === '*' ? val * rhs : val / rhs;
      }
      return val;
    }
    function parseFactor() {
      if (tokens[i] === '+') { i++; return parseFactor(); }
      if (tokens[i] === '-') { i++; return -parseFactor(); }
      if (tokens[i] === '(') {
        i++;
        const v = parseExpr();
        if (tokens[i++] !== ')') return NaN;
        return v;
      }
      const tok = tokens[i++];
      if (tok === 'pi') return Math.PI;
      if (tok === 'e') return Math.E;
      return Number(tok);
    }
    const result = parseExpr();
    return i === tokens.length && Number.isFinite(result) ? result : NaN;
  }

  /* ------------------------------------------------------------------
     Direction 3A: Curated Intuition & Counterexample Scenario Cards
     ------------------------------------------------------------------ */
  const SCENARIOS = {
    analysis: [
      { id: 'cusp', tag: '反例', title: '|x| 尖点不可导', desc: '连续但左右导数不等', run: () => {
        window.MathLabAPI.choose('derivative');
        $('labFunction').value = 'absolute';
        $('labExpression').value = 'abs(x)';
        window.MathLabAPI.setSliderExact('labX', 0);
        $('labH').value = '0.1';
        window.MathLabAPI.compute();
      } },
      { id: 'singularity', tag: '反例', title: '跨奇点反常积分', desc: '1/(x−1.5) 跨越奇点拒算', run: () => {
        window.MathLabAPI.choose('integral');
        $('labFunction').value = 'custom';
        $('labExpression').value = '1/(x-1.5)';
        window.MathLabAPI.setSliderExact('labA', 1);
        window.MathLabAPI.setSliderExact('labB', 2);
        window.MathLabAPI.compute();
      } },
      { id: 'taylor-sin', tag: '逼近', title: 'Taylor 逼近 sin x', desc: '观察高阶多项式贴合', run: () => {
        window.MathLabAPI.choose('taylor');
        $('exploreTaylorExpr').value = 'sin(x)';
        $('exploreTaylorOrder').value = '5';
        window.MathLabAPI.compute();
      } },
      { id: 'nonuniform', tag: '反例', title: '非一致收敛 xⁿ', desc: '逐点收敛但端点失守', run: () => {
        window.MathLabAPI.choose('sequence');
        $('exploreSequenceExpr').value = 'x^n';
        $('exploreSequenceLimit').value = '0';
        $('exploreSequenceN').value = '14';
        $('exploreSequenceLeft').value = '0';
        $('exploreSequenceRight').value = '0.98';
        window.MathLabAPI.compute();
      } },
      { id: 'path-limit', tag: '反例', title: '路径依赖二元极限', desc: '沿 y=x² 极限 ≠ 0', run: () => {
        window.MathLabAPI.choose('path');
        $('explorePathExpr').value = 'x^2*y/(x^4+y^2)';
        $('explorePathX').value = 't';
        $('explorePathY').value = 't^2';
        window.MathLabAPI.compute();
      } },
      { id: 'saddle', tag: '三维', title: '马鞍面与偏导', desc: '驻点非极值经典曲面', run: () => {
        window.MathLabAPI.choose('surface');
        $('labSurfacePreset').value = 'saddle';
        $('labSurfaceExpression').value = 'a*x^2-b*y^2';
        window.MathLabAPI.compute();
      } },
    ],
    algebra: [
      { id: 'sym-pos', tag: '正定', title: '对称矩阵 · 正交主轴', desc: '实特征方向相互垂直', run: () => {
        window.MathLabAPI.choose('linear');
        $('labMatrixPreset').value = 'symmetric';
        $('labMatrixInput').value = window.MathLabAPI.presets.symmetric;
        window.MathLabEditors?.sync(true);
        window.MathLabAPI.compute();
      } },
      { id: 'rot', tag: '复特征', title: '90° 旋转 · 无实特征', desc: '所有非零向量都被转离', run: () => {
        window.MathLabAPI.choose('linear');
        $('labMatrixPreset').value = 'rotation';
        $('labMatrixInput').value = window.MathLabAPI.presets.rotation;
        window.MathLabEditors?.sync(true);
        window.MathLabAPI.compute();
      } },
      { id: 'jordan', tag: '反例', title: 'Jordan 块不可对角化', desc: '几何重数 < 代数重数', run: () => {
        window.MathLabAPI.choose('linear');
        $('labMatrixPreset').value = 'jordan';
        $('labMatrixInput').value = window.MathLabAPI.presets.jordan;
        window.MathLabEditors?.sync(true);
        window.MathLabAPI.compute();
      } },
      { id: 'singular', tag: '降维', title: '奇异矩阵 · 压扁空间', desc: 'det A = 0 坍缩成直线', run: () => {
        window.MathLabAPI.choose('linear');
        $('labMatrixPreset').value = 'singular';
        $('labMatrixInput').value = window.MathLabAPI.presets.singular;
        window.MathLabEditors?.sync(true);
        window.MathLabAPI.compute();
      } },
      { id: 'svd', tag: '分解', title: 'SVD 单位圆三步变换', desc: '旋转 → 伸缩 → 再旋转', run: () => {
        window.MathLabAPI.choose('decomposition');
        $('exploreDecompositionView').value = 'svd';
        window.MathLabAPI.compute();
      } },
    ],
  };

  const scenarioBar = document.createElement('div');
  scenarioBar.id = 'labScenarios';
  scenarioBar.className = 'lab-scenarios';
  scenarioBar.setAttribute('aria-label', '精选数学直觉与反例情景');
  root.querySelector('.lab-layout')?.before(scenarioBar);

  function renderScenarios() {
    const group = window.MathLabAPI.isAlgebra() ? SCENARIOS.algebra : SCENARIOS.analysis;
    scenarioBar.innerHTML = `<span class="lab-scenarios-label">精选情景</span><div class="lab-scenarios-strip">${group.map((s) => `<button type="button" class="lab-scenario-chip" data-scenario="${s.id}" title="${esc(s.desc)}"><em>${esc(s.tag)}</em><span>${esc(s.title)}</span></button>`).join('')}</div>`;
    scenarioBar.querySelectorAll('[data-scenario]').forEach((btn) => {
      btn.onclick = () => {
        const found = group.find((s) => s.id === btn.dataset.scenario);
        if (found) {
          stopAnimation();
          found.run();
        }
      };
    });
  }

  /* ------------------------------------------------------------------
     Direction 1A: Click-to-Type Exact Value on Slider Outputs
     ------------------------------------------------------------------ */
  const SLIDER_BOUNDS = { labX: [-20, 20], labA: [-20, 20], labB: [-20, 20], labN: [1, 200], labV1: [-6, 6], labV2: [-6, 6] };
  root.querySelectorAll('output[data-lab-value]').forEach((out) => {
    out.classList.add('lab-editable-output');
    out.tabIndex = 0;
    out.setAttribute('role', 'button');
    const openEdit = () => {
      if (out.querySelector('input')) return;
      const targetId = out.dataset.labValue;
      const slider = $(targetId);
      if (!slider) return;
      const prev = slider.value;
      const input = document.createElement('input');
      input.type = 'text';
      input.className = 'lab-inline-num';
      input.value = prev;
      input.setAttribute('aria-label', '输入精确数值，支持 pi/2 等表达式');
      out.textContent = '';
      out.appendChild(input);
      input.focus();
      input.select();
      let done = false;
      const commit = (save) => {
        if (done) return;
        done = true;
        const parsed = save ? parseConstantExpr(input.value) : NaN;
        if (save && Number.isFinite(parsed)) {
          const [lo, hi] = SLIDER_BOUNDS[targetId] || [-20, 20];
          const val = targetId === 'labN' ? Math.round(parsed) : parsed;
          window.MathLabAPI.setSliderExact(targetId, val, lo, hi);
          if (targetId === 'labV1' || targetId === 'labV2') {
            window.MathLabAPI.renderMatrixMorph(window.MathLabAPI.getMatrixMorphT());
          } else {
            window.MathLabAPI.compute();
          }
        } else {
          out.textContent = slider.value;
        }
      };
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); commit(true); }
        else if (e.key === 'Escape') { e.preventDefault(); commit(false); }
      });
      input.addEventListener('blur', () => commit(true));
    };
    out.addEventListener('click', (e) => { e.preventDefault(); openEdit(); });
    out.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openEdit(); } });
  });

  /* ------------------------------------------------------------------
     Direction 1B + 2B: Canvas Hover Crosshair, Direct Drag & 2D Zoom/Pan
     ------------------------------------------------------------------ */
  const canvasWrap = root.querySelector('.lab-canvas');

  const hoverPill = document.createElement('div');
  hoverPill.className = 'lab-hover-pill';
  hoverPill.hidden = true;
  canvasWrap.appendChild(hoverPill);

  const plotTools = document.createElement('div');
  plotTools.className = 'lab-plot-tools';
  plotTools.setAttribute('role', 'toolbar');
  plotTools.setAttribute('aria-label', '实验图像工具');
  plotTools.innerHTML = `
    <span class="lab-zoom-group">
      <button type="button" data-lab-zoom="out" aria-label="缩小图像" title="缩小">−</button>
      <span id="labZoomReadout">100%</span>
      <button type="button" data-lab-zoom="in" aria-label="放大图像" title="放大">＋</button>
      <button type="button" data-lab-zoom="reset" title="重置视野">重置</button>
      <span class="lab-tool-sep"></span>
    </span>
    <button type="button" data-lab-export="svg" title="下载矢量 SVG 图像">SVG</button>
    <button type="button" data-lab-export="png" title="下载高清 2x PNG 图像">PNG</button>
  `;
  canvasWrap.appendChild(plotTools);

  const BASE_VB = { x: 0, y: 0, w: 640, h: 440 };
  let vb = { ...BASE_VB };

  function is3DMode() {
    const m = window.MathLabAPI.getMode();
    return m === 'surface' || m === 'gradient' || m === 'quadratic';
  }

  function applyViewBox() {
    plot.setAttribute('viewBox', `${vb.x.toFixed(2)} ${vb.y.toFixed(2)} ${vb.w.toFixed(2)} ${vb.h.toFixed(2)}`);
    const el = $('labZoomReadout');
    if (el) el.textContent = `${Math.round((BASE_VB.w / vb.w) * 100)}%`;
  }

  function resetViewBox() {
    vb = { ...BASE_VB };
    applyViewBox();
  }

  function zoom2D(factor, anchor = { x: 0.5, y: 0.5 }) {
    if (is3DMode()) return;
    const scale = Math.max(0.5, Math.min(5, (BASE_VB.w / vb.w) * factor));
    const w = BASE_VB.w / scale;
    const h = BASE_VB.h / scale;
    vb = {
      x: vb.x + (vb.w - w) * anchor.x,
      y: vb.y + (vb.h - h) * anchor.y,
      w,
      h,
    };
    applyViewBox();
  }

  function clientToSvg(clientX, clientY) {
    const rect = plot.getBoundingClientRect();
    if (!rect.width || !rect.height) return { x: 320, y: 220 };
    const scale = Math.min(rect.width / vb.w, rect.height / vb.h);
    const ox = rect.left + (rect.width - vb.w * scale) / 2;
    const oy = rect.top + (rect.height - vb.h * scale) / 2;
    return { x: vb.x + (clientX - ox) / scale, y: vb.y + (clientY - oy) / scale };
  }

  function hideCrosshair() {
    hoverPill.hidden = true;
    const ov = plot.querySelector('.lab-overlay');
    if (ov) ov.replaceChildren();
  }

  function drawCrosshair(sx, sy, labelHtml, clientX, clientY) {
    const ov = plot.querySelector('.lab-overlay');
    if (ov) {
      ov.innerHTML = `<line x1="${sx.toFixed(1)}" y1="30" x2="${sx.toFixed(1)}" y2="410" stroke="var(--accent)" stroke-width="1" stroke-dasharray="3 3" opacity="0.55"/><line x1="50" y1="${sy.toFixed(1)}" x2="590" y2="${sy.toFixed(1)}" stroke="var(--accent)" stroke-width="1" stroke-dasharray="3 3" opacity="0.55"/><circle cx="${sx.toFixed(1)}" cy="${sy.toFixed(1)}" r="5" fill="var(--accent)" stroke="var(--lab-halo)" stroke-width="2"/>`;
    }
    hoverPill.innerHTML = labelHtml;
    hoverPill.hidden = false;
    const box = canvasWrap.getBoundingClientRect();
    const rx = clientX - box.left;
    const ry = clientY - box.top;
    const left = Math.max(10, Math.min(box.width - hoverPill.offsetWidth - 10, rx + 14));
    const top = Math.max(10, ry - 40);
    hoverPill.style.left = `${left}px`;
    hoverPill.style.top = `${top}px`;
  }

  let dragMode = null; // null | 'x0' | 'vec-v' | 'pan'
  let panStart = null;

  plot.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || is3DMode()) return;
    const handle = event.target.closest?.('[data-drag-handle]');
    if (handle) {
      stopAnimation();
      dragMode = handle.dataset.dragHandle;
      plot.setPointerCapture(event.pointerId);
      plot.classList.add('lab-dragging');
      event.preventDefault();
      hideCrosshair();
      return;
    }
    if (BASE_VB.w / vb.w > 1.02) {
      dragMode = 'pan';
      panStart = { x: event.clientX, y: event.clientY, vb: { ...vb } };
      plot.setPointerCapture(event.pointerId);
      plot.classList.add('lab-dragging');
      event.preventDefault();
    }
  });

  plot.addEventListener('pointermove', (event) => {
    if (is3DMode()) { hideCrosshair(); return; }
    const geo = window.MathLabAPI.getPlotGeo();
    if (!geo) return;

    if (dragMode === 'pan' && panStart) {
      const rect = plot.getBoundingClientRect();
      const unit = Math.max(vb.w / rect.width, vb.h / rect.height);
      vb = {
        ...vb,
        x: panStart.vb.x - (event.clientX - panStart.x) * unit,
        y: panStart.vb.y - (event.clientY - panStart.y) * unit,
      };
      applyViewBox();
      return;
    }

    const pt = clientToSvg(event.clientX, event.clientY);

    if (dragMode === 'x0' && geo.kind === 'calculus' && geo.mode === 'derivative') {
      const xRaw = Math.max(geo.xmin + 0.1, Math.min(geo.xmax - 0.1, geo.fromX(pt.x)));
      const xSnapped = Math.round(xRaw * 20) / 20;
      window.MathLabAPI.setSliderExact('labX', xSnapped, -20, 20);
      window.MathLabAPI.previewDerivative(xSnapped, Number($('labH').value));
      return;
    }

    if (dragMode === 'vec-v' && geo.kind === 'matrix2d') {
      let vx = Math.max(-3, Math.min(3, geo.fromX(pt.x)));
      let vy = Math.max(-3, Math.min(3, geo.fromY(pt.y)));
      // Gentle magnetic snap onto real eigenvector directions when within 3.8 degrees
      const norm = Math.hypot(vx, vy);
      if (norm > 0.25 && geo.data?.directions?.length) {
        for (const dir of geo.data.directions) {
          const dn = Math.hypot(dir.vector[0], dir.vector[1]);
          if (!dn) continue;
          const ux = dir.vector[0] / dn;
          const uy = dir.vector[1] / dn;
          const dot = (vx * ux + vy * uy) / norm;
          if (Math.abs(dot) >= Math.cos((3.8 * Math.PI) / 180)) {
            const sign = dot >= 0 ? 1 : -1;
            vx = ux * norm * sign;
            vy = uy * norm * sign;
            break;
          }
        }
      }
      window.MathLabAPI.setVector(vx, vy);
      return;
    }

    // Idle hover: Desmos curve-snap crosshair for calculus plots
    if (geo.kind === 'calculus' && geo.samples?.length) {
      if (pt.x < 50 || pt.x > 590 || pt.y < 30 || pt.y > 410) { hideCrosshair(); return; }
      const xHover = geo.fromX(pt.x);
      let best = null;
      let bestDist = Infinity;
      for (const [sx, sy] of geo.samples) {
        if (sy === null || !Number.isFinite(sy)) continue;
        const d = Math.abs(sx - xHover);
        if (d < bestDist) { bestDist = d; best = [sx, sy]; }
      }
      if (!best || Math.abs(best[1]) > geo.ymax * 1.45) { hideCrosshair(); return; }
      const cx = geo.X(best[0]);
      const cy = geo.Y(best[1]);
      if (Math.hypot(cx - pt.x, cy - pt.y) > 95) { hideCrosshair(); return; }
      drawCrosshair(cx, cy, `<span>x = <b>${fmt(best[0])}</b></span><span>f(x) = <b>${fmt(best[1])}</b></span>`, event.clientX, event.clientY);
      return;
    }
    hideCrosshair();
  });

  const endDrag = () => {
    if (!dragMode) return;
    const prev = dragMode;
    dragMode = null;
    panStart = null;
    plot.classList.remove('lab-dragging');
    if (prev === 'x0') window.MathLabAPI.compute();
  };
  plot.addEventListener('pointerup', endDrag);
  plot.addEventListener('pointercancel', endDrag);
  plot.addEventListener('pointerleave', () => { if (!dragMode) hideCrosshair(); });

  plot.addEventListener('wheel', (event) => {
    if (is3DMode()) return;
    event.preventDefault();
    const rect = plot.getBoundingClientRect();
    const anchor = {
      x: Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)),
    };
    zoom2D(Math.exp(-event.deltaY * 0.0014), anchor);
  }, { passive: false });

  /* ------------------------------------------------------------------
     Direction 2A: 3Blue1Brown Morph Bar & Multi-Mode Auto-Play Animations
     ------------------------------------------------------------------ */
  const animBar = document.createElement('div');
  animBar.id = 'labAnimBar';
  animBar.className = 'lab-anim-bar';
  animBar.hidden = true;
  plot.insertAdjacentElement('afterend', animBar);

  let animFrame = 0;
  let animTimer = 0;
  let animRunning = false;

  function stopAnimation() {
    animRunning = false;
    if (animFrame) { cancelAnimationFrame(animFrame); animFrame = 0; }
    if (animTimer) { clearInterval(animTimer); animTimer = 0; }
    const playBtn = animBar.querySelector('[data-lab-play]');
    if (playBtn) {
      playBtn.setAttribute('aria-pressed', 'false');
      playBtn.textContent = playBtn.dataset.idleLabel || '▶ 播放演进';
    }
  }

  function renderAnimBar() {
    stopAnimation();
    const m = window.MathLabAPI.getMode();
    const mat = window.MathLabAPI.getLastMatrix();

    if (m === 'linear' && mat?.size === 2) {
      animBar.hidden = false;
      const t = window.MathLabAPI.getMatrixMorphT();
      animBar.innerHTML = `
        <button type="button" class="lab-play-btn" data-lab-play data-idle-label="▶ 播放 I → A 形变" aria-pressed="false">▶ 播放 I → A 形变</button>
        <label class="lab-morph-slider">
          <span>线性变换进度 t</span>
          <input id="labMorphRange" type="range" min="0" max="1" step="0.01" value="${t.toFixed(2)}" aria-label="线性变换进度 t">
          <output id="labMorphValue">${t.toFixed(2)}</output>
        </label>
      `;
      const slider = $('labMorphRange');
      const out = $('labMorphValue');
      const playBtn = animBar.querySelector('[data-lab-play]');
      const setT = (val) => {
        const clamped = Math.max(0, Math.min(1, val));
        slider.value = clamped.toFixed(2);
        out.textContent = clamped.toFixed(2);
        window.MathLabMotion?.range(slider);
        window.MathLabAPI.renderMatrixMorph(clamped);
      };
      window.MathLabMotion?.range(slider);
      slider.addEventListener('input', () => { stopAnimation(); setT(Number(slider.value)); });
      playBtn.onclick = () => {
        if (animRunning) { stopAnimation(); return; }
        animRunning = true;
        playBtn.setAttribute('aria-pressed', 'true');
        playBtn.textContent = '⏸ 暂停';
        const duration = 2000;
        const start = performance.now();
        const tick = (now) => {
          if (!animRunning) return;
          const u = Math.min(1, (now - start) / duration);
          // Smooth cubic ease-in-out
          const eased = u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
          setT(eased);
          if (u < 1) animFrame = requestAnimationFrame(tick);
          else stopAnimation();
        };
        setT(0);
        animFrame = requestAnimationFrame(tick);
      };
      return;
    }

    if (m === 'derivative') {
      animBar.hidden = false;
      animBar.innerHTML = `
        <button type="button" class="lab-play-btn" data-lab-play data-idle-label="▶ 演示 h → 0 割线趋近切线" aria-pressed="false">▶ 演示 h → 0 割线趋近切线</button>
        <span class="lab-anim-caption" id="labAnimCaption">拖动图中蓝色切点 x₀ 或点击播放，观察割线收敛至切线</span>
      `;
      const playBtn = animBar.querySelector('[data-lab-play]');
      const cap = $('labAnimCaption');
      playBtn.onclick = () => {
        if (animRunning) { stopAnimation(); return; }
        const x0 = Number($('labX').value);
        animRunning = true;
        playBtn.setAttribute('aria-pressed', 'true');
        playBtn.textContent = '⏸ 停止演示';
        const duration = 2400;
        const start = performance.now();
        const tick = (now) => {
          if (!animRunning) return;
          const u = Math.min(1, (now - start) / duration);
          const h = 1.6 * Math.pow(0.01 / 1.6, u);
          cap.textContent = `正在逼近：x₀ = ${x0} · h = ${h.toFixed(3)} → 0`;
          window.MathLabAPI.previewDerivative(x0, h);
          if (u < 1) animFrame = requestAnimationFrame(tick);
          else {
            $('labH').value = '0.01';
            stopAnimation();
            cap.textContent = '已收敛至 h = 0.01，正在同步 SymPy 精确结果…';
            window.MathLabAPI.compute();
          }
        };
        animFrame = requestAnimationFrame(tick);
      };
      return;
    }

    if (m === 'integral') {
      animBar.hidden = false;
      animBar.innerHTML = `
        <button type="button" class="lab-play-btn" data-lab-play data-idle-label="▶ 播放黎曼矩形加密收敛" aria-pressed="false">▶ 播放黎曼矩形加密收敛</button>
        <span class="lab-anim-caption" id="labAnimCaption">逐步细分矩形份数 n = 4 → 100，观察近似误差衰减</span>
      `;
      const playBtn = animBar.querySelector('[data-lab-play]');
      const cap = $('labAnimCaption');
      playBtn.onclick = () => {
        if (animRunning) { stopAnimation(); return; }
        animRunning = true;
        playBtn.setAttribute('aria-pressed', 'true');
        playBtn.textContent = '⏸ 暂停加密';
        const steps = [4, 6, 10, 16, 24, 36, 52, 72, 100];
        let idx = 0;
        const step = () => {
          if (!animRunning) return;
          const n = steps[idx++];
          window.MathLabAPI.setSliderExact('labN', n, 1, 200);
          window.MathLabAPI.previewIntegralN(n);
          cap.textContent = `当前分割：n = ${n} 份`;
          if (idx >= steps.length) {
            stopAnimation();
            cap.textContent = '已达 n = 100 份，正在校验精确积分…';
            window.MathLabAPI.compute();
          }
        };
        step();
        animTimer = setInterval(step, 260);
      };
      return;
    }

    if (m === 'taylor' || m === 'series' || m === 'sequence' || m === 'system' || m === 'decomposition') {
      const labels = {
        taylor: '▶ 演示阶数 m 递增贴合',
        series: '▶ 演示项数 N 演进',
        sequence: '▶ 演示函数列 n 演进',
        system: '▶ 自动播放消元步骤',
        decomposition: '▶ 自动播放 SVD 阶段',
      };
      animBar.hidden = false;
      animBar.innerHTML = `
        <button type="button" class="lab-play-btn" data-lab-play data-idle-label="${labels[m]}" aria-pressed="false">${labels[m]}</button>
        <span class="lab-anim-caption" id="labAnimCaption">自动按步推进参数，直观观察收敛或变换过程</span>
      `;
      const playBtn = animBar.querySelector('[data-lab-play]');
      playBtn.onclick = () => {
        if (animRunning) { stopAnimation(); return; }
        animRunning = true;
        playBtn.setAttribute('aria-pressed', 'true');
        playBtn.textContent = '⏸ 停止演进';
        let stepIdx = 0;
        const advance = () => {
          if (!animRunning) return;
          if (m === 'taylor') {
            const seq = [1, 2, 3, 4, 5, 7, 9];
            if (stepIdx >= seq.length) { stopAnimation(); return; }
            $('exploreTaylorOrder').value = String(seq[stepIdx++]);
            window.MathLabAPI.compute();
          } else if (m === 'series') {
            const seq = [5, 10, 20, 35, 60];
            if (stepIdx >= seq.length) { stopAnimation(); return; }
            $('labSeriesN').value = String(seq[stepIdx++]);
            $('labSeriesNValue').textContent = $('labSeriesN').value;
            window.MathLabAPI.compute();
          } else if (m === 'sequence') {
            const seq = [1, 3, 6, 10, 18, 30];
            if (stepIdx >= seq.length) { stopAnimation(); return; }
            $('exploreSequenceN').value = String(seq[stepIdx++]);
            window.MathLabAPI.compute();
          } else if (m === 'system') {
            const el = $('exploreSystemStep');
            if (!el) { stopAnimation(); return; }
            const max = Number(el.max || 0);
            if (stepIdx > max) { stopAnimation(); return; }
            el.value = String(stepIdx++);
            el.dispatchEvent(new Event('input', { bubbles: true }));
          } else if (m === 'decomposition') {
            const el = $('exploreSvdStage');
            if (!el) { stopAnimation(); return; }
            if (stepIdx > 3) { stopAnimation(); return; }
            el.value = String(stepIdx++);
            el.dispatchEvent(new Event('input', { bubbles: true }));
          }
        };
        advance();
        animTimer = setInterval(advance, m === 'system' || m === 'decomposition' ? 750 : 620);
      };
      return;
    }

    animBar.hidden = true;
  }

  /* ------------------------------------------------------------------
     Direction 3B: High-Res SVG & Retina 2x PNG Export
     ------------------------------------------------------------------ */
  function serializeResolvedSvg() {
    const cs = getComputedStyle(document.documentElement);
    const isDark = document.documentElement.dataset.theme === 'dark';
    const bgFill = isDark ? '#0B1930' : '#F8FBFF';
    const vars = ['--lab-grid', '--lab-axis', '--lab-ink', '--lab-ink-muted', '--lab-halo', '--lab-point-ink', '--lab-limit-ink', '--lab-curve', '--accent'];
    const clone = plot.cloneNode(true);
    clone.setAttribute('xmlns', NS);
    clone.setAttribute('width', '1280');
    clone.setAttribute('height', '880');
    clone.querySelector('.lab-overlay')?.remove();
    const bgRect = document.createElementNS(NS, 'rect');
    bgRect.setAttribute('x', String(vb.x));
    bgRect.setAttribute('y', String(vb.y));
    bgRect.setAttribute('width', String(vb.w));
    bgRect.setAttribute('height', String(vb.h));
    bgRect.setAttribute('fill', bgFill);
    clone.prepend(bgRect);

    const styleEl = document.createElementNS(NS, 'style');
    styleEl.textContent = `text { fill: ${cs.getPropertyValue('--lab-ink').trim() || '#374F6D'}; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif; font-size: 11.5px; }`;
    clone.prepend(styleEl);

    let markup = new XMLSerializer().serializeToString(clone);
    for (const v of vars) {
      const val = cs.getPropertyValue(v).trim();
      if (val) markup = markup.split(`var(${v})`).join(val);
    }
    return markup;
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportSvg() {
    const markup = serializeResolvedSvg();
    downloadBlob(new Blob([markup], { type: 'image/svg+xml;charset=utf-8' }), `math-lab-${window.MathLabAPI.getMode()}.svg`);
    window.showMessage?.('已导出矢量 SVG 实验图像。');
  }

  function exportPng() {
    const markup = serializeResolvedSvg();
    const img = new Image();
    const url = URL.createObjectURL(new Blob([markup], { type: 'image/svg+xml;charset=utf-8' }));
    img.onload = () => {
      const c = document.createElement('canvas');
      c.width = 1280;
      c.height = 880;
      c.getContext('2d').drawImage(img, 0, 0, 1280, 880);
      URL.revokeObjectURL(url);
      c.toBlob((blob) => {
        if (blob) {
          downloadBlob(blob, `math-lab-${window.MathLabAPI.getMode()}.png`);
          window.showMessage?.('已导出高清 2× PNG 实验图像。');
        }
      }, 'image/png');
    };
    img.onerror = () => { URL.revokeObjectURL(url); window.showMessage?.('PNG 导出失败，请先尝试 SVG 导出。'); };
    img.src = url;
  }

  plotTools.addEventListener('click', (event) => {
    const z = event.target.closest('[data-lab-zoom]');
    if (z) {
      if (z.dataset.labZoom === 'in') zoom2D(1.25);
      else if (z.dataset.labZoom === 'out') zoom2D(0.8);
      else resetViewBox();
      return;
    }
    const ex = event.target.closest('[data-lab-export]');
    if (ex) {
      if (ex.dataset.labExport === 'svg') exportSvg();
      else exportPng();
    }
  });

  /* ------------------------------------------------------------------
     Direction 3C: Save Current Experiment to Study Notes (POST /notes)
     ------------------------------------------------------------------ */
  const studyBtn = $('labToStudy');
  if (studyBtn && !$('labSaveNote')) {
    const row = document.createElement('div');
    row.className = 'lab-footer-actions';
    studyBtn.before(row);
    row.appendChild(studyBtn);

    const saveBtn = document.createElement('button');
    saveBtn.type = 'button';
    saveBtn.id = 'labSaveNote';
    saveBtn.dataset.uiIcon = 'save';
    saveBtn.textContent = '保存实验到笔记';
    saveBtn.onclick = async () => {
      const m = window.MathLabAPI.getMode();
      const course = window.MathLabAPI.isAlgebra() ? '高等代数' : '数学分析';
      const subjectLine = window.MathLabExplore.has(m)
        ? window.MathLabExplore.description(m)
        : ['series', 'surface'].includes(m)
          ? window.MathLabExtra.description(m)
          : m === 'linear'
            ? `矩阵 A：\n\`\`\`\n${$('labMatrixInput').value.trim()}\n\`\`\``
            : `函数表达式：\`f(x) = ${$('labExpression').value.trim()}\``;
      const resultText = ($('labResult')?.textContent || '').trim();
      const conditionText = ($('labCondition')?.textContent || '').trim();
      const modeNames = {
        derivative: '导数与割线切线实验',
        integral: '定积分与黎曼和实验',
        series: '数项级数实验',
        surface: '二元函数曲面与偏导实验',
        taylor: 'Taylor 多项式逼近实验',
        sequence: '函数列与一致收敛实验',
        path: '二元极限路径实验',
        gradient: '梯度与等高线实验',
        linear: '矩阵变换与特征值实验',
        system: '线性方程组消元实验',
        quadratic: '二次型与主轴实验',
        decomposition: 'SVD 分解与矩阵迭代实验',
      };
      const title = `${modeNames[m] || '数学实验'} · ${m === 'linear' ? $('labMatrixPreset').selectedOptions[0]?.textContent || '矩阵' : ($('labExpression')?.value || m).slice(0, 28)}`;
      const content = `## ${title}\n\n- **学科**：${course}\n- **实验对象**：${subjectLine}\n\n### 计算与观察结果\n${resultText || '（暂无数值结果）'}\n\n### 适用条件与数学说明\n${conditionText || '由本地 SymPy 符号引擎与数值网格生成。'}`;

      saveBtn.disabled = true;
      const prev = saveBtn.textContent;
      saveBtn.textContent = '保存中…';
      try {
        const res = await fetch(`${API}/notes`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title, course, content }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || '保存笔记失败');
        saveBtn.textContent = `已保存笔记 #${data.id}`;
        window.MathNotes?.load?.();
        window.showMessage?.(`已将当前实验保存至学习笔记 #${data.id}。`);
        setTimeout(() => { saveBtn.textContent = prev; saveBtn.disabled = false; }, 2200);
      } catch (err) {
        saveBtn.disabled = false;
        saveBtn.textContent = prev;
        window.showMessage?.(`实验保存失败：${err.message}`);
      }
    };
    row.appendChild(saveBtn);
  }

  /* ------------------------------------------------------------------
     Lifecycle Sync
     ------------------------------------------------------------------ */
  function syncToolsVisibility() {
    const zoomGroup = plotTools.querySelector('.lab-zoom-group');
    if (zoomGroup) zoomGroup.hidden = is3DMode();
  }

  document.addEventListener('mathlabmodechange', () => {
    resetViewBox();
    hideCrosshair();
    renderScenarios();
    syncToolsVisibility();
    renderAnimBar();
  });

  document.addEventListener('mathlabrender', () => {
    syncToolsVisibility();
    // Re-sync morph bar only when switching into/out of 2x2 matrix size
    const m = window.MathLabAPI.getMode();
    if (m === 'linear') {
      const hasMorph = Boolean($('labMorphRange'));
      const needMorph = window.MathLabAPI.getLastMatrix()?.size === 2;
      if (hasMorph !== needMorph) renderAnimBar();
    }
  });

  document.addEventListener('workspacechange', (e) => {
    if (e.detail?.view !== 'math-lab') stopAnimation();
  });

  renderScenarios();
  syncToolsVisibility();
  renderAnimBar();

  const allScenarios = [
    ...SCENARIOS.analysis.map((s) => ({ id: s.id, subject: '数学分析', tag: s.tag, title: s.title, desc: s.desc })),
    ...SCENARIOS.algebra.map((s) => ({ id: s.id, subject: '高等代数', tag: s.tag, title: s.title, desc: s.desc })),
  ];
  window.MathLabStudio = {
    scenarios: allScenarios,
    runScenario(id) {
      const found = [...SCENARIOS.analysis, ...SCENARIOS.algebra].find((s) => s.id === id);
      if (!found) return false;
      window.MathWorkspace?.showView('math-lab');
      stopAnimation();
      found.run();
      return true;
    },
  };
})();
