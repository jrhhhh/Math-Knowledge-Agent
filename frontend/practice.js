/* Reviewed attempts retain their drafts; machine analysis never grants correctness. */
(() => {
  let parentId = null;
  let currentProblem = null;
  let attemptInputMode = 'natural_language';
  let previewTimer = 0;
  let retestTimer = 0;
  let retestStartedAt = 0;
  let previewPinned = false;

  const names = { unverified: '等待人工审核', correct: '审核：正确', partially_correct: '审核：部分正确', incorrect: '审核：错误' };
  const statusClass = { unverified: 'is-unverified', correct: 'is-correct', partially_correct: 'is-partial', incorrect: 'is-incorrect' };
  const errors = {
    missing_assumption: '条件缺失',
    invalid_inference: '推理缺口',
    wrong_theorem: '定理使用不当',
    incomplete: '过程不完整',
    undefined_symbol: '符号未定义',
    circular_reasoning: '循环论证',
  };

  const PRACTICE_SYMBOLS = [
    ['行内 $', '$', '$', '插入行内公式 $…$'],
    ['块级 $$', '\n$$\n', '\n$$\n', '插入块级公式 $$…$$'],
    ['∀', '\\forall ', '', '任意'],
    ['∃', '\\exists ', '', '存在'],
    ['ε-δ', '\\varepsilon > 0, \\delta > 0', '', 'ε-δ 语言'],
    ['∈', '\\in ', '', '属于'],
    ['⊆', '\\subseteq ', '', '包含于'],
    ['⇒', '\\Rightarrow ', '', '推出'],
    ['⇔', '\\Leftrightarrow ', '', '当且仅当'],
    ['lim', '\\lim_{n \\to \\infty} ', '', '极限'],
    ['∑', '\\sum_{n=1}^{\\infty} ', '', '求和'],
    ['∫', '\\int_{a}^{b} ', '', '定积分'],
    ['frac', '\\frac{', '}{}', '分数'],
    ['|·|', '|', '|', '绝对值/范数'],
    ['□', ' \\blacksquare', '', '证毕'],
  ];

  async function request(path, method, body) {
    const response = await fetch(`${API}${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '请求失败');
    return data;
  }

  /* ------------------------------------------------------------------
     Math Symbol Bar & Live LaTeX Formula Preview on #practiceAnswer
     ------------------------------------------------------------------ */
  const practiceForm = $('practiceForm');
  const practiceAnswer = $('practiceAnswer');
  let practiceLivePreview = $('practiceLivePreview');
  let retestBanner = $('practiceRetestBanner');

  function hasMathSyntax(text) {
    return /\$[^$\n]+\$|\$\$[\s\S]+?\$\$|\\\([^)]+\\\)|\\\[[\s\S]+?\\\]/.test(text || '');
  }

  function renderPracticePreview() {
    if (!practiceLivePreview || !practiceAnswer) return;
    const raw = practiceAnswer.value.trim();
    const shouldShow = Boolean(raw) && (previewPinned || hasMathSyntax(raw));
    practiceLivePreview.hidden = !shouldShow;
    if (!shouldShow) return;
    const body = practiceLivePreview.querySelector('.practice-live-preview-body');
    if (!body) return;
    body.innerHTML = renderChatMarkdown(raw);
    typesetMath(body, { silent: true });
  }

  function schedulePracticePreview() {
    clearTimeout(previewTimer);
    previewTimer = window.setTimeout(renderPracticePreview, 180);
  }

  function insertPracticeSymbol(before, after = '') {
    if (!practiceAnswer || practiceAnswer.disabled) return;
    const start = practiceAnswer.selectionStart ?? practiceAnswer.value.length;
    const end = practiceAnswer.selectionEnd ?? start;
    const selected = practiceAnswer.value.slice(start, end);
    practiceAnswer.value = practiceAnswer.value.slice(0, start) + before + selected + after + practiceAnswer.value.slice(end);
    const cursor = start + before.length + selected.length;
    practiceAnswer.focus();
    practiceAnswer.setSelectionRange(cursor, cursor);
    practiceAnswer.dispatchEvent(new Event('input', { bubbles: true }));
    schedulePracticePreview();
  }

  if (practiceForm && practiceAnswer && !$('practiceMathBar')) {
    const bar = document.createElement('div');
    bar.id = 'practiceMathBar';
    bar.className = 'practice-math-bar';
    bar.innerHTML = `
      <div class="practice-symbol-strip tex2jax_ignore" role="toolbar" aria-label="作答数学符号快捷栏">
        ${PRACTICE_SYMBOLS.map(([label, , , tip], idx) => `<button type="button" data-practice-sym="${idx}" title="${escapeHtml(tip)}">${escapeHtml(label)}</button>`).join('')}
      </div>
      <button type="button" id="togglePracticePreview" class="practice-preview-btn" aria-pressed="false">公式预览</button>
    `;
    practiceForm.insertBefore(bar, practiceAnswer);

    practiceLivePreview = document.createElement('div');
    practiceLivePreview.id = 'practiceLivePreview';
    practiceLivePreview.className = 'practice-live-preview';
    practiceLivePreview.hidden = true;
    practiceLivePreview.innerHTML = '<div class="practice-live-preview-head"><span>实时公式预览</span><small>提交前核对推导与符号</small></div><div class="practice-live-preview-body"></div>';
    practiceAnswer.insertAdjacentElement('afterend', practiceLivePreview);

    bar.querySelectorAll('[data-practice-sym]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const [, before, after] = PRACTICE_SYMBOLS[Number(btn.dataset.practiceSym)];
        insertPracticeSymbol(before, after);
      });
    });

    const toggleBtn = $('togglePracticePreview');
    toggleBtn?.addEventListener('click', () => {
      previewPinned = !previewPinned;
      toggleBtn.setAttribute('aria-pressed', String(previewPinned));
      renderPracticePreview();
    });

    practiceAnswer.addEventListener('input', schedulePracticePreview);
    practiceForm.addEventListener('submit', () => {
      stopRetest();
      window.setTimeout(() => { if (practiceLivePreview) practiceLivePreview.hidden = true; }, 80);
    });
  }

  /* ------------------------------------------------------------------
     Retest Focus Mode Banner (timed independent retest)
     ------------------------------------------------------------------ */
  function stopRetest() {
    clearInterval(retestTimer);
    retestTimer = 0;
    if (retestBanner) retestBanner.hidden = true;
    if ($('practiceHistory')) $('practiceHistory').hidden = false;
  }

  function startRetest(title = '') {
    stopRetest();
    if (!retestBanner && practiceForm) {
      retestBanner = document.createElement('div');
      retestBanner.id = 'practiceRetestBanner';
      retestBanner.className = 'practice-retest-banner';
      practiceForm.parentElement.insertBefore(retestBanner, practiceForm);
    }
    if (!retestBanner) return;
    retestStartedAt = Date.now();
    retestBanner.hidden = false;
    retestBanner.innerHTML = `
      <div class="retest-banner-copy">
        <span class="retest-pill">独立重测专注模式</span>
        <strong>${escapeHtml(title || '当前题目')}</strong>
        <small>已隐藏历史作答与参考提示，先独立回忆条件与思路。</small>
      </div>
      <div class="retest-banner-tools">
        <output id="retestClock" aria-live="off">00:00</output>
        <button type="button" id="exitRetestMode">退出重测并查看历史</button>
      </div>
    `;
    $('exitRetestMode')?.addEventListener('click', stopRetest);
    retestTimer = window.setInterval(() => {
      const elapsed = Math.max(0, Math.floor((Date.now() - retestStartedAt) / 1000));
      const mm = String(Math.floor(elapsed / 60)).padStart(2, '0');
      const ss = String(elapsed % 60).padStart(2, '0');
      const clock = $('retestClock');
      if (clock) clock.textContent = `${mm}:${ss}`;
    }, 1000);
  }

  function clearRevision() {
    parentId = null;
    $('practiceRevision').hidden = true;
  }

  function revise(item) {
    parentId = item.id;
    $('practiceAnswer').value = item.answer;
    $('practiceIndependent').checked = false;
    $('practiceRevision').hidden = false;
    $('practiceRevision').innerHTML = `正在修订作答 #${item.id}；提交将保留原记录。 <button type="button" id="cancelRevision">取消修订</button>`;
    $('cancelRevision').onclick = clearRevision;
    $('practiceAnswer').focus();
    renderPracticePreview();
    $('practiceStatus').textContent = item.first_error_step
      ? `从第 ${item.first_error_step} 步开始修改：${item.feedback || '核对条件与推理依据'}`
      : `依据反馈修订：${item.feedback || '先核对条件，再补齐推导'}`;
  }

  function analysisMarkup(data) {
    if (!data) return '';
    const local = data.review_source === 'local_rule_fallback';
    const steps = data.steps || [];
    const first = steps.find((step) => step.status !== 'valid' && step.error_type !== 'none');
    return `
      <details class="attempt-analysis" open>
        <summary>
          <span>${local ? '结构检查' : '模型辅助检查'} · 不代替人工判断</span>
          ${first ? `<em class="analysis-first-tag">首处关注：第 ${Number(first.step)} 步 · ${escapeHtml(errors[first.error_type] || '待核对')}</em>` : '<em class="analysis-ok-tag">未发现明显结构缺口</em>'}
        </summary>
        <div class="analysis-body">
          <p class="analysis-summary">${escapeHtml(data.summary || '')}</p>
          <ol class="analysis-timeline">
            ${steps.map((step) => {
              const isIssue = step.status !== 'valid' && step.error_type !== 'none';
              return `
                <li class="analysis-step ${isIssue ? 'is-issue' : 'is-valid'}">
                  <div class="analysis-step-head">
                    <b>步骤 ${Number(step.step)}</b>
                    <span class="analysis-step-badge">${isIssue ? escapeHtml(errors[step.error_type] || '需核对') : '通过检查'}</span>
                  </div>
                  <p class="analysis-step-text">${escapeHtml(step.text)}</p>
                  ${step.reason ? `<small>${escapeHtml(step.reason)}</small>` : ''}
                </li>
              `;
            }).join('')}
          </ol>
          <div class="analysis-foot">
            <small>辅助检查不会自动更新正确性或掌握状态。</small>
            <button type="button" class="analysis-adopt-btn" data-adopt-analysis>采纳至审核草稿 ↘</button>
          </div>
        </div>
      </details>
    `;
  }

  function setProblem(problem) {
    currentProblem = problem || null;
    const locked = Boolean(currentProblem?.formal_status === 'locked' && currentProblem?.formal_statement);
    let modeBar = $('practiceLeanModeBar');
    let leanToolsWrap = $('practiceLeanToolsWrap');
    let dryResultEl = $('practiceLeanDryResult');
    if (practiceForm && !modeBar) {
      modeBar = document.createElement('div');
      modeBar.id = 'practiceLeanModeBar';
      modeBar.className = 'practice-lean-mode-bar';
      modeBar.innerHTML = `<div role="group" aria-label="作答证明形式">
        <button type="button" data-p-mode="natural_language" aria-pressed="true">自然语言证明</button>
        <button type="button" data-p-mode="lean" aria-pressed="false">直接 Lean 4 证明</button>
      </div><small>已锁定 Lean 4 签名：支持分步形式化 Review</small>`;
      practiceForm.insertBefore(modeBar, practiceForm.firstChild);

      leanToolsWrap = document.createElement('div');
      leanToolsWrap.id = 'practiceLeanToolsWrap';
      leanToolsWrap.className = 'practice-lean-tools';
      leanToolsWrap.hidden = true;
      leanToolsWrap.innerHTML = `
        <div id="practiceLeanToolbar" class="lean-toolbar tex2jax_ignore" role="toolbar" aria-label="作答 Lean 4 快捷符号与策略"></div>
        <div class="practice-lean-quick-actions">
          <button type="button" id="practiceLeanSkeletonBtn">生成骨架</button>
          <button type="button" id="practiceLeanDryRun">即时 Lean 预检（不记作答）</button>
        </div>
        <div id="practiceLeanInfoviewHost"></div>
        <div id="practiceMathlibSearchHost"></div>
      `;
      modeBar.insertAdjacentElement('afterend', leanToolsWrap);
      window.mountLeanToolbar?.($('practiceLeanToolbar'), practiceAnswer);
      window.LeanStudio?.mountLiveInfoview?.({
        host: $('practiceLeanInfoviewHost'),
        textarea: practiceAnswer,
        getSignature: () => currentProblem?.formal_statement || '',
        getImports: () => currentProblem?.formal_imports || '',
        getQuestion: () => currentProblem?.content || '',
        onHintUsed: (lvl) => {
          window.recordPracticeHintLevel?.(lvl);
          $('practiceStatus').textContent = `已使用 L${lvl} 苏格拉底提示（作答提示等级已记为 ≥ ${lvl}，不会虚标为无提示独立完成）。`;
        },
      });
      window.LeanStudio?.mountMathlibSearch?.({
        host: $('practiceMathlibSearchHost'),
        textarea: practiceAnswer,
        getImportsEl: () => $('practiceFormalImports'),
      });

      dryResultEl = document.createElement('div');
      dryResultEl.id = 'practiceLeanDryResult';
      dryResultEl.hidden = true;
      practiceForm.insertAdjacentElement('afterend', dryResultEl);

      $('practiceLeanSkeletonBtn')?.addEventListener('click', async () => {
        if (!currentProblem?.formal_statement) return;
        try {
          const data = await request('/ai/tools/lean-skeleton', 'POST', {
            formal_statement: currentProblem.formal_statement,
            imports: currentProblem.formal_imports || '',
          });
          if (practiceAnswer) {
            practiceAnswer.value = data.skeleton || '';
            practiceAnswer.focus();
          }
          $('practiceStatus').textContent = `已填入分步骨架：${(data.tips_zh || []).join(' ')}`;
        } catch (err) {
          $('practiceStatus').textContent = err.message;
        }
      });

      $('practiceLeanDryRun')?.addEventListener('click', async (ev) => {
        if (!currentProblem?.formal_statement) return;
        const proof = practiceAnswer?.value.trim();
        if (!proof) { $('practiceStatus').textContent = '请先输入 Lean 4 证明体。'; return; }
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = '预检中…';
        try {
          const data = await request('/ai/tools/lean-review', 'POST', {
            question: currentProblem.content,
            formal_statement: currentProblem.formal_statement,
            formal_theorem_name: currentProblem.formal_theorem_name,
            formal_imports: currentProblem.formal_imports || '',
            proof,
            mode: 'lean',
          });
          dryResultEl.hidden = false;
          dryResultEl.innerHTML = window.renderLeanReviewCard ? window.renderLeanReviewCard(data) : '';
          $('practiceStatus').textContent = data.summary_zh || '预检完成（未记录为正式作答）。';
        } catch (err) {
          $('practiceStatus').textContent = err.message;
        } finally {
          btn.disabled = false;
          btn.textContent = '即时 Lean 预检（不记作答）';
        }
      });

      modeBar.querySelectorAll('[data-p-mode]').forEach((btn) => {
        btn.addEventListener('click', () => {
          attemptInputMode = btn.dataset.pMode;
          modeBar.querySelectorAll('[data-p-mode]').forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
          if (leanToolsWrap) leanToolsWrap.hidden = !(locked && attemptInputMode === 'lean');
          if (dryResultEl && attemptInputMode !== 'lean') dryResultEl.hidden = true;
          if (practiceAnswer) {
            practiceAnswer.placeholder = attemptInputMode === 'lean'
              ? '直接填写 Lean 4 证明体（不含 theorem 头部，例如 intro h / have h1 : ... := by ...）'
              : '分步写下已知条件、关键依据与推导过程…';
          }
        });
      });
    }
    if (modeBar) modeBar.hidden = !locked;
    if (leanToolsWrap) leanToolsWrap.hidden = !(locked && attemptInputMode === 'lean');
    if (dryResultEl && !locked) dryResultEl.hidden = true;
  }

  function render(items) {
    const isLocked = Boolean(currentProblem?.formal_status === 'locked' && currentProblem?.formal_statement);
    $('practiceHistory').innerHTML = items.length
      ? items.map((item) => `
        <article class="practice-attempt ${statusClass[item.correctness] || 'is-unverified'}" data-attempt="${item.id}">
          <div class="attempt-heading">
            <span class="attempt-status-pill ${statusClass[item.correctness] || 'is-unverified'}">${names[item.correctness] || '等待审核'}</span>
            <small>#${item.id}${item.parent_attempt_id ? ` · 修订自 #${item.parent_attempt_id}` : ''}${item.independent === 'yes' ? ' · 独立完成' : ''} · ${escapeHtml((item.created_at || '').replace('T', ' ').slice(0, 16))}</small>
          </div>
          <div class="attempt-draft">${typeof renderChatMarkdown === 'function' ? renderChatMarkdown(item.answer) : escapeHtml(item.answer)}</div>
          ${item.first_error_step ? `<p class="attempt-error">首错定位：第 ${item.first_error_step} 步 · ${escapeHtml(errors[item.error_type] || '推理需修改')}</p>` : ''}
          <p class="attempt-feedback">${escapeHtml(item.feedback || '尚无人工审核反馈。可先点击“辅助检查”定位步骤，再由审核者人工确认。')}</p>
          ${item.lean_review ? (window.LeanStudio?.computeLeanStepDiff?.(item, items) || '') : ''}
          ${item.lean_review && window.renderLeanReviewCard ? window.renderLeanReviewCard(item.lean_review, '', { attemptId: item.id }) : ''}
          ${analysisMarkup(item.analysis)}
          <div class="attempt-actions">
            ${isLocked ? '<button type="button" class="tb-primary-btn" data-attempt-lean>Lean 分步形式化 Review</button>' : ''}
            <button type="button" data-attempt-analyze>辅助检查</button>
            <button type="button" data-attempt-revise>修订重交</button>
            ${item.correctness !== 'unverified' ? '<button type="button" data-attempt-next>下一步练习 →</button>' : ''}
          </div>
          <details class="attempt-review">
            <summary>审核工作区 · 人工确认</summary>
            <p class="muted">仅由能判断解答正确性的审核者填写；尚不确定时保持“未判断”。</p>
            <div class="attempt-review-grid">
              <label>正确性<select data-review-correctness aria-label="审核正确性"><option value="unverified">未判断</option><option value="correct">正确</option><option value="partially_correct">部分正确</option><option value="incorrect">错误</option></select></label>
              <label>首错步骤<input data-review-step type="number" min="1" aria-label="首错步骤" placeholder="如 2"></label>
              <label>错误类型<select data-review-error aria-label="错误类型"><option value="">未标记</option>${Object.entries(errors).map(([value, label]) => `<option value="${value}">${label}</option>`).join('')}</select></label>
            </div>
            <label>反馈与下一步<textarea data-review-feedback aria-label="审核反馈" rows="2" placeholder="指出需要修改的步骤及具体训练动作"></textarea></label>
            <div class="attempt-review-foot">
              <label class="practice-indep-toggle"><input data-review-independent type="checkbox" ${item.independent === 'yes' ? 'checked' : ''} ${item.hint_level ? 'disabled' : ''}> 无提示独立完成</label>
              <button type="button" data-review-submit>保存人工审核</button>
            </div>
          </details>
        </article>
      `).join('')
      : '<div class="library-empty">提交一次作答，开始分步反馈、修订与间隔复习闭环。</div>';

    items.forEach((item) => {
      const card = document.querySelector(`[data-attempt="${item.id}"]`);
      if (!card) return;
      card.querySelector('[data-review-correctness]').value = item.correctness;
      card.querySelector('[data-review-step]').value = item.first_error_step || '';
      card.querySelector('[data-review-error]').value = item.error_type || '';
      card.querySelector('[data-review-feedback]').value = item.feedback || '';
      card.querySelector('[data-attempt-revise]').onclick = () => revise(item);

      const adoptBtn = card.querySelector('[data-adopt-analysis]');
      if (adoptBtn && item.analysis) {
        adoptBtn.onclick = () => {
          const reviewDetails = card.querySelector('.attempt-review');
          if (reviewDetails) reviewDetails.open = true;
          const first = (item.analysis.steps || []).find((s) => s.status !== 'valid' && s.error_type !== 'none');
          if (first) {
            card.querySelector('[data-review-step]').value = String(first.step);
            if (first.error_type && errors[first.error_type]) {
              card.querySelector('[data-review-error]').value = first.error_type;
            }
            const draftFeedback = first.reason ? `第 ${first.step} 步：${first.reason}` : (item.analysis.summary || '');
            if (draftFeedback && !card.querySelector('[data-review-feedback]').value.trim()) {
              card.querySelector('[data-review-feedback]').value = draftFeedback;
            }
          } else if (item.analysis.summary && !card.querySelector('[data-review-feedback]').value.trim()) {
            card.querySelector('[data-review-feedback]').value = item.analysis.summary;
          }
          card.querySelector('[data-review-correctness]').focus();
          $('practiceStatus').textContent = '已将辅助检查草稿填入审核表单，请人工确认正确性后点击“保存人工审核”。';
        };
      }

      card.querySelector('[data-adopt-lean-review]')?.addEventListener('click', () => {
        const lr = item.lean_review;
        if (!lr) return;
        const reviewDetails = card.querySelector('.attempt-review');
        if (reviewDetails) reviewDetails.open = true;
        if (lr.first_failed_step) {
          card.querySelector('[data-review-step]').value = String(lr.first_failed_step);
        }
        const firstDiag = (lr.diagnoses_zh || [])[0];
        if (firstDiag?.category === 'arithmetic_counterexample') {
          card.querySelector('[data-review-error]').value = 'missing_assumption';
        } else if (firstDiag?.category === 'unsolved_goal') {
          card.querySelector('[data-review-error]').value = 'incomplete';
        }
        const fb = firstDiag?.summary_zh || lr.summary_zh || '';
        if (fb && !card.querySelector('[data-review-feedback]').value.trim()) {
          card.querySelector('[data-review-feedback]').value = `[Lean 诊断] ${fb}`;
        }
        card.querySelector('[data-review-correctness]').focus();
        $('practiceStatus').textContent = '已将 Lean 首错定位填入审核草稿，请人工核对后保存。';
      });

      card.querySelector('[data-adopt-lean-verified]')?.addEventListener('click', () => {
        const reviewDetails = card.querySelector('.attempt-review');
        if (reviewDetails) reviewDetails.open = true;
        card.querySelector('[data-review-correctness]').value = 'correct';
        if (!card.querySelector('[data-review-feedback]').value.trim()) {
          card.querySelector('[data-review-feedback]').value = '已人工核对 Lean 4 形式化转译与原自然语言证明忠实一致，且通过标准公理审计。';
        }
        card.querySelector('[data-review-submit]').focus();
        $('practiceStatus').textContent = '已预填“审核：正确”，请确认后点击“保存人工审核”。';
      });

      card.querySelector('[data-attempt-lean]')?.addEventListener('click', async (event) => {
        const btn = event.currentTarget;
        btn.disabled = true;
        btn.textContent = 'Lean 校验中…';
        try {
          const result = await request(`/problems/attempts/${item.id}/lean-review`, 'POST', {
            mode: attemptInputMode === 'lean' ? 'lean' : 'auto',
            auto_confirm_direct_lean: attemptInputMode === 'lean',
          });
          await loadPracticeProblem();
          window.MathReview?.load();
          $('practiceStatus').textContent = result.lean_review?.summary_zh || 'Lean 分步形式化 Review 已保存。';
        } catch (error) {
          $('practiceStatus').textContent = error.message;
          btn.disabled = false;
          btn.textContent = 'Lean 分步形式化 Review';
        }
      });

      card.querySelector('[data-attempt-analyze]').onclick = async (event) => {
        event.target.disabled = true;
        event.target.textContent = '检查中…';
        try {
          await request(`/problems/attempts/${item.id}/analyze`, 'POST');
          await loadPracticeProblem();
          $('practiceStatus').textContent = '辅助检查已保存；可点击“采纳至审核草稿”预填，正确性仍由人工确认。';
        } catch (error) {
          $('practiceStatus').textContent = error.message;
          event.target.disabled = false;
          event.target.textContent = '辅助检查';
        }
      };

      card.querySelector('[data-review-submit]').onclick = async (event) => {
        event.target.disabled = true;
        const step = card.querySelector('[data-review-step]').value;
        try {
          const data = await request(`/problems/attempts/${item.id}/review`, 'PUT', {
            correctness: card.querySelector('[data-review-correctness]').value,
            first_error_step: step ? Number(step) : null,
            error_type: card.querySelector('[data-review-error]').value || null,
            feedback: card.querySelector('[data-review-feedback]').value.trim() || null,
            independent: card.querySelector('[data-review-independent]').checked && !item.hint_level,
          });
          await loadPracticeProblem();
          window.MathReview?.load();
          const remediation = data.learning_update?.remediation || [];
          $('practiceStatus').textContent = `人工审核已保存。${remediation.length ? `建议补学：${remediation.map((x) => x.name).join('、')}` : data.correctness === 'correct' ? '可继续练习，并安排延迟重测。' : '请根据反馈修订重交。'}`;
        } catch (error) {
          $('practiceStatus').textContent = error.message;
          event.target.disabled = false;
        }
      };

      const next = card.querySelector('[data-attempt-next]');
      if (next) {
        next.onclick = async () => {
          try {
            const data = await request(`/problems/next?problem_id=${item.problem_id}`, 'GET');
            if (!data.item) throw new Error(data.reason);
            clearRevision();
            stopRetest();
            $('practiceAnswer').value = '';
            $('practiceProblem').value = String(data.item.id);
            await loadPracticeProblem();
            $('practiceStatus').textContent = data.reason;
          } catch (error) {
            $('practiceStatus').textContent = error.message;
          }
        };
      }
    });
    typesetMath($('practiceHistory'));
  }

  $('practiceProblem').addEventListener('change', () => {
    clearRevision();
    stopRetest();
    $('practiceAnswer').value = '';
    if (practiceLivePreview) practiceLivePreview.hidden = true;
  });

  window.MathPractice = {
    render,
    setProblem,
    clearRevision,
    startRetest,
    stopRetest,
    get parentId() { return parentId; },
  };
})();
