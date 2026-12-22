/* Study Notes Studio: Bear/Obsidian split-pane reader + live split-preview Markdown/LaTeX editor */
(() => {
  let items = [];
  let editing = null;
  let activeId = null;
  let previewTimer = 0;

  async function request(path, method = 'GET', body) {
    const response = await fetch(`${API}/notes${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '笔记操作失败');
    return data;
  }

  // Upgrade #study-notes body into a 2-column studio layout (left rail + right reader)
  const notesSection = $('study-notes');
  const noteListEl = $('noteList');
  let noteReaderEl = $('noteReader');
  if (notesSection && noteListEl && !noteReaderEl) {
    const layout = document.createElement('div');
    layout.className = 'notes-studio-layout';
    noteListEl.parentElement.insertBefore(layout, noteListEl);
    noteReaderEl = document.createElement('section');
    noteReaderEl.id = 'noteReader';
    noteReaderEl.className = 'note-reader';
    noteReaderEl.setAttribute('aria-label', '笔记正文阅读区');
    layout.append(noteListEl, noteReaderEl);
  }

  // Enhance #noteDialog into a split-screen Markdown + live MathJax editor
  const noteDialog = $('noteDialog');
  const noteForm = $('noteForm');
  const noteContentEl = $('noteContent');
  let noteLivePreview = $('noteLivePreview');
  const NOTE_SYMBOLS = [
    ['行内 $', '$', '$', '插入行内公式 $…$'],
    ['块级 $$', '\n$$\n', '\n$$\n', '插入块级公式 $$…$$'],
    ['∀', '\\forall ', '', '任意'],
    ['∃', '\\exists ', '', '存在'],
    ['∈', '\\in ', '', '属于'],
    ['⊆', '\\subseteq ', '', '包含于'],
    ['⇒', '\\Rightarrow ', '', '推出'],
    ['⇔', '\\Leftrightarrow ', '', '等价'],
    ['lim', '\\lim_{n \\to \\infty} ', '', '极限'],
    ['∑', '\\sum_{n=1}^{\\infty} ', '', '求和'],
    ['∫', '\\int_{a}^{b} ', '', '定积分'],
    ['frac', '\\frac{', '}{}', '分数'],
    ['√', '\\sqrt{', '}', '根号'],
    ['## 标题', '\n## ', '', '二级标题'],
    ['> 引用', '\n> ', '', '引用块'],
  ];

  function insertIntoNote(before, after = '') {
    if (!noteContentEl) return;
    const start = noteContentEl.selectionStart ?? noteContentEl.value.length;
    const end = noteContentEl.selectionEnd ?? start;
    const selected = noteContentEl.value.slice(start, end);
    const next = noteContentEl.value.slice(0, start) + before + selected + after + noteContentEl.value.slice(end);
    noteContentEl.value = next;
    const cursor = start + before.length + selected.length;
    noteContentEl.focus();
    noteContentEl.setSelectionRange(cursor, cursor);
    scheduleEditorPreview();
  }

  function renderEditorPreview() {
    if (!noteLivePreview || !noteContentEl) return;
    const raw = noteContentEl.value.trim();
    if (!raw) {
      noteLivePreview.innerHTML = '<div class="note-preview-empty">在左侧输入 Markdown 或 LaTeX 公式（如 <code>$f\'(x) = 2x$</code>），此处实时渲染预览。</div>';
      return;
    }
    noteLivePreview.innerHTML = renderChatMarkdown(raw);
    typesetMath(noteLivePreview, { silent: true });
  }

  function scheduleEditorPreview() {
    clearTimeout(previewTimer);
    previewTimer = window.setTimeout(renderEditorPreview, 160);
  }

  if (noteDialog && noteForm && noteContentEl && !noteLivePreview) {
    noteDialog.classList.add('note-studio-dialog');
    const contentLabel = noteContentEl.closest('label');
    if (contentLabel) {
      // Group title + course cleanly in a 2-col row
      const titleLabel = $('noteTitle')?.closest('label');
      const courseLabel = $('noteCourseEdit')?.closest('label');
      if (titleLabel && courseLabel && titleLabel.parentElement === noteForm) {
        const metaRow = document.createElement('div');
        metaRow.className = 'note-editor-meta-row';
        noteForm.insertBefore(metaRow, titleLabel);
        metaRow.append(titleLabel, courseLabel);
      }

      const toolbar = document.createElement('div');
      toolbar.className = 'note-editor-toolbar';
      toolbar.innerHTML = `
        <div class="note-editor-symbols tex2jax_ignore" role="toolbar" aria-label="插入数学符号与格式">
          ${NOTE_SYMBOLS.map(([label, , , tip], idx) => `<button type="button" data-note-sym="${idx}" title="${escapeHtml(tip)}">${escapeHtml(label)}</button>`).join('')}
        </div>
        <button type="button" id="toggleNotePreview" class="note-preview-toggle" aria-pressed="true">分屏预览</button>
      `;

      const split = document.createElement('div');
      split.className = 'note-editor-split';
      const writePane = document.createElement('div');
      writePane.className = 'note-editor-write';
      const previewPane = document.createElement('div');
      previewPane.className = 'note-editor-preview-pane';
      previewPane.innerHTML = '<div class="note-preview-head"><span>实时渲染预览</span><small>支持 Markdown + MathJax</small></div><div id="noteLivePreview" class="note-full note-live-preview"></div>';

      contentLabel.insertBefore(toolbar, noteContentEl);
      contentLabel.insertBefore(split, noteContentEl);
      writePane.appendChild(noteContentEl);
      split.append(writePane, previewPane);
      noteLivePreview = $('noteLivePreview');

      toolbar.querySelectorAll('[data-note-sym]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const [, before, after] = NOTE_SYMBOLS[Number(btn.dataset.noteSym)];
          insertIntoNote(before, after);
        });
      });

      const toggleBtn = $('toggleNotePreview');
      toggleBtn?.addEventListener('click', () => {
        const next = toggleBtn.getAttribute('aria-pressed') !== 'true';
        toggleBtn.setAttribute('aria-pressed', String(next));
        split.classList.toggle('is-write-only', !next);
        if (next) renderEditorPreview();
      });

      noteContentEl.addEventListener('input', scheduleEditorPreview);
      noteContentEl.addEventListener('keydown', (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
          event.preventDefault();
          noteForm.requestSubmit();
        }
      });
    }
  }

  function editor(item = null) {
    editing = item;
    $('noteTitle').value = item?.title || '';
    $('noteCourseEdit').value = item?.course || $('noteCourse').value || '未分课程';
    $('noteContent').value = item?.content || '';
    $('noteStatus').textContent = '';
    $('noteDialogTitle').textContent = item ? '编辑笔记' : '新建笔记';
    noteDialog.showModal();
    renderEditorPreview();
    requestAnimationFrame(() => ($('noteTitle').value ? noteContentEl : $('noteTitle')).focus());
  }

  function readingSource(snapshot) {
    if (!snapshot?.document_id) return '';
    return `<p>${escapeHtml(snapshot.title)} · PDF ${Number(snapshot.start)}–${Number(snapshot.end)} 页 · 保存时的文本版本</p><button type="button" data-note-book="${Number(snapshot.document_id)}" data-note-page="${Number(snapshot.start)}">打开教材原页 ↗</button>${(snapshot.sources || []).map((source) => `<p>PDF ${Number(source.page_start)} 页 · 版本 ${escapeHtml(source.content_hash?.slice(0, 12))}</p><blockquote>${escapeHtml(source.content)}</blockquote>`).join('')}`;
  }

  function cleanExcerpt(text) {
    return String(text || '')
      .replace(/```[\s\S]*?```/g, ' [代码] ')
      .replace(/\$\$[\s\S]*?\$\$/g, ' [公式] ')
      .replace(/\\\[[\s\S]*?\\\]/g, ' [公式] ')
      .replace(/\$([^$\n]+)\$/g, '$1')
      .replace(/\\\(([^)\n]+)\\\)/g, '$1')
      .replace(/\\frac\{([^}]+)\}\{([^}]+)\}/g, '$1/$2')
      .replace(/\\(neq|ne)\b/g, '≠')
      .replace(/\\(leq|le)\b/g, '≤')
      .replace(/\\(geq|ge)\b/g, '≥')
      .replace(/\\in\b/g, '∈')
      .replace(/\\subseteq?\b/g, '⊆')
      .replace(/\\forall\b/g, '∀')
      .replace(/\\exists\b/g, '∃')
      .replace(/\\Rightarrow\b/g, '⇒')
      .replace(/\\Leftrightarrow\b/g, '⇔')
      .replace(/\\to\b/g, '→')
      .replace(/\\infty\b/g, '∞')
      .replace(/\\varepsilon|\\epsilon/g, 'ε')
      .replace(/\\delta\b/g, 'δ')
      .replace(/\\xi\b/g, 'ξ')
      .replace(/\\lambda\b/g, 'λ')
      .replace(/\\pi\b/g, 'π')
      .replace(/\\sum\b/g, '∑')
      .replace(/\\int\b/g, '∫')
      .replace(/^#{1,6}\s+/gm, '')
      .replace(/[*_`>#]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function formatTime(iso) {
    if (!iso) return '';
    const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10);
    return d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }

  function getVisibleItems() {
    const q = $('noteSearch').value.trim().toLowerCase();
    const course = $('noteCourse').value;
    const filter = $('noteFilter').value;
    const matchesFilter = (x) => (
      filter === 'all'
      || (filter === 'archived' ? x.archived : filter === 'favorite' ? x.favorite : !x.archived)
    );
    return items.filter((x) => (
      (!course || x.course === course)
      && (!q || (`${x.title} ${x.course} ${x.content}`).toLowerCase().includes(q))
      && matchesFilter(x)
    ));
  }

  function provenanceMarkup(x) {
    const hasOrigin = Boolean(x.origin && Object.keys(x.origin).length);
    const originTitle = x.origin?.course_message_id
      ? `教材问答 #${x.origin.course_message_id}`
      : x.answer_id
        ? `原回答 #${x.answer_id}`
        : '个人手工笔记';
    if (!hasOrigin && !x.answer_id) {
      return `<div class="note-provenance-footnote"><span>${originTitle}</span><span>最后更新：${escapeHtml(formatTime(x.updated_at))}</span></div>`;
    }
    const evidenceItems = (x.origin?.evidence || []).filter((e) => e.type !== 'structural_quality' && e.type !== 'step_links');
    return `
      <details class="note-provenance-box">
        <summary>来源与原始依据 · ${escapeHtml(originTitle)}</summary>
        <div class="note-provenance">
          <p class="muted">笔记可自由编辑；以下原始依据保留保存时的快照版本。</p>
          ${x.origin?.answer ? `<details><summary>保存时的原回答</summary><div class="note-full">${renderChatMarkdown(x.origin.answer)}</div></details>` : ''}
          ${evidenceItems.map((e) => `
            <details>
              <summary>${e.type === 'knowledge_source' ? '教材来源' : escapeHtml(e.subject)} · ${escapeHtml(({ source_available: '已保存来源', computed: '受限计算', symbolically_verified: '受限符号计算', unverified: '尚未验证' })[e.status] || '工具范围内结果')}</summary>
              <p>${escapeHtml(e.assumptions || '')}</p>
              ${e.type === 'textbook_reading' ? readingSource(e.details) : e.type === 'knowledge_source' ? (e.details || []).map((s) => `<p>${escapeHtml(s.document_title)} · ${escapeHtml(s.chapter || '')} · 第 ${Number(s.page_start) || '?'} 页</p><blockquote>${escapeHtml(s.content)}</blockquote>`).join('') : `<pre>${escapeHtml(JSON.stringify(e.details, null, 2))}</pre>`}
            </details>
          `).join('')}
        </div>
      </details>
    `;
  }

  function renderReader(item) {
    if (!noteReaderEl) return;
    if (!item) {
      noteReaderEl.innerHTML = `
        <div class="note-reader-empty">
          <span aria-hidden="true">✎</span>
          <h3>选择一篇笔记开始阅读</h3>
          <p>支持 Markdown 与 LaTeX 实时分屏预览，也可直接从学习回答、教材伴读或数学实验一键保存。</p>
          <button type="button" id="noteReaderNewBtn">新建学习笔记</button>
        </div>
      `;
      $('noteReaderNewBtn')?.addEventListener('click', () => editor());
      return;
    }

    const originBadge = item.origin?.course_message_id
      ? `教材问答 #${item.origin.course_message_id}`
      : item.answer_id
        ? `问答沉淀 #${item.answer_id}`
        : '个人笔记';

    noteReaderEl.innerHTML = `
      <header class="note-reader-head">
        <div class="note-reader-meta">
          <span class="note-course-pill">${escapeHtml(item.course)}</span>
          <span class="note-origin-pill">${escapeHtml(originBadge)}</span>
          ${item.favorite ? '<span class="note-badge is-favorite">★ 已收藏</span>' : ''}
          ${item.archived ? '<span class="note-badge is-archived">已归档</span>' : ''}
          <time>${escapeHtml(formatTime(item.updated_at))}</time>
        </div>
        <h2>${escapeHtml(item.title)}</h2>
        <div class="note-reader-actions">
          <button type="button" class="is-primary" data-reader-edit>编辑与预览</button>
          <button type="button" data-reader-ask>带着笔记继续提问 ↗</button>
          <button type="button" data-reader-favorite>${item.favorite ? '取消收藏' : '收藏'}</button>
          <button type="button" data-reader-archive>${item.archived ? '恢复归档' : '归档'}</button>
          <button type="button" data-reader-copy>复制 Markdown</button>
          <a href="${API}/notes/${item.id}/export" download>导出 .md ↗</a>
          <button type="button" class="is-danger" data-reader-delete>删除</button>
        </div>
      </header>
      <div class="note-reader-body note-full">${renderChatMarkdown(item.content)}</div>
      ${provenanceMarkup(item)}
    `;

    noteReaderEl.querySelector('[data-reader-edit]').onclick = () => editor(item);
    noteReaderEl.querySelector('[data-reader-ask]').onclick = () => {
      MathWorkspace.setMode('explain');
      MathWorkspace.showView('ask');
      const excerpt = item.content.length > 900 ? `${item.content.slice(0, 900)}…` : item.content;
      $('question').value = `结合我的学习笔记《${item.title}》（${item.course}），请帮我进一步梳理核心定理的适用条件，并给出一个容易混淆的反例：\n\n${excerpt}`;
      $('question').dispatchEvent(new Event('input', { bubbles: true }));
      $('question').focus();
    };
    noteReaderEl.querySelector('[data-reader-copy]').onclick = async () => {
      try {
        await navigator.clipboard.writeText(`# ${item.title}\n\n${item.content}`);
        showMessage('已复制笔记 Markdown 内容。');
      } catch (_) {
        showMessage('当前环境无法访问剪贴板。');
      }
    };
    for (const key of ['favorite', 'archived']) {
      const btn = noteReaderEl.querySelector(key === 'favorite' ? '[data-reader-favorite]' : '[data-reader-archive]');
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          await request(`/${item.id}`, 'PUT', { [key]: !item[key] });
          await load();
        } catch (error) {
          showMessage(error.message);
          btn.disabled = false;
        }
      };
    }
    noteReaderEl.querySelector('[data-reader-delete]').onclick = async () => {
      const ok = window.MathDialog
        ? await window.MathDialog.confirm({
          title: '删除学习笔记',
          message: `确定永久删除《${item.title}》吗？删除后无法恢复。`,
          confirmText: '确认删除',
          danger: true,
        })
        : window.confirm(`确定永久删除《${item.title}》吗？`);
      if (!ok) return;
      try {
        await request(`/${item.id}`, 'DELETE');
        if (activeId === item.id) activeId = null;
        showMessage('笔记已删除。');
        await load();
      } catch (error) {
        showMessage(error.message);
      }
    };
    noteReaderEl.querySelectorAll('[data-note-book]').forEach((button) => {
      button.onclick = () => {
        MathWorkspace.showView('course-reader');
        window.MathCourseReader?.openSource(Number(button.dataset.noteBook), Number(button.dataset.notePage));
      };
    });
    noteReaderEl.querySelectorAll('details').forEach((detail) => {
      detail.addEventListener('toggle', () => { if (detail.open) typesetMath(detail); });
    });
    typesetMath(noteReaderEl);
  }

  function render() {
    const visible = getVisibleItems();
    const q = $('noteSearch').value.trim();
    const course = $('noteCourse').value;
    const filter = $('noteFilter').value;
    $('noteCount').textContent = `共 ${items.length} 篇 · 当前显示 ${visible.length} 篇`;

    if (!visible.some((x) => x.id === activeId)) {
      activeId = visible[0]?.id ?? null;
    }

    const emptyMessage = q || course
      ? '没有找到符合搜索条件的笔记。'
      : filter === 'favorite'
        ? '还没有收藏笔记。'
        : filter === 'archived'
          ? '还没有归档笔记。'
          : filter === 'active'
            ? '当前没有未归档笔记。'
            : '还没有笔记。你可以从学习回答、数学实验保存，或新建一篇笔记。';

    noteListEl.innerHTML = visible.length
      ? visible.map((x) => {
        const snippet = cleanExcerpt(x.content);
        const isActive = x.id === activeId;
        return `
          <article class="note-card ${isActive ? 'is-active' : ''}" data-note="${x.id}" tabindex="0" role="button" aria-pressed="${isActive}">
            <div class="note-card-heading">
              <div class="note-title-group">
                <h3>${x.favorite ? '<span class="note-star" aria-label="已收藏">★</span> ' : ''}${escapeHtml(x.title)}</h3>
              </div>
              <span>${escapeHtml(x.course)}</span>
            </div>
            <p class="note-excerpt">${escapeHtml(snippet.slice(0, 108))}${snippet.length > 108 ? '…' : ''}</p>
            <div class="note-card-foot">
              <time>${escapeHtml(formatTime(x.updated_at))}</time>
              <div class="note-badges">
                ${x.archived ? '<span class="note-badge is-archived">归档</span>' : ''}
              </div>
            </div>
          </article>
        `;
      }).join('')
      : `<div class="library-empty">${emptyMessage}</div>`;

    visible.forEach((item) => {
      const card = noteListEl.querySelector(`[data-note="${item.id}"]`);
      if (!card) return;
      const activate = () => {
        activeId = item.id;
        noteListEl.querySelectorAll('.note-card').forEach((el) => {
          const on = Number(el.dataset.note) === activeId;
          el.classList.toggle('is-active', on);
          el.setAttribute('aria-pressed', String(on));
        });
        renderReader(item);
      };
      card.onclick = activate;
      card.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(); } };
      card.ondblclick = () => editor(item);
    });

    renderReader(visible.find((x) => x.id === activeId) || null);
  }

  async function load() {
    try {
      const data = await request('');
      items = data.items || [];
      const selected = $('noteCourse').value;
      $('noteCourse').innerHTML = '<option value="">全部课程</option>'
        + [...new Set(items.map((x) => x.course))].sort().map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
      $('noteCourse').value = selected;
      render();
    } catch (error) {
      noteListEl.textContent = error.message;
    }
  }

  async function select(noteId) {
    activeId = Number(noteId);
    if (!items.some((x) => x.id === activeId)) {
      await load();
    } else {
      $('noteSearch').value = '';
      $('noteCourse').value = '';
      $('noteFilter').value = 'all';
      render();
    }
    noteListEl.querySelector(`[data-note="${activeId}"]`)?.scrollIntoView({ block: 'nearest' });
  }

  const save = document.createElement('button');
  save.id = 'saveAnswerNote';
  save.type = 'button';
  save.className = 'save-answer-note';
  save.textContent = '保存为学习笔记 ↗';
  $('answer').parentElement.appendChild(save);

  function sync() { save.disabled = !lastAskResult?.answer_id || Boolean(askController); }
  save.onclick = async () => {
    const answerId = lastAskResult?.answer_id;
    if (!answerId) return;
    save.disabled = true;
    try {
      const item = await request('', 'POST', { answer_id: answerId, course: lastAskResult?.knowledge_sources?.[0]?.course || '未分课程' });
      activeId = item.id;
      await load();
      MathWorkspace.showView('study-notes');
      editor(item);
    } catch (error) {
      showMessage(error.message);
    } finally {
      sync();
    }
  };

  $('newNote').onclick = () => editor();
  $('closeNote').onclick = () => noteDialog.close();
  noteForm.onsubmit = async (event) => {
    event.preventDefault();
    $('saveNoteEdit').disabled = true;
    try {
      const saved = await request(
        editing ? `/${editing.id}` : '',
        editing ? 'PUT' : 'POST',
        { title: $('noteTitle').value, course: $('noteCourseEdit').value, content: $('noteContent').value },
      );
      activeId = saved.id;
      noteDialog.close();
      await load();
    } catch (error) {
      $('noteStatus').textContent = error.message;
    } finally {
      $('saveNoteEdit').disabled = false;
    }
  };

  $('noteFilter').value = 'all';
  ['noteSearch', 'noteCourse', 'noteFilter'].forEach((id) => $(id).addEventListener(id === 'noteSearch' ? 'input' : 'change', render));
  document.addEventListener('workspacechange', () => { sync(); if (MathWorkspace.view === 'study-notes') load(); });

  window.MathNotes = {
    sync,
    load,
    select,
    getItems: () => items.slice(),
    openDraft(item) {
      if (item?.id && !item.draft) { editor(item); return; }
      editor();
      $('noteTitle').value = item?.title || '';
      $('noteCourseEdit').value = item?.course || '未分课程';
      $('noteContent').value = item?.content || '';
      renderEditorPreview();
    },
  };
  sync();
  load();
})();
