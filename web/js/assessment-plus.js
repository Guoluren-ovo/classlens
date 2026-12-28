/* ============================================================
 * 课镜 ClassLens · 测评中心扩展（assessment-plus.js）
 * 挂载在 assessment.js 之后，通过 window.CLAssessmentBridge 复用既有答题/判分界面。
 * 功能：
 *  1) 第 4 Tab「智能组卷」：均衡参数组卷、A/B 零重合平行卷、答案显隐、A4 学生版/答案版打印、
 *     在线作答、发布班级任务、历史试卷切换
 *  2) 举一反三双轨：题库优选真题（零 AI 消耗）+ AI 变式（交叉核验标记、人工确认入库、可删除不采用）
 *  3) 受控题库导入：支持文本解析批量导入，「确认答案」分级控制，未确认题不承诺自动判分，逐题核对确认
 *  4) 错题本增强动作：课堂原句出处面板与跳课时定位、一键生成错题复盘笔记并沉淀至我的资料
 *  5) 今日到期复习台：错题与闪卡统一今日队列（艾宾浩斯 1/2/4/7/15/30 天）
 * 所有控件均绑定真实 API 或明确状态提示，离线不可用的云端功能如实说明原因。
 * ============================================================ */
(function () {
  'use strict';
  var API = window.CLApi, UI = window.CLUI;
  if (!API || !UI) return;

  function $(id) { return document.getElementById(id); }
  function esc(s) { return UI.esc(String(s == null ? '' : s)); }
  function notifyOverlay() { window.dispatchEvent(new CustomEvent('cl:overlay')); }
  function letterOf(i) { i = Number(i); return i >= 0 && i < 26 ? 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'[i] : String(i + 1); }

  /* ---------------- 通用弹窗容器 ---------------- */
  function createModal(id, title, sub, wideCls) {
    var old = $(id);
    if (old) old.remove();
    var ov = document.createElement('div');
    ov.className = 'modal-overlay hidden';
    ov.id = id;
    var box = document.createElement('div');
    box.className = 'modal-box ' + (wideCls || 'cl-modal-wide');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    var head = document.createElement('div');
    head.className = 'cl-modal-head';
    var ht = document.createElement('div');
    var h3 = document.createElement('h3');
    h3.textContent = title;
    ht.appendChild(h3);
    if (sub) {
      var p = document.createElement('div');
      p.className = 'cl-hint-text';
      p.textContent = sub;
      ht.appendChild(p);
    }
    var closeB = document.createElement('button');
    closeB.type = 'button';
    closeB.className = 'btn btn-sm';
    closeB.setAttribute('data-modal-close', id);
    closeB.textContent = '✕ 关闭';
    head.appendChild(ht);
    head.appendChild(closeB);
    var body = document.createElement('div');
    body.className = 'cl-modal-body';
    box.appendChild(head);
    box.appendChild(body);
    ov.appendChild(box);
    document.body.appendChild(ov);

    function close() { ov.classList.add('hidden'); notifyOverlay(); }
    closeB.addEventListener('click', close);
    ov.addEventListener('click', function (e) { if (e.target === ov) close(); });
    ov._closeFn = close;
    ov._body = body;
    return { overlay: ov, body: body, close: close };
  }
  function openModal(m) { m.overlay.classList.remove('hidden'); notifyOverlay(); }
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    var vis = Array.prototype.slice.call(document.querySelectorAll('.modal-overlay:not(.hidden)'));
    if (vis.length) {
      var last = vis[vis.length - 1];
      if (last._closeFn) last._closeFn();
      else last.classList.add('hidden');
      notifyOverlay();
    }
  });

  /* ============================================================
     1. 错题溯源 & 复盘笔记沉淀（挂在错题卡内联面板，不打断浏览）
     ============================================================ */
  function handleWrongAction(action, item, card) {
    var slot = card ? card.querySelector('.asm-wrong-plus-slot') : null;
    if (!slot) return;
    if (action === 'source') {
      if (!slot.classList.contains('hidden') && slot.getAttribute('data-kind') === 'source') {
        slot.classList.add('hidden'); slot.innerHTML = ''; return;
      }
      slot.classList.remove('hidden');
      slot.setAttribute('data-kind', 'source');
      slot.innerHTML = '<div class="cl-wrong-extra-panel"><p class="cl-hint-text">正在查询本错题关联的课堂原句…</p></div>';
      API.getWrongSource(item.id).then(function (d) {
        var panel = document.createElement('div');
        panel.className = 'cl-wrong-extra-panel';
        if (!d || !d.hasSource || !d.lessonId) {
          panel.appendChild(elNode('div', 'font-weight:600;margin-bottom:4px', '📌 ' + ((d && d.message) || '该错题暂无关联课堂原句。')));
          panel.appendChild(elNode('div', 'font-size:12px;color:var(--cl-fg-base-subtle)', '说明：从课堂自测产生的错题会自动绑定讲解原句；题库组卷或手动录入的错题不强行伪造出处。'));
        } else {
          panel.appendChild(elNode('div', 'font-weight:700;margin-bottom:4px', '🎬 课堂出处：《' + (d.title || d.lessonId) + '》'));
          var meta = [];
          if (d.startMs != null) meta.push('时间点 ' + UI.fmtMs(d.startMs));
          if (d.pageNo) meta.push('课件第 ' + d.pageNo + ' 页');
          if (d.sentenceId) meta.push('原句编号 ' + d.sentenceId);
          panel.appendChild(elNode('div', 'font-size:12px;color:var(--cl-fg-base-subtle);margin-bottom:6px', meta.join(' · ')));
          panel.appendChild(elNode('blockquote', null, '“' + (d.text || '') + '”'));
          var r = document.createElement('div'); r.className = 'row'; r.style.marginTop = '8px';
          var href = 'lesson.html?lessonId=' + encodeURIComponent(d.lessonId) + (d.startMs != null ? '&seekMs=' + Math.round(Number(d.startMs)) : '');
          var go = document.createElement('a'); go.className = 'btn btn-sm btn-primary'; go.href = href;
          go.textContent = '跳转到课堂并定位原句 →';
          r.appendChild(go);
          panel.appendChild(r);
        }
        slot.innerHTML = ''; slot.appendChild(panel);
      }).catch(function (e) {
        slot.innerHTML = '<div class="notice err">课堂出处查询失败：' + esc((e && e.message) || e) + '</div>';
      });
    } else if (action === 'to-note') {
      slot.classList.remove('hidden');
      slot.setAttribute('data-kind', 'note');
      slot.innerHTML = '<div class="cl-wrong-extra-panel"><p class="cl-hint-text">正在整理错题复盘笔记（原题、我的答案、标准答案、解析与课堂出处）…</p></div>';
      API.createNoteFromWrong(item.id, { aiTip: true }).then(function (n) {
        slot.innerHTML = '';
        var box = document.createElement('div');
        box.className = 'cl-wrong-extra-panel';
        box.appendChild(elNode('div', 'font-weight:700;margin-bottom:4px', '📝 已' + (n.updatedExisting ? '更新' : '生成') + '错题复盘笔记：《' + n.title + '》'));
        var r = document.createElement('div'); r.className = 'row'; r.style.marginTop = '8px';
        var a = document.createElement('a'); a.className = 'btn btn-sm btn-primary';
        a.href = 'notes.html?noteId=' + encodeURIComponent(n.noteId || n.id);
        a.textContent = '去笔记本查看/编辑 →';
        var saveBtn = document.createElement('button'); saveBtn.type = 'button'; saveBtn.className = 'btn btn-sm';
        saveBtn.textContent = '存入我的资料';
        saveBtn.addEventListener('click', function () {
          saveBtn.disabled = true;
          API.publishUserNote(n.noteId || n.id, { publishPublic: false }).then(function () {
            saveBtn.textContent = '✓ 已存入我的资料';
            slot.querySelector('.cl-status-msg') && (slot.querySelector('.cl-status-msg').textContent = '已作为 Markdown 文档写入资源库「我的资料」，可在资源库预览与下载。');
            var gl = slot.querySelector('.cl-status-msg') && slot.querySelector('.cl-status-msg')._linkEl;
            if (gl) gl.classList.remove('hidden');
          }).catch(function (ex) {
            saveBtn.disabled = false;
            UI.toast('保存失败：' + ((ex && ex.message) || ex), 'err');
          });
        });
        r.appendChild(a); r.appendChild(saveBtn);
        var goRes = mkLink('去资源库我的资料 →', 'btn btn-sm hidden', 'resources.html?tab=mine');
        r.appendChild(goRes);
        box.appendChild(r);
        var msg = document.createElement('div'); msg.className = 'cl-hint-text cl-status-msg'; msg.style.marginTop = '6px';
        msg._linkEl = goRes;
        box.appendChild(msg);
        slot.appendChild(box);
      }).catch(function (e) {
        slot.innerHTML = '<div class="notice err">生成复盘笔记失败：' + esc((e && e.message) || e) + '</div>';
      });
    }
  }

  function elNode(tag, style, text) {
    var n = document.createElement(tag);
    if (style) n.setAttribute('style', style);
    if (text != null) n.textContent = text;
    return n;
  }
  function mkBtn(text, cls, fn, id) {
    var b = document.createElement('button');
    b.type = 'button'; b.className = cls || 'btn btn-sm'; b.textContent = text;
    if (id) b.id = id;
    if (fn) b.addEventListener('click', fn);
    return b;
  }
  function mkLink(text, cls, href, id) {
    var a = document.createElement('a');
    a.className = cls || 'btn btn-sm'; a.href = href; a.textContent = text;
    if (id) a.id = id;
    return a;
  }

  /* ============================================================
     2. 举一反三双轨弹窗
     ============================================================ */
  var varModal = null;
  function openVariantModal(opts) {
    opts = opts || {};
    if (!varModal) {
      varModal = createModal('cl-variant-overlay', '🧬 举一反三 · 双轨变式训练',
        '轨 1：优先从已校验题库匹配同考点真题（零 AI 消耗、标准答案可信）；轨 2：题库不足时 AI 生成变式并交叉核验，经人工确认后进入正式题库。',
        'cl-modal-wide');
    }
    openModal(varModal);
    renderVariantShell(opts);
  }

  function renderVariantShell(opts) {
    var body = varModal.body;
    body.innerHTML = '';
    if (opts.stem) {
      var srcBox = document.createElement('div');
      srcBox.className = 'cl-wrong-extra-panel';
      srcBox.style.marginTop = '0';
      srcBox.appendChild(elNode('div', 'font-weight:700;margin-bottom:4px', '原题锚点' + (opts.category ? (' · ' + opts.category + (opts.subcategory ? ' / ' + opts.subcategory : '')) : '')));
      srcBox.appendChild(elNode('div', null, opts.stem));
      body.appendChild(srcBox);
    } else {
      var pickBox = document.createElement('div');
      pickBox.className = 'cl-wrong-extra-panel';
      pickBox.appendChild(elNode('div', 'font-weight:700;margin-bottom:4px', '请选择用于举一反三的锚点题目'));
      var wrongSel = document.createElement('select');
      wrongSel.className = 'asm-text-input';
      wrongSel.id = 'cl-var-wrong-select';
      var anchorItem = document.createElement('option'); anchorItem.value = ''; anchorItem.textContent = '正在读取错题本…';
      wrongSel.appendChild(anchorItem);
      pickBox.appendChild(wrongSel);
      API.listWrongQuestions({ limit: 80 }).then(function (res) {
        wrongSel.innerHTML = '';
        var items = (res && (res.items || res.wrongQuestions)) || [];
        items.slice(0, 60).forEach(function (w, i) {
          var o = document.createElement('option');
          o.value = w.id; o.textContent = '[' + (w.subcategory || w.category || '错题') + '] ' + String(w.stem || '').slice(0, 48) + (i === 0 ? '' : '');
          wrongSel.appendChild(o);
        });
        if (!items.length) {
          var o0 = document.createElement('option'); o0.value = ''; o0.textContent = '错题本暂无错题 — 请先做一次测评或到题库导入题目';
          wrongSel.appendChild(o0);
        }
      }).catch(function () { wrongSel.innerHTML = '<option value="">错题列表加载失败</option>'; });
      body.appendChild(pickBox);
    }

    var ctrl = document.createElement('div');
    ctrl.className = 'cl-pack-bar';
    var fields = document.createElement('div'); fields.className = 'row';
    var modeSel = document.createElement('select');
    modeSel.id = 'cl-var-mode'; modeSel.className = 'cl-field-select';
    modeSel.setAttribute('style', 'padding:6px 10px;border-radius:8px;border:1px solid var(--cl-border-neutral-subtle);background:var(--cl-bg-base-subtle);color:var(--cl-fg-base-default)');
    [['auto', '自动（题库优先，AI 补足）'], ['bank', '只用已校验题库真题'], ['ai', '只用 AI 生成变式']].forEach(function (kv) {
      var o = document.createElement('option'); o.value = kv[0]; o.textContent = kv[1]; modeSel.appendChild(o);
    });
    var cntSel = document.createElement('select');
    cntSel.id = 'cl-var-count';
    cntSel.setAttribute('style', modeSel.getAttribute('style'));
    [2, 3, 4, 5].forEach(function (n) { var o = document.createElement('option'); o.value = n; o.textContent = n + ' 题'; cntSel.appendChild(o); });
    cntSel.value = '3';
    fields.appendChild(modeSel); fields.appendChild(cntSel);
    var genBtn = mkBtn('🚀 生成举一反三', 'btn btn-sm btn-primary', runGen, 'cl-var-gen-btn');
    var histBtn = mkBtn('🕘 待确认 AI 变式库', 'btn btn-sm', loadVariantHistory, 'cl-var-hist-btn');
    fields.appendChild(genBtn); fields.appendChild(histBtn);
    ctrl.appendChild(fields);
    body.appendChild(ctrl);

    var resultWrap = document.createElement('div');
    resultWrap.id = 'cl-var-result';
    resultWrap.style.marginTop = '12px';
    resultWrap.innerHTML = '<p class="cl-hint-text">选择生成模式后点击「生成举一反三」。生成后勾选题目即可直接组卷练习；AI 变式建议先核对答案再入库。</p>';
    body.appendChild(resultWrap);

    var foot = document.createElement('div');
    foot.className = 'cl-modal-foot';
    foot.appendChild(elNode('span', 'font-size:12px;color:var(--cl-fg-base-subtle)', '练习成绩按真实判分计入掌握度与错题本；未确认答案的变式标注来源，不冒充已校验题库标准题。'));
    foot.appendChild(mkBtn('📝 用勾选题开始练习', 'btn btn-primary', startSelectedVariantPractice, 'cl-var-start-btn'));
    body.appendChild(foot);

    var curBank = [], curAi = [], promotedMap = {};

    function currentAnchorId() {
      if (opts.wrongId) return { wrongId: opts.wrongId };
      if (opts.questionId) return { questionId: opts.questionId };
      var ws = $('cl-var-wrong-select');
      if (ws && ws.value) return { wrongId: ws.value };
      return null;
    }

    function runGen() {
      var anchor = currentAnchorId();
      if (!anchor) { UI.toast('请先在错题本积累错题，或在题库导入后选择锚点题目', 'warn'); return; }
      genBtn.disabled = true; genBtn.textContent = '正在匹配真题与生成变式…';
      var payload = Object.assign({}, anchor, { mode: modeSel.value, count: Number(cntSel.value || 3) });
      API.generateVariants(payload).then(function (res) {
        genBtn.disabled = false; genBtn.textContent = '🚀 生成举一反三';
        curBank = (res && res.bankItems) || [];
        curAi = (res && res.aiVariants) || [];
        promotedMap = {};
        renderVarResults(res && res.warnings || [], res && res.aiAvailable);
      }).catch(function (e) {
        genBtn.disabled = false; genBtn.textContent = '🚀 生成举一反三';
        resultWrap.innerHTML = '<div class="notice err">生成失败：' + esc((e && e.message) || e) + '</div>';
      });
    }

    function loadVariantHistory() {
      histBtn.disabled = true;
      API.listVariants(30).then(function (res) {
        histBtn.disabled = false;
        var arr = (res && res.items) || [];
        var pending = arr.filter(function (v) { return !v.bankQuestionId && v.status !== 'confirmed' && v.status !== 'approved'; });
        curAi = pending;
        if (!curAi.length) UI.toast('当前没有待确认的 AI 历史变式', 'ok');
        promotedMap = {};
        renderVarResults([], true);
      }).catch(function (e) {
        histBtn.disabled = false;
        UI.toast('读取变式库失败：' + ((e && e.message) || e), 'err');
      });
    }

    function renderVarResults(warnings, aiAvailable) {
      resultWrap.innerHTML = '';
      (warnings || []).forEach(function (w) {
        resultWrap.appendChild(elNode('div', 'padding:8px 12px;border-radius:8px;margin-bottom:8px;background:var(--cl-bg-warning-subtle);color:var(--cl-fg-base-default);font-size:12.5px', '提示：' + (typeof w === 'string' ? w : (w.message || JSON.stringify(w)))));
      });

      // 题库轨
      var bankTitle = document.createElement('h3');
      bankTitle.style.fontSize = '14.5px';
      bankTitle.textContent = '轨 1 · 题库优选真题（' + curBank.length + ' 道）';
      resultWrap.appendChild(bankTitle);
      if (!curBank.length) {
        resultWrap.appendChild(elNode('p', 'cl-hint-text', '当前错题对应的知识点在题库中没有更多同考点客观真题（或已全做过），可尝试「自动」或「AI 变式」模式。'));
      }
      curBank.forEach(function (q) {
        var bid = q.bankQuestionId || q.id;
        var card = document.createElement('div');
        card.className = 'cl-variant-item';
        var lab = document.createElement('label');
        lab.className = 'cl-variant-check';
        var cb = document.createElement('input');
        cb.type = 'checkbox'; cb.checked = true; cb.setAttribute('data-var-bank-id', bid);
        lab.appendChild(cb);
        var stemSpan = document.createElement('span'); stemSpan.className = 'v-stem'; stemSpan.textContent = q.stem || '';
        lab.appendChild(stemSpan);
        card.appendChild(lab);
        var meta = elNode('div', 'font-size:12px;color:var(--cl-fg-base-subtle);margin:4px 0', '');
        meta.textContent = (q.subcategory || q.category || '知识点') + ' · ' + (q.difficulty || '') + (q.similarity != null ? ' · 相似度 ' + Math.round(q.similarity * 100) + '%' : '');
        card.appendChild(meta);
        if (q.options && q.options.length) {
          card.appendChild(elNode('div', 'v-opts', q.options.map(function (o, i) { return letterOf(i) + '. ' + o; }).join('　')));
        }
        resultWrap.appendChild(card);
      });

      // AI 轨
      var aiTitle = document.createElement('h3');
      aiTitle.style.fontSize = '14.5px'; aiTitle.style.marginTop = '14px';
      aiTitle.textContent = '轨 2 · AI 生成变式（' + curAi.length + ' 道）';
      resultWrap.appendChild(aiTitle);
      if (!curAi.length) {
        resultWrap.appendChild(elNode('p', 'cl-hint-text',
          aiAvailable === false ? '当前环境未启用云端 AI 变式生成（离线或未配置模型 Key），未编造任何 AI 题；上方题库真题全部来自本地已校验题库。'
            : '本次无需 AI 补充变式（题库已满足数量），或历史变式已处理完毕。'));
      }
      curAi.forEach(function (v) {
        var vid = v.variantId || v.id;
        var card = document.createElement('div');
        card.className = 'cl-variant-item';
        card.setAttribute('data-ai-var-card', vid);
        var top = document.createElement('div');
        var lab = document.createElement('label');
        lab.className = 'cl-variant-check';
        var cb = document.createElement('input');
        cb.type = 'checkbox'; cb.checked = true; cb.setAttribute('data-var-ai-id', vid);
        lab.appendChild(cb);
        var st = document.createElement('span'); st.className = 'v-stem'; st.textContent = v.stem || '';
        lab.appendChild(st);
        top.appendChild(lab);
        var pills = document.createElement('div'); pills.className = 'row'; pills.style.marginBottom = '6px';
        var statePill = document.createElement('span');
        statePill.className = 'cl-pill ' + (v.crossChecked === false ? 'warn' : 'info');
        statePill.textContent = v.crossChecked === false ? '未通过交叉核验 · 需人工核对' : '待确认 · AI 生成变式';
        pills.appendChild(statePill);
        pills.appendChild(elNode('span', 'font-size:12px;color:var(--cl-fg-base-subtle)', (v.subcategory || v.category || '') + ' · ' + (v.difficulty || '')));
        card.appendChild(top);
        card.appendChild(pills);
        if (v.options && v.options.length) card.appendChild(elNode('div', 'v-opts', v.options.map(function (o, i) { return letterOf(i) + '. ' + o; }).join('　')));
        if (v.analysis) card.appendChild(elNode('div', 'font-size:12px;margin-top:4px;color:var(--cl-fg-base-subtle)', '参考解析：' + v.analysis));

        // 确认入库内联表单
        var cBox = document.createElement('div');
        cBox.className = 'hidden';
        cBox.style.marginTop = '8px';
        var row1 = document.createElement('div'); row1.className = 'row';
        var ansSel = document.createElement('select');
        ansSel.setAttribute('style', 'padding:5px 8px;border-radius:8px;border:1px solid var(--cl-border-neutral-subtle);background:var(--cl-bg-base-subtle);color:var(--cl-fg-base-default)');
        (v.options || []).forEach(function (o, i) {
          var op = document.createElement('option'); op.value = i; op.textContent = '正确答案：' + letterOf(i) + '. ' + o;
          ansSel.appendChild(op);
        });
        if (typeof v.answerIndex === 'number' && v.answerIndex >= 0) ansSel.value = String(v.answerIndex);
        var ansTxt = document.createElement('input');
        ansTxt.type = 'text'; ansTxt.placeholder = '填空/开放题参考答案（可选）';
        ansTxt.value = v.answerText || '';
        ansTxt.setAttribute('style', 'flex:1;min-width:180px;padding:5px 8px;border-radius:8px;border:1px solid var(--cl-border-neutral-subtle);background:var(--cl-bg-base-subtle);color:var(--cl-fg-base-default)');
        row1.appendChild(ansSel); row1.appendChild(ansTxt);
        cBox.appendChild(row1);
        var row2 = document.createElement('div'); row2.className = 'row'; row2.style.marginTop = '6px';
        var okB = mkBtn('✓ 确认答案并收入正式题库', 'btn btn-sm btn-primary');
        okB.addEventListener('click', function () {
          okB.disabled = true;
          var bodyReq = { approved: true, analysis: v.analysis || '' };
          if (ansSel.options.length) bodyReq.answerIndex = Number(ansSel.value);
          if (ansTxt.value.trim()) bodyReq.answerText = ansTxt.value.trim();
          API.confirmVariant(vid, bodyReq).then(function (cr) {
            var newBid = cr.bankQuestionId || (cr.item && cr.item.id);
            statePill.className = 'cl-pill ok';
            statePill.textContent = '✓ 已入正式题库';
            if (newBid) { promotedMap[vid] = newBid; cb.setAttribute('data-promoted-bank-id', newBid); }
            cBox.classList.add('hidden');
            okB.disabled = false;
            UI.toast('已人工确认并收入正式题库', 'ok');
          }).catch(function (ex) {
            okB.disabled = false;
            UI.toast('入库失败：' + ((ex && ex.message) || ex), 'err');
          });
        });
        var dropB = mkBtn('不采用并删除', 'btn btn-sm btn-ghost');
        dropB.addEventListener('click', function () {
          dropB.disabled = true;
          API.confirmVariant(vid, { approved: false }).then(function () {
            cb.checked = false; cb.disabled = true;
            card.style.opacity = '.5';
            statePill.className = 'cl-pill muted'; statePill.textContent = '已弃用删除';
            cBox.classList.add('hidden');
            UI.toast('已删除该 AI 变式', 'ok');
          }).catch(function (ex) {
            dropB.disabled = false;
            UI.toast('删除失败：' + ((ex && ex.message) || ex), 'err');
          });
        });
        row2.appendChild(okB); row2.appendChild(dropB);
        cBox.appendChild(row2);

        var btnRow = document.createElement('div'); btnRow.className = 'row'; btnRow.style.marginTop = '8px';
        btnRow.appendChild(mkBtn('核对答案 / 确认入库', 'btn btn-sm', function () { cBox.classList.toggle('hidden'); }));
        card.appendChild(btnRow);
        card.appendChild(cBox);
        resultWrap.appendChild(card);
      });
    }

    function startSelectedVariantPractice() {
      var bankIds = [], varIds = [];
      Array.prototype.forEach.call(resultWrap.querySelectorAll('input[type="checkbox"]:checked'), function (cb) {
        if (cb.hasAttribute('data-var-bank-id')) bankIds.push(cb.getAttribute('data-var-bank-id'));
        else if (cb.hasAttribute('data-var-ai-id')) {
          var vid = cb.getAttribute('data-var-ai-id');
          if (promotedMap[vid]) bankIds.push(promotedMap[vid]);
          else varIds.push(vid);
        }
      });
      if (!bankIds.length && !varIds.length) { UI.toast('请先勾选至少一道要练习的举一反三题目', 'warn'); return; }
      var sb = $('cl-var-start-btn');
      sb.disabled = true; sb.textContent = '正在组卷…';
      API.startVariantPractice({ bankQuestionIds: bankIds, variantIds: varIds }).then(function (quiz) {
        sb.disabled = false; sb.textContent = '📝 用勾选题开始练习';
        varModal.close();
        if (window.CLAssessmentBridge) window.CLAssessmentBridge.launchQuiz(quiz);
      }).catch(function (e) {
        sb.disabled = false; sb.textContent = '📝 用勾选题开始练习';
        UI.toast('变式组卷失败：' + ((e && e.message) || e), 'err');
      });
    }

    if (opts.autoRun !== false && (opts.wrongId || opts.questionId)) runGen();
  }

  /* ============================================================
     3. 受控题库导入与逐题确认弹窗
     ============================================================ */
  var importModal = null;
  function openBankImportModal() {
    if (!importModal) importModal = createModal('cl-bank-import-overlay', '📥 导入题目到题库（受控校验）',
      '借鉴「共享题库由管理员统一确认维护」的设计：导入题默认进入待确认区，不直接参与客观题自动判分；逐题核对标准答案确认后才会进入已校验题库。',
      'cl-modal-wide');
    openModal(importModal);
    var body = importModal.body;
    body.innerHTML = '';

    var fmtTip = document.createElement('div');
    fmtTip.className = 'cl-wrong-extra-panel';
    fmtTip.style.marginTop = '0';
    fmtTip.innerHTML = '<b>文本格式</b>（每题以数字加点开头，选项字母加点，末尾一行写“答案：”与“解析：”）<br>' +
      '<code>1. 下列属于白盒测试方法的是（ ）。</code><br><code>A. 等价类划分　B. 边界值分析　C. 语句覆盖　D. 因果图</code><br><code>答案：C</code><br><code>解析：语句覆盖属于白盒逻辑覆盖方法。</code>';
    body.appendChild(fmtTip);

    var grid = document.createElement('div');
    grid.className = 'cl-field-row';
    grid.style.marginTop = '10px';
    function field(labelText, inputEl) {
      var wrap = document.createElement('div'); wrap.className = 'cl-field';
      var sp = document.createElement('span'); sp.style.fontSize = '12.5px'; sp.style.fontWeight = '700'; sp.textContent = labelText; wrap.appendChild(sp);
      wrap.appendChild(inputEl);
      return wrap;
    }
    var srcIn = document.createElement('input'); srcIn.type = 'text'; srcIn.value = '课程讲义补充题'; srcIn.id = 'cl-bi-source';
    var catSel = document.createElement('select'); catSel.id = 'cl-bi-category';
    ['软件测试', '软件工程'].forEach(function (c) { var o = document.createElement('option'); o.value = c; o.textContent = c; catSel.appendChild(o); });
    grid.appendChild(field('题库来源名称', srcIn));
    grid.appendChild(field('二级分类', catSel));
    body.appendChild(grid);

    var ta = document.createElement('textarea');
    ta.className = 'asm-text-input'; ta.rows = 8; ta.id = 'cl-bi-raw';
    ta.placeholder = '在此粘贴多道题目文本…';
    body.appendChild(ta);

    var bar = document.createElement('div');
    bar.className = 'cl-pack-bar';
    var chkLab = document.createElement('label'); chkLab.className = 'cl-switch-line';
    var chk = document.createElement('input'); chk.type = 'checkbox'; chk.id = 'cl-bi-confirm';
    chkLab.appendChild(chk);
    chkLab.appendChild(document.createTextNode('我已核对全部题目答案，直接标为「已校验」（不勾则按「待确认」导入）'));
    bar.appendChild(chkLab);
    var btns = document.createElement('div'); btns.className = 'row';
    btns.appendChild(mkBtn('填入示例题目', 'btn btn-sm', function () {
      ta.value = '11. 在软件测试中，等价类划分方法主要用于（ ）。\nA. 减少测试用例数量同时保持代表性\nB. 测量代码执行时间\nC. 绘制软件结构图\nD. 统计缺陷密度\n答案：A\n解析：等价类划分将输入域划分为若干等价类，从每类选取代表数据以减少冗余用例。\n\n12. 边界值分析通常关注输入范围的端点及其邻域取值。\nA. 正确\nB. 错误\n答案：A\n解析：大量错误发生在输入或输出范围的边界上，边界值分析专门针对边界设计用例。';
      UI.toast('已填入 2 道示例题（可修改后导入）', 'ok');
    }));
    btns.appendChild(mkBtn('📥 解析并导入题库', 'btn btn-sm btn-primary', doImport, 'cl-bi-submit'));
    bar.appendChild(btns);
    body.appendChild(bar);

    var out = document.createElement('div'); out.id = 'cl-bi-result'; out.style.marginTop = '12px';
    body.appendChild(out);

    // 恢复上次导入批次（支持稍后继续核对）
    try {
      var savedBatch = JSON.parse(localStorage.getItem('classlens.pendingBankBatch') || 'null');
      if (savedBatch && Array.isArray(savedBatch.items) && savedBatch.items.some(function (x) { return !x.verified; })) {
        renderImportResult(out, savedBatch, true);
      }
    } catch (_) {}

    function doImport() {
      var raw = ta.value.trim();
      if (!raw) { UI.toast('请先输入或粘贴题目文本', 'warn'); return; }
      var sb = $('cl-bi-submit');
      sb.disabled = true; sb.textContent = '正在解析导入…';
      API.importBankQuestions({
        sourceName: srcIn.value.trim() || '用户导入题库',
        rawText: raw, confirmAnswers: chk.checked,
        category: catSel.value, difficulty: '入门'
      }).then(function (res) {
        sb.disabled = false; sb.textContent = '📥 解析并导入题库';
        renderImportResult(out, res, false);
        persistPendingBatch(res.items || []);
        window.dispatchEvent(new Event('cl-mode'));
      }).catch(function (e) {
        sb.disabled = false; sb.textContent = '📥 解析并导入题库';
        out.innerHTML = '<div class="notice err">' + esc((e && e.message) || e) + '</div>';
      });
    }
  }

  function persistPendingBatch(items) {
    try {
      var old = JSON.parse(localStorage.getItem('classlens.pendingBankBatch') || '{"items":[]}');
      var map = {};
      (old.items || []).forEach(function (x) { map[x.id] = x; });
      (items || []).forEach(function (x) { map[x.id] = x; });
      var merged = Object.keys(map).map(function (k) { return map[k]; }).slice(-40);
      localStorage.setItem('classlens.pendingBankBatch', JSON.stringify({ items: merged }));
    } catch (_) {}
  }

  function renderImportResult(out, res, fromCache) {
    out.innerHTML = '';
    var sum = document.createElement('div');
    sum.className = 'cl-wrong-extra-panel';
    sum.textContent = (res.message || '题目导入完成') + ' · 共 ' + ((res.items || []).length) + ' 题' + (fromCache ? '（上次导入批次，可继续核对确认）' : '');
    out.appendChild(sum);

    (res.items || []).forEach(function (q, idx) {
      var qid = q.id || q.questionId;
      var card = document.createElement('div');
      card.className = 'cl-variant-item';
      var head = document.createElement('div'); head.className = 'spread';
      head.appendChild(elNode('strong', 'font-size:13.5px', (idx + 1) + '. ' + (q.stem || '')));
      var stPill = document.createElement('span');
      stPill.className = 'cl-pill ' + (q.verified ? 'ok' : 'warn');
      stPill.textContent = q.verified ? '✓ 已校验' : '待确认答案';
      head.appendChild(stPill);
      card.appendChild(head);
      if (q.options && q.options.length) {
        card.appendChild(elNode('div', 'v-opts', q.options.map(function (o, i) { return letterOf(i) + '. ' + o; }).join('　')));
      }
      var initAnsTxt = q.answerText != null ? String(q.answerText) : '';
      if (q.verified) {
        card.appendChild(elNode('div', 'font-size:12px;margin-top:6px;color:var(--cl-fg-success-strong)', '当前标准答案：' + (q.answerIndex != null && q.options && q.options[q.answerIndex] != null ? letterOf(q.answerIndex) + '. ' + q.options[q.answerIndex] : initAnsTxt)));
      } else {
        var box = document.createElement('div'); box.style.marginTop = '8px';
        var r1 = document.createElement('div'); r1.className = 'row';
        var sel = document.createElement('select');
        sel.setAttribute('style', 'padding:5px 8px;border-radius:8px;border:1px solid var(--cl-border-neutral-subtle);background:var(--cl-bg-base-subtle);color:var(--cl-fg-base-default)');
        (q.options || []).forEach(function (o, i) { var op = document.createElement('option'); op.value = i; op.textContent = '标准答案：' + letterOf(i) + '. ' + o; sel.appendChild(op); });
        if (typeof q.answerIndex === 'number' && q.answerIndex >= 0) sel.value = String(q.answerIndex);
        var txt = document.createElement('input');
        txt.type = 'text'; txt.placeholder = '填空/文字答案'; txt.value = initAnsTxt;
        txt.setAttribute('style', 'flex:1;min-width:140px;padding:5px 8px;border-radius:8px;border:1px solid var(--cl-border-neutral-subtle);background:var(--cl-bg-base-subtle);color:var(--cl-fg-base-default)');
        r1.appendChild(sel); r1.appendChild(txt);
        box.appendChild(r1);
        var cb2 = mkBtn('✓ 确认此题标准答案并入库', 'btn btn-sm btn-primary');
        cb2.style.marginTop = '6px';
        cb2.addEventListener('click', function () {
          cb2.disabled = true;
          var payload = { verified: true };
          if (sel.options.length) payload.answerIndex = Number(sel.value);
          if (txt.value.trim()) payload.answerText = txt.value.trim();
          if (!sel.options.length && !txt.value.trim()) {
            UI.toast('请填写该题标准答案后再确认', 'warn'); cb2.disabled = false; return;
          }
          API.confirmBankQuestion(qid, payload).then(function (upd) {
            q.verified = true;
            stPill.className = 'cl-pill ok'; stPill.textContent = '✓ 已确认入题库';
            box.classList.add('hidden');
            persistPendingBatch(res.items || []);
            window.dispatchEvent(new Event('cl-mode'));
            UI.toast('第 ' + (idx + 1) + ' 题已确认入库，可参与自动判分', 'ok');
          }).catch(function (ex) {
            cb2.disabled = false;
            UI.toast('确认失败：' + ((ex && ex.message) || ex), 'err');
          });
        });
        box.appendChild(cb2);
        card.appendChild(box);
      }
      out.appendChild(card);
    });
  }

  /* ============================================================
     4. 今日到期复习台（错题 + 闪卡合并队列）
     ============================================================ */
  var todayModal = null;
  function openTodayModal() {
    if (!todayModal) todayModal = createModal('cl-today-review-overlay', '📅 今日到期复习台（艾宾浩斯 1/2/4/7/15/30 天）',
      '错题与知识闪卡统一排期：到期即出现，完成即记录复习事件并自动排定下轮间隔。', 'cl-modal-wide');
    openModal(todayModal);
    renderTodayModal();
  }

  function renderTodayModal() {
    var body = todayModal.body;
    body.innerHTML = '<p class="cl-hint-text">正在汇总今日到期的错题与闪卡…</p>';
    API.getTodayReview(40).then(function (res) {
      body.innerHTML = '';
      var headBar = document.createElement('div');
      headBar.className = 'cl-pack-bar';
      headBar.appendChild(document.createTextNode(''));
      headBar.firstChild.textContent = '今日待复习：错题 ' + (res.wrongDue || 0) + ' · 闪卡 ' + (res.flashcardDue || 0) + ' · 已完成 ' + (res.completedToday || 0) + ' 次';
      var hbBtns = document.createElement('div'); hbBtns.className = 'row';
      if (res.wrongDue > 0) {
        hbBtns.appendChild(mkBtn('📝 集中重做今日到期错题', 'btn btn-sm btn-primary', function () {
          todayModal.close();
          if (window.CLAssessmentBridge) window.CLAssessmentBridge.startPracticeDirect({ mode: 'due', count: Math.min(20, res.wrongDue || 20) });
        }));
      }
      hbBtns.appendChild(mkBtn('🔄 刷新', 'btn btn-sm', renderTodayModal));
      headBar.appendChild(hbBtns);
      body.appendChild(headBar);

      var items = (res.items || []);
      if (!items.length) {
        var empty = document.createElement('div'); empty.className = 'cl-empty-state'; empty.style.marginTop = '12px';
        empty.appendChild(elNode('div', 'font-size:36px;margin-bottom:8px', '🌤'));
        empty.appendChild(elNode('h3', null, '今日暂无到期复习任务'));
        empty.appendChild(elNode('p', null, '新答错的题目和新产生的闪卡会按复习间隔自动进入未来到期队列。你也可以去课时页「闪卡工坊」主动练习闪卡。'));
        var lnk = mkLink('去测评中心刷题', 'btn btn-sm btn-primary', 'assessment.html');
        lnk.addEventListener('click', function () { todayModal.close(); });
        empty.appendChild(lnk);
        body.appendChild(empty);
        return;
      }

      // 闪卡交互复习区
      var cards = items.filter(function (it) { return it.kind === 'flashcard'; });
      if (cards.length) {
        var fcSec = document.createElement('div');
        fcSec.style.margin = '12px 0';
        var fcState = { idx: 0, flip: false, left: cards.slice() };
        function drawFc() {
          fcSec.innerHTML = '';
          if (!fcState.left.length) {
            fcSec.appendChild(elNode('div', 'cl-wrong-extra-panel', '✓ 本次到期闪卡已全部复习完毕！间隔已重新排定。'));
            return;
          }
          var c = fcState.left[0];
          var cap = elNode('div', 'cl-prog-capsule', '到期闪卡 ' + (fcState.idx + 1) + ' / ' + cards.length + ' · 来自 ' + (c.lessonTitle || '本课学习'));
          fcSec.appendChild(cap);
          var fbox = document.createElement('div'); fbox.className = 'cl-fc-box'; fbox.style.cursor = 'pointer';
          fbox.appendChild(elNode('div', 'cl-fc-tag', fcState.flip ? '答案面' : '问题面'));
          fbox.appendChild(elNode('div', 'cl-fc-text', fcState.flip ? (c.back || '') : (c.front || c.title || '')));
          fbox.appendChild(elNode('div', 'cl-fc-tip', '点击卡片翻面'));
          fbox.addEventListener('click', function () { fcState.flip = !fcState.flip; drawFc(); });
          fcSec.appendChild(fbox);
          var rr = document.createElement('div'); rr.className = 'cl-fc-rates';
          if (!fcState.flip) {
            var fb = mkBtn('翻面看答案', 'btn btn-sm btn-primary', function () { fcState.flip = true; drawFc(); });
            fb.style.gridColumn = '1 / -1'; rr.appendChild(fb);
          } else {
            [[1, '不认识（1天）'], [2, '模糊'], [3, '认识']].forEach(function (kv) {
              rr.appendChild(mkBtn(kv[1], kv[0] === 3 ? 'btn btn-sm btn-primary' : 'btn btn-sm', function () {
                API.reviewFlashcard(c.cardId || c.id, kv[0]).then(function (r) {
                  var up = (r && (r.card || r)) || {};
                  UI.toast('已排期：下次间隔 ' + (up.intervalDays != null ? up.intervalDays : '-') + ' 天', 'ok');
                  fcState.left.shift(); fcState.idx += 1; fcState.flip = false;
                  drawFc();
                }).catch(function (e) { UI.toast('提交失败：' + ((e && e.message) || e), 'err'); });
              }));
            });
          }
          fcSec.appendChild(rr);
        }
        drawFc();
        body.appendChild(fcSec);
      }

      // 到期错题清单（可定位到错题卡）
      var ws = items.filter(function (it) { return it.kind === 'wrong'; });
      if (ws.length) {
        var wSec = document.createElement('div');
        wSec.appendChild(elNode('h3', 'font-size:14px;margin:12px 0 8px', '今日到期错题（点击可定位到错题本卡片）'));
        ws.forEach(function (it) {
          var row = document.createElement('div'); row.className = 'cl-fc-row';
          row.appendChild(elNode('div', null, it.title || it.stem || ''));
          row.appendChild(mkBtn('定位到该错题', 'btn btn-sm', function () {
            todayModal.close();
            if (window.CLAssessmentBridge) window.CLAssessmentBridge.switchTab('wrong', { scroll: true });
            setTimeout(function () {
              var card = document.querySelector('.asm-wrong-card[data-wrong-id="' + (it.wrongId || it.id) + '"]');
              if (card) { card.scrollIntoView({ behavior: 'smooth', block: 'center' }); card.classList.add('cl-flash-highlight'); setTimeout(function () { card.classList.remove('cl-flash-highlight'); }, 2000); }
            }, 400);
          }));
          wSec.appendChild(row);
        });
        body.appendChild(wSec);
      }
    }).catch(function (e) {
      body.innerHTML = '<div class="notice err">读取今日复习队列失败：' + esc((e && e.message) || e) + '</div>';
    });
  }

  function loadTodayBanner() {
    var slot = $('asm-today-banner-slot');
    if (!slot) return;
    API.getTodayReview(1).then(function (res) {
      slot.innerHTML = '';
      var b = document.createElement('div');
      b.className = 'cl-today-banner';
      var left = document.createElement('div');
      left.appendChild(elNode('div', 'font-weight:800;font-size:14px', '📅 今日复习提醒 · 间隔重复（1 / 2 / 4 / 7 / 15 / 30 天）'));
      left.appendChild(elNode('div', 'font-size:12.5px;margin-top:3px',
        '到期错题 ' + (res.wrongDue || 0) + ' 题 · 到期闪卡 ' + (res.flashcardDue || 0) + ' 张 · 今日已复习 ' + (res.completedToday || 0) + ' 次'));
      b.appendChild(left);
      var r = document.createElement('div'); r.className = 'row';
      r.appendChild(mkBtn('打开今日复习台', 'btn btn-sm btn-primary', openTodayModal, 'asm-open-today-btn'));
      b.appendChild(r);
      slot.appendChild(b);
    }).catch(function () { /* 横幅失败不干扰错题主列表 */ });
  }

  /* ============================================================
     5. 第 4 Tab：智能组卷 / A/B 平行卷
     ============================================================ */
  var PS = {
    inited: false, group: [], activeIdx: 0, singlePaper: null, showAns: false, saved: []
  };
  function isPaperView() { return !!(PS.group.length || PS.singlePaper); }

  function renderPaperRoot() {
    var root = $('cl-paper-root');
    if (!root) return;
    if (!PS.inited) { buildPaperSkeleton(root); PS.inited = true; loadSavedPapers(); }
    renderPaperPreview();
  }

  function buildPaperSkeleton(root) {
    root.innerHTML = '';
    var wrap = document.createElement('div');
    wrap.className = 'cl-paper-grid';

    // 左：参数配置
    var cfg = document.createElement('section');
    cfg.className = 'card';
    cfg.style.padding = '18px';
    cfg.innerHTML = '<div class="asm-card-eyebrow">SMART EXAM BUILDER</div>' +
      '<h2 style="margin:4px 0 6px">组卷参数</h2>' +
      '<p class="asm-card-desc">支持知识点均衡抽题、错题/真题混合来源、零重题 A/B 平行卷。试卷保存在服务端可反复作答与打印。</p>';
    var form = document.createElement('div'); form.className = 'cl-form-stack'; form.style.marginTop = '10px';
    function fRow(lbl, elc, hint) {
      var f = document.createElement('div'); f.className = 'cl-field';
      var l = document.createElement('label'); l.textContent = lbl; f.appendChild(l);
      f.appendChild(elc);
      if (hint) { var h = document.createElement('span'); h.className = 'cl-hint-text'; h.textContent = hint; f.appendChild(h); }
      return f;
    }
    var titleIn = document.createElement('input'); titleIn.type = 'text'; titleIn.id = 'cl-pf-title'; titleIn.value = '阶段综合模拟卷';
    var two = document.createElement('div'); two.className = 'cl-field-row';
    var cntIn = document.createElement('input'); cntIn.type = 'number'; cntIn.id = 'cl-pf-count'; cntIn.min = '2'; cntIn.max = '40'; cntIn.value = '8';
    var scIn = document.createElement('input'); scIn.type = 'number'; scIn.id = 'cl-pf-score'; scIn.min = '10'; scIn.max = '300'; scIn.value = '100';
    two.appendChild(fRow('题目数量（2~40）', cntIn));
    two.appendChild(fRow('满分分值（10~300）', scIn));
    var originSel = document.createElement('select'); originSel.id = 'cl-pf-origin';
    [['bank', '已校验题库（标准答案）'], ['mixed', '题库 + 我的错题混合'], ['wrong', '仅我的错题本']].forEach(function (kv) {
      var o = document.createElement('option'); o.value = kv[0]; o.textContent = kv[1]; originSel.appendChild(o);
    });
    var catSel = document.createElement('select'); catSel.id = 'cl-pf-category';
    [['', '全部分类'], ['软件测试', '软件测试'], ['软件工程', '软件工程']].forEach(function (kv) {
      var o = document.createElement('option'); o.value = kv[0]; o.textContent = kv[1]; catSel.appendChild(o);
    });
    var parLab = document.createElement('label'); parLab.className = 'cl-switch-line';
    var parChk = document.createElement('input'); parChk.type = 'checkbox'; parChk.id = 'cl-pf-parallel'; parChk.checked = true;
    parLab.appendChild(parChk);
    parLab.appendChild(document.createTextNode('同时生成零重题 A/B 平行卷'));
    var seedIn = document.createElement('input'); seedIn.type = 'number'; seedIn.id = 'cl-pf-seed'; seedIn.placeholder = '留空则随机';

    form.appendChild(fRow('试卷名称', titleIn));
    form.appendChild(two);
    form.appendChild(fRow('抽题来源', originSel));
    form.appendChild(fRow('科目分类', catSel));
    form.appendChild(parLab);
    form.appendChild(fRow('随机种子（可复现）', seedIn, '填入相同种子与参数可复现同一套卷面'));
    var genB = mkBtn('🗂️ 生成试卷并保存', 'btn btn-primary btn-block', generatePaper, 'cl-pf-generate');
    form.appendChild(genB);
    var resetB = mkBtn('清空当前预览', 'btn btn-sm btn-ghost', function () {
      PS.group = []; PS.singlePaper = null; PS.showAns = false;
      renderPaperPreview();
    });
    form.appendChild(resetB);
    cfg.appendChild(form);
    wrap.appendChild(cfg);

    // 右：预览与历史
    var rightCol = document.createElement('div');
    rightCol.appendChild(buildSavedCard());
    var prevCard = document.createElement('section');
    prevCard.className = 'card';
    prevCard.id = 'cl-paper-preview-card';
    prevCard.style.padding = '18px';
    prevCard.style.marginTop = '14px';
    prevCard.innerHTML = '<div id="cl-paper-preview-body"></div>';
    rightCol.appendChild(prevCard);
    wrap.appendChild(rightCol);
    root.appendChild(wrap);
  }

  function buildSavedCard() {
    var card = document.createElement('section');
    card.className = 'card';
    card.style.padding = '16px 18px';
    card.innerHTML = '<div class="spread"><h3 style="margin:0;font-size:15px">📚 我的历史试卷</h3><button type="button" class="btn btn-sm btn-ghost" id="cl-paper-refresh-saved">刷新列表</button></div>';
    var box = document.createElement('div'); box.id = 'cl-paper-saved-list'; box.style.marginTop = '10px';
    box.appendChild(elNode('p', 'cl-hint-text', '正在读取历史试卷…'));
    card.appendChild(box);
    card.querySelector('#cl-paper-refresh-saved').addEventListener('click', loadSavedPapers);
    return card;
  }

  function loadSavedPapers() {
    var box = $('cl-paper-saved-list');
    API.listPapers(40).then(function (res) {
      PS.saved = (res && res.items) || [];
      if (!box) return;
      box.innerHTML = '';
      if (!PS.saved.length) {
        box.appendChild(elNode('p', 'cl-hint-text', '还没有保存过试卷。在左侧设置题量与分类后点击「生成试卷并保存」即可创建第一份试卷。'));
        return;
      }
      PS.saved.forEach(function (p) {
        var row = document.createElement('div'); row.className = 'cl-fc-row';
        var info = document.createElement('div');
        var lbl = p.groupLabel ? ('[' + p.groupLabel + ' 卷] ') : '';
        info.appendChild(elNode('div', 'font-weight:600;font-size:13px', lbl + (p.title || p.paperId)));
        info.appendChild(elNode('div', 'font-size:11.5px;color:var(--cl-fg-base-subtle)', (p.questionCount != null ? p.questionCount + ' 题' : '') + (p.totalScore != null ? ' · 满分 ' + p.totalScore + ' 分' : '') + ' · ' + String(p.createdAt || '').slice(0, 10)));
        row.appendChild(info);
        var openB = mkBtn('预览', 'btn btn-sm', function () {
          PS.group = []; PS.activeIdx = 0; PS.showAns = false;
          API.getPaper(p.paperId, true).then(function (full) {
            PS.singlePaper = full;
            renderPaperPreview();
            $('cl-paper-preview-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
          }).catch(function (e) { UI.toast('读取试卷失败：' + ((e && e.message) || e), 'err'); });
        });
        row.appendChild(openB);
        box.appendChild(row);
      });
      var pc = $('asm-tab-paper-badge');
      if (pc) pc.textContent = PS.saved.length + ' 份';
    }).catch(function () {
      if (box) box.innerHTML = '<p class="cl-hint-text">历史试卷读取失败（不影响立即组卷，可点「刷新列表」重试）。</p>';
    });
  }

  function generatePaper() {
    var btnEl = $('cl-pf-generate');
    var count = Number($('cl-pf-count').value || 8);
    var score = Number($('cl-pf-score').value || 100);
    if (!(count >= 2 && count <= 40)) { UI.toast('题量需在 2~40 之间', 'warn'); return; }
    if (!(score >= 10 && score <= 300)) { UI.toast('满分需在 10~300 之间', 'warn'); return; }
    var body = {
      title: $('cl-pf-title').value.trim() || '综合模拟卷',
      questionCount: count, totalScore: score,
      parallel: $('cl-pf-parallel').checked,
      originFilter: $('cl-pf-origin').value
    };
    var cat = $('cl-pf-category').value;
    if (cat) body.category = cat;
    var seed = $('cl-pf-seed').value;
    if (seed !== '' && seed != null) body.seed = Number(seed);

    btnEl.disabled = true; btnEl.textContent = '正在均衡抽题组卷…';
    API.assemblePapers(body).then(function (res) {
      var rawList = (res && res.papers) ? res.papers.slice() : ((res && res.items) ? [res] : []);
      if (!rawList.length && res && res.paper) rawList = [res.paper];
      if (!rawList.length) throw new Error('组卷接口未返回试卷数据');
      return Promise.all(rawList.map(function (p) { return API.getPaper(p.paperId, true); })).then(function (fulls) {
        btnEl.disabled = false; btnEl.textContent = '🗂️ 生成试卷并保存';
        PS.group = fulls; PS.activeIdx = 0; PS.singlePaper = null; PS.showAns = false;
        renderPaperPreview();
        loadSavedPapers();
        var warns = (res.warnings || []).concat(rawList.reduce(function (acc, p) { return acc.concat(p.warnings || []); }, []));
        if (warns.length) UI.toast('组卷完成，部分提示：' + String(warns[0]).slice(0, 90), 'warn');
        else UI.toast('组卷成功：已生成并保存 ' + fulls.length + ' 份试卷', 'ok');
      });
    }).catch(function (e) {
      btnEl.disabled = false; btnEl.textContent = '🗂️ 生成试卷并保存';
      UI.toast('组卷失败：' + ((e && e.message) || e), 'err');
      var pb = $('cl-paper-preview-body');
      if (pb) pb.innerHTML = '<div class="notice err">' + esc('组卷未成功：' + ((e && e.message) || e) + '（若抽题来源为错题本，请确认错题本中有足够的已校验客观错题）') + '</div>';
    });
  }

  function currentPaper() {
    if (PS.group.length) return PS.group[PS.activeIdx] || PS.group[0];
    return PS.singlePaper;
  }

  function renderPaperPreview() {
    var box = $('cl-paper-preview-body');
    if (!box) return;
    box.innerHTML = '';
    var p = currentPaper();
    if (!p) {
      box.innerHTML = '<div class="cl-empty-state"><div class="es-icon">🗂️</div><h3>还没有预览试卷</h3><p>左侧设置题量、满分与分类后点击「生成试卷并保存」；开启 A/B 平行卷可同时得到两套知识点分布一致、零重题的试卷。</p></div>';
      return;
    }

    if (PS.group.length > 1) {
      var sw = document.createElement('div'); sw.className = 'cl-paper-switch';
      PS.group.forEach(function (gp, i) {
        var b = mkBtn((gp.groupLabel || (i === 0 ? 'A' : 'B')) + ' 卷', 'btn btn-sm cl-paper-tab-btn' + (i === PS.activeIdx ? ' active' : ''), function () {
          PS.activeIdx = i; renderPaperPreview();
        });
        sw.appendChild(b);
      });
      sw.appendChild(elNode('span', 'cl-pill ok', '平行卷零重题保障'));
      box.appendChild(sw);
    }

    var head = document.createElement('div'); head.className = 'cl-section-head';
    var hl = document.createElement('div');
    hl.appendChild(elNode('div', 'cl-eyebrow', 'PAPER PREVIEW'));
    var h2 = document.createElement('h2'); h2.style.margin = '0';
    h2.textContent = (p.groupLabel ? '[' + p.groupLabel + ' 卷] ' : '') + (p.title || '模拟试卷');
    hl.appendChild(h2);
    hl.appendChild(elNode('div', 'cl-hint-text', '共 ' + (p.questionCount || (p.items || []).length) + ' 题 · 满分 ' + (p.totalScore || 100) + ' 分' + (p.pairGroupId ? (' · 平行组 ' + p.pairGroupId) : '')));
    head.appendChild(hl);
    box.appendChild(head);

    var tools = document.createElement('div'); tools.className = 'row'; tools.style.marginBottom = '12px'; tools.style.flexWrap = 'wrap';
    tools.appendChild(mkBtn('✏️ 在线作答', 'btn btn-sm btn-primary', function () {
      API.startPaperQuiz(p.paperId).then(function (quiz) {
        if (window.CLAssessmentBridge) window.CLAssessmentBridge.launchQuiz(quiz);
      }).catch(function (e) { UI.toast('载入试卷失败：' + ((e && e.message) || e), 'err'); });
    }));
    tools.appendChild(mkBtn('🖨 打印学生卷', 'btn btn-sm', function () {
      API.openPaperPrintWindow(p.paperId, false).catch(function (e) { UI.toast('打开打印页失败：' + ((e && e.message) || e), 'err'); });
    }));
    tools.appendChild(mkBtn('🔑 打印答案解析版', 'btn btn-sm', function () {
      API.openPaperPrintWindow(p.paperId, true).catch(function (e) { UI.toast('打开打印页失败：' + ((e && e.message) || e), 'err'); });
    }));
    tools.appendChild(mkBtn(PS.showAns ? '隐藏参考答案' : '显示参考答案', 'btn btn-sm', function () {
      API.getPaper(p.paperId, !PS.showAns).then(function (full) {
        PS.showAns = !PS.showAns;
        if (PS.group.length) PS.group[PS.activeIdx] = full; else PS.singlePaper = full;
        renderPaperPreview();
      });
    }));
    tools.appendChild(mkBtn('👥 发布为班级任务', 'btn btn-sm', function () { openPublishModal(p); }));
    box.appendChild(tools);

    if (PS.showAns && (p.items || []).some(function (it) { return it.answerIndex != null || it.answerIndices || it.answerText; })) {
      box.appendChild(elNode('div', 'font-size:12px;color:var(--cl-fg-base-subtle);margin-bottom:8px', '教师参考视图：当前展示标准答案与原解析（学生在线作答时答案隐藏）。'));
    }

    (p.items || []).forEach(function (it, idx) {
      var card = document.createElement('div'); card.className = 'cl-paper-item';
      var stem = document.createElement('div'); stem.className = 'pi-stem';
      stem.textContent = (it.number || idx + 1) + '. ' + (it.stem || '');
      card.appendChild(stem);
      var tags = elNode('div', 'font-size:11.5px;color:var(--cl-fg-base-subtle);margin-top:4px',
        (it.typeLabel || it.type || '') + (it.subcategory ? ' · ' + it.subcategory : '') + (it.difficulty ? ' · ' + it.difficulty : '') + ' · ' + (it.score != null ? it.score : 0) + ' 分');
      card.appendChild(tags);
      if (it.options && it.options.length) {
        var opBox = document.createElement('div'); opBox.className = 'pi-opts';
        it.options.forEach(function (o, oi) { opBox.appendChild(elNode('div', null, letterOf(oi) + '. ' + o)); });
        card.appendChild(opBox);
      }
      if (PS.showAns) {
        var ansTxt = '';
        if (Array.isArray(it.answerIndices) && it.answerIndices.length) ansTxt = it.answerIndices.map(letterOf).join('、');
        else if (typeof it.answerIndex === 'number') ansTxt = letterOf(it.answerIndex) + (it.options && it.options[it.answerIndex] ? '（' + it.options[it.answerIndex] + '）' : '');
        else ansTxt = it.answerText || '—';
        var ab = document.createElement('div'); ab.className = 'pi-ans';
        ab.textContent = '答案：' + ansTxt + (it.analysis ? '　解析：' + it.analysis : '');
        card.appendChild(ab);
      }
      box.appendChild(card);
    });
  }

  function openPublishModal(p) {
    var m = createModal('cl-paper-publish-overlay', '👥 发布试卷为班级测评任务', '试卷《' + (p.title || p.paperId) + '》· 发布后将作为带分值的限时任务出现在班级任务列表。', 'cl-modal-lg');
    openModal(m);
    var body = m.body;
    body.innerHTML = '<p class="cl-hint-text">正在加载你可发布任务的班级列表…</p>';
    Promise.resolve().then(function () {
      if (API.isOffline()) throw { message: '离线演示模式无法发布班级任务：请先启动后端服务、登录账号并加入或创建班级。' };
      return API.listClasses();
    }).then(function (res) {
      var items = Array.isArray(res) ? res : ((res && (res.items || res.classes)) || []);
      body.innerHTML = '';
      if (!items.length) {
        var b = document.createElement('div'); b.className = 'cl-wrong-extra-panel';
        b.appendChild(elNode('p', null, '你当前还没有已加入或创建的班级。请前往「班级」页登录并创建班级后，再回来一键发布。'));
        b.appendChild(mkLink('前往班级页 →', 'btn btn-sm btn-primary', 'classes.html'));
        body.appendChild(b);
        return;
      }
      var wrap = document.createElement('div'); wrap.className = 'cl-form-stack';
      function f(l, e) { var w = document.createElement('div'); w.className = 'cl-field'; var lb = document.createElement('span'); lb.style.fontSize = '12.5px'; lb.style.fontWeight = '700'; lb.textContent = l; w.appendChild(lb); w.appendChild(e); return w; }
      var sel = document.createElement('select'); sel.id = 'cl-pub-class';
      items.forEach(function (c) { var o = document.createElement('option'); o.value = c.classId || c.id; o.textContent = (c.name || '班级') + '（' + (c.memberCount != null ? c.memberCount + ' 人' : '已加入') + '）'; sel.appendChild(o); });
      var tIn = document.createElement('input'); tIn.type = 'text'; tIn.id = 'cl-pub-title'; tIn.value = (p.groupLabel ? p.groupLabel + ' 卷 · ' : '') + (p.title || '课堂测验');
      var dIn = document.createElement('textarea'); dIn.id = 'cl-pub-desc'; dIn.rows = 2; dIn.value = '请按时完成本套测试，提交后查看解析与错题收录。';
      wrap.appendChild(f('目标班级', sel));
      wrap.appendChild(f('任务标题', tIn));
      wrap.appendChild(f('任务说明', dIn));
      body.appendChild(wrap);
      var foot = document.createElement('div'); foot.className = 'cl-modal-foot';
      foot.appendChild(elNode('span', 'cl-hint-text', '学生提交后按试卷分值计分，错题自动收录。'));
      foot.appendChild(mkBtn('发布到班级', 'btn btn-primary', function () {
        API.publishPaperToClass(p.paperId, {
          classId: sel.value, title: tIn.value.trim() || p.title || '班级测验', description: dIn.value
        }).then(function (r) {
          body.innerHTML = '';
          var okBox = document.createElement('div'); okBox.className = 'cl-wrong-extra-panel';
          okBox.appendChild(elNode('p', 'font-weight:700', '✓ 已发布成功！' + ((r && r.task && r.task.title) ? '任务名称：' + r.task.title : '')));
          okBox.appendChild(mkLink('去班级页查看任务 →', 'btn btn-sm btn-primary', 'classes.html'));
          body.appendChild(okBox);
          UI.toast('试卷已发布为班级任务', 'ok');
        }).catch(function (e) {
          UI.toast('发布失败：' + ((e && e.message) || e), 'err');
        });
      }, 'cl-pub-submit'));
      body.appendChild(foot);
    }).catch(function (e) {
      body.innerHTML = '';
      var box = document.createElement('div'); box.className = 'cl-wrong-extra-panel';
      box.appendChild(elNode('p', null, (e && e.message) || '班级列表加载失败，请确认已登录账号后重试。'));
      box.appendChild(mkLink('前往班级页登录 / 创建班级 →', 'btn btn-sm btn-primary', 'classes.html'));
      body.appendChild(box);
    });
  }

  /* ============================================================
     初始化与事件绑定
     ============================================================ */
  function init() {
    var dueBtn = $('asm-due-review-btn');
    if (dueBtn) dueBtn.addEventListener('click', openTodayModal);
    var varBtn = $('asm-variants-open-btn');
    if (varBtn) varBtn.addEventListener('click', function () { openVariantModal({ autoRun: false }); });
    var impBtn = $('asm-import-bank-btn');
    if (impBtn) impBtn.addEventListener('click', openBankImportModal);

    window.addEventListener('cl:asm-tab', function (e) {
      var t = e && e.detail && e.detail.tab;
      if (t === 'paper') renderPaperRoot();
      if (t === 'wrong') loadTodayBanner();
    });
    window.addEventListener('cl-mode', function () { loadTodayBanner(); });

    loadTodayBanner();
    if ((location.hash || '').indexOf('paper') >= 0) renderPaperRoot();

    window.CLAssessmentPlus = {
      handleWrongAction: handleWrongAction,
      openVariantModal: openVariantModal,
      openBankImportModal: openBankImportModal,
      openTodayModal: openTodayModal
    };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
