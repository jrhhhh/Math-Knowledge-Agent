/* Structured 5-bucket Memory Anchors, Context Pinning & Budget Meter */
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

