import { chromium } from 'playwright';

const base = process.env.WEB_URL || 'http://127.0.0.1:5500';
const api = process.env.API_URL || 'http://127.0.0.1:8000';
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage();
try {
  await page.addInitScript(value => { window.MATH_AGENT_API = value; }, api);
  const cdnHits = [];
  page.on('request', req => {
    const url = req.url();
    if (url.includes('cdn.jsdelivr.net')) cdnHits.push(url);
  });
  await page.goto(`${base}/formula-test.html`, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => document.querySelector('#status')?.textContent.includes('渲染完成'));
  const formulaCount = await page.locator('mjx-container').count();
  if (formulaCount < 5) throw new Error(`expected at least 5 rendered formulas, got ${formulaCount}`);
  await page.goto(`${base}/index.html`, { waitUntil: 'networkidle' });
  if (cdnHits.length) throw new Error(`expected offline MathJax with zero CDN requests, got: ${cdnHits.join(', ')}`);
  const startupOpsHits = [];
  page.on('request', req => {
    const url = req.url();
    if (url.includes('/ai/ops-dashboard') || url.includes('/ai/retry-alerts')) startupOpsHits.push(url);
  });
  if (!(await page.getByRole('heading', { name: '推理结果' }).isVisible())) throw new Error('main response panel missing');
  await page.waitForSelector('#conversationList');
  if (!(await page.getByRole('button', { name: '新建对话' }).isVisible())) throw new Error('conversation workspace missing');
  await page.getByRole('button', { name: '新建对话' }).click();
  await page.waitForFunction(() => Boolean(localStorage.getItem('math-agent-conversation-id')));
  if (await page.locator('#conversationList .conversation-item').filter({ hasText: '0 条消息' }).count()) {
    throw new Error('empty conversations should not appear in history');
  }
  // Verify Liquid Glass modal replaces native prompt on conversation rename
  await page.locator('#renameConversation').click();
  await page.waitForSelector('#mathGlassModal[open]');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('#mathGlassModal')?.open);
  // Verify SymPy controlled symbolic agent workflow & presets
  await page.locator('details.composer-tools summary').click();
  await page.locator('[data-sympy-preset*="矩阵"]').click();
  await page.locator('#runAgentButton').click();
  await page.waitForFunction(() => document.querySelector('#answer')?.textContent.includes('SymPy 符号计算与验算'), null, { timeout: 15000 });
  if (!(await page.locator('#answer').textContent()).includes('已得出受控工具证据')) {
    throw new Error('SymPy agent step card did not complete with evidence');
  }
  // Verify backend OCR cleaner & SymPy ODE endpoints
  const apiChecks = await page.evaluate(async () => {
    const sym = await fetch(`${window.MATH_AGENT_API}/ai/tools/symbolic`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ operation: 'solve_ode', equation: "y'' + y = 0" }),
    }).then(r => r.json());
    const ocr = await fetch(`${window.MATH_AGENT_API}/textbooks/clean-preview`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: '定 理 1：x <= 0 => x != 1', mode: 'unicode' }),
    }).then(r => r.json());
    const mv = await fetch(`${window.MATH_AGENT_API}/ai/tools/symbolic`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ operation: 'multivariate_analysis', expression: 'x^2 + y^2', variables: ['x', 'y'] }),
    }).then(r => r.json());
    const leanTmpls = await fetch(`${window.MATH_AGENT_API}/ai/tools/lean-templates`).then(r => r.json());
    const mathlibSearch = await fetch(`${window.MATH_AGENT_API}/ai/tools/mathlib-search?q=${encodeURIComponent('紧集')}&limit=5`).then(r => r.json());
    const leanHint1 = await fetch(`${window.MATH_AGENT_API}/ai/tools/lean-hint`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ formal_statement: 'theorem h_demo (P Q : Prop) : (P → Q) → (¬ Q → ¬ P) := by', proof: '', level: 1 }),
    }).then(r => r.json());
    const todayDash = await fetch(`${window.MATH_AGENT_API}/learning/today-dashboard`).then(r => r.json());
    const leanSkel = await fetch(`${window.MATH_AGENT_API}/ai/tools/lean-skeleton`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ formal_statement: 'theorem s_demo (P Q : Prop) : (P → Q) ↔ (¬ Q → ¬ P) := by' }),
    }).then(r => r.json());
    const counterex = await fetch(`${window.MATH_AGENT_API}/ai/tools/counterexample-catalog`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: '鞍点' }),
    }).then(r => r.json());
    const storage = await fetch(`${window.MATH_AGENT_API}/maintenance/storage-stats`).then(r => r.json());
    return { sym, ocr, mv, leanTmpls, mathlibSearch, leanHint1, todayDash, leanSkel, counterex, storage };
  });
  if (!apiChecks.sym?.verified_by_substitution) throw new Error('SymPy ODE checkodesol verification failed');
  if (apiChecks.ocr?.cleaned !== '定理 1：x ≤ 0 ⇒ x ≠ 1') throw new Error(`unexpected OCR cleanup: ${apiChecks.ocr?.cleaned}`);
  if (apiChecks.mv?.definiteness !== 'positive_definite') throw new Error(`unexpected multivariate definiteness: ${apiChecks.mv?.definiteness}`);
  if ((apiChecks.leanTmpls?.total || 0) < 38) throw new Error(`expected at least 38 locked Lean templates (14 Init + 24 Mathlib), got ${apiChecks.leanTmpls?.total}`);
  if (!(apiChecks.mathlibSearch?.recommended_imports || []).includes('Mathlib.Topology.Compactness.Compact')) throw new Error('mathlib-search did not return compact module');
  if ((apiChecks.leanHint1?.suggested_tactics || []).length !== 0 || !apiChecks.leanHint1?.direction_zh) throw new Error('L1 Socratic hint violated zero-spoiler contract');
  if (!apiChecks.todayDash?.summary_counts) throw new Error('today-dashboard endpoint missing summary_counts');
  if (!(apiChecks.leanSkel?.skeleton || '').includes('intro')) throw new Error('expected Lean skeleton to include intro');
  if (!(apiChecks.counterex?.items || []).some(i => i.id === 'saddle_point_gradient_zero')) throw new Error('counterexample catalog missing saddle point');
  if (!apiChecks.storage?.tables || typeof apiChecks.storage?.journal_mode !== 'string') throw new Error('storage-stats endpoint malformed');
  if (startupOpsHits.length) throw new Error(`unexpected management polling on #ask: ${startupOpsHits.join(', ')}`);
  const graphConcept = await page.evaluate(async () => {
    const name = '紧致性冒烟测试';
    const field = '拓扑学';
    const search = await fetch(`${window.MATH_AGENT_API}/concepts/search?q=${encodeURIComponent(name)}&limit=100`);
    if (!search.ok) throw new Error('unable to search smoke-test concept');
    const matches = (await search.json()).items || [];
    const existing = matches.find(item => item.name === name && item.field === field);
    if (existing) return existing;
    const response = await fetch(`${window.MATH_AGENT_API}/concepts/?name=${encodeURIComponent(name)}&description=${encodeURIComponent('用于验证图谱交互。')}&field=${encodeURIComponent(field)}`, { method: 'POST' });
    if (!response.ok) throw new Error('unable to create smoke-test concept');
    return response.json();
  });
  await page.getByRole('link', { name: '图谱', exact: true }).click();
  await page.locator('#conceptSearch').fill('紧致性冒烟测试');
  await page.locator('#conceptSearchButton').click();
  await page.waitForFunction(() => document.querySelector('#conceptSearchResults')?.classList.contains('is-visible'));
  if (!(await page.locator('#conceptSearchResults [data-concept-id]').count())) throw new Error('persisted concept search returned no result');
  await page.locator('#conceptSearchResults [data-concept-id]').first().click();
  await page.waitForFunction(() => document.querySelector('#graphStatus')?.textContent.includes('已加载'));
  if (!(await page.locator('#conceptSearchReset').isVisible())) throw new Error('graph reset-to-full-atlas button did not appear after concept search');
  await page.evaluate(concept => renderGraph({
    nodes: [{ id: concept.id, name: concept.name, type: concept.type, field: concept.field, description: concept.description }],
    edges: [],
  }), graphConcept);
  // Verify atlas tone follows the sidebar theme toggle and DAG layout toggle works on leaf view
  const initialTone = await page.locator('#graphCanvas').getAttribute('data-atlas-tone');
  await page.locator('#themeToggle').click();
  await page.waitForFunction((prev) => document.querySelector('#graphCanvas')?.getAttribute('data-atlas-tone') !== prev, initialTone);
  await page.locator('#graphCanvas [data-atlas-layout="dag"]').click();
  await page.waitForFunction(() => document.querySelector('#graphCanvas [data-atlas-layout="dag"]')?.getAttribute('aria-pressed') === 'true');
  await page.locator('#graphCanvas [data-atlas-layout="cosmos"]').click();
  await page.locator('#themeToggle').click();
  await page.waitForFunction((prev) => document.querySelector('#graphCanvas')?.getAttribute('data-atlas-tone') === prev, initialTone);
  await page.locator('#graphCanvas [data-graph-node-id]').first().click();
  await page.waitForFunction(() => {
    const text = document.querySelector('#graphConceptCard')?.textContent || '';
    return text.includes('紧致性冒烟测试') && text.includes('掌握状态仅由审核后作答更新');
  });
  if (await page.locator('#graphConceptCard.hidden').count()) throw new Error('graph concept card did not open');
  if (await page.locator('[data-learning-concept]').count()) throw new Error('learning path still exposes manual mastery controls');
  await page.locator('#graphConceptCard [data-gc-tab="path"]').click();
  await page.waitForFunction(() => document.querySelector('#graphConceptCard .path-study-step') !== null);
  if (!(await page.locator('#graphConceptCard').textContent()).includes('建议优先')) throw new Error('learning path recommendation missing from path tab');
  await page.getByRole('link', { name: '实验', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#labStatus')?.textContent.includes('已更新'), null, { timeout: 20000 });
  if (!(await page.locator('#labResult').textContent()).includes('双侧导数 = 2')) throw new Error('symbolic derivative missing');
  if (await page.locator('#labFunction option').count() !== 31) throw new Error('common function catalog incomplete');
  if (!(await page.locator('#labScenarios .lab-scenario-chip').count())) throw new Error('curated math lab scenarios missing');
  if (!(await page.locator('#labAnimBar [data-lab-play]').isVisible())) throw new Error('derivative animation bar missing');
  if (!(await page.locator('#labSaveNote').isVisible())) throw new Error('save experiment to note button missing');
  await page.getByRole('button', { name: '高等代数', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#labMatrixResults')?.textContent.includes('Cayley'), null, { timeout: 20000 });
  if (!(await page.locator('#labMorphRange').isVisible())) throw new Error('matrix I->A morph slider missing for 2x2 matrix');
  if (!(await page.locator('#labMatrixResults').textContent()).includes('实数域可对角化：是')) throw new Error('symmetric matrix results missing');
  if (await page.locator('#labMatrixResults details[open] tbody tr').count() !== 3) throw new Error('principal minors incomplete');
  await page.locator('#labMatrixPreset').selectOption('rotation');
  await page.waitForFunction(() => document.querySelector('#labMatrixResults')?.textContent.includes('实数域可对角化：否'), null, { timeout: 20000 });
  if (!(await page.locator('#labResult').textContent()).includes('没有实特征方向')) throw new Error('complex eigenvalue example incorrectly plots real eigenvectors');
  await page.locator('#labMatrixPreset').selectOption('four');
  await page.waitForFunction(() => document.querySelector('#labMatrixResults details[open] tbody')?.children.length === 15, null, { timeout: 20000 });
  await page.getByRole('button', { name: '数学分析', exact: true }).click();
  await page.getByRole('button', { name: '积分', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#labResult')?.textContent.includes('定积分 = 0.3333333'), null, { timeout: 20000 });
  await page.locator('#labFunction').selectOption('reciprocal');
  await page.locator('#labExpression').fill('1/(x-1.5)');
  await page.locator('#labCompute').click();
  await page.waitForFunction(() => document.querySelector('#labResult')?.textContent.includes('跨越'), null, { timeout: 20000 });
  if (await page.locator('#labPlot > g rect').count()) throw new Error('invalid integral retained stale Riemann rectangles');
  // Verify upgraded Study Notes split-pane & live preview editor
  await page.getByRole('link', { name: '笔记', exact: true }).click();
  await page.waitForSelector('#noteReader');
  await page.locator('#newNote').click();
  await page.waitForSelector('#noteDialog[open]');
  if (!(await page.locator('#noteLivePreview').isVisible())) throw new Error('note live preview pane missing');
  await page.locator('#closeNote').click();
  // Verify Practice math symbol bar & preview toggle
  await page.getByRole('link', { name: '练习', exact: true }).click();
  await page.waitForSelector('#practiceMathBar');
  if (!(await page.locator('#togglePracticePreview').isVisible())) throw new Error('practice live formula preview button missing');
  // Verify Proof workbench Lean Studio v2 controls and Course Reader crop button exist
  if (!(await page.locator('#proofLeanConfig').count())) throw new Error('proof Lean config panel missing');
  if (!(await page.locator('#proofLeanDraftSigBtn').count())) throw new Error('proof Lean draft signature button missing');
  if (!(await page.locator('#proofLeanDryRunBtn').count())) throw new Error('proof Lean dry-run button missing');
  if (!(await page.locator('#proofLeanToolbar').count())) throw new Error('proof Lean toolbar missing');
  if ((await page.locator('#proofFormalImports').evaluate(el => el.tagName)) !== 'TEXTAREA') throw new Error('#proofFormalImports must be a TEXTAREA for multiline imports');
  for (const sel of ['#todayDashboard', '#leanAnalyticsWorkspace', '#proofLeanInfoviewHost', '#proofMathlibSearchHost', '#importLeanTemplateBtn', '#batchFormalizeBtn', '#crOcrToLeanBtn', '#crSelectionToLeanBtn']) {
    if (!(await page.locator(sel).count())) throw new Error(`missing UI control: ${sel}`);
  }
  if (!(await page.locator('#crCropToggle').count())) throw new Error('course reader PDF crop toggle missing');
  // Verify standalone Today's Study Dashboard sidebar tab does not leak into other views
  await page.getByRole('link', { name: '今日', exact: true }).click();
  await page.waitForFunction(() => !document.querySelector('#todayDashboard')?.classList.contains('workspace-hidden'));
  if (!(await page.locator('#ask').evaluate(el => el.classList.contains('workspace-hidden')))) throw new Error('ask view must stay hidden while viewing standalone Today dashboard');
  await page.getByRole('link', { name: '学习', exact: true }).click();
  if (!(await page.locator('#todayDashboard').evaluate(el => el.classList.contains('workspace-hidden')))) throw new Error('Today dashboard must stay hidden on Study tab');
  // Verify full-app Cmd+K Spotlight includes Math Lab scenarios
  await page.locator('#openCommandPalette').click();
  await page.waitForSelector('#commandPalette[open]');
  await page.locator('#cmdInput').fill('Jordan');
  await page.waitForFunction(() => document.querySelector('#cmdResults')?.textContent.includes('Jordan 块不可对角化'));
  await page.keyboard.press('Escape');
  console.log(`Browser smoke passed: ${formulaCount} MathJax formulas rendered.`);
} finally {
  await browser.close();
}
