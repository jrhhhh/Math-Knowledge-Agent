/* Shared safe Markdown + LaTeX + Table + Blockquote + Copyable Code renderer. */
(function (root) {
  function escapeHtml(s = '') {
    return String(s).replace(/[&<>"']/g, c => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[c]));
  }

  function normalizeMathText(text) {
    return String(text || '').replace(
      /```(?:latex|tex|math)\s*\n?([\s\S]*?)```/gi,
      (_, formula) => `\\[${formula.trim()}\\]`,
    );
  }

  function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
    if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1);
    const cells = [];
    let current = '';
    for (let i = 0; i < trimmed.length; i += 1) {
      if (trimmed[i] === '\\' && trimmed[i + 1] === '|') {
        current += '|';
        i += 1;
        continue;
      }
      if (trimmed[i] === '|') {
        cells.push(current.trim());
        current = '';
        continue;
      }
      current += trimmed[i];
    }
    cells.push(current.trim());
    return cells;
  }

  function isTableRule(line) {
    if (!line || !line.includes('-')) return false;
    const cols = splitTableRow(line);
    return cols.length >= 2 && cols.every(col => /^:?-{2,}:?$/.test(col.replace(/\s+/g, '')));
  }

  function parseTableAligns(line) {
    return splitTableRow(line).map(col => {
      const clean = col.replace(/\s+/g, '');
      if (clean.startsWith(':') && clean.endsWith(':')) return 'center';
      if (clean.endsWith(':')) return 'right';
      return 'left';
    });
  }

  function renderInline(text) {
    return text
      .replace(/\*\*([^\n*][\s\S]*?)\*\*/g, '<strong>$1</strong>')
      .replace(/~~([^\n~][\s\S]*?)~~/g, '<del>$1</del>')
      .replace(/(?<!\*)\*([^\n*]+)\*(?!\*)/g, '<em>$1</em>');
  }

  function render(text) {
    const protectedParts = [];
    const protect = (html) => {
      const marker = `\uE000${protectedParts.length}\uE001`;
      protectedParts.push(html);
      return marker;
    };

    let source = normalizeMathText(text || '');

    // 1. Fenced code blocks (non-math) with language label and copy button
    source = source.replace(/```([^\n`]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
      const cleanLang = String(lang || '').trim();
      const body = code.replace(/\n$/, '');
      const header = `<div class="md-code-head"><span>${escapeHtml(cleanLang || 'code')}</span><button type="button" class="md-code-copy">复制</button></div>`;
      return protect(`<div class="md-code-block">${header}<pre><code>${escapeHtml(body)}</code></pre></div>`);
    });

    // 2. Protect LaTeX display & inline math BEFORE table/inline parsing so |g|<|f| stays intact
    source = source.replace(
      /(\\\[[\s\S]*?\\\]|\$\$[\s\S]*?\$\$|\\\([\s\S]*?\\\)|\$(?!\$)[^\n$]+\$)/g,
      (math) => protect(escapeHtml(math)),
    );

    // 3. Inline backtick code (auto-promote single math-like expressions to LaTeX)
    source = source.replace(/`([^`\n]+)`/g, (_, code) => {
      const value = code.trim();
      const looksMathematical =
        /[\\_^{}=<>≤≥∈∉∪∩±≈≠×÷√∞∑∫∂]/.test(value) ||
        /^[A-Za-z]$/.test(value) ||
        /^[0-9]+(?:\s*[-+*/=<>≤≥]\s*[A-Za-z0-9(){}_^.]+)+$/.test(value);
      return protect(looksMathematical ? `\\(${escapeHtml(value)}\\)` : `<code>${escapeHtml(code)}</code>`);
    });

    const lines = escapeHtml(source).split('\n');
    const blocks = [];
    let paragraph = [];
    let listType = '';
    let quoteLines = [];

    const flushParagraph = () => {
      if (paragraph.length) {
        blocks.push(`<p>${paragraph.map(renderInline).join('<br>')}</p>`);
        paragraph = [];
      }
    };
    const closeList = () => {
      if (listType) {
        blocks.push(`</${listType}>`);
        listType = '';
      }
    };
    const flushQuote = () => {
      if (quoteLines.length) {
        blocks.push(`<blockquote class="md-quote">${quoteLines.map(renderInline).join('<br>')}</blockquote>`);
        quoteLines = [];
      }
    };

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];

      // Blank line
      if (!line.trim()) {
        flushParagraph();
        closeList();
        flushQuote();
        continue;
      }

      // Horizontal rule
      if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) {
        flushParagraph();
        closeList();
        flushQuote();
        blocks.push('<hr class="md-hr" />');
        continue;
      }

      // GitHub-flavored Markdown table
      if (line.includes('|') && isTableRule(lines[i + 1] || '')) {
        flushParagraph();
        closeList();
        flushQuote();
        const headers = splitTableRow(line);
        const aligns = parseTableAligns(lines[i + 1]);
        const rows = [];
        i += 1;
        while (i + 1 < lines.length) {
          const next = lines[i + 1];
          if (!next.trim() || !next.includes('|')) break;
          const cols = splitTableRow(next);
          if (cols.length === 1 && !next.trim().startsWith('|')) break;
          while (cols.length < headers.length) cols.push('');
          rows.push(cols.slice(0, headers.length));
          i += 1;
        }
        const thead = `<thead><tr>${headers.map((h, idx) => `<th style="text-align:${aligns[idx] || 'left'}">${renderInline(h)}</th>`).join('')}</tr></thead>`;
        const tbody = `<tbody>${rows.map(r => `<tr>${r.map((c, idx) => `<td style="text-align:${aligns[idx] || 'left'}">${renderInline(c)}</td>`).join('')}</tr>`).join('')}</tbody>`;
        blocks.push(`<div class="md-table-wrap cr-table"><table class="md-table">${thead}${tbody}</table></div>`);
        continue;
      }

      // Blockquote (escaped '>' becomes '&gt;')
      const quoteMatch = line.match(/^\s*&gt;\s?(.*)$/);
      if (quoteMatch) {
        flushParagraph();
        closeList();
        quoteLines.push(quoteMatch[1]);
        continue;
      }
      flushQuote();

      // Heading
      const heading = line.match(/^\s{0,3}(#{1,6})\s+(.+)$/);
      if (heading) {
        flushParagraph();
        closeList();
        const tag = heading[1].length <= 2 ? 'h4' : 'h5';
        blocks.push(`<${tag}>${renderInline(heading[2])}</${tag}>`);
        continue;
      }

      // List item
      const listItem = line.match(/^\s*(?:[-*+]|\d+[.)])\s+(.+)$/);
      if (listItem) {
        flushParagraph();
        const nextListType = /^\s*\d+[.)]/.test(line) ? 'ol' : 'ul';
        if (listType !== nextListType) {
          closeList();
          blocks.push(`<${nextListType}>`);
          listType = nextListType;
        }
        blocks.push(`<li>${renderInline(listItem[1])}</li>`);
        continue;
      }

      closeList();
      paragraph.push(line);
    }

    flushParagraph();
    closeList();
    flushQuote();

    return blocks.join('').replace(/\uE000(\d+)\uE001/g, (_, idx) => protectedParts[Number(idx)] || '');
  }

  // Delegated one-click copy for rendered code blocks in browser
  if (typeof document !== 'undefined') {
    document.addEventListener('click', async (event) => {
      const btn = event.target?.closest?.('.md-code-copy');
      if (!btn) return;
      const code = btn.closest('.md-code-block')?.querySelector('code')?.textContent || '';
      try {
        await navigator.clipboard.writeText(code);
        btn.textContent = '已复制';
        setTimeout(() => { btn.textContent = '复制'; }, 1400);
      } catch (_) {}
    });
  }

  const api = { escapeHtml, normalizeMathText, render };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.MathMarkdown = api;
})(typeof window === 'object' ? window : globalThis);
