/* Interactive Studio Layer: Glass Sheen, Math Symbol Dock, Live Preview, Resizers, Focus Timer, Socratic Actions, Shuffler, Command Palette */
(() => {
  const getEl = (id) => document.getElementById(id);
  const apiBase = () => window.MATH_AGENT_API || 'http://127.0.0.1:8000';
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  /* ------------------------------------------------------------------
     1. Theme Switcher (Glacier Liquid Glass <-> Abyssal Sapphire Glass)
     ------------------------------------------------------------------ */
  const THEME_KEY = 'math-agent-theme';
  const LOGO_LIGHT = './brand-logo.png?v=4';
  const LOGO_DARK = './brand-logo-dark.png?v=4';
  const FAVICON_LIGHT = './brand-logo-squircle.png?v=4';
  const FAVICON_DARK = './brand-logo-dark-squircle.png?v=4';
  const themeBtn = getEl('themeToggle');
  const themeMobileBtn = getEl('themeToggleMobile');
  const themeMeta = document.querySelector('meta[name="theme-color"]');

  function getBrandLogoSrc(theme = document.documentElement.dataset.theme) {
    return theme === 'dark' ? LOGO_DARK : LOGO_LIGHT;
  }

  function syncBrandLogos(theme = document.documentElement.dataset.theme) {
    const isDark = theme === 'dark';
    const src = isDark ? LOGO_DARK : LOGO_LIGHT;
    document.querySelectorAll('.brand-logo, .welcome-logo, .cmd-head-logo').forEach((img) => {
      if (img.getAttribute('src') !== src) img.setAttribute('src', src);
    });
    const fav = document.querySelector('link[rel="icon"]');
    const favHref = isDark ? FAVICON_DARK : FAVICON_LIGHT;
    if (fav && fav.getAttribute('href') !== favHref) fav.setAttribute('href', favHref);
  }

  function applyTheme(theme) {
    const next = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    localStorage.setItem(THEME_KEY, next);
    if (themeMeta) themeMeta.content = next === 'dark' ? '#071122' : '#E2EEF9';
    syncBrandLogos(next);
    if (themeBtn) {
      themeBtn.dataset.uiIcon = next === 'dark' ? 'sun' : 'moon';
      const label = themeBtn.querySelector('span');
      if (label) label.textContent = next === 'dark' ? '浅色冰川' : '深海蓝玻';
      themeBtn.setAttribute('aria-pressed', String(next === 'dark'));
      themeBtn.title = next === 'dark' ? '切换至浅色冰川玻璃主题' : '切换至深海蓝宝石玻璃主题';
    }
    if (themeMobileBtn) {
      themeMobileBtn.dataset.uiIcon = next === 'dark' ? 'sun' : 'moon';
      themeMobileBtn.setAttribute('aria-pressed', String(next === 'dark'));
      themeMobileBtn.title = next === 'dark' ? '切换至浅色冰川主题' : '切换至深海蓝主题';
    }
  }

  applyTheme(localStorage.getItem(THEME_KEY) || 'light');
  themeBtn?.addEventListener('click', () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  themeMobileBtn?.addEventListener('click', () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));

  /* ------------------------------------------------------------------
     2. Pointer-Reactive Ambient Light & Specular Card Sheen
     ------------------------------------------------------------------ */
  const ambient = document.querySelector('.glass-ambient');
  let pointerRaf = 0;
  let lastPointer = null;
  const interactiveSelector = '.prompt-gallery button, .concept, .note-card, .metric-card, .cw-card, .panel';

  document.querySelectorAll(interactiveSelector).forEach((el) => el.classList.add('glass-interactive'));

  if (!reducedMotion.matches) {
    window.addEventListener('pointermove', (event) => {
      lastPointer = event;
      if (pointerRaf) return;
      pointerRaf = requestAnimationFrame(() => {
        pointerRaf = 0;
        const ev = lastPointer;
        if (!ev) return;
        if (ambient) {
          ambient.style.setProperty('--mx', `${(ev.clientX / Math.max(window.innerWidth, 1)) * 100}%`);
          ambient.style.setProperty('--my', `${(ev.clientY / Math.max(window.innerHeight, 1)) * 100}%`);
        }
        const card = ev.target?.closest?.(interactiveSelector);
        if (card) {
          card.classList.add('glass-interactive');
          const r = card.getBoundingClientRect();
          card.style.setProperty('--gx', `${((ev.clientX - r.left) / Math.max(r.width, 1)) * 100}%`);
          card.style.setProperty('--gy', `${((ev.clientY - r.top) / Math.max(r.height, 1)) * 100}%`);
        }
      });
    }, { passive: true });
  }

  /* ------------------------------------------------------------------
     3. Collapsible Left Sidebar & Resizable Study Panes
     ------------------------------------------------------------------ */
  const SIDEBAR_KEY = 'math-agent-sidebar-collapsed';
  const toggleSidebarBtn = getEl('toggleSidebar');

  function setSidebarCollapsed(collapsed) {
    document.body.classList.toggle('sidebar-collapsed', collapsed);
    localStorage.setItem(SIDEBAR_KEY, collapsed ? '1' : '0');
    if (toggleSidebarBtn) {
      toggleSidebarBtn.setAttribute('aria-expanded', String(!collapsed));
      toggleSidebarBtn.setAttribute('aria-label', collapsed ? '展开侧栏' : '收起侧栏');
      toggleSidebarBtn.title = collapsed ? '展开侧栏 (⌘\\)' : '收起侧栏 (⌘\\)';
    }
  }

  if (localStorage.getItem(SIDEBAR_KEY) === '1' && window.innerWidth > 860) {
    setSidebarCollapsed(true);
  }
  toggleSidebarBtn?.addEventListener('click', () => {
    setSidebarCollapsed(!document.body.classList.contains('sidebar-collapsed'));
  });

  // Draggable Resizers for Conversation Rail & Study Inspector
  const askSection = getEl('ask');
  const convRail = askSection?.querySelector('.conversation-rail');
  const inspector = getEl('responseWorkspace');

  function restorePaneWidths() {
    const convW = Number(localStorage.getItem('math-agent-conv-w'));
    const inspW = Number(localStorage.getItem('math-agent-inspector-w'));
    if (convW >= 190 && convW <= 360) document.documentElement.style.setProperty('--conv-rail-w', `${convW}px`);
    if (inspW >= 290 && inspW <= 540) document.documentElement.style.setProperty('--inspector-w', `${inspW}px`);
  }
  restorePaneWidths();

  function attachResizer(parent, id, cssVar, min, max, defaultPx, storageKey, invertDelta = false) {
    if (!parent || getEl(id)) return;
    const handle = document.createElement('div');
    handle.id = id;
    handle.className = 'pane-resizer';
    handle.setAttribute('role', 'separator');
    handle.setAttribute('aria-orientation', 'vertical');
    handle.title = '拖动调整宽度 · 双击恢复默认';
    parent.appendChild(handle);

    let dragState = null;
    handle.addEventListener('pointerdown', (event) => {
      if (event.button !== 0 || window.innerWidth < 1120) return;
      const startW = parseFloat(getComputedStyle(document.documentElement).getPropertyValue(cssVar)) || defaultPx;
      dragState = { x: event.clientX, startW };
      handle.classList.add('is-dragging');
      handle.setPointerCapture?.(event.pointerId);
      event.preventDefault();
    });
    handle.addEventListener('pointermove', (event) => {
      if (!dragState) return;
      const delta = event.clientX - dragState.x;
      const next = Math.round(Math.max(min, Math.min(max, dragState.startW + (invertDelta ? -delta : delta))));
      document.documentElement.style.setProperty(cssVar, `${next}px`);
      localStorage.setItem(storageKey, String(next));
    });
    const endDrag = () => { dragState = null; handle.classList.remove('is-dragging'); };
    handle.addEventListener('pointerup', endDrag);
    handle.addEventListener('pointercancel', endDrag);
    handle.addEventListener('dblclick', () => {
      document.documentElement.style.setProperty(cssVar, `${defaultPx}px`);
      localStorage.removeItem(storageKey);
    });
  }

  attachResizer(convRail, 'convResizer', '--conv-rail-w', 190, 360, 248, 'math-agent-conv-w', false);
  attachResizer(inspector, 'inspectorResizer', '--inspector-w', 290, 540, 368, 'math-agent-inspector-w', true);

  /* ------------------------------------------------------------------
     4. Study Inspector Toggle & Tab Switcher (全部 | 推理依据 | 相关概念)
     ------------------------------------------------------------------ */
  const toggleInspectorBtn = getEl('toggleInspector');
  let inspectorTab = 'all';

  if (inspector && !inspector.querySelector('.inspector-tabs')) {
    const tabBar = document.createElement('div');
    tabBar.className = 'inspector-tabs';
    tabBar.setAttribute('role', 'group');
    tabBar.setAttribute('aria-label', '右侧检查面板筛选');
    tabBar.innerHTML = `
      <button type="button" data-inspector-tab="all" aria-pressed="true">全部</button>
      <button type="button" data-inspector-tab="answer" aria-pressed="false">推理依据</button>
      <button type="button" data-inspector-tab="concepts" aria-pressed="false">相关概念</button>
    `;
    inspector.prepend(tabBar);
    tabBar.querySelectorAll('[data-inspector-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        inspectorTab = btn.dataset.inspectorTab;
        tabBar.querySelectorAll('[data-inspector-tab]').forEach((b) => b.setAttribute('aria-pressed', String(b === btn)));
        const ansPanel = inspector.querySelector('.answer-panel');
        const conPanel = inspector.querySelector('.concepts-panel');
        if (ansPanel) ansPanel.classList.toggle('workspace-hidden', inspectorTab === 'concepts');
        if (conPanel) conPanel.classList.toggle('workspace-hidden', inspectorTab === 'answer');
      });
    });
  }

  function syncInspectorControls() {
    if (!toggleInspectorBtn) return;
    const ws = window.MathWorkspace;
    const showBtn = !ws || (ws.view === 'ask' && ws.mode !== 'check');
    toggleInspectorBtn.classList.toggle('workspace-hidden', !showBtn);
    const collapsed = document.body.classList.contains('inspector-collapsed');
    toggleInspectorBtn.setAttribute('aria-pressed', String(!collapsed));
  }

  function toggleInspector() {
    document.body.classList.toggle('inspector-collapsed');
    syncInspectorControls();
  }

  toggleInspectorBtn?.addEventListener('click', toggleInspector);

  /* ------------------------------------------------------------------
     5. Sliding Pills (#studyModeBar & #resourceHub) + Workspace Entrance
     ------------------------------------------------------------------ */
  function attachSlidingPill(container, itemSelector, thumbClass) {
    if (!container) return () => {};
    const thumb = document.createElement('span');
    thumb.className = thumbClass;
    thumb.setAttribute('aria-hidden', 'true');
    container.prepend(thumb);
    let raf = 0;
    const sync = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        if (!container.getClientRects().length) return;
        const active = container.querySelector(`${itemSelector}[aria-pressed="true"]`);
        if (!active) return;
        const r = active.getBoundingClientRect();
        const box = container.getBoundingClientRect();
        thumb.style.width = `${r.width}px`;
        thumb.style.height = `${r.height}px`;
        thumb.style.transform = `translate(${r.left - box.left - container.clientLeft}px, ${r.top - box.top - container.clientTop}px)`;
        thumb.classList.add('is-ready');
      });
    };
    new ResizeObserver(sync).observe(container);
    sync();
    return sync;
  }

  const syncModeThumb = attachSlidingPill(document.querySelector('#studyModeBar .study-mode-controls'), 'button', 'mode-thumb');
  const syncResourceThumb = attachSlidingPill(document.querySelector('#resourceHub .resource-tabs'), 'button', 'resource-thumb');

  document.addEventListener('workspacechange', (event) => {
    syncInspectorControls();
    syncModeThumb();
    syncResourceThumb();
    if (!reducedMotion.matches) {
      const viewKey = event?.detail?.view;
      const targets = document.querySelectorAll('.main-content > section:not(.workspace-hidden)');
      targets.forEach((sec) => {
        if (viewKey === 'ask' && sec.id === 'ask') return;
        sec.classList.remove('view-animating');
        void sec.offsetWidth;
        sec.classList.add('view-animating');
      });
    }
  });
  syncInspectorControls();

  /* ------------------------------------------------------------------
     6. Focus Study Timer Widget (#focusTimer) in Topbar
     ------------------------------------------------------------------ */
  const timerWrap = getEl('focusTimer');
  if (timerWrap) {
    const TOTAL_SECONDS = 25 * 60;
    let remaining = TOTAL_SECONDS;
    let timerId = 0;
    const circumference = 2 * Math.PI * 6;
    timerWrap.className = 'focus-timer-wrap';
    timerWrap.innerHTML = `
      <button type="button" class="focus-timer-btn" title="点击开始/暂停 25 分钟专注学习">
        <svg class="focus-timer-ring" viewBox="0 0 16 16" aria-hidden="true">
          <circle class="ring-track" cx="8" cy="8" r="6"></circle>
          <circle class="ring-progress" cx="8" cy="8" r="6" stroke-dasharray="${circumference.toFixed(2)}" stroke-dashoffset="0"></circle>
        </svg>
        <span class="focus-timer-readout">25:00</span>
      </button>
      <button type="button" class="focus-timer-reset" aria-label="重置专注计时器" title="重置为 25:00">↺</button>
    `;
    const toggleBtn = timerWrap.querySelector('.focus-timer-btn');
    const resetBtn = timerWrap.querySelector('.focus-timer-reset');
    const readout = timerWrap.querySelector('.focus-timer-readout');
    const ring = timerWrap.querySelector('.ring-progress');

    const renderTimer = () => {
      const mins = String(Math.floor(remaining / 60)).padStart(2, '0');
      const secs = String(remaining % 60).padStart(2, '0');
      readout.textContent = `${mins}:${secs}`;
      const progress = (TOTAL_SECONDS - remaining) / TOTAL_SECONDS;
      ring.style.strokeDashoffset = (progress * circumference).toFixed(2);
      timerWrap.classList.toggle('is-running', Boolean(timerId));
    };

    const stopTimer = () => {
      if (timerId) {
        clearInterval(timerId);
        timerId = 0;
      }
      renderTimer();
    };

    toggleBtn.addEventListener('click', () => {
      if (timerId) {
        stopTimer();
        return;
      }
      if (remaining <= 0) remaining = TOTAL_SECONDS;
      timerId = setInterval(() => {
        remaining -= 1;
        if (remaining <= 0) {
          remaining = 0;
          stopTimer();
          window.showMessage?.('25 分钟数学专注时段已完成，建议整理一条笔记或休息片刻。');
        } else {
          renderTimer();
        }
      }, 1000);
      renderTimer();
    });

    resetBtn.addEventListener('click', () => {
      remaining = TOTAL_SECONDS;
      stopTimer();
    });
    renderTimer();
  }

  /* ------------------------------------------------------------------
     7. Live Conversation Filter in Rail
     ------------------------------------------------------------------ */
  const railHead = document.querySelector('.conversation-rail-head');
  const convList = getEl('conversationList');
  let convFilterInput = getEl('conversationFilter');

  // If the server-backed #conversationSearch is already rendered in HTML, do not inject a duplicate input.
  if (railHead && !convFilterInput && !getEl('conversationSearch')) {
    const wrap = document.createElement('div');
    wrap.className = 'conversation-filter-wrap';
    wrap.innerHTML = '<input id="conversationFilter" type="search" placeholder="筛选对话…" aria-label="筛选历史对话" />';
    railHead.insertAdjacentElement('afterend', wrap);
    convFilterInput = getEl('conversationFilter');
  }

  function applyConversationFilter() {
    if (!convList || !convFilterInput) return;
    const q = convFilterInput.value.trim().toLowerCase();
    convList.querySelectorAll('.conversation-item').forEach((item) => {
      item.hidden = Boolean(q && !item.textContent.toLowerCase().includes(q));
    });
  }

  if (convFilterInput) {
    convFilterInput.addEventListener('input', applyConversationFilter);
    if (convList) {
      new MutationObserver(applyConversationFilter).observe(convList, { childList: true });
    }
  }

  /* ------------------------------------------------------------------
     8. Composer Math Symbol Dock + Live Formula Preview
     ------------------------------------------------------------------ */
  const askForm = getEl('askForm');
  const questionInput = getEl('question');
  const formActions = askForm?.querySelector('.form-actions');

  if (askForm && questionInput && formActions && !getEl('toggleMathDock')) {
    const symbolDock = document.createElement('div');
    symbolDock.id = 'mathSymbolDock';
    symbolDock.className = 'math-symbol-bar';
    symbolDock.hidden = true;
    const symbols = [
      ['∀', '\\forall '],
      ['∃', '\\exists '],
      ['ε-δ', '\\varepsilon > 0, \\delta > 0'],
      ['∈', '\\in '],
      ['⊆', '\\subseteq '],
      ['→', '\\to '],
      ['⇒', '\\Rightarrow '],
      ['lim', '\\lim_{n \\to \\infty} '],
      ['∑', '\\sum_{n=1}^{\\infty} '],
      ['∫', '\\int_{a}^{b}  \\,dx'],
      ['∂', '\\partial '],
      ['ℝ', '\\mathbb{R}'],
      ['‖·‖', '\\|  \\|'],
      ['$$', '$$  $$'],
    ];
    symbols.forEach(([label, snippet]) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.textContent = label;
      btn.title = `插入 ${snippet.trim()}`;
      btn.addEventListener('click', () => {
        const start = questionInput.selectionStart ?? questionInput.value.length;
        const end = questionInput.selectionEnd ?? start;
        const before = questionInput.value.slice(0, start);
        const after = questionInput.value.slice(end);
        questionInput.value = `${before}${snippet}${after}`;
        const innerGap = snippet.indexOf('  ');
        const caret = innerGap >= 0 ? start + innerGap + 1 : start + snippet.length;
        questionInput.focus();
        questionInput.setSelectionRange(caret, caret);
        questionInput.dispatchEvent(new Event('input', { bubbles: true }));
      });
      symbolDock.appendChild(btn);
    });

    const previewBox = document.createElement('div');
    previewBox.id = 'composerMathPreview';
    previewBox.className = 'composer-math-preview';
    previewBox.hidden = true;

    askForm.prepend(previewBox);
    askForm.prepend(symbolDock);

    const dockToggle = document.createElement('button');
    dockToggle.type = 'button';
    dockToggle.id = 'toggleMathDock';
    dockToggle.className = 'composer-pill-btn';
    dockToggle.dataset.uiIcon = 'sigma';
    dockToggle.setAttribute('aria-pressed', 'false');
    dockToggle.textContent = '符号';
    dockToggle.title = '展开/收起数学符号快速输入栏';

    const previewToggle = document.createElement('button');
    previewToggle.type = 'button';
    previewToggle.id = 'toggleFormulaPreview';
    previewToggle.className = 'composer-pill-btn';
    previewToggle.dataset.uiIcon = 'eye';
    previewToggle.setAttribute('aria-pressed', 'false');
    previewToggle.textContent = '预览';
    previewToggle.title = '实时渲染当前输入的 LaTeX 公式';

    const DEEP_THINKING_KEY = 'math-agent-deep-thinking';
    const deepThinkingBtn = document.createElement('button');
    deepThinkingBtn.type = 'button';
    deepThinkingBtn.id = 'deepThinkingToggle';
    deepThinkingBtn.className = 'composer-pill-btn';
    deepThinkingBtn.dataset.uiIcon = 'sparkles';
    const savedThink = localStorage.getItem(DEEP_THINKING_KEY) === '1';
    deepThinkingBtn.setAttribute('aria-pressed', String(savedThink));
    deepThinkingBtn.textContent = '深度思考';
    deepThinkingBtn.title = '开启后显示模型深度推理过程（耗时略长，适合难题与证明）';
    deepThinkingBtn.addEventListener('click', () => {
      const next = deepThinkingBtn.getAttribute('aria-pressed') !== 'true';
      deepThinkingBtn.setAttribute('aria-pressed', String(next));
      localStorage.setItem(DEEP_THINKING_KEY, next ? '1' : '0');
    });

    const syncDeepThinkingVisibility = () => {
      const isHint = window.MathWorkspace?.mode === 'hint';
      deepThinkingBtn.hidden = Boolean(isHint);
    };
    document.addEventListener('workspacechange', syncDeepThinkingVisibility);
    syncDeepThinkingVisibility();

    formActions.prepend(previewToggle);
    formActions.prepend(dockToggle);
    formActions.prepend(deepThinkingBtn);

    let previewTimer = 0;
    const renderPreview = () => {
      if (previewBox.hidden) return;
      const text = questionInput.value.trim();
      if (!text) {
        previewBox.innerHTML = '';
        return;
      }
      previewBox.innerHTML = typeof window.renderChatMarkdown === 'function' ? window.renderChatMarkdown(text) : esc(text);
      window.typesetMath?.(previewBox);
    };

    dockToggle.addEventListener('click', () => {
      const next = symbolDock.hidden;
      symbolDock.hidden = !next;
      dockToggle.setAttribute('aria-pressed', String(next));
      if (next) questionInput.focus();
    });

    previewToggle.addEventListener('click', () => {
      const next = previewBox.hidden;
      previewBox.hidden = !next;
      previewToggle.setAttribute('aria-pressed', String(next));
      if (next) renderPreview();
    });

    questionInput.addEventListener('input', () => {
      if (previewBox.hidden) return;
      clearTimeout(previewTimer);
      previewTimer = setTimeout(renderPreview, 200);
    });
  }

  /* ------------------------------------------------------------------
     9. Interactive Welcome Prompt Shuffler
     ------------------------------------------------------------------ */
  const promptSets = [
    [
      { tag: '01 · 拓扑', title: '连续映射如何保紧？', cta: '展开证明 →', prompt: '证明连续映射把紧集映为紧集。' },
      { tag: '02 · 分析', title: '一致收敛为何保连续？', cta: '梳理条件 →', prompt: '为什么一致收敛的连续函数列，其极限函数仍连续？' },
      { tag: '03 · 代数', title: '同特征值矩阵一定相似吗？', cta: '寻找反例 →', prompt: '特征值相同的两个矩阵一定相似吗？请给出证明或反例。' },
    ],
    [
      { tag: '01 · 实分析', title: '有理数稠密性与无理数构造', cta: '逐层推导 →', prompt: '证明任意两个不相等的实数之间都存在无穷多个有理数和无理数。' },
      { tag: '02 · 级数', title: '正项级数比值与根值判别法', cta: '辨析强弱 →', prompt: '比较正项级数中 Cauchy 根值判别法与 d’Alembert 比值判别法的强弱关系，并举例。' },
      { tag: '03 · 测度论', title: '叶戈罗夫定理为何需要有限测度？', cta: '构造反例 →', prompt: '在有限测度空间上，几乎处处收敛结合叶戈罗夫定理能推出近一致收敛；请给出无限测度下失效的反例。' },
    ],
    [
      { tag: '01 · 线代', title: '实对称矩阵的正交对角化', cta: '几何直观 →', prompt: '为什么实对称矩阵的不同特征值对应的特征向量必然正交？' },
      { tag: '02 · 微积分', title: '中值定理家族的等价脉络', cta: '梳理关系 →', prompt: '从 Rolle 定理出发，推导 Lagrange 中值定理与 Cauchy 中值定理，说明各自辅助函数的构造动机。' },
      { tag: '03 · 反例库', title: '可微但导函数不连续', cta: '构造实例 →', prompt: '构造一个处处可微但导函数在 x=0 处不连续的实函数，并验证其性质。' },
    ],
  ];
  let promptSetIdx = 0;

  function enhanceWelcomeHero() {
    const welcome = getEl('chatTimeline')?.querySelector('.chat-welcome');
    if (!welcome || welcome.querySelector('.welcome-shuffle-btn')) return;
    const gallery = welcome.querySelector('.prompt-gallery');
    const host = gallery?.parentElement;
    if (!gallery || !host) return;

    const bar = document.createElement('div');
    bar.className = 'welcome-gallery-bar';
    bar.innerHTML = '<span class="section-label">推荐切入点</span>';
    const shuffleBtn = document.createElement('button');
    shuffleBtn.type = 'button';
    shuffleBtn.className = 'welcome-shuffle-btn';
    shuffleBtn.dataset.uiIcon = 'shuffle';
    shuffleBtn.textContent = '换一组灵感';
    shuffleBtn.addEventListener('click', () => {
      promptSetIdx = (promptSetIdx + 1) % promptSets.length;
      const set = promptSets[promptSetIdx];
      gallery.innerHTML = set
        .map(
          (item) =>
            `<button type="button" class="glass-interactive" data-example-prompt="${esc(item.prompt)}"><small>${esc(item.tag)}</small><strong>${esc(item.title)}</strong><em>${esc(item.cta)}</em></button>`
        )
        .join('');
    });
    bar.appendChild(shuffleBtn);
    host.insertBefore(bar, gallery);
    gallery.querySelectorAll('button').forEach((b) => b.classList.add('glass-interactive'));
  }

  /* ------------------------------------------------------------------
     10. Assistant Socratic Action Bar, Scroll-to-Bottom & Clickable Concepts
     ------------------------------------------------------------------ */
  const timeline = getEl('chatTimeline');
  const chatStage = timeline?.closest('.chat-stage');

  if (timeline && chatStage && !getEl('scrollBottomBtn')) {
    const scrollBtn = document.createElement('button');
    scrollBtn.type = 'button';
    scrollBtn.id = 'scrollBottomBtn';
    scrollBtn.className = 'scroll-bottom-btn';
    scrollBtn.textContent = '回到底部 ↓';
    scrollBtn.hidden = true;
    scrollBtn.addEventListener('click', () => {
      timeline.scrollTo({ top: timeline.scrollHeight, behavior: 'smooth' });
    });
    const composer = chatStage.querySelector('.chat-composer');
    const syncScrollBtn = () => {
      const gap = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight;
      scrollBtn.hidden = gap <= 140;
      if (!scrollBtn.hidden && composer) {
        const stageRect = chatStage.getBoundingClientRect();
        const compRect = composer.getBoundingClientRect();
        const fromBottom = Math.max(150, Math.round(stageRect.bottom - compRect.top + 14));
        scrollBtn.style.bottom = `${fromBottom}px`;
      }
    };
    timeline.addEventListener('scroll', syncScrollBtn, { passive: true });
    new ResizeObserver(syncScrollBtn).observe(timeline);
    if (composer) {
      new ResizeObserver(syncScrollBtn).observe(composer);
      composer.addEventListener('click', () => requestAnimationFrame(syncScrollBtn));
      chatStage.insertBefore(scrollBtn, composer);
    } else {
      chatStage.appendChild(scrollBtn);
    }
  }

  function enhanceTimeline() {
    if (!timeline) return;
    enhanceWelcomeHero();
    timeline.querySelectorAll('.chat-message.assistant:not(.pending)').forEach((msg) => {
      if (msg.querySelector('.msg-actions')) return;
      const label = msg.querySelector('.chat-message-label');
      if (!label) return;
      const head = document.createElement('div');
      head.className = 'chat-message-head';

      const actions = document.createElement('div');
      actions.className = 'msg-actions';

      const copyBtn = document.createElement('button');
      copyBtn.type = 'button';
      copyBtn.className = 'msg-copy-btn';
      copyBtn.dataset.uiIcon = 'copy';
      copyBtn.textContent = '复制';
      copyBtn.title = '复制原始 Markdown / LaTeX';
      copyBtn.setAttribute('aria-label', '复制回答内容（Markdown / LaTeX）');
      copyBtn.addEventListener('click', async () => {
        const text = (msg.dataset.rawContent || msg.querySelector('.chat-bubble')?.textContent || '').trim();
        if (!text) return;
        try {
          await navigator.clipboard.writeText(text);
          copyBtn.classList.add('is-copied');
          copyBtn.textContent = '已复制';
          setTimeout(() => {
            copyBtn.classList.remove('is-copied');
            copyBtn.textContent = '复制';
          }, 1500);
        } catch (_) {
          window.showMessage?.('复制失败，请手动选中复制。');
        }
      });

      const regenBtn = document.createElement('button');
      regenBtn.type = 'button';
      regenBtn.className = 'msg-action-btn';
      regenBtn.dataset.uiIcon = 'refresh';
      regenBtn.textContent = '重新生成';
      regenBtn.addEventListener('click', () => {
        window.MathChat?.regenerateFromAssistant(msg);
      });

      const followBtn = document.createElement('button');
      followBtn.type = 'button';
      followBtn.className = 'msg-action-btn';
      followBtn.dataset.uiIcon = 'sparkles';
      followBtn.textContent = '追问细节';
      followBtn.addEventListener('click', () => {
        if (!questionInput) return;
        questionInput.value = '请进一步展开上一步推导：其中最关键的隐含条件和误差/边界情形是什么？';
        questionInput.dispatchEvent(new Event('input', { bubbles: true }));
        questionInput.focus();
      });

      const counterBtn = document.createElement('button');
      counterBtn.type = 'button';
      counterBtn.className = 'msg-action-btn';
      counterBtn.textContent = '找反例';
      counterBtn.addEventListener('click', () => {
        if (!questionInput) return;
        questionInput.value = '如果减弱上述结论中的一个前提条件，是否存在反例？请构造具体反例说明。';
        questionInput.dispatchEvent(new Event('input', { bubbles: true }));
        questionInput.focus();
      });

      const checkBtn = document.createElement('button');
      checkBtn.type = 'button';
      checkBtn.className = 'msg-action-btn';
      checkBtn.textContent = '查证明';
      checkBtn.addEventListener('click', () => {
        const draft = getEl('proofDraft');
        if (draft) {
          draft.value = (msg.dataset.rawContent || msg.querySelector('.chat-bubble')?.textContent || '').trim();
        }
        window.MathWorkspace?.setMode('check');
      });

      actions.append(copyBtn, regenBtn, followBtn, counterBtn, checkBtn);
      label.replaceWith(head);
      head.append(label, actions);
    });
  }

  if (timeline) {
    enhanceTimeline();
    new MutationObserver(enhanceTimeline).observe(timeline, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
  }

  const conceptsContainer = getEl('concepts');
  async function openRelatedConcept(el) {
    const name = el?.dataset?.conceptName || el?.querySelector('.concept-name')?.textContent?.trim();
    if (!name || !window.MathConceptWorkbench) return;
    try {
      const res = await fetch(`${apiBase()}/concepts/search?q=${encodeURIComponent(name)}&limit=5`);
      if (!res.ok) return;
      const data = await res.json();
      const items = data.items || [];
      const match = items.find((item) => item.name === name) || items[0];
      if (match) window.MathConceptWorkbench.open(match);
    } catch (_) {}
  }

  conceptsContainer?.addEventListener('click', (event) => {
    const card = event.target.closest('.concept');
    if (card) openRelatedConcept(card);
  });
  conceptsContainer?.addEventListener('keydown', (event) => {
    if (!['Enter', ' '].includes(event.key)) return;
    const card = event.target.closest('.concept');
    if (card) {
      event.preventDefault();
      openRelatedConcept(card);
    }
  });

  /* ------------------------------------------------------------------
     11. Global Command Palette (⌘K) & Keyboard Shortcuts Sheet (?)
     ------------------------------------------------------------------ */
  let palette = getEl('commandPalette');
  if (!palette) {
    palette = document.createElement('dialog');
    palette.id = 'commandPalette';
    palette.className = 'cmd-dialog';
    palette.setAttribute('aria-label', '快速跳转与搜索');
    palette.innerHTML = `
      <div class="cmd-head">
        <img class="cmd-head-logo" src="${getBrandLogoSrc()}" alt="" aria-hidden="true" />
        <span class="cmd-head-icon" data-ui-icon="search" aria-hidden="true"></span>
        <input id="cmdInput" type="search" placeholder="搜索知识点、笔记、习题、教材、实验情景或命令…" autocomplete="off" />
        <span class="cmd-esc">ESC</span>
      </div>
      <div id="cmdResults" class="cmd-results" role="listbox"></div>
      <div class="cmd-foot">
        <span>↑↓ 选择 · ↵ 打开</span>
        <span>⌘K 打开/关闭</span>
      </div>
    `;
    document.body.appendChild(palette);
  }

  const cmdInput = getEl('cmdInput');
  const cmdResults = getEl('cmdResults');
  let cmdItems = [];
  let cmdIndex = 0;
  let cmdSearchAbort = null;
  let cmdDebounce = 0;
  let lastPaletteExecuteAt = 0;
  const spotlightCache = { at: 0, notes: [], problems: [], docs: [] };
  let spotlightWarmPromise = null;

  async function warmSpotlightCache(force = false) {
    if (!force && Date.now() - spotlightCache.at < 15000) return;
    if (spotlightWarmPromise) return spotlightWarmPromise;
    spotlightWarmPromise = (async () => {
      const fetchJson = async (url) => {
        try {
          const r = await fetch(url);
          return r.ok ? await r.json() : null;
        } catch (_) {
          return null;
        }
      };
      const localNotes = window.MathNotes?.getItems?.();
      const [notesRes, problemsRes, docsRes] = await Promise.all([
        localNotes?.length ? Promise.resolve({ items: localNotes }) : fetchJson(`${apiBase()}/notes`),
        fetchJson(`${apiBase()}/problems/`),
        fetchJson(`${apiBase()}/knowledge/documents`),
      ]);
      if (notesRes?.items) spotlightCache.notes = notesRes.items;
      if (Array.isArray(problemsRes)) spotlightCache.problems = problemsRes;
      if (docsRes?.items) spotlightCache.docs = docsRes.items;
      spotlightCache.at = Date.now();
    })().finally(() => { spotlightWarmPromise = null; });
    return spotlightWarmPromise;
  }

  const workspaceEntries = [
    { group: '工作区', icon: 'grid', title: '今日学习仪表盘', sub: '概览', run: () => window.MathWorkspace?.showView('today') },
    { group: '工作区', icon: 'chat', title: '学习对话', sub: 'Alt+1', run: () => window.MathWorkspace?.showView('ask') },
    { group: '工作区', icon: 'book', title: '教材', sub: 'Alt+2', run: () => window.MathWorkspace?.showView('course-reader') },
    { group: '工作区', icon: 'graph', title: '知识图谱', sub: 'Alt+3', run: () => window.MathWorkspace?.showView('graph') },
    { group: '工作区', icon: 'flask', title: '数学实验', sub: 'Alt+4', run: () => window.MathWorkspace?.showView('math-lab') },
    { group: '工作区', icon: 'pen', title: '练习与习题本', sub: 'Alt+5', run: () => window.MathWorkspace?.showView('practice') },
    { group: '工作区', icon: 'file', title: '笔记', sub: 'Alt+6', run: () => window.MathWorkspace?.showView('study-notes') },
    { group: '工作区', icon: 'library', title: '教材资料库', sub: '资源', run: () => window.MathWorkspace?.showView('knowledge-library') },
    { group: '工作区', icon: 'settings', title: '系统管理与统计', sub: 'Alt+7', run: () => window.MathWorkspace?.showView('management') },
  ];

  function getQuickActions() {
    const isDark = document.documentElement.dataset.theme === 'dark';
    return [
      { group: '快捷操作', icon: 'plus', title: '新建数学对话', sub: '对话', run: () => { window.MathWorkspace?.showView('ask'); getEl('newConversation')?.click(); } },
      { group: '快捷操作', icon: 'file', title: '新建学习笔记', sub: '笔记', run: () => { window.MathWorkspace?.showView('study-notes'); window.MathNotes?.openDraft?.({ draft: true }); } },
      { group: '快捷操作', icon: 'sigma', title: '打开/收起数学符号键盘', sub: '公式', run: () => { window.MathWorkspace?.showView('ask'); getEl('toggleMathDock')?.click(); } },
      { group: '快捷操作', icon: 'book', title: '模式：讲解题目', sub: '学习', run: () => window.MathWorkspace?.setMode('explain') },
      { group: '快捷操作', icon: 'bulb', title: '模式：给我提示', sub: '学习', run: () => window.MathWorkspace?.setMode('hint') },
      { group: '快捷操作', icon: 'check', title: '模式：检查证明草稿', sub: '证明', run: () => window.MathWorkspace?.setMode('check') },
      { group: '快捷操作', icon: isDark ? 'sun' : 'moon', title: isDark ? '切换为浅色冰川主题' : '切换为深海蓝玻主题', sub: '外观', run: () => applyTheme(isDark ? 'light' : 'dark') },
      { group: '快捷操作', icon: 'download', title: '导出到 Obsidian 仓库', sub: '导出', run: () => document.querySelector('[data-open-vault]')?.click() },
    ];
  }

  function getConversationEntries() {
    return [...document.querySelectorAll('#conversationList .conversation-item')].slice(0, 15).map((btn) => ({
      group: '最近对话',
      icon: 'chat',
      title: btn.querySelector('strong')?.textContent?.trim() || '历史对话',
      sub: btn.querySelector('small')?.textContent?.trim() || '',
      run: () => {
        window.MathWorkspace?.showView('ask');
        btn.click();
      },
    }));
  }

  function getSpotlightEntries(q) {
    const match = (...fields) => !q || fields.some((f) => String(f || '').toLowerCase().includes(q));
    const notesPool = window.MathNotes?.getItems?.()?.length ? window.MathNotes.getItems() : spotlightCache.notes;
    const noteEntries = notesPool
      .filter((n) => match(n.title, n.course, n.content))
      .slice(0, q ? 6 : 2)
      .map((n) => ({
        group: '学习笔记',
        icon: 'file',
        title: n.title,
        sub: `${n.course || '未分课程'}${n.favorite ? ' · ★' : ''}`,
        run: () => {
          window.MathWorkspace?.showView('study-notes');
          window.MathNotes?.select?.(n.id);
        },
      }));

    const problemEntries = spotlightCache.problems
      .filter((p) => match(p.title, p.content, p.difficulty))
      .slice(0, q ? 6 : 0)
      .map((p) => ({
        group: '习题本',
        icon: 'pen',
        title: p.title,
        sub: `${p.difficulty || '练习题'} · 打开作答`,
        run: () => {
          window.MathWorkspace?.showView('practice');
          const sel = getEl('practiceProblem');
          if (sel) {
            sel.value = String(p.id);
            sel.dispatchEvent(new Event('change'));
          }
          window.loadPracticeProblem?.();
        },
      }));

    const docEntries = spotlightCache.docs
      .filter((d) => match(d.title, d.course, d.chapter))
      .slice(0, q ? 5 : 0)
      .map((d) => ({
        group: '教材书库',
        icon: 'book',
        title: d.title,
        sub: `${d.course || '教材'} · ${d.page_count || d.chunk_count || ''} 页`,
        run: () => {
          window.MathWorkspace?.showView('course-reader');
          window.MathCourseReader?.openSource?.(Number(d.id), 1);
        },
      }));

    const scenarioEntries = (window.MathLabStudio?.scenarios || [])
      .filter((s) => match(s.title, s.tag, s.desc, s.subject))
      .slice(0, q ? 6 : 2)
      .map((s) => ({
        group: '数学实验情景',
        icon: 'flask',
        title: `${s.tag} · ${s.title}`,
        sub: `${s.subject} · ${s.desc}`,
        run: () => window.MathLabStudio?.runScenario?.(s.id),
      }));

    return { noteEntries, problemEntries, docEntries, scenarioEntries };
  }

  function renderPaletteResults(conceptMatches = []) {
    const q = cmdInput.value.trim().toLowerCase();
    const basePool = [...workspaceEntries, ...getQuickActions(), ...getConversationEntries()];
    const filtered = q
      ? basePool.filter((item) => item.title.toLowerCase().includes(q) || item.sub.toLowerCase().includes(q))
      : [...workspaceEntries.slice(0, 6), ...getQuickActions().slice(0, 4), ...getConversationEntries().slice(0, 3)];
    const { noteEntries, problemEntries, docEntries, scenarioEntries } = getSpotlightEntries(q);

    const combined = [
      ...conceptMatches.map((c) => ({
        group: '知识库概念',
        icon: 'graph',
        title: c.name,
        sub: `${c.field || '数学'} · 工作台`,
        run: () => window.MathConceptWorkbench?.open(c),
      })),
      ...noteEntries,
      ...problemEntries,
      ...docEntries,
      ...scenarioEntries,
      ...filtered,
    ];

    cmdItems = combined;
    cmdIndex = 0;

    if (!combined.length) {
      cmdResults.innerHTML = '<div class="cmd-empty">没有找到匹配的知识点、笔记、习题、教材或命令</div>';
      return;
    }

    let html = '';
    let lastGroup = '';
    combined.forEach((item, i) => {
      if (item.group !== lastGroup) {
        lastGroup = item.group;
        html += `<div class="cmd-group-label">${esc(item.group)}</div>`;
      }
      html += `<button type="button" class="cmd-item" role="option" data-cmd-idx="${i}" aria-selected="${i === 0}"><span class="cmd-item-main" data-ui-icon="${esc(item.icon)}"><span class="cmd-item-title">${esc(item.title)}</span></span><span class="cmd-item-sub">${esc(item.sub)}</span></button>`;
    });
    cmdResults.innerHTML = html;
    cmdResults.querySelectorAll('.cmd-item').forEach((btn) => {
      btn.addEventListener('click', () => executePaletteItem(Number(btn.dataset.cmdIdx)));
      btn.addEventListener('mouseenter', () => highlightPaletteIndex(Number(btn.dataset.cmdIdx), false));
    });
  }

  function highlightPaletteIndex(next, scroll = true) {
    if (!cmdItems.length) return;
    cmdIndex = (next + cmdItems.length) % cmdItems.length;
    const nodes = cmdResults.querySelectorAll('.cmd-item');
    nodes.forEach((node, i) => node.setAttribute('aria-selected', String(i === cmdIndex)));
    if (scroll) nodes[cmdIndex]?.scrollIntoView({ block: 'nearest' });
  }

  function executePaletteItem(index) {
    const item = cmdItems[index];
    if (!item) return;
    lastPaletteExecuteAt = performance.now();
    palette.close();
    getEl('openCommandPalette')?.blur();
    item.run();
  }

  function openPalette() {
    if (performance.now() - lastPaletteExecuteAt < 280) return;
    if (palette.open) {
      palette.close();
      return;
    }
    getEl('openCommandPalette')?.blur();
    cmdInput.value = '';
    renderPaletteResults([]);
    palette.showModal();
    cmdInput.focus();
    warmSpotlightCache().then(() => {
      if (palette.open) renderPaletteResults([]);
    });
  }

  getEl('openCommandPalette')?.addEventListener('click', openPalette);
  palette.addEventListener('click', (event) => { if (event.target === palette) palette.close(); });

  cmdInput.addEventListener('input', () => {
    clearTimeout(cmdDebounce);
    cmdSearchAbort?.abort();
    const q = cmdInput.value.trim();
    renderPaletteResults([]);
    if (!q) return;
    cmdDebounce = setTimeout(async () => {
      cmdSearchAbort = new AbortController();
      try {
        const res = await fetch(`${apiBase()}/concepts/search?q=${encodeURIComponent(q)}&limit=8`, { signal: cmdSearchAbort.signal });
        if (!res.ok) return;
        const data = await res.json();
        if (palette.open && cmdInput.value.trim() === q) renderPaletteResults(data.items || []);
      } catch (_) {}
    }, 180);
  });

  cmdInput.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown') { event.preventDefault(); highlightPaletteIndex(cmdIndex + 1); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); highlightPaletteIndex(cmdIndex - 1); }
    else if (event.key === 'Enter' && cmdItems.length) {
      event.preventDefault();
      event.stopPropagation();
      executePaletteItem(cmdIndex);
    }
  });

  // Shortcuts Help Sheet (#shortcutsDialog)
  let shortcutsDialog = getEl('shortcutsDialog');
  if (!shortcutsDialog) {
    shortcutsDialog = document.createElement('dialog');
    shortcutsDialog.id = 'shortcutsDialog';
    shortcutsDialog.className = 'shortcuts-dialog';
    shortcutsDialog.setAttribute('aria-label', '快捷键与交互技巧');
    shortcutsDialog.innerHTML = `
      <div class="cmd-head">
        <span class="cmd-head-icon" data-ui-icon="command" aria-hidden="true"></span>
        <strong style="flex:1;font-size:15px;">快捷键与交互指南</strong>
        <span class="cmd-esc">ESC</span>
      </div>
      <div class="shortcuts-body">
        <div class="shortcuts-grid">
          <button type="button" class="shortcut-row" data-sc="palette"><span>全局搜索与命令面板</span><kbd>⌘K</kbd></button>
          <button type="button" class="shortcut-row" data-sc="sidebar"><span>收起 / 展开左侧导航</span><kbd>⌘\\</kbd></button>
          <button type="button" class="shortcut-row" data-sc="inspector"><span>收起 / 展开右侧依据栏</span><kbd>⌘.</kbd></button>
          <button type="button" class="shortcut-row" data-sc="theme"><span>切换浅色冰川 / 深海蓝</span><kbd>外观</kbd></button>
          <button type="button" class="shortcut-row" data-sc="dock"><span>展开数学符号快捷栏</span><kbd>∑ 符号</kbd></button>
          <button type="button" class="shortcut-row" data-sc="submit"><span>发送问题 / 审查证明</span><kbd>⌘↵</kbd></button>
          <button type="button" class="shortcut-row" data-sc="v1"><span>学习工作台</span><kbd>Alt+1</kbd></button>
          <button type="button" class="shortcut-row" data-sc="v2"><span>教材</span><kbd>Alt+2</kbd></button>
          <button type="button" class="shortcut-row" data-sc="v3"><span>知识图谱</span><kbd>Alt+3</kbd></button>
          <button type="button" class="shortcut-row" data-sc="v4"><span>数学交互实验</span><kbd>Alt+4</kbd></button>
        </div>
        <p class="muted" style="margin:0;">提示：桌面端可拖动对话栏或右侧栏边缘调整分栏宽度（双击恢复默认）；点击右栏「相关知识点」可直接进入该概念的学习工作台。</p>
      </div>
    `;
    document.body.appendChild(shortcutsDialog);
    shortcutsDialog.addEventListener('click', (event) => {
      if (event.target === shortcutsDialog) shortcutsDialog.close();
      const row = event.target.closest('[data-sc]');
      if (!row) return;
      const action = row.dataset.sc;
      shortcutsDialog.close();
      if (action === 'palette') openPalette();
      else if (action === 'sidebar') setSidebarCollapsed(!document.body.classList.contains('sidebar-collapsed'));
      else if (action === 'inspector') toggleInspector();
      else if (action === 'theme') applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
      else if (action === 'dock') { window.MathWorkspace?.showView('ask'); getEl('toggleMathDock')?.click(); }
      else if (action === 'v1') window.MathWorkspace?.showView('ask');
      else if (action === 'v2') window.MathWorkspace?.showView('course-reader');
      else if (action === 'v3') window.MathWorkspace?.showView('graph');
      else if (action === 'v4') window.MathWorkspace?.showView('math-lab');
    });
  }

  function openShortcuts() {
    if (shortcutsDialog.open) shortcutsDialog.close();
    else shortcutsDialog.showModal();
  }
  getEl('openShortcuts')?.addEventListener('click', openShortcuts);

  /* ------------------------------------------------------------------
     12. Global Shortcuts & Auto-Growing Composers
     ------------------------------------------------------------------ */
  const viewByShortcut = ['ask', 'course-reader', 'graph', 'math-lab', 'practice', 'study-notes', 'management'];

  document.addEventListener('keydown', (event) => {
    const mod = event.metaKey || event.ctrlKey;
    if (mod && event.key.toLowerCase() === 'k') { event.preventDefault(); openPalette(); return; }
    if (mod && event.key === '\\') { event.preventDefault(); setSidebarCollapsed(!document.body.classList.contains('sidebar-collapsed')); return; }
    if (mod && event.key === '.') { event.preventDefault(); toggleInspector(); return; }
    if (!mod && !event.altKey && event.key === '?' && !event.target.closest('input, textarea, select, [contenteditable]')) {
      event.preventDefault();
      openShortcuts();
      return;
    }
    if (event.altKey && !mod && /^[1-7]$/.test(event.key)) {
      const targetView = viewByShortcut[Number(event.key) - 1];
      if (targetView) { event.preventDefault(); window.MathWorkspace?.showView(targetView); }
    }
  });

  ['question', 'proofDraft', 'crQuestion'].forEach((id) => {
    const ta = getEl(id);
    if (!ta) return;
    ta.addEventListener('keydown', (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
        event.preventDefault();
        ta.form?.requestSubmit();
      }
    });
    if (id !== 'proofDraft') {
      const resize = () => {
        ta.style.height = 'auto';
        ta.style.height = !ta.value.trim() ? '' : `${Math.min(ta.scrollHeight, 220)}px`;
      };
      ta.addEventListener('input', resize);
      ta.form?.addEventListener('submit', () => requestAnimationFrame(() => { ta.style.height = ''; }));
    }
  });

  /* ------------------------------------------------------------------
     13. Toast Auto-Dismiss & Click-to-Close (#message)
     ------------------------------------------------------------------ */
  const toast = getEl('message');
  let toastTimer = 0;

  function scheduleToastHide() {
    clearTimeout(toastTimer);
    if (!toast || toast.classList.contains('hidden')) return;
    const duration = /失败|错误|异常|超时/.test(toast.textContent || '') ? 8000 : 5200;
    toastTimer = setTimeout(() => toast.classList.add('hidden'), duration);
  }

  if (toast) {
    toast.title = '点击关闭提示';
    toast.addEventListener('click', () => { clearTimeout(toastTimer); toast.classList.add('hidden'); });
    toast.addEventListener('pointerenter', () => clearTimeout(toastTimer));
    toast.addEventListener('pointerleave', scheduleToastHide);
    new MutationObserver(scheduleToastHide).observe(toast, { attributes: true, attributeFilter: ['class'], childList: true, characterData: true });
  }

  /* ------------------------------------------------------------------
     13. Toast Auto-Dismiss & Liquid Glass Confirm / Prompt Dialogs
     ------------------------------------------------------------------ */
  let modalQueue = Promise.resolve();
  let glassModal = getEl('mathGlassModal');
  if (!glassModal) {
    glassModal = document.createElement('dialog');
    glassModal.id = 'mathGlassModal';
    glassModal.className = 'glass-modal';
    glassModal.setAttribute('aria-modal', 'true');
    glassModal.innerHTML = `
      <form class="glass-modal-form" method="dialog">
        <div class="glass-modal-head">
          <h3 id="glassModalTitle">确认操作</h3>
          <button type="button" class="glass-modal-close" data-modal-cancel aria-label="关闭弹窗">×</button>
        </div>
        <p id="glassModalMessage" class="glass-modal-msg"></p>
        <input id="glassModalInput" class="glass-modal-input" type="text" hidden />
        <div class="glass-modal-actions">
          <button type="button" class="glass-modal-btn is-cancel" data-modal-cancel>取消</button>
          <button type="submit" class="glass-modal-btn is-confirm" id="glassModalConfirm">确认</button>
        </div>
      </form>
    `;
    document.body.appendChild(glassModal);
  }

  function openGlassModal(options = {}) {
    const task = modalQueue.then(() => new Promise((resolve) => {
      const {
        mode = 'confirm',
        title = mode === 'prompt' ? '输入内容' : '确认操作',
        message = '',
        defaultValue = '',
        placeholder = '',
        maxLength = 120,
        confirmText = mode === 'prompt' ? '保存' : '确认',
        cancelText = '取消',
        danger = false,
      } = options;

      const titleEl = getEl('glassModalTitle');
      const msgEl = getEl('glassModalMessage');
      const inputEl = getEl('glassModalInput');
      const confirmBtn = getEl('glassModalConfirm');
      const cancelBtn = glassModal.querySelector('.glass-modal-btn.is-cancel');
      const form = glassModal.querySelector('form');

      titleEl.textContent = title;
      msgEl.textContent = message;
      msgEl.hidden = !message;
      confirmBtn.textContent = confirmText;
      confirmBtn.className = `glass-modal-btn ${danger ? 'is-danger' : 'is-confirm'}`;
      cancelBtn.textContent = cancelText;

      if (mode === 'prompt') {
        inputEl.hidden = false;
        inputEl.value = String(defaultValue ?? '');
        inputEl.placeholder = placeholder;
        inputEl.maxLength = maxLength;
      } else {
        inputEl.hidden = true;
        inputEl.value = '';
      }

      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        cleanup();
        if (glassModal.open) glassModal.close();
        resolve(value);
      };

      const onSubmit = (event) => {
        event.preventDefault();
        finish(mode === 'prompt' ? inputEl.value : true);
      };
      const onCancelClick = () => finish(mode === 'prompt' ? null : false);
      const onBackdrop = (event) => { if (event.target === glassModal) finish(mode === 'prompt' ? null : false); };
      const onDialogCancel = (event) => { event.preventDefault(); finish(mode === 'prompt' ? null : false); };

      const cancelButtons = [...glassModal.querySelectorAll('[data-modal-cancel]')];
      function cleanup() {
        form.removeEventListener('submit', onSubmit);
        cancelButtons.forEach((btn) => btn.removeEventListener('click', onCancelClick));
        glassModal.removeEventListener('click', onBackdrop);
        glassModal.removeEventListener('cancel', onDialogCancel);
      }

      form.addEventListener('submit', onSubmit);
      cancelButtons.forEach((btn) => btn.addEventListener('click', onCancelClick));
      glassModal.addEventListener('click', onBackdrop);
      glassModal.addEventListener('cancel', onDialogCancel);

      if (!glassModal.open) glassModal.showModal();
      requestAnimationFrame(() => {
        if (mode === 'prompt') {
          inputEl.focus();
          inputEl.select();
        } else if (danger) {
          cancelBtn.focus();
        } else {
          confirmBtn.focus();
        }
      });
    }));
    modalQueue = task.catch(() => {});
    return task;
  }

  window.MathDialog = {
    confirm(messageOrOpts, opts = {}) {
      const config = typeof messageOrOpts === 'string' ? { message: messageOrOpts, ...opts } : (messageOrOpts || {});
      return openGlassModal({ mode: 'confirm', ...config });
    },
    prompt(messageOrOpts, defaultValue = '', opts = {}) {
      const config = typeof messageOrOpts === 'string'
        ? { title: messageOrOpts, defaultValue, ...opts }
        : (messageOrOpts || {});
      return openGlassModal({ mode: 'prompt', ...config });
    },
  };

  /* ------------------------------------------------------------------
     14. Selection Quote-to-Follow-up Popover (Chat Bubbles)
     ------------------------------------------------------------------ */
  let quoteBar = getEl('quoteSelectionBar');
  if (!quoteBar) {
    quoteBar = document.createElement('div');
    quoteBar.id = 'quoteSelectionBar';
    quoteBar.className = 'quote-selection-bar';
    quoteBar.hidden = true;
    quoteBar.setAttribute('role', 'toolbar');
    quoteBar.setAttribute('aria-label', '选中内容快捷操作');
    quoteBar.innerHTML = '<button type="button" data-quote-ask>引用追问 ↗</button><button type="button" data-quote-copy>复制</button>';
    document.body.appendChild(quoteBar);
  }
  let activeQuoteText = '';
  const hideQuoteBar = () => { quoteBar.hidden = true; activeQuoteText = ''; };

  function updateQuoteBar() {
    const sel = window.getSelection?.();
    if (!sel || sel.isCollapsed || !sel.rangeCount) { hideQuoteBar(); return; }
    const text = sel.toString().replace(/\s+/g, ' ').trim();
    if (text.length < 3 || text.length > 600) { hideQuoteBar(); return; }
    const anchorEl = sel.anchorNode?.nodeType === 3 ? sel.anchorNode.parentElement : sel.anchorNode;
    const bubble = anchorEl?.closest?.('#chatTimeline .chat-message.assistant .chat-bubble');
    if (!bubble) { hideQuoteBar(); return; }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) { hideQuoteBar(); return; }
    activeQuoteText = text;
    quoteBar.hidden = false;
    const barW = quoteBar.offsetWidth || 156;
    const left = Math.max(10, Math.min(window.innerWidth - barW - 10, rect.left + rect.width / 2 - barW / 2));
    const top = Math.max(10, rect.top - 42);
    quoteBar.style.left = `${left}px`;
    quoteBar.style.top = `${top}px`;
  }

  document.addEventListener('mouseup', () => window.setTimeout(updateQuoteBar, 10));
  document.addEventListener('keyup', (event) => { if (event.shiftKey) updateQuoteBar(); else if (event.key === 'Escape') hideQuoteBar(); });
  document.addEventListener('pointerdown', (event) => { if (!quoteBar.contains(event.target)) hideQuoteBar(); });
  timeline?.addEventListener('scroll', hideQuoteBar, { passive: true });

  quoteBar.querySelector('[data-quote-ask]')?.addEventListener('click', () => {
    const snippet = activeQuoteText;
    hideQuoteBar();
    window.getSelection?.()?.removeAllRanges?.();
    if (!snippet || !questionInput) return;
    const clipped = snippet.length > 260 ? `${snippet.slice(0, 260)}…` : snippet;
    const existing = questionInput.value.trim();
    const quotePrompt = `关于这段推导：\n> ${clipped}\n\n请进一步解释这一步的依据，或说明隐含条件。`;
    questionInput.value = existing ? `${existing}\n\n${quotePrompt}` : quotePrompt;
    questionInput.dispatchEvent(new Event('input', { bubbles: true }));
    questionInput.focus();
    questionInput.setSelectionRange(questionInput.value.length, questionInput.value.length);
  });

  quoteBar.querySelector('[data-quote-copy]')?.addEventListener('click', async () => {
    const snippet = activeQuoteText;
    hideQuoteBar();
    if (!snippet) return;
    try {
      await navigator.clipboard.writeText(snippet);
      window.showMessage?.('已复制选中片段。');
    } catch (_) {}
  });

  /* ------------------------------------------------------------------
     15. Automatic Local Draft Persistence (Chat / Proof / Practice)
     ------------------------------------------------------------------ */
  const DRAFT_PREFIX = 'math-agent-draft:';
  const readDraft = (key) => { try { return localStorage.getItem(DRAFT_PREFIX + key) || ''; } catch (_) { return ''; } };
  const writeDraft = (key, val) => {
    try {
      const text = String(val || '');
      if (text.trim()) localStorage.setItem(DRAFT_PREFIX + key, text);
      else localStorage.removeItem(DRAFT_PREFIX + key);
    } catch (_) {}
  };
  const chatDraftKey = () => `chat:${localStorage.getItem('math-agent-conversation-id') || 'new'}`;
  const practiceDraftKey = () => `practice:${getEl('practiceProblem')?.value || 'default'}`;

  let chatDraftTimer = 0;
  function restoreChatDraft() {
    if (!questionInput || questionInput.value.trim()) return;
    const saved = readDraft(chatDraftKey());
    if (!saved) return;
    questionInput.value = saved;
    questionInput.dispatchEvent(new Event('input', { bubbles: true }));
    const status = getEl('chatContextStatus');
    if (status) status.textContent = '已自动恢复上次未发送草稿';
  }

  if (questionInput) {
    questionInput.addEventListener('input', () => {
      clearTimeout(chatDraftTimer);
      chatDraftTimer = window.setTimeout(() => writeDraft(chatDraftKey(), questionInput.value), 200);
    });
    restoreChatDraft();
  }

  const proofQ = getEl('proofQuestion');
  const proofD = getEl('proofDraft');
  if (proofQ && !proofQ.value) proofQ.value = readDraft('proof:question');
  if (proofD && !proofD.value) proofD.value = readDraft('proof:draft');
  proofQ?.addEventListener('input', () => writeDraft('proof:question', proofQ.value));
  proofD?.addEventListener('input', () => writeDraft('proof:draft', proofD.value));

  const practiceAnswer = getEl('practiceAnswer');
  const practiceProblem = getEl('practiceProblem');
  function restorePracticeDraft() {
    if (!practiceAnswer || practiceAnswer.value.trim()) return;
    const saved = readDraft(practiceDraftKey());
    if (saved) practiceAnswer.value = saved;
  }
  practiceAnswer?.addEventListener('input', () => writeDraft(practiceDraftKey(), practiceAnswer.value));
  practiceProblem?.addEventListener('change', () => window.setTimeout(restorePracticeDraft, 40));

  window.MathDrafts = {
    restoreChat: restoreChatDraft,
    clearChat: () => writeDraft(chatDraftKey(), ''),
    clearPractice: () => writeDraft(practiceDraftKey(), ''),
  };

  window.MathStudioUI = { applyTheme, syncBrandLogos, getBrandLogoSrc, syncModeThumb, syncResourceThumb, openPalette, openShortcuts };
})();
