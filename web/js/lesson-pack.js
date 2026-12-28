/* ============================================================
 * 课镜 ClassLens · 课时页增强（lesson-pack.js）
 * 负责三块真实闭环（调用 CLApi 在线/离线双通道，无假按钮）：
 *  1) 同源学习包状态条：AI 速览 / 随堂自测 / 逐页笔记 / 知识闪卡 materialHash 一致性 + 一键同步
 *  2) 闪卡工坊：到期复习队列（艾宾浩斯 1/2/4/7/15/30 天）＋翻面自评＋课堂原句回听 / 本页跳转＋生成与删除管理
 *  3) 机械证据审计弹窗：后端独立审计结果展示、下载 Markdown 报告、一键修复（同源同步后复检）
 * ============================================================ */
(function () {
  'use strict';
  var API = window.CLApi, UI = window.CLUI;
  if (!API || !UI) return;

  function $(id) { return document.getElementById(id); }
  function esc(t) { return String(t == null ? '' : t); }
  function node(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function btn(cls, text, fn, title) {
    var b = node('button', cls || 'btn btn-sm', text);
    b.type = 'button';
    if (title) b.title = title;
    if (fn) b.addEventListener('click', function (e) { e.stopPropagation(); fn(e); });
    return b;
  }
  function linkBtn(cls, text, href, title) {
    var a = node('a', cls || 'btn btn-sm', text);
    a.href = href;
    if (title) a.title = title;
    return a;
  }
  function getLessonId() {
    return new URLSearchParams(location.search).get('lessonId') ||
      new URLSearchParams(location.search).get('id') || '';
  }
  function fmtMs(ms) { return UI.fmtMs ? UI.fmtMs(Number(ms || 0)) : Math.round(Number(ms || 0) / 1000) + 's'; }
  function isOnline() { return API.state && API.state.mode === 'online'; }

  function focusCol(view, anchorId) {
    var grid = $('lesson-grid');
    if (grid) {
      var btnTab = document.querySelector('.col-tabs [data-col="' + view + '"]');
      if (btnTab && grid.dataset.view !== view) btnTab.click();
    }
    setTimeout(function () {
      var t = anchorId ? $(anchorId) : null;
      if (t) t.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 80);
  }

  /* ================= 1. 同源学习包 ================= */
  var packState = { data: null, busy: false };

  function stepCard(name, st, metaText, actionLabel, actionFn) {
    var box = node('div', 'cl-flow-step');
    var top = node('div', 'fs-top');
    top.appendChild(node('span', 'fs-name', name));
    var pillCls = !st || !st.present ? 'warn' : (st.upToDate ? 'ok' : 'warn');
    var pillTxt = !st || !st.present ? '未生成' : (st.upToDate ? '✓ 已同步' : '待同步');
    top.appendChild(node('span', 'cl-pill ' + pillCls, pillTxt));
    box.appendChild(top);
    box.appendChild(node('div', 'fs-meta', metaText));
    box.appendChild(btn('btn btn-sm', actionLabel, actionFn));
    return box;
  }

  function renderPack(d) {
    packState.data = d;
    var body = $('cl-pack-body');
    if (!body) return;
    body.innerHTML = '';

    var ss = d.syncStatus || {};
    var bar = node('div', 'cl-pack-bar');
    var left = node('div', 'cl-hint-text');
    var okPill = node('span', 'cl-pill ' + (ss.allUpToDate ? 'ok' : 'warn'),
      ss.allUpToDate ? '✓ 全部 ' + (ss.totalKinds || 4) + ' 类产物同源一致' : ('待同步：' + (ss.staleItems || []).join('、')));
    left.appendChild(okPill);
    left.appendChild(document.createTextNode(' '));
    var hashSpan = node('span', 'cl-pack-hash', '当前材料指纹 materialHash: ' + String(d.materialHash || '').slice(0, 12) + '…');
    left.appendChild(hashSpan);
    bar.appendChild(left);

    var btns = node('div', 'row');
    var syncB = btn('btn btn-sm btn-primary', packState.busy ? '正在同步学习包…' : '🔄 一键同步同源学习包', runSync, '基于当前真实转写与课件重新对齐速览、自测、逐页笔记与闪卡');
    syncB.id = 'cl-pack-sync-btn';
    syncB.disabled = packState.busy;
    btns.appendChild(syncB);
    btns.appendChild(btn('btn btn-sm', '🧪 证据审计', function () { openAuditModal(); }));
    btns.appendChild(linkBtn('btn btn-sm', '📒 我的笔记本', 'notes.html'));
    bar.appendChild(btns);
    body.appendChild(bar);

    var briefMeta = d.brief && d.brief.present
      ? ('知识点 ' + (d.brief.pointCount || 0) + ' 条' + (d.brief.headline ? ' · ' + String(d.brief.headline).slice(0, 22) : ''))
      : '尚未生成速览，同步后可一键产出';
    var quizMeta = d.quiz && d.quiz.present
      ? (d.quiz.total + ' 道题 · ' + (d.quiz.provider || 'AI/规则'))
      : '尚未生成随堂自测';
    var notesMeta = d.notes && d.notes.present
      ? ((d.notes.pageCount || 0) + ' 页讲解' + (d.notes.provider ? ' · ' + d.notes.provider : ''))
      : (d.notes ? (d.notes.note || '按课件页生成四段式笔记') : '');
    var fcMeta = d.flashcards && d.flashcards.present
      ? (d.flashcards.count + ' 张本课卡片')
      : '尚未生成闪卡，可一键生成或同步';

    var steps = node('div', 'cl-flow-steps');
    steps.appendChild(stepCard('1 · AI 速览', d.brief, briefMeta, '查看速览', function () {
      $('ai-brief-card').scrollIntoView({ behavior: 'smooth', block: 'center' });
    }));
    steps.appendChild(stepCard('2 · 随堂自测', d.quiz, quizMeta, '开始自测', function () {
      var briefCard = $('ai-brief-card');
      var cand = briefCard ? Array.prototype.slice.call(briefCard.querySelectorAll('button')) : [];
      var qbtn = cand.find(function (b) { return /自测|随堂|练习/.test(b.textContent || ''); });
      if (qbtn) { qbtn.click(); return; }
      API.getLessonBrief(getLessonId()).then(function (b) {
        if (b && b.autoQuiz && window.CLLoop) window.CLLoop.openQuizModal(b.autoQuiz);
        else UI.toast('本课暂未生成可作答的随堂自测，请先点击「一键同步同源学习包」', 'warn');
      }).catch(function (e) { UI.toast('打开自测失败：' + (e.message || e), 'err'); });
    }));
    steps.appendChild(stepCard('3 · 逐页笔记', d.notes, notesMeta, '查看笔记', function () {
      focusCol('pages', 'pages-col');
    }));
    steps.appendChild(stepCard('4 · 知识闪卡', d.flashcards, fcMeta, '进入闪卡复习', function () {
      focusCol('side', 'cl-flashcard-card');
      if (d.flashcards && d.flashcards.count) fcStartSession(true);
    }));
    body.appendChild(steps);

    var tip = node('p', 'cl-hint-text',
      '同源保障：四类产物绑定同一课堂材料指纹；若课后修正转写或课件页，旧产物会标「待同步」，点击一键同步即可全部对齐，杜绝跨课或旧内容残留。');
    body.appendChild(tip);
  }

  function loadPack() {
    var body = $('cl-pack-body');
    if (!body) return;
    var lid = getLessonId();
    if (!lid) return;
    API.getLearningPack(lid).then(renderPack).catch(function (e) {
      body.innerHTML = '';
      var p = node('div', 'notice err', '学习包状态读取失败：' + (e.message || e) + '（可点右侧重试）');
      var bar = node('div', 'row');
      bar.appendChild(btn('btn btn-sm', '重试', loadPack));
      body.appendChild(p); body.appendChild(bar);
    });
  }

  function runSync() {
    if (packState.busy) return;
    packState.busy = true;
    var sb = $('cl-pack-sync-btn');
    if (sb) { sb.disabled = true; sb.textContent = '正在同步学习包…'; }
    API.syncLearningPack(getLessonId(), { withFlashcards: true, flashcardTarget: 8 }).then(function (res) {
      packState.busy = false;
      var p = res && (res.pack || res.learningPack || res.data) && !(res.brief) ? (res.pack || res.learningPack || res.data) : res;
      if (p && p.syncStatus) renderPack(p);
      else { loadPack(); }
      if (window.CLLesson && window.CLLesson.refreshNotes) window.CLLesson.refreshNotes();
      if (window.CLLoadBriefAgain) { try { window.CLLoadBriefAgain(); } catch (_) {} }
      UI.toast('同源学习包同步完成：速览 / 自测 / 逐页笔记 / 闪卡已按当前课堂材料对齐', 'ok');
      loadFlashcards();
    }).catch(function (e) {
      packState.busy = false;
      loadPack();
      UI.toast('同步失败：' + (e.message || e), 'err');
    });
  }

  /* ================= 2. 闪卡工坊 ================= */
  var fc = { cards: [], dueIds: {}, queue: [], idx: 0, flipped: false, done: 0, mode: 'idle', today: null, loading: false };

  function loadFlashcards() {
    var lid = getLessonId();
    if (!lid) return;
    var body = $('cl-fc-body');
    if (fc.mode === 'review' && fc.queue.length) { renderFlashcards(); return; }
    API.listFlashcards(lid).then(function (res) {
      fc.cards = (res && res.cards) || [];
      var dueReq = API.listDueFlashcards ? API.listDueFlashcards().catch(function () { return { items: [] }; }) : Promise.resolve({ items: [] });
      var todayReq = API.getTodayReview ? API.getTodayReview().catch(function () { return null; }) : Promise.resolve(null);
      return Promise.all([dueReq, todayReq]).then(function (vals) {
        var dueList = vals[0] || { items: [] };
        fc.dueIds = {};
        var dueItems = dueList.items || dueList.flashcards || dueList.cards || [];
        dueItems.forEach(function (it) { if (it.cardId) fc.dueIds[it.cardId] = true; });
        fc.cards.forEach(function (c) { if (c.due || c.isDue) fc.dueIds[c.cardId] = true; });
        fc.today = vals[1];
        renderFlashcards();
      });
    }).catch(function (e) {
      if (body) {
        body.innerHTML = '';
        body.appendChild(node('p', 'muted', '闪卡加载失败：' + (e.message || e)));
        body.appendChild(btn('btn btn-sm', '重试', loadFlashcards));
      }
    });
  }

  function fcStartSession(onlyDue) {
    if (!fc.cards.length) {
      UI.toast('本课还没有闪卡，先点击「AI 生成闪卡」', 'warn');
      return;
    }
    var pool = onlyDue ? fc.cards.filter(function (c) { return fc.dueIds[c.cardId]; }) : fc.cards.slice();
    if (onlyDue && !pool.length) {
      UI.toast('本课暂无到期闪卡，已为你开启自由复习模式（也可手动调整节奏）', 'ok');
      pool = fc.cards.slice();
    }
    fc.queue = pool;
    fc.idx = 0; fc.flipped = false; fc.done = 0;
    fc.mode = 'review';
    renderFlashcards();
  }

  function renderFlashcards() {
    var body = $('cl-fc-body');
    if (!body) return;
    body.innerHTML = '';

    if (fc.mode === 'review' && fc.queue.length) {
      if (fc.idx >= fc.queue.length) {
        var doneBox = node('div', 'cl-empty-state');
        doneBox.appendChild(node('div', 'es-icon', '🎉'));
        doneBox.appendChild(node('h3', null, '本轮闪卡复习完成！'));
        doneBox.appendChild(node('p', null, '本次已自评 ' + fc.done + ' 张卡片，下次复习时间已按艾宾浩斯间隔自动排定（1 / 2 / 4 / 7 / 15 / 30 天）。'));
        var db = node('div', 'row');
        db.style.justifyContent = 'center';
        db.appendChild(btn('btn btn-sm btn-primary', '再来一轮', function () { fcStartSession(true); }));
        db.appendChild(btn('btn btn-sm', '返回闪卡列表', function () { fc.mode = 'idle'; loadFlashcards(); }));
        doneBox.appendChild(db);
        body.appendChild(doneBox);
        return;
      }
      var cur = fc.queue[fc.idx];
      var capRow = node('div', 'cl-pack-bar');
      capRow.appendChild(node('span', 'cl-prog-capsule', '进度 ' + (fc.idx + 1) + ' / ' + fc.queue.length + ' · 已复习 ' + fc.done));
      capRow.appendChild(btn('btn btn-sm', '退出本轮', function () { fc.mode = 'idle'; loadFlashcards(); }));
      body.appendChild(capRow);
      var meter = node('div', 'cl-meter');
      meter.style.margin = '8px 0';
      var fill = node('span'); fill.style.width = ((fc.idx / fc.queue.length) * 100) + '%';
      meter.appendChild(fill); body.appendChild(meter);

      var box = node('div', 'cl-fc-box');
      box.id = 'cl-fc-flipbox';
      box.setAttribute('role', 'button');
      box.setAttribute('tabindex', '0');
      box.setAttribute('aria-label', '点击翻面查看答案');
      var tag = node('div', 'cl-fc-tag');
      tag.appendChild(node('span', null, fc.flipped ? '答案面 · ANSWER' : '问题面 · QUESTION'));
      tag.appendChild(node('span', null, cur.sourcePageNo ? ('课件 p' + cur.sourcePageNo) : '本课要点'));
      box.appendChild(tag);
      box.appendChild(node('div', 'cl-fc-text', fc.flipped ? cur.back : cur.front));
      box.appendChild(node('div', 'cl-fc-tip', fc.flipped ? '对照答案诚实自评（结果将决定下次复习间隔）' : '先在心里默想答案，点击卡片翻面'));
      function doFlip() { fc.flipped = !fc.flipped; renderFlashcards(); }
      box.addEventListener('click', doFlip);
      box.addEventListener('keydown', function (e) {
        if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); doFlip(); }
      });
      body.appendChild(box);

      if (fc.flipped && (cur.sourceQuote || cur.sourceStartMs != null)) {
        var cite = node('div', 'cl-fc-cite');
        cite.appendChild(node('div', null, '课堂原句：' + (cur.sourceQuote ? '“' + cur.sourceQuote + '”' : '')));
        var cb = node('div', 'row');
        cb.style.marginTop = '6px';
        if (cur.sourceSentenceId) {
          cb.appendChild(btn('btn btn-sm', '🔊 听原句', function () {
            if (window.CLLesson) window.CLLesson.showSentence(cur.sourceSentenceId);
          }));
        } else if (cur.sourceStartMs != null) {
          cb.appendChild(btn('btn btn-sm', '🔊 跳至 ' + fmtMs(cur.sourceStartMs), function () {
            if (window.CLLesson && window.CLLesson.seekToMs) window.CLLesson.seekToMs(cur.sourceStartMs);
          }));
        }
        if (cur.sourcePageNo && window.CLJumpToPage) {
          cb.appendChild(btn('btn btn-sm', '📄 看第 ' + cur.sourcePageNo + ' 页课件', function () {
            focusCol('pages', 'pages-col');
            setTimeout(function () { window.CLJumpToPage(cur.sourcePageNo); }, 100);
          }));
        }
        cite.appendChild(cb);
        body.appendChild(cite);
      }

      var rates = node('div', 'cl-fc-rates');
      if (!fc.flipped) {
        var allFlip = btn('btn btn-sm btn-primary', '翻面看答案（空格 / 点击）', doFlip);
        allFlip.style.gridColumn = '1 / -1';
        rates.appendChild(allFlip);
      } else {
        [
          { r: 1, label: '😵 不认识', sub: '重置回第 1 阶段', cls: 'btn btn-sm' },
          { r: 2, label: '🤔 有点模糊', sub: '按当前阶段间隔', cls: 'btn btn-sm' },
          { r: 3, label: '😎 掌握', sub: '晋级下一阶段', cls: 'btn btn-sm btn-primary' }
        ].forEach(function (it) {
          rates.appendChild(btn(it.cls, it.label + ' ' + it.sub, function () { submitRate(cur, it.r); }));
        });
      }
      body.appendChild(rates);
      return;
    }

    // idle 模式
    var total = fc.cards.length;
    var dueCount = fc.cards.filter(function (c) { return fc.dueIds[c.cardId]; }).length;
    var bar = node('div', 'cl-pack-bar');
    bar.appendChild(node('span', 'cl-prog-capsule', '本课 ' + total + ' 张 · 今日到期 ' + dueCount + ' 张'));
    var act = node('div', 'row');
    var genB = btn('btn btn-sm btn-primary', fc.loading ? '正在生成…' : '✨ AI 生成闪卡', generateCards, '根据本课转写原句生成带证据出处的问答闪卡');
    genB.disabled = fc.loading;
    act.appendChild(genB);
    act.appendChild(btn('btn btn-sm', total ? '🎴 开始复习' : '先去生成', function () {
      if (total) fcStartSession(true);
      else generateCards();
    }));
    bar.appendChild(act);
    body.appendChild(bar);

    if (fc.today && (fc.today.flashcardDue || fc.today.wrongDue)) {
      var tRow = node('div', 'cl-pack-bar');
      var tTxt = '今日待复习：闪卡 ' + (fc.today.flashcardDue || 0) + ' 张 · 错题 ' + (fc.today.wrongDue || 0) + ' 题' +
        ' · 今日已复习 ' + (fc.today.completedToday || 0) + ' 次';
      tRow.appendChild(node('span', 'cl-hint-text', tTxt));
      tRow.appendChild(linkBtn('btn btn-sm', '去测评中心复习到期错题 →', 'assessment.html#wrong'));
      body.appendChild(tRow);
    }

    if (!total) {
      body.appendChild(node('p', 'cl-hint-text', '尚未为本课生成闪卡。点击「AI 生成闪卡」会从本课课堂原句中抽取概念与要点，每张卡都带原句出处，可一键回听。'));
      return;
    }

    // 前 3 张预览 + 展开全部（含删除）
    var preview = fc.cards.slice(0, 3);
    preview.forEach(function (c) {
      var row = node('div', 'cl-fc-row');
      var txt = node('div');
      txt.appendChild(node('div', null, 'Q：' + c.front));
      txt.appendChild(node('div', 'cl-hint-text', (c.sourcePageNo ? 'p' + c.sourcePageNo + ' · ' : '') + (c.nextReviewAt ? '下次复习 ' + String(c.nextReviewAt).slice(0, 10) : '未排期') + (c.intervalDays ? ' · 间隔 ' + c.intervalDays + ' 天' : '')));
      row.appendChild(txt);
      row.appendChild(node('span', 'cl-pill ' + (fc.dueIds[c.cardId] ? 'warn' : 'ok'), fc.dueIds[c.cardId] ? '待复习' : '已排期'));
      body.appendChild(row);
    });

    var det = node('details');
    var sum = node('summary', 'cl-hint-text', '管理全部闪卡（共 ' + total + ' 张，点击展开 / 删除）');
    sum.style.cursor = 'pointer'; sum.style.marginTop = '8px';
    det.appendChild(sum);
    fc.cards.forEach(function (c) {
      var r = node('div', 'cl-fc-row');
      r.appendChild(node('div', null, c.front));
      r.appendChild(btn('btn btn-sm', '删除', function () {
        API.deleteFlashcard(c.cardId).then(function () {
          UI.toast('已删除该闪卡', 'ok');
          loadFlashcards();
        }).catch(function (e) { UI.toast('删除失败：' + (e.message || e), 'err'); });
      }));
      det.appendChild(r);
    });
    body.appendChild(det);
  }

  function generateCards() {
    if (fc.loading) return;
    fc.loading = true;
    renderFlashcards();
    API.generateFlashcards(getLessonId(), 12).then(function (res) {
      fc.loading = false;
      if (res && typeof res.added === 'number') {
        UI.toast('闪卡已生成：新增 ' + res.added + ' 张，本课共 ' + (res.count != null ? res.count : '') + ' 张可用卡片', 'ok');
      } else {
        UI.toast('闪卡已就绪', 'ok');
      }
      loadFlashcards();
    }).catch(function (e) {
      fc.loading = false;
      renderFlashcards();
      UI.toast('生成闪卡失败：' + (e.message || e), 'err');
    });
  }

  function submitRate(card, rating) {
    API.reviewFlashcard(card.cardId, rating).then(function (res) {
      var c = (res && (res.card || res)) || {};
      var days = c.intervalDays != null ? c.intervalDays : (c.interval != null ? c.interval : '?');
      fc.done += 1;
      fc.flipped = false;
      fc.idx += 1;
      UI.toast('已记录自评 · 下次复习间隔 ' + days + ' 天', 'ok');
      renderFlashcards();
    }).catch(function (e) {
      UI.toast('自评提交失败：' + (e.message || e), 'err');
    });
  }

  /* ================= 3. 机械证据审计弹窗 ================= */
  var auditLastFocus = null;
  function ensureAuditOverlay() {
    var ov = $('cl-audit-overlay');
    if (ov) return ov;
    ov = node('div', 'modal-overlay hidden');
    ov.id = 'cl-audit-overlay';
    var box = node('div', 'modal-box cl-modal-wide');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-labelledby', 'cl-audit-title');
    ov.appendChild(box);
    ov.addEventListener('click', function (e) { if (e.target === ov) closeAuditModal(); });
    document.body.appendChild(ov);
    return ov;
  }
  function closeAuditModal() {
    var ov = $('cl-audit-overlay');
    if (ov) ov.classList.add('hidden');
    notifyOverlay();
    if (auditLastFocus && auditLastFocus.focus) auditLastFocus.focus();
  }
  function notifyOverlay() {
    window.dispatchEvent(new CustomEvent('cl:overlay'));
  }

  function renderAudit(rep) {
    var ov = ensureAuditOverlay();
    var box = ov.querySelector('.modal-box');
    box.innerHTML = '';
    var head = node('div', 'cl-modal-head');
    var ht = node('div');
    ht.appendChild(node('h3', null, '🧪 课堂内容机械证据审计'));
    ht.setAttribute('id', 'cl-audit-title');
    var sub = node('div', 'cl-hint-text', '确定性脚本逐条核对：笔记/速览/闪卡要点是否能在本课转写或课件 OCR 中找到证据支撑，跨课工具名张冠李戴直接报错。');
    ht.appendChild(sub);
    head.appendChild(ht);
    head.appendChild(btn('btn btn-sm', '✕ 关闭', closeAuditModal));
    box.appendChild(head);

    var pass = rep.passed != null ? rep.passed : rep.pass;
    var summary = rep.summary || rep.stats || {};
    var totalClaims = summary.totalItems != null ? summary.totalItems : (summary.totalChecks != null ? summary.totalChecks : '-');
    var groundedRatio = null;
    if (summary.evidenceCoverageRate != null) groundedRatio = Number(summary.evidenceCoverageRate);
    else if (summary.evidenceRate != null) groundedRatio = Number(summary.evidenceRate) / 100;
    else if (summary.passedChecks != null && summary.totalChecks) groundedRatio = Number(summary.passedChecks) / Number(summary.totalChecks);
    if (groundedRatio != null && groundedRatio > 1) groundedRatio = groundedRatio / 100;
    var issues = rep.issues || [];
    var errCount = summary.errors != null ? summary.errors : issues.filter(function (i) { return i.severity === 'error'; }).length;
    var warnCount = summary.warnings != null ? summary.warnings : issues.filter(function (i) { return i.severity === 'warn' || i.severity === 'warning'; }).length;

    var kpis = node('div', 'cl-audit-summary');
    function kpi(v, l) {
      var k = node('div', 'cl-audit-kpi');
      k.appendChild(node('div', 'k-v', String(v)));
      k.appendChild(node('div', 'k-l', l));
      kpis.appendChild(k);
    }
    kpi(pass ? '通过 ✓' : '需复核', '机械审计结论');
    kpi(totalClaims, '核对陈述 / 要点数');
    kpi(groundedRatio != null && !isNaN(groundedRatio) ? (Math.round(groundedRatio * 1000) / 10) + '%' : '-', '有证据 / 规则通过比例');
    kpi(errCount + ' 错 / ' + warnCount + ' 警', '阻断问题 / 提示告警');
    box.appendChild(kpis);

    var arts = rep.artifacts;
    if (arts) {
      var grid = node('div', 'cl-audit-art-grid');
      var entries = [['brief', arts.brief || {}], ['quiz', arts.quiz || {}], ['notes', arts.notes || {}], ['flashcards', arts.flashcards || {}]];
      var nameMap = { brief: 'AI 速览', quiz: '随堂自测', notes: '逐页笔记', flashcards: '知识闪卡' };
      entries.forEach(function (pair) {
        var a = pair[1] || {};
        var card = node('div', 'cl-audit-art');
        var row = node('div', 'spread');
        row.appendChild(node('strong', null, nameMap[pair[0]] || pair[0]));
        var ci = Number(a.checkedItems || 0);
        var gNum = (typeof a.grounded === 'number');
        var aOk = gNum ? (a.grounded >= ci) : (a.grounded !== false);
        var pillCls = !a.present ? 'muted' : (aOk ? 'ok' : (errCount ? 'err' : 'warn'));
        var pillTxt = !a.present ? '未生成' : (aOk ? '核验通过' : (gNum ? '部分待复核' : '实体异常'));
        row.appendChild(node('span', 'cl-pill ' + pillCls, pillTxt));
        card.appendChild(row);
        var line = gNum
          ? ('核验通过 ' + a.grounded + ' / ' + ci + ' 项 · 带引用 ' + (a.citedItems || 0) + ' 项')
          : ('核对 ' + ci + ' 项 · 带原句引用 ' + (a.citedItems || 0) + ' 项');
        card.appendChild(node('div', 'cl-hint-text', line));
        grid.appendChild(card);
      });
      box.appendChild(grid);
    }

    var ih = node('h3', null, '明细问题与证据提示');
    ih.style.fontSize = '15px';
    box.appendChild(ih);
    if (!issues.length) {
      var okBox = node('div', 'cl-wrong-extra-panel', '未发现问题：所抽查的速览、笔记、自测与闪卡要点均能在本课真实语料中找到证据支撑。');
      box.appendChild(okBox);
    } else {
      var listWrap = node('div');
      listWrap.style.maxHeight = '280px'; listWrap.style.overflowY = 'auto';
      issues.forEach(function (it) {
        var sev = it.severity === 'error' ? 'err' : 'warn';
        var div = node('div', 'cl-audit-issue ' + sev);
        div.appendChild(node('div', 'ai-msg', '[' + (it.artifact || it.source || 'content') + ' · ' + (it.code || it.type || it.rule || 'rule') + '] ' + (it.message || it.detail || it.title || JSON.stringify(it))));
        var evParts = [];
        if (it.claim || it.quote || it.text) evParts.push('涉及内容：' + (it.claim || it.quote || it.text));
        if (it.evidence) evParts.push('匹配证据：' + (typeof it.evidence === 'string' ? it.evidence : JSON.stringify(it.evidence)));
        if (it.suggestion || it.fix) evParts.push('建议：' + (it.suggestion || it.fix));
        if (evParts.length) div.appendChild(node('div', 'ai-ev', evParts.join('\n')));
        listWrap.appendChild(div);
      });
      box.appendChild(listWrap);
    }

    var foot = node('div', 'cl-modal-foot');
    foot.appendChild(node('span', 'cl-hint-text', '审计脚本独立于生成链路（只读现有语料核对，不重写答案掩盖问题）；也可在终端运行 python tools/audit_note.py 复跑。'));
    var fb = node('div', 'row');
    fb.appendChild(btn('btn btn-sm', '🔁 同源同步后复检', function () {
      API.syncLearningPack(getLessonId(), { withFlashcards: true }).then(function () {
        loadPack();
        if (window.CLLesson && window.CLLesson.refreshNotes) window.CLLesson.refreshNotes();
        loadFlashcards();
        openAuditModal();
        UI.toast('已完成同源同步并重新审计', 'ok');
      }).catch(function (e) { UI.toast('同步失败：' + (e.message || e), 'err'); });
    }));
    var dlBtn = btn('btn btn-sm btn-primary', '⬇ 下载审计报告 (.md)', function () {
      dlBtn.disabled = true;
      API.downloadAuditReport(getLessonId()).then(function () {
        dlBtn.disabled = false;
        UI.toast('审计报告已开始下载', 'ok');
      }).catch(function (e) {
        dlBtn.disabled = false;
        UI.toast('下载失败：' + (e.message || e), 'err');
      });
    });
    fb.appendChild(dlBtn);
    foot.appendChild(fb);
    box.appendChild(foot);
  }

  function openAuditModal() {
    auditLastFocus = document.activeElement;
    var ov = ensureAuditOverlay();
    var box = ov.querySelector('.modal-box');
    ov.classList.remove('hidden');
    notifyOverlay();
    box.innerHTML = '';
    box.appendChild(node('div', 'cl-hint-text', '正在逐项核对课堂证据，请稍候…'));
    API.getLessonAudit(getLessonId()).then(renderAudit).catch(function (e) {
      box.innerHTML = '';
      box.appendChild(node('div', 'notice err', '审计执行失败：' + (e.message || e)));
      var row = node('div', 'row');
      row.style.marginTop = '12px';
      row.appendChild(btn('btn btn-sm', '重试', openAuditModal));
      row.appendChild(btn('btn btn-sm', '关闭', closeAuditModal));
      box.appendChild(row);
    });
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      var ov = $('cl-audit-overlay');
      if (ov && !ov.classList.contains('hidden')) closeAuditModal();
    }
  });

  function init() {
    var lid = getLessonId();
    if (!lid) return;

    // 工具栏审计与笔记本入口
    var toolbar = document.querySelector('.lesson-toolbar');
    if (toolbar && !$('audit-open-btn')) {
      var ab = btn('btn btn-sm', '🧪 证据审计', openAuditModal, '用独立机械审计脚本核验本课 AI 产物是否有课堂证据支撑');
      ab.id = 'audit-open-btn';
      toolbar.insertBefore(ab, toolbar.firstChild);
      var nl = linkBtn('btn btn-sm', '📒 笔记本', 'notes.html');
      nl.id = 'lesson-notes-link';
      toolbar.insertBefore(nl, ab.nextSibling);
    }

    // 学习包卡片插在 AI 速览卡之后
    if (!$('cl-pack-card') && $('ai-brief-card')) {
      var pc = node('section', 'card cl-pack-card');
      pc.id = 'cl-pack-card';
      pc.setAttribute('aria-label', '同源学习包');
      var ph = node('div', 'cl-section-head');
      var pl = node('div');
      pl.appendChild(node('div', 'cl-eyebrow', 'SYNCED LEARNING PACK'));
      pl.appendChild(node('h2', null, '📦 同源学习包（一次上传 · 四类产出联动）'));
      pl.querySelector('h2').style.margin = '0';
      ph.appendChild(pl);
      pc.appendChild(ph);
      var pb = node('div'); pb.id = 'cl-pack-body';
      pb.appendChild(node('p', 'cl-hint-text', '正在读取学习包状态…'));
      pc.appendChild(pb);
      $('ai-brief-card').parentNode.insertBefore(pc, $('ai-brief-card').nextSibling);
      loadPack();
    }

    // 闪卡工坊卡片插在侧栏学伴卡之后
    if (!$('cl-flashcard-card') && $('ai-chat-card')) {
      var fcCard = node('section', 'card cl-fc-card');
      fcCard.id = 'cl-flashcard-card';
      fcCard.setAttribute('aria-label', '闪卡工坊');
      var fh = node('div', 'cl-section-head');
      var fl = node('div');
      fl.appendChild(node('div', 'cl-eyebrow', 'SPACED FLASHCARDS'));
      var h2 = node('h2', null, '🎴 闪卡工坊 · 艾宾浩斯复习');
      h2.style.margin = '0';
      fl.appendChild(h2);
      fh.appendChild(fl);
      fcCard.appendChild(fh);
      fcCard.appendChild(node('p', 'muted', '正面提问、翻面看答案，自评后按 1/2/4/7/15/30 天自动排期。每张卡都可回听课堂原句。'));
      var fcb = node('div'); fcb.id = 'cl-fc-body';
      fcb.appendChild(node('p', 'cl-hint-text', '正在读取本课闪卡…'));
      fcCard.appendChild(fcb);
      var chatCard = $('ai-chat-card');
      chatCard.parentNode.insertBefore(fcCard, chatCard.nextSibling);
      loadFlashcards();
    }

    window.addEventListener('cl-mode', function () { loadPack(); fc.mode = 'idle'; loadFlashcards(); });
    window.CLFlashcardsReload = loadFlashcards;
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
