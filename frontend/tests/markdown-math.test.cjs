const test = require('node:test');
const assert = require('node:assert/strict');
const MathMarkdown = require('../markdown-math.js');

test('renders Markdown tables while preserving inline LaTeX pipes like |g| < |f|', () => {
  const input = [
    '| 步骤 | 用到的条件 | 依据 |',
    '| :--- | :---: | ---: |',
    '| \\(\\varphi_t\\) 无零点 | \\(|g| < |f|\\) 严格成立 | 三角不等式 |',
    '| \\(N(0) = N(1)\\) | 连续且取整数值 | 整数集离散性 |',
  ].join('\n');
  const html = MathMarkdown.render(input);
  assert.match(html, /<table class="md-table">/);
  assert.match(html, /<th style="text-align:left">步骤<\/th>/);
  assert.match(html, /<th style="text-align:center">用到的条件<\/th>/);
  assert.match(html, /<th style="text-align:right">依据<\/th>/);
  assert.ok(html.includes('\\(|g| &lt; |f|\\) 严格成立'));
  assert.ok(html.includes('三角不等式'));
  assert.doesNotMatch(html, /\|---/);
});

test('renders blockquotes, horizontal rules, copyable code blocks, and escapes HTML', () => {
  const input = [
    '> 已知 \\(f\\) 连续且 \\(K\\) 紧。',
    '',
    '---',
    '',
    '```python',
    'x = 1 < 2',
    '```',
    '',
    '<script>alert(1)</script>',
  ].join('\n');
  const html = MathMarkdown.render(input);
  assert.match(html, /<blockquote class="md-quote">/);
  assert.match(html, /<hr class="md-hr" \/>/);
  assert.match(html, /class="md-code-copy"/);
  assert.ok(html.includes('x = 1 &lt; 2'));
  assert.doesNotMatch(html, /<script>/);
  assert.ok(html.includes('&lt;script&gt;'));
});
