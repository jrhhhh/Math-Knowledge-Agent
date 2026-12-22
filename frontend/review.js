/* Spaced Review Queue: mastery progress bar, error-type filtering, and timed independent retest launch */
(() => {
  let filter = 'due';
  let errorFilter = '';
  let items = [];
  let userToggled = false;

  const names = {
    needs_review: '需要复习',
    hinted_complete: '依据反馈或提示完成',
    independent_complete: '独立完成 · 待延迟重测',
    stable: '稳定掌握',
  };
  const stateClass = {
    needs_review: 'is-due',
    hinted_complete: 'is-hinted',
    independent_complete: 'is-retest',
    stable: 'is-stable',
  };
  const errorLabels = {
    missing_assumption: '条件缺失',
    invalid_inference: '推理缺口',
    wrong_theorem: '定理使用不当',
    incomplete: '过程不完整',
    undefined_symbol: '符号未定义',
    circular_reasoning: '循环论证',
  };

  const ws = $('reviewWorkspace');
  const reviewList = $('reviewList');
  let progressWrap = $('reviewProgress');
  let errorFilterBar = $('reviewErrorFilters');

  if (ws && !progressWrap) {
    progressWrap = document.createElement('div');
    progressWrap.id = 'reviewProgress';
    progressWrap.className = 'review-progress';
    const toolbar = ws.querySelector('.review-toolbar');
    if (toolbar) ws.insertBefore(progressWrap, toolbar);
    else ws.appendChild(progressWrap);
  }
  if (ws && !errorFilterBar && reviewList) {
    errorFilterBar = document.createElement('div');
    errorFilterBar.id = 'reviewErrorFilters';
    errorFilterBar.className = 'review-error-filters';
    errorFilterBar.hidden = true;
    ws.insertBefore(errorFilterBar, reviewList);
  }

  ws?.addEventListener('toggle', () => { userToggled = true; });

  function renderProgress() {
    if (!progressWrap) return;
    if (!items.length) {
      progressWrap.innerHTML = '';
      return;
    }
    const counts = { stable: 0, independent_complete: 0, hinted_complete: 0, needs_review: 0 };
    items.forEach((x) => { counts[x.state] = (counts[x.state] || 0) + 1; });
    const total = items.length;
    const pct = (n) => `${((n / total) * 100).toFixed(1)}%`;
    progressWrap.innerHTML = `
      <div class="review-progress-bar" role="img" aria-label="复习掌握度分布">
        ${counts.stable ? `<span class="seg-stable" style="width:${pct(counts.stable)}" title="稳定掌握 ${counts.stable} 题"></span>` : ''}
        ${counts.independent_complete ? `<span class="seg-retest" style="width:${pct(counts.independent_complete)}" title="待延迟重测 ${counts.independent_complete} 题"></span>` : ''}
        ${counts.hinted_complete ? `<span class="seg-hinted" style="width:${pct(counts.hinted_complete)}" title="提示完成 ${counts.hinted_complete} 题"></span>` : ''}
        ${counts.needs_review ? `<span class="seg-due" style="width:${pct(counts.needs_review)}" title="需要复习 ${counts.needs_review} 题"></span>` : ''}
      </div>
      <div class="review-progress-legend">
        <span><i class="seg-stable"></i>稳定掌握 ${counts.stable}</span>
        <span><i class="seg-retest"></i>待延迟重测 ${counts.independent_complete}</span>
        <span><i class="seg-hinted"></i>提示完成 ${counts.hinted_complete}</span>
        <span><i class="seg-due"></i>需复习 ${counts.needs_review}</span>
      </div>
    `;
  }

  function renderErrorChips() {
    if (!errorFilterBar) return;
    if (filter !== 'wrong') {
      errorFilterBar.hidden = true;
      errorFilter = '';
      return;
    }
    const wrongItems = items.filter((x) => x.has_error_history);
    const freq = {};
    wrongItems.forEach((x) => {
      const k = x.last_error_type || x.error_type || '';
      if (k) freq[k] = (freq[k] || 0) + 1;
    });
    const keys = Object.keys(freq);
    if (!keys.length) {
      errorFilterBar.hidden = true;
      return;
    }
    errorFilterBar.hidden = false;
    errorFilterBar.innerHTML = `<button type="button" data-err-chip="" aria-pressed="${errorFilter === ''}">全部错题 (${wrongItems.length})</button>`
      + keys.map((k) => `<button type="button" data-err-chip="${escapeHtml(k)}" aria-pressed="${errorFilter === k}">${escapeHtml(errorLabels[k] || k)} (${freq[k]})</button>`).join('');
    errorFilterBar.querySelectorAll('[data-err-chip]').forEach((btn) => {
      btn.onclick = () => {
        errorFilter = btn.dataset.errChip;
        render();
      };
    });
  }

  function render() {
    renderProgress();
    renderErrorChips();
    let visible = items.filter((x) => filter === 'all' || (filter === 'wrong' ? x.has_error_history : x.due));
    if (filter === 'wrong' && errorFilter) {
      visible = visible.filter((x) => (x.last_error_type || x.error_type || '') === errorFilter);
    }

    reviewList.innerHTML = visible.length
      ? visible.map((x) => {
        const errTag = x.last_error_type || x.error_type;
        return `
          <article class="review-card ${stateClass[x.state] || ''}">
            <div class="review-card-top">
              <b>${escapeHtml(x.title)}</b>
              <span class="review-state-pill ${stateClass[x.state] || ''}">${names[x.state] || x.state}${x.pending_retest ? ' · 待审' : ''}</span>
            </div>
            <p>${escapeHtml(x.last_feedback || '先回忆条件和方法，再独立作答。')}</p>
            <small>
              ${x.first_error_step ? `最近首错：第 ${x.first_error_step} 步${errTag ? `（${escapeHtml(errorLabels[errTag] || errTag)}）` : ''} · ` : ''}
              复习时间：${escapeHtml(new Date(`${x.due_at}Z`).toLocaleString('zh-CN'))} · 已连续独立通过 ${x.independent_streak} 次
            </small>
            <button type="button" data-start-retest="${x.problem_id}" data-retest-title="${escapeHtml(x.title)}">独立重测 ↗</button>
          </article>
        `;
      }).join('')
      : '<div class="library-empty">暂无符合条件的记录。完成人工审核后会自动生成间隔复习安排。</div>';

    reviewList.querySelectorAll('[data-start-retest]').forEach((button) => {
      button.onclick = async () => {
        MathPractice.clearRevision();
        $('practiceProblem').value = button.dataset.startRetest;
        $('practiceAnswer').value = '';
        $('practiceIndependent').checked = false;
        await loadPracticeProblem();
        $('practiceStatus').textContent = '独立重测：请先作答，暂不查看历史解答或提示。提交后仍需人工审核。';
        if (ws) ws.open = false;
        document.querySelectorAll('.attempt-analysis,.attempt-review').forEach((x) => { x.open = false; });
        $('practiceHistory').hidden = true;
        window.MathPractice?.startRetest?.(button.dataset.retestTitle || '');
        $('practiceAnswer').focus();
      };
    });
    typesetMath(reviewList);
  }

  async function load() {
    try {
      const response = await fetch(`${API}/learning/reviews`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || '读取失败');
      items = data.items || [];
      $('reviewCounts').textContent = `${data.counts.due} 题待复习 · ${data.counts.stable} 题稳定掌握 · ${data.counts.pending} 待审核`;
      const navLink = document.querySelector('nav a[href="#practice"]');
      if (navLink) {
        let badge = navLink.querySelector('.nav-due-badge');
        if (data.counts.due > 0) {
          if (!badge) {
            badge = document.createElement('span');
            badge.className = 'nav-due-badge';
            navLink.appendChild(badge);
          }
          badge.textContent = String(data.counts.due);
          badge.setAttribute('aria-label', `${data.counts.due} 题待复习`);
        } else {
          badge?.remove();
        }
      }
      // Surface due reviews automatically on first load so learners don't miss them
      if (ws && !userToggled && data.counts.due > 0) {
        ws.open = true;
      }
      render();
    } catch (error) {
      $('reviewCounts').textContent = '暂不可用';
      reviewList.textContent = error.message;
    }
  }

  document.querySelectorAll('[data-review-filter]').forEach((button) => {
    button.onclick = () => {
      filter = button.dataset.reviewFilter;
      errorFilter = '';
      document.querySelectorAll('[data-review-filter]').forEach((x) => x.setAttribute('aria-pressed', String(x === button)));
      render();
    };
  });
  $('practiceProblem').addEventListener('change', () => { $('practiceHistory').hidden = false; });
  $('practiceForm').addEventListener('submit', () => { $('practiceHistory').hidden = false; });
  window.MathReview = { load };
  load();
})();
