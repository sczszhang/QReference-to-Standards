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
    resultsContainer.querySelectorAll('.preview-link').forEach((link, index) => {
      link.addEventListener('click', (e) => {
        e.stopPropagation();
        const item = lastResults[index];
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

    // Feedback link click handler
    resultsContainer.querySelectorAll('.feedback-link').forEach((link, index) => {
      link.addEventListener('click', async (e) => {
        e.stopPropagation();
        const item = lastResults[index];
        if (!item || !item.page_number) return;
        await openPreview(item.doc_id, `${item.document.code || ''} ${item.document.title}`.trim(), item.page_number);
        activateAnnotationMode();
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
    docTable.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:32px">加载中...</td></tr>';
    try {
      const data = await API.getDocuments();
      if (data.documents.length === 0) {
        docTable.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:32px">暂无规范文档</td></tr>';
        return;
      }
      let html = '';
      for (const doc of data.documents) {
        const progressHtml = statusProgressHtml(doc);
        html += `
          <tr>
            <td style="color:var(--text-primary);font-weight:500">${escapeHtml(doc.title)}</td>
            <td>${escapeHtml(doc.code || '-')}</td>
            <td style="font-family:var(--font-mono);font-size:12px">${doc.page_count}</td>
            <td>${progressHtml}</td>
            <td style="font-family:var(--font-mono);font-size:12px;color:var(--text-muted)">${doc.created_at || '-'}</td>
            <td><button class="btn btn-danger btn-xs" onclick="deleteDoc(${doc.id})">删除</button></td>
          </tr>
        `;
      }
      docTable.innerHTML = html;
    } catch (e) {
      docTable.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--danger);padding:32px">加载失败</td></tr>';
    }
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
    if (!confirm('确定删除此规范？')) return;
    try {
      await API.deleteDocument(id);
      showToast('已删除', 'success');
      loadDocuments();
    } catch (e) {
      showToast('删除失败：' + e.message, 'error');
    }
  };

  uploadForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const codeInput = uploadForm.querySelector('input[name="code"]');
    if (codeInput && codeInput.value) {
      const codePattern = /^[A-Z]{1,6}(\/[A-Z]{1,6})?\s*\d+(\.\d+)*-\d{4}$/;
      if (!codePattern.test(codeInput.value.trim())) {
        showToast('规范编号格式不正确，示例：GB/T 7929-2017', 'error');
        return;
      }
    }
    const btn = uploadForm.querySelector('button[type="submit"]');
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = '上传中...';
    const formData = new FormData(uploadForm);
    try {
      await API.uploadDocument(formData);
      uploadForm.reset();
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
    document.getElementById('fd-correction').textContent = fb.correction || '(无)';

    document.getElementById('fd-clause-content').value = fb.clause_content || '(无法加载条文内容)';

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
    pages: [],          // [{entityPage, content}] — parsed from content_md
    chapters: [],       // [{id, title, content, originalContent, entityPages, isEditing, isCollapsed, deleted}]
    currentPage: null,  // entity page number currently shown in left panel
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
    document.getElementById('mdreview-save-state').addEventListener('click', saveReviewState);
    document.getElementById('mdreview-complete').addEventListener('click', completeMdReview);

    // Event delegation: chapter list actions
    const list = document.getElementById('mdreview-chapter-list');
    list.addEventListener('click', function (e) {
        const actionBtn = e.target.closest('[data-action]');
        if (actionBtn) {
            const card = actionBtn.closest('[data-chapter-id]');
            if (!card) return;
            const chId = card.dataset.chapterId;
            const action = actionBtn.dataset.action;
            if (action === 'edit') editChapter(chId);
            else if (action === 'save') saveChapter(chId);
            else if (action === 'cancel-edit') cancelEditChapter(chId);
            else if (action === 'merge') mergeChapter(chId);
            else if (action === 'split') splitChapter(chId);
            else if (action === 'toggle-edit') {
                const ch = mdReviewState.chapters.find(c => c.id === chId);
                if (ch && ch.isEditing) saveChapter(chId);
                else editChapter(chId);
            }
            return;
        }
        // Markdown toolbar button
        const tbBtn = e.target.closest('.md-toolbar-btn');
        if (tbBtn) {
            const card = tbBtn.closest('[data-chapter-id]');
            if (!card) return;
            insertMdSyntax(card.dataset.chapterId, tbBtn.dataset.syntax);
        }
    });

    // Chapter title input change
    list.addEventListener('change', function (e) {
        if (e.target.classList.contains('mdreview-chapter-title')) {
            const card = e.target.closest('[data-chapter-id]');
            if (!card) return;
            const ch = mdReviewState.chapters.find(c => c.id === card.dataset.chapterId);
            if (ch) {
                ch.title = e.target.value;
                markDirty();
            }
        }
    });

    // Load docs when tab is shown
    document.querySelector('[data-tab="mdreview"]')?.addEventListener('click', loadMdReviewDocs);

    // Keyboard: Ctrl+S saves
    document.addEventListener('keydown', e => {
        const tab = document.getElementById('tab-mdreview');
        if (!tab || !tab.classList.contains('active')) return;
        if ((e.ctrlKey || e.metaKey) && e.key === 's') {
            e.preventDefault();
            saveReviewState();
        }
    });

    // Click-to-zoom on the page image
    const img = document.getElementById('mdreview-page-image');
    img.addEventListener('click', function () {
        if (spaceHeld) return;
        this.classList.toggle('zoomed');
    });

    // Spacebar + drag to pan when zoomed
    let spaceHeld = false;
    let isDragging = false;
    let dragStart = { x: 0, y: 0, scrollLeft: 0, scrollTop: 0 };
    const wrapper = document.getElementById('mdreview-image-wrapper');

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
        el.textContent = `状态: ${m[doc.md_status] || doc.md_status || '-'}`;
    } catch { /* ignore */ }
}

// ── Parse content_md into pages ──

function parseContentMdPages(contentMd) {
    const pageRegex = /<!-- page=(\d+) -->/g;
    const pages = [];
    let match = pageRegex.exec(contentMd);
    if (!match) return [{ entityPage: 1, content: contentMd.trim() }];

    let prevMatch = match;
    let nextMatch;
    while ((nextMatch = pageRegex.exec(contentMd)) !== null) {
        const raw = contentMd.substring(prevMatch.index + prevMatch[0].length, nextMatch.index).trim();
        const clean = raw.replace(/\n*---\s*$/, '');
        pages.push({ entityPage: parseInt(prevMatch[1]), content: clean });
        prevMatch = nextMatch;
    }
    // Last page
    const last = contentMd.substring(prevMatch.index + prevMatch[0].length).trim();
    pages.push({ entityPage: parseInt(prevMatch[1]), content: last });
    return pages;
}

// ── Split pages into chapters ──

function splitIntoChapters(pages) {
    // Heading patterns: # to #### N xxx, N.M xxx, 附录X, 第X章
    const headingRe = /^#{1,4}\s+(第?[\d一二三四五六七八九十百]+[章节篇\s]|[\d]+(?:\.[\d]+)*\s+\S|附录\s*[\d一二三四五六七八九十ABCDEFG])/m;

    const chapters = [];
    let current = null;

    for (const page of pages) {
        const content = page.content;

        // Find ALL heading positions in this page
        const matches = [];
        const globalRe = new RegExp(headingRe.source, 'gm');
        let m;
        while ((m = globalRe.exec(content)) !== null) {
            matches.push(m.index);
        }

        if (matches.length === 0) {
            // No heading on this page — append to previous chapter or create fallback
            if (current) {
                if (current.content) current.content += '\n\n';
                current.content += content;
                if (!current.entityPages.includes(page.entityPage)) {
                    current.entityPages.push(page.entityPage);
                }
            } else {
                current = {
                    id: 'ch-0',
                    title: `第 ${page.entityPage} 页起`,
                    content: content,
                    originalContent: '',
                    entityPages: [page.entityPage],
                    isEditing: false,
                    isCollapsed: false,
                    deleted: false,
                };
            }
        } else {
            let lastEnd = 0;
            for (let hi = 0; hi < matches.length; hi++) {
                const start = matches[hi];
                const end = hi + 1 < matches.length ? matches[hi + 1] : content.length;
                const headingContent = content.substring(start, end).trim();

                // Content before this heading goes to the PREVIOUS chapter
                if (lastEnd < start) {
                    const before = content.substring(lastEnd, start).trim();
                    if (before) {
                        if (current) {
                            if (current.content) current.content += '\n\n';
                            current.content += before;
                            if (!current.entityPages.includes(page.entityPage)) {
                                current.entityPages.push(page.entityPage);
                            }
                        } else {
                            // Content before first heading (cover, TOC) → leading chapter
                            current = {
                                id: 'ch-' + chapters.length,
                                title: '前言/封面',
                                content: before,
                                originalContent: '',
                                entityPages: [page.entityPage],
                                isEditing: false,
                                isCollapsed: false,
                                deleted: false,
                            };
                        }
                    }
                }

                // Flush previous chapter
                if (current) chapters.push(current);

                const titleLine = headingContent.split('\n')[0];
                current = {
                    id: 'ch-' + chapters.length,
                    title: titleLine.replace(/^#{1,4}\s+/, ''),
                    content: headingContent,
                    originalContent: '',
                    entityPages: [page.entityPage],
                    isEditing: false,
                    isCollapsed: false,
                    deleted: false,
                };

                lastEnd = end;
            }
        }
    }

    if (current) chapters.push(current);

    // Fallback title if no heading found at all
    if (chapters.length === 1 && !chapters[0].content.match(headingRe)) {
        chapters[0].title = '全文';
    }

    // Finalize
    for (let i = 0; i < chapters.length; i++) {
        chapters[i].id = 'ch-' + i;
        chapters[i].content = chapters[i].content.replace(/^---\s*$/gm, '').trim();
        chapters[i].originalContent = chapters[i].content;
    }
    return chapters;
}

// ── Open document ──

async function openMdReviewDocument(docId) {
    mdReviewState.docId = docId;
    mdReviewState.currentPage = null;
    mdReviewState.chapters = [];
    mdReviewState.pages = [];
    mdReviewState.isDirty = false;
    updateUnsavedHint();

    try {
        const doc = await API.get(`/api/documents/${docId}`);
        mdReviewState.docPageCount = doc.page_count || 0;
        const contentMd = doc.content_md || '';
        if (!contentMd) {
            showToast('该文档没有 Markdown 内容', 'error');
            document.getElementById('mdreview-main').style.display = 'none';
            return;
        }

        // Parse pages
        const pages = parseContentMdPages(contentMd);
        mdReviewState.pages = pages;

        // Try to restore saved state
        let restored = false;
        try {
            const stateResp = await API.get(`/api/documents/${docId}/review-state`);
            if (stateResp.review_state && stateResp.review_state.chapters) {
                const saved = stateResp.review_state;
                // Validate: version must match (invalidate old chapter splits)
                if (saved.pageCount === pages.length && saved._v === 2) {
                    // Clean any stale --- from saved content
                    for (const ch of saved.chapters) {
                        if (ch.content) ch.content = ch.content.replace(/^---\s*$/gm, '').trim();
                    }
                    mdReviewState.chapters = saved.chapters;
                    mdReviewState.currentPage = saved.currentPage || 1;
                    document.getElementById('mdreview-main').style.display = 'flex';
                    renderChapterList();
                    jumpToPage(mdReviewState.currentPage);
                    updateMdReviewStatus(docId);
                    showToast('已恢复上次审核进度', 'info');
                    restored = true;
                }
            }
        } catch { /* no saved state — fresh start */ }

        if (!restored) {
            // Fresh split — start from page 1 of the PDF
            const chapters = splitIntoChapters(pages);
            mdReviewState.chapters = chapters;
            mdReviewState.currentPage = 1;
            document.getElementById('mdreview-main').style.display = 'flex';
            renderChapterList();
            jumpToPage(1);
            updateMdReviewStatus(docId);
        }
    } catch (e) {
        console.error('openMdReviewDocument:', e);
        showToast('加载失败: ' + (e.message || '未知错误'), 'error');
    }
}

// ── Render chapter list ──

function renderChapterList() {
    const container = document.getElementById('mdreview-chapter-list');
    document.getElementById('mdreview-chapter-count').textContent =
        `共 ${mdReviewState.chapters.length} 个章节`;

    if (mdReviewState.chapters.length === 0) {
        container.innerHTML = '<div class="mdreview-chapter-empty">暂无章节，请检查文档内容</div>';
        return;
    }

    let html = '';
    for (let i = 0; i < mdReviewState.chapters.length; i++) {
        html += renderChapterCard(mdReviewState.chapters[i], i);
    }
    container.innerHTML = html;
    syncChapterHighlight();
}

function renderChapterCard(ch, index) {
    const pageRange = ch.entityPages.length > 0
        ? `p.${ch.entityPages[0]}${ch.entityPages.length > 1 ? '-' + ch.entityPages[ch.entityPages.length - 1] : ''}`
        : '';

    const isEditing = ch.isEditing;
    const previewHtml = renderMarkdown(ch.content, mdReviewState.docId);

    const canMerge = index < mdReviewState.chapters.length - 1;
    const canSplit = ch.content.length > 0;

    return `
    <div class="mdreview-chapter-card ${ch.deleted ? 'deleted' : ''}" data-chapter-id="${ch.id}" data-chapter-index="${index}">
        <div class="mdreview-chapter-header" data-action="toggle-edit">
            <span class="mdreview-chapter-icon">${ch.deleted ? '🗑️' : '📖'}</span>
            <input class="mdreview-chapter-title" value="${escapeHtml(ch.title)}" placeholder="章节标题" ${ch.deleted ? 'disabled' : ''}>
            <span class="mdreview-chapter-pages">${pageRange}</span>
            <div class="mdreview-chapter-actions">
                ${canMerge && !ch.deleted ? `<button data-action="merge" class="btn-merge" title="合并到下一章节">合并</button>` : ''}
                ${canSplit && !ch.deleted && isEditing ? `<button data-action="split" class="btn-split" title="在光标处拆分">拆分</button>` : ''}
                ${ch.deleted ? `<button data-action="restore" style="color:var(--success)">恢复</button>` : ''}
            </div>
        </div>
        <div class="mdreview-chapter-body ${ch.isCollapsed ? 'collapsed' : ''}">
            ${ch.deleted ? `<div class="mdreview-deleted-notice">本章节已标记为删除，最终提交时将跳过</div>` : ''}
            ${!ch.deleted ? `
            <div class="mdreview-chapter-preview" id="mdreview-ch-preview-${ch.id}" style="${isEditing ? 'display:none' : ''}">
                ${previewHtml}
            </div>
            <div class="mdreview-chapter-editor-wrapper" id="mdreview-ch-editor-wrapper-${ch.id}" style="${isEditing ? '' : 'display:none'}">
                <div class="mdreview-md-toolbar">
                    <button class="md-toolbar-btn" data-syntax="bold" title="加粗"><b>B</b></button>
                    <button class="md-toolbar-btn" data-syntax="italic" title="斜体"><i>I</i></button>
                    <span class="md-toolbar-sep"></span>
                    <button class="md-toolbar-btn" data-syntax="h2" title="二级标题">H2</button>
                    <button class="md-toolbar-btn" data-syntax="h3" title="三级标题">H3</button>
                    <span class="md-toolbar-sep"></span>
                    <button class="md-toolbar-btn" data-syntax="ol" title="有序列表">1.</button>
                    <button class="md-toolbar-btn" data-syntax="ul" title="无序列表">-</button>
                    <span class="md-toolbar-sep"></span>
                    <button class="md-toolbar-btn" data-syntax="table" title="插入表格">表格</button>
                    <button class="md-toolbar-btn" data-syntax="page" title="插入页码标记">页码</button>
                    <span style="flex:1"></span>
                    <span style="font-size:11px;color:var(--text-muted)">Markdown</span>
                </div>
                <textarea class="mdreview-chapter-editor" id="mdreview-chapter-editor-${ch.id}">${escapeHtml(ch.content)}</textarea>
                <div class="mdreview-chapter-footer">
                    <button data-action="cancel-edit" class="btn">取消</button>
                    <button data-action="save" class="btn btn-primary btn-sm">保存</button>
                </div>
            </div>
            ` : ''}
        </div>
    </div>`;
}

// ── Edit / Save / Cancel chapter ──

function editChapter(chId) {
    const ch = mdReviewState.chapters.find(c => c.id === chId);
    if (!ch || ch.deleted) return;

    // Close any other open editors
    mdReviewState.chapters.forEach(c => {
        if (c.id !== chId && c.isEditing) c.isEditing = false;
    });

    ch.isEditing = true;
    renderChapterList();
    // Focus the textarea
    const ta = document.getElementById(`mdreview-chapter-editor-${chId}`);
    if (ta) setTimeout(() => ta.focus(), 50);
}

function saveChapter(chId) {
    const ch = mdReviewState.chapters.find(c => c.id === chId);
    if (!ch) return;

    const ta = document.getElementById(`mdreview-chapter-editor-${chId}`);
    if (ta) {
        ch.content = ta.value;
    }
    ch.isEditing = false;
    markDirty();
    renderChapterList();
    showToast(`章节「${ch.title}」已保存`, 'success');
}

function cancelEditChapter(chId) {
    const ch = mdReviewState.chapters.find(c => c.id === chId);
    if (!ch) return;

    // Revert content
    const ta = document.getElementById(`mdreview-chapter-editor-${chId}`);
    if (ta && ta.value !== ch.originalContent) {
        if (!confirm('放弃对此章节的修改？')) return;
        ta.value = ch.originalContent;
        ch.content = ch.originalContent;
    }
    ch.isEditing = false;
    renderChapterList();
}

// ── Merge / Split ──

function mergeChapter(chId) {
    const idx = mdReviewState.chapters.findIndex(c => c.id === chId);
    if (idx < 0 || idx >= mdReviewState.chapters.length - 1) return;

    const current = mdReviewState.chapters[idx];
    const next = mdReviewState.chapters[idx + 1];

    current.content += '\n\n' + next.content;
    current.entityPages = [...new Set([...current.entityPages, ...next.entityPages])];

    mdReviewState.chapters.splice(idx + 1, 1);

    // Re-index IDs
    for (let i = 0; i < mdReviewState.chapters.length; i++) {
        mdReviewState.chapters[i].id = 'ch-' + i;
    }

    markDirty();
    renderChapterList();
    showToast(`已合并到「${current.title}」`, 'success');
}

function splitChapter(chId) {
    const idx = mdReviewState.chapters.findIndex(c => c.id === chId);
    if (idx < 0) return;

    const ch = mdReviewState.chapters[idx];
    const ta = document.getElementById(`mdreview-chapter-editor-${chId}`);
    if (!ta) return;

    const cursorPos = ta.selectionStart;
    const text = ta.value;
    if (cursorPos <= 0 || cursorPos >= text.length) {
        showToast('请在需要拆分的位置放置光标', 'info');
        return;
    }

    const before = text.substring(0, cursorPos).trim();
    const after = text.substring(cursorPos).trim();
    if (!before || !after) {
        showToast('拆分后两个章节都不能为空', 'info');
        return;
    }

    // Try to extract title from the second half
    const headingRe = /^##\s+(.+)/m;
    const afterMatch = after.match(headingRe);
    const afterTitle = afterMatch ? afterMatch[1].trim() : '（未命名章节）';

    ch.content = before;
    ch.isEditing = false;

    const newCh = {
        id: 'ch-' + (idx + 1),
        title: afterTitle,
        content: after,
        originalContent: after,
        entityPages: [...ch.entityPages],
        isEditing: false,
        isCollapsed: false,
        deleted: false,
    };

    mdReviewState.chapters.splice(idx + 1, 0, newCh);

    // Re-index IDs
    for (let i = 0; i < mdReviewState.chapters.length; i++) {
        mdReviewState.chapters[i].id = 'ch-' + i;
    }

    markDirty();
    renderChapterList();
    showToast('章节已拆分', 'success');
}

// ── Insert markdown syntax at cursor ──

function insertMdSyntax(chId, syntax) {
    const ta = document.getElementById(`mdreview-chapter-editor-${chId}`);
    if (!ta) return;

    const start = ta.selectionStart;
    const end = ta.selectionEnd;
    const text = ta.value;
    const sel = text.substring(start, end);

    let insert = '';
    let offset = 0;
    switch (syntax) {
        case 'bold':
            insert = `**${sel || '粗体'}**`;
            offset = sel ? 0 : -2;
            break;
        case 'italic':
            insert = `*${sel || '斜体'}*`;
            offset = sel ? 0 : -1;
            break;
        case 'h2':
            insert = `\n## ${sel || '标题'}\n`;
            offset = 0;
            break;
        case 'h3':
            insert = `\n### ${sel || '子标题'}\n`;
            offset = 0;
            break;
        case 'ol':
            insert = `\n1. ${sel || '项目'}`;
            offset = 0;
            break;
        case 'ul':
            insert = `\n- ${sel || '项目'}`;
            offset = 0;
            break;
        case 'table':
            insert = '\n| 列1 | 列2 | 列3 |\n| --- | --- | --- |\n|  |  |  |\n';
            offset = 0;
            break;
        case 'page':
            insert = `\n<!-- page= -->\n`;
            offset = 0;
            break;
        default:
            return;
    }

    ta.focus();
    document.execCommand('insertText', false, insert);
    // execCommand is deprecated but works for this purpose
    // Alternative manual approach:
    // ta.value = text.substring(0, start) + insert + text.substring(end);
    // const newPos = start + insert.length + offset;
    // ta.setSelectionRange(newPos, newPos);

    markDirty();
}

// ── Page navigation ──

function jumpToPage(entityPage) {
    if (!entityPage) return;
    mdReviewState.currentPage = entityPage;

    const img = document.getElementById('mdreview-page-image');
    img.src = `/api/documents/${mdReviewState.docId}/page/${entityPage}?t=${Date.now()}`;

    const totalPages = mdReviewState.docPageCount || mdReviewState.pages.length || 0;
    document.getElementById('mdreview-page-info').textContent =
        `第 ${entityPage} / ${totalPages} 页`;
    document.getElementById('mdreview-page-prev').disabled = entityPage <= 1;
    document.getElementById('mdreview-page-next').disabled = entityPage >= totalPages;

    syncChapterHighlight(true);
}

function mdReviewPageNav(dir) {
    const totalPages = mdReviewState.docPageCount || mdReviewState.pages.length || 0;
    if (totalPages <= 0) return;

    const curPage = mdReviewState.currentPage || 1;
    const newPage = curPage + dir;
    if (newPage >= 1 && newPage <= totalPages) {
        jumpToPage(newPage);
    }
}

function syncChapterHighlight(shouldScroll = false) {
    const currentPage = mdReviewState.currentPage;
    const cards = document.querySelectorAll('.mdreview-chapter-card');
    cards.forEach(c => c.classList.remove('is-active'));

    if (!currentPage) return;
    for (let i = 0; i < mdReviewState.chapters.length; i++) {
        if (mdReviewState.chapters[i].entityPages.includes(currentPage)) {
            cards[i]?.classList.add('is-active');
            if (shouldScroll) {
                cards[i]?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            }
            break;
        }
    }
}

// ── Save / Restore review state ──

function markDirty() {
    mdReviewState.isDirty = true;
    updateUnsavedHint();
}

function updateUnsavedHint() {
    const hint = document.getElementById('mdreview-unsaved-hint');
    if (hint) hint.style.display = mdReviewState.isDirty ? 'inline' : 'none';
}

async function saveReviewState() {
    if (!mdReviewState.docId) return;

    // Collect state
    const state = {
        chapters: mdReviewState.chapters.map(ch => ({
            id: ch.id,
            title: ch.title,
            content: ch.content,
            entityPages: ch.entityPages,
            isCollapsed: ch.isCollapsed,
            deleted: ch.deleted,
        })),
        currentPage: mdReviewState.currentPage,
        pageCount: mdReviewState.pages.length,
        _v: 2,
        lastSavedAt: new Date().toISOString(),
    };

    try {
        await API.put(`/api/documents/${mdReviewState.docId}/review-state`, {
            review_state: JSON.stringify(state),
        });
        mdReviewState.isDirty = false;
        updateUnsavedHint();
        showToast('审核进度已保存', 'success');
    } catch (e) {
        showToast('保存失败: ' + (e.message || '未知错误'), 'error');
    }
}

// ── Complete review ──

async function completeMdReview() {
    if (!confirm('确认 Markdown 审核完成？这将触发 DeepSeek 结构化处理，将 Markdown 解析为条款。')) return;

    if (mdReviewState.isDirty) {
        const ans = confirm('有未保存的修改，是否先保存进度？\n选择"确定"保存后继续，"取消"则直接提交当前内容。');
        if (ans) await saveReviewState();
    }

    // Close any open editors
    mdReviewState.chapters.forEach(c => { c.isEditing = false; });

    // Reassemble chapters into content_md
    let fullMd = '';
    for (const ch of mdReviewState.chapters) {
        if (ch.deleted) continue;
        const firstPage = ch.entityPages[0] || 1;
        if (fullMd) fullMd += '\n\n---\n\n';
        fullMd += `<!-- page=${firstPage} -->\n\n${ch.content}`;
    }

    try {
        await API.put(`/api/documents/${mdReviewState.docId}/md`, { content_md: fullMd });
        const result = await API.post(`/api/documents/${mdReviewState.docId}/structure`);
        showToast(`结构化完成，共 ${result.total} 条条款`, 'success');
        updateMdReviewStatus(mdReviewState.docId);
    } catch (e) {
        showToast('操作失败: ' + (e.message || '未知错误'), 'error');
    }
}
