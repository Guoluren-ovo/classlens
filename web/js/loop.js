/* 课镜 ClassLens · 课时页学习闭环（解释 / 资源 / 出题 / 计划）· 设计 §3
   与 lesson.js 解耦：通过 DOM 装饰 + CLApi 契约调用实现，不改动既有句列表/纠错/回跳核心。 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var lessonId = CLUI.qs('lessonId');
  if (!lessonId) return;
  var LOW = CLApi.LOW_CONFIDENCE;
  var R = null;
  var lastExp = null;

  CLTopbar.init('center');

  function sidOf(row) { return row.getAttribute('data-sid'); }
  function sentenceById(sid) {
    return (R && R.sentences || []).filter(function (s) { return s.id === sid; })[0] || null;
  }
  function doubtByMark(mid) {
    return (R && R.doubts || []).filter(function (d) { return d.markId === mid; })[0] || null;
  }
  function hasOpenDoubt(sid) {
    return (R && R.doubts || []).some(function (d) { return d.sentenceId === sid && !d.resolved; });
  }

  /* ---------- 句行 / 疑点行 三按钮 ---------- */
  function loopButtons(attrs) {
    var wrap = CLUI.el('div', { class: attrs.doubt ? 'doubt-loop-actions' : 'sent-loop-actions' });
    [['explain', 'AI 解释'], ['resources', '找资源'], ['quiz', '出题']].forEach(function (pair) {
      var b = CLUI.el('button', {
        class: 'btn btn-sm', 'data-loop': pair[0], text: pair[1],
        'data-sid': attrs.sid || null, 'data-mark-id': attrs.markId || null
      });
      b.addEventListener('click', function (e) {
        e.stopPropagation();
        if (pair[0] === 'explain') doExplain(attrs);
        else if (pair[0] === 'resources') doResources(attrs);
        else doQuiz(attrs);
      });
      wrap.appendChild(b);
    });
    return wrap;
  }

  function decorateSentences() {
    var rows = document.querySelectorAll('#sentences-list .sent');
    rows.forEach(function (row) {
      if (row.querySelector('.sent-loop-actions')) return;
      if (row.querySelector('.sent-edit')) return; // 编辑态不装饰
      var sid = sidOf(row);
      var s = sentenceById(sid);
      var low = s ? s.confidence < LOW : row.classList.contains('low-conf');
      if (!low && !hasOpenDoubt(sid)) return;
      row.appendChild(loopButtons({ sid: sid }));
    });
  }
  function decorateDoubts() {
    var items = document.querySelectorAll('#doubts-list .doubt-item');
    items.forEach(function (item) {
      if (item.querySelector('.doubt-loop-actions')) return;
      if (item.classList.contains('resolved')) return;
      var mid = item.getAttribute('data-mark-id');
      item.appendChild(loopButtons({ doubt: true, markId: mid, sid: (doubtByMark(mid) || {}).sentenceId }));
    });
  }
  function decorate() { decorateSentences(); decorateDoubts(); }

  /* ---------- 解释面板 ---------- */
  function renderExplain(exp) {
    lastExp = exp;
    var slot = $('explain-panel-slot');
    slot.innerHTML = '';
    var isMock = exp.provider === 'mock';
    slot.appendChild(CLUI.el('div', { class: 'explain-panel', 'data-explain-id': exp.id }, [
      CLUI.el('div', { class: 'spread' }, [
        CLUI.el('strong', { text: 'AI 解释' }),
        CLUI.el('span', { class: 'provider-badge ' + (isMock ? 'mock' : 'real'), text: isMock ? '演示口径' : '真实AI' })
      ]),
      CLUI.el('div', { class: 'explain-text', text: exp.text }),
      CLUI.el('div', { class: 'keyword-chips' }, (exp.keywords || []).map(function (k) {
        return CLUI.el('span', { class: 'keyword-chip', text: k });
      }))
    ]));
  }
  function keywordsFor(attrs) {
    var cached = CLApi.cachedExplanations(lessonId);
    var hit = cached.filter(function (e) {
      return (attrs.sid && e.sentenceId === attrs.sid) || (attrs.markId && e.doubtMarkId === attrs.markId);
    }).pop();
    if (hit) return Promise.resolve(hit.keywords || []);
    return CLApi.explain(lessonId, attrs.markId ? { doubtMarkId: attrs.markId } : { sentenceId: attrs.sid })
      .then(function (e) { renderExplain(e); return e.keywords || []; });
  }
  function doExplain(attrs) {
    var req = attrs.markId ? { doubtMarkId: attrs.markId } : { sentenceId: attrs.sid };
    CLApi.explain(lessonId, req).then(function (exp) {
      renderExplain(exp);
      return loadResources(exp.keywords || []);
    }).then(function () { renderPlan(); })
      .catch(function (e) { CLUI.toast('解释失败：' + e.message, 'err'); });
  }

/* ---------- 资源卡（AI 无处不在 v1：资源推荐理由，.resource-reason） ---------- */
  var KIND_ICON = { article: '📄', doc: '📘', video: '🎬', tool: '🧰', course: '🎓' };
  function loadResources(keywords) {
    var kws = (keywords || []).filter(Boolean);
    var req = kws.length
      ? CLApi.recommendResources(kws, { limit: 8 })
      : CLApi.getResources({ limit: 8 }).then(function (r) {
        return { items: r.items.map(function (it) {
          return Object.assign({}, it, { reason: '按你的专业与年级匹配，可作为课后延伸阅读或动手练习。' });
        }) };
      });
    return req.catch(function (e) {
      if (e && e.status === 502) { // 推荐理由 AI 失败 → 诚实回退纯列表，不静默假理由
        CLUI.toast('AI 推荐理由生成失败，已回退为纯资源列表', 'warn');
        return CLApi.getResources({ keywords: kws.join(',') || undefined, limit: 8 });
      }
      throw e;
    }).then(function (r) {
      var box = $('loop-resources');
      box.innerHTML = '';
      if (!r.items.length) {
        // AI 关键词（如真模型给的自造组合词）可能命中不了池内标签 → 诚实空态 + 一键回退全池
        var emptyKids = [kws.length
          ? ('资源池暂无与「' + kws.join('、') + '」直接匹配的资源。')
          : '暂无匹配资源。'];
        if (kws.length) {
          var allBtn = CLUI.el('button', { class: 'btn btn-sm', 'data-loop': 'all-resources', text: '查看全部资源' });
          allBtn.addEventListener('click', function () { loadResources([]); });
          emptyKids.push(' ', allBtn);
        }
        box.appendChild(CLUI.el('div', { class: 'loop-empty' }, emptyKids));
        return r;
      }
      r.items.forEach(function (res) {
        box.appendChild(CLUI.el('div', { class: 'resource-card', 'data-resource-id': res.id }, [
          CLUI.el('div', { class: 'resource-head' }, [
            CLUI.el('span', { class: 'resource-kind', text: KIND_ICON[res.kind] || '🔗' }),
            CLUI.el('div', { class: 'resource-title' }, [
              CLUI.el('a', { href: res.url, target: '_blank', rel: 'noopener noreferrer', text: res.title })
            ])
          ]),
          CLUI.el('div', { class: 'resource-source', text: '来源：' + res.source }),
          CLUI.el('div', { class: 'resource-tags' }, (res.tags || []).map(function (t) {
            return CLUI.el('span', { class: 'resource-tag', text: t });
          })),
          res.reason ? CLUI.el('div', { class: 'resource-reason', text: '✨ 推荐理由：' + res.reason }) : null
        ]));
      });
      return r;
    });
  }
  function doResources(attrs) {
    keywordsFor(attrs).then(function (kws) { return loadResources(kws); })
      .catch(function (e) { CLUI.toast('资源加载失败：' + e.message, 'err'); });
  }

  /* ---------- 出题模态 ---------- */
  function openQuizModal(quiz) {
    var slot = $('quiz-modal-slot');
    slot.innerHTML = '';
    var box = CLUI.el('div', { class: 'modal-box', 'data-quiz-id': quiz.quizId });
    box.appendChild(CLUI.el('h3', { text: quiz.kind === 'plan-test' ? '结业测试' : '随堂练习' }));
    box.appendChild(CLUI.el('p', { class: 'muted', text: '共 ' + quiz.questions.length + ' 题 · 单选 · ' + (quiz.provider === 'mock' ? '演示口径判分' : '真实AI判分') }));
    quiz.questions.forEach(function (q, qi) {
      var qbox = CLUI.el('div', { class: 'quiz-question', 'data-question-id': q.id });
      qbox.appendChild(CLUI.el('div', { class: 'quiz-stem', text: (qi + 1) + '. ' + q.stem }));
      q.options.forEach(function (opt, oi) {
        var label = CLUI.el('label', { class: 'quiz-option', 'data-choice': oi }, [
          CLUI.el('input', { type: 'radio', name: 'q_' + q.id, value: oi }),
          CLUI.el('span', { text: String.fromCharCode(65 + oi) + '. ' + opt })
        ]);
        qbox.appendChild(label);
      });
      box.appendChild(qbox);
    });
    var submit = CLUI.el('button', { class: 'btn btn-cta btn-block', id: 'quiz-submit-btn', text: '提交答案' });
    var close = CLUI.el('button', { class: 'btn btn-sm', id: 'quiz-close-btn', text: '关闭', style: 'margin-top:8px' });
    var resultSlot = CLUI.el('div', { id: 'quiz-result-slot' });
    box.appendChild(submit); box.appendChild(resultSlot); box.appendChild(close);
    close.addEventListener('click', function () { slot.innerHTML = ''; });
    submit.addEventListener('click', function () {
      var missing = quiz.questions.filter(function (q) {
        return !box.querySelector('input[name="q_' + q.id + '"]:checked');
      });
      if (missing.length) {
        CLUI.toast('还有 ' + missing.length + ' 题未作答，请全部选择后提交', 'err');
        return;
      }
      var answers = quiz.questions.map(function (q) {
        var sel = box.querySelector('input[name="q_' + q.id + '"]:checked');
        return { questionId: q.id, choice: Number(sel.value) };
      });
      submit.disabled = true;
      CLApi.submitAnswers(quiz.quizId, answers).then(function (result) {
        renderQuizResult(box, quiz, result);
        renderPlan();
      }).catch(function (e) {
        submit.disabled = false;
        CLUI.toast('判分失败：' + e.message, 'err');
      });
    });
    slot.appendChild(CLUI.el('div', { class: 'modal-overlay', id: 'quiz-modal' }, [box]));
  }
  function renderQuizResult(box, quiz, result) {
    box.querySelectorAll('input[type="radio"]').forEach(function (i) { i.disabled = true; });
    result.perQuestion.forEach(function (pq) {
      var qbox = box.querySelector('.quiz-question[data-question-id="' + pq.questionId + '"]');
      if (!qbox) return;
      qbox.querySelectorAll('.quiz-option').forEach(function (opt) {
        var ci = Number(opt.getAttribute('data-choice'));
        if (ci === pq.answerIndex) opt.classList.add('correct');
        else if (opt.querySelector('input').checked) opt.classList.add('wrong');
      });
      qbox.appendChild(CLUI.el('div', {
        class: 'quiz-analysis ' + (pq.correct ? 'ok' : 'bad'),
        text: (pq.correct ? '✓ 答对。' : '✗ 答错，正确选项 ' + String.fromCharCode(65 + pq.answerIndex) + '。') + (pq.analysis || '')
      }));
    });
    var slot = box.querySelector('#quiz-result-slot');
    slot.innerHTML = '';
    slot.appendChild(CLUI.el('div', { class: 'quiz-score', id: 'quiz-score', text: '得分 ' + result.score + ' / ' + result.total }));
    // 提示阶梯（AI 无处不在 v1）：由 ai.js 挂载；不影响上面既有 .quiz-analysis / #quiz-score
    if (window.CLAi && CLAi.decorateQuizResult) CLAi.decorateQuizResult(box, quiz, result);
  }
  function doQuiz(attrs) {
    var sid = attrs.sid || (doubtByMark(attrs.markId) || {}).sentenceId;
    var req = sid ? { sentenceIds: [sid], count: 2 } : { explanationId: (lastExp || {}).id, count: 2 };
    CLApi.createQuiz(lessonId, req).then(openQuizModal)
      .catch(function (e) { CLUI.toast('出题失败：' + e.message, 'err'); });
  }

  /* ---------- 计划卡 ---------- */
  function renderPlan() {
    return CLApi.getPlan(lessonId).then(function (plan) {
      var box = $('plan-card');
      box.innerHTML = '';
      if (!plan) {
        box.appendChild(CLUI.el('p', { class: 'loop-empty', text: '尚未生成学习计划。先解释疑点 / 完成练习，再生成计划。' }));
        box.appendChild(CLUI.el('button', { class: 'btn btn-sm', id: 'plan-create-btn', text: '生成学习计划' }));
        $('plan-create-btn').addEventListener('click', function () {
          CLApi.createPlan(lessonId).then(renderPlan).catch(function (e) { CLUI.toast(e.message, 'err'); });
        });
        return;
      }
      var done = plan.items.filter(function (i) { return i.status === 'done'; }).length;
      var total = plan.items.length;
      var pct = total ? Math.round(done / total * 100) : 0;
      box.appendChild(CLUI.el('div', { class: 'spread' }, [
        CLUI.el('strong', { text: '学习计划' }),
        CLUI.el('span', { class: 'muted', id: 'plan-progress-label', text: done + '/' + total + ' 完成' })
      ]));
      box.appendChild(CLUI.el('div', { class: 'plan-progress' }, [
        CLUI.el('div', { class: 'plan-progress-fill', style: 'width:' + pct + '%' })
      ]));
      var items = CLUI.el('div', { class: 'plan-items' });
      plan.items.forEach(function (it) {
        var cb = CLUI.el('input', { type: 'checkbox', 'data-item-id': it.id });
        cb.checked = it.status === 'done';
        cb.addEventListener('change', function () {
          cb.disabled = true;
          CLApi.patchPlanItem(plan.planId, it.id, cb.checked ? 'done' : 'pending').then(function () {
            renderPlan();
          }).catch(function (e) { cb.disabled = false; CLUI.toast(e.message, 'err'); });
        });
        items.appendChild(CLUI.el('div', { class: 'plan-item' + (it.status === 'done' ? ' done' : ''), 'data-item-id': it.id }, [
          cb,
          CLUI.el('span', { class: 'plan-item-title', text: it.title }),
          CLUI.el('span', { class: 'plan-kind', text: it.kind })
        ]));
      });
      box.appendChild(items);
      var allDone = total > 0 && done === total;
      var testBtn = CLUI.el('button', {
        class: 'btn btn-cta btn-block', id: 'plan-test-btn', text: '结业测试',
        disabled: allDone ? null : 'disabled'
      });
      testBtn.addEventListener('click', function () {
        CLApi.planTest(plan.planId).then(function (quiz) { openQuizModal(quiz); })
          .catch(function (e) {
            if (e.status === 409) CLUI.toast('还有 ' + (e.body && e.body.remaining != null ? e.body.remaining : '?') + ' 个计划项未完成，全部完成后才能结业测试', 'warn', 6000);
            else CLUI.toast('结业测试失败：' + e.message, 'err');
          });
      });
      box.appendChild(testBtn);
      box.appendChild(CLUI.el('button', { class: 'btn btn-sm', id: 'plan-refresh-btn', text: '刷新计划', style: 'margin-top:8px' }));
      $('plan-refresh-btn').addEventListener('click', function () {
        CLApi.createPlan(lessonId).then(renderPlan).catch(function (e) { CLUI.toast(e.message, 'err'); });
      });
    });
  }

  /* ---------- 启动 + 观察重渲染 ---------- */
  CLApi.getLessonResult(lessonId).then(function (r) {
    R = r;
    decorate();
    renderPlan();
    var cached = CLApi.cachedExplanations(lessonId);
    if (cached.length) renderExplain(cached[cached.length - 1]);
    var mo = new MutationObserver(function () { decorate(); });
    mo.observe($('sentences-list'), { childList: true, subtree: true });
    mo.observe($('doubts-list'), { childList: true, subtree: true });
  }).catch(function () { /* 加载失败由 lesson.js 提示 */ });

  // 供 ai.js（AI 速览卡 / 学伴 / 提示阶梯）联动既有闭环：计划刷新、自测弹窗、资源加载
  window.CLLoop = {
    renderPlan: renderPlan,
    loadResources: loadResources,
    openQuizModal: openQuizModal
  };
})();
