/* 课镜 ClassLens · 测评中心逻辑（2026-12-22）
 * 三个 Tab：测评中心（AI 智能组卷 → 答题 → 判分回显）· 错题本（0~5 星 / 掌握状态 /
 * 重做 / 联动资源库 / 录入错题）· AI 搜题（题库标准答案优先 + AI 讲解 + 诚实状态 + 截图 OCR）。
 * 离线口径：使用 web/mock/question_bank.json 本地检索与规则讲解，错题本存 localStorage；
 * 不伪造真模型 / OCR 结果，状态徽标如实标注来源。
 */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) { return CLUI.esc(s); };
  var CATS = (window.CLApi && CLApi.assessmentCategories) || {
    '软件测试': ['测试基础', '白盒测试', '黑盒测试', '单元测试', '自动化测试', '性能测试'],
    '软件工程': ['软件工程基础', '软件过程模型', '可行性研究与需求', '软件设计', '编码与维护', '项目管理']
  };
  var TYPE_LABEL = { single: '单选题', multi: '多选题', judge: '判断题', fill: '填空题', short: '简答题', comprehensive: '综合题' };
  var STAR_LABELS = ['待评估', '了解', '熟悉', '重要', '很重要', '必考核心'];
  var RES_KIND_LABEL = {
    article: { icon: '📄', label: '文章' }, doc: { icon: '📘', label: '文档' },
    video: { icon: '🎬', label: '视频' }, tool: { icon: '🧰', label: '工具' },
    course: { icon: '🎓', label: '课程' }
  };
  var SEARCH_STATUS = {
    verified: { icon: '✅', label: '题库标准答案', cls: 'ok' },
    reference: { icon: '📘', label: '题库参考答案 · 开放题', cls: 'info' },
    unverified: { icon: '⚠️', label: '待校验题库 · 原题无标准答案', cls: 'warn' },
    ambiguous: { icon: '🤔', label: '找到多个候选 · 待确认', cls: 'warn' },
    not_found: { icon: '❔', label: '题库未收录 · 无法确认', cls: 'muted' }
  };

  var S = {
    overview: null,
    activeTab: 'center',
    quiz: null,
    answers: {},
    quizMode: 'bank',
    result: null,
    submitting: false,
    wrong: {
      items: [], total: 0, stats: null, loaded: false, seq: 0,
      status: 'all', stars: null, q: '', category: ''
    },
    wrongSearchTimer: null,
    search: { busy: false, last: null },
    ocrBusy: false,
    resSeq: 0
  };

  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }
  function setText(id, text) { var n = $(id); if (n) n.textContent = text == null ? '' : String(text); }
  function fmtPct(n) { return (n == null || isNaN(n)) ? '—' : (Number(n).toFixed(1) + '%'); }
  function diffKey(d) { return d === '高级' ? 'hard' : d === '进阶' ? 'mid' : 'easy'; }
  function providerLabel(p) {
    var map = {
      dashscope: 'DashScope 真模型', mock: '演示口径 · Mock', 'rule-fallback': '规则回退（AI 调用失败）',
      'offline-rule': '离线规则讲解（未调用真模型）', 'question-bank': '题库检索',
      'dashscope-vl': 'DashScope 视觉模型', offline: '离线模式（未识别）'
    };
    return map[p] || p || '未标注';
  }
  function friendlyError(e) {
    if (!e) return '操作失败，请稍后重试';
    if (e.offline) return '后端不可达，请检查服务是否已启动后重试。';
    return e.message || '操作失败，请稍后重试';
  }
  function scrollToNode(node) {
    if (!node) return;
    try { node.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch (e) { node.scrollIntoView(); }
  }
  function syncOverlayClass() {
    var open = (!$('asm-add-wrong-backdrop') || !$('asm-add-wrong-backdrop').classList.contains('hidden')) ||
      (!$('asm-res-backdrop') || !$('asm-res-backdrop').classList.contains('hidden')) ||
      !!document.querySelector('.modal-overlay:not(.hidden)');
    document.body.classList.toggle('asm-overlay-open', open);
  }
  function wrongStats() {
    if (S.wrong.stats) return S.wrong.stats;
    if (S.overview && S.overview.wrong) return S.overview.wrong;
    return {};
  }

  /* ============================================================
     Tabs / 初始化
     ============================================================ */
  function switchTab(tab, opts) {
    if (['center', 'wrong', 'search', 'paper'].indexOf(tab) < 0) tab = 'center';
    S.activeTab = tab;
    Array.prototype.forEach.call(document.querySelectorAll('[data-asm-tab]'), function (btn) {
      var on = btn.getAttribute('data-asm-tab') === tab;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    ['center', 'wrong', 'search', 'paper'].forEach(function (p) {
      var panel = $('asm-panel-' + p);
      if (panel) panel.classList.toggle('hidden', p !== tab);
    });
    try { window.dispatchEvent(new CustomEvent('cl:asm-tab', { detail: { tab: tab } })); } catch (e) {}
    if (opts && opts.updateHash !== false) {
      try {
        if (tab === 'center') history.replaceState(null, '', location.pathname + location.search);
        else history.replaceState(null, '', '#' + tab);
      } catch (e) { /* file:// 等环境忽略 */ }
    }
    if (opts && opts.scroll) scrollToNode($('asm-panel-' + tab));
    if (tab === 'wrong') loadWrong();
  }

  function bindTabs() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-asm-tab]'), function (btn) {
      btn.addEventListener('click', function () { switchTab(btn.getAttribute('data-asm-tab'), { scroll: true }); });
    });
  }

  function bindHero() {
    $('asm-hero-start').addEventListener('click', function () { startPracticeFromForm(); });
    $('asm-hero-search').addEventListener('click', function () {
      switchTab('search');
      var input = $('asm-search-input');
      if (input) { input.focus(); scrollToNode(input); }
    });
    $('asm-hero-add').addEventListener('click', openAddWrongModal);
    $('asm-flow-search').addEventListener('click', function () {
      switchTab('search');
      $('asm-search-input').focus();
    });
    $('asm-flow-wrong').addEventListener('click', function () { switchTab('wrong', { scroll: true }); });
    $('asm-goto-wrong').addEventListener('click', function () { switchTab('wrong', { scroll: true }); });
  }

  /* ============================================================
     概览 / 知识地图 / 历史
     ============================================================ */
  function loadOverview() {
    return CLApi.getAssessmentOverview().then(function (ov) {
      S.overview = ov;
      renderOverview();
      rebuildCategoryFilter();
      populateSubcategorySelect(true);
      renderFacetMap();
      renderHistory();
      updatePracticeHint();
      renderWrongStats();
      updateTabsNote();
    }).catch(function (e) {
      setText('asm-tabs-note', '概览加载失败：' + friendlyError(e));
      setText('asm-practice-hint', '题库概览加载失败，请检查后端是否启动或刷新重试。');
    });
  }

  function updateTabsNote() {
    var ov = S.overview; if (!ov) return;
    var st = ov.stats || {};
    setText('asm-tabs-note', '题库 ' + (st.bankTotal != null ? st.bankTotal : '—') + ' 题 · 已校验 ' +
      (st.verifiedTotal != null ? st.verifiedTotal : '—') + '（客观 ' + (st.objectiveTotal != null ? st.objectiveTotal : '—') +
      ' / 参考 ' + (st.referenceTotal != null ? st.referenceTotal : '—') + '）· 待校验 ' +
      (st.pendingTotal != null ? st.pendingTotal : '—') + ' 仅搜题参考');
    var chip = $('asm-hero-chips');
    if (chip && ov.facets && ov.facets.categories) {
      var counts = {};
      ov.facets.categories.forEach(function (c) { counts[c.name] = c.count; });
      var chips = [];
      if (counts['软件工程']) chips.push('软件工程 ' + counts['软件工程'] + ' 题');
      if (counts['软件测试']) chips.push('软件测试 ' + counts['软件测试'] + ' 题');
      chips.push('标准答案 160 题');
      chips.push('待校验 84 题仅作搜题参考');
      chip.innerHTML = chips.map(function (t) { return '<span class="asm-hero-chip">' + esc(t) + '</span>'; }).join('');
    }
  }

  function renderOverview() {
    var ov = S.overview || {}; var st = ov.stats || {};
    setText('asm-stat-bank', st.bankTotal != null ? st.bankTotal : '—');
    setText('asm-stat-verified', st.verifiedTotal != null ? st.verifiedTotal : '—');
    setText('asm-stat-accuracy', fmtPct(st.accuracy));
    setText('asm-stat-wrong', st.wrongTotal != null ? st.wrongTotal : '—');
    setText('asm-tab-center-count', st.objectiveTotal != null ? st.objectiveTotal : '—');
    setText('asm-tab-wrong-count', st.wrongTotal != null ? st.wrongTotal : '—');
    var badge = $('asm-practice-badge');
    if (badge) badge.textContent = '已校验客观题 ' + (st.objectiveTotal != null ? st.objectiveTotal : '—') + ' 道';
  }

  function rebuildCategoryFilter() {
    var sel = $('asm-filter-category'); if (!sel) return;
    var cur = sel.value;
    var cats = (S.overview && S.overview.facets && S.overview.facets.categories) || [];
    if (!cats.length) cats = Object.keys(CATS).map(function (c) { return { name: c, count: null }; });
    var html = '<option value="">全部（工程/测试）</option>';
    cats.forEach(function (c) {
      html += '<option value="' + esc(c.name) + '">' + esc(c.name) + (c.count != null ? '（' + c.count + ' 题）' : '') + '</option>';
    });
    sel.innerHTML = html;
    sel.value = cur || '';
    if (sel.value !== (cur || '')) sel.value = '';
  }

  function subcategoriesFor(cat) {
    var subs = (S.overview && S.overview.facets && S.overview.facets.subcategories) || [];
    if (cat) subs = subs.filter(function (s) { return s.category === cat; });
    if (!subs.length) {
      var names = cat ? (CATS[cat] || []) : [];
      if (!cat) Object.keys(CATS).forEach(function (c) { names = names.concat(CATS[c]); });
      subs = names.map(function (n) { return { category: cat || '', name: n, count: null }; });
    }
    return subs;
  }

  function populateSubcategorySelect(reset) {
    var cat = $('asm-filter-category').value;
    var sel = $('asm-filter-subcategory'); if (!sel) return;
    var cur = reset ? '' : sel.value;
    var subs = subcategoriesFor(cat);
    var html = '<option value="">全部知识点</option>';
    subs.forEach(function (s) {
      html += '<option value="' + esc(s.name) + '">' + esc(s.name) + (s.count != null ? '（' + s.count + '）' : '') + '</option>';
    });
    sel.innerHTML = html;
    sel.value = cur && Array.prototype.some.call(sel.options, function (o) { return o.value === cur; }) ? cur : '';
  }

  function updatePracticeHint() {
    var hint = $('asm-practice-hint'); if (!hint) return;
    if (!S.overview) { hint.textContent = '正在加载题库信息…'; return; }
    var st = S.overview.stats || {}, facets = S.overview.facets || {};
    var cat = $('asm-filter-category').value, sub = $('asm-filter-subcategory').value;
    var count = null;
    if (sub) {
      (facets.subcategories || []).forEach(function (x) { if (x.category === cat && x.name === sub) count = x.count; });
    } else if (cat) {
      (facets.categories || []).forEach(function (x) { if (x.name === cat) count = x.count; });
    }
    var scope = cat ? (sub ? cat + ' › ' + sub : cat) : '全部题库';
    var scopeText = count != null ? ('「' + scope + '」题库共 ' + count + ' 题（含参考/待校验）') : ('当前范围：' + scope);
    hint.textContent = '可自动抽题的已校验客观题共 ' + (st.objectiveTotal != null ? st.objectiveTotal : '—') + ' 道；' +
      scopeText + '。实际只从已校验单选/判断题中抽取，条件组合不足时会提示放宽条件。';
  }

  function renderFacetMap() {
    var box = $('asm-facet-map'); if (!box) return;
    var facets = (S.overview && S.overview.facets) || {};
    var cats = facets.categories || [];
    if (!cats.length) { box.innerHTML = '<p class="asm-map-empty">暂无知识地图数据，完成题库加载后显示。</p>'; return; }
    box.innerHTML = cats.map(function (cat) {
      var subs = (facets.subcategories || []).filter(function (s) { return s.category === cat.name; });
      var subHtml = subs.map(function (s) {
        return '<button type="button" class="asm-map-sub" data-map-cat="' + esc(cat.name) + '" data-map-sub="' + esc(s.name) + '" title="点击带入组卷筛选：' + esc(cat.name) + ' › ' + esc(s.name) + '">' +
          '<span>' + esc(s.name) + '</span><b>' + (s.count != null ? s.count : '—') + '</b></button>';
      }).join('');
      return '<div class="asm-map-group">' +
        '<button type="button" class="asm-map-cat" data-map-cat="' + esc(cat.name) + '" data-map-sub="" title="点击带入组卷筛选：' + esc(cat.name) + '">' +
        '<span class="asm-map-cat-name">' + esc(cat.name) + '</span><b class="asm-map-count">' + (cat.count != null ? cat.count : '—') + '</b></button>' +
        '<div class="asm-map-subs">' + (subHtml || '<span class="asm-map-empty-sub">暂无细分子类</span>') + '</div></div>';
    }).join('');
    if (!box._bound) {
      box._bound = true;
      box.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-map-cat]'); if (!btn) return;
        var cat = btn.getAttribute('data-map-cat') || '';
        var sub = btn.getAttribute('data-map-sub') || '';
        $('asm-filter-category').value = cat;
        populateSubcategorySelect(true);
        if (sub) $('asm-filter-subcategory').value = sub;
        updatePracticeHint();
        switchTab('center');
        scrollToNode($('asm-practice-card'));
        CLUI.toast('已带入筛选：' + (sub ? cat + ' › ' + sub : cat), 'ok');
      });
    }
  }

  function renderHistory() {
    var box = $('asm-history-list'); if (!box) return;
    var hist = (S.overview && S.overview.history) || [];
    setText('asm-history-count', hist.length ? ('最近 ' + hist.length + ' 条') : '暂无记录');
    if (!hist.length) {
      box.innerHTML = '<div class="asm-history-empty">还没有测评记录。完成一次「AI 智能组卷」后，成绩会实时出现在这里。</div>';
      return;
    }
    box.innerHTML = hist.map(function (h) {
      return '<div class="asm-history-item">' +
        '<div class="asm-history-score"><b>' + esc(h.score) + '</b><span>/ ' + esc(h.total) + '</span></div>' +
        '<div class="asm-history-meta"><strong>智能组卷 · ' + esc(h.total) + ' 题</strong><span>' + esc(CLUI.fmtDateTime(h.createdAt)) + ' · 题目来自已校验题库</span></div>' +
        '<span class="asm-history-acc">' + fmtPct(h.accuracy) + '</span></div>';
    }).join('');
  }

  /* ============================================================
     测评中心：组卷 / 答题 / 判分
     ============================================================ */
  function collectFilterReq() {
    var req = { mode: 'bank', count: Number($('asm-filter-count').value) || 5 };
    var cat = $('asm-filter-category').value;
    var sub = $('asm-filter-subcategory').value;
    var diff = $('asm-filter-difficulty').value;
    var qt = $('asm-filter-type').value;
    if (cat) req.category = cat;
    if (sub) req.subcategory = sub;
    if (diff) req.difficulty = diff;
    if (qt) req.qtype = qt;
    return req;
  }

  function bindPracticeForm() {
    $('asm-practice-form').addEventListener('submit', function (e) { e.preventDefault(); startPracticeFromForm(); });
    $('asm-reset-filter').addEventListener('click', function () {
      $('asm-filter-category').value = '';
      populateSubcategorySelect(true);
      $('asm-filter-difficulty').value = '';
      $('asm-filter-type').value = '';
      $('asm-filter-count').value = '5';
      updatePracticeHint();
      CLUI.toast('已重置筛选条件', 'ok');
    });
    $('asm-filter-category').addEventListener('change', function () {
      populateSubcategorySelect(true); updatePracticeHint();
    });
    $('asm-filter-subcategory').addEventListener('change', updatePracticeHint);
    $('asm-filter-difficulty').addEventListener('change', updatePracticeHint);
    $('asm-filter-type').addEventListener('change', updatePracticeHint);
    $('asm-filter-count').addEventListener('change', updatePracticeHint);
  }

  function startPracticeFromForm() {
    startPractice(collectFilterReq());
  }

  function startPractice(req) {
    if (S.quiz && !S.result) {
      if (!window.confirm('当前测评尚未提交，重新组卷会丢弃本次作答，继续吗？')) return;
    }
    if (S.submitting) return;
    var startBtn = $('asm-start-btn');
    var heroBtn = $('asm-hero-start');
    var origStart = startBtn ? startBtn.textContent : '';
    var origHero = heroBtn ? heroBtn.textContent : '';
    if (startBtn) { startBtn.disabled = true; startBtn.textContent = '组卷中…'; }
    if (heroBtn) { heroBtn.disabled = true; heroBtn.textContent = '组卷中…'; }
    return CLApi.createAssessmentPractice(req).then(function (quiz) {
      S.quiz = quiz;
      S.quizMode = quiz.mode || req.mode || 'bank';
      S.answers = {};
      S.result = null;
      switchTab('center');
      $('asm-result-panel').classList.add('hidden');
      clear($('asm-result-panel'));
      renderQuiz();
      scrollToNode($('asm-quiz-panel'));
      CLUI.toast('已生成 ' + (quiz.questions || []).length + ' 道题，请作答', 'ok');
    }).catch(function (e) {
      CLUI.toast(friendlyError(e), 'error');
      if (e && e.code === 'NO_QUESTIONS') {
        setTimeout(function () {
          var cat = $('asm-filter-category').value, sub = $('asm-filter-subcategory').value;
          CLUI.toast('建议在左侧重置筛选，或放宽知识点/难度/题型条件' + (cat ? '（当前：' + cat + (sub ? ' › ' + sub : '') + '）' : ''), '', 5200);
        }, 100);
      }
    }).then(function () {
      if (startBtn) { startBtn.disabled = false; startBtn.textContent = origStart; }
      if (heroBtn) { heroBtn.disabled = false; heroBtn.textContent = origHero; }
    });
  }

  function renderQuiz() {
    var quiz = S.quiz; if (!quiz) return;
    var n = (quiz.questions || []).length;
    var panel = $('asm-quiz-panel');
    clear(panel);
    var isWrong = S.quizMode === 'wrong';
    var titleText = quiz.paperTitle ? ('试卷作答：' + quiz.paperTitle) : (isWrong ? '错题重做' : (quiz.provider === 'variant-practice' ? '举一反三 · 变式练习' : '智能组卷答题'));
    var head = document.createElement('div');
    head.className = 'asm-quiz-head';
    head.innerHTML = '<div><div class="asm-card-eyebrow">' + (isWrong ? 'WRONG QUESTION REDO' : 'AI PRACTICE IN PROGRESS') + '</div>' +
      '<h2>' + esc(titleText) + '</h2>' +
      '<p class="asm-card-desc">共 ' + n + ' 题' + (quiz.totalPoints ? (' · 满分 ' + quiz.totalPoints + ' 分') : '') + ' · ' + (isWrong ? '来自错题本；提交后按判分与掌握度模型更新复习排期。' : '客观题本地确定性判分；填空/开放题按判分分级规则处理，AI 语义判分支持改判。') + '</p></div>' +
      '<div class="asm-quiz-head-side"><span class="asm-quiz-progress" id="asm-quiz-progress" aria-live="polite">已作答 0 / ' + n + '</span>' +
      '<button type="button" class="btn btn-sm btn-ghost" id="asm-quiz-cancel">放弃本次</button></div>';
    panel.appendChild(head);

    var list = document.createElement('div');
    list.className = 'asm-question-list';
    list.id = 'asm-question-list';
    (quiz.questions || []).forEach(function (q, idx) {
      var card = document.createElement('article');
      card.className = 'asm-question';
      card.setAttribute('data-qid', q.id);
      card.setAttribute('data-index', String(idx + 1));
      var qtype = q.type || q.qtype || 'single';
      var isTextQ = (qtype === 'fill' || qtype === 'short' || qtype === 'comprehensive') && !(q.options && q.options.length);
      var opts = '';
      if (!isTextQ) {
        opts = (q.options || []).map(function (opt, oi) {
          var key = qtype === 'judge' ? (oi === 0 ? '✓' : '✗') : (oi < 4 ? 'ABCD'[oi] : String(oi + 1));
          return '<button type="button" class="asm-option" data-qid="' + esc(q.id) + '" data-choice="' + oi + '" aria-pressed="false">' +
            '<span class="asm-option-key">' + key + '</span><span class="asm-option-text">' + esc(opt) + '</span></button>';
        }).join('');
      }
      var inputHtml = isTextQ
        ? '<textarea class="asm-text-input asm-fill-input" data-qid="' + esc(q.id) + '" rows="' + (qtype === 'fill' ? '1' : '3') + '" placeholder="' + (qtype === 'fill' ? '请输入填空答案…' : '请写出你的作答要点（支持对照参考答案自评改判）…') + '" aria-label="第 ' + (idx + 1) + ' 题答案输入"></textarea>'
        : '<div class="asm-options" role="group" aria-label="第 ' + (idx + 1) + ' 题选项">' + opts + '</div>';
      card.innerHTML = '<div class="asm-question-top">' +
        '<span class="asm-q-no">第 ' + (idx + 1) + ' 题</span>' +
        '<span class="asm-type-badge">' + esc(q.typeLabel || TYPE_LABEL[qtype] || '题目') + (qtype === 'multi' ? '（多选）' : '') + '</span>' +
        (q.points != null ? '<span class="asm-q-tags">计分 ' + esc(q.points) + ' 分</span>' : '') +
        '<span class="asm-q-tags">' + esc(q.category || '') + (q.subcategory ? ' · ' + esc(q.subcategory) : '') + '</span>' +
        '<span class="asm-diff-badge diff-' + diffKey(q.difficulty) + '">' + esc(q.difficulty || '入门') + '</span>' +
        (q.verified !== false ? '<span class="asm-verify-badge">已校验</span>' : '') + '</div>' +
        '<div class="asm-question-stem">' + esc(q.stem || '') + '</div>' +
        inputHtml +
        '<div class="asm-question-foot"><span class="asm-q-source">来源：' + esc(q.source || '题库') +
        (q.sourceNo != null ? ' · 第 ' + esc(q.sourceNo) + ' 题' : '') + '</span><span class="asm-q-note" data-note-for="' + esc(q.id) + '"></span></div>';
      list.appendChild(card);
    });
    panel.appendChild(list);

    var foot = document.createElement('div');
    foot.className = 'asm-quiz-foot';
    foot.innerHTML = '<p class="asm-quiz-foot-hint">提交后判分并回显解析；答错自动收录到错题本。客观题由本地规则确定性判分，主观/表述题支持 AI 语义核验或人工改判。</p>' +
      '<div class="asm-quiz-foot-actions"><button type="button" class="btn btn-primary" id="asm-submit-quiz">提交并查看结果</button></div>';
    panel.appendChild(foot);

    list.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.asm-option') : null;
      if (!btn) return;
      selectQuizOption(btn.getAttribute('data-qid'), Number(btn.getAttribute('data-choice')), btn);
    });
    list.addEventListener('input', function (e) {
      var inp = e.target && e.target.closest ? e.target.closest('.asm-fill-input') : null;
      if (!inp || S.result) return;
      var qid = inp.getAttribute('data-qid');
      var val = inp.value;
      S.answers[qid] = val;
      var card = inp.closest('.asm-question');
      if (card) card.classList.toggle('unanswered', !String(val || '').trim());
      var note = document.querySelector('.asm-q-note[data-note-for="' + qid + '"]');
      if (note) note.textContent = String(val || '').trim() ? '已填写（' + val.trim().length + ' 字）' : '';
      updateQuizProgress();
    });
    $('asm-submit-quiz').addEventListener('click', submitQuiz);
    $('asm-quiz-cancel').addEventListener('click', cancelQuiz);
    panel.classList.remove('hidden');
    updateQuizProgress();
  }

  function selectQuizOption(qid, choice, clicked) {
    if (!S.quiz || S.result) return;
    var q = (S.quiz.questions || []).find(function (x) { return x.id === qid; }) || {};
    var qtype = q.type || q.qtype || 'single';
    var card = clicked.closest('.asm-question');
    if (card) card.classList.remove('unanswered');
    if (qtype === 'multi') {
      var arr = Array.isArray(S.answers[qid]) ? S.answers[qid].slice() : [];
      var pos = arr.indexOf(choice);
      if (pos >= 0) arr.splice(pos, 1); else arr.push(choice);
      arr.sort(function (a, b) { return a - b; });
      S.answers[qid] = arr;
      Array.prototype.forEach.call(card.querySelectorAll('.asm-option'), function (b) {
        var on = arr.indexOf(Number(b.getAttribute('data-choice'))) >= 0;
        b.classList.toggle('active', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      var mNote = document.querySelector('.asm-q-note[data-note-for="' + qid + '"]');
      if (mNote) mNote.textContent = arr.length ? ('已多选 ' + arr.length + ' 项（' + arr.map(function (x) { return x < 26 ? 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[x] : String(x + 1); }).join('、') + '）') : '';
      updateQuizProgress();
      return;
    }
    S.answers[qid] = choice;
    Array.prototype.forEach.call(document.querySelectorAll('.asm-option[data-qid="' + qid + '"]'), function (b) {
      var on = b === clicked;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    var note = document.querySelector('.asm-q-note[data-note-for="' + qid + '"]');
    if (note) {
      var keyEl = clicked.querySelector('.asm-option-key');
      note.textContent = '已选择：' + (keyEl ? keyEl.textContent : '');
    }
    updateQuizProgress();
  }

  function isAnswerFilled(val) {
    if (val === undefined || val === null) return false;
    if (Array.isArray(val)) return val.length > 0;
    if (typeof val === 'string') return val.trim().length > 0;
    return true;
  }

  function updateQuizProgress() {
    var t = $('asm-quiz-progress');
    if (!t) return;
    var total = S.quiz ? (S.quiz.questions || []).length : 0;
    var answered = 0;
    if (S.quiz) (S.quiz.questions || []).forEach(function (q) {
      if (Object.prototype.hasOwnProperty.call(S.answers, q.id) && isAnswerFilled(S.answers[q.id])) answered++;
    });
    t.textContent = '已作答 ' + answered + ' / ' + total;
  }

  function cancelQuiz() {
    if (!S.quiz) return;
    if (!window.confirm('放弃本次测评？已作答内容不会保存。')) return;
    S.quiz = null; S.answers = {}; S.result = null;
    var panel = $('asm-quiz-panel');
    panel.classList.add('hidden'); clear(panel);
    switchTab('center');
    scrollToNode($('asm-practice-card'));
    CLUI.toast('已放弃本次测评', '');
  }

  function submitQuiz() {
    var quiz = S.quiz;
    if (!quiz || S.submitting) return;
    var missing = (quiz.questions || []).filter(function (q) { return !isAnswerFilled(S.answers[q.id]); });
    if (missing.length) {
      CLUI.toast('还有 ' + missing.length + ' 题未作答，请全部作答后提交', 'error');
      missing.forEach(function (q) {
        var card = document.querySelector('.asm-question[data-qid="' + q.id + '"]');
        if (card) card.classList.add('unanswered');
      });
      var first = document.querySelector('.asm-question[data-qid="' + missing[0].id + '"]');
      if (first) scrollToNode(first);
      return;
    }
    var btn = $('asm-submit-quiz');
    S.submitting = true;
    if (btn) { btn.disabled = true; btn.textContent = '判分中…'; }
    var answers = (quiz.questions || []).map(function (q) {
      var qt = q.type || q.qtype || 'single', v = S.answers[q.id];
      var item = { questionId: q.id };
      if (qt === 'multi') item.choices = Array.isArray(v) ? v : [];
      else if (qt === 'fill' || qt === 'short' || qt === 'comprehensive') {
        if (typeof v === 'number') item.choice = v; else item.text = String(v == null ? '' : v);
      } else item.choice = typeof v === 'number' ? v : -1;
      return item;
    });
    CLApi.submitAnswers(quiz.quizId, answers).then(function (res) {
      S.result = res;
      S.submitting = false;
      var panel = $('asm-quiz-panel');
      panel.classList.add('hidden'); clear(panel);
      renderResult(res, quiz);
      loadOverview();
      loadWrong();
      scrollToNode($('asm-result-panel'));
      CLUI.toast('测评完成：答对 ' + res.score + ' / ' + res.total, res.score === res.total ? 'ok' : '');
    }).catch(function (e) {
      S.submitting = false;
      var b = $('asm-submit-quiz');
      if (b) { b.disabled = false; b.textContent = '提交并查看结果'; }
      CLUI.toast('提交失败：' + friendlyError(e), 'error');
    });
  }

  function reviewOptionHtml(opt, oi, p, my, q) {
    var isJudge = (p.qtype || q.type) === 'judge';
    var key = isJudge ? (oi === 0 ? '✓' : '✗') : (oi < 4 ? 'ABCD'[oi] : String(oi + 1));
    var cls = 'asm-review-opt';
    if (oi === p.answerIndex) cls += ' correct';
    if (typeof my === 'number' && my === oi && my !== p.answerIndex) cls += ' wrong';
    if (typeof my === 'number' && my === oi && my === p.answerIndex) cls += ' chosen-correct';
    return '<li class="' + cls + '"><span class="asm-review-key">' + key + '</span><span class="asm-review-opt-text">' + esc(opt) + '</span>' +
      (oi === p.answerIndex ? '<em class="asm-mark-right">正确答案</em>' : '') +
      (typeof my === 'number' && my === oi && my !== p.answerIndex ? '<em class="asm-mark-wrong">你的选择</em>' : '') + '</li>';
  }

  function renderResult(res, quiz) {
    var panel = $('asm-result-panel'); if (!panel) return;
    clear(panel); panel.classList.remove('hidden');
    var qMap = {};
    (quiz.questions || []).forEach(function (q) { qMap[q.id] = q; });
    var total = res.total || 0;
    var score = res.score || 0;
    var pct = total ? Math.round(score / total * 1000) / 10 : 0;
    var wrongCount = Math.max(0, total - score);

    var perHtml = (res.perQuestion || []).map(function (p, idx) {
      var q = qMap[p.questionId] || {};
      var qtype = p.qtype || q.type || 'single';
      var rawMy = Object.prototype.hasOwnProperty.call(S.answers, p.questionId) ? S.answers[p.questionId] : undefined;
      var my = rawMy;
      if (my === undefined && typeof p.myChoice === 'number') my = p.myChoice;
      if (my === undefined && typeof p.choice === 'number') my = p.choice;
      var optsArr = q.options || p.options || [];
      var isJudge = qtype === 'judge';
      var correctIndices = Array.isArray(p.answerIndices) && p.answerIndices.length ? p.answerIndices :
        (typeof p.answerIndex === 'number' && p.answerIndex >= 0 ? [p.answerIndex] : []);
      var myIndices = qtype === 'multi'
        ? (Array.isArray(my) ? my : (typeof my === 'number' ? [my] : []))
        : (typeof my === 'number' ? [my] : []);
      var optsHtml = '';
      if (!(qtype === 'fill' || qtype === 'short' || qtype === 'comprehensive') || optsArr.length) {
        optsHtml = optsArr.map(function (opt, oi) {
          var isRight = correctIndices.indexOf(oi) >= 0;
          var isMine = myIndices.indexOf(oi) >= 0;
          var key = isJudge ? (oi === 0 ? '✓' : '✗') : (oi < 4 ? 'ABCD'[oi] : String(oi + 1));
          var cls = 'asm-review-opt' + (isRight ? ' correct' : '') + (isMine && !isRight ? ' wrong' : '') + (isMine && isRight ? ' chosen-correct' : '');
          return '<li class="' + cls + '"><span class="asm-review-key">' + key + '</span><span class="asm-review-opt-text">' + esc(opt) + '</span>' +
            (isRight ? '<em class="asm-mark-right">正确答案</em>' : '') +
            (isMine && !isRight ? '<em class="asm-mark-wrong">你的选择</em>' : '') + '</li>';
        }).join('');
      }
      var labelIdx = function (i) { return i < 26 ? 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[i] : String(i + 1); };
      var myLabel = '';
      if (p.userAnswerLabel) myLabel = p.userAnswerLabel;
      else if (qtype === 'multi' && myIndices.length) myLabel = myIndices.map(labelIdx).join('、');
      else if (typeof my === 'number' && optsArr[my] != null) myLabel = isJudge ? optsArr[my] : (labelIdx(my) + '．' + optsArr[my]);
      else if (typeof my === 'string') myLabel = my;
      var correctLabel = p.answerLabel || '';
      if (!correctLabel) {
        if (qtype === 'multi' && correctIndices.length) {
          correctLabel = correctIndices.map(function (oi) { return labelIdx(oi) + (optsArr[oi] != null ? '．' + optsArr[oi] : ''); }).join('；');
        } else if (typeof p.answerIndex === 'number' && p.answerIndex >= 0 && optsArr[p.answerIndex] != null) {
          correctLabel = isJudge ? optsArr[p.answerIndex] : (labelIdx(p.answerIndex) + '．' + optsArr[p.answerIndex]);
        } else if (p.answerText) correctLabel = p.answerText;
      }
      var src = p.source || q.source || '题库';
      var srcNo = p.sourceNo != null ? p.sourceNo : q.sourceNo;
      var bankQid = p.bankQuestionId || q.bankQuestionId || '';
      var stemShort = String(p.stem || q.stem || '').slice(0, 60);
      var gMode = p.gradingMode || (p.correct !== undefined ? 'deterministic' : '');
      var gBadge = '';
      if (gMode === 'manual-override' || p.overridden) gBadge = '<span class="cl-grade-badge det">人工改判</span>';
      else if (p.aiJudged || gMode === 'ai-semantic') gBadge = '<span class="cl-grade-badge ai">AI 语义判分</span>';
      else if (p.pendingReview || gMode === 'self-review' || gMode === 'deterministic-strict') gBadge = '<span class="cl-grade-badge strict">' + (gMode === 'self-review' ? '待自评' : '严格匹配·待复核') + '</span>';
      else if (gMode) gBadge = '<span class="cl-grade-badge det">本地规则判分</span>';
      var ptsTxt = (p.points != null && p.earnedPoints != null) ? (' · 得分 ' + p.earnedPoints + ' / ' + p.points + ' 分') : (p.points != null ? (' · 本题 ' + p.points + ' 分') : '');
      return '<article class="asm-review-item ' + (p.correct ? 'ok' : 'bad') + '" data-review-qid="' + esc(p.questionId) + '">' +
        '<div class="asm-review-head"><span class="asm-review-result">' + (p.correct ? '✓ 答对' : '✗ 答错') + '</span>' +
        '<span class="asm-q-no">第 ' + (idx + 1) + ' 题' + ptsTxt + '</span>' +
        '<span class="asm-type-badge">' + esc(TYPE_LABEL[qtype] || q.typeLabel || '题目') + '</span>' + gBadge +
        '<span class="asm-q-tags">' + esc(p.category || q.category || '') + ((p.subcategory || q.subcategory) ? ' · ' + esc(p.subcategory || q.subcategory) : '') + '</span></div>' +
        '<div class="asm-review-stem">' + esc(p.stem || q.stem || '') + '</div>' +
        (optsHtml ? '<ul class="asm-review-opts">' + optsHtml + '</ul>' : '') +
        '<div class="asm-answer-compare"><span class="asm-ans-yours">你的答案：<b>' + esc(myLabel || '未作答') + '</b></span>' +
        '<span class="asm-ans-right">' + (qtype === 'short' || qtype === 'comprehensive' ? '参考答案' : '正确答案') + '：<b>' + esc(correctLabel || '—') + '</b></span></div>' +
        (p.judgeNote ? '<p class="cl-hint-text" style="margin:6px 0 0">' + esc(p.judgeNote) + '</p>' : '') +
        (p.analysis ? '<div class="asm-analysis-block"><div class="asm-analysis-label">原解析</div><p>' + esc(p.analysis) + '</p></div>' : '<p class="asm-no-analysis">本题暂无原解析。</p>') +
        '<div class="asm-review-foot"><span class="asm-q-source">来源：' + esc(src) + (srcNo != null ? ' · 第 ' + esc(srcNo) + ' 题' : '') + '</span>' +
        '<div class="asm-review-actions">' +
        '<button type="button" class="btn btn-sm btn-ghost asm-review-regrade" data-regrade-qid="' + esc(p.questionId) + '">⚖ 申诉改判</button>' +
        (bankQid ? '<button type="button" class="btn btn-sm btn-ghost asm-review-res" data-bank-qid="' + esc(bankQid) + '" data-stem="' + esc(stemShort) + '">📚 查资料</button>' : '') +
        (p.correct ? '' : '<button type="button" class="btn btn-sm btn-ghost asm-review-wrong" data-goto-wrong="1">去错题本查看</button>') +
        '</div></div>' +
        '<div class="cl-regrade-box hidden" data-regrade-box="' + esc(p.questionId) + '">' +
          '<div class="row" style="margin-bottom:8px">' +
            '<label class="cl-switch-line"><input type="radio" name="rg-' + esc(p.questionId) + '" value="true"' + (p.correct ? ' checked' : '') + '> 我答对了（判为正确）</label>' +
            '<label class="cl-switch-line"><input type="radio" name="rg-' + esc(p.questionId) + '" value="false"' + (!p.correct ? ' checked' : '') + '> 我答错了（判为错误）</label>' +
          '</div>' +
          '<input type="text" class="asm-text-input" maxlength="200" data-rg-reason="' + esc(p.questionId) + '" placeholder="填写改判理由（可选），如：填空同义表述等价 / 主观要点已覆盖">' +
          '<div class="row" style="margin-top:8px">' +
            '<button type="button" class="btn btn-sm btn-primary" data-rg-submit="' + esc(p.questionId) + '">提交改判</button>' +
            '<button type="button" class="btn btn-sm btn-ghost" data-rg-cancel="' + esc(p.questionId) + '">取消</button>' +
          '</div></div>' +
        '</article>';
    }).join('');

    var earnedPtsInfo = (res.earnedPoints != null && res.totalPoints != null)
      ? (' · 卷面得分 ' + res.earnedPoints + ' / ' + res.totalPoints + ' 分') : '';

    panel.innerHTML = '<div class="card asm-result-card">' +
      '<div class="asm-result-head"><div class="asm-result-score" aria-label="得分 ' + score + ' / ' + total + '"><b>' + score + '</b><span>/ ' + total + '</span></div>' +
      '<div class="asm-result-copy"><div class="asm-card-eyebrow">PRACTICE RESULT</div><h2>' + (wrongCount === 0 ? '全部答对，漂亮！' : '本次答错 ' + wrongCount + ' 题，已自动收录错题本') + '</h2>' +
      '<p class="asm-card-desc">正确率 ' + pct + '% · 共 ' + total + ' 题' + earnedPtsInfo + ' · 提交后由' + (CLApi.isOffline() ? '离线本地判分' : '服务端判分') + '</p></div>' +
      '<div class="asm-result-actions"><button type="button" id="asm-result-wrong-btn" class="btn btn-primary">去错题本巩固</button>' +
      '<button type="button" id="asm-result-again-btn" class="btn btn-ghost">再测一次</button></div></div>' +
      (wrongCount > 0 ? '<div class="asm-result-note">答错题已按题库去重收录到错题本并累加错误次数；可设置 0~5 星重要度、查看解析或联动资源库查资料。</div>' : '') +
      '<div class="asm-review-list">' + (perHtml || '<p class="asm-no-analysis">暂无逐题解析。</p>') + '</div></div>';

    var wrongBtn = $('asm-result-wrong-btn');
    if (wrongBtn) wrongBtn.addEventListener('click', function () { switchTab('wrong', { scroll: true }); });
    var againBtn = $('asm-result-again-btn');
    if (againBtn) againBtn.addEventListener('click', function () {
      S.result = null; S.quiz = null; S.answers = {};
      panel.classList.add('hidden'); clear(panel);
      switchTab('center');
      scrollToNode($('asm-practice-card'));
      var start = $('asm-start-btn'); if (start) start.focus();
    });
    Array.prototype.forEach.call(panel.querySelectorAll('.asm-review-res'), function (btn) {
      btn.addEventListener('click', function () { openQuestionResources(btn.getAttribute('data-bank-qid'), btn.getAttribute('data-stem') || ''); });
    });
    Array.prototype.forEach.call(panel.querySelectorAll('.asm-review-wrong'), function (btn) {
      btn.addEventListener('click', function () { switchTab('wrong', { scroll: true }); });
    });
    Array.prototype.forEach.call(panel.querySelectorAll('.asm-review-regrade'), function (btn) {
      btn.addEventListener('click', function () {
        var qid = btn.getAttribute('data-regrade-qid');
        var box = panel.querySelector('[data-regrade-box="' + qid + '"]');
        if (box) box.classList.toggle('hidden');
      });
    });
    Array.prototype.forEach.call(panel.querySelectorAll('[data-rg-cancel]'), function (btn) {
      btn.addEventListener('click', function () {
        var box = panel.querySelector('[data-regrade-box="' + btn.getAttribute('data-rg-cancel') + '"]');
        if (box) box.classList.add('hidden');
      });
    });
    Array.prototype.forEach.call(panel.querySelectorAll('[data-rg-submit]'), function (btn) {
      btn.addEventListener('click', function () {
        var qid = btn.getAttribute('data-rg-submit');
        var sel = panel.querySelector('input[name="rg-' + qid + '"]:checked');
        var correct = sel ? sel.value === 'true' : false;
        var ri = panel.querySelector('[data-rg-reason="' + qid + '"]');
        btn.disabled = true; btn.textContent = '正在改判…';
        CLApi.regradeQuizItem(quiz.quizId, qid, { correct: correct, reason: ri ? ri.value : '' }).then(function (newRes) {
          S.result = newRes;
          renderResult(newRes, quiz);
          loadOverview(); loadWrong();
          CLUI.toast('已改判为「' + (correct ? '答对' : '答错') + '」，得分与错题掌握记录已同步更新', 'ok');
        }).catch(function (e) {
          btn.disabled = false; btn.textContent = '提交改判';
          CLUI.toast('改判失败：' + friendlyError(e), 'error');
        });
      });
    });
  }

  /* ============================================================
     错题本
     ============================================================ */
  function findWrong(id) {
    for (var i = 0; i < S.wrong.items.length; i++) if (S.wrong.items[i].id === id) return S.wrong.items[i];
    return null;
  }

  function loadWrong() {
    var seq = ++S.wrong.seq;
    var params = { status: S.wrong.status, q: S.wrong.q.trim(), limit: 100 };
    if (S.wrong.stars !== null) params.stars = S.wrong.stars;
    if (S.wrong.category) params.category = S.wrong.category;
    if (!S.wrong.loaded) setText('asm-wrong-count', '正在加载错题…');
    return CLApi.listWrongQuestions(params).then(function (res) {
      if (seq !== S.wrong.seq) return;
      S.wrong.items = res.items || [];
      S.wrong.total = res.total != null ? res.total : S.wrong.items.length;
      S.wrong.stats = res.stats || null;
      S.wrong.loaded = true;
      renderWrongStats();
      renderWrongChips();
      renderWrongList();
      updateWrongResetButton();
    }).catch(function (e) {
      if (seq !== S.wrong.seq) return;
      S.wrong.loaded = true;
      setText('asm-wrong-count', '错题加载失败');
      renderWrongChips();
      var list = $('asm-wrong-list'), empty = $('asm-wrong-empty');
      clear(list); list.classList.add('hidden'); empty.classList.remove('hidden');
      empty.innerHTML = '<div class="asm-state-icon" aria-hidden="true">⚠️</div><h3>错题加载失败</h3><p>' + esc(friendlyError(e)) + '</p>' +
        '<div class="asm-state-actions"><button type="button" class="btn btn-primary" data-wrong-action="retry">重试</button></div>';
    });
  }

  function renderWrongStats() {
    var ws = wrongStats();
    var total = ws.total != null ? ws.total : (S.wrong.total || 0);
    var review = ws.review != null ? ws.review : 0;
    var mastered = ws.mastered != null ? ws.mastered : 0;
    setText('asm-wrong-stat-review', review);
    setText('asm-wrong-stat-mastered', mastered);
    setText('asm-wrong-stat-total', total);
    setText('asm-tab-wrong-count', total);
    setText('asm-stat-wrong', total);
  }

  function renderWrongChips() {
    var statusBox = $('asm-wrong-status-chips'); if (!statusBox) return;
    var ws = wrongStats();
    var statuses = [
      { key: 'all', label: '全部', count: ws.total },
      { key: 'review', label: '待复习', count: ws.review },
      { key: 'mastered', label: '已掌握', count: ws.mastered }
    ];
    statusBox.innerHTML = statuses.map(function (s) {
      var on = S.wrong.status === s.key;
      return '<button type="button" class="asm-chip' + (on ? ' active' : '') + '" data-wrong-status="' + s.key + '" aria-pressed="' + (on ? 'true' : 'false') + '">' +
        esc(s.label) + (s.count != null ? '<span class="asm-chip-count">' + esc(s.count) + '</span>' : '') + '</button>';
    }).join('');

    var starBox = $('asm-wrong-star-chips');
    var starKeys = ['all', '5', '4', '3', '2', '1', '0'];
    starBox.innerHTML = starKeys.map(function (k) {
      var value = k === 'all' ? null : Number(k);
      var on = S.wrong.stars === value;
      var label = k === 'all' ? '全部星级' : (k === '0' ? '0 星' : '★ ' + k);
      var title = k === 'all' ? '全部星级' : (k === '0' ? '0 星 · 待评估' : k + ' 星 · ' + STAR_LABELS[Number(k)]);
      return '<button type="button" class="asm-chip' + (on ? ' active' : '') + (k !== 'all' && k !== '0' ? ' asm-chip-star' : '') + '" data-wrong-stars="' + k + '" aria-pressed="' + (on ? 'true' : 'false') + '" title="' + esc(title) + '">' + esc(label) + '</button>';
    }).join('');

    var catBox = $('asm-wrong-cat-chips');
    var cats = Object.keys(CATS);
    catBox.innerHTML = '<button type="button" class="asm-chip' + (S.wrong.category === '' ? ' active' : '') + '" data-wrong-cat="" aria-pressed="' + (S.wrong.category === '' ? 'true' : 'false') + '">全部分类</button>' +
      cats.map(function (c) {
        var on = S.wrong.category === c;
        return '<button type="button" class="asm-chip' + (on ? ' active' : '') + '" data-wrong-cat="' + esc(c) + '" aria-pressed="' + (on ? 'true' : 'false') + '">' + esc(c) + '</button>';
      }).join('');
  }

  function hasWrongFilter() {
    return S.wrong.status !== 'all' || S.wrong.stars !== null || !!S.wrong.q.trim() || !!S.wrong.category;
  }

  function updateWrongResetButton() {
    var btn = $('asm-wrong-reset'); if (!btn) return;
    btn.classList.toggle('hidden', !hasWrongFilter());
  }

  function formatWrongAnswer(w) {
    if (w.answerLabel) return w.answerLabel;
    if (w.answerText) return w.answerText;
    if (typeof w.answerIndex === 'number' && w.options && w.options[w.answerIndex] != null) {
      return w.type === 'judge' ? w.options[w.answerIndex] : ('ABCD'[w.answerIndex] + '．' + w.options[w.answerIndex]);
    }
    return '';
  }

  function renderWrongDetail(w) {
    var opts = (w.options || []).map(function (opt, oi) {
      var key = w.type === 'judge' ? (oi === 0 ? '✓' : '✗') : (oi < 4 ? 'ABCD'[oi] : String(oi + 1));
      var cls = 'asm-review-opt';
      if (typeof w.answerIndex === 'number' && oi === w.answerIndex) cls += ' correct';
      if (typeof w.myChoice === 'number' && oi === w.myChoice && oi !== w.answerIndex) cls += ' wrong';
      return '<li class="' + cls + '"><span class="asm-review-key">' + key + '</span><span class="asm-review-opt-text">' + esc(opt) + '</span>' +
        (typeof w.answerIndex === 'number' && oi === w.answerIndex ? '<em class="asm-mark-right">正确</em>' : '') +
        (typeof w.myChoice === 'number' && oi === w.myChoice && oi !== w.answerIndex ? '<em class="asm-mark-wrong">我的选择</em>' : '') + '</li>';
    }).join('');
    var answer = formatWrongAnswer(w) || '—';
    var source = w.origin === 'manual' ? '手动录入' : (w.sourceName || '题库');
    var html = '';
    if (opts) html += '<ul class="asm-review-opts">' + opts + '</ul>';
    html += '<div class="asm-wrong-detail-grid">' +
      '<div class="asm-wrong-detail-box"><span>我的答案</span><b>' + esc(w.myAnswerLabel || '未记录') + '</b></div>' +
      '<div class="asm-wrong-detail-box right"><span>' + (w.verified ? '标准答案' : '参考答案') + '</span><b>' + esc(answer) + '</b></div></div>';
    html += '<div class="asm-analysis-block"><div class="asm-analysis-label">解析 / 笔记</div><p>' + esc(w.analysis || '暂无解析，可点击「AI 搜题讲解」让 AI 结合题库知识详细讲解，或点击「查资料」联动资源库。') + '</p></div>';
    var tags = (w.tags || []).map(function (t) { return '<span class="asm-tag">' + esc(t) + '</span>'; }).join('');
    html += '<div class="asm-wrong-detail-meta"><span>来源：' + esc(source) + (w.sourceNo != null ? ' · 第 ' + esc(w.sourceNo) + ' 题' : '') + '</span>' +
      '<span>收录：' + esc(w.origin === 'manual' ? '手动录入' : '作答答错自动收录') + '</span>' +
      '<span>最近更新：' + esc(CLUI.fmtDateTime(w.updatedAt || w.createdAt)) + '</span>' +
      (tags ? '<div class="asm-tags">' + tags + '</div>' : '') + '</div>';
    return html;
  }

  function renderWrongCard(w) {
    var mState = w.masteryState || (w.status === 'mastered' ? 'mastered' : (Number(w.attemptsCount || 0) > 0 ? 'learning' : 'new'));
    var mastered = w.status === 'mastered' || mState === 'mastered';
    var answer = formatWrongAnswer(w) || '—';
    var source = w.origin === 'manual' ? '手动录入' : (w.origin === 'paper' ? '组卷测评' : (w.sourceName || '题库'));
    var stars = Number(w.stars) || 0;
    var starButtons = [0, 1, 2, 3, 4, 5].map(function (n) {
      var on = n === 0 ? stars === 0 : n <= stars;
      var title = n === 0 ? '0 星 · 待评估' : (n + ' 星 · ' + STAR_LABELS[n]);
      return '<button type="button" class="asm-star-btn' + (on ? ' on' : '') + (n === 0 ? ' zero' : '') + '" data-wrong-action="star" data-stars="' + n + '" aria-pressed="' + (stars === n ? 'true' : 'false') + '" title="' + esc(title) + '" aria-label="设为 ' + n + ' 星">' + (n === 0 ? '0' : '★') + '</button>';
    }).join('');
    var tagsHtml = (w.tags || []).slice(0, 4).map(function (t) { return '<span class="asm-tag">' + esc(t) + '</span>'; }).join('');
    var prob = Number(w.masteryProb != null ? w.masteryProb : (mastered ? 0.85 : 0.2));
    var probPct = Math.max(0, Math.min(100, Math.round(prob * 100)));
    var mPillTxt = mastered ? '✓ 已掌握' : (mState === 'learning' ? '● 待复习（复习中）' : '● 待复习');
    var meterCls = probPct >= 75 ? 'ok' : (probPct >= 40 ? 'warn' : 'err');
    var attempts = Number(w.attemptsCount || 0), corr = Number(w.correctAttempts || 0);
    var dueTxt = w.nextReviewAt ? String(w.nextReviewAt).slice(0, 10) : '待定';
    var originChip = w.origin === 'paper' ? '<span class="cl-pill info">来源：试卷</span>' : (w.origin === 'variant' ? '<span class="cl-pill info">来源：变式</span>' : '');
    var masteryBox = '<div class="cl-mastery-box" aria-label="掌握度与重要度分离">' +
      '<div class="cl-mastery-top"><span><b>掌握概率</b> <span class="cl-hint-text">（由做题历史驱动，达标线 75%）</span></span>' + originChip + '<span class="cl-pill muted">手动重要度 ★' + stars + '</span></div>' +
      '<div class="cl-mastery-bar-row"><div class="cl-meter ' + meterCls + '"><span style="width:' + probPct + '%"></span></div><span class="cl-mastery-pct">' + probPct + '%</span></div>' +
      '<div class="cl-mastery-sub">累计作答 ' + attempts + ' 次 · 答对 ' + corr + ' 次 · 下次到期复习：' + esc(dueTxt) + '</div></div>';
    return '<article class="card asm-wrong-card' + (mastered ? ' is-mastered' : '') + '" data-wrong-id="' + esc(w.id) + '">' +
      '<div class="asm-wrong-card-top"><div class="asm-wrong-badges">' +
      '<span class="asm-type-badge">' + esc(w.typeLabel || TYPE_LABEL[w.type] || '题目') + '</span>' +
      '<span class="asm-q-tags">' + esc(w.category || '') + (w.subcategory ? ' · ' + esc(w.subcategory) : '') + '</span>' +
      '<span class="asm-diff-badge diff-' + diffKey(w.difficulty) + '">' + esc(w.difficulty || '入门') + '</span>' +
      (w.verified ? '<span class="asm-verify-badge">已校验</span>' : '<span class="asm-pending-badge">' + (w.origin === 'manual' ? '手动录入' : '待核对') + '</span>') +
      '</div><div class="asm-wrong-status-wrap"><span class="asm-status-pill ' + (mastered ? 'mastered' : 'review') + '">' + mPillTxt + '</span>' +
      '<span class="asm-wrong-count-pill" title="累计答错次数">错 ' + esc(w.wrongCount || 1) + ' 次</span></div></div>' +
      '<h3 class="asm-wrong-stem">' + esc(w.stem || '') + '</h3>' +
      '<div class="asm-wrong-answer-row"><span class="asm-wrong-answer-chip">' + (w.verified ? '标准答案' : '参考答案') + '：<b>' + esc(answer) + '</b></span>' +
      '<span class="asm-wrong-my-chip">我的答案：' + esc(w.myAnswerLabel || '未记录') + '</span>' +
      '<span class="asm-wrong-source">来源：' + esc(source) + (w.sourceNo != null ? ' · 第 ' + esc(w.sourceNo) + ' 题' : '') + '</span></div>' +
      (tagsHtml ? '<div class="asm-tags">' + tagsHtml + '</div>' : '') +
      masteryBox +
      '<div class="asm-star-row"><span class="asm-star-label">重要度</span><div class="asm-star-group" role="group" aria-label="错题重要度（0~5 星，越高越重要）">' + starButtons + '</div>' +
      '<span class="asm-star-value">' + stars + ' 星 · ' + esc(STAR_LABELS[stars] || '待评估') + '</span></div>' +
      '<div class="asm-wrong-actions-row">' +
      '<button type="button" class="btn btn-sm btn-primary" data-wrong-action="redo">♻ 重做</button>' +
      '<button type="button" class="btn btn-sm" data-wrong-action="toggle-detail" aria-expanded="false">查看解析</button>' +
      '<button type="button" class="btn btn-sm" data-wrong-action="variant">🧬 举一反三</button>' +
      '<button type="button" class="btn btn-sm" data-wrong-action="source">🎬 课堂出处</button>' +
      '<button type="button" class="btn btn-sm" data-wrong-action="to-note">📝 复盘笔记</button>' +
      '<button type="button" class="btn btn-sm" data-wrong-action="resources">📚 查资料</button>' +
      '<button type="button" class="btn btn-sm btn-ghost" data-wrong-action="search-same">AI 搜题讲解</button>' +
      '<button type="button" class="btn btn-sm btn-ghost" data-wrong-action="toggle-status">' + (mastered ? '重新加入待复习' : '标记已掌握') + '</button>' +
      '<button type="button" class="btn btn-sm btn-ghost asm-danger" data-wrong-action="delete">删除</button>' +
      '</div>' +
      '<div class="asm-wrong-plus-slot"></div>' +
      '<div class="asm-wrong-detail hidden">' + renderWrongDetail(w) + '</div></article>';
  }

  function renderWrongList() {
    var list = $('asm-wrong-list'), empty = $('asm-wrong-empty');
    if (!list || !empty) return;
    clear(list);
    var stats = wrongStats();
    var total = stats.total != null ? stats.total : S.wrong.total;
    setText('asm-wrong-count', S.wrong.items.length === 0 ? '当前没有错题' : ('当前显示 ' + S.wrong.items.length + ' 条 / 错题本共 ' + total + ' 条 · 按星级从高到低排序'));
    if (!S.wrong.items.length) {
      list.classList.add('hidden');
      empty.classList.remove('hidden');
      var filtered = hasWrongFilter();
      empty.innerHTML = '<div class="asm-state-icon" aria-hidden="true">' + (filtered ? '🔍' : '📕') + '</div>' +
        '<h3>' + (filtered ? '没有符合条件的错题' : '错题本还是空的') + '</h3>' +
        '<p>' + (filtered ? '当前筛选条件下没有错题，试试清除筛选或换个关键词。' : '完成一次 AI 智能组卷，答错的题会自动收录到这里；也可以手动录入错题并设置 0~5 星重要度。') + '</p>' +
        '<div class="asm-state-actions">' +
        (filtered ? '<button type="button" class="btn btn-primary" data-wrong-action="reset-filter">清除筛选</button>' : '<button type="button" class="btn btn-primary" data-wrong-action="go-center">开始测评</button><button type="button" class="btn" data-wrong-action="add">＋ 录入错题</button>') +
        '</div>';
      return;
    }
    empty.classList.add('hidden');
    list.classList.remove('hidden');
    list.innerHTML = S.wrong.items.map(renderWrongCard).join('');
  }

  function bindWrongToolbar() {
    $('asm-add-wrong-btn').addEventListener('click', openAddWrongModal);
    $('asm-redo-wrong-btn').addEventListener('click', function () { startWrongRedo(null); });
    $('asm-wrong-reset').addEventListener('click', resetWrongFilters);
    $('asm-wrong-search-clear').addEventListener('click', function () {
      var input = $('asm-wrong-search');
      input.value = ''; S.wrong.q = '';
      $('asm-wrong-search-clear').classList.add('hidden');
      loadWrong(); input.focus();
    });
    var input = $('asm-wrong-search');
    input.addEventListener('input', function () {
      var val = input.value;
      $('asm-wrong-search-clear').classList.toggle('hidden', !val);
      clearTimeout(S.wrongSearchTimer);
      S.wrongSearchTimer = setTimeout(function () {
        var next = val.trim();
        if (S.wrong.q === next) return;
        S.wrong.q = next;
        loadWrong();
      }, 260);
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        clearTimeout(S.wrongSearchTimer);
        S.wrong.q = input.value.trim();
        loadWrong();
      }
    });
    $('asm-wrong-status-chips').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-wrong-status]'); if (!btn) return;
      var v = btn.getAttribute('data-wrong-status');
      if (S.wrong.status === v) return;
      S.wrong.status = v; loadWrong();
    });
    $('asm-wrong-star-chips').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-wrong-stars]'); if (!btn) return;
      var raw = btn.getAttribute('data-wrong-stars');
      var v = raw === 'all' ? null : Number(raw);
      if (S.wrong.stars === v) return;
      S.wrong.stars = v; loadWrong();
    });
    $('asm-wrong-cat-chips').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-wrong-cat]'); if (!btn) return;
      var v = btn.getAttribute('data-wrong-cat') || '';
      if (S.wrong.category === v) return;
      S.wrong.category = v; loadWrong();
    });
    $('asm-wrong-list').addEventListener('click', onWrongListClick);
    $('asm-wrong-empty').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-wrong-action]'); if (!btn) return;
      var action = btn.getAttribute('data-wrong-action');
      if (action === 'reset-filter') resetWrongFilters();
      else if (action === 'go-center') { switchTab('center'); scrollToNode($('asm-practice-card')); }
      else if (action === 'add') openAddWrongModal();
      else if (action === 'retry') loadWrong();
    });
  }

  function resetWrongFilters() {
    S.wrong.status = 'all'; S.wrong.stars = null; S.wrong.q = ''; S.wrong.category = '';
    var input = $('asm-wrong-search'); if (input) input.value = '';
    var clr = $('asm-wrong-search-clear'); if (clr) clr.classList.add('hidden');
    clearTimeout(S.wrongSearchTimer);
    loadWrong();
  }

  function onWrongListClick(e) {
    var btn = e.target.closest ? e.target.closest('[data-wrong-action]') : null;
    if (!btn) return;
    var action = btn.getAttribute('data-wrong-action');
    var card = btn.closest('.asm-wrong-card');
    var id = card ? card.getAttribute('data-wrong-id') : '';
    var item = id ? findWrong(id) : null;
    if (action === 'toggle-detail') {
      var detail = card.querySelector('.asm-wrong-detail'); if (!detail) return;
      var open = detail.classList.toggle('hidden');
      btn.textContent = detail.classList.contains('hidden') ? '查看解析' : '收起解析';
      btn.setAttribute('aria-expanded', detail.classList.contains('hidden') ? 'false' : 'true');
      return;
    }
    if (!item) return;
    if (action === 'variant' || action === 'source' || action === 'to-note') {
      if (window.CLAssessmentPlus && window.CLAssessmentPlus.handleWrongAction) {
        window.CLAssessmentPlus.handleWrongAction(action, item, card);
      } else {
        CLUI.toast('扩展模块正在初始化，请稍后重试', 'error');
      }
      return;
    }
    if (action === 'star') {
      var stars = Number(btn.getAttribute('data-stars'));
      if (!(stars >= 0 && stars <= 5) || item.stars === stars) return;
      patchWrong(item, { stars: stars }, '已设为 ' + stars + ' 星 · ' + STAR_LABELS[stars]);
    } else if (action === 'toggle-status') {
      var next = item.status === 'mastered' ? 'review' : 'mastered';
      patchWrong(item, { status: next }, next === 'mastered' ? '已标记为已掌握' : '已重新加入待复习');
    } else if (action === 'delete') {
      if (!window.confirm('确认删除这道错题？删除后不可恢复。')) return;
      btn.disabled = true;
      CLApi.deleteWrongQuestion(item.id).then(function () {
        CLUI.toast('已删除错题', 'ok');
        loadWrong(); loadOverview();
      }).catch(function (ex) {
        btn.disabled = false;
        CLUI.toast('删除失败：' + friendlyError(ex), 'error');
      });
    } else if (action === 'redo') {
      startWrongRedo([item.id]);
    } else if (action === 'resources') {
      openWrongResources(item);
    } else if (action === 'search-same') {
      $('asm-search-input').value = item.stem || '';
      $('asm-search-error').classList.add('hidden');
      switchTab('search');
      scrollToNode($('asm-search-title'));
      doSearch();
    }
  }

  function patchWrong(item, patch, okMsg) {
    var card = document.querySelector('.asm-wrong-card[data-wrong-id="' + item.id + '"]');
    if (card) card.classList.add('is-busy');
    CLApi.updateWrongQuestion(item.id, patch).then(function (updated) {
      if (updated && typeof updated === 'object') {
        Object.keys(updated).forEach(function (k) { item[k] = updated[k]; });
      }
      CLUI.toast(okMsg, 'ok');
      loadWrong();
      loadOverview();
    }).catch(function (e) {
      if (card) card.classList.remove('is-busy');
      CLUI.toast('更新失败：' + friendlyError(e), 'error');
    });
  }

  function startWrongRedo(ids) {
    if (ids && ids.length) {
      startPractice({ mode: 'wrong', count: ids.length, wrongIds: ids });
      return;
    }
    var ws = wrongStats();
    var review = ws.review != null ? Number(ws.review) : 0;
    if (!review) {
      CLUI.toast('暂无待复习错题，先完成一次测评或录入错题吧', 'error');
      return;
    }
    startPractice({ mode: 'wrong', count: Math.min(10, Math.max(1, review)) });
  }

  /* ============================================================
     手动录入错题弹窗
     ============================================================ */
  function populateAwCategories() {
    var sel = $('aw-category'); if (!sel) return;
    var cur = sel.value;
    sel.innerHTML = Object.keys(CATS).map(function (c) { return '<option value="' + esc(c) + '">' + esc(c) + '</option>'; }).join('');
    sel.value = CATS[cur] ? cur : Object.keys(CATS)[0];
    populateAwSubcategories(true);
  }

  function populateAwSubcategories(reset) {
    var cat = $('aw-category').value;
    var sel = $('aw-subcategory'); if (!sel) return;
    var cur = reset ? '' : sel.value;
    var subs = CATS[cat] || [];
    sel.innerHTML = subs.map(function (s) { return '<option value="' + esc(s) + '">' + esc(s) + '</option>'; }).join('');
    sel.value = cur && subs.indexOf(cur) >= 0 ? cur : (subs[0] || '');
  }

  function updateAwTypeUI() {
    var type = $('aw-type').value;
    var optWrap = $('aw-options-wrap'), idxWrap = $('aw-answer-index-wrap'), txtWrap = $('aw-answer-text-wrap'), idx = $('aw-answer-index');
    if (type === 'single') {
      optWrap.classList.remove('hidden'); idxWrap.classList.remove('hidden'); txtWrap.classList.add('hidden');
      idx.innerHTML = '<option value="0">A</option><option value="1">B</option><option value="2">C</option><option value="3">D</option>';
      idx.value = '0';
    } else if (type === 'judge') {
      optWrap.classList.add('hidden'); idxWrap.classList.remove('hidden'); txtWrap.classList.add('hidden');
      idx.innerHTML = '<option value="0">正确</option><option value="1">错误</option>';
      idx.value = '0';
    } else {
      optWrap.classList.add('hidden'); idxWrap.classList.add('hidden'); txtWrap.classList.remove('hidden');
    }
  }

  function openAddWrongModal() {
    var form = $('asm-add-wrong-form'); if (form) form.reset();
    var err = $('aw-error'); if (err) { err.textContent = ''; err.classList.add('hidden'); }
    populateAwCategories();
    updateAwTypeUI();
    $('asm-add-wrong-backdrop').classList.remove('hidden');
    syncOverlayClass();
    var stem = $('aw-stem'); if (stem) stem.focus();
  }

  function closeAddWrongModal() {
    $('asm-add-wrong-backdrop').classList.add('hidden');
    syncOverlayClass();
  }

  function bindAddWrongModal() {
    $('aw-type').addEventListener('change', updateAwTypeUI);
    $('aw-category').addEventListener('change', function () { populateAwSubcategories(true); });
    $('asm-add-wrong-close').addEventListener('click', closeAddWrongModal);
    $('aw-cancel').addEventListener('click', closeAddWrongModal);
    $('asm-add-wrong-backdrop').addEventListener('click', function (e) {
      if (e.target === $('asm-add-wrong-backdrop')) closeAddWrongModal();
    });
    $('asm-add-wrong-form').addEventListener('submit', submitAddWrong);
    populateAwCategories();
    updateAwTypeUI();
  }

  function submitAddWrong(e) {
    e.preventDefault();
    var err = $('aw-error');
    function fail(msg) { err.textContent = msg; err.classList.remove('hidden'); }
    err.classList.add('hidden');
    var type = $('aw-type').value;
    var stem = $('aw-stem').value.trim();
    if (!stem) { fail('请填写题干'); return; }
    var body = {
      type: type, stem: stem,
      category: $('aw-category').value, subcategory: $('aw-subcategory').value,
      difficulty: $('aw-difficulty').value, stars: parseInt($('aw-stars').value, 10) || 0,
      analysis: $('aw-analysis').value.trim()
    };
    var tagStr = $('aw-tags').value.trim();
    if (tagStr) body.tags = tagStr.split(/[,，、\s]+/).filter(Boolean);
    var myText = $('aw-my-answer').value.trim();
    if (type === 'single') {
      var raw = [0, 1, 2, 3].map(function (i) { return $('aw-opt-' + i).value.trim(); });
      var ans = parseInt($('aw-answer-index').value, 10) || 0;
      if (!raw[0] || !raw[1]) { fail('单选题至少填写 A、B 两个选项'); return; }
      for (var i = 0; i <= ans; i++) {
        if (!raw[i]) { fail('请按 A、B、C… 顺序填写选项，且正确选项不能为空'); return; }
      }
      var opts = [];
      for (var j = 0; j < 4; j++) { if (raw[j]) opts.push(raw[j]); else break; }
      body.options = opts;
      body.answerIndex = ans;
      if (myText) {
        var m = myText.match(/^\s*([A-Da-d])(?:[\.．、\s]|$)/);
        if (m) body.myChoice = 'ABCD'.indexOf(m[1].toUpperCase()); else body.myAnswerText = myText;
      }
    } else if (type === 'judge') {
      body.answerIndex = parseInt($('aw-answer-index').value, 10) === 1 ? 1 : 0;
      if (myText) {
        if (myText === '正确' || myText === '对' || myText.charAt(0) === '√' || myText.charAt(0) === '✓') body.myChoice = 0;
        else if (myText === '错误' || myText === '错' || myText.charAt(0) === '×' || myText.charAt(0) === '✗') body.myChoice = 1;
        else body.myAnswerText = myText;
      }
    } else {
      var answerText = $('aw-answer-text').value.trim();
      if (!answerText) { fail('请填写参考答案'); return; }
      body.answerText = answerText;
      if (myText) body.myAnswerText = myText;
    }
    var btn = $('aw-submit');
    btn.disabled = true; btn.textContent = '保存中…';
    CLApi.createWrongQuestion(body).then(function (saved) {
      closeAddWrongModal();
      CLUI.toast('已保存到错题本' + (saved && saved.stars ? '，设为 ' + saved.stars + ' 星' : ''), 'ok');
      if (S.activeTab !== 'wrong') switchTab('wrong', { scroll: true }); else loadWrong();
      loadOverview();
    }).catch(function (ex) {
      fail(friendlyError(ex));
    }).then(function () {
      btn.disabled = false; btn.textContent = '保存到错题本';
    });
  }

  /* ============================================================
     资源库联动弹窗
     ============================================================ */
  function renderResourceItems(items) {
    var box = $('asm-res-list'); if (!box) return;
    clear(box);
    if (!items || !items.length) {
      box.innerHTML = '<div class="asm-res-empty"><span aria-hidden="true">📚</span><p>公共资源库暂无直接匹配的资料，可点击下方按钮去资源库按关键词检索更多。</p></div>';
      return;
    }
    box.innerHTML = items.map(function (it) {
      var kind = RES_KIND_LABEL[it.kind] || { icon: '🔗', label: '资源' };
      var fallbackQ = it.subcategory || it.category || it.title || '';
      var href = it.url || ('resources.html?q=' + encodeURIComponent(fallbackQ) + '&domain=cs');
      var external = it.url && /^https?:\/\//i.test(it.url);
      return '<article class="asm-res-item">' +
        '<div class="asm-res-item-top"><span class="asm-res-kind">' + kind.icon + ' ' + esc(kind.label) + '</span>' +
        '<span class="asm-res-domain">' + esc(it.category || it.domain || '') + (it.subcategory ? ' · ' + esc(it.subcategory) : '') + '</span>' +
        (it.difficulty ? '<span class="asm-diff-badge diff-' + diffKey(it.difficulty) + '">' + esc(it.difficulty) + '</span>' : '') + '</div>' +
        '<h3 class="asm-res-item-title"><a href="' + esc(href) + '"' + (external ? ' target="_blank" rel="noopener noreferrer"' : '') + '>' + esc(it.title || '未命名资源') + '</a></h3>' +
        (it.reason ? '<p class="asm-res-reason">💡 ' + esc(it.reason) + '</p>' : '') +
        (it.summary ? '<p class="asm-res-summary">' + esc(it.summary) + '</p>' : '') +
        '<div class="asm-res-item-foot"><span>' + esc(it.source || '公共资源库') + '</span>' +
        '<a href="' + esc(href) + '"' + (external ? ' target="_blank" rel="noopener noreferrer"' : '') + '>打开资料 →</a></div></article>';
    }).join('');
  }

  function openResourceModal(title, sub, items, linkQuery) {
    $('asm-res-title').textContent = title || '相关资源';
    $('asm-res-sub').textContent = sub || '';
    var link = $('asm-res-link');
    var q = encodeURIComponent(linkQuery || '');
    link.href = 'resources.html' + (q ? ('?q=' + q + '&domain=cs') : '?domain=cs');
    renderResourceItems(items || []);
    $('asm-res-backdrop').classList.remove('hidden');
    syncOverlayClass();
    var closeBtn = $('asm-res-close-btn'); if (closeBtn) closeBtn.focus();
  }

  function closeResourceModal() {
    S.resSeq++;
    $('asm-res-backdrop').classList.add('hidden');
    syncOverlayClass();
  }

  function bindResourceModal() {
    $('asm-res-close').addEventListener('click', closeResourceModal);
    $('asm-res-close-btn').addEventListener('click', closeResourceModal);
    $('asm-res-backdrop').addEventListener('click', function (e) {
      if (e.target === $('asm-res-backdrop')) closeResourceModal();
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      if (!$('asm-add-wrong-backdrop').classList.contains('hidden')) { closeAddWrongModal(); e.preventDefault(); }
      else if (!$('asm-res-backdrop').classList.contains('hidden')) { closeResourceModal(); e.preventDefault(); }
    });
  }

  function openWrongResources(item) {
    if (!item) return;
    var keyword = item.subcategory || item.category || '错题';
    openResourceModal('相关资源 · ' + keyword, '正在为「' + keyword + '」匹配公共资源…', [], keyword);
    var seq = ++S.resSeq;
    CLApi.getWrongResources(item.id, 3).then(function (res) {
      if (seq !== S.resSeq) return;
      var kws = (res.keywords && res.keywords.length) ? res.keywords.join('、') : keyword;
      $('asm-res-sub').textContent = '命中关键词：' + kws + ' · 来自公共资源库（按错题知识点/标签匹配，仅作延伸阅读推荐）';
      var q = res.keywords && res.keywords.length ? res.keywords[0] : keyword;
      $('asm-res-link').href = 'resources.html?q=' + encodeURIComponent(q) + '&domain=cs';
      renderResourceItems(res.items || []);
    }).catch(function (e) {
      if (seq !== S.resSeq) return;
      $('asm-res-sub').textContent = '资源匹配失败：' + friendlyError(e) + '；仍可点击下方按钮去资源库搜索。';
      renderResourceItems([]);
    });
  }

  function openQuestionResources(questionId, stem) {
    if (!questionId) return;
    openResourceModal('相关资源 · 题目知识点', '正在匹配公共资源…', [], '');
    var seq = ++S.resSeq;
    CLApi.getQuestionResources(questionId, 3).then(function (res) {
      if (seq !== S.resSeq) return;
      var kws = (res.keywords && res.keywords.length) ? res.keywords.join('、') : '题目知识点';
      $('asm-res-sub').textContent = '命中关键词：' + kws + ' · 来自公共资源库（仅作延伸阅读推荐）';
      var q = res.keywords && res.keywords.length ? res.keywords[0] : '';
      $('asm-res-link').href = 'resources.html' + (q ? ('?q=' + encodeURIComponent(q) + '&domain=cs') : '?domain=cs');
      renderResourceItems(res.items || []);
    }).catch(function (e) {
      if (seq !== S.resSeq) return;
      $('asm-res-sub').textContent = '资源匹配失败：' + friendlyError(e) + '；仍可点击下方按钮去资源库搜索。';
      renderResourceItems([]);
    });
  }

  /* ============================================================
     AI 搜题
     ============================================================ */
  function showSearchError(msg) {
    var e = $('asm-search-error'); if (!e) return;
    e.textContent = msg || ''; e.classList.toggle('hidden', !msg);
  }

  function setSearchBusy(busy) {
    S.search.busy = busy;
    var btn = $('asm-search-btn');
    if (btn) { btn.disabled = busy; btn.textContent = busy ? '搜索中…' : '🔎 AI 搜题'; }
  }

  function resetSearch() {
    $('asm-search-input').value = '';
    showSearchError('');
    var info = $('asm-ocr-info'); if (info) { info.textContent = ''; info.classList.add('hidden'); info.className = 'asm-ocr-status hidden'; }
    var box = $('asm-search-result'); clear(box);
    S.search.last = null;
    $('asm-search-input').focus();
  }

  function bindSearchModule() {
    $('asm-search-btn').addEventListener('click', function () { doSearch(); });
    $('asm-search-clear').addEventListener('click', resetSearch);
    $('asm-search-input').addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); doSearch(); }
    });
    $('asm-search-examples').addEventListener('click', function (e) {
      var chip = e.target.closest ? e.target.closest('[data-query]') : null;
      if (!chip) return;
      $('asm-search-input').value = chip.getAttribute('data-query') || '';
      showSearchError('');
      doSearch();
    });
    $('asm-ocr-btn').addEventListener('click', function () {
      if (S.ocrBusy) return;
      $('asm-ocr-file').click();
    });
    $('asm-ocr-file').addEventListener('change', function () {
      var f = $('asm-ocr-file').files && $('asm-ocr-file').files[0];
      if (f) handleOcrFile(f);
    });
  }

  function handleOcrFile(file) {
    if (!file || S.ocrBusy) return;
    var name = String(file.name || '').toLowerCase();
    var okExt = /\.(png|jpe?g|webp)$/.test(name) || /^image\/(png|jpe?g|webp)$/i.test(file.type || '');
    if (!okExt) { showSearchError('仅支持 PNG / JPG / WEBP 题目截图。'); return; }
    if (file.size > 10 * 1024 * 1024) { showSearchError('题目截图不能超过 10MB。'); return; }
    S.ocrBusy = true;
    var btn = $('asm-ocr-btn');
    btn.disabled = true; btn.textContent = '识别中…';
    var info = $('asm-ocr-info');
    info.classList.remove('hidden'); info.className = 'asm-ocr-status'; info.textContent = '正在识别题目截图文字…';
    showSearchError('');
    CLApi.assessmentOcr(file).then(function (res) {
      if (res && res.available && res.text) {
        $('asm-search-input').value = res.text;
        info.className = 'asm-ocr-status ok';
        info.textContent = '已识别图片文字（' + providerLabel(res.provider) + '），请核对后点击「AI 搜题」';
        CLUI.toast('图片文字已填入题目框，请核对后搜索', 'ok');
      } else {
        info.className = 'asm-ocr-status warn';
        info.textContent = (res && res.message) || '当前模式暂不支持图片识别，请手动输入题干后使用 AI 搜题。';
      }
    }).catch(function (e) {
      info.className = 'asm-ocr-status warn';
      info.textContent = '图片识别失败：' + friendlyError(e) + '；请手动输入题干。';
      showSearchError('图片识别失败：' + friendlyError(e));
    }).then(function () {
      S.ocrBusy = false;
      btn.disabled = false; btn.textContent = '📷 上传题目截图';
      $('asm-ocr-file').value = '';
    });
  }

  function doSearch(questionId) {
    if (S.search.busy) return;
    var input = $('asm-search-input');
    var query = input.value.trim();
    if (!questionId && !query) {
      showSearchError('请先输入要搜索的题目内容，或点击上方示例；也可上传题目截图。');
      input.focus();
      return;
    }
    showSearchError('');
    setSearchBusy(true);
    var box = $('asm-search-result');
    box.classList.remove('hidden');
    box.innerHTML = '<div class="card asm-search-loading"><span class="asm-spinner" aria-hidden="true"></span><div><strong>' +
      (questionId ? '正在读取该题的标准答案与 AI 讲解…' : '正在检索题库并生成 AI 讲解…') +
      '</strong><p>已校验题库优先；题库外不猜测、不编造。</p></div></div>';
    var payload = questionId ? { query: query || undefined, questionId: questionId } : { query: query };
    CLApi.assessmentSearch(payload).then(function (res) {
      S.search.last = res;
      renderSearchResult(res);
    }).catch(function (e) {
      showSearchError(friendlyError(e));
      box.innerHTML = '<div class="card asm-state"><div class="asm-state-icon" aria-hidden="true">⚠️</div><h3>搜题失败</h3><p>' + esc(friendlyError(e)) + '</p>' +
        '<div class="asm-state-actions"><button type="button" class="btn btn-primary" id="asm-search-retry">重试</button></div></div>';
      var retry = $('asm-search-retry');
      if (retry) retry.addEventListener('click', function () { doSearch(questionId); });
    }).then(function () { setSearchBusy(false); });
  }

  function renderRelatedResources(items, keywords) {
    var h = '<div class="asm-sr-related"><div class="asm-sr-block-label">相关公共资源<span class="asm-sr-related-sub">按知识点自动匹配，仅作延伸阅读</span></div>';
    if (!items || !items.length) {
      h += '<div class="asm-related-empty">公共资源库暂无直接匹配资料，可点击下方关键词或按钮去资源库搜索更多。</div>';
    } else {
      h += '<div class="asm-related-list">' + items.map(function (it) {
        var kind = RES_KIND_LABEL[it.kind] || { icon: '🔗', label: '资源' };
        var fallbackQ = it.subcategory || it.category || it.title || '';
        var href = it.url || ('resources.html?q=' + encodeURIComponent(fallbackQ) + '&domain=cs');
        var external = it.url && /^https?:\/\//i.test(it.url);
        return '<article class="asm-related-item"><div class="asm-related-top"><span class="asm-res-kind">' + kind.icon + ' ' + esc(kind.label) + '</span>' +
          '<span class="asm-related-domain">' + esc(it.category || '') + (it.subcategory ? ' · ' + esc(it.subcategory) : '') + '</span></div>' +
          '<a class="asm-related-title" href="' + esc(href) + '"' + (external ? ' target="_blank" rel="noopener noreferrer"' : '') + '>' + esc(it.title || '未命名资源') + '</a>' +
          (it.reason ? '<p class="asm-related-reason">💡 ' + esc(it.reason) + '</p>' : '') +
          (it.summary ? '<p class="asm-related-summary">' + esc(it.summary) + '</p>' : '') + '</article>';
      }).join('') + '</div>';
    }
    if (keywords && keywords.length) {
      h += '<div class="asm-related-kws"><span>相关关键词：</span>' + keywords.slice(0, 6).map(function (k) {
        return '<button type="button" class="asm-kw-chip asm-related-kw" data-kw="' + esc(k) + '" title="点击用该关键词重新搜题">' + esc(k) + '</button>';
      }).join('') + '</div>';
    }
    h += '</div>';
    return h;
  }

  function renderSearchQuestion(res, q, status) {
    var h = '<div class="asm-sr-question">';
    h += '<div class="asm-sr-meta"><span class="asm-type-badge">' + esc(q.typeLabel || TYPE_LABEL[q.type] || '题目') + '</span>' +
      '<span class="asm-q-tags">' + esc(q.category || '') + (q.subcategory ? ' · ' + esc(q.subcategory) : '') + '</span>' +
      '<span class="asm-diff-badge diff-' + diffKey(q.difficulty) + '">' + esc(q.difficulty || '入门') + '</span>' +
      (q.verified ? '<span class="asm-verify-badge">已校验</span>' : '<span class="asm-pending-badge">待校验</span>') + '</div>';
    h += '<h3 class="asm-sr-stem">' + esc(q.stem || '') + '</h3>';
    if ((q.options || []).length) {
      h += '<ul class="asm-sr-options">' + q.options.map(function (opt, oi) {
        var correct = status !== 'unverified' && typeof q.answerIndex === 'number' && q.answerIndex === oi;
        var key = q.type === 'judge' ? (oi === 0 ? '✓' : '✗') : (oi < 4 ? 'ABCD'[oi] : String(oi + 1));
        return '<li class="' + (correct ? 'correct' : '') + '"><span class="asm-option-key">' + key + '</span><span>' + esc(opt) + '</span>' + (correct ? '<em>✓ 答案</em>' : '') + '</li>';
      }).join('') + '</ul>';
    }
    if (status === 'verified') {
      h += '<div class="asm-answer-box verified"><div class="asm-answer-label">✅ 题库标准答案（唯一口径，AI 不修改）</div>' +
        '<div class="asm-answer-value">' + esc(res.standardAnswer || res.answerLabel || '—') + '</div></div>';
    } else if (status === 'reference') {
      h += '<div class="asm-answer-box reference"><div class="asm-answer-label">📘 题库参考答案（开放题，请对照要点作答）</div>' +
        '<div class="asm-answer-value pre">' + esc(res.referenceAnswer || res.answerLabel || q.answerText || '—') + '</div></div>';
    } else {
      h += '<div class="asm-answer-box unverified"><div class="asm-answer-label">⚠️ 待校验：原文档未提供标准答案</div>' +
        '<div class="asm-answer-value">不猜测、不伪造标准答案；下方仅提供 AI 参考解析，建议核对教材或咨询老师。</div></div>';
    }
    if (res.analysis) {
      h += '<div class="asm-sr-block"><div class="asm-sr-block-label">原解析</div><p class="asm-sr-analysis">' + esc(res.analysis) + '</p></div>';
    }
    if (res.explanation) {
      var prov = providerLabel(res.explanationProvider);
      h += '<div class="asm-ai-block' + (status === 'unverified' ? ' warn' : '') + '">' +
        '<div class="asm-ai-head"><div class="asm-ai-title"><span class="asm-ai-icon" aria-hidden="true">✨</span><strong>' + esc(res.explanationLabel || 'AI 讲解') + '</strong></div>' +
        '<span class="asm-ai-provider" title="讲解生成方式">' + esc(prov) + '</span></div>' +
        '<p class="asm-ai-text">' + esc(res.explanation) + '</p>';
      if (res.keyPoints && res.keyPoints.length) {
        h += '<ul class="asm-key-points">' + res.keyPoints.map(function (kp) { return '<li>' + esc(kp) + '</li>'; }).join('') + '</ul>';
      }
      h += '</div>';
    }
    h += '<div class="asm-sr-source">来源：' + esc(q.source || '题库') + (q.sourceNo != null ? ' · 第 ' + esc(q.sourceNo) + ' 题' : '') + ' · 题库编号 ' + esc(q.id || '—') + '</div>';
    h += renderRelatedResources(res.relatedResources, res.relatedKeywords);
    var resKw = q.subcategory || q.category || (q.tags && q.tags[0]) || '';
    h += '<div class="asm-sr-actions"><button type="button" class="btn btn-primary" id="asm-search-add-wrong" data-qid="' + esc(q.id || '') + '"' + (q.id ? '' : ' disabled') + '>＋ 加入错题本</button>' +
      (resKw ? '<a class="btn btn-ghost" href="resources.html?q=' + encodeURIComponent(resKw) + '&domain=cs">去资源库查「' + esc(resKw) + '」</a>' : '') +
      '</div></div>';
    return h;
  }

  function renderCandidates(res) {
    var h = '<div class="asm-cand-list"><p class="asm-cand-hint">找到多道相似题，为避免答错，请点选与你题目一致的那一道，再展示其标准答案与 AI 讲解：</p>';
    h += (res.candidates || []).map(function (c) {
      return '<button type="button" class="asm-candidate" data-candidate-id="' + esc(c.id) + '">' +
        '<span class="asm-candidate-ico" aria-hidden="true">📄</span><span class="asm-candidate-body">' +
        '<strong>' + esc(c.stem || '') + '</strong>' +
        '<span class="asm-candidate-meta">' + esc(c.typeLabel || TYPE_LABEL[c.type] || '题目') + ' · ' + esc(c.category || '') +
        (c.subcategory ? ' · ' + esc(c.subcategory) : '') + ' · 匹配度 ' + Math.round((c.confidence || 0) * 100) + '% · ' +
        esc(c.source || '题库') + (c.sourceNo != null ? ' 第 ' + esc(c.sourceNo) + ' 题' : '') +
        (c.verified ? ' · 已校验' : ' · 待校验') + '</span></span>' +
        '<span class="asm-candidate-go">查看答案 →</span></button>';
    }).join('');
    h += '</div>';
    h += renderRelatedResources(res.relatedResources, res.relatedKeywords);
    h += '<div class="asm-sr-actions"><button type="button" class="btn btn-ghost" id="asm-search-refocus">换个说法重新搜索</button></div>';
    return h;
  }

  function renderNotFound(res) {
    var h = '<div class="asm-notfound"><div class="asm-notfound-icon" aria-hidden="true">🔍</div>' +
      '<h3>题库暂未收录，无法确认标准答案</h3>' +
      '<p>' + esc(res.message || '为避免误导，不猜测答案；请核对题干或查看相关资源。') + '</p>' +
      '<ul class="asm-notfound-tips"><li>尽量粘贴完整题干原文，去掉「第 1 题」等前缀</li><li>确认没有漏掉关键条件或选项</li><li>也可以去资源库按知识点查资料，或把这道题手动录入错题本</li></ul></div>';
    h += renderRelatedResources(res.relatedResources, res.relatedKeywords);
    h += '<div class="asm-sr-actions"><button type="button" class="btn btn-primary" id="asm-search-refocus">重新输入题目</button>' +
      '<a class="btn btn-ghost" href="resources.html?domain=cs">去资源库看看</a></div>';
    return h;
  }

  function renderSearchResult(res) {
    var box = $('asm-search-result'); if (!box) return;
    var status = res && res.status ? res.status : 'not_found';
    var meta = SEARCH_STATUS[status] || { icon: '❔', label: '未收录', cls: 'muted' };
    var h = '<div class="card asm-search-result-card status-' + esc(status) + '">' +
      '<div class="asm-sr-head"><div class="asm-sr-status"><span class="asm-sr-badge ' + meta.cls + '">' + meta.icon + ' ' + esc(meta.label) + '</span>' +
      (res.matched && res.confidence != null ? '<span class="asm-sr-conf">匹配度 ' + Math.round(res.confidence * 100) + '%</span>' : '') +
      '</div><p class="asm-sr-message">' + esc(res.message || '') + '</p></div>';
    if (status === 'verified' || status === 'reference' || status === 'unverified') {
      h += renderSearchQuestion(res, res.question || {}, status);
    } else if (status === 'ambiguous' && res.candidates && res.candidates.length) {
      h += renderCandidates(res);
    } else {
      h += renderNotFound(res);
    }
    h += '</div>';
    box.classList.remove('hidden');
    box.innerHTML = h;

    var addBtn = $('asm-search-add-wrong');
    if (addBtn) addBtn.addEventListener('click', function () { addSearchQuestionToWrong(addBtn); });
    var refocus = $('asm-search-refocus');
    if (refocus) refocus.addEventListener('click', function () {
      var input = $('asm-search-input');
      input.focus(); scrollToNode($('asm-search-title'));
    });
    Array.prototype.forEach.call(box.querySelectorAll('.asm-candidate'), function (btn) {
      btn.addEventListener('click', function () { doSearch(btn.getAttribute('data-candidate-id')); });
    });
    Array.prototype.forEach.call(box.querySelectorAll('.asm-related-kw'), function (btn) {
      btn.addEventListener('click', function () {
        $('asm-search-input').value = btn.getAttribute('data-kw') || '';
        showSearchError('');
        doSearch();
      });
    });
  }

  function addSearchQuestionToWrong(btn) {
    var res = S.search.last;
    if (!res || !res.question || !res.question.id) { CLUI.toast('当前题目缺少题库编号，无法加入错题本', 'error'); return; }
    var qid = res.question.id;
    btn.disabled = true; btn.textContent = '加入中…';
    CLApi.createWrongQuestion({ questionId: qid, stars: 0 }).then(function () {
      btn.disabled = true; btn.textContent = '✓ 已加入错题本';
      CLUI.toast('已加入错题本，可在错题本中设置 0~5 星重要度', 'ok');
      loadWrong(); loadOverview();
    }).catch(function (e) {
      btn.disabled = false; btn.textContent = '＋ 加入错题本';
      CLUI.toast('加入错题本失败：' + friendlyError(e), 'error');
    });
  }

  /* ============================================================
     启动
     ============================================================ */
  function init() {
    CLUI.initBanner();
    CLTopbar.init('assessment');
    bindTabs();
    bindHero();
    bindPracticeForm();
    bindWrongToolbar();
    bindAddWrongModal();
    bindSearchModule();
    bindResourceModal();
    var hash = (location.hash || '').replace('#', '');
    var qpTab = new URLSearchParams(location.search).get('tab') || '';
    var tabs = ['center', 'wrong', 'search', 'paper'];
    var targetTab = tabs.indexOf(hash) >= 0 ? hash : (tabs.indexOf(qpTab) >= 0 ? qpTab : '');
    if (targetTab) switchTab(targetTab, { updateHash: false, scroll: targetTab !== 'center' });
    loadOverview();
    loadWrong();
    window.addEventListener('cl-mode', function () { loadOverview(); loadWrong(); });
    window.addEventListener('cl:overlay', syncOverlayClass);
    window.addEventListener('hashchange', function () {
      var h = (location.hash || '').replace('#', '');
      var tabsList = ['center', 'wrong', 'search', 'paper'];
      if (tabsList.indexOf(h) >= 0 && h !== S.activeTab) switchTab(h, { updateHash: false });
      else if (!h && tabsList.indexOf(S.activeTab) > 0) switchTab('center', { updateHash: false });
    });

    // 桥接给 assessment-plus.js（组卷、变式练习、到期复习），复用本文件已验证的答题/判分界面
    window.CLAssessmentBridge = {
      launchQuiz: function (quiz) {
        if (!quiz || !(quiz.questions || []).length) { CLUI.toast('没有可作答的题目', 'error'); return; }
        S.quiz = quiz;
        S.quizMode = quiz.mode || 'bank';
        S.answers = {};
        S.result = null;
        switchTab('center');
        $('asm-result-panel').classList.add('hidden'); clear($('asm-result-panel'));
        renderQuiz();
        scrollToNode($('asm-quiz-panel'));
        CLUI.toast('已载入 ' + (quiz.questions || []).length + ' 道题' + (quiz.paperTitle ? '：《' + quiz.paperTitle + '》' : ''), 'ok');
      },
      startPracticeDirect: function (req) {
        return CLApi.createAssessmentPractice(req).then(function (quiz) {
          window.CLAssessmentBridge.launchQuiz(quiz);
        }).catch(function (e) {
          CLUI.toast(friendlyError(e), 'error');
        });
      },
      switchTab: switchTab,
      getWrongItems: function () { return S.wrong.items.slice(); }
    };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();