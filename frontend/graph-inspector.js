/* Dockable Concept Inspector Drawer (4 tabs, Pin-to-Compare, Breadcrumbs, Relation Editor) */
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
  document.getElementById('graphCanvas')?.classList.remove('has-inspector');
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

async function _safeFillQuestion(promptText) {
  const input = $('question');
  if (!input) return;
  if (input.value.trim()) {
    const ok = window.MathDialog
      ? await window.MathDialog.confirm({ title: '替换输入框草稿', message: '输入框已有草稿，是否替换为新的提问内容？（也可取消后使用“＋ 加入对话上下文”）', confirmText: '替换草稿' })
      : window.confirm('输入框已有草稿，是否替换为新的提问内容？（也可取消后使用“＋ 加入对话上下文”）');
    if (!ok) return;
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
  document.getElementById('graphCanvas')?.classList.add('has-inspector');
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
        const ok = window.MathDialog
          ? await window.MathDialog.confirm({ title: '删除知识关系', message: '确认删除这条知识关系？删除后不可自动撤销。', confirmText: '确认删除', danger: true })
          : window.confirm('确认删除这条知识关系？删除后不可自动撤销。');
        if (!ok) return;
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
