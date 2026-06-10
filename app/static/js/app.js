// ── API 基础配置 ──
const API = {
  async request(method, path, body = null, isFormData = false) {
    const opts = { method, credentials: 'include' };
    if (body) {
      if (isFormData) {
        opts.body = body;  // FormData — let browser set Content-Type with boundary
      } else {
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify(body);
      }
    }
    const resp = await fetch(path, opts);
    if (resp.status === 401) {
      localStorage.removeItem('user');
      window.location.href = '/static/login.html';
      return;
    }
    if (resp.headers.get('content-type')?.includes('text/event-stream')) return resp;
    const data = await resp.json();
    if (!resp.ok) {
      const detail = data.detail || `HTTP ${resp.status}`;
      const msg = typeof detail === 'string' ? detail
        : Array.isArray(detail) ? detail.map(e => e.msg).join('; ')
        : '请求失败';
      throw new Error(msg);
    }
    return data;
  },
  login(username, password) {
    return this.request('POST', '/api/auth/login', { username, password });
  },
  register(username, password) {
    return this.request('POST', '/api/auth/register', { username, password });
  },
  logout() {
    return fetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
  },
  search(query, top_k = 10, doc_id = null) {
    return this.request('POST', '/api/search', { query, top_k, doc_id });
  },
  async searchAnswerStream(query, topK, onChunk, onDone, onError, signal) {
    try {
      const resp = await fetch(`/api/search/answer?query=${encodeURIComponent(query)}&top_k=${topK}`, {
        credentials: 'include',
        signal,
      });
      if (!resp.ok) { onError?.(); return; }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split('\n\n');
        buffer = parts.pop() || '';
        for (const part of parts) {
          if (part.startsWith('data: ')) {
            try {
              const data = JSON.parse(part.slice(6));
              if (data.chunk) onChunk(data.chunk);
            } catch (e) { /* skip malformed */ }
          }
        }
      }
      onDone?.();
    } catch (e) {
      onError?.();
    }
  },
  ask(query, clause_ids) {
    return this.request('POST', '/api/ask', { query, clause_ids });
  },
  getDocuments() {
    return this.request('GET', '/api/documents');
  },
  getDocument(id) {
    return this.request('GET', `/api/documents/${id}`);
  },
  getDocumentStatus(id) {
    return this.request('GET', `/api/documents/${id}/status`);
  },
  deleteDocument(id) {
    return this.request('DELETE', `/api/documents/${id}`);
  },
  async uploadDocument(formData) {
    const resp = await fetch('/api/documents/upload', {
      method: 'POST',
      credentials: 'include',
      body: formData
    });
    const data = await resp.json();
    if (!resp.ok) {
      const detail = data.detail || `HTTP ${resp.status}`;
      const msg = typeof detail === 'string' ? detail
        : Array.isArray(detail) ? detail.map(e => e.msg).join('; ')
        : '上传失败';
      throw new Error(msg);
    }
    return data;
  },
  async uploadBatch(files, docType) {
    const formData = new FormData();
    for (const f of files) formData.append('files', f);
    if (docType) formData.append('doc_type', docType);
    const resp = await fetch('/api/documents/upload/batch', {
      method: 'POST',
      credentials: 'include',
      body: formData
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || '批量上传失败');
    return data;
  },
  listUsers() {
    return this.request('GET', '/api/users');
  },
  updateUserRole(userId, role) {
    return this.request('PUT', `/api/users/${userId}/role`, { role });
  },
  deleteUser(userId) {
    return this.request('DELETE', `/api/users/${userId}`);
  },
  get(path) {
    return this.request('GET', path);
  },
  put(path, body) {
    return this.request('PUT', path, body);
  },
  post(path, body) {
    return this.request('POST', path, body);
  },
  async upload(url, formData) {
    const resp = await fetch(url, {
      method: 'POST',
      credentials: 'include',
      body: formData,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({ detail: resp.statusText }));
      throw new Error(err.detail || '上传失败');
    }
    return resp.json();
  }
};

// ── Shared Helpers ──

function escapeHtml(str) {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

function escapeRegex(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function renderMarkdown(text, docId) {
  if (typeof marked !== 'undefined') {
    try {
      // Protect math blocks so marked doesn't escape backslashes inside them
      const mathBlocks = [];
      const protect = (m) => { mathBlocks.push(m); return `\x00MATH${mathBlocks.length - 1}\x00`; };
      let protectedText = text
        .replace(/\$\$[\s\S]*?\$\$/g, protect)
        .replace(/\$[^\$\n]*?\$/g, protect);
      const withImages = protectedText.replace(/!\[([^\]]*)\]\(figure:\/\/(\d+)\)/g,
        (match, alt, figId) => {
          const label = alt || '图表';
          return `<figure class="result-figure-wrapper"><img src="/api/documents/${docId}/figure/${figId}" alt="${escapeHtml(label)}" class="result-figure" loading="lazy"><figcaption>${escapeHtml(label)}</figcaption></figure>`;
        }
      );
      const noStrikethrough = withImages.replace(/~/g, '&#126;');
      let html = marked.parse(noStrikethrough, { breaks: true });
      html = html.replace(/<table>/g, '<div class="result-table-wrapper"><span class="result-table-label">表格</span><table>');
      html = html.replace(/<\/table>/g, '</table></div>');
      // Restore math blocks
      html = html.replace(/\x00MATH(\d+)\x00/g, (_, i) => mathBlocks[parseInt(i)]);
      return html;
    } catch (e) { /* fall through to plain text */ }
  }
  return escapeHtml(text).replace(/\n/g, '<br>');
}

/**
 * Render raw content_html (with HTML tables and figure:// references).
 */
function renderContentHtml(html, docId) {
  // Handle ![figure](figure://ID) references
  html = html.replace(/!\[([^\]]*)\]\(figure:\/\/(\d+)\)/g,
    (match, alt, figId) => {
      const label = alt || '图表';
      return `<figure class="result-figure-wrapper"><img src="/api/documents/${docId}/figure/${figId}" alt="${escapeHtml(label)}" class="result-figure" loading="lazy"><figcaption>${escapeHtml(label)}</figcaption></figure>`;
    }
  );
  html = html.replace(/<table>/g, '<div class="result-table-wrapper"><span class="result-table-label">表格</span><table>');
  html = html.replace(/<\/table>/g, '</table></div>');
  return html;
}

function showToast(msg, type) {
  const container = document.getElementById('toast-container');
  if (!container) return;
  const el = document.createElement('div');
  el.className = 'toast toast-' + type;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => {
    el.classList.add('toast-out');
    setTimeout(() => el.remove(), 250);
  }, 3500);
}

// ── Search Page (index.html) ──
async function initSearchPage() {
  const user = JSON.parse(localStorage.getItem('user') || '{}');
  if (!user.username) { window.location.href = '/static/login.html'; return; }

  document.getElementById('user-name').textContent = user.username;
  if (user.role === 'admin') {
    document.getElementById('admin-link').style.display = 'inline';
  }

  const searchInput = document.getElementById('search-input');
  const searchBtn = document.getElementById('search-btn');
  const resultsContainer = document.getElementById('results');
  let lastResults = [];
  let currentAbort = null;

  async function doSearch() {
    const query = searchInput.value.trim();
    if (!query) return;

    // Cancel any previous SSE stream before starting a new one
    if (currentAbort) {
      currentAbort.abort();
      currentAbort = null;
    }

    searchBtn.disabled = true;
    searchBtn.textContent = '搜索中...';
    resultsContainer.innerHTML = '<div class="thinking-state"><div class="thinking-spinner"></div><p>正在思考中，请勿刷新...</p><p class="empty-sub">正在理解问题并检索规范条款</p></div>';

    try {
      const data = await API.search(query);
      lastResults = data.results;

      let html = '';
      if (data.total > 0) {
        html += '<div class="ai-answer" id="ai-answer"><div class="thinking-spinner" style="width:20px;height:20px;display:inline-block;vertical-align:middle;margin-right:8px"></div><span>AI 正在生成回答...</span></div>';
        html += clauseCardsHTML(data, query);
      } else {
        html = '<div class="empty-state"><div class="empty-icon"></div><p>未找到相关条款</p><p class="empty-sub">试试更换关键词搜索</p></div>';
      }
      resultsContainer.innerHTML = html;
      postRenderResults(data, query);

      // Phase 2: SSE 流式获取 LLM 回答
      if (data.total > 0) {
        let answerText = '';
        const answerEl = document.getElementById('ai-answer');
        currentAbort = new AbortController();

        await API.searchAnswerStream(query, data.total || 10,
          (chunk) => {
            answerText += chunk;
            if (answerEl) {
              answerEl.innerHTML = formatSummary(answerText);
              if (query) highlightInDOM(answerEl, query);
            }
          },
          () => {},
          () => {
            if (answerEl) answerEl.innerHTML = formatSummary(answerText) || '<p style="color:var(--text-muted)">AI 回答生成失败</p>';
          },
          currentAbort.signal
        );
      }
    } catch (e) {
      resultsContainer.innerHTML = '<div class="empty-state"><p>搜索出错，请重试</p><p class="empty-sub">' + escapeHtml(e.message) + '</p></div>';
    } finally {
      searchBtn.disabled = false;
      searchBtn.textContent = '搜索';
    }
  }

  function renderFigures(figures, docId) {
    if (!figures || figures.length === 0) return '';
    const typeLabels = { table: '表格', figure: '图片', equation: '公式' };
    let html = '<div class="result-figures">';
    for (const fig of figures) {
      if (fig.figure_type === 'table') continue; // 表格已由 content_html 渲染
      const label = typeLabels[fig.figure_type] || fig.figure_type || '图表';
      const caption = fig.caption ? fig.caption : '';
      html += `<div class="result-figure-item result-figure-item--${fig.figure_type}">
        <span class="result-figure-badge">${escapeHtml(label)}</span>
        <img src="/api/documents/${docId}/figure/${fig.id}" alt="${escapeHtml(caption || label)}" loading="lazy" class="result-figure-thumb" onclick="this.classList.toggle('expanded')">
        ${caption ? `<span class="result-figure-caption">${escapeHtml(caption)}</span>` : ''}
      </div>`;
    }
    html += '</div>';
    return html;
  }

  function isPdfFilename(filename) {
    return (filename || '').toLowerCase().endsWith('.pdf');
  }

  function renderResults(data, query) {
    if (data.total === 0) {
      resultsContainer.innerHTML = '<div class="empty-state"><div class="empty-icon"></div><p>未找到相关条款</p><p class="empty-sub">试试更换关键词搜索</p></div>';
      return;
    }
    resultsContainer.innerHTML = clauseCardsHTML(data, query);
    postRenderResults(data, query);
  }

  function clauseCardsHTML(data, query) {
    let html = '';
    html += `<div class="results-section-header fade-in">
      <h3>参考来源</h3>
      <span class="results-count">共 ${data.total} 条</span>
    </div>`;
    for (let i = 0; i < data.results.length; i++) {
      const item = data.results[i];
      const source = [item.document.code, item.document.title].filter(Boolean).join(' ');
      const bodyHtml = item.content_html
        ? renderContentHtml(item.content_html, item.doc_id)
        : renderMarkdown(item.content, item.doc_id);
      const staggerClass = 'fade-in stagger-' + Math.min(i + 1, 5);
      html += `
        <div class="result-card ${staggerClass}" data-result-index="${i}">
          <div class="result-header">
            <div class="result-source">${escapeHtml(source)}${item.clause_number ? ' 第' + escapeHtml(item.clause_number) + '条' : ''}</div>
            <div class="result-header-actions">
              <span class="result-score">${(item.score * 100).toFixed(0)}%</span>
              ${item.page_number && item.doc_id ? '<span class="feedback-link">纠错</span>' : ''}
            </div>
          </div>
          <div class="result-content">${bodyHtml}</div>
          ${renderFigures(item.figures, item.doc_id)}
          <div class="result-meta">
            <span class="page-indicator">第 ${item.page_number || '-'} 页</span>
            ${item.page_number && item.doc_id ? (isPdfFilename(item.document.filename) ? '<span class="preview-link">查看原图 →</span>' : '<span class="preview-link">查看源文档 →</span>') : ''}
          </div>
        </div>
      `;
    }
    return html;
  }

  function postRenderResults(data, query) {
    // ── Render LaTeX formulas with KaTeX ──
    if (typeof renderMathInElement !== 'undefined') {
      try {
        renderMathInElement(resultsContainer, {
          delimiters: [
            {left: '$$', right: '$$', display: true},
            {left: '$', right: '$', display: false},
            {left: '\\(', right: '\\)', display: false},
          ],
          throwOnError: false,
        });
      } catch (e) { /* KaTeX auto-render error — non-fatal */ }
    }

    // ── Highlight query terms on the DOM (after KaTeX, to avoid breaking math) ──
    if (query) {
      highlightInDOM(resultsContainer, query);
    }

    // Preview link click handler
    resultsContainer.querySelectorAll('.preview-link').forEach((link) => {
      link.addEventListener('click', (e) => {
        e.stopPropagation();
        const card = link.closest('.result-card');
        const item = lastResults[parseInt(card.dataset.resultIndex)];
        if (!item || !item.page_number) return;
        const title = `${item.document.code || ''} ${item.document.title}`.trim();
        if (isPdfFilename(item.document.filename)) {
          openPreview(item.doc_id, title, item.page_number);
        } else {
          openTextPreview(item.doc_id, title);
        }
      });
    });

    // Figure image click-to-expand
    resultsContainer.querySelectorAll('.result-figure').forEach(img => {
      img.addEventListener('click', () => {
        img.classList.toggle('expanded');
      });
    });

    // Feedback link click handler — show simple feedback form directly
    resultsContainer.querySelectorAll('.feedback-link').forEach((link) => {
      link.addEventListener('click', (e) => {
        e.stopPropagation();
        const card = link.closest('.result-card');
        const item = lastResults[parseInt(card.dataset.resultIndex)];
        if (!item) return;
        showSimpleFeedbackForm(item);
      });
    });

    // Card click to open preview
    resultsContainer.querySelectorAll('.result-card').forEach((card, index) => {
      card.addEventListener('click', (e) => {
        if (e.target.closest('.preview-link') || e.target.closest('.feedback-link')) return;
        const item = lastResults[index];
        if (!item || !item.page_number) return;
        const title = `${item.document.code || ''} ${item.document.title}`.trim();
        if (isPdfFilename(item.document.filename)) {
          openPreview(item.doc_id, title, item.page_number);
        } else {
          openTextPreview(item.doc_id, title);
        }
      });
    });
  }

  /**
   * Walk text nodes inside a container and highlight search terms,
   * skipping KaTeX-rendered math elements to avoid breakage.
   */
  function highlightInDOM(container, query) {
    const words = query.split(/[\s,，、]+/).filter(w => w.length > 1);
    if (!words.length) return;

    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        // Skip text inside KaTeX-rendered elements
        let el = node.parentElement;
        while (el) {
          if (el.classList && (el.classList.contains('katex') || el.classList.contains('katex-html'))) {
            return NodeFilter.FILTER_REJECT;
          }
          el = el.parentElement;
        }
        return NodeFilter.FILTER_ACCEPT;
      }
    });

    const textNodes = [];
    while (walker.nextNode()) textNodes.push(walker.currentNode);

    for (const node of textNodes) {
      let text = node.textContent;
      let replaced = false;
      for (const word of words) {
        const regex = new RegExp(`(${escapeRegex(word)})`, 'gi');
        if (regex.test(text)) {
          text = text.replace(regex, '<highlight>$1</highlight>');
          replaced = true;
        }
      }
      if (replaced) {
        const span = document.createElement('span');
        span.innerHTML = text;
        node.parentNode.replaceChild(span, node);
      }
    }
  }

  function highlightText(text, query) {
    const words = query.split(/[\s,，、]+/).filter(w => w.length > 1);
    let result = escapeHtml(text);
    for (const word of words) {
      const regex = new RegExp(`(${escapeRegex(word)})`, 'gi');
      result = result.replace(regex, '<highlight>$1</highlight>');
    }
    return result.replace(/\n/g, '<br>');
  }

  // ── PDF Preview ──
  const previewPanel = document.getElementById('preview-panel');
  const previewImage = document.getElementById('preview-image');
  const previewDocTitle = document.getElementById('preview-doc-title');
  const previewPageInfo = document.getElementById('preview-page-info');
  const previewPageInput = document.getElementById('preview-page-input');
  const previewTotalPages = document.getElementById('preview-total-pages');
  const previewPrev = document.getElementById('preview-prev');
  const previewNext = document.getElementById('preview-next');
  const previewClose = document.getElementById('preview-close');
  const previewGoBtn = document.getElementById('preview-go-btn');
  const previewTextContainer = document.getElementById('preview-text-container');
  const previewTextContent = document.getElementById('preview-text-content');
  const previewFooter = document.querySelector('.preview-footer');
  const resultsLayout = document.getElementById('results-layout');

  let previewState = null;

  async function openTextPreview(docId, docTitle) {
    previewState = { docId, docTitle, isText: true };
    previewDocTitle.textContent = docTitle;
    previewPageInfo.textContent = '源文档预览';

    // 切换到文本模式
    document.getElementById('preview-image-container').style.display = 'none';
    previewTextContainer.style.display = 'flex';
    previewFooter.style.display = 'none';
    previewPrev.style.display = 'none';
    previewNext.style.display = 'none';

    previewTextContent.textContent = '加载中...';
    resultsLayout.classList.add('preview-active');
    previewPanel.style.display = 'flex';

    try {
      const mdData = await API.get(`/api/documents/${docId}/standards-md`);
      previewTextContent.textContent = mdData.content_md || '(无内容)';
    } catch (e) {
      previewTextContent.textContent = '加载失败: ' + (e.message || '未知错误');
    }
  }

  async function openPreview(docId, docTitle, pageNum) {
    let totalPages = 1;
    try {
      const doc = await API.getDocument(docId);
      totalPages = doc.page_count || 1;
    } catch (e) { /* use default */ }

    previewState = { docId, docTitle, pageNum, totalPages };
    previewDocTitle.textContent = docTitle;
    updatePreviewPageInfo();
    await loadPreviewImage(pageNum);
    resultsLayout.classList.add('preview-active');
    previewPanel.style.display = 'flex';
  }

  function updatePreviewPageInfo() {
    if (!previewState) return;
    previewPageInfo.textContent = `第 ${previewState.pageNum} 页 / 共 ${previewState.totalPages} 页`;
    previewPageInput.value = previewState.pageNum;
    previewTotalPages.textContent = `/ ${previewState.totalPages}`;
    previewPrev.style.opacity = previewState.pageNum <= 1 ? '0.4' : '1';
    previewNext.style.opacity = previewState.pageNum >= previewState.totalPages ? '0.4' : '1';
  }

  async function loadPreviewImage(pageNum) {
    if (!previewState) return;
    previewImage.classList.remove('zoomed');
    previewImage.alt = '加载中...';
    previewImage.src = `/api/documents/${previewState.docId}/page/${pageNum}?t=${Date.now()}`;
  }

  function closePreview() {
    previewPanel.style.display = 'none';
    resultsLayout.classList.remove('preview-active');
    previewState = null;
    previewImage.src = '';

    // Restore image mode defaults for next open
    document.getElementById('preview-image-container').style.display = '';
    previewTextContainer.style.display = 'none';
    previewFooter.style.display = '';
    previewPrev.style.display = '';
    previewNext.style.display = '';
  }

  previewPrev.addEventListener('click', () => {
    if (!previewState || previewState.pageNum <= 1) return;
    previewState.pageNum--;
    updatePreviewPageInfo();
    loadPreviewImage(previewState.pageNum);
  });

  previewNext.addEventListener('click', () => {
    if (!previewState || previewState.pageNum >= previewState.totalPages) return;
    previewState.pageNum++;
    updatePreviewPageInfo();
    loadPreviewImage(previewState.pageNum);
  });

  previewClose.addEventListener('click', closePreview);

  previewGoBtn.addEventListener('click', () => {
    if (!previewState) return;
    const target = parseInt(previewPageInput.value);
    if (target >= 1 && target <= previewState.totalPages) {
      previewState.pageNum = target;
      updatePreviewPageInfo();
      loadPreviewImage(target);
    }
  });

  previewPageInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') previewGoBtn.click();
  });

  previewImage.addEventListener('click', () => {
    if (isAnnotating) return;
    previewImage.classList.toggle('zoomed');
  });

  document.addEventListener('keydown', (e) => {
    if (!previewState) return;
    if (e.key === 'Escape') closePreview();
    if (e.key === 'ArrowLeft') previewPrev.click();
    if (e.key === 'ArrowRight') previewNext.click();
  });

  // ── Annotation & Feedback ──
  const imageContainer = document.getElementById('preview-image-container');
  const annotLayer = document.getElementById('preview-annot-layer');
  let annotations = [];
  let isAnnotating = false;
  let annotStart = null;

  function activateAnnotationMode() {
    isAnnotating = true;
    imageContainer.classList.add('annotating');
  }

  function resetAnnotationMode() {
    isAnnotating = false;
    imageContainer.classList.remove('annotating');
    annotLayer.querySelectorAll('.annotation-box').forEach(el => el.remove());
    annotations = [];
  }

  imageContainer.addEventListener('mousedown', (e) => {
    if (!isAnnotating) return;
    const rect = previewImage.getBoundingClientRect();
    annotStart = {
      x: (e.clientX - rect.left) / rect.width * 100,
      y: (e.clientY - rect.top) / rect.height * 100
    };
  });

  imageContainer.addEventListener('mousemove', (e) => {
    if (!isAnnotating || !annotStart) return;
    const rect = previewImage.getBoundingClientRect();
    const currentX = (e.clientX - rect.left) / rect.width * 100;
    const currentY = (e.clientY - rect.top) / rect.height * 100;

    const liveBox = annotLayer.querySelector('.annotation-box-live');
    if (liveBox) liveBox.remove();

    const box = document.createElement('div');
    box.className = 'annotation-box annotation-box-live';
    box.style.left = Math.min(annotStart.x, currentX) + '%';
    box.style.top = Math.min(annotStart.y, currentY) + '%';
    box.style.width = Math.abs(currentX - annotStart.x) + '%';
    box.style.height = Math.abs(currentY - annotStart.y) + '%';
    annotLayer.appendChild(box);
  });

  imageContainer.addEventListener('mouseup', (e) => {
    if (!isAnnotating || !annotStart) return;
    const rect = previewImage.getBoundingClientRect();
    const endX = (e.clientX - rect.left) / rect.width * 100;
    const endY = (e.clientY - rect.top) / rect.height * 100;

    const x1 = Math.min(annotStart.x, endX);
    const y1 = Math.min(annotStart.y, endY);
    const x2 = Math.max(annotStart.x, endX);
    const y2 = Math.max(annotStart.y, endY);

    const liveBox = annotLayer.querySelector('.annotation-box-live');
    if (liveBox) liveBox.remove();

    if (Math.abs(x2 - x1) < 1 || Math.abs(y2 - y1) < 1) {
      annotStart = null;
      return;
    }

    annotations.push({ x1, y1, x2, y2 });

    const box = document.createElement('div');
    box.className = 'annotation-box';
    box.style.left = x1 + '%';
    box.style.top = y1 + '%';
    box.style.width = (x2 - x1) + '%';
    box.style.height = (y2 - y1) + '%';

    const del = document.createElement('button');
    del.className = 'annotation-delete';
    del.textContent = '✕';
    del.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const idx = Array.from(annotLayer.querySelectorAll('.annotation-box')).indexOf(box);
      if (idx >= 0) annotations.splice(idx, 1);
      box.remove();
    });
    box.appendChild(del);
    annotLayer.appendChild(box);

    showFeedbackForm();

    annotStart = null;
  });

  function showFeedbackForm() {
    const overlay = document.createElement('div');
    overlay.className = 'feedback-modal-overlay';
    overlay.innerHTML = `
      <div class="feedback-modal">
        <h3>提交纠错反馈</h3>
        ${annotations.length > 0 ? `
        <div class="annotation-thumb" style="position:relative">
          <img src="${previewImage.src}" style="width:100%">
          ${annotations.map(a => `<div style="position:absolute;left:${a.x1}%;top:${a.y1}%;width:${a.x2-a.x1}%;height:${a.y2-a.y1}%;border:2px solid var(--danger);background:rgba(239,68,68,0.12);pointer-events:none"></div>`).join('')}
        </div>` : ''}
        <div class="form-group">
          <label>错误描述 *</label>
          <textarea id="feedback-desc" placeholder="请描述识别错误的具体内容，如：第3行应将"looo0"改为"1000""></textarea>
        </div>
        <div class="form-group">
          <label>建议修正</label>
          <textarea id="feedback-correction" placeholder="如有建议的修正文本，请填写"></textarea>
        </div>
        <div class="modal-actions">
          <button class="btn btn-ghost btn-sm" id="feedback-cancel">取消</button>
          <button class="btn btn-primary btn-sm" id="feedback-submit">提交反馈</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);

    overlay.querySelector('#feedback-cancel').addEventListener('click', () => {
      overlay.remove();
      resetAnnotationMode();
    });

    overlay.querySelector('#feedback-submit').addEventListener('click', async () => {
      const desc = overlay.querySelector('#feedback-desc').value.trim();
      if (!desc) {
        showToast('请填写错误描述', 'error');
        return;
      }

      const item = lastResults.find(r => r.doc_id === previewState.docId && r.page_number === previewState.pageNum);
      if (!item) {
        showToast('无法关联到搜索结果', 'error');
        return;
      }

      try {
        await API.request('POST', '/api/feedback', {
          clause_id: item.clause_id,
          doc_id: previewState.docId,
          page_number: previewState.pageNum,
          bboxes: annotations.length > 0 ? annotations.map(a => ({
            x1: parseFloat(a.x1.toFixed(2)), y1: parseFloat(a.y1.toFixed(2)),
            x2: parseFloat(a.x2.toFixed(2)), y2: parseFloat(a.y2.toFixed(2))
          })) : null,
          description: desc,
          correction: overlay.querySelector('#feedback-correction').value.trim() || null
        });
        showToast('感谢您的反馈，我们会尽快处理', 'success');
        overlay.remove();
        resetAnnotationMode();
      } catch (e) {
        showToast('提交失败: ' + e.message, 'error');
      }
    });
  }

  function showSimpleFeedbackForm(item) {
    const source = [item.document.code, item.document.title].filter(Boolean).join(' ');
    const clauseInfo = item.clause_number ? `第${item.clause_number}条` : '';
    const content = item.content || '';
    let selectedRange = null; // {start, end, text}

    const overlay = document.createElement('div');
    overlay.className = 'feedback-modal-overlay';
    overlay.innerHTML = `
      <div class="feedback-modal" style="width:540px">
        <h3>提交纠错</h3>
        <div style="font-size:13px;color:var(--text-secondary);margin-bottom:12px;padding:10px 14px;background:var(--bg);border:1px solid var(--border)">
          <div style="font-weight:600;color:var(--accent);margin-bottom:4px">${escapeHtml(source)} ${escapeHtml(clauseInfo)}</div>
        </div>
        <div class="form-group">
          <label>请选择错误的文字 <span style="font-weight:400;color:var(--text-muted)">（在下方内容中用鼠标选中错误的部分）</span></label>
          <div id="feedback-content" style="padding:10px 14px;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius-sm);font-size:14px;line-height:1.8;color:var(--text-secondary);user-select:text;max-height:160px;overflow-y:auto;cursor:text">${escapeHtml(content)}</div>
        </div>
        <div class="form-group">
          <label>错误描述 *</label>
          <textarea id="feedback-desc" placeholder="请描述识别错误的具体内容" style="min-height:60px"></textarea>
        </div>
        <div class="form-group">
          <label>建议修正 <span style="color:var(--text-muted);font-weight:400">（可选）</span></label>
          <textarea id="feedback-correction" placeholder="如有建议的修正文本，请填写" style="min-height:60px"></textarea>
        </div>
        <div class="modal-actions">
          <button class="btn btn-ghost btn-sm" id="feedback-cancel">取消</button>
          <button class="btn btn-primary btn-sm" id="feedback-submit">提交反馈</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);

    const contentDiv = overlay.querySelector('#feedback-content');

    function renderContentWithSelection() {
      if (!selectedRange) {
        contentDiv.innerHTML = escapeHtml(content);
        return;
      }
      const before = escapeHtml(content.substring(0, selectedRange.start));
      const sel = escapeHtml(selectedRange.text);
      const after = escapeHtml(content.substring(selectedRange.end));
      contentDiv.innerHTML = before + '<highlight>' + sel + '</highlight>' + after;
    }

    // Capture text selection within the content div
    contentDiv.addEventListener('mouseup', () => {
      const sel = window.getSelection();
      if (!sel || !sel.rangeCount || sel.isCollapsed) return;
      // Only capture if selection started within our content div
      let node = sel.anchorNode;
      while (node && node !== contentDiv) node = node.parentNode;
      if (!node) return;

      const selectedText = sel.toString().trim();
      if (!selectedText) return;

      // Use DOM Range to get accurate character offset within contentDiv's text
      const range = sel.getRangeAt(0);
      const preRange = document.createRange();
      preRange.selectNodeContents(contentDiv);
      preRange.setEnd(range.startContainer, range.startOffset);
      const start = preRange.toString().length;
      const end = start + selectedText.length;

      selectedRange = { start, end, text: selectedText };
      renderContentWithSelection();
      sel.removeAllRanges();
    });

    // Click on already-selected text to deselect
    contentDiv.addEventListener('click', (e) => {
      if (selectedRange && e.target === contentDiv) {
        selectedRange = null;
        contentDiv.innerHTML = escapeHtml(content);
      }
    });

    overlay.querySelector('#feedback-cancel').addEventListener('click', () => {
      overlay.remove();
    });

    overlay.querySelector('#feedback-submit').addEventListener('click', async () => {
      const desc = overlay.querySelector('#feedback-desc').value.trim();
      if (!desc) {
        showToast('请填写错误描述', 'error');
        return;
      }
      const body = {
        clause_id: item.clause_id,
        doc_id: item.doc_id,
        page_number: item.page_number,
        description: desc,
        correction: overlay.querySelector('#feedback-correction').value.trim() || null,
      };
      // Attach selected text as bbox info
      if (selectedRange) {
        body.bboxes = [{ selected_text: selectedRange.text }];
      }
      try {
        await API.request('POST', '/api/feedback', body);
        showToast('感谢您的反馈，我们会尽快处理', 'success');
        overlay.remove();
      } catch (e) {
        showToast('提交失败: ' + e.message, 'error');
      }
    });
  }

  searchBtn.addEventListener('click', doSearch);
  searchInput.addEventListener('keydown', e => { if (e.key === 'Enter') doSearch(); });


  function formatSummary(text) {
    if (typeof marked !== 'undefined') {
      try {
        return marked.parse(text, { breaks: true, gfm: true });
      } catch (e) { /* fall through */ }
    }
    return '<pre style="white-space:pre-wrap;font-family:inherit">' + escapeHtml(text) + '</pre>';
  }

  // ── Catalog ──
  const catalogLink = document.getElementById('catalog-link');
  const catalogSection = document.getElementById('catalog-section');

  if (catalogLink) {
    let catalogVisible = false;
    catalogLink.addEventListener('click', async () => {
      catalogVisible = !catalogVisible;
      catalogSection.style.display = catalogVisible ? 'block' : 'none';
      catalogLink.textContent = catalogVisible ? '收起清单' : '规范清单';
      if (catalogVisible) {
        document.getElementById('catalog-content').innerHTML = '<p style="color:var(--text-muted);font-size:14px">加载中...</p>';
        try {
          const data = await API.request('GET', '/api/catalog');
          renderCatalog(data);
        } catch (e) {
          document.getElementById('catalog-content').innerHTML = '<p style="color:var(--danger)">加载失败</p>';
        }
      }
    });
  }

  // Catalog collapse & pagination state
  const _catState = { expanded: {}, page: {} };
  const _CAT_PAGE_SIZE = 20;

  function _renderGroup(prefix, docs) {
    const page = _catState.page[prefix] || 1;
    const expanded = _catState.expanded[prefix] || false;
    const totalPages = Math.ceil(docs.length / _CAT_PAGE_SIZE) || 1;
    const start = (page - 1) * _CAT_PAGE_SIZE;
    const pageDocs = docs.slice(start, start + _CAT_PAGE_SIZE);

    let html = `<div class="catalog-group">`;
    // Clickable header
    html += `<div class="catalog-group-header" onclick="window._toggleCatGroup('${prefix}')" style="cursor:pointer">`;
    html += `<span class="catalog-arrow">${expanded ? '▾' : '▸'}</span>`;
    html += `<span>${escapeHtml(prefix)}</span>`;
    html += `<span class="catalog-count">${docs.length} 部</span>`;
    html += `</div>`;

    if (expanded) {
      for (const doc of pageDocs) {
        html += `
          <div class="catalog-item" onclick="window.searchByDoc('${escapeHtml(doc.title)}')">
            <div>
              <span class="doc-title">${escapeHtml(doc.title)}</span>
              <span class="doc-code">${escapeHtml(doc.code || '')}</span>
            </div>
            <div class="doc-meta">${doc.page_count}页 · ${doc.clause_count}条</div>
          </div>
        `;
      }
      // Pagination
      if (totalPages > 1) {
        html += `<div class="catalog-pagination">`;
        html += `<button class="btn btn-ghost btn-xs" onclick="window._catPage('${prefix}', ${page - 1})" ${page <= 1 ? 'disabled' : ''}>上一页</button>`;
        html += `<span class="catalog-page-info">${page}/${totalPages}</span>`;
        html += `<button class="btn btn-ghost btn-xs" onclick="window._catPage('${prefix}', ${page + 1})" ${page >= totalPages ? 'disabled' : ''}>下一页</button>`;
        html += `</div>`;
      }
    }
    html += `</div>`;
    return html;
  }

  window._toggleCatGroup = (prefix) => {
    _catState.expanded[prefix] = !_catState.expanded[prefix];
    if (_catState.expanded[prefix]) _catState.page[prefix] = 1;
    _rerenderCatalog();
  };

  window._catPage = (prefix, p) => {
    _catState.page[prefix] = p;
    _rerenderCatalog();
  };

  let _cachedCatalogData = null;

  function _rerenderCatalog() {
    if (!_cachedCatalogData) return;
    let html = `<p style="font-size:12px;color:var(--text-muted);margin-bottom:16px;font-family:var(--font-mono)">共 ${_cachedCatalogData.total} 部规范</p>`;
    for (const group of _cachedCatalogData.groups) {
      html += _renderGroup(group.prefix, group.documents);
    }
    document.getElementById('catalog-content').innerHTML = html;
  }

  function renderCatalog(data) {
    _cachedCatalogData = data;
    if (!data.groups || data.groups.length === 0) {
      document.getElementById('catalog-content').innerHTML = '<p style="color:var(--text-muted);font-size:14px">暂无已处理的规范文档</p>';
      return;
    }
    let html = `<p style="font-size:12px;color:var(--text-muted);margin-bottom:16px;font-family:var(--font-mono)">共 ${data.total} 部规范</p>`;
    for (const group of data.groups) {
      html += _renderGroup(group.prefix, group.documents);
    }
    document.getElementById('catalog-content').innerHTML = html;
  }

  window.searchByDoc = (title) => {
    searchInput.value = title;
    catalogSection.style.display = 'none';
    catalogLink.textContent = '规范清单';
    doSearch();
  };

  searchInput.focus();
}

// ── Shared ──

async function logout() {
  await API.logout().catch(() => {});
  localStorage.clear();
  window.location.href = '/static/login.html';
}

// ── Login Page (login.html) ──
async function initLoginPage() {
  const loginForm = document.getElementById('login-form');
  const registerForm = document.getElementById('register-form');
  const showRegister = document.getElementById('show-register');
  const showLogin = document.getElementById('show-login');

  if (showRegister) showRegister.addEventListener('click', () => {
    loginForm.style.display = 'none';
    registerForm.style.display = 'block';
  });
  if (showLogin) showLogin.addEventListener('click', () => {
    registerForm.style.display = 'none';
    loginForm.style.display = 'block';
  });

  document.getElementById('login-btn')?.addEventListener('click', async () => {
    const username = document.getElementById('login-username').value;
    const password = document.getElementById('login-password').value;
    try {
      const data = await API.login(username, password);
      localStorage.setItem('user', JSON.stringify({ username: data.username, role: data.role }));
      window.location.href = '/static/index.html';
    } catch (e) {
      showToast('登录失败：' + e.message, 'error');
    }
  });

  document.getElementById('register-btn')?.addEventListener('click', async () => {
    const username = document.getElementById('reg-username').value;
    const password = document.getElementById('reg-password').value;
    try {
      const data = await API.register(username, password);
      localStorage.setItem('user', JSON.stringify({ username: data.username, role: data.role }));
      window.location.href = '/static/index.html';
    } catch (e) {
      showToast('注册失败：' + e.message, 'error');
    }
  });

  // Enter key support
  document.getElementById('login-password')?.addEventListener('keydown', e => {
    if (e.key === 'Enter') document.getElementById('login-btn')?.click();
  });
  document.getElementById('reg-password')?.addEventListener('keydown', e => {
    if (e.key === 'Enter') document.getElementById('register-btn')?.click();
  });
}

const DOC_TYPE_COLORS = {
  '规范': '#F97316',
  '收费标准': '#22C55E',
  '规章制度': '#3B82F6',
  '法律法规': '#A855F7',
  '合同模板': '#06B6D4',
  '技术方案': '#6B7280',
};

function renderDocTypeBadge(type) {
  const color = DOC_TYPE_COLORS[type] || '#6B7280';
  return `<span class="type-badge" style="background:${color}20;color:${color};border:1px solid ${color}40">${escapeHtml(type || '规范')}</span>`;
}

// ── Admin Page (admin.html) ──
async function initAdminPage() {
  const user = JSON.parse(localStorage.getItem('user') || '{}');
  if (user.role !== 'admin') { window.location.href = '/static/index.html'; return; }
  document.getElementById('user-name').textContent = user.username;

  // ── Sidebar Tab Switching ──
  document.querySelectorAll('.sidebar-nav button').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.sidebar-nav button').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
      btn.classList.add('active');
      document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
    });
  });

  // ── Document Management ──
  const docTable = document.getElementById('doc-table-body');
  const uploadForm = document.getElementById('upload-form');

  // Track QMD status transitions for toast notification
  let _prevQmdStatusMap = {};

  async function loadDocuments() {
    docTable.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>';
    try {
      const data = await API.getDocuments();
      window._allDocuments = data.documents || [];
      renderDocumentRows(data.documents);

      // Detect QMD status transitions and show toast
      for (const doc of data.documents) {
        const prev = _prevQmdStatusMap[doc.id];
        const cur = doc.qmd_status;
        if (prev && prev === 'indexing' && cur === 'done') {
          showToast(`「${doc.title}」QMD 索引完成`, 'success', 4000);
        } else if (prev && prev === 'indexing' && cur === 'failed') {
          showToast(`「${doc.title}」QMD 索引失败`, 'error', 6000);
        }
        _prevQmdStatusMap[doc.id] = cur;
      }
    } catch (e) {
      docTable.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--danger);padding:32px">加载失败</td></tr>';
    }
  }
  window.loadDocuments = loadDocuments;

  function renderDocumentRows(docs) {
    if (docs.length === 0) {
      docTable.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">暂无文档</td></tr>';
      return;
    }
    let html = '';
    for (const doc of docs) {
      const progressHtml = statusProgressHtml(doc);
      html += `
        <tr data-status="${doc.status}" data-md-status="${doc.md_status || ''}" data-doc-type="${doc.doc_type}">
          <td style="color:var(--text-primary);font-weight:500">${escapeHtml(doc.title)}</td>
          <td>${escapeHtml(doc.code || '-')}</td>
          <td>${renderDocTypeBadge(doc.doc_type)}</td>
          <td style="font-family:var(--font-mono);font-size:12px">${doc.page_count}</td>
          <td>${progressHtml}</td>
          <td style="font-family:var(--font-mono);font-size:12px;color:var(--text-muted)">${doc.created_at || '-'}</td>
          <td>
            <button class="btn btn-ghost btn-xs" onclick="extractFigures(${doc.id}, event)" style="color:var(--info)">提取图形</button>
            <button class="btn btn-danger btn-xs" onclick="deleteDoc(${doc.id})">删除</button>
          </td>
        </tr>
      `;
    }
    docTable.innerHTML = html;
  }

  function statusProgressHtml(doc) {
    const statusMap = { pending: '待处理', processing: '处理中', done: '已完成', failed: '失败' };
    const label = statusMap[doc.status] || doc.status;

    if (doc.status === 'processing') {
      const total = doc.pages_total || 1;
      const processed = doc.pages_processed || 0;
      const pct = Math.min(100, Math.round(processed / total * 100));
      return `
        <div class="progress-bar">
          <span class="status-badge status-processing">处理中</span>
          <div class="progress-track">
            <div class="progress-fill" style="width:${pct}%"></div>
          </div>
          <span class="progress-label">${processed}/${total}</span>
        </div>
      `;
    }
    if (doc.status === 'failed') {
      return `<span class="status-badge status-failed">失败</span>`;
    }
    if (doc.status === 'done') {
      if (doc.md_status === 'structuring') {
        return `<span class="status-badge status-processing">结构化&chunk进行中...</span>`;
      }
      if (doc.md_status === 'failed') {
        return `<span class="status-badge status-failed">结构化失败</span>`;
      }
      if (doc.md_status === 'done') {
        const clauses = doc.clause_count || 0;
        const chunks = doc.chunk_count || 0;
        let qmdHtml = '';
        if (!doc.qmd_status) {
          qmdHtml = `<span class="status-badge status-pending" style="margin-left:4px">QMD待索引</span>`;
        } else if (doc.qmd_status === 'indexing') {
          qmdHtml = `<span class="status-badge status-processing" style="margin-left:4px">QMD索引中...</span>`;
        } else if (doc.qmd_status === 'done') {
          qmdHtml = `<span class="status-badge status-done" style="margin-left:4px">QMD已索引</span>`;
        } else if (doc.qmd_status === 'failed') {
          qmdHtml = `<span class="status-badge status-failed" style="margin-left:4px">QMD索引失败</span>`;
        }
        return `<span class="status-badge status-done">已结构化 ${clauses} 条 · 已chunk ${chunks} 个</span>${qmdHtml}`;
      }
      if (doc.md_status === 'reviewed') {
        return `<span class="status-badge status-done">已审核 · ${doc.page_count} 页</span>`;
      }
      return `<span class="status-badge status-done">待结构化 · ${doc.page_count} 页</span>`;
    }
    return `<span class="status-badge status-pending">${label}</span>`;
  }

  const statusTimer = setInterval(async () => {
    // 只刷新真正处理中的文档：pending/processing 状态，或正在结构化/索引的
    // 规范类待人工审核（status=done + md_status=pending）不触发刷新
    const rows = docTable.querySelectorAll('tr[data-status]');
    let hasActive = false;
    for (const row of rows) {
      const status = row.dataset.status;
      const mdStatus = row.dataset.mdStatus;
      if (status === 'pending' || status === 'processing') {
        hasActive = true; break;
      }
      if (status === 'done' && (mdStatus === 'structuring' || mdStatus === 'indexing')) {
        hasActive = true; break;
      }
    }
    if (hasActive) loadDocuments();
  }, 5000); // 5 秒一次，避免过度刷新

  window.deleteDoc = async (id) => {
    if (!confirm('确定删除此文档？')) return;
    try {
      await API.deleteDocument(id);
      showToast('已删除', 'success');
      loadDocuments();
    } catch (e) {
      showToast('删除失败：' + e.message, 'error');
    }
  };

  window.extractFigures = async (id, event) => {
    // Check existing figure count first
    try {
      const checkRes = await API.post(`/api/documents/${id}/extract-figures?check=true`);
      if (checkRes.existing_figures > 0) {
        if (!confirm(`文档已有 ${checkRes.existing_figures} 个图形，确定要重新提取吗？\n此操作将覆盖已有图形。`)) {
          return;
        }
      }
    } catch (_) {
      // proceed anyway
    }
    const btn = event.target;
    btn.disabled = true;
    btn.textContent = '提取中...';
    try {
      const res = await API.post(`/api/documents/${id}/extract-figures`);
      showToast('图形提取已启动，后台处理中...', 'success');
    } catch (e) {
      showToast('提取失败：' + e.message, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = '提取图形';
    }
  };

  // ── 范文写作技巧分析按钮 ──
  let _fanwenPollTimer = null;
  let _fanwenPollCount = 0;
  const FANWEN_POLL_MAX = 200; // 最多轮询 200 次 × 3s ≈ 10 分钟

  function showFanwenResult(result, mode) {
    const overlay = document.getElementById('fanwen-result-overlay');
    const body = document.getElementById('fanwen-result-body');
    const title = document.getElementById('fanwen-result-title');
    if (!overlay || !body) return;
    title.textContent = mode + '分析结果';
    body.textContent = result || '（已完成，无详细结果）';
    overlay.style.display = 'flex';
  }
  window.closeFanwenResult = function() {
    const overlay = document.getElementById('fanwen-result-overlay');
    if (overlay) overlay.style.display = 'none';
  };

  function stopFanwenPolling(btn, btnText, errorMsg) {
    clearInterval(_fanwenPollTimer);
    _fanwenPollTimer = null;
    _fanwenPollCount = 0;
    btn.disabled = false;
    btn.textContent = btnText;
    if (errorMsg) showToast(errorMsg, 'error');
  }

  async function pollFanwenStatus(btn, btnText) {
    _fanwenPollCount++;
    if (_fanwenPollCount > FANWEN_POLL_MAX) {
      stopFanwenPolling(btn, btnText, '分析超时，请检查后台是否正常运行');
      return;
    }
    try {
      const status = await API.get('/api/documents/analyze-fanwen-style/status');
      if (!status.running) {
        clearInterval(_fanwenPollTimer);
        _fanwenPollTimer = null;
        _fanwenPollCount = 0;
        btn.disabled = false;
        btn.textContent = btnText;
        if (status.error) {
          showToast('分析失败：' + status.error, 'error');
        } else {
          showFanwenResult(status.result, status.mode);
        }
      }
    } catch (e) {
      // 轮询出错时继续等待，但记录次数
      if (_fanwenPollCount % 10 === 0) {
        showToast('正在等待分析结果...(' + (_fanwenPollCount * 3) + 's)', 'success');
      }
    }
  }

  document.getElementById('btn-fanwen-incremental')?.addEventListener('click', async () => {
    if (_fanwenPollTimer) { showToast('已有分析任务进行中', 'error'); return; }
    const btn = document.getElementById('btn-fanwen-incremental');
    btn.disabled = true;
    btn.textContent = '分析中...';
    try {
      const res = await API.post('/api/documents/analyze-fanwen-style?force=false');
      showToast(res.message, 'success');
      _fanwenPollCount = 0;
      _fanwenPollTimer = setInterval(() => pollFanwenStatus(btn, '范文分析：增量'), 3000);
      // 立即执行一次快速检查，避免分析已完成但还在等第一次轮询
      setTimeout(() => pollFanwenStatus(btn, '范文分析：增量'), 500);
    } catch (e) {
      showToast('启动失败：' + e.message, 'error');
      btn.disabled = false;
      btn.textContent = '范文分析：增量';
    }
  });

  document.getElementById('btn-fanwen-full')?.addEventListener('click', async () => {
    if (_fanwenPollTimer) { showToast('已有分析任务进行中', 'error'); return; }
    if (!confirm('确定要全量重跑所有范文的写作技巧分析吗？\n这将覆盖已有的分析结果，且耗时较长。')) return;
    const btn = document.getElementById('btn-fanwen-full');
    btn.disabled = true;
    btn.textContent = '分析中...';
    try {
      const res = await API.post('/api/documents/analyze-fanwen-style?force=true');
      showToast(res.message, 'success');
      _fanwenPollCount = 0;
      _fanwenPollTimer = setInterval(() => pollFanwenStatus(btn, '范文分析：全量'), 3000);
      setTimeout(() => pollFanwenStatus(btn, '范文分析：全量'), 500);
    } catch (e) {
      showToast('启动失败：' + e.message, 'error');
      btn.disabled = false;
      btn.textContent = '范文分析：全量';
    }
  });

  // 上传表单类型切换：动态调整标签文案和 accept 属性
  const docTypeSelect = document.getElementById('upload-doc-type');
  const uploadFileInput = document.getElementById('upload-file-input');

  function updateUploadFormByDocType(docType) {
    const isStandard = docType === '规范';
    document.getElementById('upload-title-label').textContent = isStandard ? '规范名称 *' : '文档名称 *';
    document.getElementById('upload-code-label').textContent = isStandard ? '规范编号 *' : '文档编号';
    const fileLabel = document.getElementById('upload-file-label');
    if (fileLabel) fileLabel.textContent = isStandard ? 'PDF 文件 *' : '文件 *';
    if (uploadFileInput) uploadFileInput.accept = isStandard ? '.pdf' : '.pdf,.doc,.docx,.md';
    const codeInput = uploadForm.querySelector('input[name="code"]');
    if (codeInput) {
      if (isStandard) {
        codeInput.required = true;
        codeInput.placeholder = '如：GB/T 7929-2017';
      } else {
        codeInput.required = false;
        codeInput.placeholder = '可选';
      }
    }
  }

  if (docTypeSelect) {
    // 页面加载时根据当前值初始化（处理浏览器自动填充）
    updateUploadFormByDocType(docTypeSelect.value);
    // 切换时更新
    docTypeSelect.addEventListener('change', function() {
      updateUploadFormByDocType(this.value);
    });
  }

  // 类型筛选
  const typeFilter = document.getElementById('doc-type-filter');
  if (typeFilter) {
    typeFilter.addEventListener('change', function() {
      const filter = this.value;
      const docs = window._allDocuments || [];
      if (!filter) {
        renderDocumentRows(docs);
      } else {
        renderDocumentRows(docs.filter(d => d.doc_type === filter));
      }
    });
  }

  uploadForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = uploadForm.querySelector('button[type="submit"]');
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = '上传中...';
    const formData = new FormData(uploadForm);
    try {
      await API.uploadDocument(formData);
      uploadForm.reset();
      // 重置标签和 accept 回默认值
      if (docTypeSelect) docTypeSelect.value = '规范';
      updateUploadFormByDocType('规范');
      loadDocuments();
      showToast('上传成功，后台正在处理', 'success');
    } catch (e) {
      showToast('上传失败：' + e.message, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  });

  // ── Batch Upload ──
  const batchArea = document.getElementById('batch-upload-area');
  const batchInput = document.getElementById('batch-file-input');
  const batchResults = document.getElementById('batch-results');
  const batchBtn = document.getElementById('batch-upload-btn');

  if (batchArea && batchInput && batchResults && batchBtn) {
    batchArea.addEventListener('click', () => batchInput.click());

    batchArea.addEventListener('dragover', (e) => {
      e.preventDefault();
      batchArea.classList.add('dragover');
    });
    batchArea.addEventListener('dragleave', () => {
      batchArea.classList.remove('dragover');
    });
    batchArea.addEventListener('drop', (e) => {
      e.preventDefault();
      batchArea.classList.remove('dragover');
      batchInput.files = e.dataTransfer.files;
      showSelectedFiles();
    });

    batchInput.addEventListener('change', showSelectedFiles);

    function showSelectedFiles() {
      const files = batchInput.files;
      if (files.length === 0) { batchBtn.style.display = 'none'; batchResults.innerHTML = ''; return; }
      let html = '<p style="font-weight:500;color:var(--text-primary);margin-bottom:10px">已选择 ' + files.length + ' 个文件：</p>';
      for (const f of files) {
        html += `<div class="result-item success">${escapeHtml(f.name)}</div>`;
      }
      batchResults.innerHTML = html;
      batchBtn.style.display = 'inline-flex';
    }

    batchBtn.addEventListener('click', async () => {
      const files = batchInput.files;
      if (files.length === 0) return;
      batchBtn.disabled = true;
      batchBtn.textContent = '上传中...';
      batchResults.innerHTML = '';
      try {
        const docType = document.getElementById('batch-doc-type')?.value || '范文';
        const result = await API.uploadBatch(Array.from(files), docType);
        let html = '<p style="font-weight:500;color:var(--text-primary);margin-bottom:10px">上传结果：</p>';
        for (const r of result.results) {
          const cls = r.status === 'uploaded' ? 'success' : r.status === 'skipped' ? 'skipped' : 'error';
          html += `<div class="result-item ${cls}">${escapeHtml(r.filename)}: ${r.detail || r.status}</div>`;
        }
        batchResults.innerHTML = html;
        batchInput.value = '';
        batchBtn.style.display = 'none';
        loadDocuments();
      } catch (e) {
        batchResults.innerHTML = `<div class="result-item error">批量上传失败: ${escapeHtml(e.message)}</div>`;
      } finally {
        batchBtn.disabled = false;
        batchBtn.textContent = '开始上传';
      }
    });
  }

  // ── User Management ──
  const userTable = document.getElementById('user-table-body');

  async function loadUsers() {
    userTable.innerHTML = '<tr><td colspan="4" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>';
    try {
      const data = await API.listUsers();
      if (data.users.length === 0) {
        userTable.innerHTML = '<tr><td colspan="4" style="text-align:center;color:var(--text-muted);padding:32px">暂无用户</td></tr>';
        return;
      }
      let html = '';
      for (const u of data.users) {
        html += `
          <tr>
            <td style="color:var(--text-primary);font-weight:500">${escapeHtml(u.username)}</td>
            <td>
              <select class="role-select" onchange="changeUserRole(${u.id}, this.value)">
                <option value="user" ${u.role === 'user' ? 'selected' : ''}>普通用户</option>
                <option value="admin" ${u.role === 'admin' ? 'selected' : ''}>管理员</option>
              </select>
            </td>
            <td style="font-family:var(--font-mono);font-size:12px;color:var(--text-muted)">${u.created_at || '-'}</td>
            <td><button class="btn btn-danger btn-xs" onclick="deleteUser(${u.id}, '${escapeHtml(u.username)}')">删除</button></td>
          </tr>
        `;
      }
      userTable.innerHTML = html;
    } catch (e) {
      userTable.innerHTML = '<tr><td colspan="4" style="text-align:center;color:var(--danger);padding:32px">加载失败</td></tr>';
    }
  }

  window.changeUserRole = async (userId, role) => {
    try {
      const result = await API.updateUserRole(userId, role);
      showToast(result.message, 'success');
    } catch (e) {
      showToast('修改角色失败: ' + e.message, 'error');
      loadUsers();
    }
  };

  window.deleteUser = async (userId, username) => {
    if (!confirm('确定删除用户 "' + username + '"？此操作不可撤销。')) return;
    try {
      const result = await API.deleteUser(userId);
      showToast(result.message, 'success');
      loadUsers();
    } catch (e) {
      showToast('删除失败: ' + e.message, 'error');
    }
  };

  // ── Feedback Management ──
  const feedbackTableBody = document.getElementById('feedback-table-body');
  const feedbackDetail = document.getElementById('feedback-detail');
  const feedbackBack = document.getElementById('feedback-back');
  const feedbackStatusFilter = document.getElementById('feedback-status-filter');

  let allFeedbacks = [];

  async function loadFeedbacks() {
    feedbackTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>';
    const status = feedbackStatusFilter.value;
    try {
      const path = status ? `/api/feedback?status=${status}` : '/api/feedback';
      const data = await API.request('GET', path);
      allFeedbacks = data.feedbacks;
      if (data.feedbacks.length === 0) {
        feedbackTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">暂无反馈</td></tr>';
        return;
      }
      let html = '';
      for (const fb of data.feedbacks) {
        const statusMap = { pending: '待确认', confirmed: '已确认', completed: '已完成', rejected: '已驳回' };
        const statusClass = { pending: 'status-pending', confirmed: 'status-processing', completed: 'status-done', rejected: 'status-failed' };
        html += `
          <tr style="cursor:pointer" data-fb-id="${fb.id}">
            <td style="font-family:var(--font-mono);font-size:12px">#${fb.id}</td>
            <td>${escapeHtml(fb.username)}</td>
            <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis">文档 #${fb.doc_id}</td>
            <td style="font-family:var(--font-mono);font-size:12px">${fb.page_number || '-'}</td>
            <td style="max-width:250px;overflow:hidden;text-overflow:ellipsis">${escapeHtml(fb.description.substring(0, 50))}${fb.description.length > 50 ? '...' : ''}</td>
            <td><span class="status-badge ${statusClass[fb.status] || 'status-pending'}">${statusMap[fb.status] || fb.status}</span></td>
            <td style="font-family:var(--font-mono);font-size:12px;color:var(--text-muted)">${fb.created_at || '-'}</td>
          </tr>
        `;
      }
      feedbackTableBody.innerHTML = html;

      feedbackTableBody.querySelectorAll('tr[data-fb-id]').forEach(row => {
        row.addEventListener('click', () => {
          const fb = allFeedbacks.find(f => f.id === parseInt(row.dataset.fbId));
          if (fb) showFeedbackDetail(fb);
        });
      });
    } catch (e) {
      feedbackTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--danger);padding:32px">加载失败</td></tr>';
    }
  }

  async function showFeedbackDetail(fb) {
    feedbackTableBody.parentElement.style.display = 'none';
    feedbackDetail.style.display = 'block';

    document.getElementById('fd-username').textContent = fb.username;
    document.getElementById('fd-document').textContent = `文档 #${fb.doc_id}`;
    document.getElementById('fd-page').textContent = fb.page_number || '-';

    const statusMap = { pending: '待确认', confirmed: '已确认', completed: '已完成', rejected: '已驳回' };
    const statusClass = { pending: 'status-pending', confirmed: 'status-processing', completed: 'status-done', rejected: 'status-failed' };
    document.getElementById('fd-status').innerHTML = `<span class="status-badge ${statusClass[fb.status]}">${statusMap[fb.status]}</span>`;

    document.getElementById('fd-time').textContent = fb.created_at || '-';
    document.getElementById('fd-description').textContent = fb.description || '(无)';

    // Show selected text from bboxes if present (new simple format)
    let selectedText = '';
    if (fb.bbox_json) {
      try {
        const bboxes = JSON.parse(fb.bbox_json);
        if (Array.isArray(bboxes) && bboxes.length > 0 && bboxes[0].selected_text) {
          selectedText = bboxes[0].selected_text;
        }
      } catch (e) { /* ignore parse errors */ }
    }
    const correctionHtml = fb.correction ? escapeHtml(fb.correction) : '(无)';
    const selectedHtml = selectedText
      ? `<p style="margin-top:12px"><strong>用户选中的文字：</strong></p><p style="background:var(--accent-dim);color:var(--accent);padding:8px 12px;margin-top:4px;font-size:13px">${escapeHtml(selectedText)}</p>`
      : '';
    document.getElementById('fd-correction').innerHTML = correctionHtml + selectedHtml;

    document.getElementById('fd-clause-content').value = fb.clause_content || '(无法加载条文内容)';

    // ── Raw / rendered toggle for clause content ──
    let showingPreview = false;
    const contentTextarea = document.getElementById('fd-clause-content');
    const contentPreview = document.getElementById('fd-content-preview');
    const toggleBtn = document.getElementById('fd-toggle-preview');

    toggleBtn.onclick = () => {
      showingPreview = !showingPreview;
      if (showingPreview) {
        const raw = contentTextarea.value;
        const rendered = renderFeedbackMarkdown(raw, fb.doc_id);
        contentPreview.innerHTML = rendered;
        contentTextarea.style.display = 'none';
        contentPreview.style.display = 'block';
        toggleBtn.textContent = '编辑原始文本';
      } else {
        contentTextarea.style.display = 'block';
        contentPreview.style.display = 'none';
        toggleBtn.textContent = '预览渲染效果';
      }
    };

    function renderFeedbackMarkdown(text, docId) {
      if (!text) return '<span style="color:var(--text-muted)">（无内容）</span>';
      if (typeof marked !== 'undefined') {
        try {
          const withImages = text.replace(/!\[([^\]]*)\]\(figure:\/\/(\d+)\)/g,
            (match, alt, figId) => {
              const label = alt || '图表';
              return `<figure class="result-figure-wrapper"><img src="/api/documents/${docId || ''}/figure/${figId}" alt="${escapeHtml(label)}" class="result-figure" loading="lazy"><figcaption>${escapeHtml(label)}</figcaption></figure>`;
            }
          );
          let html = marked.parse(withImages, { breaks: true });
          html = html.replace(/<table>/g, '<div class="result-table-wrapper"><span class="result-table-label">表格</span><table>');
          html = html.replace(/<\/table>/g, '</table></div>');
          return html;
        } catch (e) { /* fall through */ }
      }
      return escapeHtml(text).replace(/\n/g, '<br>');
    }

    const confirmBtn = document.getElementById('fd-btn-confirm');
    const completeBtn = document.getElementById('fd-btn-complete');
    const rejectBtn = document.getElementById('fd-btn-reject');

    confirmBtn.onclick = async () => {
      await API.request('PUT', `/api/feedback/${fb.id}`, { status: 'confirmed' });
      showToast('已标记为已确认', 'success');
      loadFeedbacks();
      feedbackBack.click();
    };

    completeBtn.onclick = async () => {
      const content = document.getElementById('fd-clause-content').value.trim();
      if (!content) { showToast('条文内容不能为空', 'error'); return; }
      const note = document.getElementById('fd-admin-note').value.trim() || null;
      await API.request('PUT', `/api/feedback/${fb.id}`, {
        status: 'completed',
        corrected_content: content,
        admin_note: note
      });
      showToast('修改已保存，搜索索引已更新', 'success');
      loadFeedbacks();
      feedbackBack.click();
    };

    rejectBtn.onclick = async () => {
      const note = document.getElementById('fd-admin-note').value.trim() || null;
      await API.request('PUT', `/api/feedback/${fb.id}`, { status: 'rejected', admin_note: note });
      showToast('已驳回', 'success');
      loadFeedbacks();
      feedbackBack.click();
    };
  }

  feedbackBack.addEventListener('click', () => {
    feedbackDetail.style.display = 'none';
    feedbackTableBody.parentElement.style.display = '';
  });

  feedbackStatusFilter.addEventListener('change', loadFeedbacks);

  // ── Startup ──
  loadDocuments();
  loadUsers();
  loadFeedbacks();
  initMdReviewModule();
}

// ── Markdown 对照阅读器 ──
//
// 左：page_images/{doc_id}/{N}.jpg；右：standards/{code}/{code}.md。
// md 中的 `<!-- page=N -->` 注释作为页码锚点：右侧滚动到哪个锚点 → 左侧切到那一页；左侧翻页 → 右侧滚到对应锚点。
// 1 分钟空闲自动保存；手动「保存」立即写盘；「重建索引」手动触发本地章节拆分 + 向量重建。

const mdReviewState = {
  docId: null,
  pageCount: 0,
  currentPage: 1,
  anchors: [],         // [{ page: N, offset: charIndex }]
  suppressSync: false, // 联动时避免互相触发
  dirty: false,
  saving: false,
  idleTimer: null,
  isTextDoc: false,    // true = 纯文本文档（非 PDF），左边显示文本而非图片
};

function initMdReviewModule() {
  const docSelect = document.getElementById('mdreview-doc-select');
  if (!docSelect) return;

  docSelect.addEventListener('change', e => {
    if (e.target.value) openMdReviewDocument(parseInt(e.target.value));
  });

  document.getElementById('mdreview-page-prev').addEventListener('click', () => mdReviewPageNav(-1));
  document.getElementById('mdreview-page-next').addEventListener('click', () => mdReviewPageNav(1));
  document.getElementById('mdreview-save').addEventListener('click', () => saveMdReview());
  document.getElementById('mdreview-rebuild').addEventListener('click', rebuildMdReviewIndex);

  document.getElementById('mdreview-insert-h2').addEventListener('click', () => mdInsert('\n## ', ''));
  document.getElementById('mdreview-insert-h3').addEventListener('click', () => mdInsert('\n### ', ''));
  document.getElementById('mdreview-insert-bold').addEventListener('click', () => mdInsert('**', '粗体', '**'));
  document.getElementById('mdreview-insert-italic').addEventListener('click', () => mdInsert('*', '斜体', '*'));
  document.getElementById('mdreview-insert-ul').addEventListener('click', () => mdInsert('\n- ', ''));
  document.getElementById('mdreview-insert-ol').addEventListener('click', () => mdInsert('\n1. ', ''));
  document.getElementById('mdreview-insert-table').addEventListener('click', () => openTableEditor('mdreview-editor'));
  document.getElementById('mdreview-insert-figure').addEventListener('click', () => {
    if (!mdReviewState.docId) { showToast('请先选择规范', 'error'); return; }
    openFigureBrowser(mdReviewState.docId, 'mdreview-editor');
  });

  const editor = document.getElementById('mdreview-editor');
  editor.addEventListener('input', () => {
    mdReviewState.dirty = true;
    updateMdReviewHints();
    resetIdleTimer();
    rebuildAnchors();
    renderPreview();
  });
  editor.addEventListener('scroll', () => onContentScroll(editor));

  const preview = document.getElementById('mdreview-preview');
  preview.addEventListener('scroll', () => onContentScroll(preview));

  const wrapper = document.getElementById('mdreview-image-wrapper');
  wrapper.addEventListener('scroll', onImageStripScroll);

  document.querySelector('[data-tab="mdreview"]')?.addEventListener('click', loadMdReviewDocs);

  document.addEventListener('keydown', e => {
    const tab = document.getElementById('tab-mdreview');
    if (!tab || !tab.classList.contains('active')) return;
    if ((e.ctrlKey || e.metaKey) && e.key === 's') {
      e.preventDefault();
      saveMdReview();
    }
  });

  window.addEventListener('beforeunload', e => {
    if (mdReviewState.dirty) {
      e.preventDefault();
      e.returnValue = '有未保存的修改';
    }
  });

  // ── Company Info ──
  document.querySelector('[data-tab="company"]')?.addEventListener('click', () => {
    // Init on first visit
    if (!window._companyInfoInited) {
      window._companyInfoInited = true;
      // Defer to next tick to allow tab switch
      setTimeout(initCompanyInfo, 50);
    }
  });
}

async function loadMdReviewDocs() {
  try {
    const data = await API.get('/api/documents/mdreview-docs');
    const sel = document.getElementById('mdreview-doc-select');
    const current = mdReviewState.docId;
    sel.innerHTML = '<option value="">请选择规范...</option>';
    for (const doc of data.documents || []) {
      const selected = doc.id === current ? 'selected' : '';
      sel.innerHTML += `<option value="${doc.id}" ${selected}>${escapeHtml((doc.code || '') + ' ' + (doc.title || ''))}</option>`;
    }
  } catch (e) {
    console.error('loadMdReviewDocs:', e);
  }
}

async function openMdReviewDocument(docId) {
  if (mdReviewState.dirty) {
    if (!confirm('当前文档有未保存的修改，切换后将丢失。继续吗？')) {
      document.getElementById('mdreview-doc-select').value = mdReviewState.docId || '';
      return;
    }
  }

  clearIdleTimer();
  mdReviewState.docId = docId;
  mdReviewState.currentPage = 1;
  mdReviewState.dirty = false;
  updateMdReviewHints();

  try {
    const [doc, mdData] = await Promise.all([
      API.get(`/api/documents/${docId}`),
      API.get(`/api/documents/${docId}/standards-md`),
    ]);
    mdReviewState.pageCount = doc.page_count || 0;
    mdReviewState.isTextDoc = !((doc.filename || '').toLowerCase().endsWith('.pdf'));
    const content = mdData.content_md || '';

    const editor = document.getElementById('mdreview-editor');
    editor.value = content;
    rebuildAnchors();
    renderPreview();

    document.getElementById('mdreview-main').style.display = 'flex';
    document.getElementById('mdreview-status').textContent =
      `${mdReviewState.pageCount} 页 · md ${content.length} 字符 · ${mdReviewState.anchors.length} 个页码锚点`;

    if (mdReviewState.anchors.length === 0 && mdReviewState.pageCount > 0) {
      showToast('该文档 md 中没有 <!-- page=N --> 锚点，左右滚动联动不可用（仍可正常编辑和翻页）', 'info');
    }

    renderImageStrip(content);
    renderMdReviewPage(1);
    syncLeftScrollToPage(1, false);
  } catch (e) {
    console.error('openMdReviewDocument:', e);
    showToast('加载失败: ' + (e.message || '未知错误'), 'error');
  }
}

function setEditMode(editing) {
  // 已废弃：现在预览和编辑同时显示，不再需要切换
  renderPreview();
}

function renderPreview() {
  const editor = document.getElementById('mdreview-editor');
  const preview = document.getElementById('mdreview-preview');
  if (!preview) return;
  let text = editor.value || '';
  // 把页码注释换成可定位的 span，渲染后可在 DOM 里按像素位置判定当前页。
  text = text.replace(/<!--\s*page\s*=\s*(\d+)\s*-->/g,
    (_, n) => `<span class="md-page-anchor" data-page="${n}"></span>`);
  if (typeof renderMarkdown === 'function') {
    preview.innerHTML = renderMarkdown(text, mdReviewState.docId);
  } else {
    preview.textContent = text;
  }
  if (typeof renderMathInElement !== 'undefined') {
    try {
      renderMathInElement(preview, {
        delimiters: [
          { left: '$$', right: '$$', display: true },
          { left: '$', right: '$', display: false },
          { left: '\\(', right: '\\)', display: false },
        ],
        throwOnError: false,
      });
    } catch (e) { /* ignore */ }
  }
}

function rebuildAnchors() {
  const editor = document.getElementById('mdreview-editor');
  const text = editor.value;
  const anchors = [];
  const re = /<!--\s*page\s*=\s*(\d+)\s*-->/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const before = text.substring(0, m.index);
    const lineIndex = before.split('\n').length - 1;
    anchors.push({ page: parseInt(m[1]), offset: m.index, lineIndex });
  }
  mdReviewState.anchors = anchors;
}

// ── 左侧图片流 ──
// 把单张图片改为可纵向滚动的页面流，支持预加载和平滑跟随。

let _isProgrammaticScroll = false;

function renderImageStrip(content) {
  const wrapper = document.getElementById('mdreview-image-wrapper');
  const total = mdReviewState.pageCount;

  wrapper.innerHTML = '';

  if (mdReviewState.isTextDoc) {
    // 纯文本文档：左边显示原始文本内容，删除 <!-- page=N --> 标记
    const textDiv = document.createElement('div');
    textDiv.className = 'mdreview-text-content';
    textDiv.textContent = (content || '').replace(/<!--\s*page\s*=\s*\d+\s*-->/g, '').trim();
    wrapper.appendChild(textDiv);
    return;
  }

  for (let i = 1; i <= total; i++) {
    const item = document.createElement('div');
    item.className = 'mdreview-strip-item';
    item.dataset.page = i;

    const label = document.createElement('div');
    label.className = 'mdreview-strip-label';
    label.textContent = `第 ${i} 页`;

    const img = document.createElement('img');
    img.dataset.page = i;
    img.alt = `第 ${i} 页`;

    item.appendChild(label);
    item.appendChild(img);
    wrapper.appendChild(item);
  }
}

function loadImageRange(centerPage) {
  if (mdReviewState.isTextDoc) return;
  const range = 2;
  const start = Math.max(1, centerPage - range);
  const end = Math.min(mdReviewState.pageCount, centerPage + range);

  for (let i = start; i <= end; i++) {
    const img = document.querySelector(`.mdreview-strip-item[data-page="${i}"] img`);
    if (img && !img.src) {
      img.src = `/api/documents/${mdReviewState.docId}/page/${i}?t=${Date.now()}`;
    }
  }
}

function highlightImagePage(pageNum) {
  if (mdReviewState.isTextDoc) return;
  document.querySelectorAll('.mdreview-strip-item').forEach(item => {
    item.classList.toggle('active', parseInt(item.dataset.page) === pageNum);
  });
}

function syncLeftScrollToPage(pageNum, smooth) {
  const wrapper = document.getElementById('mdreview-image-wrapper');
  const item = wrapper.querySelector(`.mdreview-strip-item[data-page="${pageNum}"]`);
  if (!item) return;

  const wrapperHeight = wrapper.clientHeight;
  const itemTop = item.offsetTop;
  const itemHeight = item.offsetHeight;
  const targetScroll = itemTop - wrapperHeight / 2 + itemHeight / 2;

  _isProgrammaticScroll = true;
  if (smooth) {
    wrapper.scrollTo({ top: Math.max(0, targetScroll), behavior: 'smooth' });
  } else {
    wrapper.scrollTop = Math.max(0, targetScroll);
  }
  requestAnimationFrame(() => { _isProgrammaticScroll = false; });
}

function onImageStripScroll() {
  if (mdReviewState.isTextDoc) {
    // 纯文本文档：左边滚动时同步高亮/页码（仅 1 页）
    if (mdReviewState.currentPage !== 1) {
      mdReviewState.currentPage = 1;
      updatePageNav(1);
    }
    return;
  }
  // 只更新当前页和高亮，预加载图片，不联动右边
  const closestPage = detectPageFromImageScroll();
  if (closestPage !== mdReviewState.currentPage) {
    mdReviewState.currentPage = closestPage;
    updatePageNav(closestPage);
    highlightImagePage(closestPage);
  }
  loadImageRange(closestPage);
}

function renderMdReviewPage(pageNum) {
  const total = mdReviewState.pageCount || 0;
  const clamped = Math.max(1, total > 0 ? Math.min(pageNum, total) : pageNum);
  mdReviewState.currentPage = clamped;

  document.getElementById('mdreview-page-info').textContent = `第 ${clamped} / ${total || '?'} 页`;
  document.getElementById('mdreview-page-prev').disabled = clamped <= 1;
  document.getElementById('mdreview-page-next').disabled = total > 0 && clamped >= total;

  highlightImagePage(clamped);
  loadImageRange(clamped);
}

function mdReviewPageNav(dir) {
  const next = mdReviewState.currentPage + dir;
  if (next < 1) return;
  if (mdReviewState.pageCount && next > mdReviewState.pageCount) return;
  syncEditorToPage(next);
  syncPreviewToPage(next);
  renderMdReviewPage(next);
  syncLeftScrollToPage(next, true);
}

let _syncRaf = null;

function detectPageFromScroll(el) {
  const anchors = mdReviewState.anchors;
  if (anchors.length === 0) return mdReviewState.currentPage;

  const midPixel = el.getBoundingClientRect().top + el.clientHeight / 2;
  let pickedPage = anchors[0].page;

  if (el.id === 'mdreview-preview') {
    const spans = el.querySelectorAll('.md-page-anchor');
    if (spans.length === 0) return mdReviewState.currentPage;
    for (const span of spans) {
      let ref = span;
      let el2 = span.nextElementSibling;
      while (el2 && el2.offsetHeight === 0) {
        el2 = el2.nextElementSibling;
      }
      if (el2) ref = el2;
      const top = ref.getBoundingClientRect().top;
      if (top <= midPixel) pickedPage = parseInt(span.dataset.page);
      else break;
    }
  } else {
    const totalChars = Math.max(1, el.value.length);
    const midChar = (el.scrollTop + el.clientHeight / 2) / Math.max(1, el.scrollHeight) * totalChars;
    for (const a of anchors) {
      if (a.offset <= midChar) pickedPage = a.page;
      else break;
    }
  }

  return pickedPage;
}

function detectPageFromImageScroll() {
  const wrapper = document.getElementById('mdreview-image-wrapper');
  const midY = wrapper.scrollTop + wrapper.clientHeight / 2;
  const items = wrapper.querySelectorAll('.mdreview-strip-item');
  let closestPage = mdReviewState.currentPage;
  let closestDist = Infinity;

  for (const item of items) {
    const itemMid = item.offsetTop + item.offsetHeight / 2;
    const dist = Math.abs(itemMid - midY);
    if (dist < closestDist) {
      closestDist = dist;
      closestPage = parseInt(item.dataset.page);
    }
  }

  return closestPage;
}

function updatePageNav(pageNum) {
  const total = mdReviewState.pageCount || 0;
  const clamped = Math.max(1, total > 0 ? Math.min(pageNum, total) : pageNum);

  document.getElementById('mdreview-page-info').textContent = `第 ${clamped} / ${total || '?'} 页`;
  document.getElementById('mdreview-page-prev').disabled = clamped <= 1;
  document.getElementById('mdreview-page-next').disabled = total > 0 && clamped >= total;
}

// 获取指定页在右边的参考位置。
// 预览态：用 span 后面第一个可见元素的 DOM 像素位置（相对于容器内容顶部）。
// 编辑态：用字符偏移量（anchor.offset）。
function getRightAnchorPosition(el, pageNum) {
  if (el.id === 'mdreview-preview') {
    const span = el.querySelector(`.md-page-anchor[data-page="${pageNum}"]`);
    if (span) {
      let ref = span;
      let el2 = span.nextElementSibling;
      while (el2 && el2.offsetHeight === 0) {
        el2 = el2.nextElementSibling;
      }
      if (el2) ref = el2;
      return ref.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop;
    }
    return 0;
  }
  const anchor = mdReviewState.anchors.find(a => a.page === pageNum);
  return anchor ? anchor.offset : 0;
}

// 获取指定页在左边的像素位置（取 item 中线）
function getLeftAnchorPosition(pageNum) {
  const wrapper = document.getElementById('mdreview-image-wrapper');
  const item = wrapper.querySelector(`.mdreview-strip-item[data-page="${pageNum}"]`);
  if (!item) return 0;
  return item.offsetTop + item.offsetHeight / 2;
}

// 右边滚动 → 同步左边图片流：在两个锚点之间线性插值。
function syncLeftToRightScroll(rightEl) {
  const wrapper = document.getElementById('mdreview-image-wrapper');
  const anchors = mdReviewState.anchors;

  if (anchors.length === 0) {
    const ratio = rightEl.scrollTop / Math.max(1, rightEl.scrollHeight);
    wrapper.scrollTop = ratio * wrapper.scrollHeight;
    return;
  }

  let ratio = 0;
  let leftIdx = 0;

  if (rightEl.id === 'mdreview-preview') {
    // 预览态：像素空间插值
    const scrollMid = rightEl.scrollTop + rightEl.clientHeight / 2;
    for (let i = 0; i < anchors.length - 1; i++) {
      const pos1 = getRightAnchorPosition(rightEl, anchors[i].page);
      const pos2 = getRightAnchorPosition(rightEl, anchors[i + 1].page);
      if (pos1 <= scrollMid && scrollMid < pos2) {
        leftIdx = i;
        ratio = (scrollMid - pos1) / (pos2 - pos1);
        break;
      }
    }
  } else {
    // 编辑态：先把像素映射到字符偏移量，再在字符空间插值
    const totalChars = Math.max(1, rightEl.value.length);
    const midChar = (rightEl.scrollTop + rightEl.clientHeight / 2) / Math.max(1, rightEl.scrollHeight) * totalChars;
    for (let i = 0; i < anchors.length - 1; i++) {
      if (anchors[i].offset <= midChar && midChar < anchors[i + 1].offset) {
        leftIdx = i;
        ratio = (midChar - anchors[i].offset) / (anchors[i + 1].offset - anchors[i].offset);
        break;
      }
    }
  }

  const left1 = getLeftAnchorPosition(anchors[leftIdx].page);
  const left2 = getLeftAnchorPosition(anchors[Math.min(leftIdx + 1, anchors.length - 1)].page);
  const target = left1 + ratio * (left2 - left1) - wrapper.clientHeight / 2;
  wrapper.scrollTop = Math.max(0, target);
}

// 左边滚动 → 同步编辑区：在两个锚点之间线性插值（字符偏移量空间）。
function syncRightToLeftScroll() {
  const wrapper = document.getElementById('mdreview-image-wrapper');
  const editor = document.getElementById('mdreview-editor');
  const anchors = mdReviewState.anchors;

  if (anchors.length === 0) {
    const ratio = wrapper.scrollTop / Math.max(1, wrapper.scrollHeight);
    editor.scrollTop = ratio * editor.scrollHeight;
    return;
  }

  // 左边：在像素空间找到当前位置所在的两个锚点之间
  const scrollMid = wrapper.scrollTop + wrapper.clientHeight / 2;
  let ratio = 0;
  let leftIdx = 0;

  for (let i = 0; i < anchors.length - 1; i++) {
    const pos1 = getLeftAnchorPosition(anchors[i].page);
    const pos2 = getLeftAnchorPosition(anchors[i + 1].page);
    if (pos1 <= scrollMid && scrollMid < pos2) {
      leftIdx = i;
      ratio = (scrollMid - pos1) / (pos2 - pos1);
      break;
    }
  }

  // 字符偏移量空间插值
  const c1 = anchors[leftIdx].offset;
  const c2 = anchors[Math.min(leftIdx + 1, anchors.length - 1)].offset;
  const midChar = c1 + ratio * (c2 - c1);
  const totalChars = Math.max(1, editor.value.length);
  const targetScroll = (midChar / totalChars) * editor.scrollHeight - editor.clientHeight / 2;
  editor.scrollTop = Math.max(0, targetScroll);
}

function onImageWheel(e) {
  if (e.ctrlKey) return;
  e.preventDefault();
  const dir = e.deltaY > 0 ? 1 : -1;
  mdReviewPageNav(dir);
}

function onContentScroll(el) {
  // 独立滚动，不联动
  return;
}

// 预览滚动 → 同步编辑区：在两个锚点之间线性插值（预览像素空间 → 编辑字符空间）。
function syncEditorFromPreview(preview) {
  const editor = document.getElementById('mdreview-editor');
  const anchors = mdReviewState.anchors;
  if (anchors.length === 0) return;

  const scrollMid = preview.scrollTop + preview.clientHeight / 2;
  let ratio = 0;
  let idx = 0;

  for (let i = 0; i < anchors.length - 1; i++) {
    const pos1 = getRightAnchorPosition(preview, anchors[i].page);
    const pos2 = getRightAnchorPosition(preview, anchors[i + 1].page);
    if (pos1 <= scrollMid && scrollMid < pos2) {
      idx = i;
      ratio = (scrollMid - pos1) / (pos2 - pos1);
      break;
    }
  }

  const c1 = anchors[idx].offset;
  const c2 = anchors[Math.min(idx + 1, anchors.length - 1)].offset;
  const midChar = c1 + ratio * (c2 - c1);
  const totalChars = Math.max(1, editor.value.length);
  const target = (midChar / totalChars) * editor.scrollHeight - editor.clientHeight / 2;
  editor.scrollTop = Math.max(0, target);
}

// 编辑区滚动 → 同步预览：在两个锚点之间线性插值（编辑字符空间 → 预览像素空间）。
function syncPreviewFromEditor(editor) {
  const preview = document.getElementById('mdreview-preview');
  const anchors = mdReviewState.anchors;
  if (anchors.length === 0) return;

  const totalChars = Math.max(1, editor.value.length);
  const midChar = (editor.scrollTop + editor.clientHeight / 2) / Math.max(1, editor.scrollHeight) * totalChars;
  let ratio = 0;
  let idx = 0;

  for (let i = 0; i < anchors.length - 1; i++) {
    if (anchors[i].offset <= midChar && midChar < anchors[i + 1].offset) {
      idx = i;
      ratio = (midChar - anchors[i].offset) / (anchors[i + 1].offset - anchors[i].offset);
      break;
    }
  }

  const pos1 = getRightAnchorPosition(preview, anchors[idx].page);
  const pos2 = getRightAnchorPosition(preview, anchors[Math.min(idx + 1, anchors.length - 1)].page);
  const target = pos1 + ratio * (pos2 - pos1) - preview.clientHeight / 2;
  preview.scrollTop = Math.max(0, target);
}

// 显式翻页：跳转到指定锚点（用于按钮）
function syncEditorToPage(pageNum) {
  const anchors = mdReviewState.anchors;
  if (anchors.length === 0) return;

  let targetIdx = -1;
  for (let i = 0; i < anchors.length; i++) {
    const a = anchors[i];
    if (a.page === pageNum) { targetIdx = i; break; }
    if (a.page < pageNum) targetIdx = i;
  }
  if (targetIdx < 0) targetIdx = 0;
  const target = anchors[targetIdx];

  const editor = document.getElementById('mdreview-editor');
  const totalChars = Math.max(1, editor.value.length);
  const charPos = (target.offset / totalChars) * editor.scrollHeight;
  editor.scrollTop = Math.max(0, charPos - editor.clientHeight / 2);
}

function syncPreviewToPage(pageNum) {
  const anchors = mdReviewState.anchors;
  if (anchors.length === 0) return;

  let targetIdx = -1;
  for (let i = 0; i < anchors.length; i++) {
    const a = anchors[i];
    if (a.page === pageNum) { targetIdx = i; break; }
    if (a.page < pageNum) targetIdx = i;
  }
  if (targetIdx < 0) targetIdx = 0;
  const target = anchors[targetIdx];
  const nextAnchor = anchors[targetIdx + 1];

  const preview = document.getElementById('mdreview-preview');
  const span = preview.querySelector(`.md-page-anchor[data-page="${target.page}"]`);
  if (span) {
    let ref = span;
    let el2 = span.nextElementSibling;
    while (el2 && el2.offsetHeight === 0) el2 = el2.nextElementSibling;
    if (el2) ref = el2;
    const previewRect = preview.getBoundingClientRect();
    const refTop = ref.getBoundingClientRect().top - previewRect.top + preview.scrollTop;
    let endTop;
    if (nextAnchor) {
      const nextSpan = preview.querySelector(`.md-page-anchor[data-page="${nextAnchor.page}"]`);
      if (nextSpan) {
        let nextRef = nextSpan;
        let n2 = nextSpan.nextElementSibling;
        while (n2 && n2.offsetHeight === 0) n2 = n2.nextElementSibling;
        if (n2) nextRef = n2;
        endTop = nextRef.getBoundingClientRect().top - previewRect.top + preview.scrollTop;
      } else {
        endTop = preview.scrollHeight;
      }
    } else {
      endTop = preview.scrollHeight;
    }
    const midPixel = Math.min((refTop + endTop) / 2, refTop + preview.clientHeight / 2);
    preview.scrollTop = Math.max(0, midPixel - preview.clientHeight / 2);
  }
}

function mdInsert(before, placeholder, after) {
  const ta = document.getElementById('mdreview-editor');
  if (!ta) return;
  const start = ta.selectionStart;
  const end = ta.selectionEnd;
  const selected = ta.value.substring(start, end) || placeholder || '';
  const insertion = before + selected + (after || '');
  ta.value = ta.value.substring(0, start) + insertion + ta.value.substring(end);
  const caretStart = start + before.length;
  ta.selectionStart = caretStart;
  ta.selectionEnd = caretStart + selected.length;
  ta.focus();
  ta.dispatchEvent(new Event('input', { bubbles: true }));
}

function updateMdReviewHints() {
  document.getElementById('mdreview-unsaved-hint').style.display = mdReviewState.dirty ? 'inline' : 'none';
  document.getElementById('mdreview-saving-hint').style.display = mdReviewState.saving ? 'inline' : 'none';
}

function clearIdleTimer() {
  if (mdReviewState.idleTimer) {
    clearTimeout(mdReviewState.idleTimer);
    mdReviewState.idleTimer = null;
  }
}

function resetIdleTimer() {
  clearIdleTimer();
  mdReviewState.idleTimer = setTimeout(() => {
    if (mdReviewState.dirty && !mdReviewState.saving) {
      saveMdReview({ silent: true });
    }
  }, 60_000);
}

async function saveMdReview(opts = {}) {
  if (!mdReviewState.docId) return;
  if (mdReviewState.saving) return;
  const editor = document.getElementById('mdreview-editor');
  const content = editor.value;

  mdReviewState.saving = true;
  updateMdReviewHints();
  try {
    await API.put(`/api/documents/${mdReviewState.docId}/md`, { content_md: content });
    mdReviewState.dirty = false;
    if (!opts.silent) showToast('已保存', 'success');
  } catch (e) {
    showToast('保存失败: ' + (e.message || '未知错误'), 'error');
  } finally {
    mdReviewState.saving = false;
    updateMdReviewHints();
  }
}

async function rebuildMdReviewIndex() {
  if (!mdReviewState.docId) {
    showToast('请先选择规范', 'error');
    return;
  }
  if (mdReviewState.dirty) {
    if (!confirm('当前 md 有未保存的修改，重建会基于已保存的内容。先保存再重建？')) return;
    await saveMdReview({ silent: true });
  }
  if (!confirm('将按 Markdown 标题重新拆分章节并重建向量索引，操作不可撤销。确定继续？')) return;

  const btn = document.getElementById('mdreview-rebuild');
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = '重建中...';
  try {
    const res = await API.post(`/api/documents/${mdReviewState.docId}/structure`);
    showToast(res.message || '重建完成', 'success');
    loadDocuments();
  } catch (e) {
    showToast('重建失败: ' + (e.message || '未知错误'), 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

/* ── Figure Browser ── */

let _figureBrowserTarget = null;

function openFigureBrowser(docId, targetTextareaId) {
    _figureBrowserTarget = document.getElementById(targetTextareaId);
    if (!_figureBrowserTarget) return;

    const overlay = document.getElementById('figure-browser-overlay');
    const grid = document.getElementById('figure-browser-grid');
    const empty = document.getElementById('figure-browser-empty');
    grid.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:32px;color:var(--text-muted)">加载中...</div>';
    empty.style.display = 'none';
    overlay.style.display = 'flex';

    API.get(`/api/documents/${docId}/figures`).then(figures => {
        grid.innerHTML = '';
        if (!figures || figures.length === 0) {
            empty.style.display = 'block';
            return;
        }
        for (const fig of figures) {
            const typeLabels = { table: '表格', figure: '图片', equation: '公式' };
            const label = typeLabels[fig.figure_type] || fig.figure_type || '图片';
            const caption = fig.caption ? (fig.caption.length > 30 ? fig.caption.slice(0, 30) + '…' : fig.caption) : `第${fig.page_number}页${label}`;
            const item = document.createElement('div');
            item.className = 'figure-browser-item';
            item.innerHTML = `<img src="${fig.image_url}" alt="${escapeHtml(caption)}" loading="lazy"><div class="figure-browser-caption">P${fig.page_number} ${escapeHtml(caption)}</div>`;
            item.addEventListener('click', () => insertFigureRef(fig.id));
            grid.appendChild(item);
        }
    }).catch(err => {
        grid.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:32px;color:var(--danger)">加载失败: ' + escapeHtml(err.message) + '</div>';
    });
}

function closeFigureBrowser() {
    document.getElementById('figure-browser-overlay').style.display = 'none';
    _figureBrowserTarget = null;
}

function insertFigureRef(figureId) {
    if (!_figureBrowserTarget) return;
    const ref = `![figure](figure://${figureId})`;
    const ta = _figureBrowserTarget;
    if (ta.selectionStart !== undefined) {
        const start = ta.selectionStart;
        const end = ta.selectionEnd;
        ta.value = ta.value.substring(0, start) + ref + ta.value.substring(end);
        ta.selectionStart = ta.selectionEnd = start + ref.length;
    } else {
        ta.value += ref;
    }
    ta.focus();
    closeFigureBrowser();
    showToast('已插入图片引用', 'info');
}

/* ── Table Editor ── */

let _tableEditorState = {
    rows: [],
    targetTextareaId: null,
    selectionStart: 0,
    selectionEnd: 0,
    activeRow: -1,
    activeCol: -1,
    merges: [],
    isHtmlInput: false,
};

function parseMarkdownTable(text) {
    const trimmed = text.trim();
    if (trimmed.includes('<table')) {
        return parseHtmlTable(trimmed);
    }
    const lines = trimmed.split('\n');
    const rows = [];
    for (const line of lines) {
        const lineTrimmed = line.trim();
        if (!lineTrimmed.startsWith('|')) continue;
        if (/^\|?\s*:?-+:?\s*(\|.*)?$/.test(lineTrimmed)) continue;
        const cells = lineTrimmed.split('|').map(c => c.trim()).filter(c => c !== '');
        if (cells.length > 0) rows.push(cells);
    }
    return rows;
}

function parseHtmlTable(html) {
    const rows = [];
    const trRegex = /<tr[^>]*>([\s\S]*?)<\/tr>/gi;
    let trMatch;
    while ((trMatch = trRegex.exec(html)) !== null) {
        const trContent = trMatch[1];
        const cells = [];
        const cellRegex = /<t[hd][^>]*>([\s\S]*?)<\/t[hd]>/gi;
        let cellMatch;
        while ((cellMatch = cellRegex.exec(trContent)) !== null) {
            let text = cellMatch[1].replace(/<[^>]+>/g, '').trim();
            cells.push(text);
        }
        if (cells.length > 0) rows.push(cells);
    }
    return rows;
}

function generateMarkdownTable(rows) {
    if (rows.length === 0) return '';
    const colCount = Math.max(...rows.map(r => r.length));
    const padded = rows.map(r => {
        const copy = r.slice();
        while (copy.length < colCount) copy.push('');
        return copy;
    });
    let md = '';
    for (let i = 0; i < padded.length; i++) {
        md += '| ' + padded[i].join(' | ') + ' |\n';
        if (i === 0) {
            md += '| ' + Array(colCount).fill('---').join(' | ') + ' |\n';
        }
    }
    return md;
}

function generateHtmlTable(rows, merges) {
    if (rows.length === 0) return '';
    const colCount = Math.max(...rows.map(r => r.length));
    const mergeMap = [];
    for (let i = 0; i < rows.length; i++) {
        mergeMap[i] = [];
        for (let j = 0; j < colCount; j++) {
            mergeMap[i][j] = { isStart: false, isCovered: false, merge: null };
        }
    }
    for (const m of merges) {
        mergeMap[m.row][m.col] = { isStart: true, isCovered: false, merge: m };
        for (let i = m.row; i < m.row + m.rowSpan && i < rows.length; i++) {
            for (let j = m.col; j < m.col + m.colSpan && j < colCount; j++) {
                if (i === m.row && j === m.col) continue;
                if (mergeMap[i] && mergeMap[i][j]) {
                    mergeMap[i][j] = { isStart: false, isCovered: true, merge: m };
                }
            }
        }
    }
    let html = '<table>\n';
    for (let i = 0; i < rows.length; i++) {
        html += '  <tr>\n';
        for (let j = 0; j < colCount; j++) {
            const cellInfo = mergeMap[i]?.[j];
            if (!cellInfo || cellInfo.isCovered) continue;
            let attrs = '';
            if (cellInfo.isStart) {
                if (cellInfo.merge.colSpan > 1) attrs += ` colspan="${cellInfo.merge.colSpan}"`;
                if (cellInfo.merge.rowSpan > 1) attrs += ` rowspan="${cellInfo.merge.rowSpan}"`;
            }
            const tag = i === 0 ? 'th' : 'td';
            const content = escapeHtml(rows[i][j] || '');
            html += `    <${tag}${attrs}>${content}</${tag}>\n`;
        }
        html += '  </tr>\n';
    }
    html += '</table>';
    return html;
}

function isCellMerged(row, col) {
    const merges = _tableEditorState.merges || [];
    for (const m of merges) {
        if (row >= m.row && row < m.row + m.rowSpan &&
            col >= m.col && col < m.col + m.colSpan) {
            return true;
        }
    }
    return false;
}

function focusCell(row, col) {
    const input = document.querySelector(`#table-editor-grid input[data-row="${row}"][data-col="${col}"]`);
    if (input) {
        input.focus();
        _tableEditorState.activeRow = row;
        _tableEditorState.activeCol = col;
    }
}

function openTableEditor(textareaId) {
    const ta = document.getElementById(textareaId);
    if (!ta) return;

    const selected = ta.value.substring(ta.selectionStart, ta.selectionEnd).trim();
    let rows = [];
    let isHtml = false;
    if (selected && (selected.includes('|') || selected.includes('<table'))) {
        rows = parseMarkdownTable(selected);
        isHtml = selected.includes('<table');
    }
    if (rows.length === 0) {
        rows = [['', '', ''], ['', '', '']];
    }

    _tableEditorState = {
        rows: rows,
        targetTextareaId: textareaId,
        selectionStart: ta.selectionStart,
        selectionEnd: ta.selectionEnd,
        activeRow: -1,
        activeCol: -1,
        merges: [],
        isHtmlInput: isHtml,
    };

    renderTableEditorGrid();
    bindTableEditorActions();
    document.getElementById('table-editor-overlay').style.display = 'flex';
}

function renderTableEditorGrid() {
    const container = document.getElementById('table-editor-grid');
    const rows = _tableEditorState.rows;
    const merges = _tableEditorState.merges || [];

    if (rows.length === 0) {
        container.innerHTML = '<p style="text-align:center;color:var(--text-muted);padding:16px">空表格</p>';
        return;
    }

    const colCount = Math.max(...rows.map(r => r.length));

    // Build merge lookup map
    const mergeMap = [];
    for (let i = 0; i < rows.length; i++) {
        mergeMap[i] = [];
        for (let j = 0; j < colCount; j++) {
            mergeMap[i][j] = { isStart: false, isCovered: false, merge: null };
        }
    }
    for (const m of merges) {
        mergeMap[m.row][m.col] = { isStart: true, isCovered: false, merge: m };
        for (let i = m.row; i < m.row + m.rowSpan && i < rows.length; i++) {
            for (let j = m.col; j < m.col + m.colSpan && j < colCount; j++) {
                if (i === m.row && j === m.col) continue;
                if (mergeMap[i] && mergeMap[i][j]) {
                    mergeMap[i][j] = { isStart: false, isCovered: true, merge: m };
                }
            }
        }
    }

    let html = '<table style="width:100%;border-collapse:collapse">';
    for (let i = 0; i < rows.length; i++) {
        html += '<tr>';
        for (let j = 0; j < colCount; j++) {
            const cellInfo = mergeMap[i]?.[j];
            if (!cellInfo || cellInfo.isCovered) continue;

            const val = escapeHtml(rows[i][j] || '');
            const isMerged = cellInfo.isStart;
            const borderStyle = isMerged
                ? 'border:2px solid var(--accent)'
                : 'border:1px solid var(--border)';

            let tdAttrs = '';
            if (isMerged) {
                if (cellInfo.merge.colSpan > 1) tdAttrs += ` colspan="${cellInfo.merge.colSpan}"`;
                if (cellInfo.merge.rowSpan > 1) tdAttrs += ` rowspan="${cellInfo.merge.rowSpan}"`;
            }

            html += `<td style="padding:0;${borderStyle};min-width:80px"${tdAttrs}>
                <input type="text" data-row="${i}" data-col="${j}" value="${val}"
                    onfocus="_tableEditorState.activeRow=${i};_tableEditorState.activeCol=${j};"
                    style="width:100%;padding:8px 10px;border:none;background:var(--bg);color:var(--text-primary);font-size:14px;font-family:var(--font-body);outline:none">
            </td>`;
        }
        html += '</tr>';
    }
    html += '</table>';
    container.innerHTML = html;

    // Focus active cell or first input
    const { activeRow, activeCol } = _tableEditorState;
    if (activeRow >= 0 && activeCol >= 0) {
        const inp = container.querySelector(`input[data-row="${activeRow}"][data-col="${activeCol}"]`);
        if (inp) inp.focus();
        else container.querySelector('input')?.focus();
    } else {
        container.querySelector('input')?.focus();
    }
}

function collectTableEditorData() {
    const rows = _tableEditorState.rows;
    const inputs = document.querySelectorAll('#table-editor-grid input');
    inputs.forEach(inp => {
        const r = parseInt(inp.dataset.row);
        const c = parseInt(inp.dataset.col);
        if (!rows[r]) rows[r] = [];
        rows[r][c] = inp.value;
    });
}

function bindTableEditorActions() {
    const addRowBtn = document.getElementById('table-add-row');
    const addColBtn = document.getElementById('table-add-col');
    const delRowBtn = document.getElementById('table-del-row');
    const delColBtn = document.getElementById('table-del-col');
    const mergeRightBtn = document.getElementById('table-merge-right');
    const mergeDownBtn = document.getElementById('table-merge-down');
    const splitBtn = document.getElementById('table-split');
    const confirmBtn = document.getElementById('table-confirm');

    const cloneAndReplace = (btn, handler) => {
        if (!btn) return;
        const newBtn = btn.cloneNode(true);
        btn.parentNode.replaceChild(newBtn, btn);
        newBtn.addEventListener('click', handler);
    };

    // +行: 在光标所在行下方插入
    cloneAndReplace(addRowBtn, () => {
        collectTableEditorData();
        const { rows, activeRow } = _tableEditorState;
        const colCount = rows.length > 0 ? Math.max(...rows.map(r => r.length)) : 3;
        const insertIndex = (activeRow >= 0 && activeRow < rows.length) ? activeRow + 1 : rows.length;
        rows.splice(insertIndex, 0, Array(colCount).fill(''));
        _tableEditorState.activeRow = insertIndex;
        renderTableEditorGrid();
    });

    // +列: 在光标所在列右边插入
    cloneAndReplace(addColBtn, () => {
        collectTableEditorData();
        const { rows, activeCol } = _tableEditorState;
        const colCount = rows[0]?.length || 0;
        const insertIndex = (activeCol >= 0 && activeCol < colCount) ? activeCol + 1 : colCount;
        for (const row of rows) {
            row.splice(insertIndex, 0, '');
        }
        _tableEditorState.activeCol = insertIndex;
        renderTableEditorGrid();
    });

    // -行: 删除光标所在行
    cloneAndReplace(delRowBtn, () => {
        collectTableEditorData();
        const { rows, activeRow } = _tableEditorState;
        if (rows.length <= 1) {
            showToast('至少保留一行', 'error');
            return;
        }
        const deleteIndex = (activeRow >= 0 && activeRow < rows.length) ? activeRow : rows.length - 1;
        rows.splice(deleteIndex, 1);
        // Remove merges that reference deleted row
        _tableEditorState.merges = _tableEditorState.merges.filter(m =>
            deleteIndex < m.row || deleteIndex >= m.row + m.rowSpan
        );
        // Adjust merge row positions
        for (const m of _tableEditorState.merges) {
            if (m.row > deleteIndex) m.row--;
        }
        _tableEditorState.activeRow = Math.min(deleteIndex, rows.length - 1);
        renderTableEditorGrid();
    });

    // -列: 删除光标所在列
    cloneAndReplace(delColBtn, () => {
        collectTableEditorData();
        const { rows, activeCol } = _tableEditorState;
        const colCount = rows[0]?.length || 0;
        if (colCount <= 1) {
            showToast('至少保留一列', 'error');
            return;
        }
        const deleteIndex = (activeCol >= 0 && activeCol < colCount) ? activeCol : colCount - 1;
        for (const row of rows) {
            row.splice(deleteIndex, 1);
        }
        // Remove merges that reference deleted column
        _tableEditorState.merges = _tableEditorState.merges.filter(m =>
            deleteIndex < m.col || deleteIndex >= m.col + m.colSpan
        );
        // Adjust merge column positions
        for (const m of _tableEditorState.merges) {
            if (m.col > deleteIndex) m.col--;
        }
        _tableEditorState.activeCol = Math.min(deleteIndex, colCount - 2);
        renderTableEditorGrid();
    });

    // 向右合并
    cloneAndReplace(mergeRightBtn, () => {
        collectTableEditorData();
        const { rows, activeRow, activeCol, merges } = _tableEditorState;
        if (activeRow < 0 || activeCol < 0) {
            showToast('请先点击选择一个单元格', 'error');
            return;
        }
        const colCount = rows[0]?.length || 0;
        if (activeCol >= colCount - 1) {
            showToast('当前单元格已在最右列，无法向右合并', 'error');
            return;
        }
        if (isCellMerged(activeRow, activeCol + 1)) {
            showToast('右侧单元格已被合并，无法合并', 'error');
            return;
        }
        const existing = merges.find(m => m.row === activeRow && m.col === activeCol);
        if (existing) {
            existing.colSpan++;
        } else {
            merges.push({ row: activeRow, col: activeCol, colSpan: 2, rowSpan: 1 });
        }
        renderTableEditorGrid();
    });

    // 向下合并
    cloneAndReplace(mergeDownBtn, () => {
        collectTableEditorData();
        const { rows, activeRow, activeCol, merges } = _tableEditorState;
        if (activeRow < 0 || activeCol < 0) {
            showToast('请先点击选择一个单元格', 'error');
            return;
        }
        if (activeRow >= rows.length - 1) {
            showToast('当前单元格已在最底行，无法向下合并', 'error');
            return;
        }
        if (isCellMerged(activeRow + 1, activeCol)) {
            showToast('下方单元格已被合并，无法合并', 'error');
            return;
        }
        const existing = merges.find(m => m.row === activeRow && m.col === activeCol);
        if (existing) {
            existing.rowSpan++;
        } else {
            merges.push({ row: activeRow, col: activeCol, colSpan: 1, rowSpan: 2 });
        }
        renderTableEditorGrid();
    });

    // 拆分
    cloneAndReplace(splitBtn, () => {
        collectTableEditorData();
        const { activeRow, activeCol, merges } = _tableEditorState;
        if (activeRow < 0 || activeCol < 0) {
            showToast('请先点击选择一个单元格', 'error');
            return;
        }
        const idx = merges.findIndex(m => m.row === activeRow && m.col === activeCol);
        if (idx < 0) {
            showToast('当前单元格未被合并', 'error');
            return;
        }
        merges.splice(idx, 1);
        renderTableEditorGrid();
    });

    // 确定
    cloneAndReplace(confirmBtn, () => {
        collectTableEditorData();
        _tableEditorState.rows = _tableEditorState.rows.filter(r => r.some(c => c.trim() !== ''));
        if (_tableEditorState.rows.length === 0) {
            closeTableEditor();
            return;
        }

        const output = generateHtmlTable(_tableEditorState.rows, _tableEditorState.merges);

        const ta = document.getElementById(_tableEditorState.targetTextareaId);
        if (!ta) { closeTableEditor(); return; }

        const hasSelection = _tableEditorState.selectionStart !== _tableEditorState.selectionEnd;
        if (hasSelection) {
            ta.value = ta.value.substring(0, _tableEditorState.selectionStart) + output + ta.value.substring(_tableEditorState.selectionEnd);
            ta.selectionStart = ta.selectionEnd = _tableEditorState.selectionStart + output.length;
        } else {
            const start = ta.selectionStart;
            ta.value = ta.value.substring(0, start) + output + ta.value.substring(start);
            ta.selectionStart = ta.selectionEnd = start + output.length;
        }
        ta.focus();
        ta.dispatchEvent(new Event('input', { bubbles: true }));
        closeTableEditor();
        showToast('表格已插入', 'success');
    });
}

function closeTableEditor() {
    document.getElementById('table-editor-overlay').style.display = 'none';
    _tableEditorState = {
        rows: [],
        targetTextareaId: null,
        selectionStart: 0,
        selectionEnd: 0,
        activeRow: -1,
        activeCol: -1,
        merges: [],
        isHtmlInput: false,
    };
}

// ═══════════════════════════════════════════
// TAB SWITCHING
// ═══════════════════════════════════════════

function switchMainTab(tab) {
  document.querySelectorAll('.tab-bar-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === tab);
  });
  document.querySelectorAll('.tab-content-section').forEach(section => {
    section.style.display = section.id === 'tab-' + tab ? '' : 'none';
  });
  // Only initialize chat on first visit; preserve state on return from other tabs
  if (tab === 'writing' && !_wbInitialized) {
    initChat();
  }
  if (tab === 'bid' && !_bidInitialized) {
    initBidPage();
  }
}

// ═══════════════════════════════════════════
// WRITING WORKBENCH — Guided Chat
// ═══════════════════════════════════════════

let wbCurrentSessionId = null;
let wbCurrentState = 'chatting'; // chatting | outline | draft
let wbCurrentOutline = [];
let wbHasDraft = false;
let _wbInitialized = false;

function showLoading(text) {
  const overlay = document.getElementById('wb-loading-overlay');
  if (overlay) {
    document.getElementById('wb-loading-text').textContent = text;
    overlay.style.display = 'flex';
  }
}

function hideLoading() {
  const overlay = document.getElementById('wb-loading-overlay');
  if (overlay) overlay.style.display = 'none';
}

// ── Chat Interface ──

function initChat() {
  const messagesEl = document.getElementById('chat-messages');
  if (!messagesEl) return;
  messagesEl.innerHTML = '';
  wbCurrentSessionId = null;
  wbCurrentState = 'chatting';
  wbCurrentOutline = [];
  wbHasDraft = false;
  _wbInitialized = true;
  const outlineCard = document.getElementById('outline-card');
  if (outlineCard) outlineCard.style.display = 'none';
  const chatView = document.getElementById('chat-view');
  if (chatView) chatView.style.display = 'flex';
  const draftView = document.getElementById('draft-view');
  if (draftView) draftView.style.display = 'none';

  // Show welcome message
  appendMessage('assistant', '你好，我是你的公文写作助手。今天想写什么材料？简单描述一下就好。\n\n我会逐步问你几个问题（文种、主题、用途等），然后帮你生成提纲和完整文稿。');

  // Set initial textarea height now that it's visible
  autoResizeChatInput();
}

function appendMessage(role, text) {
  const messagesEl = document.getElementById('chat-messages');
  if (!messagesEl) return;
  const div = document.createElement('div');
  div.className = `chat-message ${role}`;
  const avatar = role === 'user' ? '我' : 'AI';
  div.innerHTML = `
    <div class="chat-avatar">${escapeHtml(avatar)}</div>
    <div class="chat-bubble">${escapeHtml(text).replace(/\n/g, '<br>')}</div>
  `;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function appendLoading() {
  const messagesEl = document.getElementById('chat-messages');
  if (!messagesEl) return;
  const div = document.createElement('div');
  div.className = 'chat-message assistant';
  div.id = 'chat-loading';
  div.innerHTML = `
    <div class="chat-avatar">AI</div>
    <div class="chat-bubble">
      <span class="loading-dots">思考中<span>.</span><span>.</span><span>.</span></span>
    </div>
  `;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function removeLoading() {
  const el = document.getElementById('chat-loading');
  if (el) el.remove();
}

async function sendChatMessage() {
  const input = document.getElementById('chat-input');
  if (!input) return;
  const text = input.value.trim();
  if (!text) return;

  const btn = document.getElementById('chat-send-btn');
  if (btn) btn.disabled = true;

  appendMessage('user', text);
  input.value = '';
  input.style.height = 'auto';
  appendLoading();

  try {
    const payload = { message: text };
    if (wbCurrentSessionId) payload.session_id = wbCurrentSessionId;

    const data = await API.request('POST', '/api/writing/chat', payload);

    removeLoading();
    wbCurrentSessionId = data.session_id;
    appendMessage('assistant', data.reply);

    if (data.state === 'outline' && data.outline && data.outline.length > 0) {
      wbCurrentState = 'outline';
      wbCurrentOutline = data.outline;
      showOutlineCard(data.outline);
    }
  } catch (e) {
    removeLoading();
    appendMessage('assistant', '抱歉，处理出错了，请重试。');
    showToast('发送失败: ' + e.message, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

// Auto-resize textarea and Enter key handler
function autoResizeChatInput() {
  const el = document.getElementById('chat-input');
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = Math.min(el.scrollHeight, 120) + 'px';
}

document.addEventListener('DOMContentLoaded', function() {
  const chatInput = document.getElementById('chat-input');
  if (chatInput) {
    chatInput.addEventListener('input', autoResizeChatInput);
    chatInput.addEventListener('keydown', function(e) {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendChatMessage();
      }
    });
  }
});

// ── Outline Card ──

function showOutlineCard(outline) {
  const card = document.getElementById('outline-card');
  const itemsEl = document.getElementById('outline-items');
  if (!card || !itemsEl) return;
  itemsEl.innerHTML = '';

  outline.forEach((item, i) => {
    const div = document.createElement('div');
    div.className = 'outline-item';
    div.innerHTML = `
      <input type="text" value="${escapeHtml(item)}" data-index="${i}">
      <button class="btn-icon" onclick="removeOutlineItem(this)" title="删除">&times;</button>
    `;
    itemsEl.appendChild(div);
  });

  card.style.display = 'block';
}

function addOutlineItem() {
  const itemsEl = document.getElementById('outline-items');
  if (!itemsEl) return;
  const div = document.createElement('div');
  div.className = 'outline-item';
  const idx = itemsEl.children.length;
  div.innerHTML = `
    <input type="text" placeholder="新条目" data-index="${idx}">
    <button class="btn-icon" onclick="removeOutlineItem(this)" title="删除">&times;</button>
  `;
  itemsEl.appendChild(div);
}

function removeOutlineItem(btn) {
  if (btn && btn.parentElement) btn.parentElement.remove();
}

function getOutlineFromCard() {
  const inputs = document.querySelectorAll('#outline-items input');
  return Array.from(inputs).map(i => i.value.trim()).filter(Boolean);
}

async function confirmOutline() {
  const outline = getOutlineFromCard();
  if (outline.length === 0) {
    showToast('提纲不能为空', 'error');
    return;
  }

  const outlineCard = document.getElementById('outline-card');
  if (outlineCard) outlineCard.style.display = 'none';

  // Show draft editor immediately with loading state
  const editor = document.getElementById('draft-editor');
  if (editor) editor.innerHTML = '<p style="color:var(--text-muted)"><em>AI 正在生成文稿...</em></p>';

  const chatView = document.getElementById('chat-view');
  if (chatView) chatView.style.display = 'none';
  const draftView = document.getElementById('draft-view');
  if (draftView) draftView.style.display = 'flex';
  _initPolishFloatBtn();

  const titleEl = document.getElementById('draft-title');
  if (titleEl) titleEl.textContent = '正在生成...';

  wbCurrentState = 'draft';
  wbCurrentOutline = outline;

  let reader = null;
  try {
    // Try streaming first
    const resp = await fetch('/api/writing/generate-draft-stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ session_id: wbCurrentSessionId, outline: outline }),
    });

    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);

    reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let fullText = '';

    if (editor) editor.innerHTML = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const data = JSON.parse(line.slice(6));
            if (data.done) break;
            if (data.chunk) {
              fullText += data.chunk;
              if (editor) {
                editor.innerHTML = escapeHtml(fullText).replace(/\n/g, '<br>');
              }
            }
          } catch (e) { /* skip */ }
        }
      }
    }

    if (fullText) {
      if (titleEl) titleEl.textContent = fullText.split('\n')[0].substring(0, 30) || '未命名文稿';
      wbHasDraft = true;
      showToast('文稿已生成', 'success');
    } else {
      await confirmOutlineFallback(outline);
    }
  } catch (e) {
    if (reader) { try { reader.cancel(); } catch (_) { /* ignore */ } }
    await confirmOutlineFallback(outline);
  }
}

async function confirmOutlineFallback(outline) {
  try {
    const draftResp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/confirm-outline`, {
      session_id: wbCurrentSessionId,
      outline: outline,
    });

    const editor = document.getElementById('draft-editor');
    if (editor) editor.innerHTML = escapeHtml(draftResp.final_text || '').replace(/\n/g, '<br>');

    const titleEl = document.getElementById('draft-title');
    if (titleEl) titleEl.textContent = draftResp.final_text ? draftResp.final_text.split('\n')[0].substring(0, 30) : '未命名文稿';

    wbHasDraft = true;
    showToast('文稿已生成', 'success');
  } catch (e) {
    showToast('生成失败: ' + e.message, 'error');
  }
}

async function regenerateOutline() {
  const outlineCard = document.getElementById('outline-card');
  if (outlineCard) outlineCard.style.display = 'none';
  appendMessage('assistant', '好的，请告诉我需要调整的方向，我会重新生成提纲。');
}

// ── Draft View ──

function backToChat() {
  // Hide draft and outline card
  const draftView = document.getElementById('draft-view');
  if (draftView) draftView.style.display = 'none';
  const outlineCard = document.getElementById('outline-card');
  if (outlineCard) outlineCard.style.display = 'none';
  // Show chat view (messages are preserved in DOM)
  const chatView = document.getElementById('chat-view');
  if (chatView) chatView.style.display = 'flex';
  // Reset state so next outline flows properly
  wbCurrentState = 'chatting';
  _cleanupPolishFloatBtn();
  // Show resume-editing button if draft exists
  updateDraftResumeButton();
}

function updateDraftResumeButton() {
  const chatHeader = document.querySelector('.chat-header');
  if (!chatHeader) return;
  let btn = document.getElementById('resume-draft-btn');
  if (wbHasDraft) {
    if (!btn) {
      btn = document.createElement('button');
      btn.id = 'resume-draft-btn';
      btn.className = 'btn btn-ghost btn-sm';
      btn.textContent = '继续编辑文稿';
      btn.onclick = resumeDraft;
      chatHeader.appendChild(btn);
    }
    btn.style.display = '';
  } else if (btn) {
    btn.style.display = 'none';
  }
}

function resumeDraft() {
  const draftView = document.getElementById('draft-view');
  const chatView = document.getElementById('chat-view');
  if (draftView) draftView.style.display = 'flex';
  if (chatView) chatView.style.display = 'none';
  wbCurrentState = 'draft';
  _initPolishFloatBtn();
}

function startNewChat() {
  initChat();
}

// ── AI Polish ──

let _polishOriginalText = '';
let _polishRevisedText = '';

function getSelectedText() {
  const selection = window.getSelection();
  if (!selection.rangeCount) return '';
  return selection.toString().trim();
}

// Show polish button on text selection
let _polishFloatBtn = null;
let _selectionChangeHandler = null;

function _initPolishFloatBtn() {
  _cleanupPolishFloatBtn();
  let _handler = function() {
    const selected = getSelectedText();
    const editor = document.getElementById('draft-editor');

    if (selected && selected.length > 5 && editor && editor.contains(document.activeElement)) {
      if (!_polishFloatBtn) {
        _polishFloatBtn = document.createElement('button');
        _polishFloatBtn.className = 'btn btn-primary btn-sm';
        _polishFloatBtn.textContent = 'AI 润色';
        _polishFloatBtn.style.cssText = 'position:fixed;z-index:200;padding:4px 12px;font-size:13px;box-shadow:0 2px 8px rgba(0,0,0,0.15);';
        _polishFloatBtn.onclick = function() {
          const text = getSelectedText();
          if (text) polishSelection(text);
          hidePolishFloatBtn();
        };
        document.body.appendChild(_polishFloatBtn);
      }
      try {
        const range = window.getSelection().getRangeAt(0);
        const rect = range.getBoundingClientRect();
        _polishFloatBtn.style.left = rect.left + 'px';
        _polishFloatBtn.style.top = (rect.top - 36) + 'px';
        _polishFloatBtn.style.display = 'block';
      } catch (e) {
        hidePolishFloatBtn();
      }
    } else {
      hidePolishFloatBtn();
    }
  };
  document.addEventListener('selectionchange', _handler);
  _selectionChangeHandler = _handler;
}

function _cleanupPolishFloatBtn() {
  if (_selectionChangeHandler) {
    document.removeEventListener('selectionchange', _selectionChangeHandler);
    _selectionChangeHandler = null;
  }
  if (_polishFloatBtn) {
    _polishFloatBtn.remove();
    _polishFloatBtn = null;
  }
}

function hidePolishFloatBtn() {
  if (_polishFloatBtn) _polishFloatBtn.style.display = 'none';
}

async function polishSelection(text) {
  showLoading('AI 正在润色...');
  try {
    const resp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/polish`, {
      text: text,
      scope: 'selection',
    });

    _polishOriginalText = text;
    _polishRevisedText = resp.polished_text;
    showPolishPopup(resp);
  } catch (e) {
    showToast('润色失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function polishFullText() {
  if (!wbCurrentSessionId) {
    showToast('无活动会话，请先生成文稿', 'error');
    return;
  }
  const editor = document.getElementById('draft-editor');
  const text = editor ? (editor.innerText || '') : '';
  if (!text.trim()) {
    showToast('编辑器为空', 'error');
    return;
  }
  showLoading('AI 正在润色全文...');
  try {
    const resp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/polish`, {
      text: text,
      scope: 'full',
    });

    _polishOriginalText = text;
    _polishRevisedText = resp.polished_text;
    showPolishPopup(resp);
  } catch (e) {
    showToast('润色失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function showPolishPopup(resp) {
  const popup = document.getElementById('polish-popup');
  const diffEl = document.getElementById('polish-diff');
  if (!popup || !diffEl) {
    showToast('润色结果弹窗元素未找到', 'error');
    return;
  }

  let html = '';
  if (resp.changes && resp.changes.length > 0) {
    resp.changes.forEach(c => {
      html += `<div style="margin-bottom:12px;">`;
      html += `<span class="diff-original">${escapeHtml(c.original)}</span>`;
      html += ` → <span class="diff-revised">${escapeHtml(c.revised)}</span>`;
      html += `<span class="diff-reason">${escapeHtml(c.reason)}</span>`;
      html += `</div>`;
    });
  } else {
    html = `<p>润色完成，无明显修改建议。</p>`;
    html += `<div style="margin-top:12px;padding:12px;background:var(--bg);">${escapeHtml(resp.polished_text).replace(/\n/g, '<br>')}</div>`;
  }

  diffEl.innerHTML = html;
  popup.classList.remove('polish-popup-hidden');
  popup.classList.add('polish-popup-visible');
}

function closePolishPopup() {
  const popup = document.getElementById('polish-popup');
  if (popup) {
    popup.classList.remove('polish-popup-visible');
    popup.classList.add('polish-popup-hidden');
  }
}

function acceptPolish() {
  const editor = document.getElementById('draft-editor');
  if (editor) {
    editor.innerHTML = escapeHtml(_polishRevisedText).replace(/\n/g, '<br>');
  }
  closePolishPopup();
  showToast('已应用修改', 'success');
}

function execDraftCmd(command, value) {
  document.execCommand(command, false, value || null);
  document.getElementById('draft-editor').focus();
}

function exportWorkbenchMarkdown() {
  if (!wbCurrentSessionId) {
    showToast('无活动会话', 'error');
    return;
  }
  window.location.href = `/api/writing/${wbCurrentSessionId}/download-md`;
}

function exportWorkbenchWord() {
  if (!wbCurrentSessionId) {
    showToast('无活动会话', 'error');
    return;
  }
  window.location.href = `/api/writing/${wbCurrentSessionId}/download`;
}



// ═══════════════════════════════════════════
// BID WORKBENCH
// ═══════════════════════════════════════════

let _bidInitialized = false;
let _bidSessionId = null;
let _bidFiles = [];
let _bidAnalysis = null;
let _bidOutline = [];
let _bidGenerating = false;

function initBidPage() {
  if (_bidInitialized) return;
  _bidInitialized = true;
  _bidSessionId = null;
  _bidFiles = [];
  _bidAnalysis = null;
  _bidOutline = [];
  _bidGenerating = false;

  // Upload zone events
  const zone = document.getElementById('bid-upload-zone');
  const input = document.getElementById('bid-file-input');
  if (!zone || !input) return;

  zone.addEventListener('click', () => input.click());

  zone.addEventListener('dragover', (e) => {
    e.preventDefault();
    zone.style.borderColor = 'var(--accent)';
    zone.style.background = 'rgba(249,115,22,0.05)';
  });
  zone.addEventListener('dragleave', () => {
    zone.style.borderColor = '';
    zone.style.background = '';
  });
  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    zone.style.borderColor = '';
    zone.style.background = '';
    if (e.dataTransfer.files.length) {
      addBidFiles(e.dataTransfer.files);
    }
  });

  input.addEventListener('change', () => {
    if (input.files.length) {
      addBidFiles(input.files);
      input.value = '';
    }
  });

  // Reset
  document.getElementById('bid-step-upload').style.display = '';
  document.getElementById('bid-step-analysis').style.display = 'none';
  document.getElementById('bid-step-outline').style.display = 'none';
  document.getElementById('bid-step-generating').style.display = 'none';
}

function addBidFiles(files) {
  for (const f of files) {
    _bidFiles.push(f);
  }
  renderBidFileList();
  document.getElementById('bid-analyze-btn').disabled = _bidFiles.length === 0;
}

function removeBidFile(idx) {
  _bidFiles.splice(idx, 1);
  renderBidFileList();
  document.getElementById('bid-analyze-btn').disabled = _bidFiles.length === 0;
}

function renderBidFileList() {
  const container = document.getElementById('bid-file-list');
  if (!container) return;
  if (_bidFiles.length === 0) {
    container.innerHTML = '';
    return;
  }
  let html = '<div style="display:flex;flex-direction:column;gap:8px;margin-top:16px">';
  _bidFiles.forEach((f, i) => {
    const role = i === 0 ? '招标文件' : '参考标书';
    html += `<div style="display:flex;align-items:center;gap:12px;padding:8px 12px;background:var(--bg);border-radius:6px;font-size:13px">
      <span style="font-size:11px;padding:2px 6px;border-radius:4px;background:${i === 0 ? 'var(--accent)' : 'var(--info)'};color:#fff;white-space:nowrap">${role}</span>
      <span style="flex:1;color:var(--text-primary)">${escapeHtml(f.name)}</span>
      <span style="color:var(--text-muted);font-size:12px">${(f.size / 1024).toFixed(0)} KB</span>
      <button class="btn btn-ghost btn-xs" onclick="removeBidFile(${i})" style="color:var(--danger)">移除</button>
    </div>`;
  });
  html += '</div>';
  container.innerHTML = html;
}

async function startBidAnalysis() {
  if (_bidFiles.length === 0) {
    showToast('请先上传文件', 'error');
    return;
  }

  const btn = document.getElementById('bid-analyze-btn');
  btn.disabled = true;
  btn.textContent = '分析中...';

  try {
    const formData = new FormData();
    for (const f of _bidFiles) {
      formData.append('files', f);
    }

    const data = await API.request('POST', '/api/bid/analyze', formData, true);
    _bidSessionId = data.session_id;
    _bidAnalysis = data;

    displayBidAnalysis(data);
    document.getElementById('bid-step-upload').style.display = 'none';
    document.getElementById('bid-step-analysis').style.display = '';
  } catch (e) {
    showToast('分析失败: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '开始分析';
  }
}

function displayBidAnalysis(data) {
  const container = document.getElementById('bid-analysis-result');
  if (!container) return;

  const fields = [
    { label: '项目名称', key: 'project_name', type: 'text' },
    { label: '预算金额', key: 'budget', type: 'text' },
    { label: '工期', key: 'duration', type: 'text' },
    { label: '资质要求', key: 'qualification_requirements', type: 'list' },
    { label: '评分标准', key: 'scoring_criteria', type: 'list_with_id' },
    { label: '技术需求', key: 'technical_requirements', type: 'list_with_id' },
    { label: '提交要求', key: 'submission_requirements', type: 'list' },
  ];

  let html = '';
  for (const f of fields) {
    const val = data[f.key];
    if ((f.type === 'list' && val && val.length) || (f.type === 'list_with_id' && val && val.length) || (f.type === 'text' && val)) {
      html += `<div class="bid-analysis-field">
        <div class="bid-analysis-label">${f.label}</div>
        <div class="bid-analysis-value" data-key="${f.key}">`;
      if (f.type === 'list') {
        html += `<ul style="margin:0;padding-left:20px">`;
        val.forEach(v => { html += `<li>${escapeHtml(v)}</li>`; });
        html += `</ul>`;
      } else if (f.type === 'list_with_id') {
        html += `<ul style="margin:0;padding-left:20px">`;
        val.forEach(v => {
          const text = typeof v === 'string' ? v : v.text || '';
          const id = typeof v === 'string' ? '' : v.id || '';
          html += `<li>`;
          if (id) {
            html += `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:var(--info);color:#fff;margin-right:6px;font-weight:600">${escapeHtml(id)}</span>`;
          }
          html += `${escapeHtml(text)}</li>`;
        });
        html += `</ul>`;
      } else {
        html += escapeHtml(val);
      }
      html += `</div></div>`;
    }
  }

  if (data.reference_summary) {
    html += `<div class="bid-analysis-field">
      <div class="bid-analysis-label">参考标书风格摘要</div>
      <div class="bid-analysis-value" style="color:var(--text-muted);font-size:13px">${escapeHtml(data.reference_summary)}</div>
    </div>`;
  }

  container.innerHTML = html || '<p style="color:var(--text-muted)">未能提取到结构化信息</p>';
}

async function confirmBidAnalysis() {
  showToast('正在生成提纲...', 'info');
  document.getElementById('bid-step-analysis').style.display = 'none';
  document.getElementById('bid-step-outline').style.display = '';

  try {
    const data = await API.request('POST', '/api/bid/generate-outline', {
      session_id: _bidSessionId,
    });
    _bidOutline = data.outline || [];
    renderBidOutline();
  } catch (e) {
    showToast('生成提纲失败: ' + e.message, 'error');
    document.getElementById('bid-step-analysis').style.display = '';
    document.getElementById('bid-step-outline').style.display = 'none';
  }
}

function renderBidOutline() {
  const container = document.getElementById('bid-outline-tree');
  if (!container) return;
  container.innerHTML = renderBidTree(_bidOutline, 0);

  // Attach toggle event listeners
  container.querySelectorAll('.bid-tree-toggle').forEach(btn => {
    btn.addEventListener('click', function() {
      const children = this.closest('.bid-tree-node').querySelector('.bid-tree-children');
      if (children) {
        const isHidden = children.style.display === 'none';
        children.style.display = isHidden ? '' : 'none';
        this.textContent = isHidden ? '▼' : '▶';
      }
    });
  });
}

function renderBidTree(nodes, level) {
  if (!nodes || nodes.length === 0) return '';
  let html = '';
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i];
    const hasChildren = node.children && node.children.length > 0;
    html += `<div class="bid-tree-node level-${level}" data-node-id="${escapeHtml(node.id || '')}">`;
    html += `<div class="bid-tree-header">`;
    if (hasChildren) {
      html += `<button class="bid-tree-toggle">▼</button>`;
    } else {
      html += `<span style="width:20px;flex-shrink:0"></span>`;
    }
    html += `<input class="bid-tree-title" value="${escapeHtml(node.title || '')}"
              data-tree-path="${level}-${i}"
              onchange="updateBidTreeNode(this, 'title', this.value)">`;
    html += `</div>`;
    if (node.description) {
      html += `<div class="bid-tree-desc">${escapeHtml(node.description)}</div>`;
    }
    if (node.source_requirement_id) {
      html += `<div class="bid-tree-req">对应要求: ${escapeHtml(node.source_requirement_id)}</div>`;
    }
    if (hasChildren) {
      html += `<div class="bid-tree-children">${renderBidTree(node.children, level + 1)}</div>`;
    }
    html += `</div>`;
  }
  return html;
}

function getNodeByPath(pathStr) {
  // pathStr format: "level-index" e.g. "0-2", "1-0", "2-3"
  const parts = pathStr.split('-');
  let node = null;
  let current = _bidOutline;
  for (let i = 0; i < parts.length; i += 2) {
    const idx = parseInt(parts[i + 1], 10);
    if (i === 0) {
      node = current[idx];
    } else {
      node = current[idx];
    }
    if (!node) return null;
    if (i + 2 < parts.length) {
      current = node.children || [];
    }
  }
  return node;
}

function updateBidTreeNode(input, field, value) {
  const path = input.getAttribute('data-tree-path');
  const parts = path.split('-');
  let current = _bidOutline;
  let node = null;
  for (let i = 0; i < parts.length; i += 2) {
    const idx = parseInt(parts[i + 1], 10);
    if (i + 2 >= parts.length) {
      node = current[idx];
    } else {
      current = current[idx]?.children || [];
    }
  }
  if (node) {
    node[field] = value;
  }
}

function addBidTreeChild(parentPath) {
  // Find parent node, push a new child
  const parts = parentPath.split('-');
  let current = _bidOutline;
  let parent = null;
  for (let i = 0; i < parts.length; i += 2) {
    const idx = parseInt(parts[i + 1], 10);
    if (i + 2 >= parts.length) {
      parent = current[idx];
    } else {
      current = current[idx]?.children || [];
    }
  }
  if (parent && parent.children) {
    parent.children.push({ id: '', title: '新条目', description: '', source_requirement_id: '', children: [] });
    renderBidOutline();
  }
}

function removeBidTreeNode(btn) {
  const node = btn.closest('.bid-tree-node');
  const nodeId = node.getAttribute('data-node-id');
  if (!nodeId) return;

  function removeById(nodes, targetId) {
    for (let i = 0; i < nodes.length; i++) {
      if (nodes[i].id === targetId) {
        nodes.splice(i, 1);
        return true;
      }
      if (nodes[i].children && nodes[i].children.length > 0) {
        if (removeById(nodes[i].children, targetId)) return true;
      }
    }
    return false;
  }

  if (removeById(_bidOutline, nodeId)) {
    renderBidOutline();
  }
}

// Keep old function names as aliases for existing onclick handlers
function addBidOutlineItem() {
  // For legacy flat mode support
  if (_bidOutline.length > 0 && typeof _bidOutline[0] === 'string') {
    _bidOutline.push('新章节');
    const container = document.getElementById('bid-outline-tree');
    if (container) container.innerHTML = _bidOutline.map((item, i) =>
      `<div>${escapeHtml(item)}</div>`
    ).join('');
  }
}

async function regenerateBidOutline() {
  showToast('重新生成提纲...', 'info');
  try {
    const data = await API.request('POST', '/api/bid/generate-outline', {
      session_id: _bidSessionId,
    });
    _bidOutline = data.outline || [];
    renderBidOutline();
  } catch (e) {
    showToast('重新生成失败: ' + e.message, 'error');
  }
}

async function startBidGeneration() {
  if (_bidGenerating) return;
  if (!_currentCompanyId) {
    showToast('请先选择企业信息', 'error');
    return;
  }
  _bidGenerating = true;

  document.getElementById('bid-step-outline').style.display = 'none';
  document.getElementById('bid-step-generating').style.display = '';

  const progressContainer = document.getElementById('bid-progress');
  const editorWrap = document.getElementById('bid-editor-wrap');
  const editor = document.getElementById('bid-editor');
  if (!progressContainer || !editor) return;

  editor.innerHTML = '';
  editorWrap.style.display = 'none';

  // Check if we have tree structure (nodes with .children)
  const hasTreeStructure = _bidOutline.some(item => item.children && Array.isArray(item.children));

  if (hasTreeStructure) {
    await generateBidParallel(progressContainer, editor, editorWrap);
  } else {
    // Fall back to sequential (legacy flat outline)
    await generateBidSequential(progressContainer, editor, editorWrap);
  }
}

async function generateBidParallel(progressContainer, editor, editorWrap) {
  progressContainer.innerHTML = `
    <div class="bid-progress-bar">
      <div class="bid-progress-fill" style="width:0%"></div>
    </div>
    <div class="bid-progress-label">正在并行生成各章节...</div>
  `;

  try {
    const companyId = parseInt(localStorage.getItem('_selectedCompanyId')) || null;
    const resp = await fetch('/api/bid/generate-all', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: _bidSessionId,
        company_id: companyId,
      }),
    });

    if (!resp.ok) {
      showToast('生成失败', 'error');
      _bidGenerating = false;
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    const contentByNodeId = {};
    let completedNodes = 0;
    let totalNodes = 0;

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const text = decoder.decode(value, { stream: true });
      const lines = text.split('\n');
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const parsed = JSON.parse(line.slice(6));
            if (parsed.error) { showToast(parsed.error, 'error'); continue; }
            if (parsed.progress !== undefined) {
              totalNodes = parsed.total || totalNodes;
              completedNodes = parsed.completed || completedNodes;
              const pct = totalNodes > 0 ? ((completedNodes / totalNodes) * 100).toFixed(0) : '0';
              progressContainer.innerHTML = `
                <div class="bid-progress-bar">
                  <div class="bid-progress-fill" style="width:${pct}%"></div>
                </div>
                <div class="bid-progress-label">已完成 ${completedNodes}/${totalNodes} 章 (${pct}%)</div>
              `;
              if (parsed.all_done) {
                renderBidFromTree(contentByNodeId, editor, editorWrap);
              }
            }
            if (parsed.chunk && parsed.node_id) {
              if (!contentByNodeId[parsed.node_id]) contentByNodeId[parsed.node_id] = '';
              contentByNodeId[parsed.node_id] += parsed.chunk;
            }
          } catch { /* ignore parse errors */ }
        }
      }
    }
  } catch (e) {
    showToast('生成出错: ' + e.message, 'error');
  }
  _bidGenerating = false;
}

function renderBidFromTree(contentMap, editor, editorWrap) {
  function renderNode(node, depth) {
    const tag = depth === 0 ? 'h2' : depth === 1 ? 'h3' : 'h4';
    const fontSize = depth === 0 ? '18px' : depth === 1 ? '15px' : '14px';
    const margin = depth === 0 ? '24px 0 12px' : depth === 1 ? '16px 0 8px' : '12px 0 6px';
    let html = `<${tag} style="font-size:${fontSize};font-weight:600;margin:${margin};padding-bottom:${depth === 0 ? '8px' : '0'};${depth === 0 ? 'border-bottom:2px solid var(--accent)' : ''}">${escapeHtml(node.title)}</${tag}>`;
    const content = contentMap[node.id];
    if (content) {
      html += `<div style="line-height:1.8;margin-bottom:8px">${escapeHtml(content).replace(/\n/g, '<br>')}</div>`;
    }
    if (node.children && node.children.length > 0) {
      node.children.forEach(c => { html += renderNode(c, depth + 1); });
    }
    return html;
  }

  let fullHtml = '';
  _bidOutline.forEach(n => { fullHtml += renderNode(n, 0); });
  editor.innerHTML = fullHtml;
  editorWrap.style.display = '';
  showToast('全部章节生成完成', 'success');
}

async function generateBidSequential(progressContainer, editor, editorWrap) {
  const total = _bidOutline.length;
  let accumulatedHtml = '';

  for (let i = 0; i < total; i++) {
    const chapterTitle = _bidOutline[i];

    // Update progress
    progressContainer.innerHTML = `
      <div class="bid-progress-bar">
        <div class="bid-progress-fill" style="width:${((i) / total * 100).toFixed(0)}%"></div>
      </div>
      <div class="bid-progress-label">正在生成第 ${i + 1}/${total} 章：${escapeHtml(chapterTitle)}</div>
    `;

    try {
      const companyId = parseInt(localStorage.getItem('_selectedCompanyId')) || null;
      const resp = await fetch('/api/bid/generate-chapter', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: _bidSessionId,
          chapter_title: chapterTitle,
          chapter_index: i + 1,
          total_chapters: total,
          company_id: companyId,
        }),
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({ detail: resp.statusText }));
        showToast(`第 ${i + 1} 章生成失败: ${errData.detail || '未知错误'}`, 'error');
        continue;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let chapterContent = '';

      // Build heading HTML for this chapter
      const isMainChapter = !chapterTitle.includes('>');
      const headingHtml = isMainChapter
        ? `<h2 style="font-size:18px;font-weight:600;margin:24px 0 12px;padding-bottom:8px;border-bottom:2px solid var(--accent)">${escapeHtml(chapterTitle)}</h2>`
        : `<h3 style="font-size:15px;font-weight:600;margin:16px 0 8px">${escapeHtml(chapterTitle)}</h3>`;

      let contentHtml = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        const text = decoder.decode(value, { stream: true });
        const lines = text.split('\n');
        for (const line of lines) {
          if (line.startsWith('data: ')) {
            const jsonStr = line.slice(6);
            if (jsonStr.trim() === '[DONE]') continue;
            try {
              const parsed = JSON.parse(jsonStr);
              if (parsed.error) {
                showToast(parsed.error, 'error');
                continue;
              }
              if (parsed.chunk) {
                contentHtml += escapeHtml(parsed.chunk);
                chapterContent += parsed.chunk;
              }
            } catch { /* ignore parse errors */ }
          }
        }
      }

      // Re-render full editor content with all accumulated chapters
      accumulatedHtml += headingHtml + contentHtml.replace(/\n/g, '<br>');
      editor.innerHTML = accumulatedHtml;
      progressContainer.innerHTML = `
        <div class="bid-progress-bar">
          <div class="bid-progress-fill" style="width:${((i + 1) / total * 100).toFixed(0)}%"></div>
        </div>
        <div class="bid-progress-label">已完成 ${i + 1}/${total} 章</div>
      `;

    } catch (e) {
      showToast(`第 ${i + 1} 章生成出错: ${e.message}`, 'error');
    }
  }

  // Done
  progressContainer.innerHTML = `
    <div class="bid-progress-bar">
      <div class="bid-progress-fill" style="width:100%"></div>
    </div>
    <div class="bid-progress-label" style="color:var(--accent)">全部章节生成完成</div>
  `;
  editorWrap.style.display = '';
  _bidGenerating = false;
}

async function syncBidChapters() {
  if (!_bidSessionId) return false;
  const editor = document.getElementById('bid-editor');
  if (!editor) return false;

  const chapters = [];
  const text = editor.innerText || editor.textContent || '';
  const leaves = [];
  function collectLeaves(nodes) {
    for (const n of nodes) {
      if (n.children && n.children.length > 0) {
        collectLeaves(n.children);
      } else {
        leaves.push(n);
      }
    }
  }
  if (_bidOutline.length > 0 && typeof _bidOutline[0] === 'object') {
    collectLeaves(_bidOutline);
  }

  if (leaves.length === 0) return false;

  const lines = text.split('\n');
  let currentIdx = 0;
  for (let i = 0; i < leaves.length; i++) {
    const leaf = leaves[i];
    const nextTitle = i + 1 < leaves.length ? leaves[i + 1].title : null;
    const chunkLines = [];
    while (currentIdx < lines.length) {
      const line = lines[currentIdx];
      if (nextTitle && line.includes(nextTitle)) break;
      chunkLines.push(line);
      currentIdx++;
    }
    chapters.push({
      title: leaf.full_title || leaf.title,
      content: chunkLines.join('\n').trim()
    });
  }

  await API.request('POST', `/api/bid/${_bidSessionId}/sync-chapters`, chapters);
  return true;
}

async function exportBidWord() {
  if (!_bidSessionId) {
    showToast('没有可导出的标书', 'error');
    return;
  }
  await syncBidChapters();
  window.location.href = `/api/bid/${_bidSessionId}/download`;
}

async function exportBidMarkdown() {
  if (!_bidSessionId) {
    showToast('没有可导出的标书', 'error');
    return;
  }
  await syncBidChapters();
  try {
    const data = await API.request('GET', `/api/bid/${_bidSessionId}/text`);
    if (!data.text) {
      showToast('标书内容为空', 'error');
      return;
    }
    const blob = new Blob([data.text], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `标书_${_bidSessionId.slice(0, 8)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    showToast('导出失败: ' + e.message, 'error');
  }
}


// ═══════════════════════════════════════════
// ADMIN — COMPANY INFO
// ═══════════════════════════════════════════

let _companyCategory = 'basic_info';
let _companyEditId = null;
let _companyEditData = null;
let _currentCompanyId = null;
let _companies = [];

const COMPANY_CATEGORY_CONFIG = {
  basic_info: {
    label: '单位概况',
    fields: [
      { key: 'description', label: '公司简介', type: 'textarea', placeholder: '请填写单位详细介绍、主营业务、规模等…' },
    ],
    fileFields: [],
  },
  personnel: {
    label: '人员信息',
    fields: [
      { key: 'title', label: '姓名', type: 'text' },
    ],
    fileFields: [
      { key: 'id_card_front', label: '身份证正面', accept: 'image/*,.pdf' },
      { key: 'id_card_back', label: '身份证反面', accept: 'image/*,.pdf' },
      { key: 'title_cert', label: '职称证书', accept: 'image/*,.pdf' },
      { key: 'practice_cert', label: '执业资格证书', accept: 'image/*,.pdf' },
      { key: 'degree_cert', label: '学历学位证书', accept: 'image/*,.pdf' },
    ],
  },
  qualification: {
    label: '资质证书',
    fields: [
      { key: 'title', label: '证书名称', type: 'text', placeholder: '如：工程测量甲级资质证书' },
      { key: 'grade', label: '资质等级', type: 'text', placeholder: '如：甲级、乙级' },
      { key: 'description', label: '资质内容', type: 'textarea', placeholder: '如：工程测量甲级资质' },
    ],
    fileFields: [
      { key: 'cert_file', label: '资质证书扫描件', accept: 'image/*,.pdf' },
    ],
  },
  award: {
    label: '获奖情况',
    fields: [
      { key: 'title', label: '获奖名称', type: 'text', placeholder: '如：XX市测绘项目优秀工程奖' },
      { key: 'project', label: '项目名称', type: 'text' },
      { key: 'award_name', label: '奖项名称', type: 'text' },
      { key: 'issuer', label: '颁发单位', type: 'text' },
    ],
    fileFields: [
      { key: 'cert_file', label: '获奖证书扫描件', accept: 'image/*,.pdf' },
    ],
  },
  performance: {
    label: '过往业绩',
    fields: [
      { key: 'title', label: '业绩名称', type: 'text', placeholder: '如：XX市地形图测绘项目' },
      { key: 'contract_name', label: '合同名称', type: 'text' },
      {
        key: 'contract_type', label: '合同类型', type: 'select',
        options: [
          { value: '承揽', label: '承揽合同' },
          { value: '委托', label: '委托合同' },
        ],
      },
      { key: 'amount', label: '合同金额', type: 'text', placeholder: '如：500000' },
      { key: 'sign_date', label: '签订时间', type: 'text', placeholder: '如：2025-03-15' },
      { key: 'client_name', label: '甲方名称', type: 'text', dependsOn: { field: 'contract_type', value: '承揽' } },
      { key: 'delegate_name', label: '乙方名称', type: 'text', dependsOn: { field: 'contract_type', value: '委托' } },
    ],
    fileFields: [
      { key: 'contract_file', label: '合同扫描件', accept: 'image/*,.pdf' },
    ],
  },
  other: {
    label: '其他',
    fields: [
      { key: 'title', label: '标题', type: 'text' },
      { key: 'content', label: '内容', type: 'textarea' },
    ],
    fileFields: [],
  },
};

async function initCompanyInfo() {
  await loadCompanies();

  // Category switching
  document.querySelectorAll('.company-cat-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.company-cat-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      _companyCategory = btn.dataset.cat;
      _companyEditId = null;
      resetCompanyForm();
      loadCompanyItems();
    });
  });

  // Save button
  document.getElementById('company-save-btn').addEventListener('click', saveCompanyItem);
  document.getElementById('company-cancel-btn').addEventListener('click', () => {
    _companyEditId = null;
    resetCompanyForm();
  });

  // Company selector change
  document.getElementById('company-selector')?.addEventListener('change', function() {
    _currentCompanyId = parseInt(this.value) || null;
    localStorage.setItem('_selectedCompanyId', _currentCompanyId);
    _companyEditId = null;
    resetCompanyForm();
    loadCompanyItems();
    document.getElementById('edit-company-btn').style.display = _currentCompanyId ? '' : 'none';
    document.getElementById('delete-company-btn').style.display = _currentCompanyId ? '' : 'none';
  });

  // Load first category
  loadCompanyItems();
  updateCompanyFormTitle();
}

function updateCompanyFormTitle() {
  const labels = { basic_info: '单位概况', personnel: '人员信息', qualification: '资质证书', award: '获奖情况', performance: '过往业绩', other: '其他' };
  const title = document.getElementById('company-form-title');
  if (title) {
    title.textContent = _companyEditId ? `编辑${labels[_companyCategory] || '条目'}` : `添加${labels[_companyCategory] || '条目'}`;
  }
  const cancelBtn = document.getElementById('company-cancel-btn');
  if (cancelBtn) cancelBtn.style.display = _companyEditId ? '' : 'none';
}

function renderCompanyForm(category, editData = null) {
  const config = COMPANY_CATEGORY_CONFIG[category];
  if (!config) return;

  const fieldsContainer = document.getElementById('company-form-fields');
  const fileContainer = document.getElementById('company-file-fields');
  if (!fieldsContainer || !fileContainer) return;

  // Parse edit data content
  let editContent = {};
  let editFilePaths = {};
  if (editData) {
    try { editContent = JSON.parse(editData.content || '{}'); } catch (e) { editContent = {}; }
    try { editFilePaths = JSON.parse(editData.file_paths || '{}'); } catch (e) { editFilePaths = {}; }
  }

  // Render text/select fields
  let html = '';
  for (const field of config.fields) {
    let value;
    if (field.key === 'title') {
      value = editData ? (editData.title || '') : '';
    } else {
      value = editContent[field.key] || '';
    }

    if (field.type === 'select') {
      const opts = field.options.map(o =>
        `<option value="${o.value}" ${value === o.value ? 'selected' : ''}>${escapeHtml(o.label)}</option>`
      ).join('');
      html += `<div class="form-group" id="field-group-${field.key}">
        <label>${escapeHtml(field.label)}</label>
        <select id="field-${field.key}" class="company-dynamic-field" style="width:100%;padding:6px 10px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);border-radius:4px;font-size:13px">${opts}</select>
      </div>`;
    } else {
      const placeholder = field.placeholder || '';
      if (field.type === 'textarea') {
        html += `<div class="form-group" id="field-group-${field.key}">
          <label>${escapeHtml(field.label)}</label>
          <textarea id="field-${field.key}" class="company-dynamic-field" rows="3" style="width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);font-size:13px;font-family:var(--font-body);outline:none;resize:vertical" placeholder="${escapeHtml(placeholder)}">${escapeHtml(value)}</textarea>
        </div>`;
      } else {
        html += `<div class="form-group" id="field-group-${field.key}">
          <label>${escapeHtml(field.label)}</label>
          <input type="text" id="field-${field.key}" class="company-dynamic-field" value="${escapeHtml(value)}" placeholder="${escapeHtml(placeholder)}" style="width:100%;padding:8px 12px;background:var(--bg);border:1px solid var(--border);color:var(--text-primary);font-size:13px;outline:none;border-radius:4px">
        </div>`;
      }
    }
  }
  fieldsContainer.innerHTML = html;

  // Render file upload fields
  let fileHtml = '';
  for (const ff of config.fileFields) {
    const uploaded = editFilePaths[ff.key];
    const fileStatus = uploaded
      ? `<span id="file-status-${ff.key}" style="font-size:12px;color:var(--success)">✓ 已上传</span>`
      : `<span id="file-status-${ff.key}" style="font-size:12px;color:var(--text-muted)">未上传</span>`;
    fileHtml += `<div class="form-group" style="margin-bottom:8px">
      <label style="display:block;font-size:13px;margin-bottom:4px">${escapeHtml(ff.label)}</label>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <input type="file" id="file-${ff.key}" accept="${ff.accept}" style="font-size:12px" ${editData ? `data-edit-id="${editData.id}"` : ''}>
        ${fileStatus}
        ${uploaded ? `<button class="btn btn-xs btn-ghost" onclick="previewCompanyFile(${editData.id}, '${ff.key}')">预览</button>
        <button class="btn btn-xs btn-danger" onclick="deleteCompanyFile(${editData.id}, '${ff.key}')">删除</button>` : ''}
      </div>
    </div>`;
  }
  fileContainer.innerHTML = fileHtml;

  // Attach file upload change handlers
  for (const ff of config.fileFields) {
    const input = document.getElementById(`file-${ff.key}`);
    if (input) {
      input.addEventListener('change', async function() {
        if (!this.files || !this.files[0]) return;
        const editId = this.dataset.editId;
        if (!editId) {
          showToast('请先保存条目，再上传文件', 'info');
          this.value = '';
          return;
        }
        const formData = new FormData();
        formData.append('file', this.files[0]);
        try {
          await API.upload(`/api/bid/company-info/${editId}/upload/${ff.key}`, formData);
          showToast(`${ff.label}上传成功`, 'success');
          const statusEl = document.getElementById(`file-status-${ff.key}`);
          if (statusEl) {
            statusEl.textContent = '✓ 已上传';
            statusEl.style.color = 'var(--success)';
          }
          loadCompanyItems();
        } catch (e) {
          showToast('上传失败: ' + e.message, 'error');
        }
      });
    }
  }

  // Handle dependent fields visibility (e.g. contract type -> client/delegate name)
  if (category === 'performance') {
    const typeSelect = document.getElementById('field-contract_type');
    if (typeSelect) {
      const toggleFields = () => {
        const val = typeSelect.value;
        const clientGroup = document.getElementById('field-group-client_name');
        const delegateGroup = document.getElementById('field-group-delegate_name');
        if (clientGroup) clientGroup.style.display = val === '承揽' ? '' : 'none';
        if (delegateGroup) delegateGroup.style.display = val === '委托' ? '' : 'none';
      };
      typeSelect.addEventListener('change', toggleFields);
      toggleFields();
    }
  }
}

function previewCompanyFile(entryId, fieldKey) {
  window.open(`/api/bid/company-info/${entryId}/files/${fieldKey}`, '_blank');
}

async function deleteCompanyFile(entryId, fieldKey) {
  if (!confirm('确定删除此文件？')) return;
  try {
    await API.request('DELETE', `/api/bid/company-info/${entryId}/files/${fieldKey}`);
    showToast('已删除', 'success');
    loadCompanyItems();
    if (_companyEditId === entryId) {
      const activeBtn = document.querySelector('.company-cat-btn.active');
      if (activeBtn) {
        const data = await API.request('GET', `/api/bid/company-info?category=${_companyCategory}${_currentCompanyId ? '&company_id=' + _currentCompanyId : ''}`);
        const item = data.items.find(i => i.id === entryId);
        if (item) renderCompanyForm(activeBtn.dataset.cat, item);
      }
    }
  } catch (e) {
    showToast('删除失败: ' + e.message, 'error');
  }
}

function resetCompanyForm() {
  _companyEditId = null;
  _companyEditData = null;
  const activeBtn = document.querySelector('.company-cat-btn.active');
  if (activeBtn) {
    renderCompanyForm(activeBtn.dataset.cat);
  }
  document.getElementById('company-sort-input').value = '0';
  updateCompanyFormTitle();
}

async function loadCompanyItems() {
  const container = document.getElementById('company-items-list');
  if (!container) return;
  container.innerHTML = '<p style="color:var(--text-muted);font-size:14px">加载中...</p>';

  try {
    const data = await API.request('GET', `/api/bid/company-info?category=${_companyCategory}${_currentCompanyId ? '&company_id=' + _currentCompanyId : ''}`);
    const items = data.items || [];

    if (items.length === 0) {
      container.innerHTML = '<p style="color:var(--text-muted);font-size:14px;text-align:center;padding:32px">暂无数据，请在上方添加</p>';
      return;
    }

    const config = COMPANY_CATEGORY_CONFIG[_companyCategory];
    let html = '';
    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      const content = (() => { try { return JSON.parse(item.content || '{}'); } catch { return {}; } })();
      const filePaths = (() => { try { return JSON.parse(item.file_paths || '{}'); } catch { return {}; } })();

      let summaryParts = [];
      if (config) {
        for (const field of config.fields) {
          if (field.key === 'title') continue;
          const val = content[field.key];
          if (val) summaryParts.push(`${field.label}: ${val}`);
        }
      }
      const summary = summaryParts.join(' | ');

      let fileStatusHtml = '';
      if (config) {
        fileStatusHtml = config.fileFields.map(ff => {
          const uploaded = !!filePaths[ff.key];
          return `<span style="font-size:11px;margin-right:8px;color:${uploaded ? 'var(--success)' : 'var(--text-muted)'}">${uploaded ? '✓' : '○'} ${escapeHtml(ff.label)}</span>`;
        }).join('');
      }

      html += `<div class="company-item" draggable="true" data-id="${item.id}" data-sort-order="${i}">
        <div style="display:flex;justify-content:space-between;align-items:flex-start">
          <div style="flex:1">
            <div style="font-size:12px;color:var(--text-muted);cursor:grab;margin-bottom:2px">⠿</div>
            <strong style="font-size:15px;color:var(--text-primary)">${escapeHtml(item.title)}</strong>
            ${summary ? `<div style="font-size:13px;color:var(--text-secondary);margin-top:4px">${escapeHtml(summary)}</div>` : ''}
            ${fileStatusHtml ? `<div style="font-size:12px;margin-top:4px">${fileStatusHtml}</div>` : ''}
          </div>
          <div style="display:flex;gap:8px;flex-shrink:0">
            <button class="btn btn-ghost btn-xs" onclick="editCompanyItem(${item.id})">编辑</button>
            <button class="btn btn-danger btn-xs" onclick="deleteCompanyItem(${item.id})">删除</button>
          </div>
        </div>
      </div>`;
    }
    container.innerHTML = html;

    // Drag-and-drop reorder
    let dragSrcEl = null;
    const itemsEls = container.querySelectorAll('.company-item');
    itemsEls.forEach(el => {
      el.addEventListener('dragstart', function(e) {
        dragSrcEl = this;
        this.style.opacity = '0.4';
        e.dataTransfer.effectAllowed = 'move';
      });
      el.addEventListener('dragend', function() {
        this.style.opacity = '1';
        itemsEls.forEach(c => c.classList.remove('drag-over'));
      });
      el.addEventListener('dragover', function(e) {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        itemsEls.forEach(c => c.classList.remove('drag-over'));
        this.classList.add('drag-over');
      });
      el.addEventListener('drop', async function(e) {
        e.preventDefault();
        this.classList.remove('drag-over');
        if (dragSrcEl && dragSrcEl !== this) {
          const parent = container;
          const siblings = [...parent.querySelectorAll('.company-item')];
          const fromIdx = siblings.indexOf(dragSrcEl);
          const toIdx = siblings.indexOf(this);
          if (fromIdx < toIdx) {
            this.parentNode.insertBefore(dragSrcEl, this.nextSibling);
          } else {
            this.parentNode.insertBefore(dragSrcEl, this);
          }
          // Send new order
          const reordered = [...parent.querySelectorAll('.company-item')];
          const payload = reordered.map((el, idx) => ({
            id: parseInt(el.dataset.id),
            sort_order: idx,
          }));
          try {
            await API.request('POST', '/api/bid/company-info/reorder', payload);
          } catch (err) {
            showToast('排序保存失败', 'error');
            loadCompanyItems(); // revert
          }
        }
        dragSrcEl = null;
      });
    });
  } catch (e) {
    container.innerHTML = `<p style="color:var(--danger);font-size:14px">加载失败: ${escapeHtml(e.message)}</p>`;
  }
}

async function saveCompanyItem() {
  const config = COMPANY_CATEGORY_CONFIG[_companyCategory];
  if (!config) return;

  let title;
  if (_companyCategory === 'basic_info') {
    const company = _companies.find(c => c.id === _currentCompanyId);
    title = company ? company.name : '单位简介';
  } else {
    const titleField = document.getElementById('field-title');
    title = titleField ? titleField.value.trim() : '';
    if (!title) {
      showToast('请输入名称/标题', 'error');
      return;
    }
  }

  const content = {};
  for (const field of config.fields) {
    if (field.key === 'title') continue;
    const el = document.getElementById(`field-${field.key}`);
    if (el) content[field.key] = el.value.trim();
  }

  if (_companyCategory === 'performance') {
    if (content.contract_type === '承揽') delete content.delegate_name;
    else if (content.contract_type === '委托') delete content.client_name;
  }

  const sortOrder = 0;

  try {
    if (_companyEditId) {
      await API.request('PUT', `/api/bid/company-info/${_companyEditId}`, {
        category: _companyCategory,
        title,
        content: JSON.stringify(content),
        sort_order: sortOrder,
      });
      showToast('已更新', 'success');
    } else {
      const result = await API.request('POST', '/api/bid/company-info', {
        company_id: _currentCompanyId,
        category: _companyCategory,
        title,
        content: JSON.stringify(content),
        file_paths: '{}',
        sort_order: sortOrder,
      });
      _companyEditId = result.id;
      showToast('已添加', 'success');
    }
    const activeBtn = document.querySelector('.company-cat-btn.active');
    if (activeBtn) {
      await loadCompanyItems();
      if (_companyEditId) {
        const data = await API.request('GET', `/api/bid/company-info?category=${_companyCategory}${_currentCompanyId ? '&company_id=' + _currentCompanyId : ''}`);
        const item = data.items.find(i => i.id === _companyEditId);
        if (item) {
          renderCompanyForm(activeBtn.dataset.cat, item);
          document.getElementById('company-cancel-btn').style.display = '';
          updateCompanyFormTitle();
        }
      }
    }
  } catch (e) {
    showToast('保存失败: ' + e.message, 'error');
  }
}

async function editCompanyItem(id) {
  try {
    const data = await API.request('GET', `/api/bid/company-info${_currentCompanyId ? '?company_id=' + _currentCompanyId : ''}`);
    const item = data.items.find(i => i.id === id);
    if (!item) { showToast('未找到条目', 'error'); return; }

    _companyEditId = id;
    _companyEditData = item;

    document.querySelectorAll('.company-cat-btn').forEach(b => {
      b.classList.toggle('active', b.dataset.cat === item.category);
    });
    _companyCategory = item.category;

    renderCompanyForm(item.category, item);
    updateCompanyFormTitle();
    document.getElementById('company-cancel-btn').style.display = '';

    document.querySelector('.upload-form').scrollIntoView({ behavior: 'smooth' });
  } catch (e) {
    showToast('加载失败: ' + e.message, 'error');
  }
}

async function deleteCompanyItem(id) {
  if (!confirm('确定删除此条目？')) return;
  try {
    await API.request('DELETE', `/api/bid/company-info/${id}`);
    showToast('已删除', 'success');
    loadCompanyItems();
  } catch (e) {
    showToast('删除失败: ' + e.message, 'error');
  }
}

async function loadCompanies() {
  try {
    const data = await API.request('GET', '/api/bid/companies');
    _companies = data.items || [];
    const selector = document.getElementById('company-selector');
    if (!selector) return;
    selector.innerHTML = '<option value="">-- 选择公司 --</option>' +
      _companies.map(c => `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join('');

    const saved = localStorage.getItem('_selectedCompanyId');
    if (saved && _companies.some(c => c.id == saved)) {
      selector.value = saved;
    } else if (_companies.length > 0) {
      selector.value = _companies[0].id;
    }
    _currentCompanyId = parseInt(selector.value) || null;
    localStorage.setItem('_selectedCompanyId', _currentCompanyId);

    document.getElementById('edit-company-btn').style.display = _currentCompanyId ? '' : 'none';
    document.getElementById('delete-company-btn').style.display = _currentCompanyId ? '' : 'none';
  } catch (e) {
    console.error('Failed to load companies:', e);
    showToast('加载公司列表失败', 'error');
  }
}

function showAddCompanyDialog() {
  const name = prompt('请输入公司名称：');
  if (!name || !name.trim()) return;
  API.request('POST', '/api/bid/companies', { name: name.trim() }).then(() => {
    showToast('公司已添加', 'success');
    loadCompanies();
  }).catch(e => showToast('添加失败: ' + e.message, 'error'));
}

function showEditCompanyDialog() {
  if (!_currentCompanyId) return;
  const company = _companies.find(c => c.id === _currentCompanyId);
  if (!company) return;
  const name = prompt('编辑公司名称：', company.name);
  if (!name || !name.trim()) return;
  API.request('PUT', `/api/bid/companies/${_currentCompanyId}`, { name: name.trim() }).then(() => {
    showToast('公司已更新', 'success');
    loadCompanies();
  }).catch(e => showToast('更新失败: ' + e.message, 'error'));
}

async function deleteCurrentCompany() {
  if (!_currentCompanyId) return;
  const company = _companies.find(c => c.id === _currentCompanyId);
  if (!confirm(`确定删除公司"${company ? company.name : ''}"及其全部企业信息？`)) return;
  try {
    await API.request('DELETE', `/api/bid/companies/${_currentCompanyId}`);
    showToast('公司已删除', 'success');
    _currentCompanyId = null;
    localStorage.removeItem('_selectedCompanyId');
    loadCompanies();
    _companyEditId = null;
    resetCompanyForm();
    loadCompanyItems();
  } catch (e) {
    showToast('删除失败: ' + e.message, 'error');
  }
}

// Extend initAdminPage to include company info — handled inline in initAdminPage