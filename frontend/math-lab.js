/* Symbolic values come only from the bounded local math service.
   Exposes clean geometry, 60fps matrix morphing, and interactive drag hooks
   on window.MathLabAPI for math-lab-studio.js. */
(() => {
  const $ = (id) => document.getElementById(id);
  const API = window.MATH_AGENT_API || 'http://127.0.0.1:8000';
  const escape = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmt = (v) => (v == null ? '不存在或不可计算' : Number(v.toPrecision(7)).toString());

  const catalog = [
    ['幂函数与基本函数', [['square', 'x²', 'x^2', 1, 0, 1], ['cube', 'x³', 'x^3', 1, 0, 1], ['linear', 'x', 'x', 1, 0, 1], ['constant', '常数 1', '1', 1, 0, 1], ['power', 'xⁿ 示例 x⁴', 'x^4', 1, 0, 1], ['root', '√x', 'sqrt(x)', 1, 0, 2], ['reciprocal', '1/x', '1/x', 1, 1, 2], ['reciprocal2', '1/x²', '1/x^2', 1, 1, 2], ['absolute', '|x|', 'abs(x)', 0, -1, 1]]],
    ['指数与对数', [['exp', 'eˣ', 'exp(x)', 1, 0, 1], ['base2', '2ˣ', '2^x', 1, 0, 1], ['log', 'ln x', 'log(x)', 1, 1, 2], ['log10', 'log₁₀ x', 'log(x)/log(10)', 1, 1, 2]]],
    ['三角与反三角', [['sine', 'sin x', 'sin(x)', 1, 0, 1], ['cosine', 'cos x', 'cos(x)', 1, 0, 1], ['tangent', 'tan x', 'tan(x)', 0.5, 0, 1], ['cotangent', 'cot x', 'cot(x)', 1, 0.5, 1], ['secant', 'sec x', 'sec(x)', 0.5, 0, 1], ['cosecant', 'csc x', 'csc(x)', 1, 0.5, 1], ['arcsine', 'arcsin x', 'asin(x)', 0.5, -0.5, 0.5], ['arccosine', 'arccos x', 'acos(x)', 0.5, -0.5, 0.5], ['arctangent', 'arctan x', 'atan(x)', 1, 0, 1]]],
    ['双曲与常用积分型', [['sinh', 'sinh x', 'sinh(x)', 1, 0, 1], ['cosh', 'cosh x', 'cosh(x)', 1, 0, 1], ['tanh', 'tanh x', 'tanh(x)', 1, 0, 1], ['atanform', '1/(1+x²)', '1/(1+x^2)', 1, 0, 1], ['asinform', '1/√(1−x²)', '1/sqrt(1-x^2)', 0.5, -0.5, 0.5], ['gaussian', 'e^(−x²)', 'exp(-x^2)', 1, -1, 1], ['product', 'x eˣ', 'x*exp(x)', 1, 0, 1], ['composition', 'sin(x²)', 'sin(x^2)', 1, 0, 1]]],
  ];
  const examples = catalog.flatMap((g) => g[1]);
  const presets = {
    symmetric: '2 1\n1 2',
    rotation: '0 -1\n1 0',
    jordan: '1 1\n0 1',
    singular: '1 2\n2 4',
    three: '2 1 0\n1 2 1\n0 1 2',
    four: '1 0 0 0\n0 2 0 0\n0 0 3 0\n0 0 0 4',
  };

  $('labFunction').innerHTML = catalog.map(([title, list]) => `<optgroup label="${title}">${list.map((e) => `<option value="${e[0]}">${e[1]}</option>`).join('')}</optgroup>`).join('') + '<option value="custom">自定义表达式</option>';

  let mode = 'derivative';
  let lastAnalysis = 'derivative';
  let lastAlgebra = 'linear';
  let requestVersion = 0;
  let controller = null;
  let timer = null;
  let lastMatrix = null;
  let lastCalculus = null;
  let lastPayload = null;
  let lastGeo = null;
  let matrixMorphT = 1;
  const sectionSelection = {};

  const number = (id) => Number($(id).value);
  const typeset = () => {
    if (typeof window.typesetMath === 'function') {
      window.typesetMath($('labFormula'), { silent: true });
      window.typesetMath($('labMatrixResults'), { silent: true });
      return;
    }
    window.MathJax?.typesetPromise?.([$('labFormula'), $('labMatrixResults')]).catch(() => {});
  };
  const formula = (label, latex) => `<div><span>${label}</span><div>\\[${escape(latex)}\\]</div></div>`;
  const matrixTable = (m) => `<table class="lab-matrix-table"><tbody>${m.map((r) => `<tr>${r.map((v) => `<td>${escape(v)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;

  function kpiHtml(items, note = '') {
    const cards = items.map(([color, label, value, exactText]) => (
      `<span class="lab-kpi-chip" style="--kpi-color:${color}"><i aria-hidden="true"></i><small>${escape(label)}</small><b>${escape(value)}</b><span class="sr-only">${escape(exactText || '')}</span></span>`
    )).join('');
    return `<div class="lab-kpi-row">${cards}</div>${note ? `<p class="lab-kpi-note">${escape(note)}</p>` : ''}`;
  }

  function axes(xmin = -6, xmax = 6, ymax = 6) {
    const X = (x) => 50 + ((x - xmin) / (xmax - xmin)) * 540;
    const Y = (y) => 220 - (y / ymax) * 180;
    const fromX = (sx) => xmin + ((sx - 50) / 540) * (xmax - xmin);
    const fromY = (sy) => ((220 - sy) / 180) * ymax;
    let markup = '';
    for (let i = 0; i <= 10; i++) {
      const x = xmin + ((xmax - xmin) * i) / 10;
      markup += `<path d="M${X(x)} 30V410 M50 ${40 + 36 * i}H590" stroke="var(--lab-grid)" fill="none"/>`;
      if (i % 2 === 0) markup += `<text x="${X(x)}" y="429" text-anchor="middle">${fmt(x)}</text>`;
    }
    markup += `<path d="M50 ${Y(0)}H590 M${X(0)} 30V410" stroke="var(--lab-axis)"/><text x="598" y="${Y(0) - 8}">x</text><text x="${X(0) + 8}" y="28">y</text>`;
    return { X, Y, fromX, fromY, markup, xmin, xmax, ymax };
  }

  function emitRender(extra = {}) {
    document.dispatchEvent(new CustomEvent('mathlabrender', { detail: { mode, geo: lastGeo, ...extra } }));
  }

  function plot(data) {
    const ys = data.samples.map((p) => p[1]).filter(Number.isFinite).map(Math.abs).sort((a, b) => a - b);
    const ymax = Math.max(2, Math.min(100, ys[Math.floor(ys.length * 0.85)] || 6), Math.abs(data.y || 0) * 1.25, Math.abs(data.end || 0) * 1.25);
    const geo = axes(data.x_min, data.x_max, ymax);
    const { X, Y, markup } = geo;
    let shapes = markup;

    for (const r of data.rectangles || []) {
      shapes += `<rect x="${Math.min(X(r.x), X(r.x + r.dx))}" y="${Math.min(Y(0), Y(r.y))}" width="${Math.abs(X(r.x + r.dx) - X(r.x))}" height="${Math.abs(Y(r.y) - Y(0))}" fill="${r.y >= 0 ? '#79a8ef55' : '#dfa47555'}" stroke="${r.y >= 0 ? '#3b82f644' : '#d9770644'}" stroke-width="0.6"/>`;
    }

    let points = [];
    const flush = () => {
      if (points.length > 1) shapes += `<polyline points="${points.join(' ')}" stroke="var(--lab-curve)" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
      points = [];
    };
    let previous = null;
    for (const [x, y] of data.samples) {
      if (y === null || Math.abs(y) > ymax * 1.5 || (previous !== null && Math.abs(y - previous) > ymax * 0.8)) {
        flush();
        previous = null;
        continue;
      }
      points.push(`${X(x)},${Y(y)}`);
      previous = y;
    }
    flush();

    if (mode === 'derivative' && !data.warning) {
      const x = number('labX');
      const h = number('labH');
      for (const [slope, color, dash] of [[data.secant, '#c17c52', '6 5'], [data.tangent, '#2f9e8f', '']]) {
        if (slope !== null) {
          shapes += `<line x1="${X(data.x_min)}" y1="${Y(data.y + slope * (data.x_min - x))}" x2="${X(data.x_max)}" y2="${Y(data.y + slope * (data.x_max - x))}" stroke="${color}" stroke-width="2.2" stroke-dasharray="${dash}"/>`;
        }
      }
      shapes += `<circle cx="${X(x + h)}" cy="${Y(data.end)}" r="5" fill="#c17c52" stroke="var(--lab-halo)" stroke-width="1.6"/>`;
      shapes += `<g data-drag-handle="x0" class="lab-drag-handle" role="slider" aria-label="拖动切点 x₀"><circle cx="${X(x)}" cy="${Y(data.y)}" r="15" fill="var(--lab-curve)" opacity="0.16" class="lab-handle-halo"/><circle cx="${X(x)}" cy="${Y(data.y)}" r="6" fill="var(--lab-curve)" stroke="var(--lab-halo)" stroke-width="2"/></g>`;
    }

    $('labPlot').innerHTML = `<title>${mode === 'derivative' ? '函数、割线与切线' : '带符号积分与矩形和'}</title><defs><clipPath id="labClip"><rect x="30" y="20" width="580" height="395"/></clipPath></defs><g clip-path="url(#labClip)">${shapes}</g><g class="lab-overlay" pointer-events="none"></g>`;
    lastGeo = { kind: 'calculus', mode, ...geo, samples: data.samples, data };
    emitRender();
  }

  function parseMatrixNums(data) {
    return data.matrix.flat().map((v) => (v.includes('/') ? v.split('/').map(Number).reduce((a, b) => a / b) : Number(v)));
  }

  function detectEigenHit(v, directions) {
    const vNorm = Math.hypot(v[0], v[1]);
    if (vNorm < 1e-6 || !directions?.length) return null;
    const ux = v[0] / vNorm;
    const uy = v[1] / vNorm;
    for (const dir of directions) {
      const dn = Math.hypot(dir.vector[0], dir.vector[1]);
      if (dn < 1e-6) continue;
      const dot = Math.abs(ux * (dir.vector[0] / dn) + uy * (dir.vector[1] / dn));
      if (dot >= Math.cos((4.8 * Math.PI) / 180)) {
        return { lambda: dir.value, vector: dir.vector };
      }
    }
    return null;
  }

  function matrixPlot(data, morphT = matrixMorphT) {
    matrixMorphT = Math.max(0, Math.min(1, Number(morphT)));
    let shapes = '';
    if (data.size === 2) {
      const mFull = parseMatrixNums(data);
      const t = matrixMorphT;
      // Continuous 3Blue1Brown linear interpolation: M(t) = (1-t)I + tA
      const m = [
        (1 - t) + t * mFull[0], t * mFull[1],
        t * mFull[2], (1 - t) + t * mFull[3],
      ];
      const v = [number('labV1'), number('labV2')];
      const T = (p) => [m[0] * p[0] + m[1] * p[1], m[2] * p[0] + m[3] * p[1]];
      const TFull = (p) => [mFull[0] * p[0] + mFull[1] * p[1], mFull[2] * p[0] + mFull[3] * p[1]];
      const w = T(v);
      const wFull = TFull(v);
      const extent = Math.max(4, 3 * (Math.abs(mFull[0]) + Math.abs(mFull[1])), 3 * (Math.abs(mFull[2]) + Math.abs(mFull[3])), ...wFull.map(Math.abs), ...v.map(Math.abs)) * 1.15;
      const geo = axes(-extent, extent, extent);
      const { X, Y, markup } = geo;
      shapes = markup;

      const line = (a, b, c, width = 1, dash = '', extra = '') => `<line x1="${X(a[0])}" y1="${Y(a[1])}" x2="${X(b[0])}" y2="${Y(b[1])}" stroke="${c}" stroke-width="${width}" stroke-dasharray="${dash}" ${extra}/>`;

      // Transformed grid lines (morphed smoothly with t)
      for (let i = -3; i <= 3; i++) {
        shapes += line(T([i, -3]), T([i, 3]), '#7fbcc6', i === 0 ? 1.5 : 1, '', 'opacity="0.72"')
          + line(T([-3, i]), T([3, i]), '#7fbcc6', i === 0 ? 1.5 : 1, '', 'opacity="0.72"');
      }

      // Transformed unit square (shows |det M(t)| area scaling visually)
      shapes += `<polygon points="${[[0, 0], [1, 0], [1, 1], [0, 1]].map((p) => T(p)).map((p) => `${X(p[0])},${Y(p[1])}`).join(' ')}" fill="#75aee747" stroke="var(--lab-curve)" stroke-width="1.6"/>`;

      // Real eigenvector invariant lines
      const eigenHit = detectEigenHit(v, data.directions);
      for (const e of data.directions) {
        const norm = Math.hypot(...e.vector);
        if (!norm) continue;
        const u = e.vector.map((x) => x / norm);
        const isHit = eigenHit && Math.abs(eigenHit.lambda - e.value) < 1e-6;
        shapes += line(u.map((x) => -x * extent), u.map((x) => x * extent), isHit ? '#a855f7' : '#9164ce', isHit ? 3.2 : 2, isHit ? '' : '5 5');
      }

      // Basis vectors e1, e2 under M(t)
      shapes += line([0, 0], T([1, 0]), '#10b981', 2.2) + line([0, 0], T([0, 1]), '#f59e0b', 2.2);

      // Original vector v (blue) & transformed vector M(t)v (amber-coral)
      shapes += line([0, 0], v, 'var(--lab-curve)', 3) + line([0, 0], w, '#d97742', 3);
      shapes += `<circle cx="${X(w[0])}" cy="${Y(w[1])}" r="4.5" fill="#d97742" stroke="var(--lab-halo)" stroke-width="1.5"/>`;
      shapes += `<text x="${X(w[0]) + 8}" y="${Y(w[1]) - 8}" fill="#d97742" font-weight="600">${t < 0.99 ? 'M(t)v' : 'Av'}</text>`;

      // Draggable tip handle for input vector v
      shapes += `<g data-drag-handle="vec-v" class="lab-drag-handle" role="button" aria-label="拖动输入向量 v"><circle cx="${X(v[0])}" cy="${Y(v[1])}" r="16" fill="var(--lab-curve)" opacity="0.18" class="lab-handle-halo"/><circle cx="${X(v[0])}" cy="${Y(v[1])}" r="6" fill="var(--lab-curve)" stroke="var(--lab-halo)" stroke-width="2"/><text x="${X(v[0]) + 9}" y="${Y(v[1]) - 8}" fill="var(--lab-curve)" font-weight="700">v</text></g>`;

      const absDet = data.determinant.startsWith('-') ? data.determinant.slice(1) : data.determinant;
      const morphDet = m[0] * m[3] - m[1] * m[2];
      const eigenNote = eigenHit
        ? `✦ 命中特征方向！Av = ${fmt(eigenHit.lambda)} · v（共线不变）`
        : data.directions.length
          ? '紫色虚线为实特征方向；可直接在图上拖动蓝色向量 v 箭头探索特征方向。'
          : '该矩阵没有实特征方向，复特征值见下方。';
      $('labResult').innerHTML = kpiHtml([
        ['var(--lab-curve)', '输入向量 v', `(${v.map(fmt).join(', ')})`],
        ['#d97742', t < 0.99 ? `M(${t.toFixed(2)})v` : 'Av', `(${w.map(fmt).join(', ')})`],
        ['#10b981', '面积缩放 |det|', t < 0.99 ? fmt(Math.abs(morphDet)) : absDet],
        ['#9164ce', '实特征方向', data.directions.length ? `${data.directions.length} 个` : '无'],
      ], eigenNote);

      $('labPlot').innerHTML = `<title>矩阵变换与实特征方向</title><defs><clipPath id="labClip"><rect x="30" y="20" width="580" height="400"/></clipPath></defs><g clip-path="url(#labClip)">${shapes}</g><g class="lab-overlay" pointer-events="none"></g>`;
      lastGeo = { kind: 'matrix2d', mode: 'linear', ...geo, data, morphT: t, eigenHit };
    } else {
      const eig = data.eigenvalues;
      const extent = Math.max(2, ...eig.flatMap((e) => [Math.abs(e.real), Math.abs(e.imag)])) * 1.3;
      const geo = axes(-extent, extent, extent);
      const { X, Y, markup } = geo;
      shapes = markup;
      for (const e of eig) {
        shapes += `<circle cx="${X(e.real)}" cy="${Y(e.imag)}" r="7" fill="#7c5ce6" stroke="var(--lab-halo)" stroke-width="1.8"/><text x="${X(e.real) + 11}" y="${Y(e.imag) - 12}">λ · 重数 ${e.algebraic_multiplicity}</text>`;
      }
      $('labResult').innerHTML = kpiHtml([
        ['#7c5ce6', '矩阵阶数', `${data.size} × ${data.size}`],
        ['var(--lab-curve)', '特征值个数', `${eig.length} 组`],
        ['#10b981', '行列式 det A', data.determinant],
      ], '特征值在复平面的位置：横轴为实部，纵轴为虚部。高阶矩阵不投影成二维线性变换。');
      $('labPlot').innerHTML = `<title>特征值复平面</title><defs><clipPath id="labClip"><rect x="30" y="20" width="580" height="400"/></clipPath></defs><g clip-path="url(#labClip)">${shapes}</g><g class="lab-overlay" pointer-events="none"></g>`;
      lastGeo = { kind: 'matrixNd', mode: 'linear', ...geo, data };
    }
    emitRender();
  }

  function matrixResults(data) {
    const result = $('labMatrixResults');
    result.innerHTML = `<div class="lab-stat-grid">${[['行列式', data.determinant], ['迹', data.trace], ['秩', data.rank], ['零空间维数', data.nullity]].map(([k, v]) => `<div><small>${k}</small><strong>${escape(v)}</strong></div>`).join('')}</div><div class="lab-formula">${formula('特征多项式 det(λI − A)', data.characteristic)}${formula('最小多项式', data.minimal)}</div><h3>特征值与特征空间</h3><div class="lab-scroll"><table><thead><tr><th>精确特征值</th><th>数值近似</th><th>代数 / 几何重数</th><th>特征空间基</th></tr></thead><tbody>${data.eigenvalues.map((e) => `<tr><td>\\(${escape(e.latex)}\\)</td><td>${fmt(e.real)}${Math.abs(e.imag) > 1e-12 ? ` ${e.imag < 0 ? '−' : '+'} ${fmt(Math.abs(e.imag))}i` : ''}</td><td>${e.algebraic_multiplicity} / ${e.geometric_multiplicity}</td><td>${e.vectors.map((v) => `(${v.map(escape).join(', ')})ᵀ`).join('<br>')}</td></tr>`).join('')}</tbody></table></div><p>实数域可对角化：${data.diagonalizable_real ? '是' : '否'} · 复数域可对角化：${data.diagonalizable_complex ? '是' : '否'}${data.symmetric ? ` · 对称矩阵 · 正定：${data.positive_definite ? '是' : '否'} · 半正定：${data.positive_semidefinite ? '是' : '否'}` : ' · 非对称矩阵，不应用对称矩阵的正定判据'}</p><details open><summary>各阶主子式与顺序主子式</summary><p>主子式选取相同的行、列索引；顺序主子式选前 k 行与前 k 列。</p><div class="lab-scroll"><table><thead><tr><th>阶数</th><th>行列索引</th><th>主子式值</th><th>顺序主子式</th></tr></thead><tbody>${data.principal_minors.map((p) => `<tr><td>${p.order}</td><td>${p.indices.join(', ')}</td><td>${escape(p.value)}</td><td>${p.indices.every((v, i) => v === i + 1) ? '是' : '—'}</td></tr>`).join('')}</tbody></table></div></details><details><summary>行最简形、逆矩阵与零空间</summary><h4>行最简形</h4>${matrixTable(data.rref)}<h4>逆矩阵</h4>${data.inverse ? matrixTable(data.inverse) : '<p>矩阵奇异，无逆矩阵。</p>'}<h4>零空间基</h4><p>${data.nullspace.map((v) => `(${v.map(escape).join(', ')})ᵀ`).join('；') || '零空间只有零向量，基为空。'}</p></details><p class="lab-checks">一致性检查：迹 = 特征值之和 ${data.checks.trace_equals_eigen_sum ? '✓' : '未通过'} · 行列式 = 特征值之积 ${data.checks.det_equals_eigen_product ? '✓' : '未通过'} · Cayley–Hamilton ${data.checks.cayley_hamilton ? '✓' : '未通过'}</p>`;
    typeset();
  }

  function renderCalculusResult(data, payload) {
    if (data.warning) {
      $('labResult').textContent = data.warning;
      $('labCondition').textContent = '函数图像已更新。观察点或积分区间不满足条件，本次不显示切线、割线或积分结果；请调整对应参数。';
      return;
    }
    if (mode === 'derivative') {
      $('labResult').innerHTML = kpiHtml([
        ['var(--lab-curve)', `切点 x₀ = ${payload.x}`, `f(x₀) = ${fmt(data.y)}`],
        ['#c17c52', `割线 (h = ${payload.h})`, `斜率 = ${fmt(data.secant)}`],
        ['#2f9e8f', '双侧导数', `双侧导数 = ${fmt(data.tangent)}`],
      ], '可直接拖动图中蓝色切点 x₀，或点击下方动画演示 h → 0 割线逼近切线。');
      $('labCondition').textContent = '蓝色为函数，棕色虚线为割线，青色为切线。只有定义域内点且左右差商极限相等并有限时显示双侧导数；定义域端点不能据单侧结果称双侧可导。';
    } else {
      const err = data.exact_value !== null ? fmt(Math.abs(data.sum - data.exact_value)) : null;
      const items = [
        ['#2f9e8f', `定积分 [${payload.a}, ${payload.b}]`, `定积分 = ${fmt(data.exact_value)}`],
        ['var(--lab-curve)', `中点矩形和 (${payload.n} 份)`, fmt(data.sum)],
      ];
      if (err !== null) items.push(['#c17c52', '近似误差', err]);
      $('labResult').innerHTML = kpiHtml(items);
      if (data.exact) $('labFormula').innerHTML += formula('定积分精确表达式', data.exact);
      typeset();
      $('labCondition').textContent = '定积分为带符号面积；反向上下限改变符号。区间须包含在实数连续定义域中，跨奇点的反常积分不在此实验范围内。矩形和及图形为数值近似。';
    }
  }

  async function compute() {
    window.MathLabEditors?.sync();
    window.MathLabExtra.invalidate();
    clearTimeout(timer);
    controller?.abort();
    const version = ++requestVersion;
    controller = new AbortController();
    $('labStatus').textContent = '正在计算…';
    $('labCompute').disabled = true;
    $('labPlot').classList.add('lab-updating');
    window.MathLabMotion?.state('loading');
    lastMatrix = null;
    try { validateInputs(); } catch (e) {
      window.MathLabMotion?.state('error');
      $('labStatus').textContent = e.message + previousNotice();
      $('labPlot').classList.remove('lab-updating');
      $('labCompute').disabled = false;
      controller = null;
      return;
    }

    const payload = window.MathLabExplore.has(mode)
      ? window.MathLabExplore.payload(mode)
      : ['series', 'surface'].includes(mode)
        ? window.MathLabExtra.payload(mode)
        : mode === 'linear'
          ? { matrix: $('labMatrixInput').value.trim().split(/\n|;/).filter(Boolean).map((r) => r.trim().split(/[\s,，]+/)) }
          : { expression: $('labExpression').value, mode, graph_on_invalid_observation: true, x: number('labX'), h: number('labH'), a: number('labA'), b: number('labB'), n: number('labN') };
    lastPayload = payload;

    try {
      const endpoint = window.MathLabExplore.has(mode)
        ? 'explore'
        : mode === 'linear'
          ? 'matrix'
          : ['series', 'surface'].includes(mode)
            ? mode
            : 'calculus';
      const response = await fetch(`${API}/math-lab/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      const data = await response.json();
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : Array.isArray(data.detail) ? data.detail.map((e) => `${e.loc?.at(-1) || '参数'}：${e.msg}`).join('；') : '请检查输入参数');
      if (version !== requestVersion) return;

      if (window.MathLabExplore.has(mode)) {
        lastGeo = { kind: 'explore', mode, data };
        window.MathLabExplore.render(mode, data);
        typeset();
        emitRender();
      } else if (mode === 'linear') {
        lastMatrix = data;
        matrixMorphT = 1;
        ['labV1', 'labV2'].forEach((id) => { $(id).parentElement.hidden = data.size !== 2; });
        matrixPlot(data, 1);
        matrixResults(data);
        $('labCondition').textContent = '有理数输入采用精确符号计算；特征值近似和图形坐标使用浮点数。对角化结论分别在实数域和复数域判断；正定/半正定判据仅用于实对称矩阵。';
      } else if (['series', 'surface'].includes(mode)) {
        lastGeo = { kind: mode, mode, data };
        window.MathLabExtra.render(mode, data);
        typeset();
        emitRender();
      } else {
        lastCalculus = data;
        plot(data);
        $('labFormula').innerHTML = formula('函数', data.function)
          + formula('导函数', data.derivative)
          + (data.primitive ? formula('一个原函数（加任意常数 C）', data.primitive) : '<p>未求出显式原函数，可继续查看定积分结果。</p>')
          + formula('实数连续定义域', data.domain);
        typeset();
        renderCalculusResult(data, payload);
      }

      $('labPlot').dataset.stale = 'false';
      $('labStatus').textContent = '已更新 · ' + data.engine;
      window.MathLabMotion?.state(data.warning ? 'warning' : 'success');
    } catch (e) {
      if (e.name === 'AbortError' || version !== requestVersion) return;
      window.MathLabMotion?.state('error');
      $('labStatus').textContent = e.message + previousNotice();
    } finally {
      if (version === requestVersion) {
        $('labCompute').disabled = false;
        $('labPlot').classList.remove('lab-updating');
        controller = null;
      }
    }
  }

  function previousNotice() {
    return $('labPlot').children.length ? ' · 图中保留上次有效结果，尚未对应当前输入。' : ' · 请修改后重试。';
  }

  function validateInputs() {
    window.MathLabEditors?.validate(mode);
    if (window.MathLabExplore.has(mode)) { window.MathLabExplore.payload(mode); return; }
    const ids = { series: ['labSeriesParameter', 'labSeriesN'], surface: ['labSurfaceRadius', 'labSurfaceX', 'labSurfaceY', 'labSurfaceA', 'labSurfaceB'], derivative: ['labX', 'labH'], integral: ['labA', 'labB', 'labN'], linear: [] }[mode];
    for (const id of ids) {
      const el = $(id);
      if (el.disabled) continue;
      const v = el.value.trim();
      const name = el.closest('label')?.childNodes[0]?.textContent.trim() || id;
      if (!v || !Number.isFinite(Number(v))) throw Error(`${name}：请输入完整的数值`);
      if ((el.min !== '' && Number(v) < Number(el.min)) || (el.max !== '' && Number(v) > Number(el.max))) {
        throw Error(`${name}：范围为 ${el.min} 至 ${el.max}`);
      }
    }
    if (mode === 'series' && ['p', 'alternating'].includes($('labSeriesKind').value) && number('labSeriesParameter') <= 0) {
      throw Error('指数 p 必须大于 0');
    }
  }

  function syncSliderOutputs() {
    for (const id of ['labX', 'labA', 'labB', 'labN', 'labV1', 'labV2']) {
      const el = $(id);
      if (!el) continue;
      const out = document.querySelector(`[data-lab-value="${id}"]`);
      if (out) out.textContent = el.value;
      window.MathLabMotion?.range(el);
    }
  }

  function dirty() {
    window.MathLabMotion?.state('waiting');
    window.MathLabExtra.invalidate();
    controller?.abort();
    ++requestVersion;
    clearTimeout(timer);
    $('labCompute').disabled = false;
    $('labPlot').dataset.stale = 'true';
    $('labStatus').textContent = '参数已改变，等待更新…' + previousNotice();
    syncSliderOutputs();
    timer = setTimeout(compute, 180);
  }

  function choose(next) {
    $('labPlot').innerHTML = '';
    $('labPlot').setAttribute('viewBox', '0 0 640 440');
    $('labResult').textContent = '';
    $('labFormula').innerHTML = '';
    $('labMatrixResults').innerHTML = '';
    mode = next;
    lastGeo = null;
    const parent = window.MathLabExplore.parents[mode] || mode;
    const algebra = ['linear', 'system', 'quadratic', 'decomposition'].includes(parent);
    sectionSelection[parent] = mode;
    if (algebra) lastAlgebra = mode; else lastAnalysis = mode;
    $('labAnalysisTabs').hidden = algebra;
    $('labAlgebraTabs').hidden = !algebra;
    $('labAnalysisSubject').setAttribute('aria-pressed', String(!algebra));
    $('labAlgebraSubject').setAttribute('aria-pressed', String(algebra));
    lastMatrix = null;
    lastCalculus = null;
    $('labFunctionControl').hidden = !['derivative', 'integral'].includes(mode);
    $('labSurfaceCamera').hidden = !['surface', 'gradient', 'quadratic'].includes(mode);
    window.MathLabExtra.setMode(mode);
    $('labFormula').hidden = mode === 'linear';
    $('labMatrixResults').hidden = mode !== 'linear';
    ['derivative', 'integral', 'linear', 'series', 'surface'].forEach((k) => { $(`lab-${k}`).hidden = k !== mode; });
    document.querySelectorAll('[data-lab-mode]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.labMode === parent)));
    window.MathLabExplore.configure(mode);
    window.MathLabMotion?.switch();
    document.dispatchEvent(new CustomEvent('mathlabmodechange', { detail: { mode, algebra } }));
    compute();
  }

  function sampleAt(samples, xTarget) {
    if (!samples?.length) return null;
    let lo = 0;
    let hi = samples.length - 1;
    if (xTarget < samples[0][0] || xTarget > samples[hi][0]) return null;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (samples[mid][0] <= xTarget) lo = mid; else hi = mid;
    }
    const [x1, y1] = samples[lo];
    const [x2, y2] = samples[hi];
    if (y1 == null || y2 == null) return null;
    const t = x2 === x1 ? 0 : (xTarget - x1) / (x2 - x1);
    return y1 + (y2 - y1) * t;
  }

  // Instant 60fps preview during direct drag or animation, synced with SymPy on release
  function previewDerivative(xVal, hVal) {
    if (mode !== 'derivative' || !lastCalculus || lastCalculus.warning) return;
    const y0 = sampleAt(lastCalculus.samples, xVal);
    const y1 = sampleAt(lastCalculus.samples, xVal + hVal);
    if (y0 == null || y1 == null) return;
    const secant = (y1 - y0) / hVal;
    const eps = Math.max(0.015, (lastCalculus.x_max - lastCalculus.x_min) / 360);
    const ym = sampleAt(lastCalculus.samples, xVal - eps);
    const yp = sampleAt(lastCalculus.samples, xVal + eps);
    const tangent = ym != null && yp != null ? (yp - ym) / (2 * eps) : lastCalculus.tangent;
    const previewData = { ...lastCalculus, y: y0, end: y1, secant, tangent };
    plot(previewData);
    renderCalculusResult(previewData, { x: Number(xVal.toFixed(2)), h: Number(hVal.toPrecision(3)) });
  }

  function previewIntegralN(nVal) {
    if (mode !== 'integral' || !lastCalculus || lastCalculus.warning) return;
    const a = number('labA');
    const b = number('labB');
    const n = Math.max(1, Math.min(200, Math.round(nVal)));
    const dx = (b - a) / n;
    const rectangles = [];
    let sum = 0;
    for (let i = 0; i < n; i++) {
      const pos = a + i * dx;
      const y = sampleAt(lastCalculus.samples, pos + dx / 2);
      if (y == null) return;
      sum += y * dx;
      rectangles.push({ x: pos, dx, y });
    }
    const previewData = { ...lastCalculus, sum, rectangles };
    plot(previewData);
    renderCalculusResult(previewData, { a, b, n });
  }

  document.querySelectorAll('[data-lab-mode]').forEach((b) => { b.onclick = () => choose(sectionSelection[b.dataset.labMode] || b.dataset.labMode); });
  $('labAnalysisSubject').onclick = () => choose(lastAnalysis);
  $('labAlgebraSubject').onclick = () => choose(lastAlgebra);
  $('labExperiment').onchange = () => choose($('labExperiment').value);
  $('labFunction').onchange = () => {
    const e = examples.find((item) => item[0] === $('labFunction').value);
    if (e) {
      $('labExpression').value = e[2];
      $('labX').value = e[3];
      $('labA').value = e[4];
      $('labB').value = e[5];
      syncSliderOutputs();
      dirty();
    } else {
      $('labExpression').focus();
    }
  };
  $('labMatrixPreset').onchange = () => {
    $('labMatrixInput').value = presets[$('labMatrixPreset').value];
    compute();
  };
  document.querySelectorAll('#math-lab input,#math-lab textarea,#labH').forEach((input) => input.addEventListener('input', () => {
    if (['labSurfaceYaw', 'labSurfaceTilt'].includes(input.id)) return;
    if (input.id === 'labSurfaceExpression') $('labSurfacePreset').value = 'custom';
    if (input.id === 'labExpression') $('labFunction').value = 'custom';
    if (['labV1', 'labV2'].includes(input.id) && lastMatrix && mode === 'linear') {
      syncSliderOutputs();
      matrixPlot(lastMatrix, matrixMorphT);
      return;
    }
    dirty();
  }));
  ['labX', 'labA', 'labB', 'labV1', 'labV2'].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.dataset.baseStep = el.step || '0.1';
    el.addEventListener('pointerdown', () => {
      if (el.dataset.baseStep) el.step = el.dataset.baseStep;
    });
  });
  window.MathLabExtra.onChange(dirty);
  $('labCompute').onclick = compute;
  $('labReset').onclick = () => {
    document.querySelectorAll('#math-lab input').forEach((i) => {
      if (['labX', 'labA', 'labB'].includes(i.id)) { i.min = '-6'; i.max = '6'; }
      if (['labV1', 'labV2'].includes(i.id)) { i.min = '-3'; i.max = '3'; }
      if (i.dataset.baseStep) i.step = i.dataset.baseStep;
      i.value = i.defaultValue;
    });
    $('labFunction').value = 'square';
    $('labMatrixPreset').value = 'symmetric';
    $('labMatrixInput').value = presets.symmetric;
    $('labH').value = '0.1';
    window.MathLabExtra.reset(mode);
    window.MathLabExplore.reset();
    window.MathLabEditors?.sync(true);
    window.MathLabMotion?.reset();
    syncSliderOutputs();
    compute();
  };
  $('labToStudy').onclick = () => {
    MathWorkspace.setMode('explain');
    MathWorkspace.showView('ask');
    $('question').value = `请解释这个数学实验，并说明适用条件：\n${window.MathLabExplore.has(mode) ? window.MathLabExplore.description(mode) : ['series', 'surface'].includes(mode) ? window.MathLabExtra.description(mode) : mode === 'linear' ? '矩阵 A：' + $('labMatrixInput').value : 'f(x) = ' + $('labExpression').value}\n${$('labResult').textContent}\n${$('labCondition').textContent}`;
    $('question').focus();
  };

  window.MathLabAPI = {
    getMode: () => mode,
    isAlgebra: () => ['linear', 'system', 'quadratic', 'decomposition'].includes(window.MathLabExplore.parents[mode] || mode),
    choose,
    compute,
    dirty,
    presets,
    syncSliderOutputs,
    getLastMatrix: () => lastMatrix,
    getLastCalculus: () => lastCalculus,
    getLastPayload: () => lastPayload,
    getPlotGeo: () => lastGeo,
    renderMatrixMorph(t) { if (lastMatrix && mode === 'linear') matrixPlot(lastMatrix, t); },
    getMatrixMorphT: () => matrixMorphT,
    setVector(v1, v2) {
      const c1 = Math.max(-3, Math.min(3, Math.round(v1 * 20) / 20));
      const c2 = Math.max(-3, Math.min(3, Math.round(v2 * 20) / 20));
      $('labV1').step = '0.05';
      $('labV2').step = '0.05';
      $('labV1').value = String(c1);
      $('labV2').value = String(c2);
      syncSliderOutputs();
      if (lastMatrix && mode === 'linear') matrixPlot(lastMatrix, matrixMorphT);
    },
    previewDerivative,
    previewIntegralN,
    setSliderExact(id, val, hardMin = -20, hardMax = 20) {
      const el = $(id);
      if (!el || !Number.isFinite(val)) return false;
      const clamped = Math.max(hardMin, Math.min(hardMax, val));
      if (clamped < Number(el.min)) el.min = String(Math.floor(clamped));
      if (clamped > Number(el.max)) el.max = String(Math.ceil(clamped));
      if (!el.dataset.baseStep) el.dataset.baseStep = el.step || '0.1';
      if (id !== 'labN') el.step = 'any';
      el.value = String(Number(clamped.toPrecision(5)));
      syncSliderOutputs();
      return true;
    },
  };

  // Calculate only after entering the lab; textbook reading does not spawn math workers.
  let entered = false;
  const enter = () => {
    if (location.hash === '#math-lab' && !entered) {
      entered = true;
      choose(mode);
    }
  };
  window.addEventListener('hashchange', enter);
  document.addEventListener('workspacechange', enter);
  enter();
})();
