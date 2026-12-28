/* 课镜 ClassLens · 课时页「生成 PPT」辅助能力（契约 v0.4.0-draft：视频→PPT / 语音要点 PPT）
   与 lesson.js / loop.js 解耦：独立按钮 + 模态 + deck-card 历史区，不侵入笔记主链。
   诚实徽章：mock provider → "演示口径"横幅；还原帧卡 → "画面帧·非可编辑原 PPT"；ocrConfidence<0.6 标黄。
   错误态：409 NO_RESULT 提示先完成转写；422 NO_VISUAL_SLIDES 诚实空态并引导改选语音要点；502 显示 code 不假成功。 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var lessonId = CLUI.qs('lessonId');
  if (!lessonId) return;
  var LOW = CLApi.LOW_CONFIDENCE;
  var R = null;
  var pollTimer = null;
  var pollToken = 0; // 关闭模态 / 重新生成时作废旧轮询

  var MODE_OPTIONS = [
    { value: 'fusion', label: '融合（画面＋语音）', desc: '画面还原页＋语音要点页；无画面帧时诚实降级为语音要点' },
    { value: 'visual-recover', label: '画面还原', desc: '仅从画面帧生成；无帧时返回诚实空态（422 NO_VISUAL_SLIDES）' },
    { value: 'transcript-keypoints', label: '语音要点', desc: '仅从转写生成要点页，无需画面帧' }
  ];
  var LAYOUT_TEXT = {
    cover: '封面', toc: '目录', section: '章节', keypoints: '语音要点',
    board: '板书还原', visual: '画面还原', end: '结束'
  };
  var BADGE_TEXT = {
    'mock-outline': '演示口径大纲',
    'mock-ocr': '演示口径 OCR',
    'raster-not-editable': '画面帧·非可编辑原 PPT',
    'degraded-no-visual': '无画面·已降级语音要点',
    'low-confidence': '低置信 OCR'
  };
  var STATUS_TEXT = { queued: '排队中', building: '正在生成大纲', done: '已完成', failed: '失败' };

  function absUrl(u) {
    if (!u) return '';
    if (/^(https?:|data:|blob:)/.test(u)) return u;
    return CLApi.state.base + u;
  }
  function modeText(m) { return (CLApi.DECK_MODE_TEXT || {})[m] || m; }
  function hasVisual() { return !!(R && R.sourceKind === 'video' && (R.visualPages || []).length); }

  /* ---------- 模态 ---------- */
  function closeModal() {
    pollToken++;
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
    $('deck-modal-slot').innerHTML = '';
  }

  function openDeckModal() {
    var slot = $('deck-modal-slot');
    slot.innerHTML = '';
    var box = CLUI.el('div', { class: 'modal-box deck-box', role: 'dialog', 'aria-label': '生成 PPT' });
    box.appendChild(CLUI.el('div', { class: 'spread' }, [
      CLUI.el('h2', { style: 'margin:0', text: '生成 PPT（辅助功能）' }),
      CLUI.el('button', { class: 'btn btn-sm', id: 'deck-close', text: '关闭', onclick: closeModal })
    ]));
    box.appendChild(CLUI.el('p', {
      class: 'muted',
      text: '从本课转写' + (hasVisual() ? '与画面帧' : '') + '生成大纲预览与 .pptx 下载；独立辅助能力，不侵入笔记主链。'
    }));

    // 模式三选（fusion 默认）
    var modeWrap = CLUI.el('div', { class: 'deck-modes', role: 'radiogroup', 'aria-label': '生成模式' });
    MODE_OPTIONS.forEach(function (opt, i) {
      var radio = CLUI.el('input', {
        type: 'radio', name: 'deck-mode', value: opt.value,
        id: 'deck-mode-' + opt.value, 'data-testid': 'deck-mode-' + opt.value
      });
      if (i === 0) radio.checked = true;
      modeWrap.appendChild(CLUI.el('label', { class: 'deck-mode-option', for: radio.id }, [
        radio,
        CLUI.el('span', {}, [
          CLUI.el('strong', { text: opt.label }),
          CLUI.el('span', { class: 'muted deck-mode-desc', text: opt.desc })
        ])
      ]));
    });
    box.appendChild(modeWrap);

    // 云端同意（未勾仅演示口径）
    var consent = CLUI.el('input', { type: 'checkbox', id: 'deck-consent', 'data-testid': 'deck-consent' });
    box.appendChild(CLUI.el('label', { class: 'deck-consent-label', for: 'deck-consent' }, [
      consent,
      CLUI.el('span', { text: '同意第三方云 OCR / 大纲生成（未勾选仅演示口径，不调用云端）' })
    ]));

    var startBtn = CLUI.el('button', { class: 'btn btn-primary', id: 'deck-start', 'data-testid': 'deck-start', text: '开始生成' });
    box.appendChild(startBtn);

    // 进度态（2s 轮询 GET /decks/{id}）
    box.appendChild(CLUI.el('div', { id: 'deck-progress', class: 'hidden' }, [
      CLUI.el('div', { class: 'progress-track' }, [CLUI.el('div', { id: 'deck-progress-fill', class: 'progress-fill' })]),
      CLUI.el('div', { id: 'deck-stage', class: 'muted', text: '排队中…' })
    ]));

    // 错误态
    var switchBtn = CLUI.el('button', {
      class: 'btn btn-sm hidden', id: 'deck-switch-keypoints', 'data-testid': 'deck-switch-keypoints',
      text: '改选语音要点模式并重试'
    });
    var errBox = CLUI.el('div', { id: 'deck-error', class: 'notice err hidden', 'data-testid': 'deck-error' }, [
      CLUI.el('div', { id: 'deck-error-text' }),
      switchBtn
    ]);
    box.appendChild(errBox);

    // 预览：badges 行 + mock 横幅 + slide 卡 + 下载
    var dl = CLUI.el('a', {
      class: 'btn btn-primary', id: 'deck-download', 'data-testid': 'deck-download',
      text: '下载 .pptx', href: '#'
    });
    dl.addEventListener('click', function (e) {
      if (CLApi.isOffline()) {
        e.preventDefault();
        CLUI.toast('离线演示模式不生成真实 .pptx 文件；连接后端后可下载（当前链接为契约形状）', 'warn', 6000);
      }
    });
    box.appendChild(CLUI.el('div', { id: 'deck-preview', class: 'hidden' }, [
      CLUI.el('div', {
        id: 'deck-mock-banner', class: 'notice warn hidden', 'data-testid': 'deck-mock-banner',
        text: '演示口径：当前大纲 / OCR / 帧图为本地或 mock 生成，不代表真实云端结果。'
      }),
      CLUI.el('div', { id: 'deck-badges', class: 'deck-badges', 'data-testid': 'deck-badges' }),
      CLUI.el('div', { id: 'deck-meta', class: 'muted' }),
      CLUI.el('div', { id: 'deck-slides', 'data-testid': 'deck-slides' }),
      dl,
      CLUI.el('div', {
        id: 'deck-offline-note', class: 'muted hidden',
        text: '离线演示：下载链接为契约形状（/api/v1/decks/{id}/pptx），无真实文件。'
      })
    ]));

    startBtn.addEventListener('click', startGeneration);
    switchBtn.addEventListener('click', function () {
      var radio = box.querySelector('input[name="deck-mode"][value="transcript-keypoints"]');
      if (radio) radio.checked = true;
      startGeneration();
    });

    slot.appendChild(CLUI.el('div', { class: 'modal-overlay', id: 'deck-modal' }, [box]));
  }

  function selectedMode() {
    var el = document.querySelector('#deck-modal input[name="deck-mode"]:checked');
    return el ? el.value : 'fusion';
  }

  function startGeneration() {
    var mode = selectedMode();
    var consent = $('deck-consent').checked;
    $('deck-error').classList.add('hidden');
    $('deck-preview').classList.add('hidden');
    $('deck-progress').classList.remove('hidden');
    $('deck-progress-fill').style.width = '8%';
    $('deck-stage').textContent = '创建 PPT 任务…（POST /lessons/' + lessonId + '/deck）';
    $('deck-start').disabled = true;
    CLApi.createDeck(lessonId, { mode: mode, options: { consentCloud: consent } }).then(function (deck) {
      pollDeck(deck.deckId);
    }).catch(function (e) {
      $('deck-start').disabled = false;
      showDeckError(e);
    });
  }

  function showDeckError(e) {
    $('deck-progress').classList.add('hidden');
    $('deck-error').classList.remove('hidden');
    var code = e && e.code;
    var msg;
    if (e && e.status === 409 && code === 'NO_RESULT') {
      msg = '该课时还没有完成的转写结果（409 NO_RESULT）。请先完成录音 / 视频处理，再生成 PPT。';
      $('deck-switch-keypoints').classList.add('hidden');
    } else if (e && e.status === 422 && code === 'NO_VISUAL_SLIDES') {
      msg = '该课时没有可用画面帧，无法画面还原（422 NO_VISUAL_SLIDES）。这是诚实空态：可改选「语音要点」模式，仅从转写生成。';
      $('deck-switch-keypoints').classList.remove('hidden');
    } else if (e && e.status === 502) {
      msg = '上游生成失败（HTTP 502' + (code ? ' · code=' + code : '') + '）：' + ((e && e.message) || '未知错误') + '。不假装成功，请稍后重试或更换模式。';
      $('deck-switch-keypoints').classList.add('hidden');
    } else {
      msg = '生成失败' + (e && e.status ? '（HTTP ' + e.status + (code ? ' · code=' + code : '') + '）' : (code ? '（code=' + code + '）' : '')) + '：' + ((e && e.message) || e);
      $('deck-switch-keypoints').classList.add('hidden');
    }
    $('deck-error-text').textContent = msg;
  }

  function pollDeck(deckId) {
    var token = ++pollToken;
    var tick = function () {
      if (token !== pollToken) return; // 模态已关闭 / 已有新任务
      CLApi.getDeck(deckId).then(function (deck) {
        if (token !== pollToken) return;
        var pct = deck.status === 'done' ? 100 : deck.status === 'building' ? 55 : 15;
        $('deck-progress-fill').style.width = pct + '%';
        $('deck-stage').textContent = (STATUS_TEXT[deck.status] || deck.status) + '…（GET /decks/' + deckId + '，每 2 秒轮询）';
        if (deck.status === 'done') {
          $('deck-start').disabled = false;
          renderPreview(deck);
          renderHistory();
        } else if (deck.status === 'failed') {
          $('deck-start').disabled = false;
          showDeckError({
            code: (deck.error && deck.error.code) || 'DECK_FAILED',
            message: (deck.error && deck.error.message) || 'PPT 生成失败'
          });
        } else {
          pollTimer = setTimeout(tick, 2000); // 每 2 秒轮询
        }
      }).catch(function (e) {
        if (token !== pollToken) return;
        $('deck-start').disabled = false;
        showDeckError(e);
      });
    };
    tick();
  }

  /* ---------- 预览渲染 ---------- */
  var DECK_MARKS = ['①', '②', '③', '④'];
  /** 四段式讲解：按行断行，①②③④ 彩色粗体前缀（保留 .deck-expl 选择器）。 */
  function buildDeckExpl(text, className) {
    var p = CLUI.el('p', { class: className });
    var rawLines = String(text || '').split(/\n+/).map(function (x) { return x.trim(); })
      .filter(function (x) { return x.length; });
    var lines = [];
    rawLines.forEach(function (ln) {
      ln.split(/(?=[①②③④])/).forEach(function (seg) {
        seg = seg.trim();
        if (seg) lines.push(seg);
      });
    });
    if (!lines.length) { p.textContent = String(text || ''); return p; }
    lines.forEach(function (ln, i) {
      if (i) p.appendChild(document.createElement('br'));
      var m = ln.match(/^([①②③④])\s*([^：:]{1,10})[：:]\s*(.*)$/);
      if (m) {
        p.appendChild(CLUI.el('span', {
          class: 'expl-mark expl-mark-' + DECK_MARKS.indexOf(m[1]),
          text: m[1] + ' ' + m[2] + '：'
        }));
        p.appendChild(document.createTextNode(' ' + m[3]));
      } else {
        p.appendChild(document.createTextNode(ln));
      }
    });
    return p;
  }
  function renderSlideCard(s) {
    var low = s.ocrConfidence != null && s.ocrConfidence < LOW;
    var isVisual = s.layout === 'visual' || s.layout === 'board';
    var isContent = isVisual || s.layout === 'section' || s.layout === 'keypoints';
    var kids = [];
    var title = s.title || s.knowledgePoint || '';
    kids.push(CLUI.el('div', { class: 'deck-slide-head' }, [
      CLUI.el('span', { class: 'badge deck-layout-badge', 'data-layout-badge': s.layout, text: LAYOUT_TEXT[s.layout] || s.layout }),
      s.pageNo != null ? CLUI.el('span', { class: 'badge deck-page-pill', text: 'P' + s.pageNo }) : null,
      s.timeLabel ? CLUI.el('span', { class: 'deck-time muted mono', text: s.timeLabel }) : null
    ]));
    kids.push(CLUI.el('strong', { class: 'deck-slide-title', title: title, text: title }));
    if (s.layout === 'cover') {
      if ((s.chips || []).length) {
        kids.push(CLUI.el('div', { class: 'deck-chips' }, s.chips.map(function (c) {
          return CLUI.el('span', { class: 'badge deck-chip', text: c });
        })));
      }
      if (s.topicLine) kids.push(CLUI.el('p', { class: 'deck-topic', text: s.topicLine }));
      if (s.subtitle) kids.push(CLUI.el('p', { class: 'deck-subtitle muted', text: s.subtitle }));
    }
    if (s.layout === 'toc' && s.tocTotal) {
      kids.push(CLUI.el('div', { class: 'deck-toc-meta muted', text: '共 ' + s.tocTotal + ' 个知识点（按知识点聚合去重）' }));
    }
    if (s.layout === 'end' && (s.endItems || []).length) {
      kids.push(CLUI.el('div', { class: 'deck-end-grid' }, s.endItems.slice(0, 6).map(function (it, i) {
        return CLUI.el('div', { class: 'deck-end-card' }, [
          CLUI.el('span', { class: 'deck-end-no', text: String(i + 1).padStart(2, '0') }),
          CLUI.el('strong', { class: 'deck-end-title', text: it.title || '' }),
          it.hint ? CLUI.el('span', { class: 'deck-end-hint', text: '考点：' + it.hint }) : null
        ]);
      })));
    }
    if (s.frameUrl) {
      kids.push(CLUI.el('div', { class: 'deck-frame-wrap' }, [
        CLUI.el('img', { class: 'deck-frame', src: absUrl(s.frameUrl), alt: '画面帧 ' + (s.slideId || ''), loading: 'lazy' }),
        s.cropped ? CLUI.el('span', { class: 'badge deck-crop-flag', text: '已裁切无关区域' }) : null
      ]));
    }
    // 讲解：讲清本页对应哪个知识点（PPT 不是只有图片）
    if (s.explanation) {
      kids.push(buildDeckExpl(s.explanation, 'deck-expl'));
    }
    if (s.deepDive) {
      kids.push(CLUI.el('div', { class: 'deck-deep' }, [
        CLUI.el('div', { class: 'deck-block-label', text: '知识扩展' }),
        CLUI.el('p', { class: 'deck-deep-text', text: s.deepDive })
      ]));
    }
    if ((s.pitfalls || []).length) {
      kids.push(CLUI.el('div', { class: 'deck-pitfalls' }, [
        CLUI.el('div', { class: 'deck-block-label', text: '易错提醒' })
      ].concat(s.pitfalls.slice(0, 2).map(function (t) {
        return CLUI.el('p', { class: 'deck-pitfall-text', text: '⚠ ' + t });
      }))));
    }
    if ((s.bullets || []).length && !(s.layout === 'end' && (s.endItems || []).length)) {
      if (isContent && (s.explanation || s.deepDive)) {
        kids.push(CLUI.el('div', { class: 'deck-block-label', text: '讲解要点' }));
      }
      kids.push(CLUI.el('ul', { class: 'deck-bullets' }, s.bullets.map(function (b) { return CLUI.el('li', { text: b }); })));
    }
    if (s.frameUrl || s.ocrConfidence != null || s.cropped) {
      var tagRow = CLUI.el('div', { class: 'deck-tag-row' });
      if (s.frameUrl) tagRow.appendChild(CLUI.el('span', { class: 'badge', text: '画面帧·非可编辑原 PPT' }));
      if (s.cropped) tagRow.appendChild(CLUI.el('span', { class: 'badge', text: '已裁切教学主区域' }));
      if (s.ocrConfidence != null) {
        tagRow.appendChild(CLUI.el('span', {
          class: 'badge' + (low ? ' badge-low' : ''),
          text: 'OCR 置信度 ' + Number(s.ocrConfidence).toFixed(2) + (low ? '（低置信，需人工确认）' : '')
        }));
      }
      kids.push(tagRow);
    }
    if (s.ocrText) {
      kids.push(CLUI.el('details', { class: 'deck-ocr' }, [
        CLUI.el('summary', { text: '画面原文（OCR）' }),
        CLUI.el('pre', { class: 'deck-ocr-text', text: s.ocrText })
      ]));
    }
    if ((s.notes || []).length) {
      kids.push(CLUI.el('div', { class: 'deck-notes' }, s.notes.map(function (n) {
        return CLUI.el('span', { class: 'deck-note', 'data-at-ms': n.atMs, text: '[' + CLUI.fmtMs(n.atMs) + '] ' + n.text });
      })));
    }
    return CLUI.el('div', { class: 'deck-slide' + (low ? ' low-conf' : ''), 'data-slide-id': s.slideId, 'data-layout': s.layout }, kids);
  }

  function renderPreview(deck) {
    $('deck-progress').classList.add('hidden');
    $('deck-preview').classList.remove('hidden');
    var isMock = deck.provider === 'mock' || CLApi.isOffline();
    $('deck-mock-banner').classList.toggle('hidden', !isMock);
    var badges = $('deck-badges');
    badges.innerHTML = '';
    (deck.badges || []).forEach(function (b) {
      badges.appendChild(CLUI.el('span', {
        class: 'badge' + (b === 'low-confidence' ? ' badge-low' : ''),
        'data-badge': b, text: BADGE_TEXT[b] || b
      }));
    });
    var slides = (deck.outline && deck.outline.slides) || [];
    $('deck-meta').textContent = '模式：' + modeText(deck.mode) + ' · 幻灯 ' + (deck.slideCount || slides.length) +
      ' 页 · provider：' + (isMock ? 'mock（演示口径）' : deck.provider);
    var wrap = $('deck-slides');
    wrap.innerHTML = '';
    slides.forEach(function (s) { wrap.appendChild(renderSlideCard(s)); });
    var dl = $('deck-download');
    dl.href = absUrl(deck.pptxUrl);
    dl.setAttribute('data-deck-id', deck.deckId);
    $('deck-offline-note').classList.toggle('hidden', !CLApi.isOffline());
  }

  /* ---------- 历史 deck（轻量计数 + 行） ---------- */
  function renderHistory() {
    CLApi.listDecks(lessonId).then(function (res) {
      var items = (res && res.items) || [];
      var badge = $('deck-count-badge');
      badge.textContent = '已生成 ' + items.length + ' 份 PPT';
      badge.classList.toggle('hidden', items.length === 0);
      var wrap = $('deck-history');
      wrap.innerHTML = '';
      if (!items.length) {
        wrap.appendChild(CLUI.el('p', { class: 'loop-empty', text: '尚未生成 PPT。点右上［生成 PPT］开始（辅助功能，不影响笔记）。' }));
        return;
      }
      items.forEach(function (d) {
        var row = CLUI.el('div', { class: 'deck-history-row', 'data-deck-id': d.deckId }, [
          CLUI.el('span', { class: 'badge', text: modeText(d.mode) }),
          CLUI.el('span', { class: 'muted', text: STATUS_TEXT[d.status] || d.status }),
          CLUI.el('span', { class: 'muted mono', text: CLUI.fmtDateTime(d.createdAt) }),
          d.provider === 'mock' ? CLUI.el('span', { class: 'provider-badge mock', text: '演示口径' }) : null
        ]);
        if (d.status === 'done' && d.pptxUrl) {
          var a = CLUI.el('a', { class: 'btn btn-sm', href: absUrl(d.pptxUrl), text: '下载 .pptx' });
          a.addEventListener('click', function (e) {
            if (CLApi.isOffline()) {
              e.preventDefault();
              CLUI.toast('离线演示模式不生成真实 .pptx 文件', 'warn');
            }
          });
          row.appendChild(a);
        }
        wrap.appendChild(row);
      });
    }).catch(function () { /* 历史为轻量辅助，失败不影响主链 */ });
  }

  /* ---------- 视频课时：画面帧参考卡（还原页卡诚实标注） ---------- */
  function renderVisualFrames() {
    if (!R || R.sourceKind !== 'video') return;
    var vps = R.visualPages || [];
    var sub = $('lesson-sub');
    if (sub && vps.length) sub.textContent += ' · 视频画面帧 ' + vps.length + ' 张';
    if (!vps.length) return;
    var col = $('pages-col');
    if (!col || $('visual-pages-card')) return;
    var card = CLUI.el('div', { class: 'card', id: 'visual-pages-card' }, [
      CLUI.el('h2', { text: '全部画面帧（还原参考）' }),
      CLUI.el('p', { class: 'muted', text: '画面帧·非可编辑原 PPT；OCR 为识别文本，低置信（<0.6）标黄。页卡缩略图可点开大图；点右上［生成 PPT］可从这些帧生成带讲解的 PPT。' })
    ]);
    var list = CLUI.el('div', { id: 'visual-pages-list' });
    vps.forEach(function (vp) {
      var low = vp.ocrConfidence != null && vp.ocrConfidence < LOW;
      list.appendChild(CLUI.el('div', { class: 'visual-frame-card' + (low ? ' low-conf' : ''), 'data-page-id': vp.pageId }, [
        CLUI.el('div', { class: 'spread' }, [
          CLUI.el('span', { class: 'badge', text: vp.kind === 'board' ? '板书帧' : '幻灯帧' }),
          CLUI.el('span', { class: 'muted mono', text: CLUI.fmtMs(vp.t0Ms) + ' – ' + CLUI.fmtMs(vp.t1Ms) })
        ]),
        CLUI.el('img', { class: 'deck-frame', src: absUrl(vp.frameUrl), alt: '画面帧 ' + vp.pageId, loading: 'lazy' }),
        CLUI.el('div', {}, [
          CLUI.el('span', { class: 'badge', text: '画面帧·非可编辑原 PPT' }),
          vp.ocrConfidence != null ? CLUI.el('span', {
            class: 'badge' + (low ? ' badge-low' : ''),
            text: 'OCR 置信度 ' + Number(vp.ocrConfidence).toFixed(2)
          }) : null
        ]),
        vp.ocrText ? CLUI.el('details', { class: 'deck-ocr' }, [
          CLUI.el('summary', { text: 'OCR 原文' }),
          CLUI.el('pre', { class: 'deck-ocr-text', text: vp.ocrText })
        ]) : null
      ]));
    });
    card.appendChild(list);
    col.insertBefore(card, $('extensions-card') || null);
  }

  /* ---------- 启动 ---------- */
  $('deck-open-btn').addEventListener('click', openDeckModal);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && $('deck-modal')) closeModal();
  });
  CLApi.getLessonResult(lessonId).then(function (r) {
    R = r;
    renderVisualFrames();
    renderHistory();
  }).catch(function () { /* 加载失败由 lesson.js 提示 */ });
})();