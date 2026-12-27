import { getDocument, GlobalWorkerOptions } from './vendor/pdfjs/build/pdf.mjs';
import { EventBus, PDFLinkService, PDFViewer } from './vendor/pdfjs/web/pdf_viewer.mjs';

const $ = id => document.getElementById(id);
const root = $('course-reader');
const API = window.MATH_AGENT_API || 'http://127.0.0.1:8000';
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
GlobalWorkerOptions.workerSrc = new URL('./vendor/pdfjs/build/pdf.worker.mjs', import.meta.url).href;

let graphBusy = false;
let book = null, state = null, pdf = null, loading = null, viewer = null, linkService = null;
let selection = null, conversation = null, controller = null, pinnedRefs = [];
let loadVersion = 0, chatVersion = 0, saveTimer = null, saveQueue = Promise.resolve();
let initializing = false, bookList = [], messages = [], uploading = false, restoringPage = null;

root.dataset.tab = 'reader';
const pdfRoot = new URL('./vendor/pdfjs/', import.meta.url).href;
const notices = { draft: '待审核', unreviewed: '待校对', approved: '已审核', rejected: '不采用' };
const actionLabels = { explain: '讲解', reason: '补全推理', example: '例子/反例', hint: '提示', quiz: '练习草稿' };
const CR_THINKING_KEY = 'math-agent-cr-deep-thinking';

async function request(path, method = 'GET', body) {
  let r;
  try {
    r = await fetch(`${API}${path}`, { method, headers: { 'Content-Type': 'application/json' }, ...(body ? { body: JSON.stringify(body) } : {}) });
  } catch {
    throw new Error('浏览器无法连接本机后端；请查看服务状态或检查浏览器对 127.0.0.1 的访问权限。');
  }
  let d;
  try { d = await r.json(); } catch { throw new Error(`服务响应异常（HTTP ${r.status}），请重试或查看服务状态。`); }
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : '请检查输入内容后重试');
  return d;
}

function notify(text) { $('crNotice').textContent = text; }
function readerFailure(message) { notify(message); $('crRetry').hidden = false; $('crDiagnostics').hidden = false; }
function setTab(tab) {
  root.dataset.tab = tab;
  document.querySelectorAll('[data-cr-tab]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.crTab === tab)));
  if (tab === 'reader' && viewer && pdf) requestAnimationFrame(() => fitZoom());
}

function persist() {
  if (!book || !state || initializing) return;
  clearTimeout(saveTimer);
  const id = book.id, payload = { ...state, bookmarks: [...state.bookmarks] };
  try { localStorage.setItem(`math-agent-cr-local-${id}`, JSON.stringify({ page: state.page, zoom: state.zoom, panel_ratio: state.panel_ratio, ts: Date.now() })); } catch {}
  saveTimer = setTimeout(() => {
    saveQueue = saveQueue.catch(() => {}).then(() => request(`/course-reader/books/${id}/state`, 'PUT', payload)).catch(e => notify(`阅读状态保存失败：${e.message}`));
  }, 250);
}

function flushState() {
  if (!book || !state) return;
  clearTimeout(saveTimer);
  const id = book.id, payload = { ...state, bookmarks: [...state.bookmarks] };
  saveQueue = saveQueue.catch(() => {}).then(() => request(`/course-reader/books/${id}/state`, 'PUT', payload)).catch(e => notify(`阅读状态保存失败：${e.message}`));
}

function fitZoom() {
  if (!viewer || !pdf || !$('crPdfContainer').offsetParent) return;
  const page = state.page;
  viewer.currentScaleValue = 'page-width';
  if (state.zoom !== 1) viewer.currentScale = viewer.currentScale * state.zoom;
  viewer.currentPageNumber = page;
  pageChanged(page);
}

function pageChanged(page) {
  if (!state || !book) return;
  state.page = page;
  $('crPage').value = page;
  $('crPrev').disabled = page <= 1;
  $('crNext').disabled = page >= Number($('crPage').max);
  $('crBookmark').setAttribute('aria-pressed', String(state.bookmarks.includes(page)));
  $('crPageText').value = book.chunks.filter(c => Number(c.page_start) <= page && Number(c.page_end || c.page_start) >= page).map(c => c.content).join('\n');
  $('crPrinted').textContent = `当前 PDF 第 ${page} 页 → 印刷页 ${page + state.print_offset}（可按原页校准）`;
  if (!$('crRangeStart').value) $('crRangeStart').value = page;
  if (!$('crRangeEnd').value) $('crRangeEnd').value = page;
  labelScope();
  persist();
}

function gotoPage(page) {
  if (!book || !state) return;
  const total = Number($('crPage').max);
  page = Number(page);
  if (!Number.isInteger(page) || page < 1 || page > total) {
    notify(`请输入 1 至 ${total} 的 PDF 页码`);
    $('crPage').value = state.page;
    return;
  }
  setTab('reader');
  if (restoringPage !== null) restoringPage = page;
  if (viewer && pdf) viewer.currentPageNumber = page;
  pageChanged(page);
}

function pinnedKey() {
  return book ? `math-agent-cr-pins-${book.id}` : '';
}

function loadPinnedRefs() {
  pinnedRefs = [];
  if (!book) return;
  try {
    const raw = JSON.parse(localStorage.getItem(pinnedKey()) || '[]');
    if (Array.isArray(raw)) pinnedRefs = raw.filter(x => x && x.id).slice(0, 12);
  } catch {}
}

function savePinnedRefs() {
  if (!book) return;
  localStorage.setItem(pinnedKey(), JSON.stringify(pinnedRefs));
}

function renderPinnedBasket() {
  const basket = $('crPinnedBasket');
  if (!basket) return;
  if (!pinnedRefs.length) {
    basket.hidden = true;
    basket.innerHTML = '';
    return;
  }
  basket.hidden = false;
  basket.innerHTML = `<span class="cr-basket-label">参考篮（${pinnedRefs.length}）</span>${pinnedRefs.map(ref => `<span class="context-pill is-chunk">PDF p${Number(ref.page_start || 1)}${ref.heading ? ` · ${escape(ref.heading.slice(0, 10))}` : ''}<button type="button" data-unpin-ref="${Number(ref.id)}" aria-label="移除参考页">×</button></span>`).join('')}`;
  basket.querySelectorAll('[data-unpin-ref]').forEach(btn => {
    btn.onclick = () => {
      pinnedRefs = pinnedRefs.filter(x => Number(x.id) !== Number(btn.dataset.unpinRef));
      savePinnedRefs();
      renderPinnedBasket();
      labelScope();
    };
  });
}

function pinChunkRef(ref) {
  if (!ref?.id) return;
  const id = Number(ref.id);
  if (pinnedRefs.some(x => Number(x.id) === id)) {
    notify(`PDF 第 ${ref.page_start || 1} 页已在参考篮中。`);
    return;
  }
  if (pinnedRefs.length >= 12) {
    notify('参考篮最多同时钉选 12 段跨页内容。');
    return;
  }
  pinnedRefs.push({ id, page_start: Number(ref.page_start || 1), heading: ref.heading || '' });
  savePinnedRefs();
  renderPinnedBasket();
  labelScope();
  notify(`已将 PDF 第 ${ref.page_start || 1} 页加入伴读参考篮。`);
}

function renderBookmarks() {
  $('crBookmarks').innerHTML = state.bookmarks.length
    ? state.bookmarks.map(p => `<div class="cr-bm-row"><button type="button" data-cr-page="${p}">PDF 第 ${p} 页</button><button type="button" class="cr-bm-pin" data-cr-pin-page="${p}" title="将此书签页加入提问参考篮">＋参考</button></div>`).join('')
    : '<p>还没有书签</p>';
  $('crBookmarks').querySelectorAll('[data-cr-page]').forEach(b => b.onclick = () => gotoPage(b.dataset.crPage));
  $('crBookmarks').querySelectorAll('[data-cr-pin-page]').forEach(b => b.onclick = () => {
    const p = Number(b.dataset.crPinPage);
    const chunk = (book?.chunks || []).find(c => Number(c.page_start) <= p && Number(c.page_end || c.page_start) >= p);
    if (!chunk) { notify('此页暂无提取文字，无法加入参考篮。'); return; }
    pinChunkRef({ id: chunk.id, page_start: chunk.page_start || p, heading: chunk.heading || '' });
  });
}

function labelScope() {
  if (!state || !book) return;
  const mode = $('crScope').value;
  const range = mode === 'selection' && selection
    ? `${selection.start}–${selection.end}`
    : mode === 'range'
      ? `${$('crRangeStart').value || state.page}–${$('crRangeEnd').value || state.page}`
      : state.page;
  const extraLabel = pinnedRefs.length ? ` + 参考篮 ${pinnedRefs.length} 段` : '';
  $('crScopeLabel').textContent = `${book.title} · PDF 第 ${range} 页${extraLabel} · ${notices[book.review_status] || '待核对'}`;
  $('crRange').hidden = mode !== 'range';
  if ($('crPageCtxWrap')) $('crPageCtxWrap').hidden = mode !== 'selection';
}

function useSelection(text, start, end) {
  if (!text.trim()) return;
  if (text.length > 6000) { notify('选段超过 6000 字，请缩小范围'); return; }
  selection = { text: text.trim(), start, end };
  window.MathConceptWorkbench?.captureReading({
    document_id: book.id,
    document_title: book.title,
    page_start: start,
    page_end: end,
    content: selection.text,
    review_status: book.review_status === 'approved' ? 'unreviewed' : book.review_status,
  });
  $('crScope').value = 'selection';
  $('crSelection').hidden = false;
  $('crSelection').querySelector('span').textContent = selection.text;
  labelScope();
  $('crChatStatus').textContent = '已引用选段；翻页会保留这段引用，直到你取消或重新选择。';
}

function captureSelection() {
  if (!book || controller) return;
  const s = window.getSelection();
  if (!s || s.isCollapsed) return;
  const container = $('crPdfContainer');
  if (!container.contains(s.anchorNode) || !container.contains(s.focusNode)) return;
  const a = s.anchorNode.parentElement.closest('.page');
  const b = s.focusNode.parentElement.closest('.page');
  if (a && b) {
    const start = Number(a.dataset.pageNumber), end = Number(b.dataset.pageNumber);
    useSelection(s.toString(), Math.min(start, end), Math.max(start, end));
  }
}

/* Safe Markdown + LaTeX + Table renderer (shared with main studio) */
function renderReaderMarkdown(text) {
  if (window.MathMarkdown) return window.MathMarkdown.render(text);
  return `<p>${escape(text || '')}</p>`;
}

function math(element) {
  if (!element) return;
  if (typeof window.typesetMath === 'function') {
    window.typesetMath(element, { silent: true });
    return;
  }
  if (window.MathJax?.typesetPromise) window.MathJax.typesetPromise([element]).catch(() => {});
}

function isNearBottom() {
  const el = $('crMessages');
  return !el || (el.scrollHeight - el.scrollTop - el.clientHeight) < 120;
}

function syncScrollButton() {
  const el = $('crMessages'), btn = $('crScrollBottom');
  if (!el || !btn) return;
  const gap = el.scrollHeight - el.scrollTop - el.clientHeight;
  btn.hidden = gap <= 120;
  if (!btn.hidden) {
    const chat = el.closest('.cr-chat');
    const composer = $('crAskForm');
    if (chat && composer) {
      const chatRect = chat.getBoundingClientRect();
      const compRect = composer.getBoundingClientRect();
      btn.style.bottom = `${Math.max(120, Math.round(chatRect.bottom - compRect.top + 10))}px`;
    }
  }
}

function scrollMessages(force = false) {
  const el = $('crMessages');
  if (!el) return;
  if (force || isNearBottom()) el.scrollTop = el.scrollHeight;
  syncScrollButton();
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

function scopeFromContext(ctx) {
  if (!ctx || !ctx.start) return null;
  return {
    mode: ctx.mode || 'page',
    start: Number(ctx.start),
    end: Number(ctx.end || ctx.start),
    selection: ctx.mode === 'selection' ? (ctx.selection || '') : '',
  };
}

function openInlineUserEdit(userNode, item) {
  if (controller || graphBusy || !userNode || userNode.querySelector('.user-edit-box')) return;
  const body = userNode.querySelector('.cr-message-body');
  const actions = userNode.querySelector('.cr-msg-actions');
  if (!body) return;
  const original = userNode.dataset.rawContent || item.content || '';
  body.hidden = true;
  if (actions) actions.hidden = true;

  const box = document.createElement('div');
  box.className = 'user-edit-box cr-edit-box';
  const ta = document.createElement('textarea');
  ta.value = original;
  ta.rows = Math.min(5, Math.max(2, original.split('\n').length));
  ta.setAttribute('aria-label', '编辑伴读提问');
  const row = document.createElement('div');
  row.className = 'user-edit-actions';
  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button'; cancelBtn.className = 'user-edit-cancel'; cancelBtn.textContent = '取消';
  const submitBtn = document.createElement('button');
  submitBtn.type = 'button'; submitBtn.className = 'user-edit-submit'; submitBtn.textContent = '保存并重新生成';
  row.append(cancelBtn, submitBtn);
  box.append(ta, row);
  userNode.appendChild(box);
  ta.focus();

  const restore = () => { box.remove(); body.hidden = false; if (actions) actions.hidden = false; };
  cancelBtn.onclick = restore;
  ta.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); submitBtn.click(); }
    else if (e.key === 'Escape') { e.preventDefault(); restore(); }
  });
  submitBtn.onclick = () => {
    const nextText = ta.value.trim();
    if (!nextText) return;
    restore();
    send('explain', '', {
      editMessageId: Number(item.id),
      overrideQuestion: nextText,
      overrideScope: scopeFromContext(item.context),
    });
  };
}

function regenerateFromAssistant(assistantNode, item) {
  if (controller || graphBusy || !item) return;
  const idx = messages.findIndex(m => Number(m.id) === Number(item.id));
  let prevUser = null;
  for (let i = idx - 1; i >= 0; i--) {
    if (messages[i].role === 'user') { prevUser = messages[i]; break; }
  }
  if (!prevUser) { notify('未找到对应的提问，请重新输入。'); return; }
  const meta = item.meta || item.context?.meta || {};
  send(meta.action || 'explain', '', {
    retryUserMessageId: Number(prevUser.id),
    overrideQuestion: prevUser.content,
    overrideScope: scopeFromContext(prevUser.context || item.context),
  });
}

function renderMessage(item) {
  const ctx = item.context || {};
  const meta = item.meta || ctx.meta || {};
  const node = document.createElement('article');
  node.className = `cr-message ${item.role}${item.status === 'superseded' ? ' superseded' : ''}`;
  node.dataset.messageId = item.id || '';
  node.dataset.rawContent = item.content || '';
  const status = item.status !== 'completed'
    ? ` · ${item.status === 'superseded' ? '已撤回，不再参与生成' : item.status === 'cancelled' ? '已取消' : '生成失败，可重试'}`
    : '';

  const head = document.createElement('div');
  head.className = 'cr-msg-head';
  const label = document.createElement('small');
  label.textContent = `${item.role === 'user' ? '你' : '教材'} · PDF ${ctx.start || '?'}–${ctx.end || '?'} 页${status}`;
  const actions = document.createElement('div');
  actions.className = 'cr-msg-actions';

  const copyBtn = document.createElement('button');
  copyBtn.type = 'button'; copyBtn.textContent = '复制';
  copyBtn.onclick = async () => {
    try {
      await navigator.clipboard.writeText(node.dataset.rawContent || '');
      copyBtn.textContent = '已复制';
      setTimeout(() => { copyBtn.textContent = '复制'; }, 1400);
    } catch { notify('复制失败，请手动选中复制。'); }
  };
  actions.appendChild(copyBtn);

  if (item.role === 'user' && item.id) {
    const editBtn = document.createElement('button');
    editBtn.type = 'button'; editBtn.textContent = '编辑重发';
    editBtn.onclick = () => openInlineUserEdit(node, item);
    actions.appendChild(editBtn);
  }
  if (item.role === 'assistant' && item.status !== 'superseded' && item.id) {
    const regenBtn = document.createElement('button');
    regenBtn.type = 'button'; regenBtn.textContent = '重新生成';
    regenBtn.onclick = () => regenerateFromAssistant(node, item);
    actions.appendChild(regenBtn);
  }
  head.append(label, actions);
  node.appendChild(head);

  if (item.role === 'assistant' && meta.reasoning_content) {
    node.appendChild(buildReasoningBlock(meta.reasoning_content, false, false));
  }

  const body = document.createElement('div');
  body.className = 'cr-message-body';
  body.innerHTML = renderReaderMarkdown(item.content);
  node.appendChild(body);

  if (item.role === 'assistant') {
    const footer = document.createElement('div');
    footer.className = 'cr-message-foot';
    if (meta.deep_thinking) {
      const b = document.createElement('span'); b.className = 'source-badge is-thinking'; b.textContent = '深度思考'; footer.appendChild(b);
    } else if (meta.action && actionLabels[meta.action]) {
      const b = document.createElement('span'); b.className = `source-badge ${meta.action === 'hint' ? 'is-hint' : 'is-deepseek'}`; b.textContent = actionLabels[meta.action]; footer.appendChild(b);
    }
    if (meta.generation_elapsed_seconds != null) {
      const t = document.createElement('span'); t.className = 'msg-elapsed'; t.textContent = `${Number(meta.generation_elapsed_seconds).toFixed(1)}s`; footer.appendChild(t);
    }
    const referenced = [...new Set([...(item.content || '').matchAll(/\[PDF p(\d+)\]/g)].map(x => Number(x[1])))];
    const allowed = new Set((ctx.sources || []).map(x => Number(x.page_start)));
    if (!referenced.length && ctx.start) referenced.push(Number(ctx.start));
    referenced.forEach(p => {
      if (!allowed.has(p)) return;
      const b = document.createElement('button'); b.type = 'button'; b.textContent = `查看原页 ${p}`; b.onclick = () => gotoPage(p); footer.appendChild(b);
    });
    if (item.status === 'completed') {
      const save = document.createElement('button');
      save.type = 'button'; save.dataset.uiIcon = 'save'; save.textContent = '保存为笔记';
      const messageBook = ctx.document_id;
      save.onclick = async () => {
        save.disabled = true;
        try {
          const result = await request(`/course-reader/books/${messageBook}/messages/${item.id}/note`, 'POST', {});
          save.textContent = `已保存笔记 #${result.id}`;
          window.MathNotes?.load?.();
        } catch (e) { save.disabled = false; notify(e.message); }
      };
      footer.appendChild(save);
      const withdraw = document.createElement('button');
      withdraw.type = 'button'; withdraw.textContent = '标记为已纠正';
      withdraw.title = '保留历史记录，但今后的伴读和图谱生成不再引用这轮回答';
      withdraw.onclick = async () => {
        const ok = window.MathDialog
          ? await window.MathDialog.confirm({ title: '标记为已纠正', message: '将这条回答标记为已纠正？它会保留在历史中，但不再参与伴读和图谱生成。', confirmText: '确认标记', danger: true })
          : window.confirm('将这条回答标记为已纠正？它会保留在历史中，但不再参与伴读和图谱生成。');
        if (!ok) return;
        withdraw.disabled = true;
        try {
          await request(`/course-reader/books/${ctx.document_id}/conversations/${item.conversation_id || conversation}/messages/${item.id}/supersede`, 'POST', {});
          await loadChat();
          notify('旧回答已撤回；请基于修订后的回答重新生成图谱。');
        } catch (e) { withdraw.disabled = false; notify(e.message); }
      };
      footer.appendChild(withdraw);
      if (meta.action === 'quiz') {
        const openDrafts = document.createElement('button');
        openDrafts.type = 'button'; openDrafts.textContent = '查看练习草稿 →';
        openDrafts.onclick = () => setChatPane('drafts');
        footer.appendChild(openDrafts);
      }
    }
    const detail = document.createElement('details');
    detail.innerHTML = `<summary>来源版本与核对范围</summary><p>模型讲解未获数学验证。教材：${escape(ctx.title)} · ${notices[ctx.document_review_status] || '待核对'}。</p>${(ctx.sources || []).map(s => `<p>PDF ${s.page_start} 页 · ${notices[s.review_status] || '待校对'} · 文本版本 ${escape(s.content_hash?.slice(0, 12))}</p>`).join('')}`;
    footer.appendChild(detail);
    node.appendChild(footer);
  }
  return node;
}

function renderMessages(forceScroll = true) {
  $('crGraph').disabled = !!controller || !messages.some(m => m.role === 'assistant' && m.status === 'completed');
  const target = $('crMessages');
  target.innerHTML = '';
  if (!messages.length) target.innerHTML = '<p class="cr-empty">选取一段、提出一个问题。解释与原页放在一起，方便核对。</p>';
  else messages.forEach(m => target.appendChild(renderMessage(m)));
  math(target);
  scrollMessages(forceScroll);
}

async function listChats() {
  if (!book) return;
  const id = book.id;
  const d = await request(`/course-reader/books/${id}/conversations`);
  if (book?.id !== id) return;
  $('crConversation').innerHTML = d.items.map(x => `<option value="${x.id}">${escape(x.title)}</option>`).join('');
  if (!d.items.length) {
    const created = await request(`/course-reader/books/${id}/conversations`, 'POST', {});
    if (book?.id !== id) return;
    state.conversation_id = created.id;
    return listChats();
  }
  conversation = d.items.some(x => x.id === state.conversation_id) ? state.conversation_id : d.items[0].id;
  $('crConversation').value = conversation;
  state.conversation_id = conversation;
  persist();
  await loadChat();
}

async function loadChat() {
  if (!book || !conversation) return;
  const version = ++chatVersion, id = book.id, cid = conversation;
  const d = await request(`/course-reader/books/${id}/conversations/${cid}`);
  if (version !== chatVersion || book?.id !== id || conversation !== cid) return;
  messages = d.items;
  renderMessages(true);
}

function setChatPane(pane = 'chat') {
  const target = pane === 'drafts' ? 'drafts' : 'chat';
  document.querySelectorAll('[data-cr-pane-tab]').forEach(btn => {
    btn.setAttribute('aria-selected', String(btn.dataset.crPaneTab === target));
  });
  document.querySelectorAll('[data-cr-pane]').forEach(panel => {
    panel.hidden = panel.dataset.crPane !== target;
  });
  if (target === 'drafts') {
    math($('crDraftList'));
  } else {
    syncScrollButton();
  }
}

let wideChatActive = false;
function applyWideChat(active) {
  wideChatActive = Boolean(active);
  const btn = $('crExpandChat');
  if (btn) {
    btn.setAttribute('aria-pressed', String(wideChatActive));
    btn.textContent = wideChatActive ? '还原分栏' : '宽栏';
  }
  const ratio = wideChatActive ? 0.36 : (state?.panel_ratio ?? 0.52);
  root.style.setProperty('--cr-ratio', `${ratio * 100}%`);
  $('crDivider')?.setAttribute('aria-valuenow', Math.round(ratio * 100));
  requestAnimationFrame(fitZoom);
}

async function draftList() {
  if (!book) return;
  const id = book.id;
  const d = await request(`/course-reader/books/${id}/drafts`);
  if (book?.id !== id) return;
  const pendingCount = d.items.filter(x => x.status === 'draft').length;
  $('crDraftCount').textContent = pendingCount;
  $('crDraftList').innerHTML = d.items.map(x => {
    const isApproved = x.status === 'approved';
    const meta = `<div class="cr-draft-meta"><span>PDF ${x.source.start}–${x.source.end} 页</span><span class="source-badge ${isApproved ? 'is-tool' : 'is-fallback'}">${isApproved ? '已人工确认' : '待核对草稿'}</span></div>`;
    if (isApproved) {
      return `<article class="cr-draft cr-draft-card is-approved" data-draft="${x.id}">${meta}<h4>${escape(x.title)}</h4><div class="cr-draft-rendered">${renderReaderMarkdown(x.content)}</div><div class="cr-draft-approve-bar"><button type="button" class="tb-primary-btn" data-practice="${x.problem_id}">开始练习 ↗</button></div></article>`;
    }
    return `<article class="cr-draft cr-draft-card" data-draft="${x.id}">${meta}<h4 class="cr-draft-title" data-preview="title">${escape(x.title)}</h4><div class="cr-draft-rendered" data-preview="content">${renderReaderMarkdown(x.content)}</div><details class="cr-draft-sol"><summary>查看参考解答</summary><div class="cr-draft-rendered" data-preview="solution">${renderReaderMarkdown(x.solution)}</div></details><details class="cr-draft-edit"><summary>编辑题干与参考解答</summary><label>标题<input type="text" data-field="title" value="${escape(x.title)}"></label><label>题目<textarea rows="5" data-field="content">${escape(x.content)}</textarea></label><label>参考解答<textarea rows="6" data-field="solution">${escape(x.solution)}</textarea></label></details><div class="cr-draft-approve-bar"><label><input type="checkbox" data-confirm> 我已核对题目、条件与参考解答</label><button type="button" class="tb-primary-btn" data-approve>确认并加入练习</button></div></article>`;
  }).join('') || '<p class="cr-empty">暂无练习草稿。在对话区或点击上方「＋ 再生成一道」，生成的题目会完整展示在这里。</p>';
  $('crDraftList').querySelectorAll('input[data-field="title"], textarea[data-field]').forEach(el => {
    el.addEventListener('input', () => {
      const card = el.closest('.cr-draft');
      const target = card?.querySelector(`[data-preview="${el.dataset.field}"]`);
      if (!target) return;
      if (el.dataset.field === 'title') target.textContent = el.value;
      else { target.innerHTML = renderReaderMarkdown(el.value); math(target); }
    });
  });
  math($('crDraftList'));
  $('crDraftList').querySelectorAll('[data-practice]').forEach(b => b.onclick = () => startPractice(b.dataset.practice));
  $('crDraftList').querySelectorAll('[data-approve]').forEach(b => b.onclick = async () => {
    const article = b.closest('.cr-draft');
    const payload = { confirmed: article.querySelector('[data-confirm]').checked };
    for (const key of ['title', 'content', 'solution']) payload[key] = article.querySelector(`[data-field="${key}"]`).value;
    b.disabled = true;
    try {
      await request(`/course-reader/books/${id}/drafts/${article.dataset.draft}/approve`, 'POST', payload);
      await draftList();
      notify('练习已加入题库；作答仍按现有审核流程判断。');
    } catch (e) { b.disabled = false; notify(e.message); }
  });
}

async function startPractice(id) {
  window.MathWorkspace.showView('practice');
  $('refreshPractice').click();
  for (let i = 0; i < 20; i++) {
    if ([...$('practiceProblem').options].some(x => x.value === String(id))) {
      $('practiceProblem').value = id;
      $('practiceProblem').dispatchEvent(new Event('change'));
      return;
    }
    await new Promise(r => setTimeout(r, 100));
  }
  notify('题库正在更新，请在练习区选择刚确认的题目。');
}

function clearSearchResults() {
  if ($('crSearchMeta')) $('crSearchMeta').textContent = '';
  if ($('crSearchResults')) $('crSearchResults').innerHTML = '';
}

async function openBook(id) {
  if (controller || graphBusy) { notify('请先停止当前生成，再切换教材。'); $('crBook').value = book.id; return; }
  flushState();
  const version = ++loadVersion;
  initializing = true;
  let phase = 'metadata';
  $('crRetry').hidden = true;
  $('crDiagnostics').hidden = true;
  clearSearchResults();
  if ($('crSearchInput')) $('crSearchInput').value = '';
  notify('正在打开教材与阅读记录…');
  try {
    const [loaded, saved] = await Promise.all([request(`/textbooks/${id}`), request(`/course-reader/books/${id}/state`)]);
    if (version !== loadVersion) return;
    let localSnap = null;
    try { localSnap = JSON.parse(localStorage.getItem(`math-agent-cr-local-${id}`) || 'null'); } catch {}
    if (localSnap && (!saved.updated_at || (localSnap.ts && localSnap.ts > Date.parse(saved.updated_at || 0)))) {
      if (Number.isFinite(localSnap.page) && localSnap.page >= 1) saved.page = localSnap.page;
      if (Number.isFinite(localSnap.zoom) && localSnap.zoom > 0) saved.zoom = localSnap.zoom;
      if (Number.isFinite(localSnap.panel_ratio) && localSnap.panel_ratio >= 0.35 && localSnap.panel_ratio <= 0.75) saved.panel_ratio = localSnap.panel_ratio;
    }
    book = loaded; state = saved; selection = null;
    $('crSelection').hidden = true;
    $('crScope').value = 'page';
    $('crBook').value = id;
    localStorage.setItem('math-agent-current-textbook', String(id));
    root.style.setProperty('--cr-ratio', `${state.panel_ratio * 100}%`);
    $('crDivider').setAttribute('aria-valuenow', Math.round(state.panel_ratio * 100));
    const zoomVal = String(state.zoom ?? 1);
    $('crZoom').value = [...$('crZoom').options].some(o => o.value === zoomVal) ? zoomVal : '1';
    $('crPrintOffset').value = state.print_offset;
    $('crWorkspace').hidden = false;
    $('crEmpty').hidden = true;
    const total = Math.max(...book.chunks.map(c => Number(c.page_end || c.page_start) || 1), 1);
    $('crPage').max = total;
    $('crTotal').textContent = `/ ${total}`;
    $('crRangeStart').value = state.page;
    $('crRangeEnd').value = state.page;
    $('crRangeStart').max = total;
    $('crRangeEnd').max = total;
    if (loading) { await loading.destroy(); loading = null; }
    if (viewer) viewer.setDocument(null);
    pdf = null;
    $('crPdfContainer').hidden = !book.has_original;
    $('crPdfFallback').hidden = book.has_original;
    if (book.has_original) {
      phase = 'pdf';
      loading = getDocument({ url: `${API}/textbooks/${id}/file`, cMapUrl: pdfRoot + 'cmaps/', cMapPacked: true, standardFontDataUrl: pdfRoot + 'standard_fonts/', wasmUrl: pdfRoot + 'wasm/', isEvalSupported: false, enableXfa: false });
      const doc = await loading.promise;
      if (version !== loadVersion) { await doc.destroy(); return; }
      pdf = doc;
      if (!viewer) initViewer();
      linkService.setDocument(pdf);
      restoringPage = state.page;
      viewer.setDocument(pdf);
      const outline = await pdf.getOutline();
      if (version !== loadVersion) return;
      await buildOutline(outline || [], pdf);
    } else {
      $('crPdfFallback').textContent = '这份资料没有上传原 PDF，仍可从本页文字提问。可导入原稿后连续阅读。';
      $('crChapters').innerHTML = '<p>暂无原 PDF 目录</p>';
    }
    pageChanged(state.page);
    loadPinnedRefs();
    renderPinnedBasket();
    renderBookmarks();
    await listChats();
    await draftList();
    if (version === loadVersion) notify(`${book.title} · ${total} 页 · ${notices[book.review_status] || '待核对'}。引用范围会随每条问题保存。`);
  } catch (e) {
    readerFailure(phase === 'pdf' ? `教材元数据已载入，但原 PDF 下载或解析失败：${e.message}` : `教材列表或阅读记录读取失败：${e.message}`);
  } finally {
    if (version === loadVersion) { initializing = false; persist(); }
  }
}

function initViewer() {
  const bus = new EventBus();
  linkService = new PDFLinkService({ eventBus: bus });
  viewer = new PDFViewer({ container: $('crPdfContainer'), viewer: $('crPdfViewer'), eventBus: bus, linkService, textLayerMode: 1, annotationMode: 0, enableScripting: false, removePageBorders: true });
  linkService.setViewer(viewer);
  bus.on('pagesinit', () => {
    fitZoom();
    const page = restoringPage ?? state.page;
    restoringPage = null;
    if ($('crPdfContainer').offsetParent) viewer.currentPageNumber = page;
    pageChanged(page);
  });
  bus.on('pagechanging', e => { if (pdf && restoringPage === null) pageChanged(e.pageNumber); });
  bus.on('pagerendered', () => { if (book) $('crPdfContainer').dataset.renderedBook = book.id; });
}

async function buildOutline(items, doc) {
  const found = [];
  async function walk(list, depth = 0) {
    for (const item of list) {
      try {
        const dest = typeof item.dest === 'string' ? await doc.getDestination(item.dest) : item.dest;
        const page = Array.isArray(dest) ? (typeof dest[0] === 'number' ? dest[0] + 1 : await doc.getPageIndex(dest[0]) + 1) : null;
        if (page) found.push({ title: item.title, page, depth });
      } catch {}
      if (item.items) await walk(item.items, depth + 1);
    }
  }
  await walk(items);
  $('crChapters').innerHTML = found.length
    ? found.map(x => `<button type="button" data-cr-page="${x.page}" style="padding-left:${8 + Math.min(x.depth, 3) * 8}px">${escape(x.title)}</button>`).join('')
    : '<p>PDF 未提供目录，可使用页码与书签定位。</p>';
  $('crChapters').querySelectorAll('[data-cr-page]').forEach(b => b.onclick = () => gotoPage(b.dataset.crPage));
}

async function listBooks(open = true) {
  const d = await request('/knowledge/documents');
  bookList = d.items;
  $('crBook').innerHTML = '<option value="">选择一本教材</option>' + d.items.map(x => `<option value="${x.id}">${escape(x.title)} · ${escape(x.course)}</option>`).join('');
  if (book) $('crBook').value = book.id;
  if (open && d.items.length) {
    let id = Number(localStorage.getItem('math-agent-current-textbook'));
    if (!d.items.some(x => x.id === id)) id = d.items[0].id;
    await openBook(id);
  }
  if (!d.items.length) { $('crEmpty').hidden = false; $('crWorkspace').hidden = true; }
}

function getScope() {
  const mode = $('crScope').value;
  const extra_chunk_ids = pinnedRefs.map(x => Number(x.id)).filter(Boolean);
  const include_page_context = mode === 'selection' && Boolean($('crIncludePageCtx')?.checked);
  if (mode === 'selection') {
    if (!selection) throw new Error('请先在教材原页或本页文字中选择一段。');
    return { mode, start: selection.start, end: selection.end, selection: selection.text, extra_chunk_ids, include_page_context };
  }
  const start = mode === 'range' ? Number($('crRangeStart').value) : state.page;
  const end = mode === 'range' ? Number($('crRangeEnd').value) : state.page;
  return { mode, start, end, selection: '', extra_chunk_ids, include_page_context: false };
}

function busy(value) {
  $('crGraph').disabled = value || !messages.some(m => m.role === 'assistant' && m.status === 'completed');
  $('crSend').disabled = value;
  $('crQuiz').disabled = value;
  if ($('crDraftGenerateBtn')) $('crDraftGenerateBtn').disabled = value;
  $('crBook').disabled = value;
  $('crConversation').disabled = value;
  $('crNewChat').disabled = value;
  if ($('crDeepThinking')) $('crDeepThinking').disabled = value;
  document.querySelectorAll('[data-cr-action]').forEach(b => b.disabled = value);
  $('crCancel').hidden = !value;
}

async function send(action = 'explain', suggestion = '', options = {}) {
  if (controller || graphBusy || !book || !conversation) return;
  let scope;
  const question = (options.overrideQuestion ?? ($('crQuestion').value.trim() || suggestion)).trim();
  try {
    scope = options.overrideScope || getScope();
    if (!question) throw new Error('请写下问题，或选择一个伴读动作。');
  } catch (e) {
    $('crChatStatus').textContent = e.message;
    return;
  }

  const deepThinking = $('crDeepThinking')?.getAttribute('aria-pressed') === 'true' && action !== 'hint' && action !== 'quiz';
  const id = book.id, cid = conversation;
  const payload = { question, action, scope, deep_thinking: deepThinking };
  if (options.retryUserMessageId) payload.retry_user_message_id = options.retryUserMessageId;
  if (options.editMessageId) payload.edit_message_id = options.editMessageId;

  controller = new AbortController();
  const activeController = controller;
  busy(true);
  setTab('chat');
  $('crChatStatus').textContent = '正在连接教材助手…';

  // Remove welcome empty message or stale error/stopped cards
  const box = $('crMessages');
  box.querySelector('.cr-empty')?.remove();
  box.querySelectorAll('.cr-message.is-transient').forEach(el => el.remove());

  const pending = document.createElement('article');
  pending.className = 'cr-message assistant pending is-transient';
  pending.innerHTML = `<div class="cr-msg-head"><small>教材 · PDF ${scope.start}–${scope.end} 页</small></div><div class="stream-stage-bar"><span class="stage-dot" aria-hidden="true"></span><span class="stage-label">正在读取选定范围…</span><span class="stage-elapsed">0.0s</span></div><div class="cr-message-body"></div>`;
  box.appendChild(pending);
  scrollMessages(true);

  const stageLabel = pending.querySelector('.stage-label');
  const stageElapsed = pending.querySelector('.stage-elapsed');
  const startedAt = performance.now();
  const elapsedTimer = window.setInterval(() => {
    stageElapsed.textContent = `${((performance.now() - startedAt) / 1000).toFixed(1)}s`;
  }, 100);

  let savedUserId = options.retryUserMessageId || options.editMessageId || null;
  let rawAnswer = '';
  let reasoningBox = null;
  let renderTimer = 0;

  const flushMd = () => {
    renderTimer = 0;
    const body = pending.querySelector('.cr-message-body');
    if (body) { body.innerHTML = renderReaderMarkdown(rawAnswer); scrollMessages(false); }
  };
  const scheduleMd = () => { if (!renderTimer) renderTimer = window.setTimeout(flushMd, 75); };

  if (!options.retryUserMessageId && !options.editMessageId && !options.overrideQuestion) {
    $('crQuestion').value = '';
  }

  try {
    const r = await fetch(`${API}/course-reader/books/${id}/conversations/${cid}/messages/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    if (!r.ok) {
      let detail = '请求失败';
      try { const d = await r.json(); detail = typeof d.detail === 'string' ? d.detail : detail; } catch {}
      throw new Error(detail);
    }

    const reader = r.body.getReader(), decoder = new TextDecoder();
    let buffer = '', finalResult = null;

    const handle = (kind, data) => {
      if (kind === 'user') {
        savedUserId = data.id;
        if (data.reused || data.edited) {
          const idx = messages.findIndex(m => Number(m.id) === Number(data.id));
          if (idx >= 0) { messages = messages.slice(0, idx); }
          messages.push({ ...data, role: 'user', context: data.context });
          renderMessages(true);
          box.appendChild(pending);
          scrollMessages(true);
        } else {
          messages.push({ ...data, role: 'user', context: data.context });
          const userNode = renderMessage(data);
          box.insertBefore(userNode, pending);
          scrollMessages(true);
        }
      } else if (kind === 'progress') {
        const text = data.stage || data.text || '正在生成…';
        stageLabel.textContent = text;
        $('crChatStatus').textContent = text;
      } else if (kind === 'reasoning') {
        if (!reasoningBox) {
          reasoningBox = buildReasoningBlock('', true, true);
          pending.insertBefore(reasoningBox, pending.querySelector('.cr-message-body'));
        }
        const rBody = reasoningBox.querySelector('.msg-reasoning-body');
        rBody.textContent += data.text || '';
        rBody.scrollTop = rBody.scrollHeight;
        stageLabel.textContent = '深度思考中';
        $('crChatStatus').textContent = '深度思考中…';
      } else if (kind === 'token') {
        rawAnswer += data.text || '';
        stageLabel.textContent = '正在输出讲解';
        $('crChatStatus').textContent = '正在输出…';
        scheduleMd();
      } else if (kind === 'result') {
        finalResult = data;
      } else if (kind === 'error') {
        const err = new Error(data.detail || '生成失败');
        err.userMessageId = data.user_message_id || savedUserId;
        throw err;
      }
    };

    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });
      const frames = buffer.split('\n\n');
      buffer = frames.pop();
      for (const frame of frames) {
        const kind = frame.match(/^event: (.+)$/m)?.[1]?.trim();
        const raw = frame.match(/^data: (.+)$/m)?.[1];
        if (kind && raw) handle(kind, JSON.parse(raw));
      }
    }

    if (renderTimer) { clearTimeout(renderTimer); renderTimer = 0; }
    if (!finalResult) throw new Error('连接中断，未收到完整回答。');

    messages.push(finalResult.assistant);
    pending.remove();
    const finalizedNode = renderMessage(finalResult.assistant);
    box.appendChild(finalizedNode);
    math(finalizedNode);
    scrollMessages(false);
    $('crChatStatus').textContent = '回答已保存。点击原页核对出处；模型解释未获数学验证。';
    if (finalResult.draft_id) {
      await draftList();
      setChatPane('drafts');
    }
    // Sync conversation title without wiping scroll state
    const convData = await request(`/course-reader/books/${id}/conversations`);
    if (book?.id === id) {
      $('crConversation').innerHTML = convData.items.map(x => `<option value="${x.id}">${escape(x.title)}</option>`).join('');
      $('crConversation').value = cid;
    }
  } catch (e) {
    if (renderTimer) { clearTimeout(renderTimer); renderTimer = 0; }
    pending.classList.remove('pending');
    pending.querySelector('.stream-stage-bar')?.remove();
    if (reasoningBox) { reasoningBox.classList.remove('is-streaming'); reasoningBox.open = false; }
    const retryId = e.userMessageId || savedUserId;
    const body = pending.querySelector('.cr-message-body');
    if (e.name === 'AbortError') {
      $('crChatStatus').textContent = '已停止生成；可点击重试继续。';
      if (rawAnswer.trim()) {
        body.innerHTML = renderReaderMarkdown(rawAnswer);
        pending.dataset.rawContent = rawAnswer;
        math(body);
      } else {
        body.innerHTML = '<p class="muted">本轮伴读已停止，尚未产出正文。</p>';
      }
      const bar = document.createElement('div');
      bar.className = 'chat-stopped-bar';
      bar.innerHTML = '<span>已停止生成</span><button type="button" class="inline-retry-btn">重新生成</button>';
      bar.querySelector('button').onclick = () => {
        pending.remove();
        send(action, '', { retryUserMessageId: retryId || undefined, overrideQuestion: question, overrideScope: scope });
      };
      pending.appendChild(bar);
    } else {
      $('crChatStatus').textContent = e.message;
      if (!retryId && !options.overrideQuestion) $('crQuestion').value = question;
      body.innerHTML = '';
      const card = document.createElement('div');
      card.className = 'chat-error-card';
      card.innerHTML = `<strong>未能完成伴读回答</strong><p>${escape(e.message)}</p><button type="button" class="inline-retry-btn">重试本轮</button>`;
      card.querySelector('button').onclick = () => {
        pending.remove();
        send(action, '', { retryUserMessageId: retryId || undefined, overrideQuestion: question, overrideScope: scope });
      };
      body.appendChild(card);
    }
    scrollMessages(false);
  } finally {
    window.clearInterval(elapsedTimer);
    if (controller === activeController) { controller = null; busy(false); }
  }
}

/* Cross-page Textbook Search */
function highlightTerms(text, terms) {
  let html = escape(text);
  const unique = [...new Set((terms || []).filter(Boolean))].sort((a, b) => b.length - a.length);
  for (const term of unique) {
    const escapedTerm = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    try {
      html = html.replace(new RegExp(`(${escapedTerm})`, 'gi'), '<mark>$1</mark>');
    } catch {}
  }
  return html;
}

async function runBookSearch(event) {
  if (event) event.preventDefault();
  if (!book) return;
  const q = $('crSearchInput').value.trim();
  const status = $('crSearchStatus').value;
  if (!q) { clearSearchResults(); return; }
  $('crSearchMeta').textContent = '搜索中…';
  $('crSearchResults').innerHTML = '';
  try {
    const qs = new URLSearchParams({ q, limit: '40' });
    if (status) qs.set('status', status);
    const data = await request(`/course-reader/books/${book.id}/search?${qs}`);
    $('crSearchMeta').textContent = data.total ? `找到 ${data.total} 处匹配（展示前 ${data.items.length} 页）` : '未找到匹配内容，可尝试更短的关键词或切换审核状态。';
    $('crSearchResults').innerHTML = data.items.map(item => {
      const badgeCls = item.review_status === 'approved' ? 'is-tool' : item.review_status === 'rejected' ? 'is-boundary' : 'is-fallback';
      return `<article class="cr-search-item"><div class="cr-search-item-head"><b>PDF 第 ${Number(item.page_start)} 页${item.heading ? ` · ${escape(item.heading)}` : ''}</b><span class="source-badge ${badgeCls}">${escape(notices[item.review_status] || '待校对')}</span></div><p>${highlightTerms(item.snippet, data.terms)}</p><div class="cr-search-item-actions"><button type="button" data-search-goto="${Number(item.page_start)}">跳到此页</button><button type="button" data-search-ask="${Number(item.page_start)}">引用此页提问</button><button type="button" data-search-pin="${Number(item.id)}">＋ 钉选参考</button></div></article>`;
    }).join('');
    $('crSearchResults').querySelectorAll('[data-search-goto]').forEach(btn => {
      btn.onclick = () => gotoPage(Number(btn.dataset.searchGoto));
    });
    $('crSearchResults').querySelectorAll('[data-search-pin]').forEach(btn => {
      btn.onclick = () => {
        const hit = data.items.find(x => String(x.id) === btn.dataset.searchPin);
        if (hit) pinChunkRef({ id: hit.id, page_start: hit.page_start, heading: hit.heading });
      };
    });
    $('crSearchResults').querySelectorAll('[data-search-ask]').forEach(btn => {
      btn.onclick = () => {
        const p = Number(btn.dataset.searchAsk);
        gotoPage(p);
        $('crScope').value = 'page';
        selection = null;
        $('crSelection').hidden = true;
        labelScope();
        setTab('chat');
        $('crChatStatus').textContent = `已定位到 PDF 第 ${p} 页，可直接围绕该页提问。`;
        $('crQuestion').focus();
      };
    });
  } catch (e) {
    $('crSearchMeta').textContent = `搜索失败：${e.message}`;
  }
}

$('crSearchToggle')?.addEventListener('click', () => {
  const panel = $('crSearchPanel');
  const next = panel.hidden;
  panel.hidden = !next;
  $('crSearchToggle').setAttribute('aria-expanded', String(next));
  if (next) $('crSearchInput')?.focus();
  requestAnimationFrame(fitZoom);
});
$('crSearchClose')?.addEventListener('click', () => {
  $('crSearchPanel').hidden = true;
  $('crSearchToggle')?.setAttribute('aria-expanded', 'false');
  requestAnimationFrame(fitZoom);
});
$('crSearchForm')?.addEventListener('submit', runBookSearch);
$('crSearchStatus')?.addEventListener('change', () => { if ($('crSearchInput').value.trim()) runBookSearch(); });

/* Deep thinking preference */
const crDeepBtn = $('crDeepThinking');
if (crDeepBtn) {
  crDeepBtn.setAttribute('aria-pressed', String(localStorage.getItem(CR_THINKING_KEY) === '1'));
  crDeepBtn.addEventListener('click', () => {
    const next = crDeepBtn.getAttribute('aria-pressed') !== 'true';
    crDeepBtn.setAttribute('aria-pressed', String(next));
    localStorage.setItem(CR_THINKING_KEY, next ? '1' : '0');
  });
}

/* Scroll-to-bottom button */
$('crMessages')?.addEventListener('scroll', syncScrollButton, { passive: true });
$('crScrollBottom')?.addEventListener('click', () => {
  $('crMessages')?.scrollTo({ top: $('crMessages').scrollHeight, behavior: 'smooth' });
});

/* In-Reader Controlled SymPy Verifier */
const crSympyHints = {
  limit: { expr: '例如：sin(x)/x', extra: '趋近点，如 0 或 oo', showExtra: true, defaultExtra: '0' },
  symbolic_differentiate: { expr: '例如：sin(x)*exp(x)', extra: '导数阶数（1–6）', showExtra: true, defaultExtra: '1' },
  indefinite_integral: { expr: '例如：x*exp(x)', extra: '', showExtra: false, defaultExtra: '' },
  series: { expr: '例如：sin(x)', extra: '展开阶数（1–10）', showExtra: true, defaultExtra: '5' },
  matrix_analysis: { expr: '例如：[[2,1],[1,2]]', extra: '', showExtra: false, defaultExtra: '' },
  solve_ode: { expr: "例如：y'' + y = 0", extra: '', showExtra: false, defaultExtra: '' },
  solve_equation: { expr: '例如：x^3 - 6*x^2 + 11*x - 6 = 0', extra: '', showExtra: false, defaultExtra: '' },
};

function syncCrSympyPlaceholders() {
  const op = $('crSympyOp')?.value || 'limit';
  const cfg = crSympyHints[op] || crSympyHints.limit;
  if ($('crSympyExpr')) $('crSympyExpr').placeholder = cfg.expr;
  if ($('crSympyExtra')) {
    $('crSympyExtra').hidden = !cfg.showExtra;
    $('crSympyExtra').placeholder = cfg.extra;
    if (cfg.showExtra && !$('crSympyExtra').value) $('crSympyExtra').value = cfg.defaultExtra;
  }
}

$('crSympyOp')?.addEventListener('change', () => {
  if ($('crSympyExtra')) $('crSympyExtra').value = '';
  syncCrSympyPlaceholders();
});
syncCrSympyPlaceholders();

$('crSympyToggle')?.addEventListener('click', () => {
  const panel = $('crSympyPanel');
  if (!panel) return;
  const open = panel.hidden;
  panel.hidden = !open;
  $('crSympyToggle').setAttribute('aria-expanded', String(open));
  if (open) $('crSympyExpr')?.focus();
});
$('crSympyClose')?.addEventListener('click', () => {
  if ($('crSympyPanel')) $('crSympyPanel').hidden = true;
  $('crSympyToggle')?.setAttribute('aria-expanded', 'false');
});

async function runCrSympyVerify() {
  const op = $('crSympyOp')?.value || 'limit';
  const raw = ($('crSympyExpr')?.value || '').trim();
  const extra = ($('crSympyExtra')?.value || '').trim();
  const out = $('crSympyOut');
  const btn = $('crSympyRun');
  if (!raw || !out || !btn) { if (out) { out.hidden = false; out.textContent = '请输入待验算的表达式、矩阵或方程。'; } return; }
  const payload = { operation: op };
  try {
    if (op === 'matrix_analysis') {
      const safeJson = raw.replace(/，/g, ',').replace(/([+-]?\d+\/\d+)/g, '"$1"');
      payload.matrix = JSON.parse(safeJson);
    } else if (op === 'solve_ode' || op === 'solve_equation') {
      payload.equation = raw;
    } else {
      payload.expression = raw;
      if (op === 'limit') payload.point = extra || '0';
      if (op === 'symbolic_differentiate') payload.order = Math.max(1, Math.min(6, Number(extra) || 1));
      if (op === 'series') payload.order = Math.max(1, Math.min(10, Number(extra) || 5));
    }
  } catch {
    out.hidden = false;
    out.textContent = '矩阵请使用二维数组格式，例如 [[2,1],[1,2]]。';
    return;
  }
  btn.disabled = true;
  out.hidden = false;
  out.textContent = 'SymPy 正在精确计算并核验…';
  try {
    const r = await request('/ai/tools/symbolic', 'POST', payload);
    let summary = '';
    if (r.operation === 'limit') summary = `\\(\\lim_{${r.variable}\\to ${r.point_latex}} (${r.expression_latex}) = ${r.value_latex}\\)`;
    else if (r.operation === 'symbolic_differentiate') summary = `${r.order} 阶导数：\\(${r.derivative_latex}\\)`;
    else if (r.operation === 'indefinite_integral') summary = `不定积分：\\(${r.antiderivative_latex} + C\\)${r.verified_by_differentiation ? '（已求导反验）' : ''}`;
    else if (r.operation === 'series') summary = `${r.order} 阶展开：\\(${r.series_latex}\\)`;
    else if (r.operation === 'matrix_analysis') {
      const eigs = (r.eigenvalues || []).map(e => `\\(${e.latex}\\)`).join('、');
      summary = `秩 ${r.rank}${r.square ? `，det = \\(${r.determinant_latex}\\)，tr = \\(${r.trace_latex}\\)${eigs ? `，特征值 ${eigs}` : ''}` : ''}`;
    } else if (r.operation === 'solve_ode') summary = `通解：${(r.solutions_latex || []).map(x => `\\(${x}\\)`).join('；')}${r.verified_by_substitution ? '（checkodesol 通过）' : ''}`;
    else if (r.operation === 'solve_equation') summary = `解：${(r.solutions_latex || []).map(x => `\\(${x}\\)`).join('，') || '无封闭解'}${r.all_roots_verified ? '（已代回核验）' : ''}`;
    else summary = escape(r.assumptions || '验算完成');

    out.innerHTML = `<div class="cr-sympy-res"><span class="source-badge is-tool">SymPy 已核验</span><div class="cr-sympy-math">${summary}</div><button type="button" class="cr-sympy-ask">带入伴读追问 ↗</button></div>`;
    math(out);
    out.querySelector('.cr-sympy-ask')?.addEventListener('click', () => {
      $('crQuestion').value = `结合当前教材页，帮我逐步推导并解释以下 SymPy 已验证结果（${op}: ${raw}）：\n已验证结论：${r.value || r.derivative || r.antiderivative || r.series || (r.solutions || []).join(', ') || r.determinant || ''}`;
      $('crQuestion').focus();
    });
  } catch (err) {
    out.textContent = `验算失败：${err.message}`;
  } finally {
    btn.disabled = false;
  }
}

$('crSympyRun')?.addEventListener('click', runCrSympyVerify);
$('crSympyExpr')?.addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); runCrSympyVerify(); }
});

$('crAskForm').onsubmit = e => { e.preventDefault(); send(); };
const suggestions = {
  explain: '请解释这段教材的概念、条件与含义。',
  reason: '请补全这段教材省略的推理，说明每一步依据。',
  example: '请给出帮助理解这段教材的例子或反例。',
  hint: '请只给一个理解或解题的切入点，不给完整答案。',
};
document.querySelectorAll('[data-cr-action]').forEach(b => b.onclick = () => send(b.dataset.crAction, suggestions[b.dataset.crAction]));
$('crQuiz').onclick = () => send('quiz', '请依据本轮教材范围生成一道可练习的题目，并提供待核对的参考解答。');
$('crDraftGenerateBtn')?.addEventListener('click', () => {
  setChatPane('chat');
  send('quiz', '请依据本轮教材范围生成一道可练习的题目，并提供待核对的参考解答。');
});
document.querySelectorAll('[data-cr-pane-tab]').forEach(btn => {
  btn.addEventListener('click', () => setChatPane(btn.dataset.crPaneTab));
});
$('crExpandChat')?.addEventListener('click', () => applyWideChat(!wideChatActive));
$('crCancel').onclick = () => controller?.abort();
$('crScope').onchange = () => { if ($('crScope').value === 'range') { $('crRangeStart').value = state.page; $('crRangeEnd').value = state.page; } labelScope(); };
['crRangeStart', 'crRangeEnd'].forEach(id => $(id).oninput = labelScope);
$('crClearSelection').onclick = () => { selection = null; $('crSelection').hidden = true; $('crScope').value = 'page'; labelScope(); };
$('crUseText').onclick = () => {
  const t = $('crPageText'), s = t.value.slice(t.selectionStart, t.selectionEnd);
  if (!s.trim()) { notify('请先在本页文字中选中一段。'); return; }
  useSelection(s, state.page, state.page);
};
document.addEventListener('selectionchange', captureSelection);
$('crPage').onchange = () => gotoPage($('crPage').value);
$('crPage').onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); gotoPage($('crPage').value); } };
$('crPrev').onclick = () => gotoPage(state.page - 1);
$('crNext').onclick = () => gotoPage(state.page + 1);
$('crZoom').onchange = () => { state.zoom = Number($('crZoom').value); fitZoom(); persist(); };
$('crPrintOffset').onchange = () => {
  const n = Number($('crPrintOffset').value);
  if (!Number.isInteger(n) || Math.abs(n) > 1000) { notify('页码偏移应为 -1000 至 1000 的整数'); return; }
  state.print_offset = n; pageChanged(state.page);
};
$('crBookmark').onclick = () => {
  state.bookmarks = state.bookmarks.includes(state.page) ? state.bookmarks.filter(p => p !== state.page) : [...state.bookmarks, state.page].sort((a, b) => a - b);
  renderBookmarks(); pageChanged(state.page);
};
$('crOutlineToggle').onclick = () => {
  $('crOutline').hidden = !$('crOutline').hidden;
  $('crOutlineToggle').setAttribute('aria-expanded', String(!$('crOutline').hidden));
  requestAnimationFrame(fitZoom);
};
$('crBook').onchange = () => { if ($('crBook').value) openBook(Number($('crBook').value)); };
$('crRefresh').onclick = () => listBooks(false).catch(e => readerFailure(e.message));
$('crRetry').onclick = () => { const id = Number($('crBook').value) || book?.id; if (id) openBook(id); else listBooks().catch(e => readerFailure(e.message)); };
$('crNewChat').onclick = async () => {
  try {
    const d = await request(`/course-reader/books/${book.id}/conversations`, 'POST', {});
    state.conversation_id = d.id;
    await listChats();
  } catch (e) { notify(e.message); }
};
$('crConversation').onchange = () => { conversation = Number($('crConversation').value); state.conversation_id = conversation; persist(); loadChat().catch(e => notify(e.message)); };
document.querySelectorAll('[data-cr-tab]').forEach(b => b.onclick = () => setTab(b.dataset.crTab));
$('crEditSource').onclick = async () => {
  flushState();
  window.MathResources.open('textbooks');
  for (let i = 0; i < 20; i++) {
    const b = document.querySelector(`[data-book="${book.id}"]`);
    if (b) { b.click(); return; }
    await new Promise(r => setTimeout(r, 100));
  }
};

let drag = null;
$('crDivider').onpointerdown = e => { drag = { x: e.clientX, ratio: state.panel_ratio }; $('crDivider').setPointerCapture(e.pointerId); };
$('crDivider').onpointermove = e => {
  if (!drag || !state) return;
  state.panel_ratio = Math.max(.35, Math.min(.75, drag.ratio + (e.clientX - drag.x) / $('crWorkspace').clientWidth));
  root.style.setProperty('--cr-ratio', `${state.panel_ratio * 100}%`);
  $('crDivider').setAttribute('aria-valuenow', Math.round(state.panel_ratio * 100));
};
$('crDivider').onpointerup = () => { if (drag) { drag = null; fitZoom(); persist(); } };
$('crDivider').onpointercancel = () => { drag = null; fitZoom(); persist(); };
$('crDivider').onkeydown = e => {
  if (!state || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
  e.preventDefault();
  state.panel_ratio = Math.max(.35, Math.min(.75, state.panel_ratio + (e.key === 'ArrowRight' ? .02 : -.02)));
  root.style.setProperty('--cr-ratio', `${state.panel_ratio * 100}%`);
  $('crDivider').setAttribute('aria-valuenow', Math.round(state.panel_ratio * 100));
  fitZoom(); persist();
};

function importDialog() { $('crImportDialog').showModal(); }
$('crImport').onclick = importDialog;
$('crEmptyImport').onclick = importDialog;
$('crCloseImport').onclick = () => { if (!uploading) $('crImportDialog').close(); };
$('crImportFile').onchange = () => {
  const file = $('crImportFile').files[0];
  if (file && !$('crImportTitle').value) $('crImportTitle').value = file.name.replace(/\.pdf$/i, '');
};
$('crUploadForm').onsubmit = async e => {
  e.preventDefault();
  if (uploading) return;
  const file = $('crImportFile').files[0];
  if (!file) return;
  if (file.size > 50 * 1024 * 1024) { $('crUploadStatus').textContent = '文件超过 50 MB，请分章导入。'; return; }
  uploading = true; $('crUploadSubmit').disabled = true; $('crCloseImport').disabled = true; $('crUploadProgress').hidden = false; $('crUploadStatus').textContent = '上传教材…';
  try {
    const query = new URLSearchParams({ title: $('crImportTitle').value, course: $('crImportCourse').value });
    const result = await new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open('POST', `${API}/textbooks/upload?${query}`);
      x.setRequestHeader('Content-Type', 'application/pdf');
      x.upload.onprogress = p => { if (p.lengthComputable) $('crUploadProgress').value = p.loaded / p.total * 90; };
      x.upload.onload = () => { $('crUploadStatus').textContent = '文件已上传，正在提取教材文字…'; };
      x.onload = () => {
        let d;
        try { d = JSON.parse(x.responseText); } catch { reject(new Error('导入响应无效')); return; }
        if (x.status >= 200 && x.status < 300) resolve(d); else reject(new Error(d.detail || '导入失败'));
      };
      x.onerror = () => reject(new Error('上传连接中断，请重试。'));
      x.send(file);
    });
    $('crUploadProgress').value = 100;
    $('crImportDialog').close();
    await listBooks(false);
    await openBook(result.id);
    notify(result.message + (result.empty_pages ? ` ${result.empty_pages} 页没有文字层，可对照补录。` : ''));
  } catch (err) {
    $('crUploadStatus').textContent = err.message;
  } finally {
    uploading = false; $('crUploadSubmit').disabled = false; $('crCloseImport').disabled = false;
  }
};

let initialized = false, entryPromise = null;
async function enter() {
  if (initialized) {
    if (book) {
      const id = book.id;
      request(`/textbooks/${id}`).then(fresh => {
        if (book?.id === id) {
          book = fresh; pageChanged(state.page);
          notify(`教材文字已同步 · ${book.title} · ${notices[book.review_status] || '待核对'}`);
          requestAnimationFrame(fitZoom);
        }
      }).catch(e => readerFailure(e.message));
    }
    return;
  }
  initialized = true;
  try { entryPromise = listBooks(); await entryPromise; } catch (e) { initialized = false; readerFailure(e.message); } finally { entryPromise = null; }
}

document.addEventListener('workspacechange', e => { if (e.detail.view === 'course-reader') enter(); else flushState(); });
window.addEventListener('pagehide', () => {
  if (book && state) {
    try { localStorage.setItem(`math-agent-cr-local-${book.id}`, JSON.stringify({ page: state.page, zoom: state.zoom, panel_ratio: state.panel_ratio, ts: Date.now() })); } catch {}
    fetch(`${API}/course-reader/books/${book.id}/state`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(state), keepalive: true }).catch(() => {});
  }
});
window.addEventListener('resize', () => { if (window.MathWorkspace?.view === 'course-reader' && book) requestAnimationFrame(fitZoom); });
if (window.MathWorkspace?.view === 'course-reader') enter();

window.MathCourseReader = {
  async openSource(documentId, page, conversationId) {
    try {
      await enter();
      if (entryPromise) await entryPromise;
      if (book?.id !== documentId) await openBook(documentId);
      if (conversationId) { state.conversation_id = conversationId; await listChats(); }
      gotoPage(page);
    } catch (e) { notify(e.message); }
  },
};

$('crGraph').onclick = async () => {
  if (controller || graphBusy || !book || !conversation) return;
  graphBusy = true;
  const id = book.id, cid = conversation;
  busy(true);
  $('crCancel').hidden = true;
  $('crGraph').textContent = '正在生成图谱…';
  try {
    const data = await request(`/course-reader/books/${id}/conversations/${cid}/graph`, 'POST', {});
    await window.MathGraphs.openCandidate(data.candidate_id);
    notify('候选图谱已生成，教材出处可在知识卡片中查看。');
  } catch (e) {
    notify(e.message);
  } finally {
    graphBusy = false; busy(false); $('crCancel').hidden = true; $('crGraph').textContent = '生成图谱';
  }
};

// ---------------------------------------------------------------------------
// PDF Region Crop → Vision Companion & LaTeX OCR Backfill
// ---------------------------------------------------------------------------
let cropActive = false;
let cropState = null; // { dataUrl, page, bbox }
let cropOverlay = null;
let cropRectEl = null;

function setCropMode(enabled) {
  cropActive = Boolean(enabled);
  const btn = $('crCropToggle');
  if (btn) btn.setAttribute('aria-pressed', String(cropActive));
  const wrap = $('crPdfContainer')?.parentElement;
  if (!wrap) return;
  if (!cropOverlay) {
    cropOverlay = document.createElement('div');
    cropOverlay.id = 'crCropOverlay';
    cropOverlay.className = 'cr-crop-overlay';
    cropRectEl = document.createElement('div');
    cropRectEl.className = 'cr-crop-rect';
    cropOverlay.appendChild(cropRectEl);
    wrap.appendChild(cropOverlay);

    let dragStart = null;
    cropOverlay.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      const rect = cropOverlay.getBoundingClientRect();
      dragStart = { x: ev.clientX - rect.left, y: ev.clientY - rect.top, clientX: ev.clientX, clientY: ev.clientY };
      cropRectEl.hidden = false;
      Object.assign(cropRectEl.style, { left: `${dragStart.x}px`, top: `${dragStart.y}px`, width: '0px', height: '0px' });
      cropOverlay.setPointerCapture?.(ev.pointerId);
      ev.preventDefault();
    });
    cropOverlay.addEventListener('pointermove', (ev) => {
      if (!dragStart) return;
      const rect = cropOverlay.getBoundingClientRect();
      const cx = Math.max(0, Math.min(rect.width, ev.clientX - rect.left));
      const cy = Math.max(0, Math.min(rect.height, ev.clientY - rect.top));
      const left = Math.min(dragStart.x, cx);
      const top = Math.min(dragStart.y, cy);
      Object.assign(cropRectEl.style, { left: `${left}px`, top: `${top}px`, width: `${Math.abs(cx - dragStart.x)}px`, height: `${Math.abs(cy - dragStart.y)}px` });
    });
    const finishCrop = (ev) => {
      if (!dragStart) return;
      const box = cropRectEl.getBoundingClientRect();
      dragStart = null;
      cropRectEl.hidden = true;
      if (box.width < 12 || box.height < 12) return;
      capturePdfCrop(box);
      setCropMode(false);
    };
    cropOverlay.addEventListener('pointerup', finishCrop);
    cropOverlay.addEventListener('pointercancel', finishCrop);
  }
  cropOverlay.hidden = !cropActive;
  wrap.classList.toggle('is-cropping', cropActive);
}

function capturePdfCrop(selRect) {
  const canvases = [...document.querySelectorAll('#crPdfViewer .page canvas')];
  let best = null;
  let bestArea = 0;
  for (const c of canvases) {
    const r = c.getBoundingClientRect();
    const ox = Math.max(0, Math.min(selRect.right, r.right) - Math.max(selRect.left, r.left));
    const oy = Math.max(0, Math.min(selRect.bottom, r.bottom) - Math.max(selRect.top, r.top));
    const area = ox * oy;
    if (area > bestArea) { bestArea = area; best = { canvas: c, rect: r }; }
  }
  if (!best) { $('crChatStatus').textContent = '未命中 PDF 画布区域，请重新框选。'; return; }
  const { canvas, rect } = best;
  const pageEl = canvas.closest('.page');
  const pageNum = Number(pageEl?.dataset?.pageNumber || state?.page || 1);
  const scaleX = canvas.width / Math.max(1, rect.width);
  const scaleY = canvas.height / Math.max(1, rect.height);
  const sx = Math.max(0, (Math.max(selRect.left, rect.left) - rect.left) * scaleX);
  const sy = Math.max(0, (Math.max(selRect.top, rect.top) - rect.top) * scaleY);
  const sw = Math.min(canvas.width - sx, (Math.min(selRect.right, rect.right) - Math.max(selRect.left, rect.left)) * scaleX);
  const sh = Math.min(canvas.height - sy, (Math.min(selRect.bottom, rect.bottom) - Math.max(selRect.top, rect.top)) * scaleY);
  if (sw < 8 || sh < 8) return;
  const out = document.createElement('canvas');
  out.width = Math.round(sw);
  out.height = Math.round(sh);
  out.getContext('2d').drawImage(canvas, sx, sy, sw, sh, 0, 0, out.width, out.height);
  cropState = {
    dataUrl: out.toDataURL('image/png'),
    page: pageNum,
    bbox: { x: Math.round(sx), y: Math.round(sy), w: Math.round(sw), h: Math.round(sh) },
  };
  if ($('crCropImg')) $('crCropImg').src = cropState.dataUrl;
  if ($('crCropMeta')) $('crCropMeta').textContent = `PDF 第 ${pageNum} 页 · ${out.width}×${out.height}px`;
  if ($('crCropPreview')) $('crCropPreview').hidden = false;
  setTab('chat');
  $('crChatStatus').textContent = '已截取框选区域，可点击“看图伴读”或“公式转 LaTeX”。';
}

function clearCrop() {
  cropState = null;
  if ($('crCropPreview')) $('crCropPreview').hidden = true;
  if ($('crCropImg')) $('crCropImg').removeAttribute('src');
}

async function runVisualAssist(mode) {
  if (!cropState || !book) return;
  const btn = mode === 'ocr_latex' ? $('crCropOcrBtn') : $('crCropExplainBtn');
  if (btn) btn.disabled = true;
  $('crChatStatus').textContent = mode === 'ocr_latex' ? '正在识别框选公式为 LaTeX…' : '正在调用视觉模型解读框选内容…';
  try {
    const data = await request(`/course-reader/books/${book.id}/visual-assist`, 'POST', {
      page: cropState.page,
      image_data_url: cropState.dataUrl,
      mode,
      question: $('crQuestion')?.value.trim() || '',
      conversation_id: mode === 'explain' ? conversation : null,
      bbox: cropState.bbox,
    });
    const engineLabels = {
      remote_vision: '远程视觉模型',
      ollama_vision: 'Ollama 本地视觉',
      local_formula_ocr: '本地公式 OCR',
      macos_vision_ocr: 'macOS Vision OCR',
      local_hybrid_ocr: '本地混合 OCR',
      local_formula_ocr_deepseek: '本地公式 OCR + DeepSeek',
      macos_vision_ocr_deepseek: 'macOS Vision OCR + DeepSeek',
      local_hybrid_ocr_deepseek: '本地混合 OCR + DeepSeek',
      local_ocr_only: '本地 OCR 原文',
    };
    const engLabel = engineLabels[data.engine] || data.engine || '';
    if (mode === 'ocr_latex') {
      if ($('crOcrText')) $('crOcrText').value = data.latex || '';
      if ($('crOcrPreview')) {
        $('crOcrPreview').innerHTML = window.MathMarkdown ? window.MathMarkdown.render(data.latex || '') : escape(data.latex || '');
        typeset($('crOcrPreview'));
      }
      if ($('crOcrResult')) $('crOcrResult').hidden = false;
      $('crChatStatus').textContent = `${engLabel ? `[${engLabel}] ` : ''}${data.warning || '公式 OCR 识别完成。'}`;
    } else {
      if (data.message && conversation) {
        await loadChat();
      }
      if ($('crQuestion')) $('crQuestion').value = '';
      clearCrop();
      $('crChatStatus').textContent = `${engLabel ? `[${engLabel}] ` : ''}解读已加入伴读对话。`;
    }
  } catch (err) {
    $('crChatStatus').textContent = err.message;
  } finally {
    if (btn) btn.disabled = false;
  }
}

$('crCropToggle')?.addEventListener('click', () => setCropMode(!cropActive));
$('crCropClearBtn')?.addEventListener('click', clearCrop);
$('crCropExplainBtn')?.addEventListener('click', () => runVisualAssist('explain'));
$('crCropOcrBtn')?.addEventListener('click', () => runVisualAssist('ocr_latex'));
$('crOcrClose')?.addEventListener('click', () => { if ($('crOcrResult')) $('crOcrResult').hidden = true; });
$('crOcrCopyBtn')?.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText($('crOcrText')?.value || '');
    $('crChatStatus').textContent = '已复制识别出的 LaTeX 文本。';
  } catch (_) {}
});
$('crOcrToLeanBtn')?.addEventListener('click', () => {
  const txt = $('crOcrText')?.value.trim() || '';
  if (!txt) { $('crChatStatus').textContent = '请先执行公式 OCR 获取文本。'; return; }
  const p = cropState?.page || state?.page || 1;
  window.LeanStudio?.draftAndCreateLeanProblem?.({
    title: `${book?.title || '教材'} p${p} 证明题`,
    content: txt,
    onCreated: (pid) => window.openPracticeProblemById?.(pid),
  });
});
$('crSelectionToLeanBtn')?.addEventListener('click', () => {
  const txt = selection?.text?.trim() || '';
  if (!txt) { $('crChatStatus').textContent = '请先在 PDF 原页选中定理陈述。'; return; }
  window.LeanStudio?.draftAndCreateLeanProblem?.({
    title: `${book?.title || '教材'} p${selection.start || state?.page || 1} 定理`,
    content: txt,
    onCreated: (pid) => window.openPracticeProblemById?.(pid),
  });
});
$('crOcrApplyBtn')?.addEventListener('click', async () => {
  if (!book || !$('crOcrText')?.value.trim()) return;
  const targetPage = cropState?.page || state?.page || 1;
  try {
    const data = await request(`/course-reader/books/${book.id}/pages/${targetPage}/apply-ocr`, 'POST', {
      content: $('crOcrText').value.trim(),
      mode: 'append',
      reason: '视觉框选公式 OCR 回填',
    });
    $('crChatStatus').textContent = data.message || '已回填至本页校对文本。';
    if ($('crOcrResult')) $('crOcrResult').hidden = true;
    clearCrop();
  } catch (err) {
    $('crChatStatus').textContent = err.message;
  }
});
