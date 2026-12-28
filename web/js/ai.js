/* 课镜 ClassLens · AI 学伴层（AI 无处不在 v1，2026-12-22）
   课时页：AI 速览卡（自动产出：要点＋关键词＋随堂自测＋下一步）
           ＋ 侧栏 AI 学伴（多轮问答，带课堂原句出处，点引用跳句回听）
           ＋ 提示阶梯（随堂自测答错后逐级求助：第 1 级审题 → 第 2 级排除 → 第 3 级答案＋解析）
   首页：由 index.js 的 refreshAll() 调 CLAi.renderHomeBrief() 渲染 AI 学情简报。
   诚实口径：每个 AI 产出都带 provider 徽章（mock → 演示口径，dashscope → 真实AI）。
   与 lesson.js / loop.js 解耦：通过 window.CLLesson / window.CLLoop 联动既有跳句、计划、自测弹窗。 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var lessonId = CLUI.qs('lessonId') || CLUI.qs('id');

  function badge(provider) {
    var isReal = provider === 'dashscope';
    var isFallback = provider === 'rule-fallback';
    return CLUI.el('span', {
      class: 'provider-badge ' + (isReal ? 'real' : 'mock'),
      text: isReal ? '真实AI' : (isFallback ? '规则兜底' : '演示口径'),
      title: isReal ? 'DashScope qwen-plus 真实生成（已通过事实/证据校验）'
        : (isFallback ? '真模型未通过事实/证据校验，已改用材料原文规则兜底（诚实标注）'
          : '模板化演示生成，非真实模型输出')
    });
  }
  function jumpToSentence(sid) {
    if (!sid) return;
    if (window.CLLesson && CLLesson.showSentence) CLLesson.showSentence(sid);
  }
  function jumpToPage(pno) {
    if (pno == null) return;
    if (window.CLJumpToPage) window.CLJumpToPage(Number(pno));
  }

  /* ================= 课时页：AI 速览卡（自动产出） ================= */
  var briefData = null;
  var briefAutoPlanTried = false;

  function topSentenceIds() {
    var ids = [];
    ((briefData && briefData.points) || []).forEach(function (p) {
      if (p.sentenceId && ids.indexOf(p.sentenceId) < 0) ids.push(p.sentenceId);
    });
    return ids.slice(0, 3);
  }

  function ensurePlan(manual) {
    if (!window.CLLoop) return Promise.resolve(null);
    return CLApi.createPlan(lessonId).then(function (plan) {
      return CLLoop.renderPlan().then(function () {
        if (manual) CLUI.toast('AI 已生成学习计划（' + plan.items.length + ' 项）', 'ok');
        return plan;
      });
    }).catch(function (e) {
      if (manual) CLUI.toast('生成计划失败：' + e.message, 'err');
      return null;
    });
  }

  function handleNextAction(na) {
    if (!na) return;
    if (na.action === 'quiz') {
      if (briefData && briefData.autoQuiz && window.CLLoop) {
        CLLoop.openQuizModal(briefData.autoQuiz);
        return;
      }
      var sids = topSentenceIds();
      if (!sids.length) {
        CLUI.toast('请到转写句旁点［出题］生成练习', 'warn');
        return;
      }
      CLApi.createQuiz(lessonId, { sentenceIds: sids, count: 3 }).then(function (quiz) {
        if (window.CLLoop) CLLoop.openQuizModal(quiz);
      }).catch(function (e) { CLUI.toast('出题失败：' + e.message, 'err'); });
      return;
    }
    if (na.action === 'plan') {
      if (briefData && briefData.planId && window.CLLoop) {
        CLLoop.renderPlan();
        var card = $('plan-card');
        if (card) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
      } else {
        ensurePlan(true);
      }
      return;
    }
    if (na.action === 'chat') {
      var inp = $('ai-chat-input');
      if (inp) {
        inp.scrollIntoView({ behavior: 'smooth', block: 'center' });
        inp.focus();
      }
    }
  }

  function renderBrief(brief) {
    var box = $('ai-brief-card');
    if (!box) return;
    box.hidden = false;
    box.setAttribute('data-provider', brief.provider || 'mock');
    // 学伴与速览同一 provider：首屏就按 brief.provider 校正学伴徽章（避免真模型下先闪「演示口径」）
    if (brief.provider) updateChatBadge(brief.provider);
    box.innerHTML = '';
    box.appendChild(CLUI.el('div', { class: 'spread ai-brief-head' }, [
      CLUI.el('div', { class: 'row' }, [
        CLUI.el('strong', { class: 'ai-brief-label', text: '🤖 AI 速览' }),
        badge(brief.provider || 'mock')
      ]),
      CLUI.el('span', { class: 'muted ai-brief-time', text: '自动生成于 ' + CLUI.fmtDateTime(brief.generatedAt) })
    ]));
    box.appendChild(CLUI.el('p', { class: 'ai-brief-headline', text: brief.headline || '' }));
    var list = CLUI.el('ol', { class: 'ai-brief-points' });
    (brief.points || []).forEach(function (p) {
      var li = CLUI.el('li', { class: 'ai-brief-point' });
      var txtSpan = CLUI.el('span', { text: p.text });
      if (p.quote) txtSpan.title = '原文依据：' + p.quote;
      li.appendChild(txtSpan);
      var tip = p.quote ? '原文：' + p.quote : '';
      if (p.sentenceId) {
        var chip = CLUI.el('button', {
          class: 'ai-cite-chip', type: 'button', 'data-sid': p.sentenceId,
          title: ('跳到原句并回跳音频' + (tip ? '\n' + tip : '')), text: '原句 ' + p.sentenceId
        });
        chip.addEventListener('click', function () { jumpToSentence(p.sentenceId); });
        li.appendChild(chip);
      }
      if (p.pageNo != null) {
        var pchip = CLUI.el('button', {
          class: 'ai-cite-chip', type: 'button', 'data-page-no': String(p.pageNo),
          title: ('跳到第 ' + p.pageNo + ' 页画面与逐页笔记' + (tip ? '\n' + tip : '')),
          text: '画面 p' + p.pageNo
        });
        pchip.addEventListener('click', function () { jumpToPage(p.pageNo); });
        li.appendChild(pchip);
      }
      list.appendChild(li);
    });
    box.appendChild(list);
    var kbox = CLUI.el('div', { class: 'keyword-chips ai-brief-keywords' });
    (brief.keywords || []).forEach(function (k) {
      var chip = CLUI.el('button', {
        class: 'keyword-chip ai-kw-btn', type: 'button', 'data-kw': k,
        title: '用「' + k + '」找资源并生成推荐理由', text: k
      });
      chip.addEventListener('click', function () {
        if (!window.CLLoop) return;
        CLLoop.loadResources([k]).then(function (r) {
          var box2 = $('loop-resources');
          if (box2) box2.scrollIntoView({ behavior: 'smooth', block: 'center' });
          var n = (r && r.items) ? r.items.length : 0;
          if (n > 0) CLUI.toast('已按「' + k + '」推荐 ' + n + ' 条资源（每条带 AI 推荐理由）', 'ok');
          else CLUI.toast('资源池暂无与「' + k + '」直接匹配的资源，可点「查看全部资源」或换个关键词', 'warn');
        }).catch(function (e) { CLUI.toast('资源加载失败：' + e.message, 'err'); });
      });
      kbox.appendChild(chip);
    });
    box.appendChild(kbox);
    var na = brief.nextAction || null;
    if (na) {
      var nextBtn = CLUI.el('button', {
        class: 'btn btn-sm btn-cta', id: 'ai-next-btn', type: 'button',
        'data-action': na.action, text: na.label
      });
      nextBtn.addEventListener('click', function () { handleNextAction(na); });
      box.appendChild(CLUI.el('div', { class: 'ai-next-action' }, [
        CLUI.el('span', { class: 'ai-next-text', text: '下一步：' + na.text }),
        nextBtn
      ]));
    }
  }

  function loadBrief(silent) {
    var box = $('ai-brief-card');
    if (!box) return Promise.resolve(null);
    if (!silent) {
      box.hidden = false;
      box.innerHTML = '';
      box.appendChild(CLUI.el('div', {
        class: 'ai-brief-loading',
        text: '🤖 AI 正在生成速览' + (CLApi.isOffline() ? '（离线演示口径）…' : '…')
      }));
    }
    return CLApi.getLessonBrief(lessonId).then(function (b) {
      briefData = b;
      renderBrief(b);
      if (b.keywords && b.keywords[0]) setChatSuggestions(b.keywords[0]);
      // 零点击自动产出学习计划（在线口径）：brief.planId 为空时静默生成并刷新计划卡
      if (!b.planId && !CLApi.isOffline() && !briefAutoPlanTried) {
        briefAutoPlanTried = true;
        ensurePlan(false).then(function () { if (briefData) loadBrief(true); });
      }
      return b;
    }).catch(function (e) {
      box.hidden = false;
      box.innerHTML = '';
      var retry = CLUI.el('button', { class: 'btn btn-sm', type: 'button', text: '重试' });
      retry.addEventListener('click', function () { loadBrief(false); });
      box.appendChild(CLUI.el('div', { class: 'ai-brief-err' }, [
        CLUI.el('strong', { text: 'AI 速览暂时生成失败' }),
        CLUI.el('span', { class: 'muted', text: '：' + ((e && e.message) || e) + '（转写句、课件页与学习闭环不受影响）' }),
        retry
      ]));
      return null;
    });
  }

  /* ================= 课时页：AI 学伴（多轮问答） ================= */
  var chatHistory = [];   // [{role, content}] 最近 6 轮
  var chatBusy = false;

  function updateChatBadge(provider) {
    var b = $('ai-chat-badge');
    if (!b) return;
    var isReal = provider === 'dashscope';
    var isFallback = provider === 'rule-fallback';
    b.className = 'provider-badge ' + (isReal ? 'real' : 'mock');
    b.textContent = isReal ? '真实AI' : (isFallback ? '规则兜底' : '演示口径');
  }
  function chatScroll() {
    var log = $('ai-chat-log');
    if (log) log.scrollTop = log.scrollHeight;
  }
  function appendUser(text) {
    var log = $('ai-chat-log');
    log.appendChild(CLUI.el('div', { class: 'ai-msg user' }, [
      CLUI.el('div', { class: 'ai-bubble', text: text })
    ]));
    chatScroll();
  }
  function appendTyping() {
    var log = $('ai-chat-log');
    var t = CLUI.el('div', { class: 'ai-msg assistant typing' }, [
      CLUI.el('div', { class: 'ai-bubble muted', text: 'AI 正在结合课堂原句思考…' })
    ]);
    log.appendChild(t);
    chatScroll();
    return t;
  }
  function renderFollowups(list) {
    var box = $('ai-chat-followups');
    if (!box) return;
    box.innerHTML = '';
    (list || []).forEach(function (f) {
      var b = CLUI.el('button', { class: 'ai-followup-chip', type: 'button', text: '↳ ' + f });
      b.addEventListener('click', function () { sendChat(f); });
      box.appendChild(b);
    });
  }
  function setChatSuggestions(kw) {
    if (chatHistory.length) return; // 已开始对话就不覆盖追问建议
    renderFollowups([
      '这节课讲了哪些重点？',
      kw ? ('「' + kw + '」能再展开讲讲吗？') : '这个知识点怎么理解？',
      '这部分最容易踩的坑是什么？'
    ]);
  }
  function appendAssistant(res) {
    var log = $('ai-chat-log');
    var msg = CLUI.el('div', { class: 'ai-msg assistant' });
    msg.appendChild(CLUI.el('div', { class: 'ai-bubble ai-answer', text: res.answer || '' }));
    var details = res.citationDetails || [];
    if (details.length) {
      var cs = CLUI.el('div', { class: 'ai-citations' });
      details.forEach(function (c) {
        var chip = CLUI.el('button', {
          class: 'ai-cite-chip', type: 'button', 'data-sid': c.sentenceId,
          title: '跳到原句并回跳音频：' + c.text,
          text: '原句 ' + c.sentenceId + ' · ' + CLUI.fmtMs(c.startMs)
        });
        chip.addEventListener('click', function () { jumpToSentence(c.sentenceId); });
        cs.appendChild(chip);
      });
      msg.appendChild(cs);
    }
    log.appendChild(msg);
    chatScroll();
    renderFollowups(res.followups || []);
  }
  function appendChatError(e) {
    var log = $('ai-chat-log');
    log.appendChild(CLUI.el('div', { class: 'ai-msg assistant' }, [
      CLUI.el('div', { class: 'ai-bubble ai-err', text: '回答失败：' + ((e && e.message) || e) })
    ]));
    chatScroll();
  }
  function sendChat(text) {
    var q = String(text || '').trim();
    if (!q || chatBusy) return;
    chatBusy = true;
    var inp = $('ai-chat-input');
    if (inp) inp.value = '';
    appendUser(q);
    renderFollowups([]);
    var typing = appendTyping();
    CLApi.askLessonAI(lessonId, q, chatHistory.slice(-6)).then(function (res) {
      typing.remove();
      chatHistory.push({ role: 'user', content: q });
      chatHistory.push({ role: 'assistant', content: res.answer || '' });
      appendAssistant(res);
      updateChatBadge(res.provider);
      chatBusy = false;
    }).catch(function (e) {
      typing.remove();
      appendChatError(e);
      chatBusy = false;
    });
  }
  function initChat() {
    var form = $('ai-chat-form');
    if (!form) return;
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      sendChat($('ai-chat-input').value);
    });
    var log = $('ai-chat-log');
    log.appendChild(CLUI.el('div', { class: 'ai-msg assistant' }, [
      CLUI.el('div', {
        class: 'ai-bubble',
        text: '你好，我是本课的 AI 学伴。可以问我这节课讲了什么、某个概念怎么理解，或让我解释疑点；回答只依据本课时转写与课件，并附原句出处。'
      })
    ]));
    setChatSuggestions(null);
    window.CLLoadBriefAgain = function () { loadBrief(true); };
    setupChatPersistenceUI(log);
  }

  /* ---------- 学伴对话持久化：历史回读 / 沉淀为笔记（可存入我的资料）/ 清空 ---------- */
  function setupChatPersistenceUI(log) {
    if (!lessonId || !$('ai-chat-form') || $('ai-chat-toolbar')) return;
    var toolbar = CLUI.el('div', { class: 'row cl-no-print', id: 'ai-chat-toolbar' });
    toolbar.style.marginBottom = '8px';
    var saveBtn = CLUI.el('button', { class: 'btn btn-sm', type: 'button', id: 'ai-chat-save-note-btn', text: '📒 沉淀问答为笔记' });
    var clearBtn = CLUI.el('button', { class: 'btn btn-sm', type: 'button', id: 'ai-chat-clear-btn', text: '🗑 清空记录' });
    toolbar.appendChild(saveBtn);
    toolbar.appendChild(clearBtn);
    var slot = CLUI.el('div', { id: 'ai-chat-note-slot' });
    log.parentNode.insertBefore(toolbar, log);
    log.parentNode.insertBefore(slot, log.nextSibling);

    if (CLApi.getChatHistory) {
      CLApi.getChatHistory(lessonId).then(function (res) {
        var items = (res && res.items) || [];
        if (!items.length) return;
        log.appendChild(CLUI.el('div', { class: 'muted', style: 'font-size:11px;text-align:center;margin:6px 0', text: '—— 以下为已保存的历史对话（最近 ' + items.length + ' 条）——' }));
        items.slice(-24).forEach(function (it) {
          if (it.role === 'user') {
            appendUser(it.content);
            chatHistory.push({ role: 'user', content: it.content });
          } else {
            appendAssistant({ answer: it.content || '', citationDetails: it.citationDetails || [], followups: [] });
            chatHistory.push({ role: 'assistant', content: it.content || '' });
          }
        });
        chatHistory = chatHistory.slice(-12);
      }).catch(function () { /* 历史拉取失败不阻塞新对话 */ });
    }

    var clearArmed = false, clearTimer = null;
    clearBtn.addEventListener('click', function () {
      if (!clearArmed) {
        clearArmed = true;
        clearBtn.textContent = '⚠ 再点一次确认清空';
        clearTimer = setTimeout(function () { clearArmed = false; clearBtn.textContent = '🗑 清空记录'; }, 4000);
        return;
      }
      clearTimeout(clearTimer);
      clearArmed = false;
      clearBtn.textContent = '🗑 清空记录';
      CLApi.clearChatHistory(lessonId).then(function () {
        log.innerHTML = '';
        chatHistory = [];
        appendAssistant({ answer: '历史对话已清空。接下来可以重新向我提问本课的知识点，我会依据课堂原句作答。', citationDetails: [], followups: ['这节课讲了哪些重点？', '本课有哪些易错点？'] });
        slot.innerHTML = '';
        CLUI.toast('本课问答历史已清空', 'ok');
      }).catch(function (e) { CLUI.toast('清空失败：' + ((e && e.message) || e), 'err'); });
    });

    saveBtn.addEventListener('click', function () {
      saveBtn.disabled = true;
      var oldTxt = saveBtn.textContent;
      saveBtn.textContent = '正在整理笔记…';
      CLApi.saveChatAsNote(lessonId, {}).then(function (note) {
        saveBtn.disabled = false;
        saveBtn.textContent = oldTxt;
        if (!note || !note.noteId) {
          CLUI.toast('本课还没有可沉淀的问答记录，先和学伴聊两句再保存吧', 'warn');
          return;
        }
        slot.innerHTML = '';
        var box = CLUI.el('div', { class: 'cl-wrong-extra-panel', id: 'ai-chat-note-card' });
        box.appendChild(CLUI.el('div', { style: 'font-weight:700;margin-bottom:4px', text: '✓ 已沉淀到笔记本：《' + note.title + '》' }));
        box.appendChild(CLUI.el('div', { class: 'cl-hint-text', text: '笔记已作为独立资产保存在「我的笔记本」，可继续编辑、关联标签，或一键存入资源库「我的资料」。' }));
        var r = CLUI.el('div', { class: 'row' });
        r.style.marginTop = '8px';
        r.appendChild(CLUI.el('a', { class: 'btn btn-sm btn-primary', href: 'notes.html?noteId=' + encodeURIComponent(note.noteId), text: '打开笔记本查看 →' }));
        var pubBtn = CLUI.el('button', { class: 'btn btn-sm', type: 'button', text: '存入我的资料' });
        pubBtn.addEventListener('click', function () {
          pubBtn.disabled = true;
          CLApi.publishUserNote(note.noteId, false).then(function (pr) {
            pubBtn.disabled = false;
            var ok = pr && pr.note && pr.note.resourceId || (pr && pr.resourceId);
            pubBtn.textContent = ok ? '✓ 已存入我的资料' : '已提交';
            if (ok) pubBtn.disabled = true;
            CLUI.toast('已生成 Markdown 文件并存入资源库「我的资料」', 'ok');
          }).catch(function (e) {
            pubBtn.disabled = false;
            CLUI.toast('存入我的资料失败：' + ((e && e.message) || e), 'err');
          });
        });
        r.appendChild(pubBtn);
        box.appendChild(r);
        slot.appendChild(box);
      }).catch(function (e) {
        saveBtn.disabled = false;
        saveBtn.textContent = oldTxt;
        CLUI.toast('沉淀失败：' + ((e && e.message) || e), 'err');
      });
    });
  }

  /* ================= 课时页：提示阶梯（随堂自测 / 结业测试 答错后逐级求助） ================= */
  function decorateQuizResult(box, quiz, result) {
    if (!box || !quiz || !result) return;
    var wrong = (result.perQuestion || []).filter(function (pq) { return !pq.correct; });
    var slot = box.querySelector('#quiz-result-slot');
    if (!slot) return;
    if (wrong.length) {
      var providerBadge = CLUI.el('span', { class: 'provider-badge mock', text: '演示口径' });
      var row = CLUI.el('div', { class: 'hint-provider-row' }, [
        CLUI.el('span', { class: 'muted', text: '答错了？让 AI 一步步提示（不直接给答案，共 3 级）· ' }),
        providerBadge
      ]);
      slot.appendChild(row);
      wrong.forEach(function (pq) {
        var qbox = box.querySelector('.quiz-question[data-question-id="' + pq.questionId + '"]');
        if (!qbox) return;
        var st = { level: 0, busy: false };
        var wrap = CLUI.el('div', { class: 'hint-box', 'data-question-id': pq.questionId });
        var btn = CLUI.el('button', {
          class: 'btn btn-sm hint-btn', type: 'button', 'data-hint': '1',
          text: '💡 求提示（第 1 级：审题方向）'
        });
        var out = CLUI.el('div', { class: 'hint-out' });
        btn.addEventListener('click', function () {
          if (st.busy) return;
          var next = Math.min(3, st.level + 1);
          st.busy = true;
          btn.disabled = true;
          CLApi.getQuizHint(quiz.quizId, pq.questionId, next).then(function (h) {
            st.busy = false;
            st.level = next;
            out.appendChild(CLUI.el('div', {
              class: 'hint-step' + (h.revealAnswer ? ' hint-reveal' : ''), 'data-level': String(h.level)
            }, [
              CLUI.el('span', {
                class: 'hint-level-tag',
                text: h.revealAnswer ? '第 3 级 · 答案＋解析'
                  : ('第 ' + h.level + ' 级 · ' + (h.level === 1 ? '审题方向' : '排除一个错误项'))
              }),
              CLUI.el('span', { class: 'hint-text', text: h.text })
            ]));
            var isMock = h.provider !== 'dashscope';
            providerBadge.className = 'provider-badge ' + (isMock ? 'mock' : 'real');
            providerBadge.textContent = h.provider === 'dashscope' ? '真实AI'
              : (h.provider === 'rule-fallback' ? '规则兜底' : '演示口径');
            if (next < 3) {
              btn.disabled = false;
              btn.setAttribute('data-hint', String(next + 1));
              btn.textContent = '💡 再给一点提示（第 ' + (next + 1) + ' 级：' + (next + 1 === 2 ? '排除一个错误项' : '答案＋解析') + '）';
            } else {
              btn.textContent = '已给出完整解析（第 3 级）';
            }
          }).catch(function (e) {
            st.busy = false;
            btn.disabled = false;
            CLUI.toast('提示获取失败：' + e.message, 'err');
          });
        });
        wrap.appendChild(btn);
        wrap.appendChild(out);
        qbox.appendChild(wrap);
      });
    }
    // 随堂自测提交后：静默刷新 AI 速览卡，让「下一步」建议跟着真实结果变化（答错→重做；全对→看计划）
    if (briefData && lessonId && quiz.quizId === briefData.autoQuizId) loadBrief(true);
  }

  /* ================= 首页：AI 学情简报 ================= */
  function runHomeSuggestion(sug) {
    if (!sug) return;
    if (sug.action === 'resources') {
      var sec = $('resources');
      if (sec) sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }
    if ((sug.action === 'lesson' || sug.action === 'plan' || sug.action === 'quiz') && sug.lessonId) {
      location.href = 'lesson.html?lessonId=' + encodeURIComponent(sug.lessonId);
      return;
    }
    location.href = 'record.html';
  }

  function renderHomeBrief() {
    var box = $('ai-home-brief');
    if (!box) return Promise.resolve(null);
    return CLApi.getHomeBrief().then(function (b) {
      box.hidden = false;
      box.setAttribute('data-provider', b.provider || 'mock');
      box.innerHTML = '';
      box.appendChild(CLUI.el('div', { class: 'spread ai-home-head' }, [
        CLUI.el('div', { class: 'row' }, [
          CLUI.el('strong', { text: '🤖 AI 学情简报' }),
          badge(b.provider || 'mock')
        ]),
        CLUI.el('span', { class: 'muted', text: '基于你的真实学习记录 · ' + CLUI.fmtDateTime(b.generatedAt) })
      ]));
      box.appendChild(CLUI.el('p', { class: 'ai-home-headline', text: b.headline || '' }));
      var ul = CLUI.el('ul', { class: 'ai-home-points' });
      (b.points || []).forEach(function (p) { ul.appendChild(CLUI.el('li', { text: p })); });
      box.appendChild(ul);
      var sug = b.suggestion;
      if (sug) {
        var btn = CLUI.el('button', { class: 'btn btn-sm btn-cta', id: 'ai-home-next-btn', type: 'button', text: sug.label });
        btn.addEventListener('click', function () { runHomeSuggestion(sug); });
        box.appendChild(CLUI.el('div', { class: 'ai-next-action' }, [
          CLUI.el('span', { class: 'ai-next-text', text: '建议：' + sug.text }),
          btn
        ]));
      }
      return b;
    }).catch(function (e) {
      box.hidden = false;
      box.innerHTML = '';
      var retry = CLUI.el('button', { class: 'btn btn-sm', type: 'button', text: '重试' });
      retry.addEventListener('click', function () { renderHomeBrief(); });
      box.appendChild(CLUI.el('div', { class: 'ai-brief-err' }, [
        CLUI.el('strong', { text: 'AI 学情简报暂时生成失败' }),
        CLUI.el('span', { class: 'muted', text: '：' + ((e && e.message) || e) }),
        retry
      ]));
      return null;
    });
  }

  /* ================= 启动 ================= */
  if (lessonId && $('ai-brief-card')) {
    initChat();
    loadBrief(false);
  }

  window.CLAi = {
    renderHomeBrief: renderHomeBrief,
    decorateQuizResult: decorateQuizResult,
    loadBrief: loadBrief
  };
})();