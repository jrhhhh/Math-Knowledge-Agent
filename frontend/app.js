const API = window.MATH_AGENT_API || 'http://127.0.0.1:8000';
const $ = (id) => document.getElementById(id);
let adminKey = sessionStorage.getItem('math-agent-admin-key') || '';
let adminToken = sessionStorage.getItem('math-agent-admin-token') || '';
const nativeFetch = window.fetch.bind(window);
window.fetch = (input, init = {}) => { const method = String(init.method || 'GET').toUpperCase(); if ((adminKey || adminToken) && ['POST', 'PUT', 'DELETE', 'PATCH'].includes(method)) { const headers = new Headers(init.headers || {}); if (adminToken) headers.set('Authorization', `Bearer ${adminToken}`); else headers.set('X-Admin-Key', adminKey); init = { ...init, headers }; } return nativeFetch(input, init); };
let activeCandidateId = null;
let askController = null;
let lastAiErrorCode = null;
let lastAskResult = null;
let lastAskRequestId = null;
let lastSecurityAlertSignature = '';
let activeGraphContext = { nodes: [], edges: [] };
let activeGraphEvidence = [];
const trackedFetch = window.fetch;
window.fetch = (input, init = {}) => {
  const url = typeof input === 'string' ? input : input?.url || '';
  const match = url.match(/\/ai\/ask-stream\?request_id=([^&]+)/);
  if (match) lastAskRequestId = decodeURIComponent(match[1]);
  return trackedFetch(input, init);
};
const typeColor = { concept: '#38BDF8', theorem: '#F59E0B', property: '#A78BFA', method: '#34D399' };

function showMessage(text) { const hints = { timeout: '模型响应超时，请稍后重新提交。', rate_limit: '请求较频繁，请等待片刻后重试。', network: '请检查网络或后端服务是否在线。', server_error: '模型服务暂时异常，后台会继续重试。', invalid_response: '模型返回格式异常，请重新生成。' }; const inferred = text.includes('超时') ? 'timeout' : text.includes('频繁') || text.includes('限流') ? 'rate_limit' : text.includes('连接') || text.includes('网络') ? 'network' : text.includes('格式') ? 'invalid_response' : /失败|错误|异常/.test(text) ? lastAiErrorCode : ''; const hint = Object.prototype.hasOwnProperty.call(hints, inferred) ? ` ${hints[inferred]}` : ''; $('message').textContent = `${text}${hint}`; $('message').classList.remove('hidden'); }
function clearMessage() { $('message').classList.add('hidden'); }
let mathTypesetQueue = Promise.resolve();
function annotateCopyableMath(element) {
  try {
    const items = window.MathJax?.startup?.document?.getMathItemsWithin?.(element);
    if (!items) return;
    for (const item of items) {
      const root = item?.typesetRoot;
      const tex = typeof item?.math === 'string' ? item.math.trim() : '';
      if (!root || !tex) continue;
      root.dataset.tex = item.display ? `\\[\n${tex}\n\\]` : `$${tex}$`;
      root.dataset.texRaw = tex;
      root.setAttribute('title', '点击复制 LaTeX 公式');
      root.classList.add('mjx-copyable');
    }
  } catch (_) {}
}

function typesetMath(element, options = {}) {
  if (!element) return;
  const { silent = false } = options;
  const source = element.textContent || '';
  const hasMath = /\\\(|\\\[|\$\$|\$[^\n$]+\$/.test(source);
  const render = () => {
    if (!window.MathJax?.typesetPromise) return false;
    mathTypesetQueue = mathTypesetQueue.then(() => {
      if (!element.isConnected) return;
      try { window.MathJax.typesetClear?.([element]); } catch (_) {}
      return window.MathJax.typesetPromise([element]).then(() => {
        if (!element.isConnected) return;
        annotateCopyableMath(element);
        if (!silent && hasMath && !element.querySelector('mjx-container, .mjx-container')) showMathRenderError(element);
      });
    }).catch(() => {
      if (!silent && element.isConnected) showMathRenderError(element);
    });
    return true;
  };
  if (render() || !hasMath || element.dataset.mathRenderWaiting) return;
  element.dataset.mathRenderWaiting = 'true';
  const started = Date.now();
  const retry = () => {
    if (render()) { delete element.dataset.mathRenderWaiting; return; }
    if (Date.now() - started >= 8000) { delete element.dataset.mathRenderWaiting; if (!silent) showMathRenderError(element); return; }
    window.setTimeout(retry, 120);
  };
  retry();
}

document.addEventListener('click', async (event) => {
  const mjx = event.target?.closest?.('mjx-container.mjx-copyable[data-tex]');
  if (!mjx) return;
  if (window.getSelection?.()?.toString()?.trim()) return;
  const tex = mjx.dataset.tex;
  if (!tex) return;
  try {
    await navigator.clipboard.writeText(tex);
    mjx.classList.add('is-copied');
    window.setTimeout(() => mjx.classList.remove('is-copied'), 900);
    showMessage(`已复制 LaTeX：${(mjx.dataset.texRaw || tex).slice(0, 48)}${(mjx.dataset.texRaw || '').length > 48 ? '…' : ''}`);
  } catch (_) {}
});
function showMathRenderError(element) {
  if (!element || element.querySelector('.math-render-error')) return;
  const panel = document.createElement('details');
  if (element.id === 'answer') panel.id = 'mathRenderError';
  panel.className = 'formula-fixes math-render-error';
  panel.innerHTML = '<summary>公式暂未编译，展开查看原始内容</summary><pre></pre>';
  panel.querySelector('pre').textContent = element.textContent || '';
  element.appendChild(panel);
}
function escapeHtml(s = '') { return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
function formatAgentPolynomial(expression = '') { return String(expression).replace(/\*\*(\d+)/g, (_, power) => [...power].map(digit => '⁰¹²³⁴⁵⁶⁷⁸⁹'[Number(digit)]).join('')).replace(/\*/g, '·'); }
function formatMissingAgentParameters(parameters = []) { const labels = { expression: '计算表达式', lower: '积分下限', upper: '积分上限', variable: '变量', left: '等式左侧', right: '等式右侧', theorem: '登记的定理模板', proof: '证明草稿' }; return parameters.map(name => labels[name] || name).join('、'); }
function renderConcepts(items = []) { $('conceptCount').textContent = items.length; $('concepts').innerHTML = items.length ? items.map(x => `<div class="concept" role="button" tabindex="0" data-concept-name="${escapeHtml(x.name)}"><div><div class="concept-name">${escapeHtml(x.name)}</div><div class="concept-type">${escapeHtml(x.type || 'concept')}</div></div><span class="similarity">${Math.round((x.similarity || 0) * 100)}%</span></div>`).join('') : '<div class="empty-state">未检索到相关知识点</div>'; }
function normalizeMathText(text) { return window.MathMarkdown ? window.MathMarkdown.normalizeMathText(text) : String(text || ''); }
function renderChatMarkdown(text) {
  if (window.MathMarkdown) return window.MathMarkdown.render(text);
  return `<p>${escapeHtml(text || '')}</p>`;
}
function renderAnswer(text) { $('answer').classList.remove('empty-state'); $('answer').innerHTML = renderChatMarkdown(text || '暂无回答'); typesetMath($('answer')); syncAnswerFeedback(); window.MathEvidence?.render(lastAskResult?.answer === text ? lastAskResult : { answer: text }); window.MathNotes?.sync(); }
function renderKnowledgeSources(sources = []) { let panel = $('answerSources'); if (!panel) { panel = document.createElement('details'); panel.id = 'answerSources'; panel.className = 'answer-sources'; $('answer').parentElement?.appendChild(panel); } panel.innerHTML = `<summary>教材出处 ${sources.length ? `· ${sources.length} 条` : '· 暂无已审核片段'}</summary>${sources.length ? sources.map(item => `<article><b>${escapeHtml(item.document_title || '课程文档')}</b><small>${escapeHtml(item.chapter || '未分章')} · 第 ${escapeHtml(String(item.page_start || '?'))} 页 · ${escapeHtml(item.chunk_type || '片段')}</small><p>${escapeHtml(item.content || '')}</p></article>`).join('') : '<span class="muted">本次回答没有使用已审核教材片段，不能据此声称有教材出处。</span>'}`; }
function renderAgentEvidence(items = []) { let panel = $('agentEvidence'); if (!panel) { panel = document.createElement('details'); panel.id = 'agentEvidence'; panel.className = 'answer-sources'; $('answer').parentElement?.appendChild(panel); } const detail = (item) => { if (item.evidence_type === 'symbolic_derivative') return `d/d${item.variable || 'x'} (${formatAgentPolynomial(item.expression)}) = ${formatAgentPolynomial(item.derivative)}`; if (item.evidence_type === 'exact_definite_integral') return `∫[${item.lower}, ${item.upper}] (${formatAgentPolynomial(item.expression)}) d${item.variable || 'x'} = ${item.value}；原函数：${formatAgentPolynomial(item.antiderivative)}`; if (item.status === 'computed') return `${item.expression} = ${item.value}`; if (item.status === 'counterexample_found') return `反例：${JSON.stringify(item.counterexample)}`; if (item.status === 'formally_verified') return `定理 ${item.theorem || ''} 已通过 Lean 检查`; if (item.status === 'needs_clarification') return `缺少参数：${(item.missing_parameters || item.missing || []).join('、')}`; return item.detail || item.assumptions || JSON.stringify(item); }; panel.innerHTML = `<summary>受控验证证据 ${items.length ? `· ${items.length} 条` : '· 未启用'}</summary>${items.length ? items.map(item => `<article><b>${escapeHtml(item.evidence_type || item.status || '证据')}</b><small>${escapeHtml(item.status || '')} · ${escapeHtml(item.method || item.planned_action || '受控动作')}</small><p>${escapeHtml(detail(item))}</p>${item.assumptions ? `<p class="muted">范围：${escapeHtml(item.assumptions)}</p>` : ''}</article>`).join('') : '<span class="muted">本轮未启用受控验证，回答数学正确性仍未验证。</span>'}`; }
async function renderAgentTaskEvents(requestId) { let panel = $('agentTaskEvents'); if (!panel) { panel = document.createElement('details'); panel.id = 'agentTaskEvents'; panel.className = 'answer-sources'; $('answer').parentElement?.appendChild(panel); } if (!requestId) { panel.innerHTML = '<summary>Agent 过程 · 未记录</summary>'; return; } try { const response = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/events`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '任务事件读取失败'); panel.innerHTML = `<summary>Agent 过程 · ${data.total || 0} 个阶段</summary>${(data.items || []).map(item => `<article><b>${escapeHtml(item.stage)}</b><small>${escapeHtml(item.status)} · ${escapeHtml(item.created_at || '')}</small>${item.detail ? `<p>${escapeHtml(item.detail)}</p>` : ''}</article>`).join('') || '<span class="muted">暂无任务事件。</span>'}`; } catch (error) { panel.innerHTML = `<summary>Agent 过程 · 暂不可用</summary><span class="muted">${escapeHtml(error.message)}</span>`; } }
function ensureAnswerFeedback() { if ($('answerFeedback')) return; const panel = document.createElement('div'); panel.id = 'answerFeedback'; panel.className = 'answer-feedback'; panel.innerHTML = '<span>这份回答有帮助吗？</span><button type="button" data-rating="5">有帮助</button><button type="button" data-rating="2">需改进</button><textarea aria-label="回答反馈" placeholder="可选：指出需要改进的地方"></textarea><output></output>'; $('answer').parentElement?.appendChild(panel); panel.querySelectorAll('[data-rating]').forEach(button => button.addEventListener('click', () => submitAnswerFeedback(Number(button.dataset.rating)))); syncAnswerFeedback(); }
function syncAnswerFeedback() { const panel = $('answerFeedback'); if (!panel) return; const answerId = lastAskResult?.answer_id; panel.hidden = !answerId; if (!answerId) return; if (panel.dataset.answerId !== String(answerId)) { panel.dataset.answerId = String(answerId); panel.querySelectorAll('button').forEach(button => { button.disabled = false; }); panel.querySelector('textarea').value = ''; panel.querySelector('output').textContent = ''; } }
async function submitAnswerFeedback(rating) { const panel = $('answerFeedback'); const answerId = lastAskResult?.answer_id; if (!answerId) { panel.querySelector('output').textContent = '当前回答尚未保存，暂不能提交反馈。'; return; } panel.querySelectorAll('button').forEach(button => { button.disabled = true; }); try { const response = await fetch(`${API}/ai/answers/${answerId}/feedback`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rating, feedback: panel.querySelector('textarea').value.trim() || null }) }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '提交失败'); panel.querySelector('output').textContent = '感谢反馈，已记录。'; } catch (error) { panel.querySelector('output').textContent = error.message; panel.querySelectorAll('button').forEach(button => { button.disabled = false; }); } }
const LEAN_SNIPPETS = [
  ['→', '→ ', ''], ['↔', '↔ ', ''], ['¬', '¬', ''], ['∧', '∧ ', ''], ['∨', '∨ ', ''],
  ['∀', '∀ ', ''], ['∃', '∃ ', ''], ['≤', '≤ ', ''], ['∣', '∣ ', ''], ['⟨·,·⟩', '⟨', ', ⟩'],
  ['have', 'have step_1 : ', ' := by\n  '], ['intro', 'intro ', ''], ['rcases', 'rcases ', ' with ⟨, ⟩'],
  ['omega', 'omega', ''], ['simp', 'simp', ''], ['exact', 'exact ', ''], ['rw []', 'rw [', ']'],
];

function insertIntoTextarea(el, before, after = '') {
  if (!el || el.disabled) return;
  const start = el.selectionStart ?? el.value.length;
  const end = el.selectionEnd ?? start;
  const selected = el.value.slice(start, end);
  el.value = el.value.slice(0, start) + before + selected + after + el.value.slice(end);
  const cursor = start + before.length + selected.length;
  el.focus();
  el.setSelectionRange(cursor, cursor);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

function mountLeanToolbar(container, textarea) {
  if (!container || !textarea || container.dataset.mounted === '1') return;
  container.dataset.mounted = '1';
  container.innerHTML = LEAN_SNIPPETS.map(([label], idx) => `<button type="button" data-lean-sym="${idx}">${escapeHtml(label)}</button>`).join('');
  container.querySelectorAll('[data-lean-sym]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const [, before, after] = LEAN_SNIPPETS[Number(btn.dataset.leanSym)];
      insertIntoTextarea(textarea, before, after);
    });
  });
}
window.mountLeanToolbar = mountLeanToolbar;

function renderGoalStateBox(goalState, title = '当前 Lean Goal State（Infoview）') {
  if (!goalState || !goalState.target) return '';
  const hyps = (goalState.hypotheses || []).map(
    (h) => `<li><code>${escapeHtml(h.name)}</code> <span class="lean-colon">:</span> <span>${escapeHtml(h.type)}</span></li>`
  ).join('');
  return `<div class="lean-infoview">
    <div class="lean-infoview-head"><b>${escapeHtml(title)}</b><small>上下文前提 → ⊢ 待证目标</small></div>
    ${hyps ? `<ul class="lean-hyp-list">${hyps}</ul>` : '<p class="muted lean-hyp-empty">（无局部前提）</p>'}
    <div class="lean-target-line"><span class="lean-turnstile">⊢</span> <code>${escapeHtml(goalState.target)}</code></div>
  </div>`;
}

function renderLeanReviewCard(data, targetId = '', options = {}) {
  if (!data) return '';
  const statusMap = {
    formally_verified: { label: '内核校验通过', cls: 'is-good' },
    formal_draft_verified: { label: '形式化草稿通过（待人工确认忠实度）', cls: 'is-draft' },
    formal_goals_remaining: { label: '存在未闭合目标', cls: 'is-warn' },
    axiom_violation: { label: '公理审计未通过', cls: 'is-err' },
    safety_rejected: { label: '安全护栏拦截', cls: 'is-err' },
    autoformalization_failed: { label: '自动形式化失败', cls: 'is-wait' },
    formal_check_failed: { label: 'Lean 编译未通过', cls: 'is-warn' },
    unavailable: { label: '环境不可用', cls: 'is-wait' },
    tool_timeout: { label: '校验超时', cls: 'is-wait' },
  };
  const reviewSt = data.review_status || data.status;
  const st = statusMap[reviewSt] || { label: reviewSt || '未知', cls: 'is-wait' };
  const axiomsText = (data.axioms || []).length ? data.axioms.join(', ') : (data.axioms_ok ? '无公理依赖' : '未获取');
  const sum = data.step_summary || null;
  const summaryBar = sum && sum.total
    ? `<div class="lean-summary-chips">
        <span class="is-passed">已闭合 ${sum.passed} / ${sum.total}</span>
        ${sum.isolated_passed ? `<span class="is-isolated">假设前步可闭合 ${sum.isolated_passed}</span>` : ''}
        ${sum.failed ? `<span class="is-failed">失败 ${sum.failed}</span>` : ''}
        ${sum.not_reached ? `<span class="is-pending">未到达 ${sum.not_reached}</span>` : ''}
        ${data.cache_hit ? '<span class="is-cache">缓存命中</span>' : ''}
      </div>`
    : '';
  const omegaHtml = (data.omega_counterexamples || []).length
    ? `<div class="lean-omega-alert"><b>omega 算术反例（提示缺少条件或命题不成立）</b>${data.omega_counterexamples.map(c => `<pre>${escapeHtml(c)}</pre>`).join('')}</div>`
    : '';
  const realCeHtml = (data.real_counterexamples || []).length
    ? `<div class="lean-ce-alert"><b>实数数值反例（提示命题缺条件或该步断言不成立）</b>${data.real_counterexamples.map(c => `<pre>${escapeHtml(JSON.stringify(c.assignment))} ⇒ ${escapeHtml(c.target)}（左 ${c.lhs} vs 右 ${c.rhs}）</pre>`).join('')}</div>`
    : '';
  const relCeHtml = (data.related_counterexamples || []).length
    ? `<div class="lean-ce-alert is-soft"><b>相关经典反例参考</b><ul>${data.related_counterexamples.map(c => `<li><b>${escapeHtml(c.title || '')}</b>：${escapeHtml(c.example || c.statement || '')}</li>`).join('')}</ul></div>`
    : '';
  const shortcutHtml = data.shortcut_detected
    ? `<div class="lean-shortcut-alert"><b>⚠ 检测到跳步/高阶策略捷径</b><p>${escapeHtml(data.shortcut_reason || '形式化证明跳过部分中间论证，请人工核对忠实度。')}</p></div>`
    : '';
  const engineLabel = data.engine === 'lean_lsp' ? (data.lsp_warm ? 'LSP 暖进程' : 'LSP 冷启动') : (data.engine === 'lean_cli' ? 'Lean CLI' : '');
  const primaryGoal = data.goal_before_failure || (data.diagnoses_zh || []).find(d => d?.goal_state)?.goal_state || null;
  const goalBoxHtml = primaryGoal ? renderGoalStateBox(primaryGoal, data.goal_before_failure ? '失败前 Lean Goal State（Infoview）' : '当前未闭合目标（Infoview）') : '';
  const stepStatusMeta = {
    passed: { cls: 'is-passed', label: '已闭合' },
    isolated_passed: { cls: 'is-isolated', label: '假设前步可闭合' },
    failed: { cls: 'is-failed', label: '失败/未闭合' },
    not_reached: { cls: 'is-pending', label: '未到达' },
  };
  const stepsHtml = (data.steps || []).map((step) => {
    const sm = stepStatusMeta[step.status] || stepStatusMeta.not_reached;
    const diags = step.diagnoses || [];
    const diagZhHtml = diags.map((d) => {
      const tactics = (d.suggested_tactics || []).map(t => `<button type="button" class="lean-tactic-chip" data-insert-lean-tactic="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join('');
      return `<div class="lean-diag-zh"><p>${escapeHtml(d.summary_zh || '')}</p>${tactics ? `<div class="lean-tactic-row">推荐策略（点击插入）：${tactics}</div>` : ''}</div>`;
    }).join('');
    const btHtml = step.backtranslation_zh ? `<p class="lean-step-bt">回译：${escapeHtml(step.backtranslation_zh)}</p>` : '';
    const rawDiagHtml = (step.diagnostics || []).length
      ? `<details class="lean-raw-diag"><summary>查看 Lean 原始报错</summary>${step.diagnostics.map(d => `<pre class="lean-diag">${escapeHtml(d)}</pre>`).join('')}</details>`
      : '';
    return `<li class="lean-step ${sm.cls}"><div class="lean-step-head"><b>步骤 ${Number(step.step)} · <code>${escapeHtml(step.label || '')}</code></b><span class="lean-step-badge ${sm.cls}">${sm.label}</span></div>${step.original_text ? `<p class="lean-step-orig">${escapeHtml(step.original_text)}</p>` : ''}${step.tactic_snippet ? `<pre class="lean-step-code">${escapeHtml(step.tactic_snippet)}</pre>` : ''}${btHtml}${diagZhHtml}${rawDiagHtml}</li>`;
  }).join('');
  const goalsHtml = !primaryGoal && (data.unsolved_goals || []).length
    ? `<div class="lean-goals"><b>未闭合目标（Unsolved Goals）</b>${data.unsolved_goals.map(g => `<pre>${escapeHtml(g)}</pre>`).join('')}</div>`
    : '';
  const warnHtml = (data.faithfulness_warnings || []).length
    ? `<div class="proof-notes"><b>转译忠实度提醒</b><ul>${data.faithfulness_warnings.map(w => `<li>${escapeHtml(w)}</li>`).join('')}</ul></div>`
    : '';
  const adoptActions = [];
  if (options.attemptId) {
    if (['formal_goals_remaining', 'formal_check_failed', 'axiom_violation'].includes(reviewSt)) {
      adoptActions.push(`<button type="button" class="analysis-adopt-btn" data-adopt-lean-review="${Number(options.attemptId)}">采纳首错定位至审核草稿 ↘</button>`);
    }
    if (reviewSt === 'formal_draft_verified') {
      adoptActions.push(`<button type="button" class="analysis-adopt-btn" data-adopt-lean-verified="${Number(options.attemptId)}">已核对转译忠实，预填审核：正确 ↘</button>`);
    }
  }
  const codeBlock = data.assembled_code
    ? `<details class="lean-code-details"><summary>查看完整 Lean 4 校验代码</summary><pre>${escapeHtml(data.assembled_code)}</pre></details>`
    : '';
  const copyBtn = data.assembled_code
    ? `<button type="button" class="lean-copy-btn" data-copy-lean-code>复制 Lean 代码</button>`
    : '';
  return `<section ${targetId ? `id="${targetId}"` : ''} class="lean-review-card ${st.cls}">
    <div class="lean-review-head">
      <div><span class="section-label">LEAN 4 LOCKED-SIGNATURE REVIEW</span><h4>${escapeHtml(data.summary_zh || st.label)}</h4></div>
      <span class="lean-status-pill ${st.cls}">${escapeHtml(st.label)}</span>
    </div>
    <div class="lean-meta">
      <span>模式：<b>${data.input_mode === 'lean' ? '直接 Lean 4 证明' : '自然语言分步形式化'}</b></span>
      <span>公理审计：<b>${data.axioms_ok ? '标准公理 ✓' : '待核验'}</b>（${escapeHtml(axiomsText)}）</span>
      ${engineLabel ? `<span>引擎：<b>${escapeHtml(engineLabel)}</b></span>` : ''}
      ${data.duration_seconds != null ? `<span>耗时：${Number(data.duration_seconds).toFixed(2)}s</span>` : ''}
      ${data.repair_rounds_used ? `<span>语法修复：${Number(data.repair_rounds_used)} 轮</span>` : ''}
    </div>
    ${summaryBar}
    ${shortcutHtml}
    ${omegaHtml}
    ${realCeHtml}
    ${relCeHtml}
    ${goalBoxHtml}
    ${data.formal_statement ? `<div class="lean-sig-box"><small>锁定签名（不可篡改）</small><pre>${escapeHtml(data.formal_statement)}</pre></div>` : ''}
    ${stepsHtml ? `<ol class="lean-step-list">${stepsHtml}</ol>` : ''}
    ${goalsHtml}
    ${warnHtml}
    ${codeBlock}
    <div class="lean-card-foot"><p class="lean-disclaimer">${escapeHtml(data.disclaimer || '锁定签名并强制执行 #print axioms 公理审计。')}</p><div class="lean-foot-actions">${copyBtn}${adoptActions.join('')}</div></div>
  </section>`;
}
window.renderLeanReviewCard = renderLeanReviewCard;

document.addEventListener('click', (event) => {
  const tacBtn = event.target?.closest?.('.lean-review-card [data-insert-lean-tactic]');
  if (!tacBtn) return;
  const tac = tacBtn.dataset.insertLeanTactic || '';
  const target = tacBtn.closest('#practiceHistory, #practice') ? $('practiceAnswer') : $('proofDraft');
  if (target && tac) insertIntoTextarea(target, `${tac}\n`, '');
});

document.addEventListener('click', async (event) => {
  const btn = event.target?.closest?.('[data-copy-lean-code]');
  if (!btn) return;
  const code = btn.closest('.lean-review-card')?.querySelector('.lean-code-details pre')?.textContent || '';
  if (!code) return;
  try {
    await navigator.clipboard.writeText(code);
    btn.textContent = '已复制 ✓';
    window.setTimeout(() => { btn.textContent = '复制 Lean 代码'; }, 1200);
  } catch (_) {}
});

let proofLeanTemplates = [];
let proofLeanTemplatesLoaded = false;
async function ensureProofLeanTemplates() {
  if (proofLeanTemplatesLoaded) return proofLeanTemplates;
  try {
    const res = await fetch(`${API}/ai/tools/lean-templates`);
    if (!res.ok) return [];
    const data = await res.json();
    proofLeanTemplates = data.items || [];
    proofLeanTemplatesLoaded = true;
    const select = $('proofLeanTemplate');
    if (select) {
      select.innerHTML = '<option value="">选择内置锁定定理模板（可选）</option>' + proofLeanTemplates.map(t => `<option value="${escapeHtml(t.id)}">${t.requires_mathlib ? '[Mathlib] ' : ''}${escapeHtml(t.title)} · ${escapeHtml(t.category)}</option>`).join('');
    }
    return proofLeanTemplates;
  } catch (_) {
    return [];
  }
}
window.loadLeanTemplates = ensureProofLeanTemplates;

function renderProofClaimsLedger(requestId, claims = []) {
  const host = $('proofClaimsLedger');
  if (!host || !requestId) return;
  const statusMap = {
    unverified: { label: '未验证', cls: 'is-unverified' },
    retracted: { label: '已撤回', cls: 'is-retracted' },
    needs_review: { label: '待复核', cls: 'is-needs-review' },
  };
  const rows = claims.map((c) => {
    const st = statusMap[c.status] || { label: c.status, cls: 'is-unverified' };
    const deps = (c.depends_on || []).length ? `依赖：${c.depends_on.map(id => `#${id}`).join('、')}` : '根前提';
    return `<article class="claim-node ${st.cls}" data-claim-id="${c.id}">
      <div class="claim-head"><b>#${c.id} · ${escapeHtml(c.source || 'claim')}</b><span class="claim-status-pill ${st.cls}">${escapeHtml(st.label)}</span></div>
      <p class="claim-stmt">${escapeHtml(c.statement || '')}</p>
      <div class="claim-foot"><small>${escapeHtml(deps)}${c.invalidation_reason ? ` · ${escapeHtml(c.invalidation_reason)}` : ''}</small>${c.status !== 'retracted' ? `<button type="button" data-retract-claim="${c.id}">撤回此前提</button>` : ''}</div>
    </article>`;
  }).join('');
  host.innerHTML = `<div class="claims-head"><div><span class="section-label">CLAIMS DEPENDENCY LEDGER</span><h4>命题依赖账本 · 任务 <code>${escapeHtml(requestId)}</code></h4></div><small>撤回任意前提会沿依赖链自动标黄下游结论</small></div>
    <div class="claims-list">${rows || '<p class="muted">暂无持久化命题记录。</p>'}</div>
    <form id="addProofClaimForm" class="claims-add-form">
      <input id="newClaimStatement" type="text" placeholder="新增前提或引理陈述…" maxlength="500" required />
      <input id="newClaimDeps" type="text" placeholder="依赖 ID（如 1,2，可留空）" />
      <button type="submit">添加命题</button>
    </form>`;

  host.querySelectorAll('[data-retract-claim]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const claimId = btn.dataset.retractClaim;
      const reason = window.MathDialog
        ? await window.MathDialog.prompt({ title: `撤回前提 #${claimId}`, message: '输入撤回原因（将传播标记依赖结论为待复核）：', defaultValue: '条件不足或存在反例' })
        : window.prompt('输入撤回原因：', '条件不足或存在反例');
      if (!reason) return;
      btn.disabled = true;
      try {
        const res = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/claims/${encodeURIComponent(claimId)}/retract`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason }),
        });
        if (!res.ok) throw new Error((await res.json()).detail || '撤回失败');
        const listRes = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/claims`);
        renderProofClaimsLedger(requestId, (await listRes.json()).items || []);
      } catch (err) {
        showMessage(`撤回命题失败：${err.message}`);
        btn.disabled = false;
      }
    });
  });

  host.querySelector('#addProofClaimForm')?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const statement = host.querySelector('#newClaimStatement').value.trim();
    const depsRaw = host.querySelector('#newClaimDeps').value.trim();
    const depends_on = depsRaw ? depsRaw.split(/[,，\s]+/).map(Number).filter(n => Number.isInteger(n) && n > 0) : [];
    if (!statement) return;
    try {
      const res = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/claims`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ statement, source: 'user_added', depends_on }),
      });
      if (!res.ok) throw new Error((await res.json()).detail || '添加失败');
      const listRes = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/claims`);
      renderProofClaimsLedger(requestId, (await listRes.json()).items || []);
    } catch (err) {
      showMessage(`添加命题失败：${err.message}`);
    }
  });
}

function renderProof(data) {
  const local = data.review_source === 'local_rule_fallback';
  const status = local ? '结构检查完成 · 仍需复核' : (data.valid ? '模型审查未发现明显问题' : '建议修改');
  const source = local ? '本地结构检查' : '模型辅助审查';
  const errorNames = { missing_assumption: '条件缺失', invalid_inference: '推理缺口', wrong_theorem: '定理使用不当', undefined_symbol: '符号未定义', circular_reasoning: '循环论证', incomplete: '过程不完整', none: '未标记错误' };
  const steps = (data.steps || []).map((step, index) => `<article class="proof-step ${step.status === 'valid' ? 'is-valid' : 'is-error'}"><div class="step-mark">${step.status === 'valid' ? '·' : '!'}</div><div><div class="step-top"><b>步骤 ${escapeHtml(String(step.step || index + 1))}</b><span>${escapeHtml(errorNames[step.error_type] || '待核对')}</span></div><p>${escapeHtml(step.text || '')}</p><small>${escapeHtml(step.reason || '')}</small></div></article>`).join('');
  const list = (title, items) => items?.length ? `<div class="proof-notes"><b>${title}</b><ul>${items.map(item => `<li>${escapeHtml(String(item))}</li>`).join('')}</ul></div>` : '';
  const leanHtml = data.lean_review ? renderLeanReviewCard(data.lean_review, 'proofLeanResult') : '';
  const claimsShell = data.request_id ? '<section id="proofClaimsLedger" class="claims-ledger"></section>' : '';
  $('proofResult').classList.remove('empty-state');
  $('proofResult').innerHTML = `<div class="proof-summary"><div><span class="section-label">REVIEW RESULT</span><h3>${status}</h3><p>${escapeHtml(data.summary || '')}</p><small class="muted">${source} · 数学正确性尚未形式验证</small></div><span class="review-badge ${data.valid ? 'good' : 'warn'}">${local ? '结构检查' : '模型审查'}</span></div>${leanHtml}${steps ? `<div class="proof-steps">${steps}</div>` : ''}${list('需补充或核对的条件', data.missing_assumptions)}${list('修改建议', data.suggestions)}${claimsShell}`;
  if (data.request_id) renderProofClaimsLedger(data.request_id, data.claims || []);
  typesetMath($('proofResult'));
}

function ensureTaskDetailPanel() { if ($('taskDetail')) return; const panel = document.createElement('details'); panel.id = 'taskDetail'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>任务详情</summary><div class="task-detail-info"><span class="muted">选择一个任务查看详情</span></div>'; $('graph').appendChild(panel); }
async function retryTask(requestId) { try { const response = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/retry`, { method: 'POST' }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '重新执行失败'); showMessage(`任务已重新加入队列：${data.job_id}`); $('taskDetail').querySelector('[data-task-retry]')?.remove(); loadTaskHistory(); } catch (error) { showMessage(`重新执行失败：${error.message}`); } }
function renderTaskDetail(task) { ensureTaskDetailPanel(); const result = task.result || {}; const degradation = (result.degradation || []).join(' → ') || '无'; $('taskDetail').open = true; $('taskDetail').querySelector('.task-detail-info').innerHTML = `<div><b>${escapeHtml(task.status || '未知')}</b> · ${escapeHtml(task.stage || '')}</div><div>请求 ID：<code>${escapeHtml(task.request_id || '')}</code></div><div>更新时间：${escapeHtml(task.updated_at || '—')}</div>${result.generation_elapsed_seconds != null ? `<div>生成耗时：${result.generation_elapsed_seconds}s / 预算 ${result.generation_budget_seconds || '—'}s</div>` : ''}<div>降级链路：${escapeHtml(degradation)}</div>${task.error_detail || task.detail ? `<div class="task-error">错误：${escapeHtml(task.error_detail || task.detail)}</div>` : ''}`; }
async function requestAskStream(question, signal, requestId = crypto.randomUUID()) { let lastError; for (let attempt = 0; attempt < 2; attempt += 1) { try { const response = await fetch(`${API}/ai/ask-stream?request_id=${encodeURIComponent(requestId)}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, agent_mode: Boolean($('agentMode')?.checked) }), signal }); if (!response.ok) { const data = await response.json(); throw new Error(data.detail || '请求失败'); } const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = '', result = null; $('answer').classList.remove('empty-state'); if (attempt === 0) $('answer').textContent = ''; while (true) { const chunk = await reader.read(); if (chunk.done) break; buffer += decoder.decode(chunk.value, { stream: true }); const frames = buffer.split('\n\n'); buffer = frames.pop(); for (const frame of frames) { const dataLine = frame.split('\n').find(line => line.startsWith('data: ')); if (!dataLine) continue; const data = JSON.parse(dataLine.slice(6)); const eventId = frame.split('\n').find(line => line.startsWith('id: ')); if (eventId) $('answer').dataset.lastEventId = eventId.slice(4); if (frame.includes('event: progress')) $('answerStatus').textContent = data.stage; if (frame.includes('event: token')) { $('answer').textContent += data.text || ''; $('answerStatus').textContent = '正在输出'; } if (frame.includes('event: error')) throw new Error(data.detail || '生成失败'); if (frame.includes('event: result')) result = data; } } if (result) return result; throw new Error('流式连接中断'); } catch (error) { if (error.name === 'AbortError' || attempt === 1) throw error; lastError = error; $('answerStatus').textContent = '连接中断，正在恢复…'; await new Promise(resolve => setTimeout(resolve, 800)); } } throw lastError || new Error('流式连接失败'); }

async function ask(event) {
  event.preventDefault();
  const question = $('question').value.trim();
  if (!question) return;
  clearMessage();
  askController = new AbortController();
  const timeout = setTimeout(() => askController.abort(), 90000);
  $('askButton').disabled = true;
  $('askButton').innerHTML = '正在推理…';
  $('cancelAskButton').classList.remove('hidden');
  $('answerStatus').textContent = '生成中';
  try {
    const data = await requestAskStream(question, askController.signal);
    renderAnswer(data.answer);
    renderKnowledgeSources(data.knowledge_sources);
    renderAgentEvidence(data.agent_tool_evidence);
    renderAgentTaskEvents(data.request_id);
    renderConcepts(data.concepts);
    const sourceNames = { deepseek_extended: '深入生成完成', backup_model: '备用模型生成完成', local_fallback: '本地兜底生成完成' };
    const quality = data.answer_quality;
    const qualityLabel = quality ? ` · 完整度 ${Math.round((quality.completeness_score ?? quality.score ?? 0) * 100)}% · 数学正确性未验证` : '';
    $('answerStatus').textContent = (sourceNames[data.answer_source] || (data.cache_hit ? '缓存命中' : '已完成')) + qualityLabel;
    if (data.knowledge_graph) renderGraph(data.knowledge_graph);
  } catch (error) {
    if (error.name === 'AbortError') {
      showMessage('推理已取消或超过 90 秒，当前连接已释放。');
      $('answerStatus').textContent = '已取消';
    } else {
      $('answerStatus').textContent = '连接中断，正在恢复任务…';
      const recovered = await recoverTaskResult(lastAskRequestId);
      if (recovered) {
        lastAskResult = recovered;
        renderAnswer(recovered.answer);
        renderKnowledgeSources(recovered.knowledge_sources);
        renderAgentEvidence(recovered.agent_tool_evidence);
        renderAgentTaskEvents(recovered.request_id || lastAskRequestId);
        renderConcepts(recovered.concepts);
        if (recovered.knowledge_graph) renderGraph(recovered.knowledge_graph);
        $('answerStatus').textContent = recovered.answer_source === 'local_fallback' ? '本地兜底生成完成' : '断线后已恢复回答';
      } else {
        showMessage(`暂时无法连接 Math Agent：${error.message}`);
        $('answerStatus').textContent = '连接失败';
      }
    }
  } finally {
    clearTimeout(timeout);
    askController = null;
    window.MathNotes?.sync();
    $('askButton').disabled = false;
    $('askButton').innerHTML = '开始推理 <span>→</span>';
    $('cancelAskButton').classList.add('hidden');
  }
}
async function recoverTaskResult(requestId) { if (!requestId) return null; for (let attempt = 0; attempt < 30; attempt += 1) { await new Promise(resolve => setTimeout(resolve, 1500)); try { const response = await nativeFetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}`); const task = await response.json(); if (!response.ok) return null; $('answerStatus').textContent = task.stage || '恢复任务状态'; if (task.result?.answer) return task.result; if (['failed', 'cancelled'].includes(task.status)) return null; } catch (error) { return null; } } return null; }
function ensureTaskDetailPanel() { if ($('taskDetail')) return; const panel = document.createElement('details'); panel.id = 'taskDetail'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>任务详情</summary><div class="task-detail-info"><span class="muted">选择一个任务查看详情</span></div>'; $('graph').appendChild(panel); }
async function retryTask(requestId) { try { const response = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}/retry`, { method: 'POST' }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '重新执行失败'); showMessage(`任务已重新加入队列：${data.job_id}`); $('taskDetail').querySelector('[data-task-retry]')?.remove(); loadTaskHistory(); } catch (error) { showMessage(`重新执行失败：${error.message}`); } }
function renderTaskDetail(task) { ensureTaskDetailPanel(); const result = task.result || {}; const degradation = (result.degradation || []).join(' → ') || '无'; $('taskDetail').open = true; $('taskDetail').querySelector('.task-detail-info').innerHTML = `<div><b>${escapeHtml(task.status || '未知')}</b> · ${escapeHtml(task.stage || '')}</div><div>请求 ID：<code>${escapeHtml(task.request_id || '')}</code></div><div>更新时间：${escapeHtml(task.updated_at || '—')}</div>${result.generation_elapsed_seconds != null ? `<div>生成耗时：${result.generation_elapsed_seconds}s / 预算 ${result.generation_budget_seconds || '—'}s</div>` : ''}<div>降级链路：${escapeHtml(degradation)}</div>${task.error_detail || task.detail ? `<div class="task-error">错误：${escapeHtml(task.error_detail || task.detail)}</div>` : ''}`; }
function cancelAsk() { askController?.abort(); }
function ensureAskCancelButton() { const button = document.createElement('button'); button.type = 'button'; button.id = 'cancelAskButton'; button.className = 'cancel-ask hidden'; button.textContent = '取消推理'; button.addEventListener('click', cancelAsk); $('askButton').parentElement?.appendChild(button); }
async function pollGraphRetry(jobId) { for (let attempt = 0; attempt < 30; attempt += 1) { await new Promise(resolve => setTimeout(resolve, 2000)); try { const response = await fetch(`${API}/ai/retry-queue/${encodeURIComponent(jobId)}`); const job = await response.json(); if (!response.ok) return; if (job.status === 'succeeded' && job.result?.knowledge_graph) { activeCandidateId = job.result.candidate_id; $('graphEditor').value = JSON.stringify(job.result.knowledge_graph, null, 2); $('saveGraphButton').classList.remove('hidden'); renderGraph(job.result.knowledge_graph); loadCandidateStats(); loadCandidateHistory(); showMessage('后台重试成功，相关知识图谱已自动载入。'); return; } if (job.status === 'failed') { showMessage(`后台重试仍未成功：${job.error || '未知错误'}`); return; } $('graphStatus').textContent = `后台重试中（第 ${job.attempts || 0} 次）`; } catch (error) { return; } } showMessage('后台重试仍在进行，可稍后查看候选图谱历史。'); }
async function pollAnswerRetry(jobId) { $('answerStatus').textContent = '答案完整度不足，后台正在优化…'; for (let attempt = 0; attempt < 45; attempt += 1) { await new Promise(resolve => setTimeout(resolve, 2000)); try { const response = await fetch(`${API}/ai/retry-queue/${encodeURIComponent(jobId)}`); const job = await response.json(); if (!response.ok) return; if (job.status === 'succeeded' && job.result?.answer) { renderAnswer(job.result.answer); if (job.result.answer_quality) $('answerStatus').textContent = `后台优化完成 · 完整度 ${Math.round(((job.result.answer_quality.completeness_score ?? job.result.answer_quality.score) || 0) * 100)}% · 数学正确性未验证`; showMessage('已用后台重试结果替换原答案。'); return; } if (job.status === 'failed') { $('answerStatus').textContent = '已完成 · 后台优化失败'; return; } } catch (error) { return; } } $('answerStatus').textContent = '已完成 · 后台优化仍在进行'; }
async function enqueueGraphRetry(question, conversationId = null) { try { const response = await fetch(`${API}/ai/retry-queue`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ operation: 'related_graph', question, conversation_id: conversationId, priority: 10 }) }); const job = await response.json(); if (response.ok) { showMessage(`本次生成失败，已加入高优先级重试队列（任务 ${job.id}）。正在等待结果…`); pollGraphRetry(job.id); } } catch (error) {} }
function collectConversationGraphContext() {
  const messages = [...document.querySelectorAll('#chatTimeline .chat-message')]
    .map((message) => {
      const role = message.classList.contains('user') ? '用户' : 'AI 助手';
      const content = message.querySelector('.chat-bubble')?.textContent?.trim() || '';
      return content ? `${role}：${content}` : '';
    })
    .filter(Boolean);
  const draft = $('question').value.trim();
  if (draft) messages.push(`用户（尚未发送）：${draft}`);
  return messages.join('\n\n');
}

async function generateRelatedGraph() {
  if (askController || conversationSwitchBusy) { showMessage('请等待当前回答或对话切换完成，再生成图谱。'); return; }
  const context = collectConversationGraphContext();
  if (!context) {
    showMessage('请先输入一个数学问题或知识点，再生成相关图谱。');
    $('question').focus();
    return;
  }
  const draft = $('question').value.trim();
  const hasMessages = Boolean(document.querySelector('#chatTimeline .chat-message:not(.pending)'));
  const graphConversationId = hasMessages ? activeConversationId : null;
  const question = graphConversationId ? '根据本次对话生成图谱' : (draft || context);
  clearMessage();
  const button = $('generateGraphButton');
  button.disabled = true;
  button.innerHTML = '正在理解本次对话…';
  $('graphStatus').textContent = 'AI 正在根据整段对话规划知识关系';
  $('saveGraphButton').classList.add('hidden');
  $('graphCanvas').innerHTML = '<div class="empty-state">AI 正在综合本次对话中的概念、定义与推导关系，这通常需要几十秒…</div>';
  try {
    const response = await fetch(`${API}/ai/related-graph`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, conversation_id: graphConversationId }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '图谱请求失败');
    activeCandidateId = data.candidate_id;
    activeGraphEvidence = data.evidence || [];
    window.MathGraphEvidenceReview?.clear();
    $('cancelGraphCandidate').classList.remove('hidden');
    $('cancelGraphCandidate').textContent = '取消候选';
    $('saveGraphButton').classList.remove('hidden');
    $('saveGraphButton').textContent = '校验并保存';
    $('graphEditor').value = JSON.stringify(data.knowledge_graph, null, 2);
    $('graphEditorPanel').open = false;
    renderConcepts(data.concepts);
    renderGraph(data.knowledge_graph);
    window.MathWorkspace?.showView('graph');
    document.querySelector('#graph').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    $('graphStatus').textContent = '生成失败';
    $('graphCanvas').innerHTML = '<div class="empty-state">AI 图谱暂时不可用，已转入后台重试。</div>';
    showMessage(`无法立即生成相关知识图谱：${error.message}`);
    enqueueGraphRetry(question, graphConversationId);
  } finally {
    button.disabled = false;
    button.textContent = '生成本次对话图谱';
  }
}
async function applyGraphEdit() { if (!activeCandidateId) return; let graph; try { graph = JSON.parse($('graphEditor').value); } catch (error) { showMessage('编辑内容不是合法 JSON，请检查后再应用。'); return; } const button = $('applyGraphEdit'); button.disabled = true; button.textContent = '保存修改中…'; try { const response = await fetch(`${API}/ai/graph-candidates/${activeCandidateId}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ graph }) }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '修改失败'); await loadCandidate(activeCandidateId); $('saveGraphButton').classList.remove('hidden'); $('saveGraphButton').textContent = '校验并保存'; $('graphStatus').textContent = '已修改 · 待重新校验'; showMessage('图谱修改已保存，请重新核对出处后校验。'); } catch (error) { showMessage(`无法应用图谱修改：${error.message}`); } finally { button.disabled = false; button.textContent = '应用修改'; } }
async function loadCandidate(candidateId) { try { const response = await fetch(`${API}/ai/graph-candidates/${candidateId}`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '候选图谱读取失败'); activeCandidateId = data.id; activeGraphEvidence = data.evidence || []; $('graphEditor').value = JSON.stringify(data.knowledge_graph, null, 2); $('graphEditorPanel').open = false; $('saveGraphButton').classList.toggle('hidden', ['saved','cancelled'].includes(data.status)); $('saveGraphButton').textContent = '校验并保存'; $('cancelGraphCandidate').classList.toggle('hidden', data.status === 'saved'); $('cancelGraphCandidate').textContent = data.status === 'cancelled' ? '恢复候选' : '取消候选'; renderGraph(data.knowledge_graph); window.MathGraphEvidenceReview?.render(data); loadCandidateEvents(candidateId); const statusText = {pending:'待审核', needs_review:'需复核', validated:'已校验', saved:'已保存', rejected:'已拒绝', cancelled:'已取消'}[data.status] || data.status; showMessage(`已载入候选图谱：${statusText}`); } catch (error) { showMessage(`无法载入候选图谱：${error.message}`); } }
async function toggleGraphCandidate() { if (!activeCandidateId) return; const button = $('cancelGraphCandidate'), restore = button.textContent === '恢复候选'; if (!restore) { const ok = window.MathDialog ? await window.MathDialog.confirm({ title: '取消候选图谱', message: '取消这个候选图谱？它会留在历史中，之后可以恢复。', confirmText: '取消候选', danger: true }) : window.confirm('取消这个候选图谱？它会留在历史中，之后可以恢复。'); if (!ok) return; } button.disabled = true; try { const response = await fetch(`${API}/ai/graph-candidates/${activeCandidateId}/${restore ? 'restore' : 'cancel'}`, {method:'POST'}); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '操作失败'); await loadCandidate(activeCandidateId); await loadCandidateHistory(); await loadCandidateStats(); showMessage(restore ? '候选已恢复，请重新校验后保存。' : '候选已取消；可在历史中恢复。'); } catch (error) { showMessage(error.message); } finally { button.disabled = false; } }
async function loadCandidateEvents(candidateId) { try { const response = await fetch(`${API}/ai/graph-candidates/${candidateId}/events`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '事件读取失败'); let timeline = $('candidateTimeline'); if (!timeline) { timeline = document.createElement('div'); timeline.id = 'candidateTimeline'; timeline.className = 'candidate-timeline'; $('graphEditorPanel').appendChild(timeline); } const names = { generated: 'AI 生成', edited: '人工编辑', validated: '校验通过', rejected: '校验拒绝', validation_failed: '校验异常', relation_conflict: '关系冲突处理', saved: '写入知识库', cancelled:'取消候选', restored:'恢复候选', evidence_verified:'教材出处已核对' }; const detailText = event => event.action === 'relation_conflict' ? `${event.detail.action === 'replaced' ? '已替换' : '已跳过'}：${event.detail.old_relations?.join(', ')} → ${event.detail.new_relation}（优先级 ${event.detail.old_priority} / ${event.detail.new_priority}）` : ''; timeline.innerHTML = `<b>审核记录</b>${(data.events || []).map(event => `<div><span>${escapeHtml(names[event.action] || event.action)}${detailText(event) ? ` · ${escapeHtml(detailText(event))}` : ''}</span><small>${escapeHtml(event.created_at || '')}</small></div>`).join('') || '<span class="muted">暂无记录</span>'}`; } catch (error) {} }
function candidateLabel(question) { const first = String(question || '').split('\n')[0].replace(/ · 版本 [0-9a-f]{16,}.*/, '').trim(); if (first && !first.startsWith('根据以下当前对话')) return first.slice(0, 90); const match = String(question || '').match(/用户(?:（[^）]*）)?：\s*([^\n]+)/); return (match ? match[1] : first).slice(0, 90) || '未命名候选图谱'; }
async function loadCandidateHistory() { try { const status = $('candidateStatusFilter').value; const query = status ? `?status=${encodeURIComponent(status)}&limit=12` : '?limit=12'; const response = await fetch(`${API}/ai/graph-candidates${query}`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '候选记录读取失败'); const statusNames = { pending: '待审核', needs_review: '需复核', validated: '已校验', saved: '已保存', rejected: '已拒绝', cancelled: '已取消' }; $('candidateList').innerHTML = data.items.length ? data.items.map(item => `<button type="button" class="candidate-item" data-candidate-id="${item.id}" title="${escapeHtml(candidateLabel(item.question))}"><span class="candidate-question">${escapeHtml(candidateLabel(item.question))}</span><span class="candidate-meta"><b class="candidate-status status-${escapeHtml(item.status)}">${escapeHtml(statusNames[item.status] || item.status)}</b><span>${item.node_count} 节点 · ${item.edge_count} 关系</span></span></button>`).join('') : '<span class="muted">暂无符合条件的候选图谱</span>'; document.querySelectorAll('.candidate-item').forEach(item => item.addEventListener('click', () => loadCandidate(item.dataset.candidateId))); } catch (error) { $('candidateList').innerHTML = '<span class="muted">候选记录暂不可用</span>'; } }
async function validateAndSaveGraph() {
  if (!activeCandidateId) return;
  if (window.MathGraphEvidenceReview?.hasPending()) { window.MathGraphEvidenceReview.open(); showMessage('先逐项核对教材原文，再校验并保存图谱。'); return; }
  const button = $('saveGraphButton');
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 20000);
  button.disabled = true;
  button.textContent = 'AI 校验中…';
  $('graphStatus').textContent = '正在快速校验数学关系（最长 20 秒）';
  try {
    const validationResponse = await fetch(`${API}/ai/graph-candidates/${activeCandidateId}/validate`, { method: 'POST', signal: controller.signal });
    const validation = await validationResponse.json();
    if (!validationResponse.ok) throw new Error(validation.detail || `校验失败（HTTP ${validationResponse.status}）`);
    if (validation.status !== 'validated') throw new Error('AI 判定存在需要复核的数学关系，暂未保存。');
    const localOnly = validation.validation?.semantic_status === 'fallback_local';
    const saveResponse = await fetch(`${API}/ai/graph-candidates/${activeCandidateId}/save`, { method: 'POST', signal: controller.signal });
    const saved = await saveResponse.json();
    if (!saveResponse.ok) throw new Error(saved.detail || '保存失败');
    $('graphStatus').textContent = `${localOnly ? '仅结构校验' : '语义校验'} · 已保存 · 新增 ${saved.created_concepts} 个知识点`;
    button.textContent = '已保存到知识库';
    $('cancelGraphCandidate').classList.add('hidden');
    showMessage(`${localOnly ? 'AI 语义服务暂不可用，本次仅通过本地结构校验' : '图谱已通过 AI 语义校验'}并保存：新增 ${saved.created_concepts} 个知识点、${saved.created_relations} 条关系。数学正确性仍需审核。`);
    loadCandidateHistory();
  } catch (error) {
    button.textContent = '校验并保存';
    $('graphStatus').textContent = error.name === 'AbortError' ? '校验超时 · 请稍后重试' : '待复核';
    showMessage(error.name === 'AbortError' ? 'AI 校验超过 20 秒，已自动取消；候选图谱仍保留，可稍后重试。' : `图谱暂未保存：${error.message}`);
  } finally {
    window.clearTimeout(timeout);
    button.disabled = false;
  }
}
async function analyzeProof(event) {
  event.preventDefault();
  const question = $('proofQuestion').value.trim(), proof = $('proofDraft').value.trim();
  if (!question || !proof) return;
  clearMessage();
  $('proofButton').disabled = true;
  $('proofButton').innerHTML = '审查中…';
  $('proofResult').classList.remove('empty-state');
  $('proofResult').innerHTML = '<div class="proof-loading">正在逐步核对证明链与依赖关系…</div>';
  const runLean = Boolean($('proofRunLean')?.checked);
  const body = {
    question,
    proof,
    persist_claims: true,
    run_lean_review: runLean,
    lean_template_id: $('proofLeanTemplate')?.value || null,
    formal_statement: $('proofFormalStatement')?.value.trim() || null,
    formal_imports: $('proofFormalImports')?.value.trim() || '',
    lean_mode: $('proofLeanMode')?.value || 'auto',
  };
  try {
    const response = await fetch(`${API}/ai/proof-analyze`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '请求失败');
    renderProof(data);
  } catch (error) {
    showMessage(`证明审查暂不可用：${error.message}`);
    $('proofResult').innerHTML = '<div class="empty-state">请检查后端服务或稍后重试。</div>';
  } finally {
    $('proofButton').disabled = false;
    $('proofButton').innerHTML = '检查证明 <span>→</span>';
  }
}
$('proofLeanConfig')?.addEventListener('toggle', () => {
  if ($('proofLeanConfig').open) {
    ensureProofLeanTemplates();
    mountLeanToolbar($('proofLeanToolbar'), $('proofDraft'));
    window.LeanStudio?.mountLiveInfoview?.({
      host: $('proofLeanInfoviewHost'),
      textarea: $('proofDraft'),
      getSignature: () => $('proofFormalStatement')?.value || '',
      getImports: () => $('proofFormalImports')?.value || '',
      getQuestion: () => $('proofQuestion')?.value || '',
    });
    window.LeanStudio?.mountMathlibSearch?.({
      host: $('proofMathlibSearchHost'),
      textarea: $('proofDraft'),
      getImportsEl: () => $('proofFormalImports'),
    });
  }
});
$('proofLeanTemplate')?.addEventListener('change', () => {
  const tmpl = proofLeanTemplates.find(t => t.id === $('proofLeanTemplate').value);
  if (tmpl && $('proofFormalStatement')) {
    $('proofFormalStatement').value = tmpl.formal_statement;
    if ($('proofFormalImports')) $('proofFormalImports').value = tmpl.imports || '';
  }
});
$('proofLoadTemplateBtn')?.addEventListener('click', async () => {
  await ensureProofLeanTemplates();
  const sel = $('proofLeanTemplate');
  const tmpl = proofLeanTemplates.find(t => t.id === sel?.value) || proofLeanTemplates[0];
  if (!tmpl) return;
  if (sel) sel.value = tmpl.id;
  if ($('proofQuestion')) $('proofQuestion').value = tmpl.statement_zh;
  if ($('proofDraft')) $('proofDraft').value = tmpl.reference_proof_body;
  if ($('proofFormalStatement')) $('proofFormalStatement').value = tmpl.formal_statement;
  if ($('proofFormalImports')) $('proofFormalImports').value = tmpl.imports || '';
  if ($('proofRunLean')) $('proofRunLean').checked = true;
});
$('proofLeanDraftSigBtn')?.addEventListener('click', async () => {
  const q = $('proofQuestion')?.value.trim();
  const note = $('proofLeanDraftNote');
  if (!q) { showMessage('请先在上方填写题目陈述，再让 AI 起草 Lean 4 签名。'); return; }
  const btn = $('proofLeanDraftSigBtn');
  btn.disabled = true;
  btn.textContent = '起草中…';
  try {
    const res = await fetch(`${API}/ai/tools/lean-draft-signature`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: q, imports: $('proofFormalImports')?.value.trim() || '' }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || '起草失败');
    if ($('proofFormalStatement') && data.formal_statement) $('proofFormalStatement').value = data.formal_statement;
    if ($('proofFormalImports') && data.imports && !$('proofFormalImports').value.trim()) $('proofFormalImports').value = data.imports;
    if (note) {
      note.hidden = false;
      note.textContent = `${data.signature_checked ? '语法预检通过 ✓' : `语法预检未通过：${data.signature_check_note || ''}`} · 中文回译：${data.backtranslation_zh || '—'}（${data.warning || '请核对等价性后锁定'}）`;
    }
  } catch (err) {
    if (note) { note.hidden = false; note.textContent = `起草失败：${err.message}`; }
  } finally {
    btn.disabled = false;
    btn.textContent = 'AI 起草锁定签名';
  }
});
$('proofLeanSkeletonBtn')?.addEventListener('click', async () => {
  const stmt = $('proofFormalStatement')?.value.trim();
  if (!stmt) { showMessage('请先选择模板或填写锁定的 Lean 4 签名头。'); return; }
  try {
    const res = await fetch(`${API}/ai/tools/lean-skeleton`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ formal_statement: stmt, imports: $('proofFormalImports')?.value.trim() || '' }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || '骨架生成失败');
    if ($('proofDraft')) $('proofDraft').value = data.skeleton || '';
    if ($('proofLeanMode')) $('proofLeanMode').value = 'lean';
    showMessage(`已生成分步证明骨架：${(data.tips_zh || []).join(' ')}`);
  } catch (err) {
    showMessage(`生成骨架失败：${err.message}`);
  }
});
$('proofLeanDryRunBtn')?.addEventListener('click', async () => {
  const proof = $('proofDraft')?.value.trim();
  const stmt = $('proofFormalStatement')?.value.trim();
  const tmplId = $('proofLeanTemplate')?.value || null;
  if (!proof || (!stmt && !tmplId)) { showMessage('请填写证明体并选择模板或输入锁定 Lean 4 签名。'); return; }
  const btn = $('proofLeanDryRunBtn');
  btn.disabled = true;
  btn.textContent = '预检中…';
  try {
    const res = await fetch(`${API}/ai/tools/lean-review`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question: $('proofQuestion')?.value.trim() || '',
        proof,
        template_id: tmplId,
        formal_statement: stmt || null,
        formal_imports: $('proofFormalImports')?.value.trim() || '',
        mode: $('proofLeanMode')?.value || 'auto',
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || '预检失败');
    $('proofResult').classList.remove('empty-state');
    $('proofResult').innerHTML = renderLeanReviewCard(data, 'proofLeanResult');
  } catch (err) {
    showMessage(`Lean 即时预检失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '仅跑 Lean 即时预检';
  }
});
function ensureConceptSearch() {
  if ($('conceptSearch')) return;
  const tools = $('graph').querySelector('.graph-tools');
  const search = document.createElement('div');
  search.className = 'concept-search';
  search.innerHTML = '<input id="conceptSearch" type="search" placeholder="查询已有知识点" aria-label="查询已有知识点"><button type="button" id="conceptSearchButton">查询网络</button><button type="button" id="conceptSearchReset" class="concept-search-reset" hidden>返回全图</button><div id="conceptSearchResults" class="concept-search-results" role="listbox"></div>';
  tools?.parentElement?.insertAdjacentElement('afterend', search);
  const input = $('conceptSearch');
  const results = $('conceptSearchResults');
  const resetBtn = $('conceptSearchReset');
  const runSearch = async () => {
    const query = input.value.trim();
    results.innerHTML = '<span>查询中…</span>';
    try {
      const response = await fetch(`${API}/concepts/search?q=${encodeURIComponent(query)}&limit=12`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '查询失败');
      results.innerHTML = data.items.length ? data.items.map(item => `<button type="button" role="option" data-concept-id="${item.id}"><b>${escapeHtml(item.name)}</b><small>${escapeHtml(item.field || '数学知识')} · ${escapeHtml(item.type || 'concept')}</small></button>`).join('') : '<span>数据库中暂无匹配知识点</span>';
      results.querySelectorAll('[data-concept-id]').forEach(button => button.addEventListener('click', async () => {
        try {
          const networkResponse = await fetch(`${API}/concepts/${button.dataset.conceptId}/network`);
          const network = await networkResponse.json();
          if (!networkResponse.ok) throw new Error(network.detail || '网络读取失败');
          const conceptLabel = button.querySelector('b').textContent;
          const loadedStatus = `已加载：${conceptLabel} · ${network.nodes.length} 个节点`;
          renderGraph(network);
          $('graphStatus').textContent = loadedStatus;
          queueMicrotask(() => { $('graphStatus').textContent = loadedStatus; });
          if (resetBtn) resetBtn.hidden = false;
          results.classList.remove('is-visible');
          showMessage(`已从数据库加载“${conceptLabel}”的已有知识网络。`);
        } catch (error) { showMessage(`知识网络加载失败：${error.message}`); }
      }));
      results.classList.add('is-visible');
    } catch (error) { results.innerHTML = '<span>知识库查询暂不可用</span>'; results.classList.add('is-visible'); }
  };
  $('conceptSearchButton').addEventListener('click', runSearch);
  resetBtn?.addEventListener('click', () => {
    input.value = '';
    resetBtn.hidden = true;
    results.classList.remove('is-visible');
    loadGraph();
  });
  input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); runSearch(); } });
  document.addEventListener('click', event => { if (!search.contains(event.target)) results.classList.remove('is-visible'); });
}

async function loadGraph() { $('graphStatus').textContent = '加载中'; const resetBtn = $('conceptSearchReset'); if (resetBtn) resetBtn.hidden = true; if (!activeGraphContext.nodes.length) $('graphCanvas').innerHTML = '<div class="glass-skeleton-list" style="padding:24px;"><div class="glass-skeleton is-tall"></div><div class="glass-skeleton"></div><div class="glass-skeleton"></div></div>'; try { const response = await fetch(`${API}/concepts/graph`); if (!response.ok) throw Error('图谱请求失败'); renderGraph(await response.json()); } catch (error) { $('graphStatus').textContent = '暂不可用'; $('graphCanvas').innerHTML = '<div class="empty-state">请先启动后端服务</div>'; } }
function graphHash(value) { return [...String(value)].reduce((hash, char) => ((hash << 5) - hash + char.charCodeAt(0)) | 0, 0) >>> 0; }

async function loadCandidateStats() {
  const filter = $('candidateStatusFilter');
  if (!filter) return;
  let summary = $('candidateStats');
  if (!summary) {
    summary = document.createElement('div');
    summary.id = 'candidateStats';
    summary.className = 'candidate-summary';
    filter.parentElement?.insertBefore(summary, filter.parentElement.firstChild);
  }
  try {
    const response = await fetch(`${API}/ai/graph-candidates/stats`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '统计读取失败');
    const counts = data.by_status || {};
    summary.textContent = `待审核 ${counts.pending || 0} · 需复核 ${counts.needs_review || 0} · 已保存 ${counts.saved || 0} · 已取消 ${counts.cancelled || 0} · 共 ${data.total || 0}`;
  } catch (error) {
    summary.textContent = '候选统计暂不可用';
  }
}

function showFormulaFixes(fixes) { let panel = $('formulaFixes'); if (!fixes || !fixes.length) { if (panel) panel.remove(); return; } if (!panel) { panel = document.createElement('details'); panel.id = 'formulaFixes'; panel.className = 'formula-fixes'; $('answer').prepend(panel); } panel.innerHTML = `<summary>公式已自动修复（${fixes.length} 处）</summary><div>${fixes.map(fix => `<span>${escapeHtml(fix)}</span>`).join('')}</div>`; }

function ensureBatchAuditButton() {
  if ($('batchValidateCandidates')) return;
  const filter = $('candidateStatusFilter');
  if (!filter) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.id = 'batchValidateCandidates';
  button.className = 'batch-audit-button';
  button.textContent = '批量校验当前列表';
  button.addEventListener('click', batchValidateCandidates);
  filter.parentElement?.appendChild(button);
  const saveButton = button.cloneNode(false);
  saveButton.id = 'batchSaveCandidates';
  saveButton.textContent = '预览并保存已校验';
  saveButton.addEventListener('click', batchSaveCandidates);
  filter.parentElement?.appendChild(saveButton);
}

async function batchValidateCandidates() {
  const ids = [...document.querySelectorAll('.candidate-item')].map(item => Number(item.dataset.candidateId)).filter(Number.isInteger);
  if (!ids.length) { showMessage('当前没有可批量校验的候选图谱。'); return; }
  const button = $('batchValidateCandidates');
  button.disabled = true;
  button.textContent = '批量校验中…';
  try {
    const response = await fetch(`${API}/ai/graph-candidates/batch-validate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ candidate_ids: ids }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '批量校验失败');
    const summary = Object.entries(data.summary || {}).map(([status, count]) => `${status}: ${count}`).join(' · ');
    showMessage(`批量校验完成：${summary || '无结果'}`);
    await loadCandidateStats();
    await loadCandidateHistory();
  } catch (error) {
    showMessage(`批量校验失败：${error.message}`);
  } finally {
    button.disabled = false;
    button.textContent = '批量校验当前列表';
  }
}

async function batchSaveCandidates() {
  const ids = [...document.querySelectorAll('.candidate-item')].map(item => Number(item.dataset.candidateId)).filter(Number.isInteger);
  if (!ids.length) { showMessage('当前没有候选图谱可保存。'); return; }
  const button = $('batchSaveCandidates');
  button.disabled = true;
  button.textContent = '读取保存预览…';
  try {
    const previewResponse = await fetch(`${API}/ai/graph-candidates/batch-save-preview`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ candidate_ids: ids }) });
    const preview = await previewResponse.json();
    if (!previewResponse.ok) throw new Error(preview.detail || '预览失败');
    const validated = (preview.items || []).filter(item => item.status === 'validated');
    if (!validated.length) throw new Error('当前列表没有已通过校验的候选图谱。');
    const confirmed = window.MathDialog
      ? await window.MathDialog.confirm({ title: '批量保存已校验图谱', message: `将保存 ${validated.length} 张图谱，新增约 ${preview.summary?.new_concepts || 0} 个知识点。是否继续？`, confirmText: '确认保存' })
      : window.confirm(`将保存 ${validated.length} 张图谱，新增约 ${preview.summary?.new_concepts || 0} 个知识点。是否继续？`);
    if (!confirmed) return;
    button.textContent = '批量保存中…';
    const response = await fetch(`${API}/ai/graph-candidates/batch-save`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ candidate_ids: validated.map(item => item.candidate_id) }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '批量保存失败');
    showMessage(`批量保存完成：新增 ${data.summary.created_concepts} 个知识点、${data.summary.created_relations} 条关系。`);
    await loadCandidateStats();
    await loadCandidateHistory();
  } catch (error) {
    showMessage(`批量保存未完成：${error.message}`);
  } finally {
    button.disabled = false;
    button.textContent = '预览并保存已校验';
  }
}

function renderGraph(graph) {
  const nodes = (graph.nodes || []), edges = (graph.edges || graph.relations || []).map(edge => ({ ...edge, source: typeof edge.source === 'object' ? edge.source.id : edge.source, target: typeof edge.target === 'object' ? edge.target.id : edge.target }));
  activeGraphContext = { nodes, edges };
  if (!nodes.length) { window.MathGraphRenderer?.clear();$('graphStatus').textContent = '暂无节点'; $('graphCanvas').innerHTML = '<div class="graph-empty"><span aria-hidden="true">◎</span><strong>关系尚未成形</strong><p>检索已有知识点，或从一次对话生成候选图谱。</p></div>'; window.GraphExplorer?.refresh(); return; }
  window.MathGraphRenderer.render({nodes,edges},typeColor);
  window.GraphExplorer?.refresh();
  $('graphStatus').textContent = `${nodes.length} 个节点 · ${edges.length} 条关系`;
  $('legend').innerHTML = '<span class="legend-concept">概念</span><span class="legend-theorem">定理</span><span class="legend-property">性质</span><span class="legend-method">方法</span><em>点击节点查看知识卡片</em>';
}

let graphWasCompact = window.matchMedia('(max-width: 540px)').matches;
window.addEventListener('resize', () => {
  const compact = window.matchMedia('(max-width: 540px)').matches;
  if (compact === graphWasCompact) return;
  graphWasCompact = compact;
  if (activeGraphContext.nodes.length) renderGraph(activeGraphContext);
});

function highlightConversationMessages(conceptName) {
  const needle = String(conceptName || '').trim().toLocaleLowerCase();
  const messages = [...document.querySelectorAll('#chatTimeline .chat-message')];
  messages.forEach(message => message.classList.remove('is-source-message'));
  if (!needle) return;
  const matches = messages.filter(message => (message.querySelector('.chat-bubble')?.textContent || '').toLocaleLowerCase().includes(needle));
  matches.forEach(message => message.classList.add('is-source-message'));
  matches[0]?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

function conversationMatches(conceptName) {
  const needle = String(conceptName || '').trim().toLocaleLowerCase();
  if (!needle) return [];
  return [...document.querySelectorAll('#chatTimeline .chat-message')].filter(message => (message.querySelector('.chat-bubble')?.textContent || '').toLocaleLowerCase().includes(needle));
}


$('askForm').addEventListener('submit', ask);
ensureAskCancelButton();
ensureAnswerFeedback();
$('generateGraphButton').addEventListener('click', generateRelatedGraph);
$('saveGraphButton').addEventListener('click', validateAndSaveGraph);
$('cancelGraphCandidate').addEventListener('click', toggleGraphCandidate);
$('applyGraphEdit').addEventListener('click', applyGraphEdit);
$('graphHistory').addEventListener('toggle', () => { if ($('graphHistory').open) { loadCandidateStats(); loadCandidateHistory(); } });
$('candidateStatusFilter').addEventListener('change', loadCandidateHistory);
$('proofForm').addEventListener('submit', analyzeProof);
$('refreshGraph').addEventListener('click', loadGraph);
ensureBatchAuditButton();
loadGraph();
loadCandidateStats();
loadCandidateHistory();
ensureConceptSearch();

// 统一将本次问答的追踪 ID 放入查询面板，便于故障后立即定位。
const originalAsk = ask;
const originalRequestAskStream = requestAskStream;
requestAskStream = async function (...args) {
  const result = await originalRequestAskStream(...args);
  lastAskResult = result;
  if (result?.request_id) $('answer').dataset.requestId = result.request_id;
  showFormulaFixes(result?.formula_fixes);
  return result;
};
ask = async function (event) {
  await originalAsk(event);
  if (lastAskResult?.quality_retry_job?.id) pollAnswerRetry(lastAskResult.quality_retry_job.id);
  const answer = $('answer');
  const requestId = answer.dataset.requestId;
  if (requestId && $('traceRequestId')) { $('traceRequestId').value = requestId; $('tracePanel').open = true; lookupRequestTrace(); }
};
$('askForm').removeEventListener('submit', originalAsk);
$('askForm').addEventListener('submit', ask);

// Conversation workspace: the legacy /ai/ask flow remains available, while the
// primary UI writes each turn to a durable context-aware conversation.
let activeConversationId = Number(localStorage.getItem('math-agent-conversation-id')) || null;
let conversationSwitchBusy = false;
function setConversationSwitchBusy(busy) {
  conversationSwitchBusy = busy;
  ['newConversation', 'askButton', 'renameConversation', 'deleteConversation'].forEach(id => { $(id).disabled = busy || Boolean(askController); });
}


const welcomeMarkup = `<div class="chat-welcome"><div class="chat-welcome-top"><img class="welcome-logo" src="./brand-logo.png?v=4" alt="" width="54" height="54" aria-hidden="true" /><div class="chat-welcome-content"><b>从一个数学问题开始</b><p>对话会保存定义、条件与推导步骤；你可以继续追问任意一步，或切换至提示与证明审查模式。</p></div></div><div class="chat-welcome-content"><div class="prompt-gallery" aria-label="示例数学问题"><button type="button" data-example-prompt="证明连续映射把紧集映为紧集。"><small>01 · 拓扑</small><strong>连续映射如何保紧？</strong><em>展开证明 →</em></button><button type="button" data-example-prompt="为什么一致收敛的连续函数列，其极限函数仍连续？"><small>02 · 分析</small><strong>一致收敛为何保连续？</strong><em>梳理条件 →</em></button><button type="button" data-example-prompt="特征值相同的两个矩阵一定相似吗？请给出证明或反例。"><small>03 · 代数</small><strong>同特征值矩阵一定相似吗？</strong><em>寻找反例 →</em></button></div></div></div>`;

const messageStore = new Map();
let inspectedMessageId = null;

function sourceBadgeInfo(meta = {}) {
  if (meta.cache_hit) return { text: '缓存命中', cls: 'is-deepseek' };
  if (meta.teaching_mode === 'hint' || meta.answer_source === 'tutor_hint' || meta.answer_source === 'local_hint') {
    return { text: meta.answer_source === 'local_hint' ? '本地启发提示' : '启发提示', cls: 'is-hint' };
  }
  const src = meta.answer_source || '';
  if (src === 'symbolic_math_guided') return { text: 'SymPy 验算 · 分步推导', cls: 'is-tool' };
  if (src === 'symbolic_math_tool') return { text: 'SymPy 符号验算', cls: 'is-tool' };
  if (src === 'exact_calculus_tool' || src === 'exact_tool') return { text: '精确符号计算', cls: 'is-tool' };
  if (src === 'polynomial_identity_tool') return { text: '多项式恒等式工具', cls: 'is-tool' };
  if (src === 'tool_boundary') return { text: '工具边界说明', cls: 'is-boundary' };
  if (src === 'local_fallback') return { text: '本地数学兜底', cls: 'is-fallback' };
  if (src === 'backup_model') return { text: '备用模型', cls: 'is-deepseek' };
  if (meta.deep_thinking) return { text: 'DeepSeek · 深度思考', cls: 'is-thinking' };
  return { text: 'DeepSeek', cls: 'is-deepseek' };
}

function isTimelineNearBottom() {
  const timeline = $('chatTimeline');
  if (!timeline) return true;
  return (timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight) < 130;
}

function scrollTimelineToBottom(force = false) {
  const timeline = $('chatTimeline');
  if (!timeline) return;
  if (force || isTimelineNearBottom()) timeline.scrollTop = timeline.scrollHeight;
}

function markInspectedElement(element) {
  document.querySelectorAll('#chatTimeline .chat-message.is-inspected').forEach(node => node.classList.remove('is-inspected'));
  if (element) {
    element.classList.add('is-inspected');
    inspectedMessageId = element.dataset.messageId || null;
  } else {
    inspectedMessageId = null;
  }
}

function syncInspectorWithAssistant(message, element = null) {
  if (!message) return;
  const metadata = message.metadata || {};
  lastAskResult = {
    answer: message.content,
    answer_id: message.answer_id,
    request_id: message.request_id,
    ...metadata,
  };
  renderAnswer(message.content);
  renderKnowledgeSources(metadata.knowledge_sources || []);
  renderAgentEvidence(metadata.agent_tool_evidence || []);
  renderAgentTaskEvents(message.request_id);
  showFormulaFixes(metadata.formula_fixes || []);
  renderConcepts(metadata.concepts || []);
  if (metadata.knowledge_graph && window.MathWorkspace?.view !== 'graph') renderGraph(metadata.knowledge_graph);
  const badge = sourceBadgeInfo(metadata);
  const score = metadata.answer_quality?.completeness_score ?? metadata.answer_quality?.score;
  const controlled = ['tool_boundary', 'exact_calculus_tool', 'symbolic_math_tool', 'polynomial_identity_tool', 'exact_tool'].includes(metadata.answer_source) || metadata.teaching_mode === 'hint';
  $('answerStatus').textContent = badge.text + (controlled || score == null ? '' : ` · 完整度 ${Math.round(score * 100)}%`);
  if (element) markInspectedElement(element);
}

function inspectAssistantMessage(message, element = null) {
  if (!message) return;
  if (document.body.classList.contains('inspector-collapsed')) $('toggleInspector')?.click();
  syncInspectorWithAssistant(message, element);
  document.querySelector('#responseWorkspace')?.scrollTo({ top: 0, behavior: 'smooth' });
}

async function saveMessageAsNote(message, triggerButton = null) {
  if (!message?.answer_id) {
    showMessage('该条消息暂未生成可保存的回答记录。');
    return;
  }
  if (triggerButton) triggerButton.disabled = true;
  try {
    const course = message.metadata?.knowledge_sources?.[0]?.course || '未分课程';
    const response = await fetch(`${API}/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answer_id: message.answer_id, course }),
    });
    const item = await response.json();
    if (!response.ok) throw new Error(item.detail || '保存笔记失败');
    if (triggerButton) triggerButton.textContent = '已存笔记';
    window.MathNotes?.load?.();
    showMessage(`已将本条解答保存到学习笔记「${item.title || '新笔记'}」`);
  } catch (error) {
    if (triggerButton) triggerButton.disabled = false;
    showMessage(`保存笔记失败：${error.message}`);
  }
}

function buildReasoningBlock(text, open = false, streaming = false) {
  const details = document.createElement('details');
  details.className = `msg-reasoning${streaming ? ' is-streaming' : ''}`;
  details.open = Boolean(open);
  const summary = document.createElement('summary');
  summary.textContent = streaming ? '深度思考过程（实时推理中）' : '深度思考过程';
  const body = document.createElement('div');
  body.className = 'msg-reasoning-body';
  body.textContent = text || '';
  details.append(summary, body);
  return details;
}

function decorateAssistantMessage(item, message) {
  const metadata = message.metadata || {};
  item.dataset.rawContent = message.content || '';
  if (message.answer_id) item.dataset.answerId = String(message.answer_id);
  if (message.request_id) item.dataset.requestId = String(message.request_id);
  if (message.id) messageStore.set(String(message.id), message);

  if (metadata.reasoning_content && !item.querySelector('.msg-reasoning')) {
    const bubble = item.querySelector('.chat-bubble');
    if (bubble) item.insertBefore(buildReasoningBlock(metadata.reasoning_content, false, false), bubble);
  }

  item.querySelector('.chat-message-meta')?.remove();
  item.querySelector('.chat-message-footer')?.remove();
  const footer = document.createElement('div');
  footer.className = 'chat-message-footer';

  const metaGroup = document.createElement('div');
  metaGroup.className = 'chat-message-footer-meta';
  const badge = sourceBadgeInfo(metadata);
  const pill = document.createElement('span');
  pill.className = `source-badge ${badge.cls}`;
  pill.textContent = badge.text;
  metaGroup.appendChild(pill);

  if (metadata.generation_elapsed_seconds != null) {
    const elapsed = document.createElement('span');
    elapsed.className = 'msg-elapsed';
    elapsed.textContent = `${Number(metadata.generation_elapsed_seconds).toFixed(1)}s`;
    metaGroup.appendChild(elapsed);
  }

  const score = metadata.answer_quality?.completeness_score ?? metadata.answer_quality?.score;
  const controlled = ['tool_boundary', 'exact_calculus_tool', 'symbolic_math_tool', 'polynomial_identity_tool', 'exact_tool'].includes(metadata.answer_source) || metadata.teaching_mode === 'hint';
  if (!controlled && score != null) {
    const qSpan = document.createElement('span');
    qSpan.className = 'msg-quality';
    qSpan.textContent = `完整度 ${Math.round(score * 100)}%`;
    metaGroup.appendChild(qSpan);
  }

  const timeText = conversationTime(message.created_at);
  if (timeText) {
    const timeSpan = document.createElement('span');
    timeSpan.className = 'msg-time';
    timeSpan.textContent = timeText;
    metaGroup.appendChild(timeSpan);
  }

  const footerActions = document.createElement('div');
  footerActions.className = 'chat-message-footer-actions';
  const inspectBtn = document.createElement('button');
  inspectBtn.type = 'button';
  inspectBtn.className = 'msg-footer-btn';
  inspectBtn.textContent = '查看依据';
  inspectBtn.addEventListener('click', () => inspectAssistantMessage(message, item));
  footerActions.appendChild(inspectBtn);

  if (metadata.answer_source === 'symbolic_math_tool') {
    const deriveBtn = document.createElement('button');
    deriveBtn.type = 'button';
    deriveBtn.className = 'msg-footer-btn is-accent';
    deriveBtn.textContent = '展开分步推导 ↗';
    deriveBtn.title = '锁定当前 SymPy 精确结论，让 DeepSeek 展开详细推导步骤与直观解释';
    deriveBtn.addEventListener('click', () => {
      if (askController) return;
      let prevUser = item.previousElementSibling;
      while (prevUser && !prevUser.classList.contains('user')) prevUser = prevUser.previousElementSibling;
      const origQ = (prevUser?.dataset?.rawContent || metadata.question || '').trim();
      if (!origQ) { showMessage('未找到对应的原题目。'); return; }
      conversationAsk(null, { overrideQuestion: origQ, explainWithModel: true });
    });
    footerActions.appendChild(deriveBtn);
  }

  if (message.answer_id) {
    const saveBtn = document.createElement('button');
    saveBtn.type = 'button';
    saveBtn.className = 'msg-footer-btn';
    saveBtn.textContent = '存为笔记';
    saveBtn.addEventListener('click', () => saveMessageAsNote(message, saveBtn));
    footerActions.appendChild(saveBtn);
  }

  footer.append(metaGroup, footerActions);
  item.appendChild(footer);
}

function attachUserMessageActions(item, message) {
  item.dataset.rawContent = message.content || '';
  if (message.id) messageStore.set(String(message.id), message);
  item.querySelector('.user-msg-actions')?.remove();
  const bar = document.createElement('div');
  bar.className = 'user-msg-actions';

  if (message.id) {
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.textContent = '编辑重发';
    editBtn.addEventListener('click', () => openInlineUserEdit(item));
    bar.appendChild(editBtn);
  }
  const copyBtn = document.createElement('button');
  copyBtn.type = 'button';
  copyBtn.textContent = '复制';
  copyBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(item.dataset.rawContent || '');
      copyBtn.textContent = '已复制';
      setTimeout(() => { copyBtn.textContent = '复制'; }, 1400);
    } catch (_) {
      showMessage('复制失败，请手动选中复制。');
    }
  });
  bar.appendChild(copyBtn);
  item.appendChild(bar);
}

function removeFollowingMessages(element) {
  let cursor = element?.nextElementSibling;
  while (cursor) {
    const next = cursor.nextElementSibling;
    if (cursor.dataset?.messageId) messageStore.delete(cursor.dataset.messageId);
    cursor.remove();
    cursor = next;
  }
}

function openInlineUserEdit(userEl) {
  if (!userEl || askController || conversationSwitchBusy) return;
  if (userEl.querySelector('.user-edit-box')) return;
  const bubble = userEl.querySelector('.chat-bubble');
  const actions = userEl.querySelector('.user-msg-actions');
  if (!bubble) return;
  const originalText = userEl.dataset.rawContent || bubble.textContent || '';
  bubble.hidden = true;
  if (actions) actions.hidden = true;

  const box = document.createElement('div');
  box.className = 'user-edit-box';
  const textarea = document.createElement('textarea');
  textarea.value = originalText;
  textarea.rows = Math.min(6, Math.max(2, originalText.split('\n').length));
  textarea.setAttribute('aria-label', '编辑提问内容');
  const btnRow = document.createElement('div');
  btnRow.className = 'user-edit-actions';
  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'user-edit-cancel';
  cancelBtn.textContent = '取消';
  const submitBtn = document.createElement('button');
  submitBtn.type = 'button';
  submitBtn.className = 'user-edit-submit';
  submitBtn.textContent = '保存并重新生成';
  btnRow.append(cancelBtn, submitBtn);
  box.append(textarea, btnRow);
  userEl.appendChild(box);
  textarea.focus();

  const restore = () => {
    box.remove();
    bubble.hidden = false;
    if (actions) actions.hidden = false;
  };
  cancelBtn.addEventListener('click', restore);
  textarea.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      event.preventDefault();
      submitBtn.click();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      restore();
    }
  });
  submitBtn.addEventListener('click', () => {
    const nextText = textarea.value.trim();
    if (!nextText) return;
    restore();
    const messageId = Number(userEl.dataset.messageId);
    removeFollowingMessages(userEl);
    conversationAsk(null, { editMessageId: messageId, overrideQuestion: nextText });
  });
}

function regenerateFromAssistant(assistantEl) {
  if (!assistantEl || askController || conversationSwitchBusy) return;
  let cursor = assistantEl.previousElementSibling;
  while (cursor && !cursor.classList.contains('user')) cursor = cursor.previousElementSibling;
  if (!cursor) {
    showMessage('未找到对应的提问，请重新输入。');
    return;
  }
  const userId = Number(cursor.dataset.messageId) || null;
  const userText = (cursor.dataset.rawContent || cursor.querySelector('.chat-bubble')?.textContent || '').trim();
  if (!userText) return;
  removeFollowingMessages(cursor);
  conversationAsk(null, { retryUserMessageId: userId, overrideQuestion: userText });
}

window.MathChat = { regenerateFromAssistant, openInlineUserEdit, inspectAssistantMessage, saveMessageAsNote };

$('chatTimeline').addEventListener('click', (event) => {
  const example = event.target.closest('[data-example-prompt]');
  if (!example) return;
  $('question').value = example.dataset.examplePrompt;
  $('question').focus();
});

function conversationTime(value) {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' });
}

function appendChatMessage(message, pending = false, insertBeforeEl = null) {
  const timeline = $('chatTimeline');
  if (!timeline) return null;
  timeline.querySelector('.chat-welcome')?.remove();
  const item = document.createElement('article');
  item.className = `chat-message ${message.role === 'user' ? 'user' : 'assistant'}${pending ? ' pending' : ''}`;
  item.dataset.messageId = message.id || '';
  item.dataset.rawContent = message.content || '';
  const label = document.createElement('span');
  label.className = 'chat-message-label';
  label.textContent = message.role === 'user' ? 'YOU' : 'MATH AGENT';
  const bubble = document.createElement('div');
  bubble.className = 'chat-bubble';
  bubble.innerHTML = renderChatMarkdown(message.content || '');
  item.append(label, bubble);
  if (!pending) {
    if (message.role === 'user') attachUserMessageActions(item, message);
    else decorateAssistantMessage(item, message);
  }
  if (insertBeforeEl && insertBeforeEl.parentElement === timeline) {
    timeline.insertBefore(item, insertBeforeEl);
  } else {
    timeline.appendChild(item);
  }
  scrollTimelineToBottom(pending || message.role === 'user');
  if (!pending && message.role !== 'user') typesetMath(bubble);
  return item;
}

function renderConversation(data) {
  messageStore.clear();
  inspectedMessageId = null;
  $('chatTimeline').replaceChildren();
  $('conversationTitle').textContent = data.conversation.title || '新的数学对话';
  const messages = data.messages || [];
  window.MathContextPin?.loadFromConversation(data.context || null, data.conversation?.id);
  restoreConversationAnswer(messages);
  window.MathWorkspace?.restoreContext(messages);
  if (!messages.length) {
    $('chatTimeline').innerHTML = welcomeMarkup;
    window.MathStudioUI?.syncBrandLogos?.();
    return;
  }
  messages.forEach(message => appendChatMessage(message));
  const lastInspected = [...document.querySelectorAll('#chatTimeline .chat-message.assistant')].reverse().find(el => el.dataset.answerId);
  if (lastInspected) markInspectedElement(lastInspected);
}

function clearRestoredAnswer() {
  lastAskResult = null;
  syncAnswerFeedback();
  $('answer').classList.add('empty-state');
  $('answer').textContent = '你的数学解答会显示在这里。';
  $('answerStatus').textContent = '等待提问';
  ['answerSources', 'agentEvidence', 'agentTaskEvents', 'formulaFixes', 'mathRenderError', 'answerStepEvidence'].forEach(id => $(id)?.remove());
  document.querySelectorAll('.math-render-error').forEach(panel => panel.remove());
  renderConcepts([]);
}

function restoreConversationAnswer(messages) {
  const assistant = [...messages].reverse().find(message => message.role === 'assistant' && message.answer_id);
  if (!assistant) {
    clearRestoredAnswer();
    return;
  }
  syncInspectorWithAssistant(assistant);
  const metadata = assistant.metadata || {};
  $('answerStatus').textContent = '已恢复历史回答 · ' + (metadata.answer_source === 'exact_calculus_tool' ? '受限多项式精确计算' : metadata.teaching_mode === 'hint' ? '教学提示' : sourceBadgeInfo(metadata).text);
}

let conversationSearchQuery = '';
async function loadConversationList(queryOverride = null) {
  const list = $('conversationList');
  if (queryOverride !== null) conversationSearchQuery = queryOverride;
  try {
    const qs = conversationSearchQuery.trim() ? `?q=${encodeURIComponent(conversationSearchQuery.trim())}` : '';
    const response = await fetch(`${API}/conversations${qs}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '读取失败');
    const savedItems = (data.items || []).filter(item => Number(item.message_count || 0) > 0);
    const emptyText = conversationSearchQuery.trim() ? '未找到匹配的历史对话' : '还没有保存的对话';
    list.innerHTML = savedItems.map(item => `<button type="button" class="conversation-item ${item.id === activeConversationId ? 'is-active' : ''}" data-conversation-id="${item.id}"><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.topic || `${item.message_count || 0} 条消息`)} · ${conversationTime(item.updated_at)}</small></button>`).join('') || `<span>${emptyText}</span>`;
    list.querySelectorAll('[data-conversation-id]').forEach(button => button.addEventListener('click', () => selectConversation(Number(button.dataset.conversationId))));
  } catch (error) {
    list.innerHTML = '<span>对话服务暂不可用</span>';
  }
}

async function exportActiveConversation() {
  if (!activeConversationId) {
    showMessage('当前还没有可导出的对话。');
    return;
  }
  const hasMsgs = $('chatTimeline')?.querySelector('.chat-message');
  if (!hasMsgs) {
    showMessage('当前对话尚无消息，发送提问后再导出 Markdown。');
    return;
  }
  try {
    const response = await fetch(`${API}/conversations/${activeConversationId}/export`);
    if (!response.ok) throw new Error('导出失败');
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `math-conversation-${activeConversationId}.md`;
    a.click();
    URL.revokeObjectURL(url);
    showMessage('已导出当前对话为 Markdown（含 LaTeX 公式与参考依据）。');
  } catch (error) {
    showMessage(`导出对话失败：${error.message}`);
  }
}

async function selectConversation(conversationId) {
  if (conversationSwitchBusy || askController) return null;
  setConversationSwitchBusy(true);
  try {
    const response = await fetch(`${API}/conversations/${conversationId}`);
    const data = await response.json();
    if (response.status === 404) {
      if (String(activeConversationId) === String(conversationId)) {
        activeConversationId = null;
        localStorage.removeItem('math-agent-conversation-id');
      }
      return false;
    }
    if (!response.ok) throw new Error(data.detail || '读取失败');
    activeConversationId = conversationId;
    localStorage.setItem('math-agent-conversation-id', String(conversationId));
    renderConversation(data);
    await loadConversationList();
    return true;
  } catch (error) { showMessage(`无法打开对话：${error.message}`); return null; }
  finally { setConversationSwitchBusy(false); }
}

async function createConversation() {
  if (conversationSwitchBusy || askController) return;
  setConversationSwitchBusy(true);
  try {
    const response = await fetch(`${API}/conversations`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) });
    const item = await response.json();
    if (!response.ok) throw new Error(item.detail || '创建失败');
    activeConversationId = item.id;
    localStorage.setItem('math-agent-conversation-id', String(item.id));
    renderConversation({ conversation: item, messages: [] });
    await loadConversationList();
    $('question').focus();
  } catch (error) { showMessage(`无法新建对话：${error.message}`); }
  finally { setConversationSwitchBusy(false); }
}

async function ensureConversation() {
  if (activeConversationId) {
    const restored = await selectConversation(activeConversationId);
    if (restored !== false) return;
  }
  await createConversation();
}

async function saveActiveConversationTitle(rawTitle) {
  if (!activeConversationId) return false;
  const trimmed = String(rawTitle || '').trim();
  if (!trimmed || trimmed === $('conversationTitle').textContent.trim()) return false;
  try {
    const response = await fetch(`${API}/conversations/${activeConversationId}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: trimmed }) });
    const item = await response.json();
    if (!response.ok) throw new Error(item.detail || '重命名失败');
    $('conversationTitle').textContent = item.title;
    loadConversationList();
    return true;
  } catch (error) {
    showMessage(error.message);
    return false;
  }
}

async function renameActiveConversation() {
  if (!activeConversationId) return;
  const currentTitle = $('conversationTitle').textContent.trim();
  const title = window.MathDialog
    ? await window.MathDialog.prompt({ title: '重命名数学对话', message: '输入便于回溯的主题名称（也支持双击标题原地编辑）。', defaultValue: currentTitle, placeholder: '例如：紧致性与一致连续推导', maxLength: 100, confirmText: '保存名称' })
    : window.prompt('为这段数学对话命名', currentTitle);
  if (!title?.trim()) return;
  await saveActiveConversationTitle(title);
}

(() => {
  const heading = $('conversationTitle');
  if (!heading) return;
  heading.title = '双击直接重命名对话';
  heading.addEventListener('dblclick', () => {
    if (!activeConversationId || heading.querySelector('input')) return;
    const prev = heading.textContent.trim();
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'inline-title-input';
    input.value = prev;
    input.maxLength = 100;
    input.setAttribute('aria-label', '编辑当前对话标题');
    heading.textContent = '';
    heading.appendChild(input);
    input.focus();
    input.select();
    let done = false;
    const commit = async (save) => {
      if (done) return;
      done = true;
      const next = input.value.trim();
      heading.textContent = save && next ? next : prev;
      if (save && next && next !== prev) {
        const ok = await saveActiveConversationTitle(next);
        if (!ok) heading.textContent = prev;
      }
    };
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); commit(true); }
      else if (event.key === 'Escape') { event.preventDefault(); commit(false); }
    });
    input.addEventListener('blur', () => commit(true));
  });
})();

async function deleteConversationById(id, title = '') {
  if (!id || conversationSwitchBusy || askController) return;
  const msg = `删除${title ? '“' + title + '”' : '这段对话'}及其全部消息？此操作不能撤销。`;
  const ok = window.MathDialog
    ? await window.MathDialog.confirm({ title: '删除对话', message: msg, confirmText: '确认删除', danger: true })
    : window.confirm(msg);
  if (!ok) return;
  setConversationSwitchBusy(true);
  let deletedActive = false;
  try {
    const response = await fetch(`${API}/conversations/${id}`, {method: 'DELETE'});
    if (!response.ok && response.status !== 404) throw new Error('删除失败，请稍后重试');
    deletedActive = Number(activeConversationId) === Number(id);
    if (deletedActive) {
      activeConversationId = null;
      localStorage.removeItem('math-agent-conversation-id');
    }
    await loadConversationList();
  } catch(error) { showMessage(error.message); }
  finally { setConversationSwitchBusy(false); }
  if (deletedActive) await createConversation();
}
async function deleteActiveConversation() {
  await deleteConversationById(activeConversationId, $('conversationTitle').textContent);
}

// Context actions target the clicked history row without switching conversations.
(() => {
  const list = $('conversationList');
  const menu = document.createElement('div');
  menu.id = 'conversationContextMenu';
  menu.className = 'conversation-context-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', '历史对话操作');
  menu.hidden = true;
  menu.innerHTML = '<span class="conversation-context-title"></span><button type="button" role="menuitem">删除此对话</button>';
  document.body.appendChild(menu);
  let target = null;
  function close(restoreFocus = false) {
    menu.hidden = true;
    if (restoreFocus && target?.isConnected) target.focus({preventScroll: true});
  }
  function open(row, x, y) {
    close(); target = row;
    menu.querySelector('span').textContent = row.querySelector('strong')?.textContent || '历史对话';
    menu.querySelector('button').disabled = conversationSwitchBusy || Boolean(askController);
    menu.hidden = false;
    menu.style.left = `${Math.max(8, Math.min(x, innerWidth - menu.offsetWidth - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, innerHeight - menu.offsetHeight - 8))}px`;
    menu.querySelector('button').focus({preventScroll: true});
  }
  list.addEventListener('contextmenu', event => {
    const row = event.target.closest('[data-conversation-id]');
    if (!row) return;
    event.preventDefault(); open(row, event.clientX, event.clientY);
  });
  list.addEventListener('keydown', event => {
    if (event.key !== 'ContextMenu' && !(event.shiftKey && event.key === 'F10')) return;
    const row = event.target.closest('[data-conversation-id]');
    if (!row) return;
    event.preventDefault(); const rect = row.getBoundingClientRect(); open(row, rect.left + 12, rect.bottom);
  });
  menu.querySelector('button').onclick = async () => {
    const row = target;
    close();
    if (row) await deleteConversationById(Number(row.dataset.conversationId), row.querySelector('strong')?.textContent || '');
    if (row?.isConnected) row.focus({preventScroll: true});
  };
  document.addEventListener('pointerdown', event => { if (!menu.contains(event.target)) close(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !menu.hidden) { event.preventDefault(); close(true); } else if (event.key === 'Tab' && !menu.hidden) close(); });
  window.addEventListener('wheel', () => close(), {passive: true});
  window.addEventListener('touchmove', () => close(), {passive: true});
  window.addEventListener('resize', () => close());
  window.addEventListener('blur', () => close());
})();

async function requestConversationStream(question, signal, streamState, options = {}) {
  const deepThinking = $('deepThinkingToggle')?.getAttribute('aria-pressed') === 'true' && window.MathWorkspace?.mode !== 'hint';
  const pinState = window.MathContextPin?.getState?.() || {};
  const payload = {
    content: question,
    teaching_mode: window.MathWorkspace?.mode === 'hint' ? 'hint' : 'explain',
    automatic_verification: Boolean($('agentMode')?.checked),
    deep_thinking: deepThinking,
    include_unreviewed_drafts: Boolean(pinState.include_unreviewed_drafts),
    include_study_notes: pinState.include_study_notes !== false,
    pinned_concept_ids: pinState.pinned_concept_ids || [],
    pinned_chunk_ids: pinState.pinned_chunk_ids || [],
    pinned_note_ids: pinState.pinned_note_ids || [],
  };
  if (options.explainWithModel) {
    payload.explain_with_model = true;
    payload.agent_mode = true;
    payload.automatic_verification = true;
  }
  if (options.retryUserMessageId) payload.retry_user_message_id = options.retryUserMessageId;
  if (options.editMessageId) payload.edit_message_id = options.editMessageId;

  const response = await fetch(`${API}/conversations/${activeConversationId}/messages/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    let detail = '请求失败';
    try { detail = (await response.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }

  const timeline = $('chatTimeline');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let resultPayload = null;
  let renderTimer = 0;
  let lastStreamSettledLen = 0;
  let lastStreamTypesetAt = 0;

  const findBalancedSettledBoundary = (text) => {
    const splitAt = text.lastIndexOf('\n\n');
    if (splitAt <= 0) return 0;
    const prefix = text.slice(0, splitAt);
    const fenceCount = (prefix.match(/```/g) || []).length;
    if (fenceCount % 2 !== 0) return 0;
    const displayDollar = (prefix.match(/\$\$/g) || []).length;
    if (displayDollar % 2 !== 0) return 0;
    const openBracket = (prefix.match(/\\\[/g) || []).length;
    const closeBracket = (prefix.match(/\\\]/g) || []).length;
    if (openBracket !== closeBracket) return 0;
    return splitAt;
  };

  const flushMarkdown = () => {
    renderTimer = 0;
    const bubble = streamState.assistantItem?.querySelector('.chat-bubble');
    if (!bubble) return;
    const boundary = findBalancedSettledBoundary(streamState.rawText);
    const now = Date.now();
    if (boundary > 0) {
      let settledEl = bubble.querySelector(':scope > .stream-settled');
      let liveEl = bubble.querySelector(':scope > .stream-live');
      if (!settledEl || !liveEl) {
        bubble.innerHTML = '<div class="stream-settled"></div><div class="stream-live"></div>';
        settledEl = bubble.querySelector(':scope > .stream-settled');
        liveEl = bubble.querySelector(':scope > .stream-live');
      }
      if (boundary > lastStreamSettledLen && (now - lastStreamTypesetAt >= 420 || lastStreamSettledLen === 0)) {
        lastStreamSettledLen = boundary;
        lastStreamTypesetAt = now;
        settledEl.innerHTML = renderChatMarkdown(streamState.rawText.slice(0, boundary));
        typesetMath(settledEl, { silent: true });
      }
      liveEl.innerHTML = renderChatMarkdown(streamState.rawText.slice(boundary + 2));
    } else {
      bubble.innerHTML = renderChatMarkdown(streamState.rawText);
    }
    scrollTimelineToBottom(false);
  };

  const scheduleMarkdown = () => {
    if (renderTimer) return;
    renderTimer = window.setTimeout(flushMarkdown, 75);
  };

  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });
      const frames = buffer.split('\n\n');
      buffer = frames.pop();
      for (const frame of frames) {
        const event = frame.match(/event: (.+)/)?.[1]?.trim();
        const raw = frame.split('\n').find(line => line.startsWith('data: '));
        if (!raw) continue;
        const data = JSON.parse(raw.slice(6));
        if (event === 'user') {
          streamState.savedUserMessageId = data.id;
          const existingUser = data.id ? timeline.querySelector(`.chat-message.user[data-message-id="${data.id}"]`) : null;
          if (existingUser) {
            existingUser.dataset.rawContent = data.content || '';
            const bubble = existingUser.querySelector('.chat-bubble');
            if (bubble) bubble.innerHTML = renderChatMarkdown(data.content || '');
            messageStore.set(String(data.id), data);
          } else {
            appendChatMessage(data, false, streamState.assistantItem);
          }
        }
        if (event === 'progress') {
          const stage = data.stage || '正在处理…';
          streamState.setStage(stage);
          $('answerStatus').textContent = stage;
        }
        if (event === 'reasoning') {
          if (!streamState.reasoningBox) {
            streamState.reasoningBox = buildReasoningBlock('', true, true);
            const bubble = streamState.assistantItem.querySelector('.chat-bubble');
            streamState.assistantItem.insertBefore(streamState.reasoningBox, bubble);
          }
          const body = streamState.reasoningBox.querySelector('.msg-reasoning-body');
          body.textContent += data.text || '';
          body.scrollTop = body.scrollHeight;
          streamState.setStage('深度思考中');
          $('answerStatus').textContent = '深度思考中';
        }
        if (event === 'token') {
          streamState.rawText += data.text || '';
          streamState.setStage('正在输出推导');
          $('answerStatus').textContent = '正在输出';
          scheduleMarkdown();
        }
        if (event === 'result') {
          resultPayload = data;
        }
        if (event === 'error') {
          const err = new Error(data.detail || '生成失败');
          err.errorCode = data.error_code;
          err.userMessageId = data.user_message_id || streamState.savedUserMessageId;
          throw err;
        }
      }
    }
  } finally {
    if (renderTimer) clearTimeout(renderTimer);
  }
  if (!resultPayload) throw new Error('流式连接意外中断，未收到完整回答');
  return resultPayload;
}

async function conversationAsk(event, options = {}) {
  if (event) event.preventDefault();
  const question = (options.overrideQuestion ?? $('question').value).trim();
  if (!question || !activeConversationId || conversationSwitchBusy || askController) return;
  clearMessage();
  window.MathWorkspace?.rememberQuestion(question);
  askController = new AbortController();
  setConversationSwitchBusy(false);
  $('askButton').disabled = true;
  $('askButton').innerHTML = '推理中 <span>···</span>';
  $('cancelAskButton').classList.remove('hidden');
  $('answerStatus').textContent = '结合上下文推理中';
  if ($('answerFeedback')) $('answerFeedback').hidden = true;
  $('chatContextStatus').textContent = '正在准备上下文并连接模型…';

  // Remove stale transient retry/error cards from the end of timeline
  $('chatTimeline')?.querySelectorAll('.chat-error-card, .chat-stopped-bar').forEach(el => {
    const msg = el.closest('.chat-message');
    if (msg && !msg.dataset.answerId) msg.remove();
    else el.remove();
  });

  const pendingItem = appendChatMessage({ role: 'assistant', content: '' }, true);
  const stageBar = document.createElement('div');
  stageBar.className = 'stream-stage-bar';
  stageBar.innerHTML = '<span class="stage-dot" aria-hidden="true"></span><span class="stage-label">正在连接 DeepSeek…</span><span class="stage-elapsed">0.0s</span>';
  pendingItem.insertBefore(stageBar, pendingItem.querySelector('.chat-bubble'));
  const stageLabel = stageBar.querySelector('.stage-label');
  const stageElapsed = stageBar.querySelector('.stage-elapsed');
  const startedAt = performance.now();
  const elapsedTimer = window.setInterval(() => {
    stageElapsed.textContent = `${((performance.now() - startedAt) / 1000).toFixed(1)}s`;
  }, 100);

  const streamState = {
    assistantItem: pendingItem,
    rawText: '',
    reasoningBox: null,
    savedUserMessageId: options.retryUserMessageId || options.editMessageId || null,
    setStage(text) { stageLabel.textContent = text; },
  };

  if (!options.retryUserMessageId && !options.editMessageId && !options.overrideQuestion) {
    $('question').value = '';
    $('question').style.height = '';
    window.MathDrafts?.clearChat?.();
  }

  try {
    const payload = await requestConversationStream(question, askController.signal, streamState, options);
    const data = payload.result;
    const assistantMsg = payload.assistant_message || {
      id: '',
      role: 'assistant',
      content: data.answer,
      answer_id: data.answer_id,
      request_id: data.request_id,
      metadata: { ...data },
    };

    pendingItem.classList.remove('pending');
    stageBar.remove();
    if (streamState.reasoningBox) {
      streamState.reasoningBox.classList.remove('is-streaming');
      streamState.reasoningBox.open = false;
      const summary = streamState.reasoningBox.querySelector('summary');
      if (summary) summary.textContent = '深度思考过程';
    }
    if (assistantMsg.id) pendingItem.dataset.messageId = String(assistantMsg.id);
    const bubble = pendingItem.querySelector('.chat-bubble');
    bubble.innerHTML = renderChatMarkdown(assistantMsg.content || '');
    typesetMath(bubble);
    decorateAssistantMessage(pendingItem, assistantMsg);
    scrollTimelineToBottom(false);

    lastAskResult = data;
    if (payload.context) window.MathContextPin?.loadFromConversation(payload.context, activeConversationId);
    syncInspectorWithAssistant(assistantMsg, pendingItem);
    if (data.knowledge_graph && data.teaching_mode !== 'hint') renderGraph(data.knowledge_graph);

    const completeness = data.answer_quality?.completeness_score ?? data.answer_quality?.score;
    const badge = sourceBadgeInfo({ ...data, deep_thinking: data.deep_thinking });
    const controlledSource = ['tool_boundary', 'exact_calculus_tool', 'symbolic_math_tool', 'polynomial_identity_tool', 'exact_tool'].includes(data.answer_source) || data.teaching_mode === 'hint';
    $('answerStatus').textContent = badge.text + (controlledSource || completeness == null ? '' : ` · 完整度 ${Math.round(completeness * 100)}%`);
    $('chatContextStatus').textContent = data.context_used
      ? `已引用 ${data.context_used.concept_count || 0} 概念 · ${data.context_used.source_count || 0} 教材段${data.context_used.unreviewed_included ? '（含草稿）' : ''} · ${data.context_used.note_count || 0} 笔记`
      : '本轮内容已保存到对话上下文';
    loadConversationList();
  } catch (error) {
    pendingItem.classList.remove('pending');
    stageBar.remove();
    if (streamState.reasoningBox) {
      streamState.reasoningBox.classList.remove('is-streaming');
      streamState.reasoningBox.open = false;
    }
    const retryUserId = error.userMessageId || streamState.savedUserMessageId;
    if (error.name === 'AbortError') {
      $('answerStatus').textContent = '已停止生成';
      $('chatContextStatus').textContent = '已停止生成（可点击重试继续）';
      const bubble = pendingItem.querySelector('.chat-bubble');
      if (streamState.rawText.trim()) {
        bubble.innerHTML = renderChatMarkdown(streamState.rawText);
        pendingItem.dataset.rawContent = streamState.rawText;
        typesetMath(bubble);
      } else {
        bubble.innerHTML = '<p class="muted">本轮推理已停止，尚未产出正文。</p>';
      }
      const stoppedBar = document.createElement('div');
      stoppedBar.className = 'chat-stopped-bar';
      stoppedBar.innerHTML = '<span>已停止生成</span><button type="button" class="inline-retry-btn">重新生成</button>';
      stoppedBar.querySelector('button').addEventListener('click', () => {
        pendingItem.remove();
        conversationAsk(null, { retryUserMessageId: retryUserId || undefined, overrideQuestion: question });
      });
      pendingItem.appendChild(stoppedBar);
      showMessage('推理已停止。');
    } else {
      $('answerStatus').textContent = '生成失败';
      $('chatContextStatus').textContent = retryUserId ? '提问已保存，可直接点击重试' : '发送失败，已保留输入内容';
      if (!retryUserId && !options.overrideQuestion) $('question').value = question;
      const bubble = pendingItem.querySelector('.chat-bubble');
      bubble.innerHTML = '';
      const errCard = document.createElement('div');
      errCard.className = 'chat-error-card';
      errCard.innerHTML = `<strong>未能完成回答</strong><p>${escapeHtml(error.message || '网络或模型服务异常')}</p><button type="button" class="inline-retry-btn">重试本轮</button>`;
      errCard.querySelector('button').addEventListener('click', () => {
        pendingItem.remove();
        conversationAsk(null, { retryUserMessageId: retryUserId || undefined, overrideQuestion: question });
      });
      bubble.appendChild(errCard);
      showMessage(`暂时无法完成本轮对话：${error.message}`);
    }
  } finally {
    window.clearInterval(elapsedTimer);
    askController = null;
    window.MathNotes?.sync();
    setConversationSwitchBusy(false);
    $('askButton').disabled = false;
    $('askButton').innerHTML = '发送 <span>↑</span>';
    $('cancelAskButton').classList.add('hidden');
  }
}

let notebookItems = [];
let notebookVersion = 0;
function notebookDifficulty(value) { return ({easy:'基础',medium:'应用',hard:'进阶'})[value] || value || '练习'; }
function keepNotebookSelectionVisible() {
  const list = $('notebookList');
  const selected = list?.querySelector('[aria-pressed="true"]');
  if (!selected) return;
  const bounds = list.getBoundingClientRect();
  const item = selected.getBoundingClientRect();
  if (innerWidth <= 900) {
    if (item.left < bounds.left) list.scrollLeft -= bounds.left - item.left;
    else if (item.right > bounds.right) list.scrollLeft += item.right - bounds.right;
  } else {
    if (item.top < bounds.top) list.scrollTop -= bounds.top - item.top;
    else if (item.bottom > bounds.bottom) list.scrollTop += item.bottom - bounds.bottom;
  }
}
window.addEventListener('resize', () => requestAnimationFrame(keepNotebookSelectionVisible));
function renderNotebook() {
  const directory = $('notebookList');
  const scrollPosition = {left: directory.scrollLeft, top: directory.scrollTop};
  const query = $('notebookQuery').value.trim().toLocaleLowerCase();
  const items = notebookItems.filter(item => `${item.title} ${item.content}`.toLocaleLowerCase().includes(query));
  $('notebookCount').textContent = `${notebookItems.length} 道`;
  $('notebookList').innerHTML = items.length ? items.map(item => `<button type="button" data-notebook-id="${item.id}" aria-pressed="${String(item.id) === $('practiceProblem').value}"><span class="notebook-item-number">${String(notebookItems.findIndex(x=>x.id===item.id)+1).padStart(2,'0')}</span><span class="notebook-item-copy"><b>${escapeHtml(item.title)}${item.formal_status === 'locked' ? ' <em class="notebook-lean-tag">Lean ✓</em>' : ''}</b><small>${escapeHtml(notebookDifficulty(item.difficulty))} · ${item.generation ? 'DeepSeek' : '已收藏'}</small></span></button>`).join('') : '<p class="muted">暂无匹配题目。可先生成题目，再加入习题本。</p>';
  directory.scrollLeft = scrollPosition.left;
  directory.scrollTop = scrollPosition.top;
  keepNotebookSelectionVisible();
  $('notebookList').querySelectorAll('[data-notebook-id]').forEach(button => button.onclick = () => { $('practiceProblem').value = button.dataset.notebookId; loadPracticeProblem(); if (innerWidth <= 900) document.querySelector('.notebook-detail').scrollIntoView({behavior:'smooth',block:'start'}); });
}
async function loadPracticeProblems() {
  const select = $('practiceProblem');
  if (!select) return;
  const previous = select.value;
  try {
    const response = await fetch(`${API}/problems/`);
    const items = await response.json();
    if (!response.ok) throw new Error(items.detail || '习题本读取失败');
    notebookItems = items;
    select.innerHTML = items.map(item => `<option value="${item.id}">${escapeHtml(item.title)}</option>`).join('');
    if (items.some(item => String(item.id) === previous)) select.value = previous;
    renderNotebook();
    await loadPracticeProblem();
  } catch(error) { $('practiceStatus').textContent = error.message; }
}
window.openPracticeProblemById = async (pid) => {
  window.MathWorkspace?.showView?.('practice');
  await loadPracticeProblems();
  if (pid && $('practiceProblem')) {
    $('practiceProblem').value = String(pid);
    await loadPracticeProblem();
  }
};
$('importLeanTemplateBtn')?.addEventListener('click', () => {
  window.LeanStudio?.openTemplateImportModal?.(async (res) => {
    await window.openPracticeProblemById(res?.id);
    $('practiceStatus').textContent = res?.already_exists ? '该模板题目已在习题本中，已为你打开。' : '已导入并锁定 Lean 4 证明题！';
  });
});
$('batchFormalizeBtn')?.addEventListener('click', () => {
  window.LeanStudio?.openBatchFormalizeModal?.(async (saved) => {
    await loadPracticeProblems();
    if (saved?.id) {
      $('practiceProblem').value = String(saved.id);
      await loadPracticeProblem();
    }
  });
});
let practiceHintLevel = 0;
window.recordPracticeHintLevel = (lvl) => {
  practiceHintLevel = Math.max(practiceHintLevel, Number(lvl) || 1);
  if ($('practiceIndependent')) {
    $('practiceIndependent').checked = false;
    $('practiceIndependent').disabled = true;
  }
};

async function loadPracticeProblem() {
  const version = ++notebookVersion;
  const id = $('practiceProblem').value;
  const problem = notebookItems.find(item => String(item.id) === id);
  practiceHintLevel = 0;
  renderNotebook();
  $('practiceHints').innerHTML = '';
  $('practiceHint').disabled = !problem;
  $('practiceHint').textContent = '获取思路提示';
  if ($('practiceSubmit')) $('practiceSubmit').disabled = !problem;
  if ($('practiceAnswer')) $('practiceAnswer').disabled = !problem;
  if ($('practiceIndependent')) {
    $('practiceIndependent').disabled = !problem;
    $('practiceIndependent').checked = false;
  }
  $('notebookSolution').open = false;
  $('notebookSolutionContent').textContent = problem?.solution || '这道题暂未收录参考解答。';
  $('practiceStatus').textContent = '';
  const isLocked = problem?.formal_status === 'locked' && problem?.formal_statement;
  const formalBadge = isLocked ? '<span class="lean-locked-badge">Lean 4 签名已锁定</span>' : '';
  const formalBlock = problem ? `<details id="practiceFormalPanel" class="practice-formal-panel">
    <summary>${isLocked ? '查看 / 编辑已锁定的 Lean 4 定理签名' : '配置 / 锁定 Lean 4 定理签名（开启分步形式化 Review）'}</summary>
    <div class="practice-formal-body">
      <div class="proof-lean-config-row">
        <select id="practiceLeanTemplate" aria-label="选择 Lean 锁定模板"><option value="">套用内置 Lean 4 模板…</option></select>
        <button type="button" id="practiceApplyTemplate">套用模板</button>
      </div>
      <textarea id="practiceFormalStatement" rows="2" placeholder="theorem thm_name (n : Nat) : ... := by">${escapeHtml(problem.formal_statement || '')}</textarea>
      <textarea id="practiceFormalImports" rows="2" placeholder="可选导入（留空默认 Lean 4.19 Init；支持多行 import Mathlib.xxx）">${escapeHtml(problem.formal_imports || '')}</textarea>
      <div class="practice-formal-actions">
        <button type="button" id="practiceDraftFormal">AI 起草待锁定签名</button>
        <button type="button" id="practiceSaveFormal" class="tb-primary-btn">锁定并校验签名语法</button>
        ${isLocked ? '<button type="button" id="practiceUnlockFormal">解除锁定</button>' : ''}
        <small id="practiceFormalStatus" class="muted"></small>
      </div>
      <p id="practiceFormalDraftNote" class="lean-draft-note" hidden></p>
    </div>
  </details>` : '';
  $('practicePrompt').innerHTML = problem ? `<div class="notebook-reading-meta"><span>题目 ${String(notebookItems.indexOf(problem)+1).padStart(2,'0')}</span><span>${escapeHtml(notebookDifficulty(problem.difficulty))}</span>${formalBadge}</div><h3>${escapeHtml(problem.title)}</h3><div class="concept-exercise-preview">${escapeHtml(problem.content)}</div>${isLocked ? `<div class="lean-sig-box"><small>锁定定理签名</small><pre>${escapeHtml(problem.formal_statement)}</pre></div>` : ''}${formalBlock}<small class="practice-source">${problem.generation ? 'DeepSeek 生成辅助习题 · 参考解答待核对' : '习题本已保存题目'}</small>` : '习题本还没有题目，先生成一组辅助习题吧。';
  if (problem) {
    window.MathPractice?.setProblem?.(problem);
    const formalPanel = $('practiceFormalPanel');
    formalPanel?.addEventListener('toggle', async () => {
      if (!formalPanel.open) return;
      const templates = await ensureProofLeanTemplates();
      const sel = $('practiceLeanTemplate');
      if (sel && sel.options.length <= 1) {
        sel.innerHTML = '<option value="">套用内置 Lean 4 模板…</option>' + templates.map(t => `<option value="${escapeHtml(t.id)}">${t.requires_mathlib ? '[Mathlib] ' : ''}${escapeHtml(t.title)}</option>`).join('');
      }
    });
    $('practiceApplyTemplate')?.addEventListener('click', () => {
      const sel = $('practiceLeanTemplate');
      const tmpl = proofLeanTemplates.find(t => t.id === sel?.value);
      if (!tmpl) return;
      if ($('practiceFormalStatement')) $('practiceFormalStatement').value = tmpl.formal_statement;
      if ($('practiceFormalImports')) $('practiceFormalImports').value = tmpl.imports || '';
    });
    $('practiceDraftFormal')?.addEventListener('click', async () => {
      const btn = $('practiceDraftFormal');
      const note = $('practiceFormalDraftNote');
      btn.disabled = true;
      btn.textContent = '起草中…';
      try {
        const res = await fetch(`${API}/ai/tools/lean-draft-signature`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ question: `${problem.title}\n${problem.content}`, imports: $('practiceFormalImports')?.value.trim() || '' }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || '起草失败');
        if ($('practiceFormalStatement') && data.formal_statement) $('practiceFormalStatement').value = data.formal_statement;
        if ($('practiceFormalImports') && data.imports && !$('practiceFormalImports').value.trim()) $('practiceFormalImports').value = data.imports;
        if (note) {
          note.hidden = false;
          note.textContent = `${data.signature_checked ? '语法预检通过 ✓' : `语法预检未通过：${data.signature_check_note || ''}`} · 中文回译：${data.backtranslation_zh || '—'}（${data.warning || '确认等价后再点击锁定'}）`;
        }
      } catch (err) {
        if (note) { note.hidden = false; note.textContent = `起草失败：${err.message}`; }
      } finally {
        btn.disabled = false;
        btn.textContent = 'AI 起草待锁定签名';
      }
    });
    $('practiceSaveFormal')?.addEventListener('click', async () => {
      const st = $('practiceFormalStatus');
      if (st) st.textContent = '校验签名中…';
      try {
        const res = await fetch(`${API}/problems/${encodeURIComponent(problem.id)}/formal-statement`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            formal_statement: $('practiceFormalStatement').value.trim(),
            formal_imports: $('practiceFormalImports').value.trim(),
            locked: true,
          }),
        });
        const saved = await res.json();
        if (!res.ok) throw new Error(saved.detail || '锁定失败');
        Object.assign(problem, saved);
        await loadPracticeProblem();
        $('practiceStatus').textContent = saved.signature_checked ? 'Lean 4 签名已通过语法校验并锁定！' : `签名已锁定（未执行在线语法校验：${saved.signature_check_note || '环境未就绪'}）。`;
      } catch (err) {
        if (st) st.textContent = err.message;
      }
    });
    $('practiceUnlockFormal')?.addEventListener('click', async () => {
      try {
        const res = await fetch(`${API}/problems/${encodeURIComponent(problem.id)}/formal-statement`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ formal_statement: '', locked: false }),
        });
        const saved = await res.json();
        if (!res.ok) throw new Error(saved.detail || '解除锁定失败');
        Object.assign(problem, saved);
        await loadPracticeProblem();
      } catch (err) {
        $('practiceStatus').textContent = err.message;
      }
    });
  } else {
    window.MathPractice?.setProblem?.(null);
  }
  typesetMath($('exerciseNotebook'));
  if (!problem) {
    window.MathPractice?.render([]);
    return;
  }
  try {
    const res = await fetch(`${API}/problems/${encodeURIComponent(problem.id)}/attempts`);
    const data = await res.json();
    if (version !== notebookVersion) return;
    if (!res.ok) throw new Error(data.detail || '作答记录读取失败');
    window.LeanStudio?.loadLeanAnalytics?.($('leanAnalyticsBody'), $('leanAnalyticsCounts'));
    window.MathPractice?.render(data.items || []);
  } catch (err) {
    if (version === notebookVersion) $('practiceStatus').textContent = err.message;
  }
}

function renderAgentClarification(data) {
  $('agentClarification')?.remove();
  if (data.status !== 'needs_clarification') return;
  const missing = data.trace?.at(-1)?.result?.missing || [];
  const form = document.createElement('form');
  form.id = 'agentClarification';
  form.className = 'panel';
  const heading = document.createElement('p');
  heading.textContent = '补充条件后继续原任务（保留已用步骤与预算）';
  form.append(heading);
  for (const key of missing) {
    const label = document.createElement('label');
    label.textContent = formatMissingAgentParameters([key]);
    const input = document.createElement('input');
    input.name = key;
    input.required = true;
    input.type = 'text';
    label.append(input);
    form.append(label);
  }
  const submit = document.createElement('button');
  submit.type = 'submit';
  submit.textContent = '补充并继续原任务';
  form.append(submit);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      await runAgentWorkflow({ requestId: data.request_id, parameters: Object.fromEntries(new FormData(form)) });
    } finally { submit.disabled = false; }
  });
  $('answer').after(form);
}

async function restorePendingAgent() {
  const requestId = localStorage.getItem('math-agent-pending-task');
  if (!requestId) return;
  try {
    const response = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}`);
    if (response.status === 404) {
      localStorage.removeItem('math-agent-pending-task');
      return;
    }
    if (!response.ok) throw new Error('任务状态暂不可用');
    const task = await response.json();
    if (localStorage.getItem('math-agent-pending-task') !== requestId) return;
    if (task.result?.status !== 'needs_clarification') {
      localStorage.removeItem('math-agent-pending-task');
      return;
    }
    renderAgentClarification({ ...task.result, request_id: requestId });
    $('answerStatus').textContent = '已恢复待补充条件任务';
    showMessage(`发现尚未完成的 Agent 任务：${task.question}。可以补充条件继续原任务。`);
  } catch (error) {
    showMessage('待补充任务暂时无法读取；已保留任务编号，可稍后刷新重试。');
  }
}

async function runAgentWorkflow(options = {}) {
  const question = $('question').value.trim();
  if (!question && !options.requestId) { showMessage('先输入一个数学问题，再运行 Agent。'); return; }
  clearMessage();
  const button = $('runAgentButton');
  button.disabled = true;
  button.textContent = 'Agent 执行中…';
  $('answerStatus').textContent = '受控 Agent 正在执行';
  try {
    const response = await fetch(options.requestId ? `${API}/ai/agent/${encodeURIComponent(options.requestId)}/resume` : `${API}/ai/agent/run`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(options.requestId ? { parameters: options.parameters } : { question, request_id: `ui-agent-${crypto.randomUUID()}`, max_steps: 4 }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Agent 执行失败');
    lastAskRequestId = data.request_id;
    if (data.status === 'needs_clarification') localStorage.setItem('math-agent-pending-task', data.request_id);
    else localStorage.removeItem('math-agent-pending-task');
    renderAgentClarification(data);
    const actionNames = {
      retrieve_knowledge: '检索本地知识库',
      exact_arithmetic: '精确算术计算',
      exact_calculus: '精确符号微积分',
      symbolic_math: 'SymPy 符号计算与验算',
      polynomial_identity: '多项式恒等式校验',
      counterexample_search: '有限范围反例搜索',
      lean_check: 'Lean 模板检查',
      draft_proof: '生成证明草稿',
      review_proof: '证明结构审查',
      revise_answer: '修订证明',
      review_revise_review: '审查与一次修订',
      request_clarification: '等待补充条件',
      stop_inconclusive: '依据不足停止',
    };
    const statusLabels = {
      completed_with_evidence: { text: '已得出受控工具证据', cls: 'is-good' },
      refuted: { text: '已找到反例或证伪', cls: 'is-warn' },
      needs_clarification: { text: '需要补充题目条件', cls: 'is-wait' },
      budget_exhausted: { text: '达到步数/时间预算', cls: 'is-wait' },
      failed: { text: '执行出现异常', cls: 'is-err' },
      inconclusive: { text: '暂无法得出最终结论', cls: 'is-wait' },
    };
    const statusMeta = statusLabels[data.status] || { text: data.status, cls: 'is-wait' };
    function formatSymbolicStep(r) {
      if (r.operation === 'limit') return `极限：\\(\\lim_{${r.variable}\\to ${r.point_latex}} (${r.expression_latex}) = ${r.value_latex}\\)`;
      if (r.operation === 'symbolic_differentiate') return `${r.order > 1 ? `${r.order} 阶导数` : '符号导数'}：\\(${r.derivative_latex}\\)`;
      if (r.operation === 'indefinite_integral') return `不定积分：\\(${r.antiderivative_latex} + C\\)${r.verified_by_differentiation ? '（已求导反验）' : ''}`;
      if (r.operation === 'definite_integral') return `定积分：\\(${r.value_latex}\\)`;
      if (r.operation === 'series') return `${r.order} 阶展开：\\(${r.series_latex}\\)`;
      if (r.operation === 'matrix_analysis') {
        const eig = (r.eigenvalues || []).map(e => `\\(${e.latex}\\)`).join('、');
        return `矩阵（${(r.shape || []).join('×')}）：秩 ${r.rank}${r.square ? `，det = \\(${r.determinant_latex}\\)，tr = \\(${r.trace_latex}\\)${eig ? `，特征值 ${eig}` : ''}` : ''}`;
      }
      if (r.operation === 'solve_linear_system') return r.solution_type === 'inconsistent' ? '线性方程组无解（增广矩阵秩大于系数矩阵秩）' : `线性方程组解：\\(${r.solution_latex}\\)${r.verified_substitution ? '（已回代验算）' : ''}`;
      if (r.operation === 'solve_ode') return `ODE 通解：${(r.solutions_latex || []).map(x => `\\(${x}\\)`).join('；')}${r.verified_by_substitution ? '（checkodesol 通过）' : ''}`;
      if (r.operation === 'solve_equation') return `方程解：${(r.solutions_latex || []).map(x => `\\(${x}\\)`).join('，') || '无封闭解'}${r.all_roots_verified ? '（已回代验算）' : ''}`;
      return r.assumptions || 'SymPy 计算完成';
    }
    const stepCardsHtml = (data.trace || []).map((step, index) => {
      const result = step.result || {};
      const line = result.evidence_type === 'symbolic_math' ? formatSymbolicStep(result)
        : result.evidence_type === 'symbolic_derivative' ? `d/d${result.variable} (${formatAgentPolynomial(result.expression)}) = ${formatAgentPolynomial(result.derivative)}`
        : result.evidence_type === 'exact_definite_integral' ? `∫[${result.lower}, ${result.upper}] (${formatAgentPolynomial(result.expression)}) d${result.variable} = ${result.value}；原函数：${formatAgentPolynomial(result.antiderivative)}`
        : result.evidence_type === 'polynomial_identity' ? `${result.identity ? '恒等成立（全部系数比较）' : '不是恒等式'}：${formatAgentPolynomial(result.left)} 与 ${formatAgentPolynomial(result.right)}；左侧减右侧：${formatAgentPolynomial(result.difference)}。`
        : result.status === 'computed' ? `${result.expression} = ${result.value}`
        : result.status === 'counterexample_found' ? `找到反例：${JSON.stringify(result.counterexample)}`
        : result.proof ? `证明草稿（未验证）：${result.proof}`
        : result.status === 'needs_clarification' ? `需要补充：${formatMissingAgentParameters(result.missing || result.missing_parameters || [])}`
        : result.message || result.assumptions || result.status || '已执行';
      return `<article class="agent-step-card"><div class="agent-step-head"><b>步骤 ${index + 1} · ${escapeHtml(actionNames[step.action] || step.action)}</b><span>${step.duration_seconds != null ? `${Number(step.duration_seconds).toFixed(2)}s` : ''}</span></div><div class="agent-step-body">${renderChatMarkdown(line)}</div></article>`;
    }).join('') || '<p class="muted">没有产生执行步骤。</p>';
    const stopReasons = { step_budget: '已达到本次任务的步骤上限，现有结果仍未完成目标。', elapsed_time_budget: '已达到动作间时间预算，未再启动下一步；正在执行的动作不受此预算中断。', repeated_action: '规划器重复提出了相同动作和参数，已停止重复执行；已有轨迹保留，目标尚未完成。' };
    const stopHtml = data.stop_reason ? `<div class="agent-note">停止原因：${escapeHtml(stopReasons[data.stop_reason] || data.stop_reason)}</div>` : '';
    const attempt = data.failed_attempt;
    const failureHtml = `${data.error ? `<div class="agent-note is-err">执行异常：${escapeHtml(data.error)}</div>` : ''}${attempt ? `<div class="agent-note is-err">失败动作：${escapeHtml(attempt.action)} · 耗时 ${escapeHtml(String(attempt.duration_seconds))}s</div>` : ''}`;
    const budgetHtml = data.budget ? `<div class="agent-budget">最多 ${data.budget.max_steps} 步 · 预算 ${Number(data.budget.max_elapsed_seconds).toFixed(1)}s · 已耗时 ${data.budget.elapsed_seconds}s</div>` : '';
    $('answer').classList.remove('empty-state');
    $('answer').innerHTML = `<div class="agent-trace-wrap"><div class="agent-trace-status"><span class="agent-status-pill ${statusMeta.cls}">${escapeHtml(statusMeta.text)}</span><small>${escapeHtml(data.status)}</small></div><div class="agent-trace-cards">${stepCardsHtml}</div>${failureHtml}${stopHtml}${budgetHtml}<p class="agent-disclaimer">工具结果仅覆盖其显式处理的范围，不等同于完整数学证明。</p></div>`;
    typesetMath($('answer'));
    lastAskResult = null;
    syncAnswerFeedback();
    window.MathNotes?.sync();
    const evidence = (data.evidence || []).map(item => ({ ...item.result, ...item, status: item.status || item.result?.status }));
    renderAgentEvidence(evidence);
    renderAgentTaskEvents(data.request_id);
    const outcomeLabel = data.status === 'failed' ? 'Agent 执行失败' : data.status === 'completed_with_evidence' ? 'Agent 检查完成' : data.status === 'refuted' ? 'Agent 已否定原命题' : data.status === 'budget_exhausted' ? 'Agent 预算耗尽' : data.status === 'needs_clarification' ? 'Agent 等待补充条件' : 'Agent 已停止';
    $('answerStatus').textContent = `${outcomeLabel} · ${data.steps || 0} 步`;
  } catch (error) {
    $('answerStatus').textContent = 'Agent 执行失败';
    showMessage(`受控 Agent 未能完成：${error.message}`);
  } finally {
    button.disabled = false;
    button.textContent = '查看计算步骤';
  }
}

$('practiceProblem')?.addEventListener('change', loadPracticeProblem);
$('refreshPractice')?.addEventListener('click', loadPracticeProblems);
$('notebookQuery')?.addEventListener('input', renderNotebook);
$('practiceHint')?.addEventListener('click', async () => {
  const id = $('practiceProblem').value;
  if (!id) return;
  const version = notebookVersion;
  const button = $('practiceHint');
  button.disabled = true; button.textContent = '正在获取提示…';
  $('practiceStatus').textContent = '';
  try {
    const response = await fetch(`${API}/concept-exercises/problems/${id}/hint`, {method:'POST'});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '提示获取失败');
    if (version !== notebookVersion) return;
    practiceHintLevel = Math.max(practiceHintLevel, 1);
    if ($('practiceIndependent')) {
      $('practiceIndependent').checked = false;
      $('practiceIndependent').disabled = true;
    }
    $('practiceHints').innerHTML = `<div><b>思路提示 · ${data.source === 'curated' ? '已收录' : 'DeepSeek'}</b><p>${escapeHtml(data.content)}</p></div>`;
    typesetMath($('practiceHints'));
  } catch(error) { if (version === notebookVersion) $('practiceStatus').textContent = error.message; }
  finally { if (version === notebookVersion) { button.disabled = false; button.textContent = '获取思路提示'; } }
});
$('practiceForm')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const id = $('practiceProblem')?.value;
  const answer = $('practiceAnswer')?.value.trim();
  if (!id || !answer) return;
  const btn = $('practiceSubmit');
  btn.disabled = true;
  btn.textContent = '提交中…';
  try {
    const parentId = window.MathPractice?.parentId ?? null;
    const independent = Boolean($('practiceIndependent')?.checked && practiceHintLevel === 0 && !parentId);
    const res = await fetch(`${API}/problems/${encodeURIComponent(id)}/attempts`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        answer,
        hint_level: practiceHintLevel,
        independent,
        parent_attempt_id: parentId,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || '提交作答失败');
    window.MathPractice?.clearRevision();
    $('practiceAnswer').value = '';
    window.MathDrafts?.clearPractice?.();
    $('practiceIndependent').checked = false;
    await loadPracticeProblem();
    window.MathReview?.load();
    $('practiceStatus').textContent = data.message || '作答已保存，可运行辅助检查或人工审核。';
  } catch (err) {
    $('practiceStatus').textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = '提交作答记录';
  }
});
$('practiceProblem') && loadPracticeProblems();

$('askForm').removeEventListener('submit', ask);
$('askForm').addEventListener('submit', conversationAsk);
$('runAgentButton')?.addEventListener('click', runAgentWorkflow);
document.querySelectorAll('[data-sympy-preset]').forEach(btn => {
  btn.addEventListener('click', () => {
    const q = $('question');
    if (!q) return;
    q.value = btn.dataset.sympyPreset || '';
    if ($('agentMode')) $('agentMode').checked = true;
    q.dispatchEvent(new Event('input', { bubbles: true }));
    q.focus();
  });
});
$('newConversation').addEventListener('click', createConversation);
$('exportConversation')?.addEventListener('click', exportActiveConversation);
let convSearchTimer = 0;
$('conversationSearch')?.addEventListener('input', event => {
  clearTimeout(convSearchTimer);
  const val = event.target.value;
  convSearchTimer = window.setTimeout(() => loadConversationList(val), 200);
});
$('renameConversation').addEventListener('click', renameActiveConversation);
$('deleteConversation').addEventListener('click', deleteActiveConversation);

window.MathGraphs={async openCandidate(id){MathWorkspace.showView("graph");await loadCandidate(id);}};
