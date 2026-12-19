(() => {
  let book = null, chunk = null, readerRequest = 0;
  let queueFilter = 'unreviewed', queueQuery = '', queueOffset = 0, queueTotal = 0;
  let rangeFrom = null, rangeTo = null;
  let lastCheckedIndex = -1;
  let lastPreCleanText = null;
  let sessionTouchedPages = new Set();
  const queueLimit = 40;
  let queueItems = [];
  const selectedIds = new Set();
  const drafts = new Map();
  const statuses = { draft: '待审核', unreviewed: '待校对', approved: '已审核', rejected: '不采用' };

  async function request(path, method = 'GET', body) {
    const response = await fetch(`${API}/textbooks${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '教材操作失败');
    return data;
  }

  function formatShortTime(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
      return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    } catch {
      return '';
    }
  }

  function jumpToChunk(chunkId) {
    if (!book || !chunkId) return;
    const found = book.chunks.find(x => String(x.id) === String(chunkId));
    if (!found) return;
    rememberDraft();
    $('readerPage').value = String(found.id);
    page();
  }

  function renderSummary(summary) {
    const el = $('readerReviewSummary');
    if (!el || !summary) return;
    const pct = Number(summary.progress_percent || 0);
    const activity = summary.recent_activity || [];
    const resumeBtn = summary.last_reviewed_chunk_id
      ? `<button type="button" class="tb-resume-btn" data-tb-resume="${Number(summary.last_reviewed_chunk_id)}">继续上次校对（第 ${Number(summary.last_reviewed_page || 1)} 页）↗</button>`
      : '';
    const sessionLine = `<div class="tb-progress-session"><span>本次已处理 <b>${sessionTouchedPages.size}</b> 段 · 近 24h 修订 <b>${Number(summary.today_revisions || 0)}</b> 次${summary.last_reviewed_at ? ` · 上次 ${escapeHtml(formatShortTime(summary.last_reviewed_at))}` : ''}</span>${resumeBtn}</div>`;
    const activityHtml = activity.length
      ? `<details class="tb-activity-details"><summary>最近校对记录（${activity.length}）</summary><div class="tb-activity-list">${activity.map(item => `<div class="tb-activity-row"><span><button type="button" data-tb-jump="${Number(item.chunk_id)}">第 ${Number(item.page_start || 1)} 页</button> · ${escapeHtml(statuses[item.review_status] || '待校对')} · ${escapeHtml(item.reason || '用户校对')}</span><small class="muted">${escapeHtml(formatShortTime(item.created_at))}</small></div>`).join('')}</div></details>`
      : '';
    el.innerHTML = `<div class="tb-progress-head"><b>审核进度</b><span>已审核 ${summary.approved} / ${summary.total} 段（${pct}%）</span></div><div class="tb-progress-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${Math.min(100, pct)}%"></i></div><div class="tb-progress-stats"><span class="tb-stat is-good">已审核 ${summary.approved}</span><span class="tb-stat is-wait">待校对 ${summary.unreviewed + (summary.draft || 0)}</span><span class="tb-stat is-warn">空扫描页 ${summary.empty}</span><span class="tb-stat is-muted">不采用 ${summary.rejected}</span></div>${sessionLine}${activityHtml}`;
    el.querySelector('[data-tb-resume]')?.addEventListener('click', event => {
      jumpToChunk(event.currentTarget.dataset.tbResume);
    });
    el.querySelectorAll('[data-tb-jump]').forEach(btn => {
      btn.onclick = () => jumpToChunk(btn.dataset.tbJump);
    });
    if ($('readerRangeFrom') && summary.page_min) $('readerRangeFrom').min = String(summary.page_min);
    if ($('readerRangeTo') && summary.page_max) {
      $('readerRangeFrom').max = String(summary.page_max);
      $('readerRangeTo').max = String(summary.page_max);
      $('readerRangeTo').placeholder = `最大 ${summary.page_max}`;
    }
  }

  function syncBatchCount() {
    const countEl = $('readerSelectedCount');
    if (countEl) countEl.textContent = `已选 ${selectedIds.size} 段`;
    const allCheckbox = $('readerSelectAll');
    if (allCheckbox) {
      const visibleIds = queueItems.map(x => x.id);
      allCheckbox.checked = visibleIds.length > 0 && visibleIds.every(id => selectedIds.has(id));
    }
    const hasRange = rangeFrom != null || rangeTo != null;
    document.querySelectorAll('[data-tb-batch]').forEach(btn => {
      btn.disabled = selectedIds.size === 0 && !hasRange;
    });
    if ($('readerBatchClean')) {
      $('readerBatchClean').disabled = selectedIds.size === 0 && !hasRange;
    }
  }

  function renderQueue() {
    const listEl = $('readerChunkQueue');
    if (!listEl) return;
    const rangeTag = (rangeFrom != null || rangeTo != null) ? `（第 ${rangeFrom ?? 1}–${rangeTo ?? '末'} 页）` : '';
    if ($('readerQueueCount')) $('readerQueueCount').textContent = queueTotal ? `· ${queueTotal} 段${rangeTag}` : `· 0 段${rangeTag}`;
    if ($('readerQueuePageInfo')) {
      const start = queueTotal ? queueOffset + 1 : 0;
      const end = Math.min(queueTotal, queueOffset + queueItems.length);
      $('readerQueuePageInfo').textContent = queueTotal ? `${start}–${end} / ${queueTotal}` : '0 / 0';
    }
    if ($('readerQueuePrev')) $('readerQueuePrev').disabled = queueOffset <= 0;
    if ($('readerQueueNext')) $('readerQueueNext').disabled = queueOffset + queueLimit >= queueTotal;

    if (!queueItems.length) {
      listEl.innerHTML = '<p class="muted" style="margin:8px 0;">当前筛选条件下没有片段。</p>';
      syncBatchCount();
      return;
    }
    listEl.innerHTML = queueItems.map((item, idx) => {
      const badgeCls = item.review_status === 'approved' ? 'is-tool' : item.review_status === 'rejected' ? 'is-boundary' : 'is-fallback';
      const checked = selectedIds.has(item.id) ? 'checked' : '';
      const active = chunk && chunk.id === item.id ? ' is-active' : '';
      return `<div class="tb-queue-item${active}" data-q-id="${item.id}"><input type="checkbox" data-q-check="${item.id}" data-q-index="${idx}" ${checked} aria-label="选择 ${escapeHtml(item.page_start ? `第 ${item.page_start} 页` : (item.heading || '书目页'))}" /><button type="button" class="tb-queue-open" data-q-open="${item.id}"><span class="tb-queue-meta"><b>${item.page_start ? `PDF 第 ${Number(item.page_start)} 页` : '书目/说明'}</b>${item.heading ? `<span>${escapeHtml(item.heading)}</span>` : ''}<span class="source-badge ${badgeCls}">${escapeHtml(statuses[item.review_status] || '待校对')}</span>${item.is_empty ? '<span class="source-badge is-boundary">空页</span>' : ''}</span><small>${escapeHtml(item.preview || '（暂无文字层，需对照原页补录）')}</small></button></div>`;
    }).join('');
    listEl.querySelectorAll('[data-q-check]').forEach(cb => {
      cb.addEventListener('click', event => {
        const idx = Number(cb.dataset.qIndex);
        const id = Number(cb.dataset.qCheck);
        if (event.shiftKey && lastCheckedIndex >= 0 && lastCheckedIndex < queueItems.length) {
          const [lo, hi] = idx < lastCheckedIndex ? [idx, lastCheckedIndex] : [lastCheckedIndex, idx];
          for (let i = lo; i <= hi; i++) {
            const targetId = queueItems[i].id;
            if (cb.checked) selectedIds.add(targetId); else selectedIds.delete(targetId);
          }
          renderQueue();
        } else {
          if (cb.checked) selectedIds.add(id); else selectedIds.delete(id);
          syncBatchCount();
        }
        lastCheckedIndex = idx;
      });
    });
    listEl.querySelectorAll('[data-q-open]').forEach(btn => {
      btn.onclick = () => jumpToChunk(btn.dataset.qOpen);
    });
    syncBatchCount();
  }

  async function loadQueue(resetOffset = false) {
    if (!book) return;
    if (resetOffset) { queueOffset = 0; selectedIds.clear(); lastCheckedIndex = -1; }
    const params = new URLSearchParams({ offset: String(queueOffset), limit: String(queueLimit) });
    if (queueFilter === 'empty') params.set('empty_only', 'true');
    else if (queueFilter !== 'all') params.set('status', queueFilter);
    if (queueQuery.trim()) params.set('q', queueQuery.trim());
    if (rangeFrom != null) params.set('page_from', String(rangeFrom));
    if (rangeTo != null) params.set('page_to', String(rangeTo));
    try {
      const targetId = book.id;
      const data = await request(`/${targetId}/chunks?${params}`);
      if (book?.id !== targetId) return;
      queueItems = data.items || [];
      queueTotal = data.total || 0;
      renderSummary(data.summary);
      renderQueue();
    } catch (error) {
      if ($('readerBatchStatus')) $('readerBatchStatus').textContent = `队列读取失败：${error.message}`;
    }
  }

  async function list() {
    try {
      const response = await fetch(`${API}/knowledge/documents`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '读取失败');
      $('textbookList').innerHTML = data.items.length
        ? data.items.map(x => {
          const total = Number(x.chunk_count || 0);
          const approved = Number(x.approved_count || 0);
          const empty = Number(x.empty_count || 0);
          const pct = total ? Math.round(approved / total * 100) : 0;
          return `<button type="button" data-book="${x.id}"><b>${escapeHtml(x.title)}</b><small>${escapeHtml(x.course)} · ${escapeHtml(x.chapter || '未分章')} · ${statuses[x.review_status] || '待审核'}</small><div class="tb-card-progress"><div class="tb-progress-track"><i style="width:${pct}%"></i></div><small>已审核 ${approved}/${total} 段（${pct}%）${empty ? ` · 空页 ${empty}` : ''}</small></div></button>`;
        }).join('')
        : '<div class="library-empty">导入课程 PDF，开始对照阅读与校对。</div>';
      $('textbookList').querySelectorAll('[data-book]').forEach(button => button.onclick = () => open(Number(button.dataset.book)));
    } catch (error) {
      $('textbookList').textContent = error.message;
    }
  }

  async function revisions() {
    const requestedId = chunk.id;
    const data = await request(`/chunks/${requestedId}/revisions`);
    if (chunk?.id !== requestedId) return;
    $('chunkRevisionList').innerHTML = data.items.length
      ? data.items.map(x => `<div><small>${escapeHtml(x.reason || '')} · ${statuses[x.review_status] || '待校对'}${x.created_at ? ` · ${escapeHtml(formatShortTime(x.created_at))}` : ''}</small><button type="button" data-restore-chunk="${x.id}">载入该版本</button></div>`).join('')
      : '<small>暂无修订记录，第一次校对将保留编辑前原文。</small>';
    $('chunkRevisionList').querySelectorAll('[data-restore-chunk]').forEach(button => button.onclick = () => {
      const item = data.items.find(x => String(x.id) === button.dataset.restoreChunk);
      $('readerText').value = item.content;
      $('readerHeading').value = item.heading || '';
      $('readerChunkStatus').value = 'unreviewed';
      lastPreCleanText = null;
      if ($('undoReaderOcr')) $('undoReaderOcr').hidden = true;
      $('readerStatus').textContent = '已载入历史版本；请核对后保存，不会立即覆盖当前片段。';
    });
  }

  function rememberDraft() {
    if (!chunk) return;
    const draft = { content: $('readerText').value, heading: $('readerHeading').value, status: $('readerChunkStatus').value };
    const savedStatus = chunk.review_status === 'draft' ? 'unreviewed' : chunk.review_status;
    if (draft.content !== chunk.content || draft.heading !== (chunk.heading || '') || draft.status !== savedStatus) drafts.set(chunk.id, draft);
    else drafts.delete(chunk.id);
  }

  function preview() {
    $('readerMathPreview').textContent = $('readerText').value;
    typesetMath($('readerMathPreview'));
  }

  function syncNavButtons() {
    if (!book || !chunk) return;
    const idx = book.chunks.findIndex(x => x.id === chunk.id);
    if ($('readerPrevPage')) $('readerPrevPage').disabled = idx <= 0;
    if ($('readerNextPage')) $('readerNextPage').disabled = idx < 0 || idx >= book.chunks.length - 1;
  }

  async function page() {
    chunk = book.chunks.find(x => String(x.id) === $('readerPage').value);
    if (!chunk) return;
    lastPreCleanText = null;
    if ($('undoReaderOcr')) $('undoReaderOcr').hidden = true;
    const draft = drafts.get(chunk.id);
    $('readerText').value = draft?.content ?? chunk.content;
    $('readerHeading').value = draft?.heading ?? chunk.heading ?? '';
    $('readerChunkStatus').value = draft?.status ?? (chunk.review_status === 'draft' ? 'unreviewed' : chunk.review_status);
    $('readerMathPreview').textContent = '';
    $('readerStatus').textContent = draft
      ? '已恢复当前页面中尚未保存的校对草稿。请核对后保存。'
      : chunk.content
        ? '请对照原页核对文字、公式与必要条件。'
        : '未提取到文字层，可能是扫描页。请对照原页补录文字与公式；不会自动判为已审核。';
    $('originalPdf').hidden = !book.has_original;
    $('originalPdfUnavailable').hidden = book.has_original;
    $('originalPdfLink').hidden = !book.has_original;
    if (book.has_original) {
      const targetPage = Number.isInteger(chunk.page_start) && chunk.page_start > 0 ? chunk.page_start : 1;
      const url = `${API}/textbooks/${book.id}/file?reader_page=${targetPage}#page=${targetPage}&view=FitH&navpanes=0`;
      $('originalPdf').src = url;
      $('originalPdfLink').href = url;
    }
    syncNavButtons();
    renderQueue();
    try { await revisions(); } catch (error) { $('chunkRevisionList').textContent = error.message; }
  }

  async function open(id) {
    rememberDraft();
    const requestedVersion = ++readerRequest;
    selectedIds.clear();
    sessionTouchedPages = new Set();
    rangeFrom = null;
    rangeTo = null;
    if ($('readerRangeFrom')) $('readerRangeFrom').value = '';
    if ($('readerRangeTo')) $('readerRangeTo').value = '';
    queueOffset = 0;
    if ($('readerBatchStatus')) $('readerBatchStatus').textContent = '';
    try {
      const loaded = await request(`/${id}`);
      if (requestedVersion !== readerRequest) return;
      book = loaded;
      $('textbookReader').hidden = false;
      $('readerTitle').textContent = book.title;
      $('readerDocumentTitle').value = book.title;
      $('readerCourse').value = book.course;
      $('readerChapter').value = book.chapter || '';
      $('readerDocumentStatus').value = book.review_status === 'unreviewed' ? 'draft' : book.review_status;
      $('readerPage').innerHTML = book.chunks.map(x => `<option value="${x.id}">${x.page_start ? `第 ${x.page_start} 页` : '书目/说明'} · ${statuses[x.review_status] || '待校对'}</option>`).join('');
      await page();
      await loadQueue(true);
    } catch (error) {
      $('readerStatus').textContent = error.message;
    }
  }

  async function saveChunk(targetStatus = null, advanceToNext = false) {
    if (!chunk) return;
    const target = chunk;
    const status = targetStatus ?? $('readerChunkStatus').value;
    const payload = { content: $('readerText').value, heading: $('readerHeading').value, review_status: status };
    const saveBtn = $('saveChunkReview');
    const nextBtn = $('saveAndNextUnreviewed');
    saveBtn.disabled = true;
    if (nextBtn) nextBtn.disabled = true;
    try {
      const data = await request(`/chunks/${target.id}`, 'PUT', payload);
      Object.assign(target, data);
      sessionTouchedPages.add(target.id);
      lastPreCleanText = null;
      if ($('undoReaderOcr')) $('undoReaderOcr').hidden = true;
      $('readerChunkStatus').value = data.review_status;
      const option = [...$('readerPage').options].find(x => String(x.value) === String(target.id));
      if (option) option.textContent = `第 ${target.page_start} 页 · ${statuses[data.review_status]}`;
      if (chunk?.id === target.id) {
        rememberDraft();
        await revisions();
        preview();
      }
      await loadQueue(false);
      await list();
      if (advanceToNext) {
        const curIdx = book.chunks.findIndex(x => x.id === target.id);
        const after = book.chunks.slice(curIdx + 1).find(x => x.review_status !== 'approved' && x.review_status !== 'rejected' && (x.content || '').trim());
        const wrapped = after || book.chunks.find(x => x.id !== target.id && x.review_status !== 'approved' && x.review_status !== 'rejected' && (x.content || '').trim());
        if (wrapped) {
          $('readerPage').value = String(wrapped.id);
          await page();
          $('readerStatus').textContent = `第 ${target.page_start} 页已批准，已自动跳转到下一待校对页（第 ${wrapped.page_start} 页）。`;
        } else {
          $('readerStatus').textContent = `第 ${target.page_start} 页已批准！本书其余非空片段已全部处理。`;
        }
      } else {
        $('readerStatus').textContent = drafts.has(target.id)
          ? '上一版校对已保存；当前新增编辑仍是草稿。'
          : '校对已保存，编辑前版本保留在修订记录中。';
      }
    } catch (error) {
      $('readerStatus').textContent = error.message;
    } finally {
      saveBtn.disabled = false;
      if (nextBtn) nextBtn.disabled = false;
    }
  }

  function readPageRangeInputs() {
    const fromRaw = ($('readerRangeFrom')?.value || '').trim();
    const toRaw = ($('readerRangeTo')?.value || '').trim();
    const from = fromRaw ? Number(fromRaw) : null;
    const to = toRaw ? Number(toRaw) : null;
    if ((from !== null && (!Number.isInteger(from) || from < 1)) || (to !== null && (!Number.isInteger(to) || to < 1))) {
      throw new Error('页码区间请输入正整数。');
    }
    if (from !== null && to !== null && to < from) {
      throw new Error('结束页码不能小于起始页码。');
    }
    return { from, to };
  }

  window.MathTextbooks = { list, open };

  $('openTextbookImport').onclick = () => $('textbookImportDialog').showModal();
  $('closeTextbookImport').onclick = () => $('textbookImportDialog').close();
  $('textbookImportForm').onsubmit = async event => {
    event.preventDefault();
    const file = $('importBookFile').files[0];
    if (!file) return;
    $('submitTextbookImport').disabled = true;
    $('textbookImportStatus').textContent = '正在提取文字，请等待…';
    try {
      if (file.size > 50 * 1024 * 1024) throw new Error('文件超过 50 MB，请分章导入');
      const query = new URLSearchParams({ title: $('importBookTitle').value, course: $('importBookCourse').value, chapter: $('importBookChapter').value });
      const response = await fetch(`${API}/textbooks/upload?${query}`, { method: 'POST', headers: { 'Content-Type': 'application/pdf' }, body: file });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '导入失败');
      $('textbookImportDialog').close();
      await list();
      await open(data.id);
      $('readerStatus').textContent = `${data.message}${data.empty_pages ? ` ${data.empty_pages} 页没有文字层，请对照补录。` : ''}`;
    } catch (error) {
      $('textbookImportStatus').textContent = error.message;
    } finally {
      $('submitTextbookImport').disabled = false;
    }
  };

  $('readerPage').onchange = () => { rememberDraft(); page(); };
  $('readerPrevPage')?.addEventListener('click', () => {
    if (!book || !chunk) return;
    const idx = book.chunks.findIndex(x => x.id === chunk.id);
    if (idx > 0) { rememberDraft(); $('readerPage').value = String(book.chunks[idx - 1].id); page(); }
  });
  $('readerNextPage')?.addEventListener('click', () => {
    if (!book || !chunk) return;
    const idx = book.chunks.findIndex(x => x.id === chunk.id);
    if (idx >= 0 && idx < book.chunks.length - 1) { rememberDraft(); $('readerPage').value = String(book.chunks[idx + 1].id); page(); }
  });

  ['readerText', 'readerHeading', 'readerChunkStatus'].forEach(id =>
    $(id).addEventListener(id === 'readerChunkStatus' ? 'change' : 'input', () => {
      rememberDraft();
      if (drafts.has(chunk?.id)) $('readerStatus').textContent = '校对草稿尚未保存；切换页码会在当前页面中保留。';
    })
  );

  // Proofreading keyboard shortcuts inside the editor
  $('readerText')?.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      saveChunk(null, false);
    } else if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key === 'Enter') {
      event.preventDefault();
      saveChunk('approved', true);
    }
  });

  // Single-page one-click OCR cleanup with instant Undo
  $('cleanReaderOcr')?.addEventListener('click', async () => {
    if (!chunk) return;
    const btn = $('cleanReaderOcr');
    const mode = $('readerOcrMode')?.value || 'unicode';
    const before = $('readerText').value;
    if (!before.trim()) {
      $('readerStatus').textContent = '当前页为空白扫描页，无需 OCR 清洗。';
      return;
    }
    btn.disabled = true;
    try {
      const res = await request('/clean-preview', 'POST', { text: before, mode });
      if (!res.changed) {
        $('readerStatus').textContent = res.summary || '未发现常见 OCR 乱码或符号异常。';
        return;
      }
      lastPreCleanText = before;
      $('readerText').value = res.cleaned;
      if ($('undoReaderOcr')) $('undoReaderOcr').hidden = false;
      rememberDraft();
      preview();
      $('readerStatus').textContent = `已清洗 ${res.total_fixes} 处（${res.summary}）。请对照原页核对后保存，或点「撤销清洗」还原。`;
    } catch (error) {
      $('readerStatus').textContent = `OCR 清洗失败：${error.message}`;
    } finally {
      btn.disabled = false;
    }
  });

  $('undoReaderOcr')?.addEventListener('click', () => {
    if (lastPreCleanText === null) return;
    $('readerText').value = lastPreCleanText;
    lastPreCleanText = null;
    $('undoReaderOcr').hidden = true;
    rememberDraft();
    preview();
    $('readerStatus').textContent = '已撤销本次 OCR 清洗。';
  });

  $('previewReaderMath').onclick = preview;
  $('saveChunkReview').onclick = () => saveChunk(null, false);
  $('saveAndNextUnreviewed')?.addEventListener('click', () => saveChunk('approved', true));

  $('saveDocumentReview').onclick = async event => {
    event.target.disabled = true;
    try {
      const changed = await request(`/${book.id}`, 'PUT', { title: $('readerDocumentTitle').value, course: $('readerCourse').value, chapter: $('readerChapter').value, review_status: $('readerDocumentStatus').value });
      if (book?.id === changed.id) { Object.assign(book, changed); $('readerTitle').textContent = changed.title; }
      await list();
      $('readerStatus').textContent = '教材信息与审核状态已保存；片段仍按各自审核状态使用。';
    } catch (error) {
      $('readerStatus').textContent = error.message;
    } finally {
      event.target.disabled = false;
    }
  };

  $('askReadingSelection').onclick = () => {
    if (askController) { $('readerStatus').textContent = '请先等待当前回答完成或取消。'; return; }
    const text = $('readerText'), selection = text.value.slice(text.selectionStart, text.selectionEnd).trim();
    if (!selection) { $('readerStatus').textContent = '请先在教材文本框中选中要提问的一段。'; return; }
    if (selection.length > 6000) { $('readerStatus').textContent = '选段较长，请缩小到 6000 字以内。'; return; }
    MathWorkspace.setMode('explain');
    MathWorkspace.showView('ask');
    $('question').value = `教材：${book.title} · ${book.course} · ${book.chapter || '未分章'} · PDF 第 ${chunk.page_start} 页（片段${text.value === chunk.content ? statuses[chunk.review_status] : '个人校对草稿，未保存'}；教材${statuses[book.review_status]}）\n选段：\n${selection}\n\n问题：${$('readerQuestion').value.trim() || '请解释这段内容的条件、推理和含义。'}`;
    $('question').dispatchEvent(new Event('input', { bubbles: true }));
    $('question').focus();
  };

  /* Queue filters, page-range selection & batch actions */
  document.querySelectorAll('[data-tb-filter]').forEach(btn => {
    btn.onclick = () => {
      queueFilter = btn.dataset.tbFilter;
      document.querySelectorAll('[data-tb-filter]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
      loadQueue(true);
    };
  });
  let searchTimer = 0;
  $('readerQueueSearch')?.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { queueQuery = $('readerQueueSearch').value; loadQueue(true); }, 220);
  });
  $('readerQueueRefresh')?.addEventListener('click', () => loadQueue(false));
  $('readerQueuePrev')?.addEventListener('click', () => { queueOffset = Math.max(0, queueOffset - queueLimit); loadQueue(false); });
  $('readerQueueNext')?.addEventListener('click', () => { if (queueOffset + queueLimit < queueTotal) { queueOffset += queueLimit; loadQueue(false); } });

  $('readerRangeFilter')?.addEventListener('click', () => {
    try {
      const { from, to } = readPageRangeInputs();
      rangeFrom = from;
      rangeTo = to;
      if ($('readerBatchStatus')) $('readerBatchStatus').textContent = (from || to) ? `已筛选第 ${from ?? 1}–${to ?? '末'} 页` : '已清除页码区间筛选';
      loadQueue(true);
    } catch (error) {
      if ($('readerBatchStatus')) $('readerBatchStatus').textContent = error.message;
    }
  });

  $('readerRangeSelect')?.addEventListener('click', async () => {
    if (!book) return;
    try {
      const { from, to } = readPageRangeInputs();
      if (from == null && to == null) {
        $('readerBatchStatus').textContent = '请先输入起始页和结束页码。';
        return;
      }
      rangeFrom = from;
      rangeTo = to;
      const start = from ?? 1;
      const end = to ?? start;
      const matched = (book.chunks || []).filter(c => {
        const p = Number(c.page_start || 0);
        if (p < start || p > end) return false;
        if (queueFilter === 'empty') return !(c.content || '').trim();
        if (queueFilter !== 'all') return c.review_status === queueFilter;
        return true;
      }).slice(0, 200);
      selectedIds.clear();
      matched.forEach(c => selectedIds.add(c.id));
      $('readerBatchStatus').textContent = `已按区间选中第 ${start}–${end} 页共 ${selectedIds.size} 段。`;
      await loadQueue(false);
    } catch (error) {
      if ($('readerBatchStatus')) $('readerBatchStatus').textContent = error.message;
    }
  });

  $('readerRangeClear')?.addEventListener('click', () => {
    rangeFrom = null;
    rangeTo = null;
    if ($('readerRangeFrom')) $('readerRangeFrom').value = '';
    if ($('readerRangeTo')) $('readerRangeTo').value = '';
    selectedIds.clear();
    if ($('readerBatchStatus')) $('readerBatchStatus').textContent = '已清空页码区间与勾选项。';
    loadQueue(true);
  });

  $('readerSelectAll')?.addEventListener('change', event => {
    if (event.target.checked) queueItems.forEach(item => selectedIds.add(item.id));
    else queueItems.forEach(item => selectedIds.delete(item.id));
    renderQueue();
  });

  document.querySelectorAll('[data-tb-batch]').forEach(btn => {
    btn.onclick = async () => {
      if (!book) return;
      const targetStatus = btn.dataset.tbBatch;
      const hasIds = selectedIds.size > 0;
      const hasRange = rangeFrom != null || rangeTo != null;
      if (!hasIds && !hasRange) return;
      const payload = hasIds
        ? { chunk_ids: [...selectedIds], review_status: targetStatus, reason: '队列批量审核' }
        : { page_from: rangeFrom ?? 1, page_to: rangeTo ?? rangeFrom ?? 1, review_status: targetStatus, reason: `区间批量审核（第 ${rangeFrom ?? 1}-${rangeTo ?? rangeFrom ?? 1} 页）` };
      btn.disabled = true;
      $('readerBatchStatus').textContent = '正在批量更新…';
      try {
        const res = await request(`/${book.id}/chunks/batch-review`, 'POST', payload);
        const updatedSet = new Set(res.updated_ids || []);
        updatedSet.forEach(id => {
          sessionTouchedPages.add(id);
          const found = book.chunks.find(c => c.id === id);
          if (found) {
            found.review_status = targetStatus;
            const opt = [...$('readerPage').options].find(o => String(o.value) === String(id));
            if (opt) opt.textContent = `第 ${found.page_start} 页 · ${statuses[targetStatus]}`;
          }
        });
        selectedIds.clear();
        const skipNote = res.skipped_empty_pages?.length ? `（已跳过 ${res.skipped_empty_pages.length} 个空扫描页：${res.skipped_empty_pages.slice(0, 8).join(', ')}）` : '';
        $('readerBatchStatus').textContent = `已更新 ${res.updated} 段为「${statuses[targetStatus]}」${skipNote}`;
        if (chunk && updatedSet.has(chunk.id)) $('readerChunkStatus').value = targetStatus;
        await loadQueue(false);
        await list();
      } catch (error) {
        $('readerBatchStatus').textContent = `批量更新失败：${error.message}`;
      } finally {
        syncBatchCount();
      }
    };
  });

  $('readerBatchClean')?.addEventListener('click', async () => {
    if (!book) return;
    const hasIds = selectedIds.size > 0;
    const hasRange = rangeFrom != null || rangeTo != null;
    if (!hasIds && !hasRange) return;
    const mode = $('readerBatchCleanMode')?.value || 'unicode';
    const basePayload = hasIds
      ? { chunk_ids: [...selectedIds], mode, reason: `批量 OCR 清洗（${mode}）` }
      : { page_from: rangeFrom ?? 1, page_to: rangeTo ?? rangeFrom ?? 1, mode, reason: `区间批量 OCR 清洗（第 ${rangeFrom ?? 1}-${rangeTo ?? rangeFrom ?? 1} 页）` };
    const btn = $('readerBatchClean');
    btn.disabled = true;
    $('readerBatchStatus').textContent = '正在执行批量 OCR 清洗…';
    try {
      const res = await request(`/${book.id}/chunks/batch-clean`, 'POST', { ...basePayload, dry_run: false });
      (res.updated_chunks || []).forEach(u => {
        sessionTouchedPages.add(u.id);
        const found = book.chunks.find(c => c.id === u.id);
        if (found) found.content = u.content;
        if (chunk?.id === u.id) {
          $('readerText').value = u.content;
          preview();
        }
      });
      $('readerBatchStatus').textContent = res.modified
        ? `已清洗 ${res.modified} 页（共修复 ${res.total_fixes} 处，修订历史均可还原；未自动变更审核状态）。`
        : '所选范围内未发现常见 OCR 乱码或符号异常。';
      await loadQueue(false);
      if (chunk) await revisions();
    } catch (error) {
      $('readerBatchStatus').textContent = `批量 OCR 清洗失败：${error.message}`;
    } finally {
      syncBatchCount();
    }
  });
})();
