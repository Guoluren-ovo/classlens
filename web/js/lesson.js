/* 课镜 ClassLens · 课时笔记页逻辑
 * 双栏：左课件页（要点+引用+原话），右转写句（点句回跳音频）。
 * 回跳一律优先 IndexedDB 本地副本（服务端音频即焚不影响回跳）。
 * 低置信（<0.6）标黄；页锚标记（页/gap/回翻）；纠错 PATCH；疑点清单；可信度报告卡；学习曲线 canvas。
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var LOW = 0.6;
  var EXT_KIND = { board: '板书推导', digression: '拓展/跑题', other: '其他' };
  CLUI.initBanner();

  var lessonId = CLUI.qs('lessonId') || CLUI.qs('id');
  if (!lessonId) {
    $('load-error').textContent = '缺少 lessonId 参数。请从首页或录音页进入。';
    $('load-error').classList.remove('hidden');
    return;
  }
  $('lesson-id-label').textContent = lessonId;

  var R = null;                 // LessonResult
  var sentById = {};
  var audio = $('audio-el');
  var audioReady = false, audioUrl = null, pendingSeek = null, activeSid = null;
  var lastStats = null;
  var NOTE_VIEW = null;         // study-notes 响应 {provider, generatedAt, items}
  var NOTE_BY_PAGE = {};        // pageNo → {knowledgePoint, explanation, keyPoints, source}
  var SELECTED_PAGE_NO = null;  // master-detail：当前详情页（课件页·笔记要点）
  var PAGE_UI = null;           // {selectPage(pageNo, opts), step(delta)}，由 renderPages 注入

  /* ================= 音频 ================= */
  function setAudioSrc(url, label) {
    if (audioUrl && audioUrl.slice(0, 5) === 'blob:') URL.revokeObjectURL(audioUrl);
    audioUrl = url;
    audio.src = url;
    audio.load();
    $('audio-source-label').textContent = label;
  }
  function audioUnavailable(msg) {
    audioReady = false;
    $('play-btn').disabled = true;
    $('seek-range').disabled = true;
    $('import-local-btn').classList.remove('hidden');
    $('audio-source-label').textContent = msg;
  }
  function setupAudio() {
    CLIDB.getAudio(lessonId).then(function (rec) {
      if (rec && rec.blob) {
        audioReady = true;
        $('play-btn').disabled = false;
        $('seek-range').disabled = false;
        $('import-local-btn').classList.add('hidden');
        setAudioSrc(URL.createObjectURL(rec.blob),
          '音频来源：本机 IndexedDB 副本（' + rec.filename + '）· 服务端即焚不影响回跳');
      } else if (!CLApi.isOffline() && R && R.audioPolicy && R.audioPolicy.retention === 'keep' && !R.audioPolicy.serverDeletedAt) {
        audioReady = true;
        $('play-btn').disabled = false;
        $('seek-range').disabled = false;
        setAudioSrc(CLApi.state.base + '/api/v1/media/' + encodeURIComponent(lessonId) + '/audio',
          '音频来源：服务端流式（keep 模式）');
      } else {
        audioUnavailable('无本地音频副本，回跳不可用 · 跨设备需重新导入音频（已知限制）');
      }
    }).catch(function () {
      audioUnavailable('IndexedDB 不可用，无法读取本地音频副本');
    });
  }

  audio.addEventListener('loadedmetadata', function () {
    var durMs = isFinite(audio.duration) && audio.duration > 0
      ? Math.round(audio.duration * 1000)
      : (R ? R.durationMs : 0);
    $('seek-range').max = String(durMs || 1000);
    $('dur-time').textContent = CLUI.fmtMs(durMs);
    if (pendingSeek != null) {
      var ms = pendingSeek; pendingSeek = null;
      doSeek(ms);
    }
  });
  audio.addEventListener('timeupdate', function () {
    var ms = Math.round(audio.currentTime * 1000);
    $('cur-time').textContent = CLUI.fmtMs(ms);
    $('seek-range').value = String(ms);
    highlightActive(ms);
    highlightPage(ms);
  });
  audio.addEventListener('play', function () { $('play-btn').textContent = '⏸'; });
  audio.addEventListener('pause', function () { $('play-btn').textContent = '▶'; });

  function doSeek(ms) {
    try { audio.currentTime = Math.max(0, ms / 1000); } catch (e) { /* 元数据未就绪 */ }
    audio.play().catch(function () { /* 浏览器自动播放限制：用户再点播放即可 */ });
  }
  /** 回跳入口：句/页/疑点点击一律走这里（本地副本直接 seek blob） */
  function seekTo(ms) {
    if (!audioReady || !audioUrl) {
      CLUI.toast('音频未就绪：请先导入本地音频副本', 'warn');
      return;
    }
    if (audio.readyState >= 1) doSeek(ms);
    else pendingSeek = ms;
  }
  function highlightActive(ms) {
    if (!R) return;
    var sid = null;
    for (var i = 0; i < R.sentences.length; i++) {
      var s = R.sentences[i];
      if (ms >= s.startMs && ms < s.endMs) { sid = s.id; break; }
    }
    if (sid === activeSid) return;
    if (activeSid) {
      var prev = document.querySelector('.sent[data-sid="' + activeSid + '"]');
      if (prev) prev.classList.remove('active');
    }
    activeSid = sid;
    if (sid) {
      var cur = document.querySelector('.sent[data-sid="' + sid + '"]');
      if (cur) cur.classList.add('active');
    }
    // 吸底 player 当前句字幕（渲染层；无句时留空）
    var sub = $('audio-subtitle');
    if (sub) sub.textContent = sid && sentById[sid] ? sentById[sid].text : '';
  }
  /** 页轨当前页高亮（与音频进度联动：详情面板跟随到当前页） */
  function highlightPage(ms) {
    if (!R) return;
    var cards = document.querySelectorAll('#pages-list .page-card');
    var activeNo = null;
    for (var i = 0; i < cards.length; i++) {
      var st = Number(cards[i].getAttribute('data-start-ms'));
      var p = R.pages[i];
      var on = p && ms >= p.startMs && ms < p.endMs;
      cards[i].classList.toggle('now', !!on);
      if (on) activeNo = p.pageNo;
    }
    if (activeNo != null && PAGE_UI && SELECTED_PAGE_NO !== activeNo) {
      PAGE_UI.selectPage(activeNo, { scroll: true });
    }
  }

  $('play-btn').addEventListener('click', function () {
    if (!audioReady) return;
    if (audio.paused) audio.play().catch(function () {});
    else audio.pause();
  });
  $('seek-range').addEventListener('input', function () {
    if (audioReady) audio.currentTime = Number($('seek-range').value) / 1000;
  });
  $('rate-select').addEventListener('change', function () {
    audio.playbackRate = Number($('rate-select').value);
  });
  $('import-local-btn').addEventListener('click', function () { $('import-local-audio').click(); });
  $('import-local-audio').addEventListener('change', function (e) {
    var f = e.target.files[0];
    if (!f) return;
    if (!/^audio\//.test(f.type) && !/\.(mp3|wav|m4a|webm|ogg|flac|aac)$/i.test(f.name)) {
      CLUI.toast('仅支持音频文件', 'err'); return;
    }
    CLIDB.saveAudio(lessonId, f, { filename: f.name }).then(function () {
      CLUI.toast('本地音频副本已导入，回跳可用', 'ok');
      setupAudio();
    }).catch(function (err) { CLUI.toast('导入失败：' + err.message, 'err'); });
  });
  document.addEventListener('keydown', function (e) {
    if (e.code !== 'Space') return;
    var tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || tag === 'button') return;
    e.preventDefault();
    $('play-btn').click();
  });

  /* ================= 渲染 ================= */
  function confBadge(c) {
    return CLUI.el('span', {
      class: 'badge' + (c < LOW ? ' badge-low' : ''),
      text: '置信 ' + Number(c).toFixed(2),
      title: c < LOW ? '低于 0.6：请人工确认（可点"纠错"修正）' : '置信度 ≥ 0.6'
    });
  }

  function absMediaUrl(u) {
    if (!u) return '';
    if (/^(https?:|data:|blob:)/.test(u)) return u;
    return CLApi.state.base + u;
  }
  function pageNote(p) { return NOTE_BY_PAGE[p.pageNo] || null; }
  function cleanPageTitle(raw, pageNo) {
    var s = String(raw || '').replace(/\s+/g, ' ').trim();
    if (!s) return '课件第 ' + pageNo + ' 页';
    var first = s.split(/\s[-–—|]\s/)[0].trim();
    s = first || s;
    return s.length > 18 ? s.slice(0, 17) + '…' : s;
  }
  function knowledgePointOf(p) {
    var n = pageNote(p);
    return (n && n.knowledgePoint) || cleanPageTitle(p.title, p.pageNo);
  }
  function visualOf(p) {
    var vps = (R && R.visualPages) || [];
    var idx = p.pageNo - 1;
    return (idx >= 0 && idx < vps.length) ? vps[idx] : null;
  }
  function citeChipsOf(pt) {
    return (pt.citations || []).map(function (sid) {
      return CLUI.el('span', {
        class: 'cite-chip', text: sid, title: '证据句：点击回跳',
        onclick: function (e) { e.stopPropagation(); showSentence(sid); }
      });
    });
  }

  /* ---------- 画面大图 lightbox：大图＋OCR 原文＋置信说明＋跳本页起点 ---------- */
  var lightboxEl = null;
  function closeLightbox() {
    if (lightboxEl) { lightboxEl.remove(); lightboxEl = null; }
    document.removeEventListener('keydown', lightboxOnKey);
  }
  function lightboxOnKey(e) { if (e.key === 'Escape') { e.preventDefault(); closeLightbox(); } }
  function openLightbox(p) {
    closeLightbox();
    var vp = visualOf(p);
    var note = pageNote(p);
    var kp = knowledgePointOf(p);
    var ocrText = (vp && vp.ocrText) ? String(vp.ocrText)
      : (p.points || []).map(function (pt) { return pt.text; }).join('\n');
    var hasVpConf = vp && vp.ocrConfidence != null;
    var conf = hasVpConf ? Number(vp.ocrConfidence) : Number(p.confidence);
    var low = conf < LOW;
    var closeBtn = CLUI.el('button', { class: 'btn btn-sm', type: 'button', text: '关闭（Esc）', onclick: closeLightbox });
    var box = CLUI.el('div', {
      class: 'modal-box lightbox-box', role: 'dialog', 'aria-modal': 'true',
      'aria-label': '第 ' + p.pageNo + ' 页画面大图'
    }, [
      CLUI.el('div', { class: 'spread lightbox-head' }, [
        CLUI.el('h3', { style: 'margin:0', text: '第 ' + p.pageNo + ' 页 · ' + kp }),
        closeBtn
      ]),
      (vp && vp.frameUrl)
        ? CLUI.el('div', { class: 'lightbox-media' }, [
            CLUI.el('img', { class: 'lightbox-img', src: absMediaUrl(vp.frameUrl), alt: '第 ' + p.pageNo + ' 页画面帧' })
          ])
        : CLUI.el('div', { class: 'lightbox-noimg muted', text: '本页没有画面帧（音频课件课时）：以下为页面要点与 OCR/原句依据。' }),
      CLUI.el('div', {
        class: 'lightbox-meta muted',
        text: [CLUI.fmtMs(p.startMs) + ' – ' + CLUI.fmtMs(p.endMs),
          vp ? (vp.kind === 'board' ? '板书帧' : '幻灯帧') : null,
          'OCR 置信 ' + conf.toFixed(2) + (low ? '（低置信，需人工核对）' : '（≥0.6 可信）')]
          .filter(Boolean).join(' · ')
      }),
      (note && note.explanation) ? buildExplEl(note.explanation, 'lightbox-expl') : null,
      (note && (note.keyPoints || []).length)
        ? CLUI.el('ol', { class: 'page-pts lightbox-pts' },
            note.keyPoints.map(function (t) { return CLUI.el('li', { class: 'page-pt', text: t }); }))
        : null
    ].concat(buildNoteExtras(note, 'lightbox')).concat([
      CLUI.el('div', { class: 'lightbox-ocr-label muted', text: '画面原文（OCR 识别，可能含界面噪声）' }),
      CLUI.el('pre', { class: 'lightbox-ocr-text', text: ocrText || '（本页没有可显示的文字）' }),
      CLUI.el('div', {
        class: 'lightbox-tip' + (low ? ' low' : ''),
        text: '置信度说明：OCR 自评 ' + conf.toFixed(2) + '，≥0.6 视为可信；<0.6 已标黄，需人工核对画面（可对照大图）。'
      })
    ]));
    if (audioReady && audioUrl) {
      var jump = CLUI.el('button', {
        class: 'btn btn-sm btn-primary', type: 'button',
        text: '▶ 跳到本页起点 ' + CLUI.fmtMs(p.startMs)
      });
      jump.addEventListener('click', function () { closeLightbox(); seekTo(p.startMs); });
      box.appendChild(CLUI.el('div', { class: 'row lightbox-actions' }, [jump]));
    }
    var overlay = CLUI.el('div', { class: 'modal-overlay page-lightbox', id: 'page-lightbox' }, [box]);
    overlay.addEventListener('click', function (e) { if (e.target === overlay) closeLightbox(); });
    document.body.appendChild(overlay);
    lightboxEl = overlay;
    document.addEventListener('keydown', lightboxOnKey);
    closeBtn.focus();
  }

  var EXPL_MARKS = ['①', '②', '③', '④'];
  /** 四段式讲解渲染：按行断行，①②③④彩色粗体前缀；返回 DOM 节点（保留 .page-expl/.lightbox-expl 类）。 */
  function buildExplEl(text, className) {
    var p = CLUI.el('p', { class: className });
    var rawLines = String(text || '').split(/\n+/).map(function (x) { return x.trim(); })
      .filter(function (x) { return x.length; });
    // 兼容模型把 ①②③④ 写在同一行：按段标再切一次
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
          class: 'expl-mark expl-mark-' + EXPL_MARKS.indexOf(m[1]),
          text: m[1] + ' ' + m[2] + '：'
        }));
        p.appendChild(document.createTextNode(' ' + m[3]));
      } else {
        p.appendChild(document.createTextNode(ln));
      }
    });
    return p;
  }
  /** 知识扩展＋易错提醒（课时页/lightbox/导出共用字段，样式类可传前缀）。 */
  function buildNoteExtras(note, prefix) {
    var out = [];
    if (note && note.deepDive) {
      out.push(CLUI.el('div', { class: 'note-deep ' + prefix + '-deep' }, [
        CLUI.el('div', { class: 'note-ext-label', text: '知识扩展 · 举一反三' }),
        CLUI.el('p', { class: 'note-deep-text', text: note.deepDive })
      ]));
    }
    if (note && (note.pitfalls || []).length) {
      out.push(CLUI.el('div', { class: 'note-pitfalls ' + prefix + '-pitfalls' }, [
        CLUI.el('div', { class: 'note-ext-label', text: '易错提醒' }),
        CLUI.el('ul', { class: 'note-pitfalls-list' }, note.pitfalls.map(function (t) {
          return CLUI.el('li', { class: 'page-pt', text: t });
        }))
      ]));
    }
    return out;
  }

  function renderHeader() {
    var meta = CLApi.metaGet(lessonId);
    $('lesson-title-label').textContent = (meta && meta.title) || ('课时笔记 · ' + lessonId);
    var bits = [];
    if (R.courseId) bits.push('课程 ' + R.courseId);
    bits.push('时长 ' + CLUI.fmtMs(R.durationMs));
    if (R.slidesPageCount != null) bits.push('课件 ' + R.slidesPageCount + ' 页');
    bits.push('转写 ' + R.sentences.length + ' 句');
    if (R.frameFilter && R.frameFilter.droppedCount) {
      bits.push('画面质检过滤 ' + R.frameFilter.droppedCount + ' 张无关画面');
    }
    $('lesson-sub').textContent = bits.join(' · ');
    document.title = '课镜 · ' + ((meta && meta.title) || lessonId);
  }

  function showSentence(sid) {
    var s = sentById[sid];
    if (!s) return;
    if (window.innerWidth < 960) switchView('sentences');
    var row = document.querySelector('.sent[data-sid="' + sid + '"]');
    if (row) row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    seekTo(s.startMs);
  }
  // 供 ai.js（AI 速览要点 / 学伴引用句 chip）与闪卡/错题溯源跳转回原句
  function seekToMsAndFlash(ms) {
    var target = Number(ms || 0);
    if (!(target >= 0) || !R || !R.sentences || !R.sentences.length) return false;
    var bestS = null, bestD = Infinity;
    R.sentences.forEach(function (s) {
      var d = Math.abs(Number(s.startMs || 0) - target);
      if (d < bestD) { bestD = d; bestS = s; }
    });
    switchView('sentences');
    if (bestS) {
      showSentence(bestS.id);
      setTimeout(function () {
        var rowEl = document.querySelector('#sentences-list [data-sid="' + bestS.id + '"]');
        if (rowEl) {
          rowEl.classList.add('cl-flash-highlight');
          rowEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
          setTimeout(function () { rowEl.classList.remove('cl-flash-highlight'); }, 2400);
        } else {
          $('sentences-list').scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      }, 120);
    } else {
      seekTo(target, true);
    }
    return true;
  }
  window.CLLesson = {
    showSentence: showSentence,
    seekToMs: seekToMsAndFlash,
    refreshNotes: function () { if (R) loadStudyNotes(); },
    getSentences: function () { return R && R.sentences ? R.sentences.slice() : []; }
  };

  function renderPages() {
      var list = $('pages-list');
      list.innerHTML = '';
      PAGE_UI = null;
      if (!R.pages.length) {
        list.appendChild(CLUI.el('p', { class: 'muted', text: '本课时没有课件页（仅转写与分段笔记）。' }));
      }
      if (!R.pages.some(function (x) { return x.pageNo === SELECTED_PAGE_NO; })) {
        SELECTED_PAGE_NO = R.pages.length ? R.pages[0].pageNo : null;
      }

      // ---- 1) 工具条：共 N 页 · 当前 x / N ＋ 上一页 / 下一页 ----
      var counter = CLUI.el('span', { class: 'pages-counter muted', text: '' });
      var prevBtn = CLUI.el('button', { class: 'btn btn-sm pages-nav-btn', type: 'button', text: '‹ 上一页', title: '上一页' });
      var nextBtn = CLUI.el('button', { class: 'btn btn-sm pages-nav-btn', type: 'button', text: '下一页 ›', title: '下一页' });
      var toolbar = CLUI.el('div', { class: 'pages-toolbar' }, [
        counter,
        CLUI.el('div', { class: 'row pages-nav' }, [prevBtn, nextBtn])
      ]);
      list.appendChild(toolbar);

      // ---- 2) 横向缩略图轨（PPT 幻灯片浏览式选页条）：每个 .page-card 是选页卡 ----
      var rail = CLUI.el('div', { class: 'pages-rail', role: 'tablist', 'aria-label': '课件页缩略图轨（横向滑动选择）' });
      R.pages.forEach(function (p) {
        var vp = visualOf(p);
        var low = p.confidence < LOW;
        var kp = knowledgePointOf(p);
        var card = CLUI.el('div', {
          class: 'page-card' + (low ? ' low-conf' : ''),
          'data-page-no': p.pageNo, 'data-start-ms': p.startMs,
          role: 'tab', tabindex: '0', 'aria-selected': 'false',
          title: '第 ' + p.pageNo + ' 页 · ' + kp
        });
        var head = CLUI.el('div', { class: 'page-head' }, [
          CLUI.el('span', { class: 'page-no', text: '第 ' + p.pageNo + ' 页' }),
          p.revisited ? CLUI.el('span', { class: 'badge badge-back', text: '回翻', title: '存在 backtrack 句子挂在本页' }) : null
        ]);
        card.appendChild(head);
        if (vp && vp.frameUrl) {
          card.appendChild(CLUI.el('div', { class: 'page-rail-thumb' }, [
            CLUI.el('img', {
              class: 'page-thumb-img', src: absMediaUrl(vp.frameUrl),
              alt: '第 ' + p.pageNo + ' 页画面帧', loading: 'lazy'
            }),
            low ? CLUI.el('span', { class: 'page-rail-flag', text: '低置信' }) : null
          ]));
        } else {
          // 音频课件无画面帧：用「页码＋知识点」知识卡占位（有意义的占位，不是灰色空图）
          card.appendChild(CLUI.el('div', { class: 'page-rail-thumb page-rail-ph' }, [
            CLUI.el('span', { class: 'page-rail-ph-no', text: String(p.pageNo) }),
            CLUI.el('span', { class: 'page-rail-ph-kp', text: kp })
          ]));
        }
        card.appendChild(CLUI.el('div', { class: 'page-rail-kp', text: kp }));
        card.addEventListener('click', function () { selectPage(p.pageNo, { seek: true, scroll: true }); });
        card.addEventListener('keydown', function (e) {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectPage(p.pageNo, { seek: true, scroll: true }); }
          else if (e.key === 'ArrowLeft') { e.preventDefault(); stepPage(-1); }
          else if (e.key === 'ArrowRight') { e.preventDefault(); stepPage(1); }
        });
        rail.appendChild(card);
      });
      list.appendChild(rail);

      // ---- 3) 单页详情（只展示当前选中页：左大画面＋右讲解，一次一页不竖着翻） ----
      var detail = CLUI.el('div', { class: 'page-detail', id: 'page-detail', 'aria-live': 'polite' });
      list.appendChild(detail);

      prevBtn.addEventListener('click', function () { stepPage(-1); });
      nextBtn.addEventListener('click', function () { stepPage(1); });

      function pageIndexOf(pageNo) {
        for (var i = 0; i < R.pages.length; i++) if (R.pages[i].pageNo === pageNo) return i;
        return -1;
      }
      function scrollRailTo(card) {
        if (!rail || !card) return;
        var left = card.offsetLeft - (rail.clientWidth - card.clientWidth) / 2;
        try { rail.scrollTo({ left: Math.max(0, left), behavior: 'smooth' }); }
        catch (e) { rail.scrollLeft = Math.max(0, left); }
      }
      function stepPage(delta) {
        var idx = pageIndexOf(SELECTED_PAGE_NO);
        var next = idx + delta;
        if (next < 0 || next >= R.pages.length) return;
        selectPage(R.pages[next].pageNo, { seek: true, scroll: true });
      }
      function selectPage(pageNo, opts) {
        opts = opts || {};
        var idx = pageIndexOf(pageNo);
        if (idx < 0) return;
        var p = R.pages[idx];
        SELECTED_PAGE_NO = pageNo;
        Array.prototype.forEach.call(rail.children, function (c) {
          var on = Number(c.getAttribute('data-page-no')) === pageNo;
          c.classList.toggle('now', on);
          c.classList.toggle('active', on);
          c.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        counter.textContent = '共 ' + R.pages.length + ' 页 · 当前第 ' + (idx + 1) + ' / ' + R.pages.length + ' 页';
        prevBtn.disabled = idx <= 0;
        nextBtn.disabled = idx >= R.pages.length - 1;
        renderDetail(p);
        var activeCard = rail.querySelector('.page-card.now');
        if (activeCard && opts.scroll) scrollRailTo(activeCard);
        if (opts.seek && audioReady && audioUrl) seekTo(p.startMs);
      }

      function renderDetail(p) {
        var vp = visualOf(p);
        var note = pageNote(p);
        var low = p.confidence < LOW;
        var kp = knowledgePointOf(p);
        detail.innerHTML = '';

        // —— 左：大画面＋元信息＋动作 ——
        var media = CLUI.el('div', { class: 'pd-media' });
        if (vp && vp.frameUrl) {
          var frameBtn = CLUI.el('button', {
            class: 'pd-frame-btn', type: 'button',
            title: '点击查看大图＋OCR 原文＋置信说明',
            'aria-label': '查看第 ' + p.pageNo + ' 页画面大图'
          }, [
            CLUI.el('img', { class: 'pd-frame-img', src: absMediaUrl(vp.frameUrl), alt: '第 ' + p.pageNo + ' 页画面帧' }),
            CLUI.el('span', { class: 'pd-frame-time', text: CLUI.fmtMs(vp.t0Ms) + '–' + CLUI.fmtMs(vp.t1Ms) }),
            CLUI.el('span', { class: 'pd-frame-zoom', text: '⤢ 看大图' })
          ]);
          frameBtn.addEventListener('click', function () { openLightbox(p); });
          media.appendChild(frameBtn);
        } else {
          media.appendChild(CLUI.el('div', { class: 'pd-frame-none' }, [
            CLUI.el('span', { class: 'pd-frame-none-no', text: String(p.pageNo) }),
            CLUI.el('span', { class: 'muted', text: '音频课件 · 本页无画面帧' })
          ]));
        }
        var confBtn = CLUI.el('button', {
          class: 'badge page-conf-btn' + (low ? ' badge-low' : ''), type: 'button',
          text: '置信 ' + Number(p.confidence).toFixed(2), title: '点击查看置信度说明'
        });
        var confTip = CLUI.el('div', {
          class: 'page-conf-tip muted hidden',
          text: '页对齐置信 ' + Number(p.confidence).toFixed(2) + '：≥0.6 可信；<0.6 已标黄，需人工核对画面（点大图对照）。'
        });
        confBtn.addEventListener('click', function (e) { e.stopPropagation(); confTip.classList.toggle('hidden'); });
        media.appendChild(CLUI.el('div', { class: 'pd-meta' }, [
          vp ? CLUI.el('span', { class: 'badge page-kind-badge', text: vp.kind === 'board' ? '板书帧' : '幻灯帧' }) : null,
          CLUI.el('span', { class: 'page-time', text: CLUI.fmtMs(p.startMs) + ' – ' + CLUI.fmtMs(p.endMs) }),
          confBtn,
          p.revisited ? CLUI.el('span', { class: 'badge badge-back', text: '有回翻', title: '存在 backtrack 句子挂在本页' }) : null
        ]));
        media.appendChild(confTip);
        var actions = [];
        if (audioReady && audioUrl) {
          var jump = CLUI.el('button', {
            class: 'btn btn-sm btn-primary', type: 'button',
            text: '▶ 跳到本页起点 ' + CLUI.fmtMs(p.startMs)
          });
          jump.addEventListener('click', function () { seekTo(p.startMs); });
          actions.push(jump);
        }
        if (vp && vp.frameUrl) {
          var big = CLUI.el('button', { class: 'btn btn-sm', type: 'button', text: '⤢ 看大图与画面原文' });
          big.addEventListener('click', function () { openLightbox(p); });
          actions.push(big);
        }
        if (actions.length) media.appendChild(CLUI.el('div', { class: 'pd-actions' }, actions));
        detail.appendChild(media);

        // —— 右：知识点标题＋AI 讲解＋讲解要点＋原句证据＋OCR ——
        var body = CLUI.el('div', { class: 'pd-body' });
        body.appendChild(CLUI.el('div', { class: 'pd-kp-row' }, [
          CLUI.el('span', { class: 'pd-pageno', text: 'P' + p.pageNo }),
          CLUI.el('h3', { class: 'pd-kp', text: kp })
        ]));
        if (note && note.explanation) {
          var srcTxt = note.source === 'ocr' ? '依据画面 OCR'
            : note.source === 'sentence' ? '依据课堂原句' : (note.source || '');
          body.appendChild(CLUI.el('div', { class: 'pd-label' }, [
            CLUI.el('span', { text: 'AI 讲解' }),
            srcTxt ? CLUI.el('span', { class: 'muted', text: ' · ' + srcTxt }) : null
          ]));
          body.appendChild(buildExplEl(note.explanation, 'page-expl pd-expl'));
        }
        if (note && (note.keyPoints || []).length) {
          body.appendChild(CLUI.el('div', { class: 'pd-label', text: '讲解要点' }));
          body.appendChild(CLUI.el('ol', { class: 'page-pts pd-pts' }, note.keyPoints.map(function (t) {
            return CLUI.el('li', { class: 'page-pt', text: t });
          })));
        }
        buildNoteExtras(note, 'pd').forEach(function (n) { body.appendChild(n); });
        // 原句要点（带引用 chip，可点回跳）：保留可回溯证据
        var citedPoints = (p.points || []).filter(function (pt) { return (pt.citations || []).length; });
        if (citedPoints.length) {
          body.appendChild(CLUI.el('div', { class: 'pd-label', text: note ? '原句要点（点引用回听）' : '本页要点（点引用回听）' }));
          citedPoints.forEach(function (pt) {
            body.appendChild(CLUI.el('div', { class: 'point' },
              [CLUI.el('span', { text: pt.text })].concat(citeChipsOf(pt))));
          });
        } else if (!note) {
          // 无笔记兜底（旧后端/加载失败）：沿用页面要点；OCR 兜底要点标「画面文字」
          (p.points || []).forEach(function (pt) {
            var cites = citeChipsOf(pt);
            if (!cites.length) {
              cites.push(CLUI.el('span', {
                class: 'badge', text: '画面文字', title: '来自画面 OCR 文本（本页无语音句，无句子出处）'
              }));
            }
            body.appendChild(CLUI.el('div', { class: 'point' }, [CLUI.el('span', { text: pt.text })].concat(cites)));
          });
          if (!(p.points || []).length) {
            body.appendChild(CLUI.el('p', { class: 'muted', text: '本页暂无讲解（AI 笔记生成中或不可用）。' }));
          }
        }
        if (vp && vp.ocrText && note) {
          body.appendChild(CLUI.el('details', { class: 'page-ocr' }, [
            CLUI.el('summary', {
              text: '画面原文（OCR · 置信 ' +
                (vp.ocrConfidence != null ? Number(vp.ocrConfidence).toFixed(2) : '—') + '）'
            }),
            CLUI.el('pre', { class: 'page-ocr-text', text: String(vp.ocrText) })
          ]));
        }
        if ((p.quotes || []).length) {
          body.appendChild(CLUI.el('div', { class: 'pd-label', text: '老师原话（带时间锚点）' }));
          p.quotes.forEach(function (q) {
            var quote = CLUI.el('div', {
              class: 'quote', 'data-sid': q.sentenceId,
              title: '点击回跳 ' + CLUI.fmtMs(q.startMs)
            }, [
              CLUI.el('span', { class: 'mono muted', text: CLUI.fmtMs(q.startMs) + ' ' }),
              CLUI.el('span', { text: q.text }),
              q.confidence != null && q.confidence < LOW
                ? CLUI.el('span', { class: 'badge badge-low', text: '低置信 ' + q.confidence.toFixed(2) }) : null
            ]);
            quote.addEventListener('click', function () { showSentence(q.sentenceId); });
            body.appendChild(quote);
          });
        }
        detail.appendChild(body);
      }

      PAGE_UI = { selectPage: selectPage, step: stepPage };
      // 供 AI 速览/学伴的「画面 pN」引用芯片从页面其它区域跳到对应页（真实可用，不是死按钮）
      window.CLJumpToPage = function (pageNo) {
        if (!PAGE_UI) return false;
        var target = Number(pageNo);
        if (pageIndexOf(target) < 0) return false;
        var wrap = $('pages-list');
        if (wrap && wrap.scrollIntoView) wrap.scrollIntoView({ behavior: 'smooth', block: 'start' });
        PAGE_UI.selectPage(target, { scroll: true });
        return true;
      };
      if (SELECTED_PAGE_NO != null) selectPage(SELECTED_PAGE_NO, { scroll: false });

      // 静音/无转写句课时：隐藏空的「转写句」列，把宽度让给课件页（master-detail）
      var grid = $('lesson-grid');
      var noSent = R.sentences.length === 0 && R.pages.length > 0;
      grid.classList.toggle('no-sentences', noSent);
      var sentTab = document.querySelector('.col-tabs [data-col="sentences"]');
      if (sentTab) sentTab.classList.toggle('hidden', noSent);
      if (noSent && grid.dataset.view === 'sentences') switchView('pages');

      // 拓展/板书段
      var extList = $('extensions-list');
      extList.innerHTML = '';
      var exts = R.extensions || [];
      $('extensions-card').classList.toggle('hidden', exts.length === 0);
      exts.forEach(function (x) {
        var chips = (x.sentenceIds || []).map(function (sid) {
          return CLUI.el('span', {
            class: 'cite-chip', text: sid,
            onclick: function () { showSentence(sid); }
          });
        });
        extList.appendChild(CLUI.el('div', { class: 'ext-card', 'data-ext-id': x.id }, [
          CLUI.el('div', { class: 'spread' }, [
            CLUI.el('span', { class: 'badge badge-gap', text: EXT_KIND[x.kind] || x.kind }),
            CLUI.el('span', { class: 'page-time', text: CLUI.fmtMs(x.startMs) + ' – ' + CLUI.fmtMs(x.endMs) })
          ]),
          x.note ? CLUI.el('div', { class: 'muted', text: x.note }) : null,
          CLUI.el('div', {}, chips)
        ]));
      });
    }

  function sentenceBadges(s) {
    var badges = [];
    if (s.alignState === 'gap' || s.pageNo == null) {
      badges.push(CLUI.el('span', { class: 'badge badge-gap', text: '无对应页 · 拓展/板书', title: 'gap：不强行挂页，见拓展段' }));
    } else {
      badges.push(CLUI.el('span', { class: 'badge badge-page', text: '页 ' + s.pageNo }));
      if (s.alignState === 'backtrack') {
        badges.push(CLUI.el('span', { class: 'badge badge-back', text: '回翻', title: '老师翻回前页重讲' }));
      }
    }
    badges.push(confBadge(s.confidence));
    if (s.corrected) badges.push(CLUI.el('span', { class: 'badge badge-ok', text: '已纠错' }));
    var hasDoubt = (R.doubts || []).some(function (d) { return d.sentenceId === s.id && !d.resolved; });
    if (hasDoubt) badges.push(CLUI.el('span', { class: 'badge badge-doubt', text: '🚩 疑点' }));
    return badges;
  }

  function renderSentenceRow(s) {
    var row = CLUI.el('div', {
      class: 'sent' + (s.confidence < LOW ? ' low-conf' : ''),
      'data-sid': s.id, 'data-start-ms': s.startMs, 'data-confidence': s.confidence,
      title: '点击回跳 ' + CLUI.fmtMs(s.startMs)
    });
    var correctBtn = CLUI.el('button', { class: 'btn btn-sm', 'data-action': 'correct', text: '纠错' });
    correctBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      openEditor(row, s);
    });
    row.appendChild(CLUI.el('div', { class: 'spread' }, [
      CLUI.el('span', { class: 'sent-time', text: CLUI.fmtMs(s.startMs) + ' – ' + CLUI.fmtMs(s.endMs) }),
      CLUI.el('span', { class: 'sent-badges' }, sentenceBadges(s).concat([correctBtn]))
    ]));
    row.appendChild(CLUI.el('div', { class: 'sent-text', text: s.text }));
    row.addEventListener('click', function (e) {
      if (e.target.closest('button, textarea, .sent-edit')) return;
      seekTo(s.startMs);
    });
    return row;
  }

  function renderSentences() {
    var list = $('sentences-list');
    list.innerHTML = '';
    R.sentences.forEach(function (s) { list.appendChild(renderSentenceRow(s)); });
    var low = R.sentences.filter(function (s) { return s.confidence < LOW; }).length;
    $('sent-count').textContent = R.sentences.length + ' 句 · 低置信 ' + low + ' 句';
  }

  /* ---------- 纠错 ---------- */
  function openEditor(row, s) {
    row.innerHTML = '';
    var ta = CLUI.el('textarea', { 'aria-label': '纠错文本' });
    ta.value = s.text;
    var save = CLUI.el('button', { class: 'btn btn-sm btn-primary', text: '保存纠错' });
    var cancel = CLUI.el('button', { class: 'btn btn-sm', text: '取消' });
    var hint = CLUI.el('span', { class: 'muted mono', text: 'PATCH /lessons/' + lessonId + '/corrections' });
    row.appendChild(CLUI.el('div', { class: 'sent-edit' }, [
      ta, CLUI.el('div', { class: 'row', style: 'margin-top:8px' }, [save, cancel, hint])
    ]));
    ta.focus();
    cancel.addEventListener('click', function (e) {
      e.stopPropagation();
      row.replaceWith(renderSentenceRow(s));
    });
    save.addEventListener('click', function (e) {
      e.stopPropagation();
      var text = ta.value.trim();
      if (!text) { CLUI.toast('纠错文本不能为空', 'warn'); return; }
      if (text === s.text) { row.replaceWith(renderSentenceRow(s)); return; }
      save.disabled = true;
      CLApi.patchCorrections(lessonId, { textFixes: [{ sentenceId: s.id, text: text }] }).then(function (resp) {
        s.text = text;
        s.corrected = true;
        var newRow = renderSentenceRow(s);
        if (resp.learnedWords && resp.learnedWords.length) {
          var chips = CLUI.el('div', { class: 'learned-words' },
            [CLUI.el('span', { class: 'muted', text: '学会的词：' })].concat(
              resp.learnedWords.map(function (w) { return CLUI.el('span', { class: 'word-chip', text: w }); })));
          newRow.appendChild(chips);
        }
        row.replaceWith(newRow);
        CLUI.toast(resp.message || ('已应用 ' + resp.applied + ' 处纠错'), 'ok', 5000);
        refreshStats(); // 纠错数变化 → 曲线更新
      }).catch(function (err) {
        save.disabled = false;
        CLUI.toast('纠错提交失败：' + ((err && err.message) || err), 'err', 6000);
      });
    });
  }

  /* ---------- 疑点清单 ---------- */
  function renderDoubts() {
    var list = $('doubts-list');
    list.innerHTML = '';
    var doubts = R.doubts || [];
    var unresolved = doubts.filter(function (d) { return !d.resolved; }).length;
    $('doubt-unresolved-count').textContent = '未解决 ' + unresolved + ' / ' + doubts.length;
    if (!doubts.length) {
      list.appendChild(CLUI.el('p', { class: 'muted', text: '本课没有疑点锚。课中录音时点"这里没听懂"即可记录。' }));
      return;
    }
    doubts.forEach(function (d) {
      var item = CLUI.el('div', {
        class: 'doubt-item' + (d.resolved ? ' resolved' : ''),
        'data-mark-id': d.markId, 'data-at-ms': d.atMs
      });
      var mapText = d.sentenceId
        ? ('句 ' + d.sentenceId + (d.pageNo != null ? ' · 页 ' + d.pageNo : ''))
        : '待映射（任务未完成）';
      item.appendChild(CLUI.el('div', { class: 'spread' }, [
        CLUI.el('span', { class: 'badge badge-doubt', text: '🚩 ' + CLUI.fmtMs(d.atMs) }),
        CLUI.el('span', { class: 'muted mono', text: mapText })
      ]));
      item.appendChild(CLUI.el('div', { class: 'doubt-note', text: d.note || '（无备注）' }));
      var jump = CLUI.el('button', { class: 'btn btn-sm', text: '回跳' });
      jump.addEventListener('click', function () {
        seekTo(d.atMs);
        if (d.sentenceId) {
          if (window.innerWidth < 960) switchView('sentences');
          var row = document.querySelector('.sent[data-sid="' + d.sentenceId + '"]');
          if (row) row.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
      });
      var btns = [jump];
      if (!d.resolved) {
        var resolve = CLUI.el('button', { class: 'btn btn-sm', text: '已弄懂' });
        resolve.addEventListener('click', function () {
          resolve.disabled = true;
          CLApi.patchCorrections(lessonId, { doubtResolves: [d.markId] }).then(function () {
            d.resolved = true;
            renderDoubts();
            renderTrust();
            renderSentences(); // 疑点徽章联动
            CLUI.toast('已标记"已弄懂"：' + d.markId, 'ok');
          }).catch(function (err) {
            resolve.disabled = false;
            CLUI.toast('提交失败：' + ((err && err.message) || err), 'err');
          });
        });
        btns.push(resolve);
      } else {
        btns.push(CLUI.el('span', { class: 'badge badge-ok', text: '已弄懂' }));
      }
      item.appendChild(CLUI.el('div', { class: 'row', style: 'margin-top:6px' }, btns));
      list.appendChild(item);
    });
  }

  /* ---------- 可信度报告 ---------- */
  function trustRow(label, value, warn, title, metric) {
    return CLUI.el('div', { class: 'trust-row', 'data-metric': metric || null, title: title || null }, [
      CLUI.el('span', { text: label }),
      CLUI.el('span', { class: 'val' + (warn ? ' warn' : ''), text: value })
    ]);
  }
  function renderTrust() {
    var t = R.trustReport || {};
    var rows = $('trust-rows');
    rows.innerHTML = '';
    var n = t.sentenceCount || R.sentences.length || 0;
    var ext = t.extensionSentenceCount || 0;
    var coverage = n > 0 ? (n - ext) / n : null;
    var lowRatio = n > 0 ? (t.lowConfidenceSentences || 0) / n : null;
    var doubts = R.doubts || [];
    var unresolved = doubts.filter(function (d) { return !d.resolved; }).length;
    rows.appendChild(trustRow('转写句数', String(n), false, null, 'sentenceCount'));
    rows.appendChild(trustRow('高置信句（≥0.6）', String(t.highConfidenceSentences != null ? t.highConfidenceSentences : '—'), false, null, 'highConfidenceSentences'));
    rows.appendChild(trustRow('低置信句（<0.6）', (t.lowConfidenceSentences != null ? t.lowConfidenceSentences : '—') + '（' + CLUI.fmtPct(lowRatio) + '）', (t.lowConfidenceSentences || 0) > 0, '低置信句已标黄，请人工确认', 'lowConfidenceSentences'));
    rows.appendChild(trustRow('对齐覆盖率', CLUI.fmtPct(coverage), false, '口径：(句总数 − 拓展/板书句数) ÷ 句总数；拓展句不强行挂页', 'coverage'));
    rows.appendChild(trustRow('换页边界', String(t.boundaryCount != null ? t.boundaryCount : '—'), false, null, 'boundaryCount'));
    rows.appendChild(trustRow('低置信边界', String(t.lowConfidenceBoundaries != null ? t.lowConfidenceBoundaries : '—'), (t.lowConfidenceBoundaries || 0) > 0, '低于 alignThreshold=0.6 的换页点', 'lowConfidenceBoundaries'));
    rows.appendChild(trustRow('拓展/板书句', String(ext), false, '无对应课件页，诚实标注', 'extensionSentenceCount'));
    rows.appendChild(trustRow('疑点锚', doubts.length + '（未解决 ' + unresolved + '）', unresolved > 0, null, 'doubts'));
    if (t.generatedAt) rows.appendChild(trustRow('报告生成', CLUI.fmtDateTime(t.generatedAt), false, null, 'generatedAt'));
    renderPolicy();
  }
  function renderPolicy() {
    var ap = R.audioPolicy || { retention: 'ephemeral' };
    var txt;
    if (ap.retention === 'ephemeral') {
      txt = '策略：ephemeral（即焚）· 服务端删除时间：' + CLUI.fmtDateTime(ap.serverDeletedAt) + ' · 回跳使用本地副本';
    } else {
      txt = ap.serverDeletedAt
        ? '策略：keep · 服务端音频已手动删除（' + CLUI.fmtDateTime(ap.serverDeletedAt) + '）'
        : '策略：keep · 服务端保留中，可一键删除';
    }
    $('policy-text').textContent = txt;
  }
  $('delete-server-audio-btn').addEventListener('click', function () {
    CLApi.deleteServerAudio(lessonId).then(function (res) {
      R.audioPolicy = R.audioPolicy || { retention: 'ephemeral' };
      R.audioPolicy.serverDeletedAt = new Date().toISOString();
      renderPolicy();
      CLUI.toast(res && res.simulated ? '离线模拟：未发生真实删除' : '服务端音频已删除（幂等）', 'ok');
    }).catch(function (err) { CLUI.toast('删除失败：' + ((err && err.message) || err), 'err'); });
  });
  $('delete-local-audio-btn').addEventListener('click', function () {
    if (!confirm('删除本机音频副本后，点句回跳将不可用（需重新导入）。确定？')) return;
    CLIDB.deleteAudio(lessonId).then(function () {
      if (audioUrl && audioUrl.slice(0, 5) === 'blob:') URL.revokeObjectURL(audioUrl);
      audioUrl = null;
      audio.removeAttribute('src');
      audio.load();
      audioUnavailable('本地副本已删除 · 回跳不可用，可重新导入音频');
      CLUI.toast('本地音频副本已删除', 'ok');
    }).catch(function (err) { CLUI.toast('删除失败：' + err.message, 'err'); });
  });

  /* ---------- 学习曲线 ---------- */
  function refreshStats() {
    var wrap = $('curve-wrap');
    var canvas = $('curve-canvas');
    var empty = $('curve-empty');
    if (!R.courseId) {
      canvas.classList.add('hidden');
      empty.classList.remove('hidden');
      empty.textContent = '本课时未关联课程（courseId 为空），暂无学习曲线。录音页填写课程代号后可见。';
      wrap.dataset.sessions = '[]';
      wrap.dataset.lastCorrections = '';
      $('curve-caption').textContent = '';
      return;
    }
    CLApi.getCourseStats(R.courseId).then(function (stats) {
      lastStats = stats;
      var sessions = stats.sessions || [];
      wrap.dataset.sessions = JSON.stringify(sessions);
      wrap.dataset.sessionCount = String(sessions.length);
      wrap.dataset.lastCorrections = sessions.length ? String(sessions[sessions.length - 1].correctionsPer100) : '';
      if (!sessions.length) {
        canvas.classList.add('hidden');
        empty.classList.remove('hidden');
        empty.textContent = '该课程暂无统计数据（契约接口第三周实现，先占位）。';
      } else {
        canvas.classList.remove('hidden');
        empty.classList.add('hidden');
        drawCurve(sessions);
      }
      $('curve-caption').textContent =
        'correctionsPer100 = 纠错数 ÷ 句数 × 100 · GET /api/v1/courses/' + R.courseId + '/stats' +
        (CLApi.isOffline() ? ' · 离线样例 + 本机纠错模拟' : '');
    }).catch(function (err) {
      canvas.classList.add('hidden');
      empty.classList.remove('hidden');
      empty.textContent = '学习曲线加载失败：' + ((err && err.message) || err);
    });
  }

  function drawCurve(sessions) {
    var canvas = $('curve-canvas');
    var wrap = $('curve-wrap');
    // 主题感知：从 token 取色（亮暗切换后重绘）
    var cs = getComputedStyle(document.documentElement);
    function tv(name, fb) { var v = cs.getPropertyValue(name).trim(); return v || fb; }
    var cGrid = tv('--cl-border-neutral-subtle', '#D7DDE6');
    var cSub = tv('--cl-fg-base-subtle', '#5B6472');
    var cLine = tv('--cl-bg-instructive-default', '#2456E6');
    var cPointFill = tv('--cl-bg-base-subtle', '#FFFFFF');
    var dpr = window.devicePixelRatio || 1;
    var w = Math.max(240, wrap.clientWidth || 300), h = 190;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.width = w + 'px';
    canvas.style.height = h + 'px';
    var ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    var L = 42, Rp = 18, T = 20, B = 30;
    var vals = sessions.map(function (s) { return Number(s.correctionsPer100) || 0; });
    var ymax = Math.max(5, Math.ceil(Math.max.apply(null, vals) * 1.25));
    function X(i) {
      return sessions.length === 1 ? L + (w - L - Rp) / 2 : L + (w - L - Rp) * i / (sessions.length - 1);
    }
    function Y(v) { return T + (h - T - B) * (1 - v / ymax); }
    ctx.font = '11px ' + tv('--cl-font', 'sans-serif');
    // 网格与 y 轴
    for (var g = 0; g <= 4; g++) {
      var yv = ymax * g / 4, y = Y(yv);
      ctx.strokeStyle = cGrid;
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(w - Rp, y); ctx.stroke();
      ctx.fillStyle = cSub;
      ctx.textAlign = 'right';
      ctx.fillText(yv.toFixed(1), L - 6, y + 4);
    }
    // x 轴标签
    ctx.textAlign = 'center';
    sessions.forEach(function (s, i) {
      var label = s.createdAt ? String(s.createdAt).slice(5, 10) : '第' + (i + 1) + '次';
      ctx.fillStyle = cSub;
      ctx.fillText(label, X(i), h - 10);
    });
    // 折线
    ctx.strokeStyle = cLine;
    ctx.lineWidth = 2;
    ctx.beginPath();
    sessions.forEach(function (s, i) {
      var x = X(i), y = Y(vals[i]);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
    // 数据点与数值
    sessions.forEach(function (s, i) {
      var x = X(i), y = Y(vals[i]);
      var last = i === sessions.length - 1;
      ctx.beginPath();
      ctx.arc(x, y, last ? 5 : 3.5, 0, Math.PI * 2);
      ctx.fillStyle = last ? cLine : cPointFill;
      ctx.fill();
      ctx.strokeStyle = cLine;
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.fillStyle = last ? cLine : cSub;
      ctx.textAlign = 'center';
      ctx.fillText(vals[i].toFixed(1), x, y - 9);
    });
  }
  var resizeTimer = null;
  window.addEventListener('resize', function () {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      if (lastStats && lastStats.sessions && lastStats.sessions.length) drawCurve(lastStats.sessions);
    }, 200);
  });
  // 亮暗切换 → 曲线重绘（topbar 派发 cl-theme-change）
  window.addEventListener('cl-theme-change', function () {
    if (lastStats && lastStats.sessions && lastStats.sessions.length) drawCurve(lastStats.sessions);
  });

  /* ---------- 移动端列切换 ---------- */
  function switchView(view) {
    $('lesson-grid').dataset.view = view;
    document.querySelectorAll('.col-tabs [data-col]').forEach(function (b) {
      b.setAttribute('aria-selected', String(b.dataset.col === view));
    });
  }
  document.querySelectorAll('.col-tabs [data-col]').forEach(function (b) {
    b.addEventListener('click', function () { switchView(b.dataset.col); });
  });

  /* ---------- AI 逐页学习笔记（study-notes：知识点/讲解/要点；到达后重渲页卡） ---------- */
  function updateNotesBadge() {
    var b = $('pages-notes-badge');
    if (!b) return;
    if (!NOTE_VIEW) { b.classList.add('hidden'); return; }
    var isMock = NOTE_VIEW.provider !== 'dashscope';
    b.className = 'provider-badge ' + (isMock ? 'mock' : 'real');
    b.textContent = NOTE_VIEW.provider === 'dashscope' ? 'AI 提炼'
      : (NOTE_VIEW.provider === 'rule-fallback' ? '规则兜底' : '演示口径');
    b.title = NOTE_VIEW.provider === 'dashscope' ? '知识点/讲解由真模型生成（DashScope）'
      : (NOTE_VIEW.provider === 'rule-fallback' ? '真模型失败，已回退规则模板（诚实标注）'
        : '离线 / mock 演示口径模板');
    b.classList.remove('hidden');
  }
  function loadStudyNotes() {
    if (!CLApi.getStudyNotes) return;
    var b = $('pages-notes-badge');
    if (b) { b.className = 'provider-badge mock'; b.textContent = 'AI 提炼中…'; b.classList.remove('hidden'); }
    CLApi.getStudyNotes(lessonId).then(function (view) {
      NOTE_VIEW = view || null;
      NOTE_BY_PAGE = {};
      ((view && view.items) || []).forEach(function (it) { NOTE_BY_PAGE[it.pageNo] = it; });
      updateNotesBadge();
      if (R) renderPages();
    }).catch(function () {
      NOTE_VIEW = null;
      NOTE_BY_PAGE = {};
      updateNotesBadge();
    });
  }

  /* ---------- 导出 Markdown（纯客户端，离线可用；反映当前页面状态，含本机纠错/标记） ---------- */
  function sanitizeFileName(name) {
    return String(name || '')
      .replace(/[\\/:*?"<>|\u0000-\u001f]/g, '')
      .replace(/\s+/g, ' ').trim().slice(0, 80);
  }
  function exportBaseName() {
    var meta = CLApi.metaGet(lessonId);
    return sanitizeFileName((meta && meta.title) || R.courseId || lessonId) ||
      sanitizeFileName(lessonId) || 'classlens';
  }
  /** 句尾标记：与页面徽章语义一致（已纠错/低置信/回翻/未解决疑点） */
  function sentenceTags(s) {
    var tags = [];
    if (s.corrected) tags.push('✏️ 已纠错');
    if (s.confidence < LOW) tags.push('⚠️ 低置信 ' + Number(s.confidence).toFixed(2));
    if (s.alignState === 'backtrack') tags.push('↩ 回翻');
    var hasDoubt = (R.doubts || []).some(function (d) { return d.sentenceId === s.id && !d.resolved; });
    if (hasDoubt) tags.push('❓ 疑点');
    return tags.length ? '（' + tags.join(' · ') + '）' : '';
  }
  function sentenceLine(s) {
    return '- [' + CLUI.fmtMs(s.startMs) + '] ' + s.text + sentenceTags(s);
  }
  /** 在线时尝试从既有 /healthz 读 asrProvider（2.5s 超时即放弃，不阻塞导出）；离线/失败返回 null */
  function fetchAsrProvider() {
    if (CLApi.isOffline()) return Promise.resolve(null);
    return new Promise(function (resolve) {
      var done = false;
      function finish(v) { if (!done) { done = true; resolve(v); } }
      var timer = setTimeout(function () { finish(null); }, 2500);
      try {
        fetch(CLApi.state.base + '/healthz').then(function (r) { return r.ok ? r.json() : null; })
          .then(function (j) { clearTimeout(timer); finish(j && j.asrProvider ? String(j.asrProvider) : null); })
          .catch(function () { clearTimeout(timer); finish(null); });
      } catch (e) { clearTimeout(timer); finish(null); }
    });
  }
  function buildMarkdown(provider) {
    var meta = CLApi.metaGet(lessonId);
    var title = (meta && meta.title) || ('课时笔记 · ' + lessonId);
    var L = [];
    L.push('# ' + title, '');
    L.push('- 课时 ID：' + lessonId);
    if (R.courseId) L.push('- 课程：' + R.courseId);
    if (meta && meta.createdAt) L.push('- 日期：' + CLUI.fmtDateTime(meta.createdAt));
    L.push('- 时长：' + CLUI.fmtMs(R.durationMs));
    L.push('- 页数：' + (R.slidesPageCount != null ? '课件 ' + R.slidesPageCount + ' 页 / ' : '') +
      '对齐 ' + R.pages.length + ' 页 · 句数：' + R.sentences.length);
    if (provider) L.push('- ASR provider：' + provider);
    L.push('- 数据模式：' + (CLApi.isOffline() ? '离线演示（内置样例＋本机纠错/标记，非真实转写）' : '在线后端'));
    L.push('- 导出时间：' + CLUI.fmtDateTime(new Date().toISOString()));
    L.push('');
    if (!R.pages.length && !R.sentences.length) {
      L.push('> 本课时没有转写句，暂无可导出的笔记内容。', '');
    } else {
    if (!R.sentences.length) {
      L.push('> 本课时没有转写句（如静音录屏）：以下为画面 OCR＋AI 提炼的逐页学习笔记。', '');
    }
    R.pages.forEach(function (p) {
      var note = pageNote(p);
      var vp = visualOf(p);
      var kp = knowledgePointOf(p);
      L.push('## 第 ' + p.pageNo + ' 页' + (p.title ? ' · ' + p.title : (note ? ' · ' + kp : '')), '');
      var bits = ['时间 ' + CLUI.fmtMs(p.startMs) + ' – ' + CLUI.fmtMs(p.endMs),
        '置信 ' + Number(p.confidence).toFixed(2)];
      if (vp && vp.frameUrl) {
        bits.push('画面帧：' + (vp.kind === 'board' ? '板书' : '幻灯') +
          ' ' + CLUI.fmtMs(vp.t0Ms) + '–' + CLUI.fmtMs(vp.t1Ms));
      }
      if (p.revisited) bits.push('有回翻');
      if (note) bits.push('讲解依据：' + (note.source === 'ocr' ? '画面 OCR'
        : note.source === 'sentence' ? '课堂原句' : (note.source || '—')));
      L.push('_' + bits.join(' · ') + '_', '');
      if (note && note.knowledgePoint && note.knowledgePoint !== p.title) {
        L.push('**知识点**：' + note.knowledgePoint, '');
      }
      if (note && note.explanation) L.push('**讲解**：' + note.explanation, '');
      if (note && (note.keyPoints || []).length) {
        L.push('**讲解要点**：');
        note.keyPoints.forEach(function (k, i) { L.push((i + 1) + '. ' + k); });
        L.push('');
      }
      if (note && note.deepDive) L.push('**知识扩展**：' + note.deepDive, '');
      if (note && (note.pitfalls || []).length) {
        L.push('**易错提醒**：');
        note.pitfalls.forEach(function (k) { L.push('- ' + k); });
        L.push('');
      }
      var rows = R.sentences.filter(function (s) { return s.pageNo === p.pageNo && s.alignState !== 'gap'; });
      if (rows.length) {
        rows.forEach(function (s) { L.push(sentenceLine(s)); });
      } else if ((p.points || []).length) {
        p.points.forEach(function (pt) { L.push('- ' + pt.text); });
      } else if (!note) {
        L.push('（本页没有对齐的转写句）');
      }
      L.push('');
    });
    var unaligned = R.sentences.filter(function (s) { return s.alignState === 'gap' || s.pageNo == null; });
    if (unaligned.length) {
      L.push('## 未对齐片段', '');
      L.push('_以下句子没有对应课件页（拓展/板书），不强行挂页。_', '');
      unaligned.forEach(function (s) { L.push(sentenceLine(s)); });
      L.push('');
    }
    var exts = R.extensions || [];
    if (exts.length) {
      L.push('## 拓展 / 板书段', '');
      exts.forEach(function (x) {
        L.push('- **' + (EXT_KIND[x.kind] || x.kind) + '** [' + CLUI.fmtMs(x.startMs) + ' – ' +
          CLUI.fmtMs(x.endMs) + ']' + (x.note ? '：' + x.note : ''));
        if ((x.sentenceIds || []).length) L.push('  - 关联句：' + x.sentenceIds.join('、'));
      });
      L.push('');
    }
    var doubts = R.doubts || [];
    L.push('## ❓ 没听懂清单', '');
    if (!doubts.length) {
      L.push('（本课没有疑点锚。）', '');
    } else {
      doubts.forEach(function (d) {
        var s = d.sentenceId ? sentById[d.sentenceId] : null;
        var where = d.pageNo != null ? '第 ' + d.pageNo + ' 页' : '未对齐';
        var text = s ? s.text : (d.sentenceId ? '句 ' + d.sentenceId + '（未找到）' : '待映射（任务未完成）');
        var status = d.resolved ? '已弄懂 ✓' : '未解决';
        L.push('- [' + CLUI.fmtMs(d.atMs) + '] ' + where + ' · ' + text + ' —— ' + status +
          (d.note ? '（备注：' + d.note + '）' : ''));
      });
      L.push('');
    }
    }
    L.push('---', '');
    L.push('生成时间：' + new Date().toISOString() + ' · 由 ClassLens 导出（课镜 · 可验证的 AI 课堂记录）');
    return L.join('\n') + '\n';
  }
  $('export-md-btn').addEventListener('click', function () {
    if (!R) { CLUI.toast('课时结果尚未加载完成，请稍候再导出', 'warn'); return; }
    var btn = this;
    btn.disabled = true;
    fetchAsrProvider().then(function (provider) {
      var name = exportBaseName() + '-笔记.md';
      var blob = new Blob([buildMarkdown(provider)], { type: 'text/markdown;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      btn.disabled = false;
      CLUI.toast('已导出 Markdown 笔记：' + name, 'ok');
    }, function () {
      btn.disabled = false;
      CLUI.toast('导出失败，请重试', 'err');
    });
  });

  /* ================= 启动 ================= */
  CLApi.getLessonResult(lessonId).then(function (result) {
    R = result;
    sentById = {};
    R.sentences.forEach(function (s) { sentById[s.id] = s; });
    R.doubts = R.doubts || [];
    R.extensions = R.extensions || [];
    renderHeader();
    renderPages();
    renderSentences();
    renderDoubts();
    renderTrust();
    refreshStats();
    setupAudio();
    loadStudyNotes();
    var seekMsParam = Number(CLUI.qs('seekMs') || 0);
    if (seekMsParam > 0) {
      setTimeout(function () {
        if (seekToMsAndFlash(seekMsParam)) CLUI.toast('已定位到课堂原句 ' + CLUI.fmtMs(seekMsParam) + ' 附近（点原句行可回听音频）', 'ok');
      }, 220);
    }
  }).catch(function (err) {
    $('load-error').textContent = '课时结果加载失败：' + ((err && err.message) || err);
    $('load-error').classList.remove('hidden');
  });
})();
