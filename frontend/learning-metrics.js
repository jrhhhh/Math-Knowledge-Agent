(() => {
  let snapshot = null;
  let version = 0;
  let visitPending = false;
  let lastVisitDay = '';
  const seconds = (n) => (n === null ? '暂无样本' : n < 60 ? `${Math.round(n)} 秒` : n < 3600 ? `${(n / 60).toFixed(1)} 分钟` : `${(n / 3600).toFixed(1)} 小时`);

  async function visit() {
    if (visitPending) return;
    const day = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date());
    if (lastVisitDay === day) return;
    visitPending = true;
    try {
      const r = await fetch(`${API}/learning/visit`, { method: 'POST' });
      if (r.ok) lastVisitDay = day;
    } catch (_) {} finally { visitPending = false; }
  }

  function renderFunnel(f) {
    const den = Math.max(1, f.submitted_problems || 0);
    const stages = [
      { label: '已作答题目', value: f.submitted_problems || 0, color: '#2D6CDF' },
      { label: '已获人工审核', value: f.reviewed_problems || 0, color: '#4B82E8' },
      { label: '反馈后再练', value: f.repeated_after_feedback || 0, color: '#2F9E8F' },
      { label: '24h 延迟独立掌握', value: f.delayed_independent_success || 0, color: '#22A06B' },
    ];
    return `
      <div class="metrics-funnel" aria-label="学习闭环转化漏斗">
        <div class="metrics-funnel-head"><strong>学习闭环转化漏斗</strong><small>以作答题目为分母（不以示例替代）</small></div>
        <div class="metrics-funnel-rows">
          ${stages.map((st) => {
            const pct = f.submitted_problems ? Math.round((st.value / den) * 100) : 0;
            return `
              <div class="metrics-funnel-row">
                <span>${st.label}</span>
                <div class="metrics-funnel-track"><i style="width:${Math.max(pct, st.value ? 4 : 0)}%;background:${st.color}"></i></div>
                <b>${st.value} <em>(${pct}%)</em></b>
              </div>
            `;
          }).join('')}
        </div>
      </div>
    `;
  }

  async function refresh() {
    const current = ++version;
    $('metricsStatus').textContent = '正在读取实际记录…';
    $('exportLearningMetrics').disabled = true;
    try {
      const r = await fetch(`${API}/learning/metrics?days=${$('metricsDays').value}`);
      const d = await r.json();
      if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : '统计参数或服务响应无效');
      if (current !== version) return;
      snapshot = d;
      const f = d.funnel;
      const g = d.feedback;
      const den = f.submitted_problems;
      const card = (label, value, note) => `<div class="metric-card"><span>${label}</span><b>${escapeHtml(String(value))}</b><small>${escapeHtml(note)}</small></div>`;
      let funnelHost = $('metricsFunnel');
      if (!funnelHost) {
        funnelHost = document.createElement('div');
        funnelHost.id = 'metricsFunnel';
        $('metricsCards').parentElement.insertBefore(funnelHost, $('metricsCards'));
      }
      funnelHost.innerHTML = renderFunnel(f);
      $('metricsCards').innerHTML = card('已作答题目', den, '按题目去重，为闭环统计分母')
        + card('已获人工审核', `${f.reviewed_problems} / ${den}`, '未审核不计入')
        + card('反馈后再练', `${f.repeated_after_feedback} / ${den}`, '新作答晚于上一份反馈')
        + card('延迟独立完成', `${f.delayed_independent_success} / ${den}`, '间隔至少 24 小时且审核正确')
        + card('审核等待中位数', seconds(g.median_review_wait_seconds), `${g.reviewed_wait_samples} 个时间样本；${g.pending_attempts} 份待审核`)
        + card('回答帮助度', `${g.helpful_answers} / ${g.rated_answers}`, `评分至少 4；${g.answers} 份回答中 ${g.answers - g.rated_answers} 份未评分`)
        + card('回答耗时中位数', seconds(g.median_answer_duration_seconds), `${g.answer_duration_samples} 个有耗时记录的样本`);
      $('metricsVisits').textContent = `本范围记录 ${d.visits.active_days} 个活跃日，其中 ${d.visits.recorded_return_days} 个为首次采集日之后的回访日。采集起点：${d.visits.collection_started_at ? new Date(d.visits.collection_started_at).toLocaleString('zh-CN') : '尚未采集'}。历史回访/留存率暂无数据。`;
      $('metricsEvidence').innerHTML = d.evidence.length
        ? d.evidence.map((x) => `<article><h4>题目 #${x.problem_id} · ${escapeHtml(x.title)}</h4><p>作答：${x.attempt_ids.map((id) => `#${id}`).join('、')}；审核：${x.reviewed_attempt_ids.map((id) => `#${id}`).join('、') || '暂无'}</p>${x.attempts.map((a) => `<p>#${a.id} 提交 ${escapeHtml(a.created_at)} UTC；审核 ${escapeHtml(a.reviewed_at || '暂无')} UTC；${escapeHtml(a.correctness)}；独立 ${escapeHtml(a.independent)}；提示 ${a.hint_level}</p>`).join('')}<p>反馈后再练：${x.repeat_pairs.map((p) => `#${p.feedback_attempt_id} → #${p.attempt_id}（${seconds(p.delay_seconds)}）`).join('；') || '暂无'}；延迟独立成功：${x.delayed_success_pairs.map((p) => `#${p.attempt_id}`).join('、') || '暂无'}</p></article>`).join('')
        : '<p>本范围没有作答记录；不会用示例数据替代。</p>';
      $('metricsStatus').textContent = `已更新 ${new Date(d.as_of).toLocaleString('zh-CN')}；${g.submitted_attempts} 份作答。${g.invalid_timestamp_samples ? `${g.invalid_timestamp_samples} 份异常审核时间已排除。` : ''}`;
      $('exportLearningMetrics').disabled = false;
    } catch (e) {
      if (current === version) {
        snapshot = null;
        $('metricsCards').innerHTML = '';
        $('metricsStatus').textContent = `统计读取失败：${e.message}`;
      }
    }
  }

  $('learningMetrics').addEventListener('toggle', () => { if ($('learningMetrics').open) refresh(); });
  $('refreshLearningMetrics').onclick = refresh;
  $('metricsDays').onchange = refresh;
  $('exportLearningMetrics').onclick = () => {
    if (!snapshot) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(snapshot, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'math-learning-metrics.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  visit();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) visit(); });
  setInterval(() => { if (!document.hidden) visit(); }, 1800000);
})();
