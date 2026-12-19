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
function notifySecurityAlerts(alerts) { if (!alerts?.length || !window.Notification || Notification.permission !== 'granted') return; const signature = alerts.map(item => `${item.type}:${item.ip_address || ''}:${item.count}`).join('|'); if (signature === lastSecurityAlertSignature) return; lastSecurityAlertSignature = signature; new Notification('Math Agent 安全告警', { body: alerts.map(item => item.message).join('；') }); }
function ensureAdminPanel() { if ($('adminPanel')) return; const panel = document.createElement('details'); panel.id = 'adminPanel'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>管理权限</summary><div class="template-preview"><input id="adminKeyInput" type="password" placeholder="输入管理员密钥（仅当前会话）" aria-label="管理员密钥"><button type="button" id="saveAdminKey">登录</button><button type="button" id="clearAdminKey">清除</button><output id="adminKeyStatus"></output></div>'; $('graph').appendChild(panel); $('adminKeyInput').value = adminKey; $('saveAdminKey').onclick = async () => { const key = $('adminKeyInput').value.trim(); if (!key) { $('adminKeyStatus').textContent = '请输入密钥'; return; } try { const response = await nativeFetch(`${API}/ai/auth/login`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({key})}); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '登录失败'); adminKey = key; adminToken = data.access_token; sessionStorage.setItem('math-agent-admin-key', adminKey); sessionStorage.setItem('math-agent-admin-token', adminToken); $('adminKeyStatus').textContent = '登录成功，token 有效 1 小时'; } catch (error) { adminToken = ''; sessionStorage.removeItem('math-agent-admin-token'); $('adminKeyStatus').textContent = error.message; } }; $('clearAdminKey').onclick = () => { adminKey = ''; adminToken = ''; sessionStorage.removeItem('math-agent-admin-key'); sessionStorage.removeItem('math-agent-admin-token'); $('adminKeyInput').value = ''; $('adminKeyStatus').textContent = '已清除'; }; }
const typeColor = { concept: '#55d8ff', theorem: '#ffcb68', property: '#bc8cff', method: '#77f2ad' };

function showMessage(text) { const hints = { timeout: '模型响应超时，请稍后重新提交。', rate_limit: '请求较频繁，请等待片刻后重试。', network: '请检查网络或后端服务是否在线。', server_error: '模型服务暂时异常，后台会继续重试。', invalid_response: '模型返回格式异常，请重新生成。' }; const inferred = text.includes('超时') ? 'timeout' : text.includes('频繁') || text.includes('限流') ? 'rate_limit' : text.includes('连接') || text.includes('网络') ? 'network' : text.includes('格式') ? 'invalid_response' : /失败|错误|异常/.test(text) ? lastAiErrorCode : ''; const hint = Object.prototype.hasOwnProperty.call(hints, inferred) ? ` ${hints[inferred]}` : ''; $('message').textContent = `${text}${hint}`; $('message').classList.remove('hidden'); }
function clearMessage() { $('message').classList.add('hidden'); }
function typesetMath(element) {
  if (!element) return;
  const source = element.textContent || '';
  const hasMath = /\\\(|\\\[|\$\$|\$[^\n$]+\$/.test(source);
  const render = () => {
    if (!window.MathJax?.typesetPromise) return false;
    window.MathJax.typesetPromise([element]).then(() => {
      if (hasMath && !element.querySelector('mjx-container, .mjx-container')) showMathRenderError(element);
    }).catch(() => showMathRenderError(element));
    return true;
  };
  if (render() || !hasMath || element.dataset.mathRenderWaiting) return;
  element.dataset.mathRenderWaiting = 'true';
  const started = Date.now();
  const retry = () => {
    if (render()) { delete element.dataset.mathRenderWaiting; return; }
    if (Date.now() - started >= 8000) { delete element.dataset.mathRenderWaiting; showMathRenderError(element); return; }
    window.setTimeout(retry, 120);
  };
  retry();
}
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
function renderProof(data) {
  const local = data.review_source === 'local_rule_fallback';
  const status = local ? '结构检查完成 · 仍需复核' : (data.valid ? '模型审查未发现明显问题' : '建议修改');
  const source = local ? '本地结构检查' : '模型辅助审查';
  const errorNames = { missing_assumption: '条件缺失', invalid_inference: '推理缺口', wrong_theorem: '定理使用不当', undefined_symbol: '符号未定义', circular_reasoning: '循环论证', incomplete: '过程不完整', none: '未标记错误' };
  const steps = (data.steps || []).map((step, index) => `<article class="proof-step ${step.status === 'valid' ? 'is-valid' : 'is-error'}"><div class="step-mark">${step.status === 'valid' ? '·' : '!'}</div><div><div class="step-top"><b>步骤 ${escapeHtml(String(step.step || index + 1))}</b><span>${escapeHtml(errorNames[step.error_type] || '待核对')}</span></div><p>${escapeHtml(step.text || '')}</p><small>${escapeHtml(step.reason || '')}</small></div></article>`).join('');
  const list = (title, items) => items?.length ? `<div class="proof-notes"><b>${title}</b><ul>${items.map(item => `<li>${escapeHtml(String(item))}</li>`).join('')}</ul></div>` : '';
  $('proofResult').classList.remove('empty-state');
  $('proofResult').innerHTML = `<div class="proof-summary"><div><span class="section-label">REVIEW RESULT</span><h3>${status}</h3><p>${escapeHtml(data.summary || '')}</p><small class="muted">${source} · 数学正确性尚未形式验证</small></div><span class="review-badge ${data.valid ? 'good' : 'warn'}">${local ? '结构检查' : '模型审查'}</span></div>${steps ? `<div class="proof-steps">${steps}</div>` : ''}${list('需补充或核对的条件', data.missing_assumptions)}${list('修改建议', data.suggestions)}`;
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
async function toggleGraphCandidate() { if (!activeCandidateId) return; const button = $('cancelGraphCandidate'), restore = button.textContent === '恢复候选'; if (!restore && !window.confirm('取消这个候选图谱？它会留在历史中，之后可以恢复。')) return; button.disabled = true; try { const response = await fetch(`${API}/ai/graph-candidates/${activeCandidateId}/${restore ? 'restore' : 'cancel'}`, {method:'POST'}); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '操作失败'); await loadCandidate(activeCandidateId); await loadCandidateHistory(); await loadCandidateStats(); showMessage(restore ? '候选已恢复，请重新校验后保存。' : '候选已取消；可在历史中恢复。'); } catch (error) { showMessage(error.message); } finally { button.disabled = false; } }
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
async function analyzeProof(event) { event.preventDefault(); const question = $('proofQuestion').value.trim(), proof = $('proofDraft').value.trim(); if (!question || !proof) return; clearMessage(); $('proofButton').disabled = true; $('proofButton').innerHTML = '审查中…'; $('proofResult').classList.remove('empty-state'); $('proofResult').innerHTML = '<div class="proof-loading">正在逐步核对证明链…</div>'; try { const response = await fetch(`${API}/ai/proof-analyze`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, proof }) }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '请求失败'); renderProof(data); } catch (error) { showMessage(`证明审查暂不可用：${error.message}`); $('proofResult').innerHTML = '<div class="empty-state">请检查后端服务或稍后重试。</div>'; } finally { $('proofButton').disabled = false; $('proofButton').innerHTML = '检查证明 <span>→</span>'; } }
function ensureConceptSearch() {
  if ($('conceptSearch')) return;
  const tools = $('graph').querySelector('.graph-tools');
  const search = document.createElement('div');
  search.className = 'concept-search';
  search.innerHTML = '<input id="conceptSearch" type="search" placeholder="查询已有知识点" aria-label="查询已有知识点"><button type="button" id="conceptSearchButton">查询网络</button><div id="conceptSearchResults" class="concept-search-results" role="listbox"></div>';
  tools?.parentElement?.insertAdjacentElement('afterend', search);
  const input = $('conceptSearch');
  const results = $('conceptSearchResults');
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
          renderGraph(network);
          $('graphStatus').textContent = `已加载：${button.querySelector('b').textContent} · ${network.nodes.length} 个节点`;
          results.classList.remove('is-visible');
          showMessage(`已从数据库加载“${button.querySelector('b').textContent}”的已有知识网络。`);
        } catch (error) { showMessage(`知识网络加载失败：${error.message}`); }
      }));
      results.classList.add('is-visible');
    } catch (error) { results.innerHTML = '<span>知识库查询暂不可用</span>'; results.classList.add('is-visible'); }
  };
  $('conceptSearchButton').addEventListener('click', runSearch);
  input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); runSearch(); } });
  document.addEventListener('click', event => { if (!search.contains(event.target)) results.classList.remove('is-visible'); });
}

async function loadGraph() { $('graphStatus').textContent = '加载中'; try { const response = await fetch(`${API}/concepts/graph`); if (!response.ok) throw Error('图谱请求失败'); renderGraph(await response.json()); } catch (error) { $('graphStatus').textContent = '暂不可用'; $('graphCanvas').innerHTML = '<div class="empty-state">请先启动后端服务</div>'; } }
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

async function loadRetryJobs() { let panel = $('retryJobs'); if (!panel) { panel = document.createElement('details'); panel.id = 'retryJobs'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>后台重试任务</summary><div class="retry-list"></div>'; $('graph').appendChild(panel); } try { const response = await fetch(`${API}/ai/retry-queue?limit=12`); const data = await response.json(); if (!response.ok) throw new Error(); const names = { queued: '排队中', running: '执行中', retrying: '重试中', succeeded: '已成功', failed: '失败', cancelled: '已取消' }; panel.querySelector('.retry-list').innerHTML = (data.items || []).map(job => `<div class="retry-item"><span>${escapeHtml(job.question)}</span><b class="retry-status retry-${escapeHtml(job.status)}">${names[job.status] || job.status}</b><small>${job.attempts}/${job.max_attempts}</small>${job.status === 'failed' ? `<button type="button" data-retry-id="${escapeHtml(job.id)}">重新触发</button>` : ''}${['queued', 'running', 'retrying'].includes(job.status) ? `<button type="button" data-cancel-id="${escapeHtml(job.id)}">取消</button>` : ''}</div>`).join('') || '<span class="muted">暂无任务</span>'; panel.querySelectorAll('[data-retry-id]').forEach(button => button.addEventListener('click', () => retryJob(button.dataset.retryId))); panel.querySelectorAll('[data-cancel-id]').forEach(button => button.addEventListener('click', () => cancelRetryJob(button.dataset.cancelId))); } catch (error) { panel.querySelector('.retry-list').innerHTML = '<span class="muted">任务列表暂不可用</span>'; } }
async function loadCacheStatus() { let panel = $('cacheStatus'); if (!panel) { panel = document.createElement('details'); panel.id = 'cacheStatus'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>答案缓存</summary><div class="cache-info"></div>'; $('graph').appendChild(panel); } try { const response = await fetch(`${API}/ai/cache`); const data = await response.json(); if (!response.ok) throw new Error(); panel.querySelector('.cache-info').innerHTML = `<span>${data.entries} 条缓存 · 命中率 ${data.hit_rate == null ? '—' : `${Math.round(data.hit_rate * 100)}%`}</span><button type="button" id="clearAnswerCache">清空答案缓存</button>`; $('clearAnswerCache').onclick = async () => { await fetch(`${API}/ai/cache`, { method: 'DELETE' }); showMessage('答案缓存已清空。'); loadCacheStatus(); }; } catch (error) { panel.querySelector('.cache-info').textContent = '缓存状态暂不可用'; } }
async function loadHealthMetrics() { let panel = $('healthMetrics'); if (!panel) { panel = document.createElement('details'); panel.id = 'healthMetrics'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>AI 性能监控</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const response = await fetch(`${API}/ai/health`); const data = await response.json(); if (!response.ok) throw new Error(); const queue = Object.entries(data.retry_queue || {}).map(([status, count]) => `${status} ${count}`).join(' · ') || '无任务'; const duration = data.average_duration_seconds, firstToken = data.average_first_token_seconds; const providers = data.providers || {}; const labels = { primary: '主模型', backup: '备用模型' }; const states = { healthy: '正常', degraded: '异常', unknown: '未使用' }; const providerText = ['primary', 'backup'].map(name => { const item = providers[name] || {}; const state = states[item.state] || item.state || '未知'; const detail = item.last_error ? `：${escapeHtml(String(item.last_error).slice(0, 100))}` : ''; return `<span class="provider-status provider-${escapeHtml(item.state || 'unknown')}">${labels[name]} ${state}（成功 ${item.successes || 0} / 失败 ${item.failures || 0}）${detail}</span>`; }).join(''); const config = data.primary_model_configured ? `模型 ${escapeHtml(data.primary_model || '未知')}` : '<b class="health-warning">主模型密钥未配置</b>'; const circuitState = data.model_circuit?.state || '未知'; const circuitLabel = { open: '熔断中', half_open: '恢复探测中', closed: '正常' }[circuitState] || circuitState; const warning = duration > 20 || firstToken > 3 ? '<em class="health-warning">⚠ 检测到慢请求</em>' : ''; panel.querySelector('.health-info').innerHTML = `<div>成功率 ${data.success_rate == null ? '—' : `${Math.round(data.success_rate * 100)}%`} · 平均响应 ${duration == null ? '—' : `${duration}s`} · 首 token ${firstToken == null ? '—' : `${firstToken}s`} · 慢请求 ${data.slow_requests || 0} · 队列 ${escapeHtml(queue)}</div><div class="provider-status-list">${providerText}</div><div class="provider-config">${config} · ${escapeHtml(circuitLabel)}${warning ? ` · ${warning}` : ''}</div>`; } catch (error) { panel.querySelector('.health-info').textContent = '性能指标暂不可用'; } }
async function loadTaskHistory() { let panel = $('taskHistory'); if (!panel) { panel = document.createElement('details'); panel.id = 'taskHistory'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>最近问答任务</summary><div class="task-list"></div>'; $('graph').appendChild(panel); } try { const response = await fetch(`${API}/ai/tasks?limit=10`); const data = await response.json(); if (!response.ok) throw new Error(); const names = { queued: '准备中', retrieving: '检索中', generating: '生成中', degraded: '降级中', succeeded: '已完成', failed: '失败', cancelled: '已取消' }; panel.querySelector('.task-list').innerHTML = (data.items || []).map(item => `<div class="task-item"><span><b>${escapeHtml((item.question || '').slice(0, 48))}</b><small>${escapeHtml(names[item.status] || item.status)} · ${escapeHtml(item.stage || '')}</small></span><button type="button" data-task-id="${escapeHtml(item.request_id)}">查看</button></div>`).join('') || '<span class="muted">暂无任务记录</span>'; panel.querySelectorAll('[data-task-id]').forEach(button => button.onclick = () => restoreTask(button.dataset.taskId)); } catch (error) { panel.querySelector('.task-list').textContent = '任务历史暂不可用'; } }
async function restoreTask(requestId) { try { const response = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}`); const task = await response.json(); if (!response.ok) throw new Error(task.detail || '任务读取失败'); if (!task.result?.answer) { $('answerStatus').textContent = task.stage || task.status; showMessage(`任务当前状态：${task.stage || task.status}。结果将在任务完成后可恢复。`); return; } lastAskResult = task.result; renderAnswer(task.result.answer); renderConcepts(task.result.concepts); if (task.result.knowledge_graph) renderGraph(task.result.knowledge_graph); $('answerStatus').textContent = '已从任务历史恢复'; window.MathWorkspace?.setMode('explain'); document.querySelector('#answer')?.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (error) { showMessage(`任务恢复失败：${error.message}`); } }
async function lookupRequestTrace() { const input = $('traceRequestId'); const output = $('traceResult'); const requestId = input.value.trim(); if (!requestId) { output.textContent = '请输入 request_id'; return; } output.textContent = '查询中…'; try { const response = await fetch(`${API}/ai/requests/${encodeURIComponent(requestId)}`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '查询失败'); output.innerHTML = data.items.map(item => `<div class="trace-row"><b>${escapeHtml(item.status)}</b><span>${item.duration_seconds == null ? '—' : `${item.duration_seconds}s`}</span><span>${escapeHtml(item.error_code || 'success')}</span><small>${escapeHtml(item.created_at || '')}</small></div>`).join(''); } catch (error) { output.textContent = error.message; } }
async function loadAnswerStats() { let panel = $('answerStats'); if (!panel) { panel = document.createElement('details'); panel.id = 'answerStats'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>答案质量统计</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/ai/answers/stats`)).json(); const levels = data.quality_levels || {}; const sources = Object.entries(data.by_source || {}).map(([name, value]) => `${escapeHtml(name)} ${Math.round((value.average_quality || 0) * 100)}%/${value.count}次`).join(' · '); panel.querySelector('.health-info').innerHTML = `回答 ${data.total || 0} · 反馈 ${data.feedback_count || 0} · 平均评分 ${data.average_rating ?? '—'}<br>质量：优 ${levels.good || 0} · 部分 ${levels.partial || 0} · 弱 ${levels.weak || 0}${sources ? `<br>来源：${sources}` : ''}`; } catch (error) { panel.querySelector('.health-info').textContent = '质量统计暂不可用'; } }
async function loadAnswerHistory() { let panel = $('answerHistory'); if (!panel) { panel = document.createElement('details'); panel.id = 'answerHistory'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>答案历史</summary><div class="answer-history-controls"><select id="answerHistoryLevel"><option value="">全部质量</option><option value="good">优质</option><option value="partial">部分</option><option value="weak">低质量</option></select><input id="answerHistorySource" placeholder="模型来源"><button type="button" id="refreshAnswerHistory">刷新</button><a id="answerHistoryExport" target="_blank">导出 CSV</a></div><div class="template-list" id="answerHistoryList"></div><pre class="answer-history-detail" id="answerHistoryDetail"></pre>'; $('graph').appendChild(panel); $('refreshAnswerHistory').onclick = loadAnswerHistory; $('answerHistoryLevel').onchange = loadAnswerHistory; } try { const query = new URLSearchParams({limit:'12'}); const level = $('answerHistoryLevel').value, source = $('answerHistorySource').value.trim(); if (level) query.set('level', level); if (source) query.set('source', source); $('answerHistoryExport').href = `${API}/ai/answers/export?${query}`; const response = await fetch(`${API}/ai/answers?${query}`); const data = await response.json(); if (!response.ok) throw new Error(); $('answerHistoryList').innerHTML = (data.items || []).map(item => `<button type="button" class="template-item" data-answer-id="${item.id}"><span><b>${escapeHtml(item.question.slice(0, 42))}</b><small>${escapeHtml(item.answer_source)} · 质量 ${Math.round((item.quality_score || 0) * 100)}%</small></span><small>${escapeHtml(item.created_at)}</small></button>`).join('') || '<span class="muted">暂无历史回答</span>'; $('answerHistoryList').querySelectorAll('[data-answer-id]').forEach(button => button.onclick = () => loadAnswerDetail(button.dataset.answerId)); } catch (error) { $('answerHistoryList').textContent = '答案历史暂不可用'; } }
async function loadAnswerReviews() { let panel = $('answerReviews'); if (!panel) { panel = document.createElement('details'); panel.id = 'answerReviews'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>人工复核队列</summary><div class="template-list"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/ai/reviews?status=pending&limit=12`)).json(); panel.querySelector('.template-list').innerHTML = (data.items || []).map(item => `<article class="answer-review-item" data-answer-review="${item.id}"><div class="template-item"><span><b>回答 #${item.answer_id}</b><small>${escapeHtml(item.note || '待核对')}</small></span><span class="review-actions"><button type="button" data-review-status="fixed">确认保存</button><button type="button" data-review-status="false_positive">标记误报</button></span></div><div class="answer-review-fields"><label>总体<select data-review-field="correctness"><option value="unverified">未判断</option><option value="correct">正确</option><option value="partially_correct">部分正确</option><option value="incorrect">错误</option></select></label><label>结论<select data-review-field="conclusion"><option value="unverified">未判断</option><option value="correct">正确</option><option value="partially_correct">部分正确</option><option value="incorrect">错误</option></select></label><label>条件<select data-review-field="conditions"><option value="unverified">未判断</option><option value="correct">正确</option><option value="partially_correct">部分正确</option><option value="incorrect">错误</option></select></label><label>推理<select data-review-field="reasoning"><option value="unverified">未判断</option><option value="correct">正确</option><option value="partially_correct">部分正确</option><option value="incorrect">错误</option></select></label><label>引用<select data-review-field="citations"><option value="unverified">未判断</option><option value="correct">正确</option><option value="partially_correct">部分正确</option><option value="incorrect">错误</option></select></label></div><textarea data-review-note placeholder="审核备注：指出错误步骤、缺失条件或引用问题（可选）"></textarea></article>`).join('') || '<span class="muted">暂无待复核答案</span>'; panel.querySelectorAll('[data-review-status]').forEach(button => button.onclick = async () => { const item = button.closest('[data-answer-review]'); const payload = { status: button.dataset.reviewStatus, note: item.querySelector('[data-review-note]').value.trim() || null }; item.querySelectorAll('[data-review-field]').forEach(field => { payload[field.dataset.reviewField] = field.value; }); button.disabled = true; try { const response = await fetch(`${API}/ai/answers/${item.querySelector('b').textContent.replace('回答 #', '')}/review`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)}); const result = await response.json(); if (!response.ok) throw new Error(result.detail || '保存失败'); loadAnswerReviews(); loadAnswerStats(); } catch (error) { button.disabled = false; showMessage(`答案复核失败：${error.message}`); } }); } catch (error) { panel.querySelector('.template-list').textContent = '复核队列暂不可用'; } }
async function loadSecurityEvents() { let panel = $('securityEvents'); if (!panel) { panel = document.createElement('details'); panel.id = 'securityEvents'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>安全事件</summary><div class="answer-history-controls"><select id="securityEventFilter"><option value="">全部事件</option><option value="login_failed">登录失败</option><option value="login_rate_limited">登录限流</option><option value="admin_denied">权限拒绝</option><option value="login_succeeded">登录成功</option></select><button type="button" id="enableSecurityNotifications">开启桌面通知</button><button type="button" id="refreshSecurityEvents">刷新</button></div><div class="health-info" id="securityAlertStatus"></div><div class="template-list"></div>'; $('graph').appendChild(panel); $('refreshSecurityEvents').onclick = loadSecurityEvents; $('securityEventFilter').onchange = loadSecurityEvents; $('enableSecurityNotifications').onclick = async () => { if (window.Notification) { await Notification.requestPermission(); $('securityAlertStatus').textContent = Notification.permission === 'granted' ? '桌面通知已开启' : '未获得通知权限'; } }; } try { const event = $('securityEventFilter').value; const [data, alerts] = await Promise.all([(await fetch(`${API}/ai/security-events?limit=30`)).json(), (await fetch(`${API}/ai/security-alerts`)).json()]); $('securityAlertStatus').innerHTML = alerts.alert ? `<b class="health-warning">⚠ ${alerts.alerts.map(item => escapeHtml(item.message)).join(' · ')}</b>` : '最近 10 分钟未发现异常'; notifySecurityAlerts(alerts.alerts); const items = (data.items || []).filter(item => !event || item.event === event); panel.querySelector('.template-list').innerHTML = items.map(item => `<div class="template-item"><span><b>${escapeHtml(item.event)}</b><small>${escapeHtml(item.ip_address || 'unknown')} · ${escapeHtml(item.path || '')}</small></span><small>${escapeHtml(item.created_at)}</small></div>`).join('') || '<span class="muted">暂无安全事件</span>'; } catch (error) { panel.querySelector('.template-list').textContent = '安全事件暂不可用'; } }
async function loadMaintenanceConsole() { let panel = $('maintenanceConsole'); if (!panel) { panel = document.createElement('details'); panel.id = 'maintenanceConsole'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>数据库运维</summary><div class="answer-history-controls"><button type="button" id="runIntegrityCheck">完整性巡检</button><button type="button" id="runRepairPreview">修复预览</button><button type="button" id="createManualBackup">立即备份</button><button type="button" id="listBackups">备份列表</button></div><div class="health-info" id="maintenanceStatus">默认只读，不会修改数据。</div><pre id="maintenanceResult"></pre>'; $('graph').appendChild(panel); $('runIntegrityCheck').onclick = async () => { $('maintenanceStatus').textContent = '巡检中…'; const response = await fetch(`${API}/maintenance/integrity`); const data = await response.json(); $('maintenanceStatus').textContent = response.ok ? (data.healthy ? '数据健康' : '发现异常，请查看修复预览') : '巡检失败'; $('maintenanceResult').textContent = JSON.stringify(data, null, 2); }; $('runRepairPreview').onclick = async () => { $('maintenanceStatus').textContent = '生成修复预览…'; const response = await fetch(`${API}/maintenance/integrity/repair-preview?limit=100`); const data = await response.json(); $('maintenanceStatus').textContent = response.ok ? '预览完成：仍未修改数据' : '预览失败'; $('maintenanceResult').textContent = JSON.stringify(data, null, 2); }; $('createManualBackup').onclick = async () => { $('maintenanceStatus').textContent = '备份中…'; const response = await fetch(`${API}/maintenance/backup`, {method:'POST'}); const data = await response.json(); $('maintenanceStatus').textContent = response.ok ? `备份完成：${data.size_bytes} bytes` : (data.detail || '备份失败'); $('maintenanceResult').textContent = JSON.stringify(data, null, 2); }; $('listBackups').onclick = async () => { const response = await fetch(`${API}/maintenance/backups`); const data = await response.json(); $('maintenanceResult').textContent = JSON.stringify(data, null, 2); }; } }
async function loadAnswerDetail(answerId) { try { const response = await fetch(`${API}/ai/answers/${encodeURIComponent(answerId)}`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '读取失败'); $('answerHistoryDetail').textContent = `${data.question}\n\n${data.answer}\n\n反馈：${(data.feedback || []).map(item => `${item.rating}星 ${item.feedback || ''}`).join('；') || '暂无'}`; typesetMath($('answerHistoryDetail')); } catch (error) { $('answerHistoryDetail').textContent = error.message; } }
function showFormulaFixes(fixes) { let panel = $('formulaFixes'); if (!fixes || !fixes.length) { if (panel) panel.remove(); return; } if (!panel) { panel = document.createElement('details'); panel.id = 'formulaFixes'; panel.className = 'formula-fixes'; $('answer').prepend(panel); } panel.innerHTML = `<summary>公式已自动修复（${fixes.length} 处）</summary><div>${fixes.map(fix => `<span>${escapeHtml(fix)}</span>`).join('')}</div>`; }
function ensureTracePanel() { const panel = document.createElement('details'); panel.id = 'tracePanel'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>请求追踪详情</summary><div class="trace-search"><input id="traceRequestId" placeholder="输入 request_id" aria-label="request_id"><button type="button" id="traceLookup">查询</button></div><div id="traceResult" class="trace-result">输入请求 ID 查询链路</div>'; $('graph').appendChild(panel); $('traceLookup').addEventListener('click', lookupRequestTrace); }
async function loadRequestLogs() { let panel = $('requestLogs'); if (!panel) { panel = document.createElement('details'); panel.id = 'requestLogs'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>最近请求日志</summary><div class="request-log-controls"><select id="requestLogStatus"><option value="">全部状态</option><option value="succeeded">成功</option><option value="failed">失败</option></select><button type="button" id="refreshRequestLogs">刷新</button><a id="exportRequestLogs" target="_blank">导出 CSV</a></div><div id="requestLogList" class="request-log-list"></div>'; $('graph').appendChild(panel); $('refreshRequestLogs').onclick = loadRequestLogs; $('requestLogStatus').onchange = loadRequestLogs; } const status = $('requestLogStatus').value; const query = new URLSearchParams({ limit: '20' }); if (status) query.set('status', status); $('exportRequestLogs').href = `${API}/ai/requests/export?${query}`; try { const response = await fetch(`${API}/ai/requests?${query}`); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '读取失败'); $('requestLogList').innerHTML = (data.items || []).map(item => `<div class="request-log-row"><span title="${escapeHtml(item.question || '')}">${escapeHtml((item.question || '无问题').slice(0, 32))}</span><b class="retry-status retry-${escapeHtml(item.status)}">${item.status === 'succeeded' ? '成功' : '失败'}</b><small>${item.duration_seconds == null ? '—' : `${item.duration_seconds}s`} · ${escapeHtml(item.created_at || '')}</small></div>`).join('') || '<span class="muted">暂无请求日志</span>'; } catch (error) { $('requestLogList').textContent = `日志暂不可用：${error.message}`; } }
async function retryJob(jobId) { try { const response = await fetch(`${API}/ai/retry-queue/${encodeURIComponent(jobId)}/retry`, { method: 'POST' }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '重新触发失败'); showMessage(`已重新触发后台任务：${data.id}`); loadRetryJobs(); } catch (error) { showMessage(`重新触发失败：${error.message}`); } }
async function loadLocalTemplates() { let panel = $('localTemplates'); if (!panel) { panel = document.createElement('details'); panel.id = 'localTemplates'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>本地回答模板</summary><form class="template-form"><input name="template_id" placeholder="模板 ID" required><input name="pattern" placeholder="匹配正则" required><textarea name="answer" placeholder="模板答案" required></textarea><button>新增模板</button></form><div class="template-list"></div>'; $('graph').appendChild(panel); panel.querySelector('form').onsubmit = async event => { event.preventDefault(); const form = event.currentTarget; const data = Object.fromEntries(new FormData(form)); const response = await fetch(`${API}/local-templates`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(data) }); if (!response.ok) { showMessage('模板新增失败'); return; } form.reset(); showMessage('模板已新增'); loadLocalTemplates(); }; } try { const response = await fetch(`${API}/local-templates`); const data = await response.json(); if (!response.ok) throw new Error(); panel.querySelector('.template-list').innerHTML = (data.items || []).map(item => `<div class="template-item"><div><b>${escapeHtml(item.template_id)}</b><small>${escapeHtml(item.pattern)}</small></div><label><input type="checkbox" data-template-toggle="${escapeHtml(item.template_id)}" ${item.enabled ? 'checked' : ''}>启用</label><button type="button" data-template-delete="${escapeHtml(item.template_id)}">删除</button></div>`).join('') || '<span class="muted">暂无自定义模板</span>'; panel.querySelectorAll('[data-template-toggle]').forEach(input => input.onchange = async () => { await fetch(`${API}/local-templates/${encodeURIComponent(input.dataset.templateToggle)}`, { method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify({enabled: input.checked}) }); }); panel.querySelectorAll('[data-template-delete]').forEach(button => button.onclick = async () => { if (!confirm('确定删除此模板？')) return; await fetch(`${API}/local-templates/${encodeURIComponent(button.dataset.templateDelete)}`, {method:'DELETE'}); loadLocalTemplates(); }); } catch (error) { panel.querySelector('.template-list').textContent = '模板服务暂不可用'; } }
function ensureTemplatePreview() { const panel = document.createElement('details'); panel.id = 'templatePreview'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板匹配预览</summary><div class="template-preview"><input id="templatePreviewQuestion" placeholder="输入问题测试已启用模板"><button type="button" id="templatePreviewButton">测试匹配</button><output id="templatePreviewResult"></output></div>'; $('graph').appendChild(panel); $('templatePreviewButton').onclick = async () => { const question = $('templatePreviewQuestion').value.trim(); if (!question) return; const response = await fetch(`${API}/local-templates/preview`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({question})}); const data = await response.json(); $('templatePreviewResult').textContent = data.matched ? `命中 ${data.template_id}：${data.answer}` : '未命中模板'; }; }
function ensureTemplateHistory() { const panel = document.createElement('details'); panel.id = 'templateHistory'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板历史与回滚</summary><div class="template-preview"><input id="templateHistoryId" placeholder="模板 ID"><button type="button" id="templateHistoryButton">查询历史</button></div><div id="templateHistoryList" class="template-list"></div>'; $('graph').appendChild(panel); $('templateHistoryButton').onclick = async () => { const id = $('templateHistoryId').value.trim(); if (!id) return; const response = await fetch(`${API}/local-templates/${encodeURIComponent(id)}/events`); const data = await response.json(); $('templateHistoryList').innerHTML = (data.events || []).map(event => `<div class="template-item"><span>${escapeHtml(event.action)}<small>${escapeHtml(event.detail || '')}</small></span><small>${escapeHtml(event.created_at)}</small>${event.action === 'updated' || event.action === 'deleted' ? `<button type="button" data-rollback-event="${event.id}">回滚</button>` : ''}</div>`).join('') || '<span class="muted">暂无历史事件</span>'; $('templateHistoryList').querySelectorAll('[data-rollback-event]').forEach(button => button.onclick = async () => { await fetch(`${API}/local-templates/${encodeURIComponent(id)}/rollback/${button.dataset.rollbackEvent}`, {method:'POST'}); showMessage('模板已回滚'); loadLocalTemplates(); }); }; }
async function loadTemplateStats() { let panel = $('templateStats'); if (!panel) { panel = document.createElement('details'); panel.id = 'templateStats'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板审核统计</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/local-templates/stats`)).json(); const counts = data.by_status || {}; panel.querySelector('.health-info').textContent = `总计 ${data.total || 0} · 启用 ${data.enabled || 0} · 待审核 ${counts.pending || 0} · 已通过 ${counts.approved || 0} · 已驳回 ${counts.rejected || 0}`; } catch (error) { panel.querySelector('.health-info').textContent = '统计暂不可用'; } }
async function loadTemplateUsage() { let panel = $('templateUsage'); if (!panel) { panel = document.createElement('details'); panel.id = 'templateUsage'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板命中率</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/local-templates/usage`)).json(); const top = (data.items || []).filter(item => item.hit_count).slice(0, 3).map(item => `${escapeHtml(item.template_id)} ${item.hit_count}次`).join(' · '); panel.querySelector('.health-info').innerHTML = `总命中 ${data.total_hits || 0}${top ? ` · 热门：${top}` : ''}`; } catch (error) { panel.querySelector('.health-info').textContent = '命中统计暂不可用'; } }
async function loadTemplateRecommendations() { let panel = $('templateRecommendations'); if (!panel) { panel = document.createElement('details'); panel.id = 'templateRecommendations'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板优化建议</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/local-templates/recommendations`)).json(); panel.querySelector('.health-info').textContent = data.total ? data.items.map(item => `${item.template_id}：${item.reason}`).join(' · ') : '暂无优化建议'; } catch (error) { panel.querySelector('.health-info').textContent = '建议暂不可用'; } }
async function loadSampleStats() { let panel = $('sampleStats'); if (!panel) { panel = document.createElement('details'); panel.id = 'sampleStats'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>匿名问题样本</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/local-templates/samples/stats`)).json(); panel.querySelector('.health-info').textContent = `样本 ${data.total || 0} · 已命中模板 ${data.matched || 0}`; } catch (error) { panel.querySelector('.health-info').textContent = '样本统计暂不可用'; } }
async function loadSampleRecommendations() { let panel = $('sampleRecommendations'); if (!panel) { panel = document.createElement('details'); panel.id = 'sampleRecommendations'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>样本补充建议</summary><div class="health-info"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/local-templates/samples/recommendations`)).json(); panel.querySelector('.health-info').textContent = `${data.recommendation} 未命中 ${data.unmatched} 条`; } catch (error) { panel.querySelector('.health-info').textContent = '样本建议暂不可用'; } }
async function loadTemplateAuditLog() { let panel = $('templateAuditLog'); if (!panel) { panel = document.createElement('details'); panel.id = 'templateAuditLog'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板操作审计</summary><div class="template-list"></div>'; $('graph').appendChild(panel); } try { const data = await (await fetch(`${API}/local-templates/audit-log`)).json(); panel.querySelector('.template-list').innerHTML = (data.items || []).map(item => `<div class="template-item"><span>${escapeHtml(item.action)}<small>${escapeHtml(item.detail || '')}</small></span><small>${escapeHtml(item.created_at)}</small></div>`).join('') || '<span class="muted">暂无操作记录</span>'; } catch (error) { panel.querySelector('.template-list').textContent = '审计日志暂不可用'; } }
function ensureAuditExport() { const panel = document.createElement('details'); panel.id = 'auditExport'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>审计日志导出</summary><div class="template-preview"><select id="auditAction"><option value="">全部操作</option><option value="export">导出</option><option value="import">导入</option><option value="template_reviewed">审核</option><option value="sample_cleanup">样本清理</option></select><a id="auditExportLink" target="_blank">下载 CSV</a></div>'; $('graph').appendChild(panel); $('auditAction').onchange = () => $('auditExportLink').href = `${API}/local-templates/audit-log/export${$('auditAction').value ? `?action=${encodeURIComponent($('auditAction').value)}` : ''}`; $('auditAction').onchange(); }
async function ensureTemplateAB() { const panel = document.createElement('details'); panel.id = 'templateAB'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板 A/B 测试</summary><div class="template-preview"><select id="templateABOne"></select><select id="templateABTwo"></select><textarea id="templateABQuestions" placeholder="每行一个问题样本"></textarea><button type="button" id="templateABRun">开始测试</button><output id="templateABResult"></output></div>'; $('graph').appendChild(panel); try { const data = await (await fetch(`${API}/local-templates?enabled=true`)).json(); const items = (data.items || []).filter(item => item.review_status === 'approved'); const options = items.map(item => `<option value="${escapeHtml(item.template_id)}">${escapeHtml(item.template_id)}</option>`).join(''); $('templateABOne').innerHTML = options; $('templateABTwo').innerHTML = options; } catch (error) { $('templateABResult').textContent = '模板读取失败'; } $('templateABRun').onclick = async () => { const questions = $('templateABQuestions').value.split(/\r?\n/).map(x => x.trim()).filter(Boolean); const ids = [$('templateABOne').value, $('templateABTwo').value]; if (ids[0] === ids[1] || !questions.length) { $('templateABResult').textContent = '请选择两个不同模板并输入问题样本'; return; } const response = await fetch(`${API}/local-templates/ab-test`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({template_ids:ids, questions})}); const data = await response.json(); $('templateABResult').textContent = response.ok ? `${data.results.map(item => `${item.template_id}：${Math.round(item.hit_rate * 100)}%`).join(' · ')} · 胜出：${data.winner}` : (data.detail || '测试失败'); }; }
function ensureTemplateBackup() { const panel = document.createElement('details'); panel.id = 'templateBackup'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板备份与迁移</summary><div class="template-preview"><button type="button" id="templateExport">导出 JSON</button><input id="templateImportJson" placeholder="粘贴导出的 JSON"><button type="button" id="templateImport">导入</button><output id="templateBackupResult"></output></div>'; $('graph').appendChild(panel); $('templateExport').onclick = async () => { const response = await fetch(`${API}/local-templates/export`); const blob = new Blob([JSON.stringify(await response.json(), null, 2)], {type:'application/json'}); const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'math-agent-templates.json'; link.click(); URL.revokeObjectURL(link.href); }; $('templateImport').onclick = async () => { try { const data = JSON.parse($('templateImportJson').value); const response = await fetch(`${API}/local-templates/import`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)}); const result = await response.json(); if (!response.ok) throw new Error(result.detail || '导入失败'); $('templateBackupResult').textContent = `已导入 ${result.total} 条`; loadLocalTemplates(); } catch (error) { $('templateBackupResult').textContent = error.message; } }; }
async function loadTemplateReview() { let panel = $('templateReview'); if (!panel) { panel = document.createElement('details'); panel.id = 'templateReview'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>模板审核</summary><div class="template-preview"><select id="templateReviewStatus"><option value="pending">待审核</option><option value="approved">已通过</option><option value="rejected">已驳回</option></select><button type="button" id="templateReviewRefresh">刷新</button></div><div id="templateReviewList" class="template-list"></div>'; $('graph').appendChild(panel); $('templateReviewRefresh').onclick = loadTemplateReview; $('templateReviewStatus').onchange = loadTemplateReview; } const status = $('templateReviewStatus').value; try { const data = await (await fetch(`${API}/local-templates?enabled=true`)).json(); const items = (data.items || []).filter(item => item.review_status === status); $('templateReviewList').innerHTML = items.map(item => `<div class="template-item"><span><b>${escapeHtml(item.template_id)}</b><small>${escapeHtml(item.pattern)}</small></span><span class="template-review-status">${status === 'pending' ? '待审核' : status === 'approved' ? '已通过' : '已驳回'}</span><span>${['approved','rejected','pending'].map(next => `<button type="button" data-review="${next}" data-template-id="${escapeHtml(item.template_id)}">${next === 'approved' ? '通过' : next === 'rejected' ? '驳回' : '重置'}</button>`).join('')}</span></div>`).join('') || '<span class="muted">暂无模板</span>'; $('templateReviewList').querySelectorAll('[data-review]').forEach(button => button.onclick = async () => { await fetch(`${API}/local-templates/${encodeURIComponent(button.dataset.templateId)}/review?status=${button.dataset.review}`, {method:'POST'}); loadTemplateReview(); loadLocalTemplates(); }); } catch (error) { $('templateReviewList').textContent = '审核服务暂不可用'; } }
async function cancelRetryJob(jobId) { try { const response = await fetch(`${API}/ai/retry-queue/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }); const data = await response.json(); if (!response.ok) throw new Error(data.detail || '取消失败'); showMessage('后台重试任务已取消。'); loadRetryJobs(); } catch (error) { showMessage(`取消失败：${error.message}`); } }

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
    const confirmed = window.confirm(`将保存 ${validated.length} 张图谱，新增约 ${preview.summary?.new_concepts || 0} 个知识点。是否继续？`);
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

async function loadRetryAlerts() { let panel = $('retryAlerts'); if (!panel) { panel = document.createElement('details'); panel.id = 'retryAlerts'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>重试失败告警</summary><div class="retry-alert-info"></div>'; $('graph').appendChild(panel); } try { const response = await fetch(`${API}/ai/retry-alerts?window_minutes=60`); const data = await response.json(); if (!response.ok) throw new Error(); panel.querySelector('.retry-alert-info').innerHTML = data.alert ? `<b class="health-warning">⚠ 最近 1 小时有 ${data.failed_count} 个任务最终失败</b>${(data.items || []).slice(0, 3).map(item => `<div class="retry-alert-item"><span>${escapeHtml(item.question)}</span><small>${escapeHtml(item.error || '未知错误')}</small></div>`).join('')}` : '<span class="muted">最近 1 小时没有最终失败任务</span>'; } catch (error) { panel.querySelector('.retry-alert-info').textContent = '重试告警暂不可用'; } }
async function loadOperationsDashboard() { let panel = $('operationsDashboard'); if (!panel) { panel = document.createElement('details'); panel.id = 'operationsDashboard'; panel.className = 'retry-jobs'; panel.innerHTML = '<summary>运营健康总览</summary><div class="ops-dashboard-info"></div>'; $('graph').appendChild(panel); } try { const response = await fetch(`${API}/ai/ops-dashboard?window_minutes=60`); const data = await response.json(); if (!response.ok) throw new Error(); const sources = Object.entries(data.by_source || {}).map(([name, value]) => `${escapeHtml(name)} ${Math.round((value.average_quality || 0) * 100)}%/${value.count}次`).join(' · ') || '暂无回答'; const providers = Object.entries(data.provider_failure_rates || {}).map(([name, value]) => `${escapeHtml(name)} ${value.failure_rate == null ? '—' : `${Math.round(value.failure_rate * 100)}%`}`).join(' · '); panel.querySelector('.ops-dashboard-info').innerHTML = `<b class="ops-${escapeHtml(data.health || 'healthy')}">${data.health === 'degraded' ? '需要关注' : '运行正常'}</b><div>回答 ${data.answer_count || 0} · 平均质量 ${data.average_quality == null ? '—' : `${Math.round(data.average_quality * 100)}%`} · 平均耗时 ${data.average_duration_seconds == null ? '—' : `${data.average_duration_seconds}s`} · 失败重试 ${data.failed_retry_jobs || 0}</div><div>来源：${sources}</div><div>供应商失败率：${providers || '暂无调用'}</div>`; } catch (error) { panel.querySelector('.ops-dashboard-info').textContent = '运营统计暂不可用'; } }
const graphInspectorState = {
  history: [],
  cursor: -1,
  tab: 'overview',
  pinned: null,
  trigger: null,
};

const GRAPH_RELATION_LABELS = {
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

function closeGraphConceptCard(restoreFocus = false) {
  const card = $('graphConceptCard');
  if (!card) return;
  card.classList.add('hidden');
  document.getElementById('graphExplorer')?.classList.remove('has-inspector');
  window.MathGraphRenderer?.clearSelection?.();
  if (restoreFocus && graphInspectorState.trigger?.isConnected) {
    graphInspectorState.trigger.focus({ preventScroll: true });
  }
}

function _lookupGraphConcept(id) {
  const found = (activeGraphContext.nodes || []).find(n => String(n.id) === String(id));
  if (found) return found;
  return null;
}

function _safeFillQuestion(promptText) {
  const input = $('question');
  if (!input) return;
  if (input.value.trim() && !window.confirm('输入框已有草稿，是否替换为新的提问内容？（也可取消后使用“＋ 加入对话上下文”）')) {
    return;
  }
  MathWorkspace.setMode('explain');
  MathWorkspace.showView('ask');
  input.value = promptText;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.focus();
}

async function openGraphConceptCard(concept, options = {}) {
  const card = $('graphConceptCard');
  if (!card || !concept) return;
  if (!options.fromHistory) {
    const isSameCurrent = graphInspectorState.history[graphInspectorState.cursor]?.id === Number(concept.id);
    if (!isSameCurrent) {
      graphInspectorState.history = graphInspectorState.history.slice(0, graphInspectorState.cursor + 1);
      graphInspectorState.history.push({ id: Number(concept.id), name: concept.name, type: concept.type, field: concept.field, description: concept.description });
      if (graphInspectorState.history.length > 16) graphInspectorState.history.shift();
      graphInspectorState.cursor = graphInspectorState.history.length - 1;
    }
    if (card.classList.contains('hidden')) graphInspectorState.trigger = document.activeElement;
  }
  if (options.tab) graphInspectorState.tab = options.tab;

  card.classList.remove('hidden');
  card.classList.add('is-docked');
  card.setAttribute('role', 'complementary');
  card.setAttribute('aria-label', `${concept.name} 知识点检查器`);
  card.style.left = '';
  card.style.top = '';
  card.style.right = '';
  card.dataset.conceptId = String(concept.id);
  const explorer = document.getElementById('graphExplorer');
  if (explorer?.open) explorer.classList.add('has-inspector');
  window.MathGraphRenderer?.selectNode?.(concept.id);

  const canBack = graphInspectorState.cursor > 0;
  const canForward = graphInspectorState.cursor < graphInspectorState.history.length - 1;
  const trailHtml = graphInspectorState.history.slice(Math.max(0, graphInspectorState.cursor - 2), graphInspectorState.cursor + 1)
    .map((step, idx, arr) => `<button type="button" class="gc-crumb${idx === arr.length - 1 ? ' is-current' : ''}" data-gc-jump="${step.id}">${escapeHtml(step.name)}</button>`)
    .join('<span aria-hidden="true">›</span>');
  const isPinned = graphInspectorState.pinned && Number(graphInspectorState.pinned.id) === Number(concept.id);
  const showCompare = graphInspectorState.pinned && Number(graphInspectorState.pinned.id) !== Number(concept.id);
  const compareHtml = showCompare
    ? `<section id="graphCompareSlot" class="gc-compare"><div class="gc-compare-head"><small>对比基准 · ${escapeHtml(graphInspectorState.pinned.field || '数学')}</small><button type="button" data-gc-unpin>取消对比</button></div><b>${escapeHtml(graphInspectorState.pinned.name)}</b><p>${escapeHtml(graphInspectorState.pinned.description || '暂无说明')}</p></section>`
    : '';

  const nodeEvidence = activeGraphEvidence.filter(item => item.subject_type === 'node' && String(item.subject_key) === String(concept.id));
  const sourceMessages = conversationMatches(concept.name);
  const tabs = [
    ['overview', '概览'],
    ['sources', `出处${nodeEvidence.length ? ` (${nodeEvidence.length})` : ''}`],
    ['path', '路径与练习'],
    ['edit', '关系编辑'],
  ];

  card.innerHTML = `
    <div class="graph-card-head gc-head">
      <div class="gc-head-main">
        <span class="graph-card-tag">${escapeHtml(concept.type || 'concept').toUpperCase()} · ${escapeHtml(concept.field || '数学知识')}</span>
        <h4 id="graphCardTitle">${escapeHtml(concept.name)}</h4>
      </div>
      <div class="gc-head-actions">
        <button type="button" class="gc-icon-btn${isPinned ? ' is-active' : ''}" data-gc-pin aria-pressed="${isPinned}" title="${isPinned ? '取消固定对比' : '固定此概念以便对比另一个概念'}">${isPinned ? '已固定' : '对比'}</button>
        <button class="graph-card-close" type="button" aria-label="关闭概念卡片">×</button>
      </div>
    </div>
    <div class="gc-nav-bar">
      <div class="gc-nav-arrows">
        <button type="button" data-gc-back ${canBack ? '' : 'disabled'} aria-label="返回上一个概念">←</button>
        <button type="button" data-gc-fwd ${canForward ? '' : 'disabled'} aria-label="前进到下一个概念">→</button>
      </div>
      <div class="gc-crumbs">${trailHtml}</div>
    </div>
    ${compareHtml}
    <div class="gc-tabs" role="tablist" aria-label="概念详情分页">
      ${tabs.map(([id, label]) => `<button type="button" role="tab" data-gc-tab="${id}" aria-selected="${graphInspectorState.tab === id}">${label}</button>`).join('')}
    </div>
    <div class="gc-body" id="gcBody"><p class="muted">正在载入知识点详情…</p></div>
  `;

  card.setAttribute('aria-labelledby', 'graphCardTitle');
  card.querySelector('.graph-card-close').onclick = () => closeGraphConceptCard(true);
  card.onkeydown = (event) => { if (event.key === 'Escape') { event.preventDefault(); closeGraphConceptCard(true); } };
  card.querySelector('[data-gc-back]').onclick = () => {
    if (graphInspectorState.cursor <= 0) return;
    graphInspectorState.cursor -= 1;
    openGraphConceptCard(graphInspectorState.history[graphInspectorState.cursor], { fromHistory: true });
  };
  card.querySelector('[data-gc-fwd]').onclick = () => {
    if (graphInspectorState.cursor >= graphInspectorState.history.length - 1) return;
    graphInspectorState.cursor += 1;
    openGraphConceptCard(graphInspectorState.history[graphInspectorState.cursor], { fromHistory: true });
  };
  card.querySelector('[data-gc-pin]').onclick = () => {
    graphInspectorState.pinned = isPinned ? null : { id: concept.id, name: concept.name, field: concept.field, type: concept.type, description: concept.description };
    openGraphConceptCard(concept, { fromHistory: true });
  };
  card.querySelector('[data-gc-unpin]')?.addEventListener('click', () => {
    graphInspectorState.pinned = null;
    openGraphConceptCard(concept, { fromHistory: true });
  });
  card.querySelectorAll('[data-gc-jump]').forEach(btn => btn.onclick = () => {
    const id = Number(btn.dataset.gcJump);
    const idx = graphInspectorState.history.findIndex(item => item.id === id);
    if (idx >= 0) {
      graphInspectorState.cursor = idx;
      openGraphConceptCard(graphInspectorState.history[idx], { fromHistory: true });
    }
  });

  let fetchedData = null;
  const renderTabBody = () => {
    const body = card.querySelector('#gcBody');
    if (!body || !fetchedData) return;
    const { relations, path, progressMap, conceptSources, pathOk } = fetchedData;
    const currentProgress = progressMap.get(String(concept.id));
    const statusLabel = { stable: '稳定掌握', independent_complete: '独立完成 · 待重测', hinted_complete: '提示后完成', needs_review: '需要复习', unverified: '尚无审核证据' };
    const masteryText = currentProgress?.status === 'completed' ? '已有审核完成证据' : currentProgress?.status === 'learning' ? '学习中 · 持续练习' : '尚无审核证据';
    const masteryCls = currentProgress?.status === 'completed' ? 'is-tool' : currentProgress?.status === 'learning' ? 'is-wait' : 'is-fallback';

    const makeChipGroup = (title, items) => items.length
      ? `<div class="gc-chip-group"><b>${title}</b><div class="gc-chips">${items.map(item => `<button type="button" class="gc-link-chip" data-gc-open-id="${item.id}">${escapeHtml(item.name)}<small>${escapeHtml(GRAPH_RELATION_LABELS[item.relation] || item.relation || '相关')}</small></button>`).join('')}</div></div>`
      : '';

    const tab = graphInspectorState.tab;
    if (tab === 'overview') {
      const desc = fetchedData.fullConcept?.description || concept.description || '该知识点暂无说明。';
      body.innerHTML = `
        <div class="gc-mastery-row">
          <span class="source-badge ${masteryCls}">${masteryText}</span>
          <small class="muted">掌握状态仅由审核后作答更新</small>
        </div>
        <p class="gc-description">${escapeHtml(desc)}</p>
        <div class="gc-cta-row">
          <button type="button" class="tb-primary-btn" data-gc-pin-context>＋ 加入对话上下文</button>
          <button type="button" data-gc-new-ask>提问此概念</button>
        </div>
        <div class="gc-neighbors">
          ${makeChipGroup('前置知识', relations.prerequisites || [])}
          ${makeChipGroup('后续延伸', relations.next_concepts || [])}
          ${makeChipGroup('支撑与关联', relations.related || [])}
          ${!(relations.prerequisites?.length || relations.next_concepts?.length || relations.related?.length) ? '<p class="muted">暂无已保存的直接关联概念。</p>' : ''}
        </div>
      `;
      body.querySelector('[data-gc-pin-context]').onclick = () => {
        window.MathContextPin?.addConcept({ id: concept.id, name: concept.name, type: concept.type, field: concept.field });
      };
      body.querySelector('[data-gc-new-ask]').onclick = () => {
        _safeFillQuestion(`请严谨讲解“${concept.name}”的定义、适用条件、几何/直观理解和一个典型例子。`);
      };
    } else if (tab === 'sources') {
      const evidenceHtml = nodeEvidence.length
        ? nodeEvidence.map(item => `<blockquote><small>${item.context ? `教材 PDF ${escapeHtml(String(item.context.reading_context.start))}–${escapeHtml(String(item.context.reading_context.end))} 页 · ${item.source_kind === 'textbook_verified' ? '人工对照原页' : `伴读消息 ${escapeHtml(String(item.context.course_message_id))}`}` : `消息 ${escapeHtml(String(item.source_message_id || ''))}`} · ${escapeHtml(item.review_status || '未审核')}</small><p>${escapeHtml(item.excerpt || '')}</p>${item.context ? `<button type="button" data-course-source="${item.id}">回到教材与讨论 ↗</button>` : ''}</blockquote>`).join('')
        : `<p class="muted">${sourceMessages.length ? `当前对话中提及 ${sourceMessages.length} 次（点击下方“定位消息”查看）。` : '暂无已保存的对话或图谱证据。'}</p>${sourceMessages.length ? '<button type="button" data-gc-locate-msg>高亮当前对话提及 ↗</button>' : ''}`;
      const textbookHtml = conceptSources.length
        ? conceptSources.map(src => `<article class="gc-source-card"><div class="gc-source-head"><b>${escapeHtml(src.document_title)} · PDF p${Number(src.page_start || 1)}</b><span class="source-badge ${src.review_status === 'approved' ? 'is-tool' : 'is-fallback'}">${src.review_status === 'approved' ? '已审核' : '待校对'}</span></div><p>${escapeHtml((src.content || '').slice(0, 220))}${(src.content || '').length > 220 ? '…' : ''}</p><div class="gc-source-actions"><button type="button" data-gc-pin-chunk="${src.chunk_id}">＋ 钉选此段</button><button type="button" data-gc-open-pdf="${src.document_id}:${src.page_start || 1}">打开原页 ↗</button></div></article>`).join('')
        : '<p class="muted">暂无直接绑定的教材片段，可在“教材资料”校对或“＋ 钉选”中关联。</p>';
      body.innerHTML = `<div class="gc-section"><h5>对话与图谱证据</h5>${evidenceHtml}</div><div class="gc-section"><h5>关联教材片段</h5>${textbookHtml}</div>`;
      body.querySelectorAll('[data-course-source]').forEach(button => button.onclick = () => {
        const origin = nodeEvidence.find(e => String(e.id) === button.dataset.courseSource)?.context;
        if (origin) { closeGraphConceptCard(false); MathWorkspace.showView('course-reader'); window.MathCourseReader.openSource(origin.reading_context.document_id, origin.reading_context.start, origin.course_conversation_id); }
      });
      body.querySelector('[data-gc-locate-msg]')?.addEventListener('click', () => {
        MathWorkspace.showView('ask');
        highlightConceptInConversation(concept.name);
      });
      body.querySelectorAll('[data-gc-pin-chunk]').forEach(btn => btn.onclick = () => {
        const src = conceptSources.find(s => String(s.chunk_id) === btn.dataset.gcPinChunk);
        if (src) window.MathContextPin?.addChunk(src);
      });
      body.querySelectorAll('[data-gc-open-pdf]').forEach(btn => btn.onclick = () => {
        const [docId, page] = btn.dataset.gcOpenPdf.split(':').map(Number);
        closeGraphConceptCard(false);
        MathWorkspace.showView('course-reader');
        window.MathCourseReader?.openSource(docId, page);
      });
    } else if (tab === 'path') {
      const stepsHtml = pathOk ? (path.steps || []).map((item, index) => `
        <article class="path-study-step${item.id === path.recommended_concept_id ? ' recommended' : ''}">
          <div><b>${index + 1}. ${escapeHtml(item.name)}</b><small>${statusLabel[item.current_state] || '尚无审核证据'}${item.id === path.recommended_concept_id ? ' · 建议优先' : ''}</small></div>
          <p>${escapeHtml(item.reason)}</p>
          <div class="gc-step-actions">
            <button type="button" data-gc-open-id="${item.id}">查看概念</button>
            <button type="button" data-path-pin="${item.id}">＋ 加入上下文</button>
            <button type="button" data-path-study="${item.id}">提问 ↗</button>
            ${(item.problems || []).map(p => `<button type="button" data-path-practice="${p.id}">练习：${escapeHtml(p.title)} ↗</button>`).join('')}
          </div>
        </article>`).join('') : '<p class="muted">暂时无法生成学习路径。</p>';
      body.innerHTML = `
        <div class="gc-cta-row">
          <button type="button" data-concept-workbench>学习工作台 ↗</button>
          <button type="button" data-concept-exercises>生成辅助习题 ↗</button>
        </div>
        <div class="path-step-list">${stepsHtml}</div>
        ${path?.cycle_detected ? '<small class="muted">检测到前置关系存在循环，已终止重复遍历；建议在“关系编辑”中复核。</small>' : ''}
      `;
      body.querySelector('[data-concept-workbench]').onclick = () => window.MathConceptWorkbench?.open(concept);
      body.querySelector('[data-concept-exercises]').onclick = () => window.MathConceptExercises?.open(concept);
      body.querySelectorAll('[data-path-pin]').forEach(btn => btn.onclick = () => {
        const item = path.steps.find(x => String(x.id) === btn.dataset.pathPin);
        if (item) window.MathContextPin?.addConcept(item);
      });
      body.querySelectorAll('[data-path-study]').forEach(btn => btn.onclick = () => {
        const item = path.steps.find(x => String(x.id) === btn.dataset.pathStudy);
        if (item) _safeFillQuestion(`请讲解“${item.name}”的定义、适用条件和一个例子，说明它对学习“${path.concept.name}”的作用。`);
      });
      body.querySelectorAll('[data-path-practice]').forEach(btn => btn.onclick = async () => {
        closeGraphConceptCard(false);
        MathWorkspace.showView('practice');
        await loadPracticeProblems();
        $('practiceProblem').value = btn.dataset.pathPractice;
        await loadPracticeProblem();
        $('practiceStatus').textContent = `依据“${path.concept.name}”的学习路径推荐，可直接作答或查看提示。`;
      });
    } else if (tab === 'edit') {
      const allRels = [
        ...(relations.prerequisites || []).map(r => ({ ...r, roleHint: '前置' })),
        ...(relations.next_concepts || []).map(r => ({ ...r, roleHint: '后续' })),
        ...(relations.related || []).map(r => ({ ...r, roleHint: '关联' })),
      ];
      const uniq = [];
      const seen = new Set();
      for (const r of allRels) {
        const key = r.relation_id || `${r.id}:${r.relation}:${r.direction}`;
        if (!seen.has(key)) { seen.add(key); uniq.push(r); }
      }
      body.innerHTML = uniq.length
        ? `<p class="muted gc-edit-hint">可直接修正关系类型、反转箭头方向或删除无依据关系，保存后立即写入数据库。</p>${uniq.map(rel => `
          <div class="gc-rel-row" data-rel-id="${rel.relation_id || ''}">
            <div class="gc-rel-meta">
              <b>${rel.direction === 'in' ? `${escapeHtml(rel.name)} → ${escapeHtml(concept.name)}` : `${escapeHtml(concept.name)} → ${escapeHtml(rel.name)}`}</b>
              <small>${rel.roleHint}${rel.relation_id ? ` · #${rel.relation_id}` : ''}</small>
            </div>
            <div class="gc-rel-controls">
              <select data-rel-type aria-label="关系类型">
                ${Object.entries(GRAPH_RELATION_LABELS).map(([k, v]) => `<option value="${k}"${rel.relation === k ? ' selected' : ''}>${v}</option>`).join('')}
              </select>
              <button type="button" data-rel-save ${rel.relation_id ? '' : 'disabled'}>保存</button>
              <button type="button" data-rel-flip ${rel.relation_id ? '' : 'disabled'} title="反转关系方向">⇄</button>
              <button type="button" data-rel-del class="gc-danger-btn" ${rel.relation_id ? '' : 'disabled'}>删除</button>
            </div>
          </div>`).join('')}`
        : '<p class="muted">当前知识点还没有已保存的关系记录。</p>';
      body.querySelectorAll('[data-rel-save]').forEach(btn => btn.onclick = async () => {
        const row = btn.closest('.gc-rel-row');
        const rid = Number(row.dataset.relId);
        const relType = row.querySelector('[data-rel-type]').value;
        btn.disabled = true;
        try {
          const res = await fetch(`${API}/concepts/relations/${rid}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ relation: relType }) });
          if (!res.ok) throw new Error((await res.json()).detail || '保存失败');
          showMessage('关系类型已更新。');
          loadGraph().catch(() => {});
          await openGraphConceptCard(concept, { fromHistory: true, tab: 'edit' });
        } catch (err) { showMessage(err.message); btn.disabled = false; }
      });
      body.querySelectorAll('[data-rel-flip]').forEach(btn => btn.onclick = async () => {
        const rid = Number(btn.closest('.gc-rel-row').dataset.relId);
        btn.disabled = true;
        try {
          const res = await fetch(`${API}/concepts/relations/${rid}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reverse: true }) });
          if (!res.ok) throw new Error((await res.json()).detail || '反转失败');
          showMessage('已反转关系方向。');
          loadGraph().catch(() => {});
          await openGraphConceptCard(concept, { fromHistory: true, tab: 'edit' });
        } catch (err) { showMessage(err.message); btn.disabled = false; }
      });
      body.querySelectorAll('[data-rel-del]').forEach(btn => btn.onclick = async () => {
        const rid = Number(btn.closest('.gc-rel-row').dataset.relId);
        if (!window.confirm('确认删除这条知识关系？删除后不可自动撤销。')) return;
        btn.disabled = true;
        try {
          const res = await fetch(`${API}/concepts/relations/${rid}`, { method: 'DELETE' });
          if (!res.ok) throw new Error((await res.json()).detail || '删除失败');
          showMessage('已删除该关系。');
          loadGraph().catch(() => {});
          await openGraphConceptCard(concept, { fromHistory: true, tab: 'edit' });
        } catch (err) { showMessage(err.message); btn.disabled = false; }
      });
    }

    body.querySelectorAll('[data-gc-open-id]').forEach(btn => btn.onclick = async () => {
      const targetId = Number(btn.dataset.gcOpenId);
      let nextConcept = _lookupGraphConcept(targetId);
      if (!nextConcept) {
        try {
          const r = await fetch(`${API}/concepts/${targetId}`);
          const d = await r.json();
          if (r.ok && d.id) nextConcept = d;
        } catch (_) {}
      }
      if (nextConcept) openGraphConceptCard(nextConcept, { tab: 'overview' });
    });

    typesetMath(card);
  };

  card.querySelectorAll('[data-gc-tab]').forEach(btn => btn.onclick = () => {
    graphInspectorState.tab = btn.dataset.gcTab;
    card.querySelectorAll('[data-gc-tab]').forEach(t => t.setAttribute('aria-selected', String(t === btn)));
    renderTabBody();
  });

  try {
    const [relRes, pathRes, progressRes, srcRes, detailRes] = await Promise.all([
      fetch(`${API}/concepts/${encodeURIComponent(concept.id)}/relations`),
      fetch(`${API}/concepts/${encodeURIComponent(concept.id)}/learning-path`),
      fetch(`${API}/concepts/learning-progress`),
      fetch(`${API}/knowledge/concepts/${encodeURIComponent(concept.id)}/sources`),
      fetch(`${API}/concepts/${encodeURIComponent(concept.id)}`),
    ]);
    const [relations, path, progress, sourcesData, fullConcept] = await Promise.all([
      relRes.json(),
      pathRes.json(),
      progressRes.json(),
      srcRes.json().catch(() => ({ items: [] })),
      detailRes.json().catch(() => null),
    ]);
    if (card.dataset.conceptId !== String(concept.id)) return;
    if (!relRes.ok) throw new Error(relations.detail || '关联读取失败');
    const progressMap = new Map((progress.items || []).map(item => [String(item.concept_id), item]));
    fetchedData = {
      relations,
      path,
      pathOk: pathRes.ok,
      progressMap,
      conceptSources: sourcesData.items || [],
      fullConcept: fullConcept?.id ? fullConcept : concept,
    };
    renderTabBody();
    if (showCompare) typesetMath(card.querySelector('#graphCompareSlot'));
  } catch (error) {
    const body = card.querySelector('#gcBody');
    if (body) body.textContent = `知识点详情暂不可用：${error.message}`;
  }
}

function initGraphCardDrag() { /* Replaced by dockable inspector drawer */ }

$('askForm').addEventListener('submit', ask);
ensureAskCancelButton();
ensureAnswerFeedback();
ensureAdminPanel();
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
// Consolidated single-fetch ops & retry-alert loaders (no duplicate double-fetches).
let operationsWindowMinutes = 60;
loadRetryAlerts = async function () {
  let panel = $('retryAlerts');
  if (!panel) {
    panel = document.createElement('details');
    panel.id = 'retryAlerts';
    panel.className = 'retry-jobs';
    panel.innerHTML = '<summary>重试失败告警</summary><div class="retry-alert-info"></div>';
    ($('utilityDrawer')?.querySelector('.utility-grid') || $('graph')).appendChild(panel);
  }
  try {
    const response = await fetch(`${API}/ai/retry-alerts?window_minutes=60`);
    const data = await response.json();
    if (!response.ok) throw new Error();
    const baseHtml = data.alert
      ? `<b class="health-warning">⚠ 最近 1 小时有 ${data.failed_count} 个任务最终失败</b>${(data.items || []).slice(0, 3).map(item => `<div class="retry-alert-item"><span>${escapeHtml(item.question)}</span><small>${escapeHtml(item.error || '未知错误')}</small></div>`).join('')}`
      : '<span class="muted">最近 1 小时没有最终失败任务</span>';
    const rates = Object.entries(data.provider_failure_rates || {}).map(([name, value]) => `${name} 失败率 ${value.failure_rate == null ? '—' : `${Math.round(value.failure_rate * 100)}%`}`).join(' · ');
    const trend = (data.trend_by_hour || []).slice(-4).map(item => `${escapeHtml(item.hour.slice(11, 16))} ${item.failed_count}`).join(' · ');
    const analyticsHtml = (rates || trend) ? `<small class="retry-analytics">供应商：${escapeHtml(rates || '暂无调用')}${trend ? ` · 每小时失败：${trend}` : ''}</small>` : '';
    panel.querySelector('.retry-alert-info').innerHTML = baseHtml + analyticsHtml;
  } catch (error) {
    panel.querySelector('.retry-alert-info').textContent = '重试告警暂不可用';
  }
};
loadOperationsDashboard = async function () {
  let panel = $('operationsDashboard');
  if (!panel) {
    panel = document.createElement('details');
    panel.id = 'operationsDashboard';
    panel.className = 'retry-jobs';
    panel.innerHTML = '<summary>运营健康总览</summary><div class="ops-dashboard-info"></div>';
    ($('utilityDrawer')?.querySelector('.utility-grid') || $('graph')).appendChild(panel);
  }
  let controls = panel.querySelector('.ops-controls');
  if (!controls) {
    controls = document.createElement('div');
    controls.className = 'ops-controls';
    controls.innerHTML = '<label>时间范围 <select><option value="60">1 小时</option><option value="360">6 小时</option><option value="1440">24 小时</option><option value="10080">7 天</option></select></label><a target="_blank">导出 CSV</a>';
    panel.querySelector('summary').after(controls);
    controls.querySelector('select').value = String(operationsWindowMinutes);
    controls.querySelector('select').onchange = () => { operationsWindowMinutes = Number(controls.querySelector('select').value); loadOperationsDashboard(); };
  }
  controls.querySelector('a').href = `${API}/ai/ops-dashboard/export?window_minutes=${operationsWindowMinutes}`;
  try {
    const response = await fetch(`${API}/ai/ops-dashboard?window_minutes=${operationsWindowMinutes}`);
    const data = await response.json();
    if (!response.ok) throw new Error();
    const sources = Object.entries(data.by_source || {}).map(([name, value]) => `${escapeHtml(name)} ${Math.round((value.average_quality || 0) * 100)}%/${value.count}次`).join(' · ') || '暂无回答';
    const providers = Object.entries(data.provider_failure_rates || {}).map(([name, value]) => `${escapeHtml(name)} ${value.failure_rate == null ? '—' : `${Math.round(value.failure_rate * 100)}%`}`).join(' · ');
    panel.querySelector('.ops-dashboard-info').innerHTML = `<b class="ops-${escapeHtml(data.health || 'healthy')}">${data.health === 'degraded' ? '需要关注' : '运行正常'}</b><div>回答 ${data.answer_count || 0} · 平均质量 ${data.average_quality == null ? '—' : `${Math.round(data.average_quality * 100)}%`} · 平均耗时 ${data.average_duration_seconds == null ? '—' : `${data.average_duration_seconds}s`} · 失败重试 ${data.failed_retry_jobs || 0}</div><div>来源：${sources}</div><div>供应商失败率：${providers || '暂无调用'}</div>`;
  } catch (error) {
    panel.querySelector('.ops-dashboard-info').textContent = '运营统计暂不可用';
  }
};

let managementLoaded = false;
function loadManagementPanels(force = false) {
  if (managementLoaded && !force) return;
  managementLoaded = true;
  loadRetryJobs();
  loadRetryAlerts();
  loadOperationsDashboard();
  loadCacheStatus();
  loadHealthMetrics();
  loadTaskHistory();
  loadAnswerStats();
  loadAnswerHistory();
  loadAnswerReviews();
  loadSecurityEvents();
  loadMaintenanceConsole();
  ensureTracePanel();
  loadRequestLogs();
  loadLocalTemplates();
  ensureTemplatePreview();
  ensureTemplateHistory();
  ensureTemplateBackup();
  loadTemplateReview();
  loadTemplateStats();
  loadTemplateUsage();
  loadTemplateRecommendations();
  loadSampleStats();
  loadSampleRecommendations();
  loadTemplateAuditLog();
  ensureAuditExport();
  ensureTemplateAB();
}
// Mount static shell panels lazily when entering Management; avoid 20+ startup fetches on #ask.
document.addEventListener('workspacechange', (event) => {
  if (event.detail?.view === 'management') loadManagementPanels(false);
});
if (location.hash === '#management') loadManagementPanels(false);
// Poll monitoring panels only while tab is visible and user is actively viewing Management.
setInterval(() => {
  if (document.hidden || document.body.dataset.workspace !== 'management') return;
  loadHealthMetrics();
  loadRetryAlerts();
  loadOperationsDashboard();
}, 30000);
setInterval(() => {
  if (document.hidden || document.body.dataset.workspace !== 'management') return;
  loadTaskHistory();
}, 15000);
const restoreTaskBase = restoreTask;
restoreTask = async function (requestId) {
  try {
    const response = await fetch(`${API}/ai/tasks/${encodeURIComponent(requestId)}`);
    const task = await response.json();
    if (response.ok) renderTaskDetail(task);
  } catch (error) { /* 原恢复逻辑会显示可用的错误 */ }
  return restoreTaskBase(requestId);
};
ensureTaskDetailPanel();
const renderTaskDetailBase = renderTaskDetail;
renderTaskDetail = function (task) {
  renderTaskDetailBase(task);
  const detail = $('taskDetail').querySelector('.task-detail-info');
  detail.querySelector('[data-task-retry]')?.remove();
  if (['failed', 'cancelled'].includes(task.status)) {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.taskRetry = task.request_id;
    button.className = 'task-retry-button';
    button.textContent = '重新执行';
    button.onclick = () => retryTask(task.request_id);
    detail.appendChild(button);
  }
};

function ensureUtilityDrawer() {
  if ($('utilityDrawer')) return;
  const graph = $('graph');
  const drawer = document.createElement('details');
  drawer.id = 'utilityDrawer';
  drawer.className = 'utility-drawer';
  drawer.innerHTML = '<summary><span><b>更多工具</b><small>运维、历史、模板与审核功能</small></span><em>按需展开</em></summary><div class="utility-grid"></div>';
  const grid = drawer.querySelector('.utility-grid');
  [...graph.children].filter(element => element.matches('details.retry-jobs')).forEach(element => grid.appendChild(element));
  $('managementTools').appendChild(drawer);
}
ensureUtilityDrawer();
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


const welcomeMarkup = `<div class="chat-welcome"><div class="chat-welcome-top"><img class="welcome-logo" src="./brand-logo.png" alt="" width="54" height="54" aria-hidden="true" /><div class="chat-welcome-content"><b>从一个数学问题开始</b><p>对话会保存定义、条件与推导步骤；你可以继续追问任意一步，或切换至提示与证明审查模式。</p></div></div><div class="chat-welcome-content"><div class="prompt-gallery" aria-label="示例数学问题"><button type="button" data-example-prompt="证明连续映射把紧集映为紧集。"><small>01 · 拓扑</small><strong>连续映射如何保紧？</strong><em>展开证明 →</em></button><button type="button" data-example-prompt="为什么一致收敛的连续函数列，其极限函数仍连续？"><small>02 · 分析</small><strong>一致收敛为何保连续？</strong><em>梳理条件 →</em></button><button type="button" data-example-prompt="特征值相同的两个矩阵一定相似吗？请给出证明或反例。"><small>03 · 代数</small><strong>同特征值矩阵一定相似吗？</strong><em>寻找反例 →</em></button></div></div></div>`;

const messageStore = new Map();
let inspectedMessageId = null;

function sourceBadgeInfo(meta = {}) {
  if (meta.cache_hit) return { text: '缓存命中', cls: 'is-deepseek' };
  if (meta.teaching_mode === 'hint' || meta.answer_source === 'tutor_hint' || meta.answer_source === 'local_hint') {
    return { text: meta.answer_source === 'local_hint' ? '本地启发提示' : '启发提示', cls: 'is-hint' };
  }
  const src = meta.answer_source || '';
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

async function loadConversationList() {
  const list = $('conversationList');
  try {
    const response = await fetch(`${API}/conversations`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '读取失败');
    const savedItems = (data.items || []).filter(item => Number(item.message_count || 0) > 0);
    list.innerHTML = savedItems.map(item => `<button type="button" class="conversation-item ${item.id === activeConversationId ? 'is-active' : ''}" data-conversation-id="${item.id}"><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.topic || `${item.message_count || 0} 条消息`)} · ${conversationTime(item.updated_at)}</small></button>`).join('') || '<span>还没有保存的对话</span>';
    list.querySelectorAll('[data-conversation-id]').forEach(button => button.addEventListener('click', () => selectConversation(Number(button.dataset.conversationId))));
  } catch (error) {
    list.innerHTML = '<span>对话服务暂不可用</span>';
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

async function renameActiveConversation() {
  if (!activeConversationId) return;
  const title = window.prompt('为这段数学对话命名', $('conversationTitle').textContent);
  if (!title?.trim()) return;
  try {
    const response = await fetch(`${API}/conversations/${activeConversationId}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: title.trim() }) });
    const item = await response.json();
    if (!response.ok) throw new Error(item.detail || '重命名失败');
    $('conversationTitle').textContent = item.title;
    loadConversationList();
  } catch (error) { showMessage(error.message); }
}

async function deleteConversationById(id, title = '') {
  if (!id || conversationSwitchBusy || askController) return;
  if (!window.confirm(`删除${title ? '“' + title + '”' : '这段对话'}及其消息？此操作不能撤销。`)) return;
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

  const flushMarkdown = () => {
    renderTimer = 0;
    const bubble = streamState.assistantItem?.querySelector('.chat-bubble');
    if (!bubble) return;
    bubble.innerHTML = renderChatMarkdown(streamState.rawText);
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
  $('notebookList').innerHTML = items.length ? items.map(item => `<button type="button" data-notebook-id="${item.id}" aria-pressed="${String(item.id) === $('practiceProblem').value}"><span class="notebook-item-number">${String(notebookItems.findIndex(x=>x.id===item.id)+1).padStart(2,'0')}</span><span class="notebook-item-copy"><b>${escapeHtml(item.title)}</b><small>${escapeHtml(notebookDifficulty(item.difficulty))} · ${item.generation ? 'DeepSeek' : '已收藏'}</small></span></button>`).join('') : '<p class="muted">暂无匹配题目。可先生成题目，再加入习题本。</p>';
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
let practiceHintLevel = 0;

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
  $('practicePrompt').innerHTML = problem ? `<div class="notebook-reading-meta"><span>题目 ${String(notebookItems.indexOf(problem)+1).padStart(2,'0')}</span><span>${escapeHtml(notebookDifficulty(problem.difficulty))}</span></div><h3>${escapeHtml(problem.title)}</h3><div class="concept-exercise-preview">${escapeHtml(problem.content)}</div><small class="practice-source">${problem.generation ? 'DeepSeek 生成辅助习题 · 参考解答待核对' : '习题本已保存题目'}</small>` : '习题本还没有题目，先生成一组辅助习题吧。';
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
$('renameConversation').addEventListener('click', renameActiveConversation);
$('deleteConversation').addEventListener('click', deleteActiveConversation);

/* Context Enhancement: Structured 5-bucket Memory Anchors + Context Pinning + Budget Meter */
(() => {
  const ANCHOR_META = [
    ['definitions', '定义与假设'],
    ['symbols', '符号约定'],
    ['lemmas', '已证引理'],
    ['open_questions', '待解疑问'],
    ['rejected_paths', '已否定路径'],
  ];
  let state = {
    include_unreviewed_drafts: false,
    include_study_notes: true,
    pinned_concept_ids: [],
    pinned_chunk_ids: [],
    pinned_note_ids: [],
    pinned_concepts: [],
    pinned_chunks: [],
    pinned_notes: [],
    anchors: { definitions: [], symbols: [], lemmas: [], open_questions: [], rejected_paths: [] },
    budget: { total_limit: 16800, used_chars: 0, message_count: 0 },
  };
  let pickerTab = 'concept';

  function formatK(n) {
    const num = Number(n || 0);
    return num >= 1000 ? `${(num / 1000).toFixed(1)}k` : String(num);
  }

  function anchorTotal() {
    return ANCHOR_META.reduce((sum, [key]) => sum + ((state.anchors?.[key] || []).length), 0);
  }

  function renderAnchors() {
    const panel = $('contextAnchorsPanel');
    if (!panel) return;
    panel.innerHTML = `<div class="anchor-panel-head"><b>本对话结构化记忆</b><div><button type="button" id="refreshAnchorsBtn">自动重新提取</button><button type="button" id="saveAnchorsBtn" class="tb-primary-btn">保存修改</button></div></div><div class="anchor-grid">${ANCHOR_META.map(([key, label]) => `<label><span>${label}</span><textarea data-anchor-bucket="${key}" rows="2" placeholder="每行一条…">${escapeHtml((state.anchors?.[key] || []).join('\n'))}</textarea></label>`).join('')}</div><small class="muted">这些锚点会随后续每轮提问动态注入上下文，避免长推导丢失前提或符号约定。</small>`;
    panel.querySelector('#refreshAnchorsBtn')?.addEventListener('click', async () => {
      if (!activeConversationId) return;
      try {
        const res = await fetch(`${API}/conversations/${activeConversationId}/summary/refresh`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || '刷新失败');
        loadFromConversation(data.context, activeConversationId);
        showMessage('已重新提取本对话结构化记忆锚点。');
      } catch (err) { showMessage(err.message); }
    });
    panel.querySelector('#saveAnchorsBtn')?.addEventListener('click', async () => {
      const anchors = {};
      panel.querySelectorAll('[data-anchor-bucket]').forEach(el => {
        anchors[el.dataset.anchorBucket] = el.value.split('\n').map(s => s.trim()).filter(Boolean).slice(0, 8);
      });
      state.anchors = anchors;
      await persistContext({ anchors });
      renderBar();
      showMessage('已保存本对话记忆锚点。');
    });
  }

  function renderBar() {
    const pills = $('contextPinnedPills');
    if (!pills) return;
    const chipHtml = [
      ...(state.pinned_concepts || []).map(c => `<span class="context-pill is-concept"><b>概念</b>${escapeHtml(c.name)}<button type="button" data-unpin="concept:${c.id}" aria-label="移除概念 ${escapeHtml(c.name)}">×</button></span>`),
      ...(state.pinned_chunks || []).map(c => `<span class="context-pill is-chunk${c.review_status !== 'approved' ? ' is-draft' : ''}"><b>教材</b>${escapeHtml((c.document_title || '').slice(0, 12))} p${Number(c.page_start || 1)}${c.review_status !== 'approved' ? '·草稿' : ''}<button type="button" data-unpin="chunk:${c.id}" aria-label="移除教材片段">×</button></span>`),
      ...(state.pinned_notes || []).map(n => `<span class="context-pill is-note"><b>笔记</b>${escapeHtml((n.title || '').slice(0, 14))}<button type="button" data-unpin="note:${n.id}" aria-label="移除笔记">×</button></span>`),
    ];
    pills.innerHTML = chipHtml.join('');
    pills.querySelectorAll('[data-unpin]').forEach(btn => btn.addEventListener('click', () => {
      const [kind, rawId] = btn.dataset.unpin.split(':');
      removeItem(kind, Number(rawId));
    }));
    const countEl = $('contextAnchorCount');
    if (countEl) countEl.textContent = String(anchorTotal());
    const draftBtn = $('toggleUnreviewedDrafts');
    if (draftBtn) draftBtn.setAttribute('aria-pressed', String(Boolean(state.include_unreviewed_drafts)));
    const used = Number(state.budget?.used_chars || 0);
    const limit = Number(state.budget?.total_limit || 16800);
    const pct = Math.min(100, Math.round((used / Math.max(limit, 1)) * 100));
    const fill = $('contextBudgetFill');
    const lbl = $('contextBudgetLabel');
    if (fill) {
      fill.style.width = `${pct}%`;
      fill.dataset.level = pct > 85 ? 'high' : pct > 55 ? 'mid' : 'low';
    }
    if (lbl) lbl.textContent = `${formatK(used)} / ${formatK(limit)}`;
    if (!$('contextAnchorsPanel')?.hidden) renderAnchors();
  }

  async function persistContext(patch = {}) {
    if (!activeConversationId) return;
    try {
      const res = await fetch(`${API}/conversations/${activeConversationId}/context`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          include_unreviewed_drafts: state.include_unreviewed_drafts,
          include_study_notes: state.include_study_notes,
          pinned_concept_ids: state.pinned_concept_ids,
          pinned_chunk_ids: state.pinned_chunk_ids,
          pinned_note_ids: state.pinned_note_ids,
          ...patch,
        }),
      });
      if (!res.ok) return;
      const data = await res.json();
      loadFromConversation(data, activeConversationId);
    } catch (_) {}
  }

  function loadFromConversation(ctx) {
    if (!ctx) {
      state = {
        include_unreviewed_drafts: false, include_study_notes: true,
        pinned_concept_ids: [], pinned_chunk_ids: [], pinned_note_ids: [],
        pinned_concepts: [], pinned_chunks: [], pinned_notes: [],
        anchors: { definitions: [], symbols: [], lemmas: [], open_questions: [], rejected_paths: [] },
        budget: { total_limit: 16800, used_chars: 0, message_count: 0 },
      };
    } else {
      state = { ...state, ...ctx };
    }
    renderBar();
  }

  async function addConcept(concept) {
    if (!concept?.id) return;
    const id = Number(concept.id);
    if (!state.pinned_concept_ids.includes(id)) {
      state.pinned_concept_ids = [...state.pinned_concept_ids, id].slice(-20);
      state.pinned_concepts = [...(state.pinned_concepts || []), { id, name: concept.name, type: concept.type, field: concept.field }].slice(-20);
      renderBar();
      await persistContext();
    }
    showMessage(`已将「${concept.name}」钉选至当前对话上下文。`);
  }

  async function addChunk(chunk) {
    if (!chunk?.id && !chunk?.chunk_id) return;
    const id = Number(chunk.id || chunk.chunk_id);
    if (!state.pinned_chunk_ids.includes(id)) {
      state.pinned_chunk_ids = [...state.pinned_chunk_ids, id].slice(-20);
      state.pinned_chunks = [...(state.pinned_chunks || []), {
        id,
        document_id: chunk.document_id,
        document_title: chunk.document_title || '教材',
        page_start: chunk.page_start || 1,
        heading: chunk.heading || '',
        review_status: chunk.review_status || 'unreviewed',
      }].slice(-20);
      renderBar();
      await persistContext();
    }
    showMessage(`已钉选教材片段（PDF 第 ${chunk.page_start || 1} 页）到当前对话。`);
  }

  async function addNote(note) {
    if (!note?.id) return;
    const id = Number(note.id);
    if (!state.pinned_note_ids.includes(id)) {
      state.pinned_note_ids = [...state.pinned_note_ids, id].slice(-20);
      state.pinned_notes = [...(state.pinned_notes || []), { id, title: note.title, course: note.course }].slice(-20);
      renderBar();
      await persistContext();
    }
    showMessage(`已将笔记「${note.title}」钉选到当前对话。`);
  }

  async function removeItem(kind, id) {
    if (kind === 'concept') {
      state.pinned_concept_ids = state.pinned_concept_ids.filter(x => x !== id);
      state.pinned_concepts = (state.pinned_concepts || []).filter(x => x.id !== id);
    } else if (kind === 'chunk') {
      state.pinned_chunk_ids = state.pinned_chunk_ids.filter(x => x !== id);
      state.pinned_chunks = (state.pinned_chunks || []).filter(x => x.id !== id);
    } else if (kind === 'note') {
      state.pinned_note_ids = state.pinned_note_ids.filter(x => x !== id);
      state.pinned_notes = (state.pinned_notes || []).filter(x => x.id !== id);
    }
    renderBar();
    await persistContext();
  }

  async function runPickerSearch() {
    const out = $('contextPickerResults');
    if (!out) return;
    const q = ($('contextPickerInput')?.value || '').trim();
    out.innerHTML = '<span class="muted">搜索中…</span>';
    try {
      if (pickerTab === 'concept') {
        const res = await fetch(`${API}/concepts/search?q=${encodeURIComponent(q)}&limit=10`);
        const data = await res.json();
        const items = data.items || [];
        out.innerHTML = items.length ? items.map(c => `<button type="button" class="picker-row" data-pick-concept="${c.id}"><strong>${escapeHtml(c.name)}</strong><small>${escapeHtml(c.field || '数学')} · ${escapeHtml(c.type || 'concept')}</small></button>`).join('') : '<span class="muted">没有找到匹配知识点</span>';
        out.querySelectorAll('[data-pick-concept]').forEach(btn => btn.onclick = () => {
          const item = items.find(x => String(x.id) === btn.dataset.pickConcept);
          if (item) addConcept(item);
        });
      } else if (pickerTab === 'chunk') {
        const res = await fetch(`${API}/knowledge/chunks/search?q=${encodeURIComponent(q)}&limit=10`);
        const data = await res.json();
        const items = data.items || [];
        out.innerHTML = items.length ? items.map(c => `<button type="button" class="picker-row" data-pick-chunk="${c.id}"><strong>${escapeHtml(c.document_title)} · PDF p${Number(c.page_start || 1)}</strong><small>${c.review_status === 'approved' ? '已审核' : '未校对'} · ${escapeHtml((c.heading || c.content || '').slice(0, 60))}</small></button>`).join('') : '<span class="muted">没有找到匹配教材片段</span>';
        out.querySelectorAll('[data-pick-chunk]').forEach(btn => btn.onclick = () => {
          const item = items.find(x => String(x.id) === btn.dataset.pickChunk);
          if (item) addChunk(item);
        });
      } else {
        const res = await fetch(`${API}/notes`);
        const data = await res.json();
        const needle = q.toLowerCase();
        const items = (data.items || []).filter(n => !n.archived && (!needle || `${n.title} ${n.content}`.toLowerCase().includes(needle))).slice(0, 10);
        out.innerHTML = items.length ? items.map(n => `<button type="button" class="picker-row" data-pick-note="${n.id}"><strong>${escapeHtml(n.title)}</strong><small>${escapeHtml(n.course || '未分课程')}</small></button>`).join('') : '<span class="muted">没有找到匹配笔记</span>';
        out.querySelectorAll('[data-pick-note]').forEach(btn => btn.onclick = () => {
          const item = items.find(x => String(x.id) === btn.dataset.pickNote);
          if (item) addNote(item);
        });
      }
    } catch (err) {
      out.innerHTML = `<span class="muted">搜索失败：${escapeHtml(err.message)}</span>`;
    }
  }

  $('toggleContextAnchors')?.addEventListener('click', () => {
    const panel = $('contextAnchorsPanel');
    const next = panel.hidden;
    panel.hidden = !next;
    $('toggleContextAnchors').setAttribute('aria-expanded', String(next));
    if (next) renderAnchors();
  });
  $('toggleUnreviewedDrafts')?.addEventListener('click', async () => {
    state.include_unreviewed_drafts = !state.include_unreviewed_drafts;
    renderBar();
    await persistContext();
    showMessage(state.include_unreviewed_drafts ? '已开启「未校对教材草稿」参考；回答中会标注 OCR 风险。' : '已切换为仅引用已审核教材片段。');
  });
  $('openContextPicker')?.addEventListener('click', () => {
    const pop = $('contextPickerPopover');
    pop.hidden = !pop.hidden;
    if (!pop.hidden) { $('contextPickerInput')?.focus(); runPickerSearch(); }
  });
  $('closeContextPicker')?.addEventListener('click', () => { $('contextPickerPopover').hidden = true; });
  document.querySelectorAll('[data-pin-tab]').forEach(btn => btn.addEventListener('click', () => {
    pickerTab = btn.dataset.pinTab;
    document.querySelectorAll('[data-pin-tab]').forEach(x => x.setAttribute('aria-pressed', String(x === btn)));
    runPickerSearch();
  }));
  $('contextPickerGo')?.addEventListener('click', runPickerSearch);
  $('contextPickerInput')?.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); runPickerSearch(); } });

  renderBar();
  window.MathContextPin = { loadFromConversation, addConcept, addChunk, addNote, removeItem, getState: () => ({ ...state }), renderBar };
})();

ensureConversation().finally(restorePendingAgent);

window.MathGraphs={async openCandidate(id){MathWorkspace.showView("graph");await loadCandidate(id);}};
