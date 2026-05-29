// ── API 基础配置 ──
const API = {
  async request(method, path, body = null) {
    const headers = { 'Content-Type': 'application/json' };
    const opts = { method, headers, credentials: 'include' };
    if (body) opts.body = JSON.stringify(body);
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
  async searchAnswerStream(query, topK, onChunk, onDone, onError) {
    try {
      const resp = await fetch(`/api/search/answer?query=${encodeURIComponent(query)}&top_k=${topK}`, {
        credentials: 'include'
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
      const withImages = text.replace(/!\[([^\]]*)\]\(figure:\/\/(\d+)\)/g,
        (match, alt, figId) => {
          const label = alt || '图表';
          return `<figure class="result-figure-wrapper"><img src="/api/documents/${docId}/figure/${figId}" alt="${escapeHtml(label)}" class="result-figure" loading="lazy"><figcaption>${escapeHtml(label)}</figcaption></figure>`;
        }
      );
      const noStrikethrough = withImages.replace(/~/g, '&#126;');
      let html = marked.parse(noStrikethrough, { breaks: true });
      html = html.replace(/<table>/g, '<div class="result-table-wrapper"><span class="result-table-label">表格</span><table>');
      html = html.replace(/<\/table>/g, '</table></div>');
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

  async function doSearch() {
    const query = searchInput.value.trim();
    if (!query) return;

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
          }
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
        <div style="font-size:13px;color:var(--text-secondary);margin-bottom:12px;padding:10px 14px;background:var(--bg);border-radius:8px;border:1px solid var(--border-subtle)">
          <div style="font-weight:600;color:var(--accent-soft);margin-bottom:4px">${escapeHtml(source)} ${escapeHtml(clauseInfo)}</div>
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

  function renderCatalog(data) {
    if (!data.groups || data.groups.length === 0) {
      document.getElementById('catalog-content').innerHTML = '<p style="color:var(--text-muted);font-size:14px">暂无已处理的规范文档</p>';
      return;
    }
    let html = `<p style="font-size:12px;color:var(--text-muted);margin-bottom:16px;font-family:var(--font-mono)">共 ${data.total} 部规范</p>`;
    for (const group of data.groups) {
      html += `<div class="catalog-group">`;
      html += `<span class="catalog-group-header">${escapeHtml(group.prefix)}</span>`;
      html += `<span style="font-size:11px;color:var(--text-muted);margin-left:6px;font-family:var(--font-mono)">${group.documents.length} 部</span>`;
      for (const doc of group.documents) {
        html += `
          <div class="catalog-item" onclick="searchByDoc('${escapeHtml(doc.title)}')">
            <div>
              <span class="doc-title">${escapeHtml(doc.title)}</span>
              <span class="doc-code">${escapeHtml(doc.code || '')}</span>
            </div>
            <div class="doc-meta">${doc.page_count}页 · ${doc.clause_count}条</div>
          </div>
        `;
      }
      html += `</div>`;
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

  async function loadDocuments() {
    docTable.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>';
    try {
      const data = await API.getDocuments();
      window._allDocuments = data.documents || [];
      renderDocumentRows(data.documents);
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
        <tr>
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
        return `<span class="status-badge status-done">已结构化 ${clauses} 条 · 已chunk ${chunks} 个</span>`;
      }
      if (doc.md_status === 'reviewed') {
        return `<span class="status-badge status-done">已审核 · ${doc.page_count} 页</span>`;
      }
      return `<span class="status-badge status-done">待结构化 · ${doc.page_count} 页</span>`;
    }
    return `<span class="status-badge status-pending">${label}</span>`;
  }

  const statusTimer = setInterval(async () => {
    const rows = docTable.querySelectorAll('tr');
    let hasProcessing = false;
    for (const row of rows) {
      if (row.textContent.includes('处理中') || row.textContent.includes('结构化中')) {
        hasProcessing = true; break;
      }
    }
    if (hasProcessing) loadDocuments();
  }, 3000);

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
      ? `<p style="margin-top:12px"><strong>用户选中的文字：</strong></p><p style="background:var(--accent-dim);color:var(--accent-soft);padding:8px 12px;border-radius:6px;margin-top:4px;font-size:13px">${escapeHtml(selectedText)}</p>`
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
    await API.put(`/api/documents/${mdReviewState.docId}/standards-md`, { content_md: content });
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
    const res = await API.post(`/api/documents/${mdReviewState.docId}/split-local`);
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
                ? 'border:2px solid var(--accent-soft)'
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
  if (tab === 'writing') {
    initChat();
  }
}

// ═══════════════════════════════════════════
// WRITING ASSISTANT
// ═══════════════════════════════════════════

let waCurrentTab = 'paste';
let waSelectedFile = null;
let waCurrentResult = null;

function switchWaTab(tab) {
  waCurrentTab = tab;
  document.querySelectorAll('.wa-tab').forEach(t => {
    t.classList.toggle('active', t.dataset.tab === tab);
  });
  document.querySelectorAll('.wa-tab-content').forEach(c => {
    c.classList.toggle('active', c.id === 'wa-tab-' + tab);
  });
}

function handleWaFileSelect(event) {
  const file = event.target.files[0];
  if (!file) return;
  waSelectedFile = file;
  const filenameEl = document.getElementById('wa-upload-filename');
  if (filenameEl) {
    filenameEl.textContent = file.name;
  }
}

// Drag and drop for upload area
(function initWaDragDrop() {
  const uploadArea = document.getElementById('wa-upload-area');
  const fileInput = document.getElementById('wa-file-input');
  if (!uploadArea || !fileInput) return;

  uploadArea.addEventListener('click', () => fileInput.click());

  uploadArea.addEventListener('dragover', (e) => {
    e.preventDefault();
    uploadArea.classList.add('dragover');
  });

  uploadArea.addEventListener('dragleave', () => {
    uploadArea.classList.remove('dragover');
  });

  uploadArea.addEventListener('drop', (e) => {
    e.preventDefault();
    uploadArea.classList.remove('dragover');
    const files = e.dataTransfer.files;
    if (files.length > 0) {
      fileInput.files = files;
      waSelectedFile = files[0];
      const filenameEl = document.getElementById('wa-upload-filename');
      if (filenameEl) {
        filenameEl.textContent = files[0].name;
      }
    }
  });
})();

async function submitWritingAssistant() {
  const docType = document.getElementById('wa-doc-type').value;
  const checkFormat = document.getElementById('wa-opt-format').checked;
  const checkLanguage = document.getElementById('wa-opt-language').checked;
  const checkError = document.getElementById('wa-opt-error').checked;
  const btn = document.getElementById('wa-submit-btn');

  let body;

  const optionsJson = JSON.stringify({
    check_format: checkFormat,
    check_language: checkLanguage,
    check_errors: checkError
  });

  if (waCurrentTab === 'paste') {
    const text = document.getElementById('wa-paste-text').value.trim();
    if (!text) {
      showToast('请输入公文文本', 'error');
      return;
    }
    body = new FormData();
    body.append('doc_type', docType);
    body.append('input_method', 'paste');
    body.append('input_text', text);
    body.append('options', optionsJson);
  } else {
    if (!waSelectedFile) {
      showToast('请选择要上传的文件', 'error');
      return;
    }
    body = new FormData();
    body.append('doc_type', docType);
    body.append('input_method', 'upload');
    body.append('file', waSelectedFile);
    body.append('options', optionsJson);
  }

  // Show loading, hide input
  document.getElementById('wa-step-input').style.display = 'none';
  document.getElementById('wa-step-loading').style.display = 'block';
  document.getElementById('wa-step-result').style.display = 'none';

  if (btn) {
    btn.disabled = true;
    btn.textContent = '处理中...';
  }

  try {
    const resp = await fetch('/api/writing/assist', {
      method: 'POST',
      credentials: 'include',
      body: body
    });
    if (resp.status === 401) {
      localStorage.removeItem('user');
      window.location.href = '/static/login.html';
      return;
    }
    const data = await resp.json();
    if (!resp.ok) {
      const detail = data.detail || `HTTP ${resp.status}`;
      const msg = typeof detail === 'string' ? detail
        : Array.isArray(detail) ? detail.map(e => e.msg).join('; ')
        : '请求失败';
      throw new Error(msg);
    }
    waCurrentResult = data;
    renderWaResult(data);
  } catch (e) {
    showToast('提交失败: ' + e.message, 'error');
    resetWritingAssistant();
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = '开始修改';
    }
  }
}

function renderWaResult(data) {
  document.getElementById('wa-step-loading').style.display = 'none';
  document.getElementById('wa-step-result').style.display = 'block';

  // Summary (only for upload route)
  const summaryEl = document.getElementById('wa-result-summary');
  if (data.input_method === 'upload' && data.changes && data.changes.length > 0) {
    const counts = { error: 0, warning: 0, suggestion: 0 };
    for (const c of data.changes) {
      if (counts[c.severity] !== undefined) counts[c.severity]++;
    }
    summaryEl.innerHTML = `
      <div class="wa-summary-card">
        <div class="wa-summary-count error">${counts.error}</div>
        <div class="wa-summary-label">错误</div>
      </div>
      <div class="wa-summary-card">
        <div class="wa-summary-count warning">${counts.warning}</div>
        <div class="wa-summary-label">警告</div>
      </div>
      <div class="wa-summary-card">
        <div class="wa-summary-count suggestion">${counts.suggestion}</div>
        <div class="wa-summary-label">建议</div>
      </div>
    `;
  } else {
    summaryEl.innerHTML = '';
  }

  // Revised text
  const revisedEl = document.getElementById('wa-revised-text');
  revisedEl.textContent = data.revised_text || '';

  // Changes list
  const changesEl = document.getElementById('wa-changes-list');
  if (data.changes && data.changes.length > 0) {
    let html = '';
    for (let i = 0; i < data.changes.length; i++) {
      const c = data.changes[i];
      html += `
        <div class="wa-change-item">
          <div class="wa-change-header">
            <span class="wa-change-num">${i + 1}</span>
            <span class="wa-change-badge ${escapeHtml(c.severity)}">${severityLabel(c.severity)}</span>
            <span class="wa-change-type">${typeLabel(c.type)}</span>
          </div>
          <div class="wa-change-original">${escapeHtml(c.original || '')}</div>
          <div class="wa-change-revised">${escapeHtml(c.revised || '')}</div>
          <div class="wa-change-reason">${escapeHtml(c.reason || '')}</div>
          ${c.source ? `<div class="wa-change-source">来源: ${escapeHtml(c.source)}</div>` : ''}
        </div>
      `;
    }
    changesEl.innerHTML = html;
  } else {
    changesEl.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:40px 20px">未发现需要修改的内容</p>';
  }

  // Download button
  const downloadBtn = document.getElementById('wa-download-btn');
  if (downloadBtn) {
    if (data.word_download_url) {
      downloadBtn.style.display = 'inline-flex';
      downloadBtn.onclick = () => {
        window.location.href = data.word_download_url;
      };
    } else if (data.session_id) {
      downloadBtn.style.display = 'inline-flex';
      downloadBtn.onclick = () => {
        window.location.href = `/api/writing/${data.session_id}/download`;
      };
    } else {
      downloadBtn.style.display = 'none';
    }
  }
}

function resetWritingAssistant() {
  waCurrentResult = null;
  waSelectedFile = null;
  document.getElementById('wa-paste-text').value = '';
  document.getElementById('wa-upload-filename').textContent = '';
  document.getElementById('wa-file-input').value = '';
  document.getElementById('wa-step-input').style.display = 'block';
  document.getElementById('wa-step-loading').style.display = 'none';
  document.getElementById('wa-step-result').style.display = 'none';
  document.getElementById('wa-result-summary').innerHTML = '';
  document.getElementById('wa-revised-text').textContent = '';
  document.getElementById('wa-changes-list').innerHTML = '';
}

function copyWaResult() {
  const text = document.getElementById('wa-revised-text').textContent;
  if (!text) return;
  navigator.clipboard.writeText(text).then(() => {
    showToast('已复制到剪贴板', 'success');
  }).catch(() => {
    showToast('复制失败', 'error');
  });
}

function severityLabel(sev) {
  const map = { error: '错误', warning: '警告', suggestion: '建议' };
  return map[sev] || sev;
}

function typeLabel(type) {
  const map = { format: '格式', language: '用语', error: '错误', structure: '结构' };
  return map[type] || type;
}

// ═══════════════════════════════════════════
// WRITING WORKBENCH — Guided Chat
// ═══════════════════════════════════════════

let wbCurrentSessionId = null;
let wbCurrentState = 'chatting'; // chatting | outline | draft
let wbCurrentOutline = [];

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
  const outlineCard = document.getElementById('outline-card');
  if (outlineCard) outlineCard.style.display = 'none';
  const chatView = document.getElementById('chat-view');
  if (chatView) chatView.style.display = 'flex';
  const draftView = document.getElementById('draft-view');
  if (draftView) draftView.style.display = 'none';

  // Show welcome message
  appendMessage('assistant', '你好，我是你的公文写作助手。今天想写什么材料？简单描述一下就好。');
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
document.addEventListener('DOMContentLoaded', function() {
  const chatInput = document.getElementById('chat-input');
  if (chatInput) {
    chatInput.addEventListener('input', function() {
      this.style.height = 'auto';
      this.style.height = Math.min(this.scrollHeight, 120) + 'px';
    });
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
  showLoading('正在检索参考资料并生成初稿...');

  try {
    const draftResp = await API.request('POST', `/api/writing/chat/${wbCurrentSessionId}/confirm-outline`, {
      session_id: wbCurrentSessionId,
      outline: outline,
    });

    wbCurrentState = 'draft';
    wbCurrentOutline = outline;

    const editor = document.getElementById('draft-editor');
    if (editor) editor.innerHTML = escapeHtml(draftResp.final_text || '').replace(/\n/g, '<br>');

    const chatView = document.getElementById('chat-view');
    if (chatView) chatView.style.display = 'none';
    const draftView = document.getElementById('draft-view');
    if (draftView) draftView.style.display = 'flex';

    const titleEl = document.getElementById('draft-title');
    if (titleEl) {
      titleEl.textContent = draftResp.final_text ? draftResp.final_text.split('\n')[0].substring(0, 30) : '未命名文稿';
    }

    showToast('文稿已生成', 'success');
  } catch (e) {
    showToast('生成失败: ' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function regenerateOutline() {
  const outlineCard = document.getElementById('outline-card');
  if (outlineCard) outlineCard.style.display = 'none';
  appendMessage('assistant', '好的，请告诉我需要调整的方向，我会重新生成提纲。');
}

// ── Draft View ──

function backToChat() {
  const draftView = document.getElementById('draft-view');
  if (draftView) draftView.style.display = 'none';
  const chatView = document.getElementById('chat-view');
  if (chatView) chatView.style.display = 'flex';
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

document.addEventListener('selectionchange', function() {
  const selected = getSelectedText();
  const editor = document.getElementById('draft-editor');

  if (selected && selected.length > 5 && editor && editor.contains(document.activeElement)) {
    if (!_polishFloatBtn) {
      _polishFloatBtn = document.createElement('button');
      _polishFloatBtn.className = 'btn btn-primary btn-sm';
      _polishFloatBtn.textContent = 'AI 润色';
      _polishFloatBtn.style.cssText = 'position:fixed;z-index:200;padding:4px 12px;font-size:13px;border-radius:6px;box-shadow:0 2px 8px rgba(0,0,0,0.15);';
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
});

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
  if (!popup || !diffEl) return;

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
    html += `<div style="margin-top:12px;padding:12px;background:var(--bg);border-radius:8px;">${escapeHtml(resp.polished_text).replace(/\n/g, '<br>')}</div>`;
  }

  diffEl.innerHTML = html;
  popup.style.display = 'flex';
}

function closePolishPopup() {
  const popup = document.getElementById('polish-popup');
  if (popup) popup.style.display = 'none';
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

function exportWorkbenchWord() {
  if (!wbCurrentSessionId) {
    showToast('无活动会话', 'error');
    return;
  }
  window.location.href = `/api/writing/${wbCurrentSessionId}/download`;
}