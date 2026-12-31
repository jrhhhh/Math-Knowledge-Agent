/* Mini Lean Studio: live LSP Infoview, Mathlib 4.19 lemma search, step diff, and formalization wizards. */
(() => {
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const apiBase = () => window.MATH_AGENT_API || 'http://127.0.0.1:8000';

  async function apiReq(path, method = 'GET', body = null) {
    const res = await fetch(`${apiBase()}${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  function cursorPos(textarea) {
    const pos = Math.max(0, textarea.selectionStart ?? 0);
    const before = (textarea.value || '').slice(0, pos);
    const lines = before.split('\n');
    return { line: lines.length, column: lines[lines.length - 1].length };
  }

  function insertTextAtCursor(textarea, snippet) {
    if (!textarea || textarea.disabled) return;
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? start;
    textarea.value = textarea.value.slice(0, start) + snippet + textarea.value.slice(end);
    const next = start + snippet.length;
    textarea.focus();
    textarea.setSelectionRange(next, next);
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function renderGoalHtml(data) {
    if (!data || data.status === 'unavailable') {
      return `<p class="muted">${esc(data?.reason || 'Lean LSP 暂不可用')}</p>`;
    }
    const g = data.primary_goal;
    const badge = data.lsp_warm ? '<span class="lean-lsp-pill is-warm">LSP 暖进程</span>' : '<span class="lean-lsp-pill">LSP</span>';
    const diags = (data.diagnostics_on_line || []).map((d) => `<div class="lean-live-diag">${esc(d)}</div>`).join('');
    if (!g) {
      return `<div class="lean-live-head"><b>第 ${Number(data.line)} 行</b> ${badge} <small>${Number(data.duration_seconds || 0).toFixed(2)}s</small></div><p class="muted">当前位置无待证目标（Goals accomplished ✓）。</p>${diags}`;
    }
    const hyps = (g.hypotheses || []).map((h) => `<li><code>${esc(h.name)}</code> : ${esc(h.type)}</li>`).join('');
    const tactics = (data.suggested_tactics || []).map((t) => `<button type="button" class="lean-tactic-chip" data-insert-lean-tactic="${esc(t)}">${esc(t)}</button>`).join('');
    return `<div class="lean-live-head"><b>第 ${Number(data.line)} 行 Infoview</b> ${badge} <small>${Number(data.duration_seconds || 0).toFixed(2)}s</small></div>
      ${hyps ? `<ul class="lean-hyp-list">${hyps}</ul>` : '<p class="muted lean-hyp-empty">（无局部前提）</p>'}
      <div class="lean-target-line"><span class="lean-turnstile">⊢</span> <code>${esc(g.target)}</code></div>
      ${tactics ? `<div class="lean-tactic-row">点击插入策略：${tactics}</div>` : ''}${diags}`;
  }

  function renderHintHtml(data) {
    const tactics = (data.suggested_tactics || []).map((t) => `<button type="button" class="lean-tactic-chip" data-insert-lean-tactic="${esc(t)}">${esc(t)}</button>`).join('');
    const lemmas = (data.candidate_lemmas || []).map((l) => `<div class="lean-ml-item"><div class="lean-ml-top"><code>${esc(l.name)}</code><small>${esc(l.module)}</small></div>${l.signature ? `<pre>${esc(l.signature)}</pre>` : ''}<div class="lean-ml-btns"><button type="button" data-ins-lem="${esc(l.name)}">插入引理名</button></div></div>`).join('');
    const patch = data.code_patch
      ? `<div class="lean-hint-patch"><pre>${esc(data.code_patch)}</pre><button type="button" class="tb-primary-btn" data-apply-hint-patch="${esc(data.code_patch)}">填入此步最小补丁</button></div>`
      : '';
    return `<div class="lean-hint-box is-l${Number(data.level)}">
      <div class="lean-live-head"><b>${esc(data.level_label || `提示 L${data.level}`)}</b><span class="lean-lsp-pill">目标：<code>${esc((data.target || '').slice(0, 64))}</code></span></div>
      <p>${esc(data.direction_zh || '')}</p>
      <p class="lean-hint-q">💡 ${esc(data.socratic_question || '')}</p>
      ${tactics ? `<div class="lean-tactic-row">推荐策略（点击插入）：${tactics}</div>` : ''}
      ${lemmas ? `<div class="lean-ml-results">${lemmas}</div>` : ''}
      ${patch}
      <small class="muted">${esc(data.epistemic_note || '')}</small>
    </div>`;
  }

  function mountLiveInfoview({ host, textarea, getSignature, getImports, getQuestion, onHintUsed }) {
    if (!host || !textarea || host.dataset.mounted === '1') return;
    host.dataset.mounted = '1';
    host.className = 'lean-live-infoview';
    host.innerHTML = `<div class="lean-live-bar">
      <b>实时 Lean Infoview & 苏格拉底教练</b>
      <div class="lean-live-actions">
        <button type="button" data-lean-goal-btn>查看当前行 Goal</button>
        <button type="button" data-lean-hover-btn>悬停查引理</button>
        <button type="button" data-lean-hint="1" title="仅提示逻辑拆解方向，不透露策略">L1 思路</button>
        <button type="button" data-lean-hint="2" title="提示策略名与相关引理线索">L2 引理</button>
        <button type="button" data-lean-hint="3" title="给出当前步最小补丁（记入提示等级）">L3 补丁</button>
        <label class="lean-live-auto"><input type="checkbox" data-lean-auto-goal /> 光标跟随</label>
      </div>
    </div><div class="lean-live-out" data-lean-goal-out hidden></div>`;
    const out = host.querySelector('[data-lean-goal-out]');
    const runGoal = async () => {
      const stmt = (getSignature?.() || '').trim();
      if (!stmt) { out.hidden = false; out.innerHTML = '<p class="muted">请先选择模板或填写锁定定理签名。</p>'; return; }
      const { line, column } = cursorPos(textarea);
      out.hidden = false;
      out.innerHTML = '<p class="muted">查询 Lean LSP Goal State…</p>';
      try {
        const data = await apiReq('/ai/tools/lean-goal', 'POST', {
          formal_statement: stmt, proof: textarea.value || '', line, column, formal_imports: (getImports?.() || '').trim(),
        });
        out.innerHTML = renderGoalHtml(data);
        out.querySelectorAll('[data-insert-lean-tactic]').forEach((btn) => {
          btn.addEventListener('click', () => insertTextAtCursor(textarea, `${btn.dataset.insertLeanTactic}\n`));
        });
      } catch (err) {
        out.innerHTML = `<p class="lean-live-diag">${esc(err.message)}</p>`;
      }
    };
    const runHover = async () => {
      const stmt = (getSignature?.() || '').trim();
      if (!stmt) { out.hidden = false; out.innerHTML = '<p class="muted">请先选择模板或填写锁定定理签名。</p>'; return; }
      const { line, column } = cursorPos(textarea);
      out.hidden = false;
      out.innerHTML = '<p class="muted">查询引理文档…</p>';
      try {
        const data = await apiReq('/ai/tools/lean-hover', 'POST', {
          formal_statement: stmt, proof: textarea.value || '', line, column, formal_imports: (getImports?.() || '').trim(),
        });
        out.innerHTML = data.contents
          ? `<div class="lean-live-head"><b>Hover 类型与文档</b> <small>第 ${line} 行</small></div><pre class="lean-hover-pre">${esc(data.contents)}</pre>`
          : '<p class="muted">光标处未命中可查询的引理或策略文档。</p>';
      } catch (err) {
        out.innerHTML = `<p class="lean-live-diag">${esc(err.message)}</p>`;
      }
    };
    host.querySelector('[data-lean-goal-btn]').addEventListener('click', runGoal);
    host.querySelector('[data-lean-hover-btn]').addEventListener('click', runHover);
    host.querySelectorAll('[data-lean-hint]').forEach((btn) => btn.addEventListener('click', async () => {
      const stmt = (getSignature?.() || '').trim();
      if (!stmt) { out.hidden = false; out.innerHTML = '<p class="muted">请先选择模板或填写锁定定理签名。</p>'; return; }
      const lvl = Number(btn.dataset.leanHint || 1);
      const { line } = cursorPos(textarea);
      out.hidden = false;
      out.innerHTML = `<p class="muted">正在生成 L${lvl} 渐进式提示…</p>`;
      try {
        const data = await apiReq('/ai/tools/lean-hint', 'POST', {
          formal_statement: stmt,
          proof: textarea.value || '',
          level: lvl,
          line,
          formal_imports: (getImports?.() || '').trim(),
          question: (getQuestion?.() || '').trim(),
        });
        onHintUsed?.(lvl);
        out.innerHTML = renderHintHtml(data);
        out.querySelectorAll('[data-insert-lean-tactic]').forEach((b) => b.addEventListener('click', () => insertTextAtCursor(textarea, `${b.dataset.insertLeanTactic}\n`)));
        out.querySelectorAll('[data-ins-lem]').forEach((b) => b.addEventListener('click', () => insertTextAtCursor(textarea, b.dataset.insLem)));
        out.querySelectorAll('[data-apply-hint-patch]').forEach((b) => b.addEventListener('click', () => insertTextAtCursor(textarea, `${b.dataset.applyHintPatch}\n`)));
      } catch (err) {
        out.innerHTML = `<p class="lean-live-diag">${esc(err.message)}</p>`;
      }
    }));
    let timer = 0;
    const autoBox = host.querySelector('[data-lean-auto-goal]');
    const schedule = () => {
      if (!autoBox?.checked) return;
      clearTimeout(timer);
      timer = window.setTimeout(runGoal, 450);
    };
    textarea.addEventListener('click', schedule);
    textarea.addEventListener('keyup', schedule);
  }

  function mountMathlibSearch({ host, textarea, getImportsEl }) {
    if (!host || host.dataset.mounted === '1') return;
    host.dataset.mounted = '1';
    host.className = 'lean-mathlib-search';
    host.innerHTML = `<div class="lean-ml-bar">
      <input type="search" data-ml-q placeholder="检索本地 Mathlib 4.19 引理（支持中文：紧集、夹逼、凸函数…）" aria-label="检索 Mathlib 引理" />
      <button type="button" data-ml-btn>搜 Mathlib</button>
    </div><div class="lean-ml-results" data-ml-out hidden></div>`;
    const qEl = host.querySelector('[data-ml-q]');
    const out = host.querySelector('[data-ml-out]');
    const doSearch = async () => {
      const q = qEl.value.trim();
      if (!q) { out.hidden = true; return; }
      out.hidden = false;
      out.innerHTML = '<p class="muted">检索本地 Mathlib 索引中…</p>';
      try {
        const data = await apiReq(`/ai/tools/mathlib-search?q=${encodeURIComponent(q)}&limit=6`);
        const items = data.items || [];
        if (!items.length) { out.innerHTML = '<p class="muted">未命中匹配引理。</p>'; return; }
        out.innerHTML = items.map((it) => `<div class="lean-ml-item">
          <div class="lean-ml-top"><code>${esc(it.name)}</code><small>${esc(it.module)}</small></div>
          ${it.signature ? `<pre>${esc(it.signature)}</pre>` : ''}
          <div class="lean-ml-btns">
            <button type="button" data-add-imp="${esc(it.module)}">＋import</button>
            <button type="button" data-ins-lem="${esc(it.name)}">插入引理名</button>
          </div>
        </div>`).join('');
        out.querySelectorAll('[data-add-imp]').forEach((b) => b.addEventListener('click', () => {
          const impEl = getImportsEl?.();
          if (!impEl) return;
          const line = `import ${b.dataset.addImp}`;
          const cur = (impEl.value || '').trim();
          if (!cur.split('\n').map((s) => s.trim()).includes(line)) {
            impEl.value = cur ? `${cur}\n${line}` : line;
            b.textContent = '已加入 ✓';
          }
        }));
        out.querySelectorAll('[data-ins-lem]').forEach((b) => b.addEventListener('click', () => {
          if (textarea) insertTextAtCursor(textarea, b.dataset.insLem);
        }));
      } catch (err) {
        out.innerHTML = `<p class="lean-live-diag">${esc(err.message)}</p>`;
      }
    };
    host.querySelector('[data-ml-btn]').addEventListener('click', doSearch);
    qEl.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); doSearch(); } });
  }

  function computeLeanStepDiff(attempt, allItems) {
    if (!attempt?.parent_attempt_id || !attempt?.lean_review?.steps?.length) return '';
    const parent = (allItems || []).find((x) => Number(x.id) === Number(attempt.parent_attempt_id));
    if (!parent?.lean_review?.steps?.length) return '';
    const labels = { passed: '已闭合', isolated_passed: '隔离可闭合', failed: '失败', not_reached: '未到达' };
    const diffs = [];
    const curSteps = attempt.lean_review.steps;
    const prevSteps = parent.lean_review.steps;
    for (let i = 0; i < Math.max(curSteps.length, prevSteps.length); i += 1) {
      const a = prevSteps[i], b = curSteps[i];
      if (!a || !b || a.status === b.status) continue;
      const cls = b.status === 'passed' ? 'is-improved' : (b.status === 'failed' ? 'is-regressed' : '');
      diffs.push(`<span class="lean-diff-chip ${cls}">第 ${i + 1} 步：${labels[a.status] || a.status} → ${labels[b.status] || b.status}</span>`);
    }
    return diffs.length ? `<div class="lean-step-diff"><b>与作答 #${Number(parent.id)} 的步骤变化</b>${diffs.join('')}</div>` : '';
  }

  function ensureWizardDialog() {
    let dlg = document.getElementById('leanWizardDialog');
    if (!dlg) {
      dlg = document.createElement('dialog');
      dlg.id = 'leanWizardDialog';
      dlg.className = 'lean-wizard-dialog';
      dlg.innerHTML = `<div class="lean-wiz-head"><h3 data-wiz-title>Lean 4 向导</h3><button type="button" data-wiz-close aria-label="关闭">×</button></div><div class="lean-wiz-body" data-wiz-body></div>`;
      dlg.querySelector('[data-wiz-close]').addEventListener('click', () => dlg.close());
      document.body.appendChild(dlg);
    }
    return dlg;
  }

  async function openTemplateImportModal(onImported) {
    const dlg = ensureWizardDialog();
    dlg.querySelector('[data-wiz-title]').textContent = '从 Lean 4 内置模板导入证明题（35 个已验证）';
    const body = dlg.querySelector('[data-wiz-body]');
    body.innerHTML = '<p class="muted">加载模板中…</p>';
    dlg.showModal();
    try {
      const data = await apiReq('/ai/tools/lean-templates');
      const items = data.items || [];
      body.innerHTML = `<div class="lean-wiz-list">${items.map((t) => `<article class="lean-wiz-card">
        <div class="lean-wiz-top"><b>${t.requires_mathlib ? '<span class="lean-ml-tag">Mathlib 4</span>' : '<span class="lean-init-tag">Init</span>'} ${esc(t.title)}</b><small>${esc(t.category)} · ${esc(t.difficulty)}</small></div>
        <p>${esc(t.statement_zh)}</p>
        <div class="lean-wiz-foot"><code class="lean-wiz-name">${esc(t.theorem_name)}</code><button type="button" class="tb-primary-btn" data-imp-tpl="${esc(t.id)}">导入并锁定</button></div>
      </article>`).join('')}</div>`;
      body.querySelectorAll('[data-imp-tpl]').forEach((btn) => btn.addEventListener('click', async () => {
        btn.disabled = true;
        btn.textContent = '导入中…';
        try {
          const res = await apiReq('/problems/from-lean-template', 'POST', { template_id: btn.dataset.impTpl });
          btn.textContent = res.already_exists ? '题库已有 ✓' : '已导入 ✓';
          onImported?.(res);
          dlg.close();
        } catch (err) {
          btn.disabled = false;
          btn.textContent = err.message;
        }
      }));
    } catch (err) {
      body.innerHTML = `<p class="lean-live-diag">${esc(err.message)}</p>`;
    }
  }

  async function openBatchFormalizeModal(onLocked) {
    const dlg = ensureWizardDialog();
    dlg.querySelector('[data-wiz-title]').textContent = '题库批量 Lean 4 签名草案向导（需人工确认锁定）';
    const body = dlg.querySelector('[data-wiz-body]');
    const renderForm = () => {
      body.innerHTML = `<div class="lean-wiz-controls">
        <label class="practice-indep-toggle"><input type="checkbox" data-wiz-llm /> 未命中内置模板时调用 AI 起草</label>
        <button type="button" class="tb-primary-btn" data-wiz-scan>扫描未锁定题目（38 模板匹配）</button>
        <button type="button" data-wiz-lock-all hidden>一键锁定全部模板命中题</button>
      </div><div data-wiz-results class="lean-wiz-list"><p class="muted">先扫描题库中未锁定 Lean 签名的题目；不会自动锁定任何题目。</p></div>`;
      const scanBtn = body.querySelector('[data-wiz-scan]');
      const lockAllBtn = body.querySelector('[data-wiz-lock-all]');
      const out = body.querySelector('[data-wiz-results]');
      lockAllBtn.addEventListener('click', async () => {
        const matchedBtns = [...out.querySelectorAll('[data-matched="1"] [data-f-lock]:not(:disabled)')];
        if (!matchedBtns.length) return;
        lockAllBtn.disabled = true;
        lockAllBtn.textContent = `批量锁定中（0/${matchedBtns.length}）…`;
        let done = 0;
        for (const b of matchedBtns) {
          b.click();
          done += 1;
          lockAllBtn.textContent = `批量锁定中（${done}/${matchedBtns.length}）…`;
          await new Promise((r) => setTimeout(r, 120));
        }
        lockAllBtn.textContent = `已完成 ${done} 题锁定 ✓`;
      });
      scanBtn.addEventListener('click', async () => {
        scanBtn.disabled = true;
        scanBtn.textContent = '扫描中…';
        try {
          const useLlm = Boolean(body.querySelector('[data-wiz-llm]').checked);
          const data = await apiReq('/problems/formalize-candidates', 'POST', { limit: 20, use_llm: useLlm });
          const items = data.items || [];
          if (!items.length) { out.innerHTML = '<p class="muted">所有题目均已锁定 Lean 4 签名。</p>'; lockAllBtn.hidden = true; return; }
          const matchedCount = items.filter((x) => x.source === 'template_match').length;
          lockAllBtn.hidden = matchedCount === 0;
          if (matchedCount > 0) lockAllBtn.textContent = `一键锁定全部模板命中题（${matchedCount} 道）`;
          out.innerHTML = items.map((it) => `<article class="lean-wiz-card" data-pid="${Number(it.problem_id)}" data-matched="${it.source === 'template_match' ? '1' : '0'}">
            <div class="lean-wiz-top"><b>#${Number(it.problem_id)} ${esc(it.title)}</b><small>${it.source === 'template_match' ? '模板命中 ✓' : (it.source === 'ai_draft' ? 'AI 草案' : '未匹配')}</small></div>
            ${it.backtranslation_zh ? `<p class="lean-draft-note">中文回译：${esc(it.backtranslation_zh)}</p>` : ''}
            <textarea rows="2" data-f-stmt placeholder="theorem name ... := by">${esc(it.formal_statement || '')}</textarea>
            <textarea rows="2" data-f-imp placeholder="可选 import Mathlib.xxx">${esc(it.imports || '')}</textarea>
            <div class="lean-wiz-foot"><small class="muted">${esc(it.warning || '')}</small><button type="button" class="tb-primary-btn" data-f-lock>确认锁定此题</button></div>
          </article>`).join('');
          out.querySelectorAll('[data-f-lock]').forEach((btn) => btn.addEventListener('click', async () => {
            const card = btn.closest('[data-pid]');
            const pid = Number(card.dataset.pid);
            const stmt = card.querySelector('[data-f-stmt]').value.trim();
            const imp = card.querySelector('[data-f-imp]').value.trim();
            if (!stmt) return;
            btn.disabled = true;
            btn.textContent = '校验并锁定…';
            try {
              const saved = await apiReq(`/problems/${pid}/formal-statement`, 'PUT', { formal_statement: stmt, formal_imports: imp, locked: true });
              btn.textContent = saved.signature_checked ? '已校验锁定 ✓' : '已锁定 ✓';
              onLocked?.(saved);
            } catch (err) {
              btn.disabled = false;
              btn.textContent = `重试（${err.message.slice(0, 24)}）`;
            }
          }));
        } catch (err) {
          out.innerHTML = `<p class="lean-live-diag">${esc(err.message)}</p>`;
        } finally {
          scanBtn.disabled = false;
          scanBtn.textContent = '重新扫描';
        }
      });
    };
    renderForm();
    dlg.showModal();
  }

  async function draftAndCreateLeanProblem({ title, content, onCreated }) {
    const dlg = ensureWizardDialog();
    dlg.querySelector('[data-wiz-title]').textContent = '从教材内容起草 Lean 4 证明题';
    const body = dlg.querySelector('[data-wiz-body]');
    body.innerHTML = '<p class="muted">正在调用 AI 起草 Lean 4 签名与检索 Mathlib 4.19 导入…</p>';
    dlg.showModal();
    let draft = { formal_statement: '', imports: '', backtranslation_zh: '', signature_checked: false, warning: '' };
    try {
      draft = await apiReq('/ai/tools/lean-draft-signature', 'POST', { question: content || title || '' });
    } catch (err) {
      draft.warning = `自动起草失败，请手动填写签名：${err.message}`;
    }
    body.innerHTML = `<div class="lean-wiz-form">
      <label>题目标题<input type="text" data-c-title value="${esc((title || '教材提取定理').slice(0, 120))}" /></label>
      <label>题干陈述<textarea rows="3" data-c-content>${esc(content || '')}</textarea></label>
      <p class="lean-draft-note">${draft.signature_checked ? '签名语法预检通过 ✓' : '请核对并确认签名语法'} · 中文回译：${esc(draft.backtranslation_zh || '—')}<br/><small>${esc(draft.warning || '')}</small></p>
      <label>锁定 Lean 4 签名头<textarea rows="2" data-c-stmt placeholder="theorem my_thm ... := by">${esc(draft.formal_statement || '')}</textarea></label>
      <label>Mathlib 导入（自动推荐，可编辑）<textarea rows="2" data-c-imp>${esc(draft.imports || '')}</textarea></label>
      <div class="lean-wiz-foot"><button type="button" data-c-cancel>取消</button><button type="button" class="tb-primary-btn" data-c-submit>创建并锁定至习题本</button></div>
    </div>`;
    body.querySelector('[data-c-cancel]').addEventListener('click', () => dlg.close());
    body.querySelector('[data-c-submit]').addEventListener('click', async (ev) => {
      const btn = ev.currentTarget;
      const pTitle = body.querySelector('[data-c-title]').value.trim();
      const pContent = body.querySelector('[data-c-content]').value.trim();
      const stmt = body.querySelector('[data-c-stmt]').value.trim();
      const imp = body.querySelector('[data-c-imp]').value.trim();
      if (!pTitle || !pContent || !stmt) return;
      btn.disabled = true;
      btn.textContent = '创建并锁定中…';
      try {
        const created = await apiReq('/problems/', 'POST', { title: pTitle, content: pContent, difficulty: '应用' });
        await apiReq(`/problems/${created.id}/formal-statement`, 'PUT', { formal_statement: stmt, formal_imports: imp, locked: true });
        dlg.close();
        onCreated?.(created.id);
      } catch (err) {
        btn.disabled = false;
        btn.textContent = err.message;
      }
    });
  }

  async function loadLeanAnalytics(hostEl, summaryEl) {
    if (!hostEl) return;
    try {
      const data = await apiReq('/learning/lean-analytics');
      if (summaryEl) {
        summaryEl.textContent = `已锁定 ${data.problems_locked}/${data.problems_total} 题 · 内核通过 ${data.verified_direct_count} 次`;
      }
      const weak = data.top_weakness
        ? `<div class="lean-weak-banner"><b>高频卡壳环节：${esc(data.top_weakness.label_zh)}（${data.top_weakness.count} 次）</b><p>${esc(data.top_weakness.advice_zh)}</p></div>`
        : '<p class="muted">暂无 Lean 失败记录；完成几次 Lean 分步 Review 后会自动生成针对性薄弱点画像。</p>';
      const cats = (data.failure_breakdown || []).map((c) => `<span class="lean-diff-chip is-regressed">${esc(c.label_zh)} ×${c.count}</span>`).join('');
      const tacs = (data.tactic_usage || []).map((t) => `<span class="lean-tactic-chip">${esc(t.tactic)} ×${t.count}</span>`).join('');
      hostEl.innerHTML = `${weak}${cats ? `<div class="lean-tactic-row">错因分布：${cats}</div>` : ''}${tacs ? `<div class="lean-tactic-row">已掌握策略：${tacs}</div>` : ''}`;
    } catch (_) {
      if (summaryEl) summaryEl.textContent = '暂不可用';
    }
  }

  window.LeanStudio = {
    mountLiveInfoview,
    mountMathlibSearch,
    computeLeanStepDiff,
    openTemplateImportModal,
    openBatchFormalizeModal,
    draftAndCreateLeanProblem,
    loadLeanAnalytics,
  };
})();
