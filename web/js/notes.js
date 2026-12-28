/* ============================================================
 * 课镜 ClassLens · 我的笔记本（notes.js）
 * 独立笔记资产管理页：浏览 / 类型筛选 / 关键词搜索 / Markdown 编辑与预览 /
 * 新建与删除 / 错题复盘笔记 / 问答沉淀笔记 / 存入我的资料 / 发布公共资源 / 撤回。
 * 全部操作走 CLApi（在线写服务端 SQLite，离线写本机 localStorage/IndexedDB），
 * 失败如实展示原因（例如离线不能发布公共资源，可改存我的资料）。
 * ============================================================ */
(function () {
  'use strict';
  var API = window.CLApi, UI = window.CLUI;
  if (!API || !UI) return;

  function $(id) { return document.getElementById(id); }
  function esc(s) { return UI.esc(String(s == null ? '' : s)); }

  var KIND_META = {
    note: { label: '自由笔记', cls: 'info' },
    'wrong-review': { label: '错题复盘', cls: 'warn' },
    'chat-digest': { label: '问答沉淀', cls: 'ok' }
  };

  var S = {
    filterKind: '', q: '', list: [],
    current: null, isNew: false, dirty: false, mode: 'edit',
    searchTimer: null, lastFocusSave: null
  };

  /* ---------------- 轻量安全 Markdown 渲染器（先转义再排版，防 XSS） ---------------- */
  function inlineMd(s) {
    return s
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  }
  function renderMarkdown(md) {
    var raw = String(md || '').replace(/\r\n/g, '\n');
    var escAll = function (s) { return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); };
    var lines = raw.split('\n');
    var html = [], i = 0, inCode = false, codeBuf = [], codeLang = '';
    function flushList(tag, arr) {
      if (!arr.length) return;
      html.push('<' + tag + '>' + arr.map(function (t) { return '<li>' + inlineMd(escAll(t)) + '</li>'; }).join('') + '</' + tag + '>');
    }
    var ul = [], ol = [], bq = [];
    function flushBlocks() { flushList('ul', ul); ul = []; flushList('ol', ol); ol = []; flushQuote(); }
    function flushQuote() {
      if (bq.length) { html.push('<blockquote>' + bq.map(function (t) { return '<p>' + inlineMd(escAll(t)) + '</p>'; }).join('') + '</blockquote>'); bq = []; }
    }
    while (i < lines.length) {
      var line = lines[i];
      var fence = line.match(/^```(\w*)/);
      if (fence) {
        if (!inCode) { flushBlocks(); inCode = true; codeBuf = []; codeLang = fence[1] || ''; }
        else { html.push('<pre><code' + (codeLang ? ' data-lang="' + escAll(codeLang) + '"' : '') + '>' + escAll(codeBuf.join('\n')) + '</code></pre>'); inCode = false; }
        i++; continue;
      }
      if (inCode) { codeBuf.push(line); i++; continue; }
      if (!line.trim()) { flushBlocks(); i++; continue; }
      var h = line.match(/^(#{1,3})\s+(.+)$/);
      if (h) { flushBlocks(); var lv = h[1].length; html.push('<h' + lv + '>' + inlineMd(escAll(h[2])) + '</h' + lv + '>'); i++; continue; }
      if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line)) { flushBlocks(); html.push('<hr>'); i++; continue; }
      var qb = line.match(/^>\s?(.*)$/);
      if (qb) { ul = []; ol = []; bq.push(qb[1]); i++; continue; }
      var ulm = line.match(/^\s*[-*]\s+(.+)$/);
      if (ulm) { ol = []; flushList('ol', ol); bq = []; flushQuote(); ul.push(ulm[1]); i++; continue; }
      var olm = line.match(/^\s*\d+[.、]\s+(.+)$/);
      if (olm) { ul = []; flushList('ul', ul); bq = []; flushQuote(); ol.push(olm[1]); i++; continue; }
      flushBlocks();
      html.push('<p>' + inlineMd(escAll(line)) + '</p>');
      i++;
    }
    if (inCode) html.push('<pre><code>' + escAll(codeBuf.join('\n')) + '</code></pre>');
    flushBlocks();
    return html.join('\n');
  }

  /* ---------------- 左侧列表 ---------------- */
  function loadList(keepSelection) {
    API.listUserNotes({ noteKind: S.filterKind, q: S.q }).then(function (res) {
      S.list = (res && res.items) || [];
      $('notes-count-pill').textContent = ((res && res.total != null) ? res.total : S.list.length) + ' 篇';
      renderList();
      if (!keepSelection && !S.current && !S.isNew && S.list.length) {
        var target = S.list[0];
        selectNote(target.noteId || target.id);
      }
    }).catch(function (e) {
      $('notes-list').innerHTML = '<div class="notice err">笔记列表加载失败：' + esc((e && e.message) || e) + '</div>' +
        '<button type="button" class="btn btn-sm" id="notes-list-retry" style="margin-top:8px">重试</button>';
      var rb = $('notes-list-retry'); if (rb) rb.addEventListener('click', function () { loadList(true); });
    });
  }

  function renderList() {
    var box = $('notes-list');
    box.innerHTML = '';
    if (!S.list.length) {
      box.innerHTML = '<div class="cl-empty-state" style="padding:24px 14px">' +
        '<div class="es-icon">📝</div><h3>' + (S.q || S.filterKind ? '没有匹配的笔记' : '还没有笔记') + '</h3>' +
        '<p>' + (S.q || S.filterKind ? '换个关键词，或点击「全部」查看其他类型笔记。' : '点上方「新建笔记」写第一篇，或到测评页错题本一键生成错题复盘。') + '</p></div>';
      if (!S.current && !S.isNew) {
        showEmpty('还没有笔记内容，立即创建第一篇吧');
      }
      return;
    }
    var curId = S.current ? (S.current.noteId || S.current.id) : null;
    S.list.forEach(function (n) {
      var nid = n.noteId || n.id;
      var km = KIND_META[n.noteKind] || KIND_META.note;
      var card = document.createElement('article');
      card.className = 'cl-note-card' + (curId === nid ? ' active' : '');
      card.setAttribute('data-note-id', nid);
      card.tabIndex = 0;
      card.setAttribute('role', 'button');
      card.setAttribute('aria-label', '打开笔记：' + (n.title || ''));

      var tagsRow = document.createElement('div');
      tagsRow.style.display = 'flex'; tagsRow.style.gap = '5px'; tagsRow.style.flexWrap = 'wrap';
      tagsRow.innerHTML = '<span class="cl-pill ' + km.cls + '">' + km.label + '</span>' +
        (n.resourceId ? (n.status === 'public' ? '<span class="cl-pill ok">已发布公共</span>' : '<span class="cl-pill info">已存我的资料</span>') : '<span class="cl-pill muted">笔记本内</span>');
      card.appendChild(tagsRow);

      var t = document.createElement('div'); t.className = 'nc-title'; t.textContent = n.title || '未命名笔记';
      card.appendChild(t);
      var exText = n.excerpt || String(n.contentMd || '').replace(/[#>*`\-]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 100);
      var ex = document.createElement('div'); ex.className = 'nc-ex'; ex.textContent = exText;
      card.appendChild(ex);
      var ft = document.createElement('div'); ft.className = 'nc-foot';
      ft.innerHTML = '<span>' + esc(n.category || '未分类') + (n.tags && n.tags.length ? ' · #' + esc(n.tags.slice(0, 2).join(' #')) : '') + '</span>' +
        '<span>' + esc(String(n.updatedAt || n.createdAt || '').slice(0, 10)) + '</span>';
      card.appendChild(ft);

      function openIt() {
        if (S.dirty) {
          // 若有未保存更改，静默先保存再切换（不弹阻塞框，自动化友好）
          saveCurrent(true).then(function (ok) { if (ok !== false) selectNote(nid); });
        } else selectNote(nid);
      }
      card.addEventListener('click', openIt);
      card.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openIt(); } });
      box.appendChild(card);
    });
  }

  /* ---------------- 右侧编辑器 ---------------- */
  function showEmpty(titleText) {
    S.current = null; S.isNew = false; S.dirty = false;
    $('notes-empty-view').classList.remove('hidden');
    $('notes-edit-view').classList.add('hidden');
    if (titleText) $('notes-empty-title').textContent = titleText;
  }

  function fillEditor(n, isNew) {
    S.current = n; S.isNew = !!isNew; S.dirty = false;
    $('notes-empty-view').classList.add('hidden');
    $('notes-edit-view').classList.remove('hidden');
    $('note-title-input').value = n.title || '';
    $('note-category-input').value = n.category || '';
    $('note-tags-input').value = (n.tags || []).join(', ');
    $('note-content-input').value = n.contentMd || '';
    renderKindBadge();
    renderLessonLink();
    updateActionButtons();
    setMode('edit');
    renderPreview();
    $('notes-feedback-slot').innerHTML = '';
  }

  function renderKindBadge() {
    var n = S.current || {};
    var km = KIND_META[n.noteKind] || KIND_META.note;
    var stHtml = n.resourceId ? (n.status === 'public' ? '<span class="cl-pill ok">已发布公共资源</span>' : '<span class="cl-pill info">已同步到我的资料</span>') : '<span class="cl-pill muted">' + (S.isNew ? '未保存草稿' : '仅保存在笔记本') + '</span>';
    $('notes-kind-badge-slot').innerHTML = '<span class="cl-pill ' + km.cls + '">' + km.label + '</span>' + stHtml;
  }

  function renderLessonLink() {
    var n = S.current || {};
    var slot = $('note-lesson-slot');
    slot.innerHTML = '';
    if (n.lessonId) {
      var row = document.createElement('div'); row.className = 'row';
      var a = document.createElement('a'); a.className = 'btn btn-sm';
      a.href = 'lesson.html?lessonId=' + encodeURIComponent(n.lessonId);
      a.textContent = '🔗 回到关联课堂：《' + (n.lessonId.length > 18 ? n.lessonId.slice(0, 18) + '…' : n.lessonId) + '》';
      row.appendChild(a);
      if (n.wrongId) {
        var w = document.createElement('a'); w.className = 'btn btn-sm'; w.href = 'assessment.html#wrong'; w.textContent = '查看错题本';
        row.appendChild(w);
      }
      slot.appendChild(row);
    } else if (n.wrongId) {
      var w2 = document.createElement('a'); w2.className = 'btn btn-sm'; w2.href = 'assessment.html#wrong'; w2.textContent = '🔗 去错题本查看关联错题';
      slot.appendChild(w2);
    }
  }

  function updateActionButtons() {
    var n = S.current || {};
    $('note-unpublish-btn').classList.toggle('hidden', !(n.resourceId && n.status === 'public'));
    $('note-save-btn').textContent = S.isNew ? '💾 保存新笔记' : '💾 保存笔记';
  }

  function renderPreview() {
    $('note-preview-box').innerHTML = renderMarkdown($('note-content-input').value || '');
  }

  function setMode(mode) {
    S.mode = mode;
    var edit = mode === 'edit';
    $('note-content-input').classList.toggle('hidden', !edit);
    $('note-preview-box').classList.toggle('hidden', edit);
    $('notes-mode-edit').classList.toggle('active', edit);
    $('notes-mode-preview').classList.toggle('active', !edit);
    if (!edit) renderPreview();
  }

  function selectNote(noteId) {
    API.getUserNote(noteId).then(function (n) {
      fillEditor(n, false);
      renderList();
      try { history.replaceState(null, '', 'notes.html?noteId=' + encodeURIComponent(noteId)); } catch (_) {}
    }).catch(function (e) {
      UI.toast('读取笔记失败：' + ((e && e.message) || e), 'err');
    });
  }

  function collectDraft() {
    var n = S.current || {};
    var tags = $('note-tags-input').value.split(/[,，、\s]+/).map(function (s) { return s.trim(); }).filter(Boolean).slice(0, 12);
    return {
      title: $('note-title-input').value.trim(),
      contentMd: $('note-content-input').value,
      category: $('note-category-input').value.trim() || '综合笔记',
      tags: tags,
      noteKind: n.noteKind || 'note',
      lessonId: n.lessonId || undefined,
      wrongId: n.wrongId || undefined
    };
  }

  function saveCurrent(silent) {
    if (!S.current && !S.isNew) return Promise.resolve(false);
    var d = collectDraft();
    if (!d.title || !d.contentMd.trim()) {
      if (!silent) showFeedback('请填写笔记标题和正文后再保存。', 'warn');
      else UI.toast('标题与正文不能为空，本次更改未自动保存', 'warn');
      return Promise.resolve(false);
    }
    var b = $('note-save-btn');
    b.disabled = true;
    var p = S.isNew
      ? API.createUserNote(d)
      : API.updateUserNote(S.current.noteId || S.current.id, { title: d.title, contentMd: d.contentMd, category: d.category, tags: d.tags });
    return p.then(function (saved) {
      b.disabled = false;
      S.current = saved; S.isNew = false; S.dirty = false;
      updateActionButtons(); renderKindBadge(); renderLessonLink();
      loadList(true);
      try { history.replaceState(null, '', 'notes.html?noteId=' + encodeURIComponent(saved.noteId || saved.id)); } catch (_) {}
      if (!silent) { UI.toast('笔记已保存', 'ok'); showFeedback('✓ 笔记已保存（' + new Date().toLocaleTimeString('zh-CN', { hour12: false }) + '）', 'ok'); }
      else showFeedback('✓ 已自动保存更改', 'ok');
      return true;
    }).catch(function (e) {
      b.disabled = false;
      if (!silent) showFeedback('保存失败：' + ((e && e.message) || e), 'err');
      return false;
    });
  }

  function showFeedback(text, type, linkHref, linkText) {
    var slot = $('notes-feedback-slot');
    slot.innerHTML = '';
    var cls = type === 'err' ? 'notice err' : (type === 'warn' ? 'notice warn' : 'notice ok');
    var div = document.createElement('div');
    div.className = cls || 'cl-wrong-extra-panel';
    if (!cls) { div.className = 'cl-wrong-extra-panel'; div.style.marginTop = '0'; }
    var sp = document.createElement('span'); sp.textContent = text;
    div.appendChild(sp);
    if (linkHref) {
      var a = document.createElement('a');
      a.href = linkHref; a.className = 'btn btn-sm btn-primary'; a.style.marginLeft = '10px';
      a.textContent = linkText || '查看 →';
      div.appendChild(a);
    }
    slot.appendChild(div);
  }

  function bindEvents() {
    $('notes-hero-new').addEventListener('click', startNew);
    $('notes-empty-new-btn').addEventListener('click', startNew);

    Array.prototype.forEach.call(document.querySelectorAll('#notes-kind-pills [data-note-kind]'), function (btn) {
      btn.addEventListener('click', function () {
        Array.prototype.forEach.call(document.querySelectorAll('#notes-kind-pills [data-note-kind]'), function (b) { b.classList.remove('active'); });
        btn.classList.add('active');
        S.filterKind = btn.getAttribute('data-note-kind') || '';
        loadList(true);
      });
    });

    $('notes-search-input').addEventListener('input', function (e) {
      clearTimeout(S.searchTimer);
      var val = e.target.value;
      S.searchTimer = setTimeout(function () { S.q = val.trim(); loadList(true); }, 240);
    });

    $('notes-mode-edit').addEventListener('click', function () { setMode('edit'); });
    $('notes-mode-preview').addEventListener('click', function () { setMode('preview'); });

    ['note-title-input', 'note-category-input', 'note-tags-input', 'note-content-input'].forEach(function (id) {
      $(id).addEventListener('input', function () {
        S.dirty = true;
        if (id === 'note-content-input' && S.mode === 'preview') renderPreview();
      });
    });

    $('note-save-btn').addEventListener('click', function () { saveCurrent(false); });

    $('note-save-mine-btn').addEventListener('click', function () {
      var b = $('note-save-mine-btn');
      b.disabled = true; b.textContent = '正在保存并生成文件…';
      saveCurrent(true).then(function (ok) {
        if (!ok || !S.current) { b.disabled = false; b.textContent = '📦 存入我的资料'; return; }
        API.publishUserNote(S.current.noteId || S.current.id, { publishPublic: false }).then(function (pr) {
          b.disabled = false; b.textContent = '📦 存入我的资料';
          if (pr && pr.note) { S.current.resourceId = pr.resourceId || pr.note.resourceId; S.current.status = 'private'; }
          else if (pr && pr.resourceId) S.current.resourceId = pr.resourceId;
          S.current.status = S.current.status === 'public' ? 'public' : 'private';
          updateActionButtons(); renderKindBadge(); loadList(true);
          UI.toast('已生成 Markdown 文件并存入资源库「我的资料」', 'ok');
          showFeedback('✓ ' + ((pr && pr.message) || '已存入资源库「我的资料」') + '（可在资源库「我的资料」查看与下载）', 'ok', 'resources.html?tab=mine', '去资源库查看 →');
        }).catch(function (e) {
          b.disabled = false; b.textContent = '📦 存入我的资料';
          showFeedback('存入我的资料失败：' + ((e && e.message) || e), 'err');
        });
      });
    });

    $('note-publish-public-btn').addEventListener('click', function () {
      var b = $('note-publish-public-btn');
      b.disabled = true;
      saveCurrent(true).then(function (ok) {
        if (!ok || !S.current) { b.disabled = false; return; }
        API.publishUserNote(S.current.noteId || S.current.id, { publishPublic: true }).then(function (pr) {
          b.disabled = false;
          if (pr && pr.note) { S.current = Object.assign({}, S.current, pr.note); S.current.resourceId = pr.resourceId || pr.note.resourceId; }
          S.current.resourceId = S.current.resourceId || (pr && pr.resourceId);
          S.current.status = 'public';
          updateActionButtons(); renderKindBadge(); loadList(true);
          UI.toast('笔记已发布到公共资源库', 'ok');
          showFeedback('✓ 已发布到公共资源库，其他用户可在资源库中查看与学习。', 'ok');
        }).catch(function (e) {
          b.disabled = false;
          var msg = (e && e.message) || '发布失败';
          UI.toast('发布公共资源未成功：' + msg, 'err');
          showFeedback(msg + '（你也可以先点击「存入我的资料」，把笔记保存到个人资源区）', 'warn');
        });
      });
    });

    $('note-unpublish-btn').addEventListener('click', function () {
      var id = S.current && (S.current.noteId || S.current.id);
      if (!id) return;
      API.unpublishUserNote(id).then(function () {
        S.current.status = 'private';
        updateActionButtons(); renderKindBadge(); loadList(true);
        UI.toast('已撤回公共发布（仍保留在你的「我的资料」中）', 'ok');
        showFeedback('✓ 已撤回公共发布，仅保留在我的资料。', 'ok');
      }).catch(function (e) {
        UI.toast('撤回失败：' + ((e && e.message) || e), 'err');
      });
    });

    var delArmed = false, delTimer = null;
    $('note-delete-btn').addEventListener('click', function () {
      var btn = $('note-delete-btn');
      var id = S.current && (S.current.noteId || S.current.id);
      if (!id) return;
      if (!delArmed) {
        delArmed = true;
        btn.textContent = '⚠ 再点一次确认删除';
        delTimer = setTimeout(function () { delArmed = false; btn.textContent = '🗑 删除'; }, 4000);
        return;
      }
      clearTimeout(delTimer); delArmed = false;
      btn.disabled = true;
      API.deleteUserNote(id).then(function () {
        btn.disabled = false; btn.textContent = '🗑 删除';
        UI.toast('笔记已删除', 'ok');
        loadList(true);
        showEmpty('笔记已删除');
      }).catch(function (e) {
        btn.disabled = false; btn.textContent = '🗑 删除';
        showFeedback('删除失败：' + ((e && e.message) || e), 'err');
      });
    });

    window.addEventListener('cl-mode', function () { loadList(true); if (S.current && !S.isNew) selectNote(S.current.noteId || S.current.id); });
  }

  function startNew() {
    fillEditor({ title: '', contentMd: '', noteKind: 'note', category: '综合笔记', tags: [] }, true);
    $('note-title-input').focus();
    try { history.replaceState(null, '', 'notes.html?new=1'); } catch (_) {}
    showFeedback('正在新建笔记：填写标题与正文后点击「保存笔记」。', 'ok');
  }

  function init() {
    CLUI.initBanner();
    CLTopbar.init('notes');
    bindEvents();
    var qNid = new URLSearchParams(location.search).get('noteId');
    var qNew = new URLSearchParams(location.search).get('new');
    if (qNew) {
      loadList(true);
      startNew();
      return;
    }
    API.listUserNotes({ noteKind: S.filterKind, q: S.q }).then(function (res) {
      S.list = (res && res.items) || [];
      $('notes-count-pill').textContent = ((res && res.total != null) ? res.total : S.list.length) + ' 篇';
      renderList();
      if (qNid) selectNote(qNid);
      else if (S.list.length) selectNote(S.list[0].noteId || S.list[0].id);
    }).catch(function () {
      loadList(false);
      if (qNid) selectNote(qNid);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
