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
  async uploadBatch(files) {
    const formData = new FormData();
    for (const f of files) formData.append('files', f);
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
      let html = marked.parse(withImages, { breaks: true });
      html = html.replace(/<table>/g, '<div class="result-table-wrapper"><span class="result-table-label">表格</span><table>');
      html = html.replace(/<\/table>/g, '</table></div>');
      return html;
    } catch (e) { /* fall through to plain text */ }
  }
  return escapeHtml(text).replace(/\n/g, '<br>');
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
  const summaryBtn = document.getElementById('summary-btn');
  const summaryContent = document.getElementById('summary-content');
  const summaryPanel = document.getElementById('summary-panel');

  let lastResults = [];

  async function doSearch() {
    const query = searchInput.value.trim();
    if (!query) return;
    resultsContainer.innerHTML = '<div class="empty-state"><p>搜索中...</p><p class="empty-sub">正在检索规范数据库</p></div>';
    summaryContent.innerHTML = '';
    summaryBtn.style.display = 'none';

    try {
      const data = await API.search(query);
      lastResults = data.results;
      renderResults(data, query);
      summaryBtn.style.display = data.total > 0 ? 'block' : 'none';
    } catch (e) {
      resultsContainer.innerHTML = '<div class="empty-state"><p>搜索出错，请重试</p></div>';
    }
  }

  function renderFigures(figures, docId) {
    if (!figures || figures.length === 0) return '';
    const typeLabels = { table: '表格', figure: '图片', equation: '公式' };
    let html = '<div class="result-figures">';
    for (const fig of figures) {
      const label = typeLabels[fig.figure_type] || fig.figure_type || '图表';
      html += `<div class="result-figure-item result-figure-item--${fig.figure_type}">
        <span class="result-figure-badge">${escapeHtml(label)}</span>
        <img src="/api/documents/${docId}/figure/${fig.id}" alt="${escapeHtml(fig.caption || label)}" loading="lazy" class="result-figure-thumb" onclick="this.classList.toggle('expanded')">
        ${fig.caption ? `<span class="result-figure-caption">${escapeHtml(fig.caption)}</span>` : ''}
      </div>`;
    }
    html += '</div>';
    return html;
  }

  function renderResults(data, query) {
    if (data.total === 0) {
      resultsContainer.innerHTML = '<div class="empty-state"><div class="empty-icon"></div><p>未找到相关条款</p><p class="empty-sub">试试更换关键词搜索</p></div>';
      return;
    }
    let html = '';
    html += `<div class="results-section-header fade-in">
      <h3>搜索结果</h3>
      <span class="results-count">共 ${data.total} 条</span>
    </div>`;
    for (let i = 0; i < data.results.length; i++) {
      const item = data.results[i];
      const source = [item.document.code, item.document.title].filter(Boolean).join(' ');
      const bodyHtml = renderMarkdown(item.content, item.doc_id);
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
            ${item.page_number && item.doc_id ? '<span class="preview-link">查看原图 →</span>' : ''}
          </div>
        </div>
      `;
    }
    resultsContainer.innerHTML = html;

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
        openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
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
        openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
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
  const resultsLayout = document.getElementById('results-layout');

  let previewState = null;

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

  // AI Summary
  summaryBtn.addEventListener('click', async () => {
    const clauseIds = lastResults.map(r => r.clause_id);
    const query = searchInput.value.trim();
    summaryContent.innerHTML = '<p class="summary-loading">正在生成总结...</p>';
    summaryBtn.disabled = true;
    summaryBtn.classList.add('loading');

    try {
      const resp = await API.ask(query, clauseIds);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let text = '';

      const processSSE = async () => {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          const chunk = decoder.decode(value, { stream: true });
          const lines = chunk.split('\n');
          for (const line of lines) {
            if (line.startsWith('data: ')) {
              try {
                const data = JSON.parse(line.slice(6));
                if (data.choices && data.choices[0].delta.content) {
                  text += data.choices[0].delta.content;
                  summaryContent.innerHTML = formatSummary(text);
                }
              } catch (e) { /* skip non-JSON lines */ }
            }
          }
        }
        summaryContent.innerHTML = formatSummary(text);
        summaryBtn.disabled = false;
        summaryBtn.classList.remove('loading');
        summaryBtn.textContent = '刷新总结';
      };
      processSSE().catch(() => {
        summaryContent.innerHTML = '<p class="summary-error">总结生成出错</p>';
        summaryBtn.disabled = false;
        summaryBtn.classList.remove('loading');
        summaryBtn.textContent = 'AI 总结要点';
      });
    } catch (e) {
      summaryContent.innerHTML = '<p class="summary-error">总结生成出错</p>';
      summaryBtn.disabled = false;
      summaryBtn.classList.remove('loading');
      summaryBtn.textContent = 'AI 总结要点';
    }
  });

  function formatSummary(text) {
    let html = escapeHtml(text);
    html = html.replace(/^(\d+[\.\、])/gm, '<li>$1');
    html = html.replace(/\n/g, '<br>');
    if (html.includes('<li>')) {
      html = '<ul>' + html.replace(/<br>/g, '') + '</ul>';
    }
    return html;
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

    if (doc.status === 'done') {
      return `<span class="status-badge status-done">${doc.page_count} 页</span>`;
    }
    if (doc.status === 'failed') {
      return `<span class="status-badge status-failed">失败</span>`;
    }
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
    return `<span class="status-badge status-pending">${label}</span>`;
  }

  const statusTimer = setInterval(async () => {
    const rows = docTable.querySelectorAll('tr');
    let hasProcessing = false;
    for (const row of rows) {
      if (row.textContent.includes('处理中')) { hasProcessing = true; break; }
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

  // 上传表单类型切换：动态调整标签文案
  const docTypeSelect = document.getElementById('upload-doc-type');
  if (docTypeSelect) {
    docTypeSelect.addEventListener('change', function() {
      const isStandard = this.value === '规范';
      document.getElementById('upload-title-label').textContent = isStandard ? '规范名称 *' : '文档名称 *';
      document.getElementById('upload-code-label').textContent = isStandard ? '规范编号 *' : '文档编号 *';
      uploadForm.querySelector('input[name="code"]').placeholder = isStandard ? '如：GB/T 7929-2017' : '请输入文档编号';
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
      // 重置标签回默认值
      document.getElementById('upload-title-label').textContent = '规范名称 *';
      document.getElementById('upload-code-label').textContent = '规范编号 *';
      uploadForm.querySelector('input[name="code"]').placeholder = '如：GB/T 7929-2017';
      if (docTypeSelect) docTypeSelect.value = '规范';
      loadDocuments();
      showToast('上传成功，后台正在处理 OCR', 'success');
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
      const result = await API.uploadBatch(Array.from(files));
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
  initReviewModule();
  initMdReviewModule();
}

// ── Clause Review ──

let reviewState = { docId: null, clauses: [], currentIndex: 0, zoomLevel: 1 };

function initReviewModule() {
  const docSelect = document.getElementById('review-doc-select');
  const pageFilter = document.getElementById('review-page-filter');
  const statusFilter = document.getElementById('review-status-filter');
  const saveBtn = document.getElementById('review-save-btn');
  const prevBtn = document.getElementById('review-prev-btn');
  const nextBtn = document.getElementById('review-next-btn');

  if (!docSelect) return;  // not on admin page

  docSelect.addEventListener('change', e => {
    if (e.target.value) openReviewDocument(parseInt(e.target.value));
  });

  pageFilter.addEventListener('change', e => {
    const pg = parseInt(e.target.value);
    if (pg && reviewState.clauses.length) {
      const idx = reviewState.clauses.findIndex(c => c.page_number >= pg);
      if (idx >= 0) loadReviewClause(idx);
    }
  });

  statusFilter.addEventListener('change', e => {
    if (reviewState.docId) {
      API.get(`/api/documents/${reviewState.docId}/clauses?limit=500&status=${e.target.value}`)
        .then(data => {
          reviewState.clauses = data.items;
          reviewState.currentIndex = 0;
          renderClauseList();
          if (data.items.length) loadReviewClause(0);
        }).catch(err => console.error('filter clauses:', err));
    }
  });

  saveBtn.addEventListener('click', saveReviewClause);
  prevBtn.addEventListener('click', () => reviewNav(-1));
  nextBtn.addEventListener('click', () => reviewNav(1));
  document.getElementById('review-delete-btn').addEventListener('click', async () => {
    const c = reviewState.clauses[reviewState.currentIndex];
    if (!c || !confirm(`确认删除条款 #${c.id}（第${c.page_number}页）？\\n此操作不可撤销。`)) return;
    try {
      await API.request('DELETE', `/api/documents/clauses/${c.id}`);
      reviewState.clauses.splice(reviewState.currentIndex, 1);
      if (reviewState.clauses.length === 0) {
        document.getElementById('review-form-panel').innerHTML = '<p style=\"padding:32px;text-align:center;color:var(--text-muted)\">所有条款已删除</p>';
        return;
      }
      const newIdx = Math.min(reviewState.currentIndex, reviewState.clauses.length - 1);
      await openReviewDocument(reviewState.docId);
      loadReviewClause(newIdx);
      showToast('已删除', 'success');
    } catch (e) {
      showToast('删除失败: ' + (e.message || '未知错误'), 'error');
    }
  });
  document.getElementById('review-edit-toggle').addEventListener('click', () => {
    const display = document.getElementById('review-content-display');
    const edit = document.getElementById('review-content-edit');
    const btn = document.getElementById('review-edit-toggle');
    if (edit.style.display === 'none') {
      display.style.display = 'none';
      edit.style.display = 'block';
      btn.textContent = '预览';
    } else {
      // Update rendered preview before switching back
      display.innerHTML = renderReviewContent(edit.value, reviewState.docId);
      display.style.display = 'block';
      edit.style.display = 'none';
      btn.textContent = '编辑正文';
    }
  });
  document.getElementById('review-zoom-in').addEventListener('click', () => reviewZoom(0.25));
  document.getElementById('review-zoom-out').addEventListener('click', () => reviewZoom(-0.25));
  document.getElementById('review-zoom-reset').addEventListener('click', () => { reviewState.zoomLevel = 1; document.getElementById('review-page-image').style.transform = 'scale(1)'; });

  document.addEventListener('keydown', e => {
    const tab = document.getElementById('tab-review');
    if (!tab || !tab.classList.contains('active')) return;
    if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); saveReviewClause(); }
    if (e.key === 'ArrowLeft' && !e.target.closest('input,textarea')) reviewNav(-1);
    if (e.key === 'ArrowRight' && !e.target.closest('input,textarea')) reviewNav(1);
  });

  document.getElementById('review-insert-figure')?.addEventListener('click', () => {
    if (reviewState.docId) openFigureBrowser(reviewState.docId, 'review-content-edit');
    else showToast('请先选择规范', 'error');
  });

  document.querySelector('[data-tab="review"]')?.addEventListener('click', loadReviewDocs);
}

async function loadReviewDocs() {
  try {
    const data = await API.get('/api/documents');
    const sel = document.getElementById('review-doc-select');
    sel.innerHTML = '<option value="">请选择规范...</option>';
    for (const doc of data.documents || []) {
      if (doc.status === 'done') {
        sel.innerHTML += `<option value="${doc.id}">${escapeHtml((doc.code || '') + ' ' + (doc.title || ''))}</option>`;
      }
    }
  } catch (e) {
    console.error('loadReviewDocs:', e);
  }
}

async function openReviewDocument(docId) {
  reviewState.docId = docId;
  reviewState.currentIndex = 0;
  reviewState.zoomLevel = 1;

  try {
    const data = await API.get(`/api/documents/${docId}/clauses?limit=500`);
    reviewState.clauses = data.items;
  } catch (e) {
    console.error('load clauses:', e);
    return;
  }

  try {
    const stats = await API.get(`/api/documents/${docId}/clauses/stats`);
    document.getElementById('review-stats').textContent = `共 ${stats.total} 条，已审核 ${stats.corrected} 条`;
  } catch (e) { /* ignore */ }

  renderClauseList();
  if (reviewState.clauses.length) loadReviewClause(0);
}

function renderClauseList() {
  const container = document.getElementById('review-clause-list');
  let html = '';
  for (let i = 0; i < reviewState.clauses.length; i++) {
    const c = reviewState.clauses[i];
    const cls = ['review-clause-item',
      i === reviewState.currentIndex ? 'current' : '',
      c.is_corrected ? 'corrected' : ''].filter(Boolean).join(' ');
    html += `<div class="${cls}" data-index="${i}" title="pg${c.page_number} ${c.clause_number || '无编号'}">${i + 1}</div>`;
  }
  container.innerHTML = html;
  container.querySelectorAll('.review-clause-item').forEach(el => {
    el.addEventListener('click', () => loadReviewClause(parseInt(el.dataset.index)));
  });
}

function loadReviewClause(index) {
  reviewState.currentIndex = index;
  const c = reviewState.clauses[index];
  if (!c) return;

  const img = document.getElementById('review-page-image');
  img.src = `/api/documents/${reviewState.docId}/page/${c.page_number}?t=${Date.now()}`;
  img.style.transform = `scale(${reviewState.zoomLevel})`;

  document.getElementById('review-clause-label').textContent = `条款 #${c.id}`;
  document.getElementById('review-clause-number').value = c.clause_number || '';
  document.getElementById('review-clause-title').value = c.clause_title || '';
  // Rendered content display
  document.getElementById('review-content-display').innerHTML = renderReviewContent(c.content, c.doc_id || reviewState.docId);
  document.getElementById('review-content-edit').value = c.content || '';
  document.getElementById('review-content-edit').style.display = 'none';
  document.getElementById('review-content-display').style.display = 'block';
  document.getElementById('review-edit-toggle').textContent = '编辑正文';
  document.getElementById('review-clause-type').value = c.clause_type || 'normal';
  document.getElementById('review-page-number').value = c.page_number || '';
  document.getElementById('review-keywords').value = c.keywords || '';
  document.getElementById('review-chapter-title').value = c.chapter_title || '';
  document.getElementById('review-corrected-badge').style.display = c.is_corrected ? 'inline' : 'none';
  const pg = c.page_number || '?';
  document.getElementById('review-progress').textContent = `第 ${index + 1} / ${reviewState.clauses.length} 条（第 ${pg} 页）`;
  document.getElementById('review-prev-btn').disabled = index === 0;
  document.getElementById('review-next-btn').disabled = index >= reviewState.clauses.length - 1;

  renderClauseList();
}

function renderReviewContent(content, docId) {
  if (!content) return '<span style=\"color:var(--text-muted)\">（无内容）</span>';
  // Use the same renderMarkdown as search results
  if (typeof renderMarkdown === 'function') {
    return renderMarkdown(content, docId);
  }
  return escapeHtml(content).replace(/\n/g, '<br>');
}

async function saveReviewClause() {
  const c = reviewState.clauses[reviewState.currentIndex];
  if (!c) return;

  const body = {
    clause_number: document.getElementById('review-clause-number').value,
    clause_title: document.getElementById('review-clause-title').value,
    content: document.getElementById('review-content-edit').value,
    clause_type: document.getElementById('review-clause-type').value,
    page_number: parseInt(document.getElementById('review-page-number').value) || c.page_number,
    keywords: document.getElementById('review-keywords').value,
    chapter_title: document.getElementById('review-chapter-title').value,
    is_corrected: true,
  };

  try {
    await API.put(`/api/documents/clauses/${c.id}`, body);
    c.is_corrected = true;
    Object.assign(c, body);
    loadReviewClause(reviewState.currentIndex);
    showToast('保存成功', 'success');
    try {
      const stats = await API.get(`/api/documents/${reviewState.docId}/clauses/stats`);
      document.getElementById('review-stats').textContent = `共 ${stats.total} 条，已审核 ${stats.corrected} 条`;
    } catch (e) { /* ignore */ }
    if (reviewState.currentIndex < reviewState.clauses.length - 1) {
      setTimeout(() => loadReviewClause(reviewState.currentIndex + 1), 300);
    }
  } catch (e) {
    showToast('保存失败: ' + (e.message || '未知错误'), 'error');
  }
}

function reviewNav(direction) {
  const newIdx = reviewState.currentIndex + direction;
  if (newIdx >= 0 && newIdx < reviewState.clauses.length) loadReviewClause(newIdx);
}

function reviewZoom(factor) {
  reviewState.zoomLevel = Math.max(0.5, Math.min(3, reviewState.zoomLevel + factor));
  document.getElementById('review-page-image').style.transform = `scale(${reviewState.zoomLevel})`;
}

// ── Markdown Review (Chapter-based) ──

let mdReviewState = {
    docId: null,
    pages: [],          // [{content: string, checked: boolean}] — per-page markdown
    currentPage: 1,     // 1-based index into pages[]
    docPageCount: 0,    // actual PDF page count from document API
    isDirty: false,
};

function initMdReviewModule() {
    const docSelect = document.getElementById('mdreview-doc-select');
    if (!docSelect) return;

    docSelect.addEventListener('change', e => {
        if (e.target.value) openMdReviewDocument(parseInt(e.target.value));
    });

    document.getElementById('mdreview-page-prev').addEventListener('click', () => mdReviewPageNav(-1));
    document.getElementById('mdreview-page-next').addEventListener('click', () => mdReviewPageNav(1));
    document.getElementById('mdreview-save-pages').addEventListener('click', saveAllPages);
    document.getElementById('mdreview-complete').addEventListener('click', completeMdReview);

    // Markdown toolbar buttons
    document.getElementById('mdreview-insert-h2').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '\n## ', ''));
    document.getElementById('mdreview-insert-h3').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '\n### ', ''));
    document.getElementById('mdreview-insert-bold').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '**', '粗体', '**'));
    document.getElementById('mdreview-insert-italic').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '*', '斜体', '*'));
    document.getElementById('mdreview-insert-ul').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '\n- ', ''));
    document.getElementById('mdreview-insert-ol').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '\n1. ', ''));
    document.getElementById('mdreview-insert-table').addEventListener('click', () => insertAtCursor('mdreview-page-editor', '', '\n| 列1 | 列2 | 列3 |\n| --- | --- | --- |\n|  |  |  |\n'));
    document.getElementById('mdreview-insert-figure').addEventListener('click', () => {
        if (mdReviewState.docId) openFigureBrowser(mdReviewState.docId, 'mdreview-page-editor');
        else showToast('请先选择规范', 'error');
    });

    // "已审核" checkbox
    document.getElementById('mdreview-page-checked').addEventListener('change', () => {
        const page = mdReviewState.pages[mdReviewState.currentPage - 1];
        if (page) {
            page.checked = document.getElementById('mdreview-page-checked').checked;
            markDirty();
            if (mdReviewState.docId) updateMdReviewStatus(mdReviewState.docId);
        }
    });

    // Editor change tracking
    document.getElementById('mdreview-page-editor').addEventListener('input', () => {
        markDirty();
    });

    // Load docs when tab is shown
    document.querySelector('[data-tab="mdreview"]')?.addEventListener('click', loadMdReviewDocs);

    // Keyboard: Ctrl+S saves all
    document.addEventListener('keydown', e => {
        const tab = document.getElementById('tab-mdreview');
        if (!tab || !tab.classList.contains('active')) return;
        if ((e.ctrlKey || e.metaKey) && e.key === 's') {
            e.preventDefault();
            saveAllPages();
        }
    });

    // Click-to-zoom on the page image
    const img = document.getElementById('mdreview-page-image');
    let spaceHeld = false;
    let isDragging = false;
    let dragStart = { x: 0, y: 0, scrollLeft: 0, scrollTop: 0 };
    const wrapper = document.getElementById('mdreview-image-wrapper');

    img.addEventListener('click', function () {
        if (spaceHeld) return;
        this.classList.toggle('zoomed');
    });

    // Spacebar + drag to pan when zoomed
    document.addEventListener('keydown', e => {
        if (e.code === 'Space' && e.target.tagName !== 'INPUT' && e.target.tagName !== 'TEXTAREA') {
            const tab = document.getElementById('tab-mdreview');
            if (!tab || !tab.classList.contains('active')) return;
            e.preventDefault();
            spaceHeld = true;
            wrapper.style.cursor = 'grab';
            img.style.cursor = 'grab';
        }
    });
    document.addEventListener('keyup', e => {
        if (e.code === 'Space') {
            spaceHeld = false;
            isDragging = false;
            wrapper.style.cursor = '';
            img.style.cursor = img.classList.contains('zoomed') ? 'zoom-out' : 'zoom-in';
        }
    });

    wrapper.addEventListener('mousedown', e => {
        if (e.button !== 0) return;
        if (spaceHeld || img.classList.contains('zoomed')) {
            isDragging = true;
            dragStart = {
                x: e.clientX,
                y: e.clientY,
                scrollLeft: wrapper.scrollLeft,
                scrollTop: wrapper.scrollTop,
            };
            wrapper.style.cursor = 'grabbing';
            img.style.cursor = 'grabbing';
            wrapper.style.userSelect = 'none';
        }
    });
    document.addEventListener('mousemove', e => {
        if (!isDragging) return;
        e.preventDefault();
        cancelAnimationFrame(wrapper._scrollRaf);
        wrapper._scrollRaf = requestAnimationFrame(() => {
            wrapper.scrollLeft = dragStart.scrollLeft - (e.clientX - dragStart.x);
            wrapper.scrollTop = dragStart.scrollTop - (e.clientY - dragStart.y);
        });
    });
    document.addEventListener('mouseup', () => {
        if (!isDragging) return;
        isDragging = false;
        wrapper.style.userSelect = '';
        if (spaceHeld) {
            wrapper.style.cursor = 'grab';
            img.style.cursor = 'grab';
        } else {
            wrapper.style.cursor = '';
            img.style.cursor = img.classList.contains('zoomed') ? 'zoom-out' : 'zoom-in';
        }
    });
}

async function loadMdReviewDocs() {
    try {
        const data = await API.get('/api/documents');
        const sel = document.getElementById('mdreview-doc-select');
        sel.innerHTML = '<option value="">请选择待审核规范...</option>';
        for (const doc of data.documents || []) {
            if (doc.status === 'done') {
                sel.innerHTML += `<option value="${doc.id}" ${doc.id === mdReviewState.docId ? 'selected' : ''}>${escapeHtml((doc.code || '') + ' ' + (doc.title || ''))}</option>`;
            }
        }
        if (mdReviewState.docId) updateMdReviewStatus(mdReviewState.docId);
    } catch (e) {
        console.error('loadMdReviewDocs:', e);
    }
}

async function updateMdReviewStatus(docId) {
    try {
        const doc = await API.get(`/api/documents/${docId}`);
        const el = document.getElementById('mdreview-status');
        const m = { pending: '待审核', reviewed: '已审核(待结构化)', done: '已完成' };
        // Use local checked count when pages are loaded, otherwise fall back to DB value
        const reviewed = mdReviewState.pages.length > 0
            ? mdReviewState.pages.filter(p => p.checked).length
            : (doc.pages_reviewed || 0);
        const total = doc.page_count || (doc.pages_md ? JSON.parse(doc.pages_md).length : 0);
        el.textContent = `状态: ${m[doc.md_status] || doc.md_status || '-'}  |  已审核 ${reviewed}/${total} 页`;
    } catch { /* ignore */ }
}



function parseContentMdPages(contentMd) {
    const pageRegex = /<!-- page=(\d+) -->/g;
    const pages = [];
    let match = pageRegex.exec(contentMd);

    if (match && match.index > 0) {
        const beforeFirstMarker = contentMd.substring(0, match.index).trim();
        if (beforeFirstMarker) {
            pages.push({ content: beforeFirstMarker, checked: false });
        }
    }

    if (!match) return [{ content: contentMd.trim(), checked: false }];

    let prevMatch = match;
    let nextMatch;
    while ((nextMatch = pageRegex.exec(contentMd)) !== null) {
        const raw = contentMd.substring(prevMatch.index + prevMatch[0].length, nextMatch.index).trim();
        const clean = raw.replace(/\n*---\s*$/, '');
        if (clean) {
            pages.push({ content: clean, checked: false });
        }
        prevMatch = nextMatch;
    }
    const last = contentMd.substring(prevMatch.index + prevMatch[0].length).trim();
    if (last) {
        pages.push({ content: last, checked: false });
    }
    return pages;
}

// ── Open document ──

async function openMdReviewDocument(docId) {
    if (mdReviewState.docId && mdReviewState.docId !== docId) {
        saveCurrentPageToState();
    }

    mdReviewState.docId = docId;
    mdReviewState.currentPage = 1;
    mdReviewState.pages = [];
    mdReviewState.isDirty = false;
    updateUnsavedHint();

    try {
        const doc = await API.get(`/api/documents/${docId}`);
        mdReviewState.docPageCount = doc.page_count || 0;

        let pages = [];
        if (doc.pages_md) {
            try {
                const raw = JSON.parse(doc.pages_md);
                if (Array.isArray(raw)) {
                    pages = raw.map(item => {
                        // New format: {content, checked}  /  Old format: plain string
                        if (typeof item === 'object' && item !== null) {
                            return { content: (item.content || ''), checked: !!item.checked };
                        }
                        return { content: (item || ''), checked: false };
                    });
                }
            } catch (e) {
                console.error('Failed to parse pages_md JSON:', e);
            }
        }
        if (pages.length === 0 && doc.content_md) {
            pages = parseContentMdPages(doc.content_md);
        }

        if (pages.length === 0) {
            showToast('该文档没有 Markdown 内容', 'error');
            document.getElementById('mdreview-main').style.display = 'none';
            return;
        }

        mdReviewState.pages = pages;
        document.getElementById('mdreview-main').style.display = 'flex';
        renderCurrentPage();
        updateMdReviewStatus(docId);
        showToast(`已加载 ${pages.length} 页 OCR 内容`, 'info');
    } catch (e) {
        console.error('openMdReviewDocument:', e);
        showToast('加载失败: ' + (e.message || '未知错误'), 'error');
    }
}

// ── Render current page ──

function renderCurrentPage() {
    const pageIdx = mdReviewState.currentPage - 1;
    const page = mdReviewState.pages[pageIdx];
    if (!page) return;

    const img = document.getElementById('mdreview-page-image');
    img.src = `/api/documents/${mdReviewState.docId}/page/${mdReviewState.currentPage}?t=${Date.now()}`;

    const totalPages = mdReviewState.docPageCount || mdReviewState.pages.length || 0;
    document.getElementById('mdreview-page-info').textContent =
        `第 ${mdReviewState.currentPage} / ${totalPages} 页`;
    document.getElementById('mdreview-page-title').textContent =
        `第 ${mdReviewState.currentPage} 页`;
    document.getElementById('mdreview-page-prev').disabled = mdReviewState.currentPage <= 1;
    document.getElementById('mdreview-page-next').disabled = mdReviewState.currentPage >= totalPages;

    const editor = document.getElementById('mdreview-page-editor');
    editor.value = page.content || '';

    document.getElementById('mdreview-page-checked').checked = page.checked || false;
}

function saveCurrentPageToState() {
    const pageIdx = mdReviewState.currentPage - 1;
    if (pageIdx >= 0 && pageIdx < mdReviewState.pages.length) {
        const editor = document.getElementById('mdreview-page-editor');
        if (editor) {
            mdReviewState.pages[pageIdx].content = editor.value;
        }
    }
}

function mdReviewPageNav(dir) {
    const totalPages = mdReviewState.docPageCount || mdReviewState.pages.length || 0;
    if (totalPages <= 0) return;

    const newPage = mdReviewState.currentPage + dir;
    if (newPage < 1 || newPage > totalPages) return;

    saveCurrentPageToState();
    mdReviewState.currentPage = newPage;
    renderCurrentPage();
}

// ── Save / Dirty tracking ──

function markDirty() {
    mdReviewState.isDirty = true;
    updateUnsavedHint();
}

function updateUnsavedHint() {
    const hint = document.getElementById('mdreview-unsaved-hint');
    if (hint) hint.style.display = mdReviewState.isDirty ? 'inline' : 'none';
}

async function saveAllPages() {
    if (!mdReviewState.docId || mdReviewState.pages.length === 0) return;

    saveCurrentPageToState();

    const pagesData = mdReviewState.pages.map(p => ({
        content: p.content || '',
        checked: p.checked || false,
    }));
    const pagesMdJson = JSON.stringify(pagesData, null, 0);
    const checkedCount = pagesData.filter(p => p.checked).length;

    try {
        await API.put(`/api/documents/${mdReviewState.docId}/pages-md`, {
            pages_md: pagesMdJson,
        });
        mdReviewState.isDirty = false;
        updateUnsavedHint();
        updateMdReviewStatus(mdReviewState.docId);
        showToast(`已保存，${checkedCount}/${mdReviewState.pages.length} 页已审核`, 'success');
    } catch (e) {
        showToast('保存失败: ' + (e.message || '未知错误'), 'error');
    }
}

// ── Complete review (merge pages + trigger structuring) ──

async function completeMdReview() {
    const unchecked = mdReviewState.pages.filter(p => !p.checked).length;
    if (unchecked > 0) {
        if (!confirm(`还有 ${unchecked} 页未标记"已审核"，确定合并并结构化吗？`)) return;
    }

    saveCurrentPageToState();

    const pagesData = mdReviewState.pages.map(p => ({
        content: p.content || '',
        checked: p.checked || false,
    }));
    const pagesMdJson = JSON.stringify(pagesData, null, 0);

    try {
        await API.put(`/api/documents/${mdReviewState.docId}/pages-md`, {
            pages_md: pagesMdJson,
        });
    } catch (e) {
        showToast('保存失败: ' + e.message, 'error');
        return;
    }

    try {
        const result = await API.post(`/api/documents/${mdReviewState.docId}/merge-pages`);
        showToast(`结构化完成，共 ${result.total} 条条款`, 'success');
        updateMdReviewStatus(mdReviewState.docId);
        mdReviewState.isDirty = false;
        updateUnsavedHint();
    } catch (e) {
        showToast('合并/结构化失败: ' + (e.message || '未知错误'), 'error');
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