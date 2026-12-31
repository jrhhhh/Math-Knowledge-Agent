/* Today's Study Dashboard (#today): dedicated standalone workspace, lazy-loaded without touching other panels. */
(() => {
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const apiBase = () => window.MATH_AGENT_API || 'http://127.0.0.1:8000';

  async function loadDashboard() {
    const host = document.getElementById('todayDashboardBody');
    const kpiHost = document.getElementById('todayDashboardKpis');
    const summary = document.getElementById('todayDashboardSummary');
    if (!host) return;
    try {
      const res = await fetch(`${apiBase()}/learning/today-dashboard`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const d = await res.json();
      const c = d.summary_counts || {};
      if (summary) {
        summary.textContent = `本地实时概览 · 待复习 ${c.due_reviews || 0} 题 · 待校对教材 ${c.unreviewed_documents || 0} 本 · 待修订/核对 ${c.unfinished_attempts || 0} 条 · Lean 形式化已锁定 ${c.lean_locked_problems || 0}/${c.lean_total_problems || 0} 题`;
      }
      if (kpiHost) {
        kpiHost.innerHTML = `
          <div class="td-kpi"><span>到期复习</span><strong>${Number(c.due_reviews || 0)} <small>题</small></strong><em>错题档案 ${Number(c.wrong_archive || 0)} 题</em></div>
          <div class="td-kpi"><span>待校对教材</span><strong>${Number(c.unreviewed_documents || 0)} <small>本</small></strong><em>优先清理高频章节</em></div>
          <div class="td-kpi"><span>未完作答</span><strong>${Number(c.unfinished_attempts || 0)} <small>条</small></strong><em>含待审与需修订</em></div>
          <div class="td-kpi"><span>Lean 形式化锁定</span><strong>${Number(c.lean_locked_problems || 0)} / ${Number(c.lean_total_problems || 0)}</strong><em>支持分步内核核验</em></div>
        `;
      }

      const dueHtml = (d.due_reviews || []).length
        ? `<ul class="td-list">${d.due_reviews.map((it) => `<li><button type="button" class="td-link" data-td-prob="${Number(it.problem_id)}"><b>${esc(it.title)}</b><small>间隔 ${Number(it.interval_days)}d${it.first_error_step ? ` · 曾卡第 ${Number(it.first_error_step)} 步` : ''}</small></button></li>`).join('')}</ul>`
        : '<p class="muted">今日暂无到期复习题 ✓</p>';

      const chapHtml = (d.unreviewed_chapters || []).length
        ? `<ul class="td-list">${d.unreviewed_chapters.map((ch) => `<li><button type="button" class="td-link" data-td-doc="${Number(ch.document_id)}" data-td-page="${Number(ch.first_page || 1)}"><b>${esc(ch.title)}${ch.chapter ? ` · ${esc(ch.chapter)}` : ''}</b><small>${Number(ch.unreviewed_chunks)} 段待校对 · 从 PDF 第 ${Number(ch.first_page || 1)} 页开始</small></button></li>`).join('')}</ul>`
        : '<p class="muted">暂无积压未校对教材章节 ✓</p>';

      const attList = d.unfinished_work?.attempts || [];
      const convList = d.unfinished_work?.recent_conversations || [];
      const statusNames = { unverified: '待审核', incorrect: '需重做', partially_correct: '部分正确' };
      const unfinHtml = (attList.length || convList.length)
        ? `<ul class="td-list">${attList.map((a) => `<li><button type="button" class="td-link" data-td-prob="${Number(a.problem_id)}"><b>作答 #${Number(a.attempt_id)} · ${esc(a.problem_title)}</b><small>${esc(statusNames[a.correctness] || a.correctness)}${a.formal_locked ? ' · Lean ✓' : ''}</small></button></li>`).join('')}${convList.map((cv) => `<li><button type="button" class="td-link" data-td-conv="${Number(cv.id)}"><b>对话 · ${esc(cv.title || '未命名推导')}</b><small>回到对话继续推导 →</small></button></li>`).join('')}</ul>`
        : '<p class="muted">暂无未完成作答或挂起推导。</p>';

      const weakList = d.weak_concepts || [];
      const la = d.lean_analytics || {};
      const topWeak = la.top_weakness;
      const unlockedCount = Math.max(0, (c.lean_total_problems || 0) - (c.lean_locked_problems || 0));
      const weakHtml = `
        ${topWeak ? `<div class="td-weak-note"><b>Lean 高频卡壳：${esc(topWeak.label_zh)}（${Number(topWeak.count)} 次）</b><small>${esc(topWeak.advice_zh)}</small></div>` : ''}
        ${weakList.length ? `<ul class="td-list">${weakList.map((w) => `<li><button type="button" class="td-link" data-td-concept="${esc(w.name)}"><b>${esc(w.name)}</b><small>${(w.unmastered_prerequisites || []).length ? `先补前置：${w.unmastered_prerequisites.map((p) => esc(p.name)).join('、')}` : esc(w.field || '学习中')}</small></button></li>`).join('')}</ul>` : '<p class="muted">暂无标记薄弱的前置知识点。</p>'}
        ${unlockedCount > 0 ? `<button type="button" class="td-action-btn" data-td-batch-lean>为剩余 ${unlockedCount} 道题批量起草 Lean 签名 →</button>` : ''}
      `;

      host.innerHTML = `<div class="td-grid is-standalone">
        <article class="td-card"><span class="section-label">01 · 间隔复习</span><h4>待复习题目</h4>${dueHtml}</article>
        <article class="td-card"><span class="section-label">02 · 教材校对</span><h4>未校对高频章节</h4>${chapHtml}</article>
        <article class="td-card"><span class="section-label">03 · 进度续接</span><h4>未完作答与最近推导</h4>${unfinHtml}</article>
        <article class="td-card"><span class="section-label">04 · 薄弱点与形式化</span><h4>前置补强 & Lean 画像</h4>${weakHtml}</article>
      </div>`;

      host.querySelectorAll('[data-td-prob]').forEach((b) => b.addEventListener('click', () => window.openPracticeProblemById?.(Number(b.dataset.tdProb))));
      host.querySelectorAll('[data-td-doc]').forEach((b) => b.addEventListener('click', () => {
        window.MathWorkspace?.showView?.('course-reader');
        window.MathCourseReader?.openSource?.(Number(b.dataset.tdDoc), Number(b.dataset.tdPage || 1));
      }));
      host.querySelectorAll('[data-td-conv]').forEach((b) => b.addEventListener('click', () => {
        window.MathWorkspace?.showView?.('ask');
        const item = document.querySelector(`#conversationList [data-conversation-id="${b.dataset.tdConv}"]`);
        item?.click();
      }));
      host.querySelectorAll('[data-td-concept]').forEach((b) => b.addEventListener('click', () => {
        window.MathWorkspace?.showView?.('graph');
        const inp = document.getElementById('conceptSearch');
        const btn = document.getElementById('conceptSearchButton');
        if (inp && btn) { inp.value = b.dataset.tdConcept; btn.click(); }
      }));
      host.querySelector('[data-td-batch-lean]')?.addEventListener('click', () => {
        window.MathWorkspace?.showView?.('practice');
        window.LeanStudio?.openBatchFormalizeModal?.(() => loadDashboard());
      });
    } catch (_) {
      if (summary) summary.textContent = '本地学习概览暂不可用';
    }
  }

  document.getElementById('refreshTodayDashboard')?.addEventListener('click', () => loadDashboard());
  document.getElementById('leanAnalyticsWorkspace')?.addEventListener('toggle', (ev) => {
    if (ev.currentTarget.open) {
      window.LeanStudio?.loadLeanAnalytics?.(document.getElementById('leanAnalyticsBody'), document.getElementById('leanAnalyticsCounts'));
    }
  });
  document.addEventListener('workspacechange', (ev) => {
    if (ev.detail?.view === 'today') loadDashboard();
  });
  if (location.hash === '#today') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', loadDashboard);
    else loadDashboard();
  }
  window.MathTodayDashboard = { refresh: loadDashboard };
})();
