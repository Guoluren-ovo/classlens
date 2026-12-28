/**
 * 课镜 ClassLens · API 层（契约 v0.2.1 已冻结）
 * - baseURL 可配置：localStorage['classlens.apiBase']，默认 http://127.0.0.1:8000
 * - fetch 失败（网络不可达）自动降级离线演示：GET 结果回退 web/mock/lesson-result.json，
 *   上传/任务/疑点/纠错/统计在本地做"显式标注的模拟"，保证流程可演示。
 * - 离线模式由 UI 顶部横幅诚实标注，不假装真实数据。
 * - 手动强制离线：localStorage['classlens.forceOffline']='1'（首页可勾选，e2e 用）。
 * 暴露全局 window.CLApi。所有时间字段毫秒整数；页码从 1 开始；置信度 <0.6 标黄。
 */
(function () {
  'use strict';
  var DEFAULT_BASE = 'http://127.0.0.1:8000';
  var LS_BASE = 'classlens.apiBase';
  var LS_FORCE = 'classlens.forceOffline';
  var LS_LESSONS = 'classlens.lessons';
  var LS_TOKEN = 'classlens.authToken';
  var LOW_CONFIDENCE = 0.6;
  var authState = { user: null, profile: null };
  var JOB_STAGE_TEXT = {
    queued: '排队中', transcribing: '正在转写音频', aligning: '正在按课件页切分',
    generating: '正在生成笔记', done: '已完成', failed: '处理失败',
    // v0.4.0-draft：video2lesson 专属阶段
    demuxing: '正在分离视频音轨', framing: '正在抽取画面帧', ocr: '正在识别画面文字'
  };

  var state = {
    base: (localStorage.getItem(LS_BASE) || DEFAULT_BASE).replace(/\/+$/, ''),
    mode: 'unknown', // unknown | online | offline
    reason: '',
    fallbackNotice: '' // 在线但个别接口回退样例时的说明
  };

  function emit() {
    window.dispatchEvent(new CustomEvent('cl-mode', { detail: state }));
  }
  function setMode(mode, reason) {
    state.mode = mode; state.reason = reason || '';
    if (mode !== 'offline') state.fallbackNotice = '';
    emit();
  }
  function forcedOffline() { return localStorage.getItem(LS_FORCE) === '1'; }
  function isOffline() { return forcedOffline() || state.mode === 'offline'; }
  function offlineErr() {
    var e = new Error('离线演示模式：后端不可达');
    e.offline = true;
    return e;
  }
  function enc(s) { return encodeURIComponent(s); }
  function rand(n) {
    var s = '';
    for (var i = 0; i < (n || 6); i++) s += '0123456789abcdef'[Math.floor(Math.random() * 16)];
    return s;
  }

  function getToken() {
    try { return localStorage.getItem(LS_TOKEN) || ''; } catch (e) { return ''; }
  }
  function setToken(t) {
    try { if (t) localStorage.setItem(LS_TOKEN, t); else localStorage.removeItem(LS_TOKEN); } catch (e) { /* 隐私模式降级 */ }
  }
  function emitAuth() {
    window.dispatchEvent(new CustomEvent('cl-auth', { detail: authState }));
  }
  function clearAuthLocal() {
    setToken('');
    authState.user = null; authState.profile = null;
    emitAuth();
  }
  function offlineFeatureErr(msg) {
    var e = new Error(msg || '离线演示模式：该功能需要连接后端服务');
    e.offline = true;
    return e;
  }

  /* ---------- 底层请求 ---------- */
  function rawFetch(path, opts, timeoutMs) {
    opts = opts || {};
    var ctrl = new AbortController();
    var timer = timeoutMs > 0 ? setTimeout(function () { ctrl.abort(); }, timeoutMs) : null;
    var headers = {};
    if (opts.headers) Object.keys(opts.headers).forEach(function (k) { headers[k] = opts.headers[k]; });
    var tk = getToken();
    if (tk && !headers.Authorization && !headers.authorization) headers.Authorization = 'Bearer ' + tk;
    opts.headers = headers;
    opts.signal = ctrl.signal;
    return fetch(state.base + path, opts).then(function (res) {
      if (timer) clearTimeout(timer);
      return res;
    }, function (err) {
      if (timer) clearTimeout(timer);
      throw err;
    });
  }

  /** JSON 请求。网络错误 → 置离线并抛 e.offline=true；HTTP 错误 → 抛 e.status/e.code/e.body。 */
  function request(path, opts, timeoutMs) {
    if (isOffline()) return Promise.reject(offlineErr());
    return rawFetch(path, opts, timeoutMs == null ? 5000 : timeoutMs).then(function (res) {
      if (state.mode !== 'online') setMode('online', '');
      if (res.status === 204) return null;
      return res.json().catch(function () { return null; }).then(function (body) {
        if (!res.ok) {
          var e = new Error((body && body.message) || ('HTTP ' + res.status));
          e.status = res.status; e.code = body && body.code;
          e.body = body; // v0.2.1：409 响应体含必填 jobId，供上层续接轮询
          if (res.status === 401 && body && body.code === 'AUTH_INVALID') clearAuthLocal();
          throw e;
        }
        return body;
      });
    }, function (err) {
      if (err && err.status) throw err;
      setMode('offline', '后端不可达（' + (err && err.message ? err.message : err) + '）');
      throw offlineErr();
    });
  }

  function jsonOpts(method, body) {
    return { method: method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  }

  /* ---------- 离线本地存储 ---------- */
  var off = {
    get: function (k, d) {
      try {
        var v = JSON.parse(localStorage.getItem('classlens.off.' + k));
        return v == null ? d : v;
      } catch (e) { return d; }
    },
    set: function (k, v) { localStorage.setItem('classlens.off.' + k, JSON.stringify(v)); }
  };
  function corrStore(lessonId) {
    return off.get('corr.' + lessonId, { text: {}, resolved: [], count: 0, anchors: [] });
  }
  function marksStore(lessonId) { return off.get('marks.' + lessonId, []); }

  /* ---------- mock 缓存 ---------- */
  var _mockResult = null, _mockStats = null;
  function mockResult() {
    if (!_mockResult) {
      _mockResult = fetch('mock/lesson-result.json').then(function (r) {
        if (!r.ok) throw new Error('内置样例加载失败 HTTP ' + r.status);
        return r.json();
      });
    }
    return _mockResult;
  }
  function mockStats() {
    if (!_mockStats) {
      _mockStats = fetch('mock/course-stats.json').then(function (r) {
        if (!r.ok) throw new Error('内置课程统计样例加载失败 HTTP ' + r.status);
        return r.json();
      });
    }
    return _mockStats;
  }

  function nearestSentence(sentences, atMs) {
    var best = null, bestD = Infinity;
    sentences.forEach(function (s) {
      var d = Math.abs(s.startMs - atMs);
      if (d < bestD) { bestD = d; best = s; }
    });
    return best;
  }

  /* ---------- 离线画面帧 mock（v0.4.0-draft video2lesson：确定性 SVG data 帧，显式演示口径） ---------- */
  var MOCK_FRAMES = [
    { pageId: 'vp_01', kind: 'slide', t0Ms: 240000, t1Ms: 610000, title: '导数与极限的复习', ocrText: '可导必连续，连续不一定可导\n求极限前先判类型', ocrConfidence: 0.92 },
    { pageId: 'vp_02', kind: 'slide', t0Ms: 612000, t1Ms: 845000, title: '洛必达法则', ocrText: '使用前验证 0/0 或 ∞/∞ 型\n每步重新验证条件', ocrConfidence: 0.88 },
    { pageId: 'vp_03', kind: 'board', t0Ms: 1150000, t1Ms: 1230000, title: '板书：辅助函数构造', ocrText: '构造 F(x)=f(x)-g(x)\n（板书潦草，识别不全）', ocrConfidence: 0.45 }
  ];
  function xmlEsc(s) {
    return String(s == null ? '' : s).replace(/[&<>]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c];
    });
  }
  function fmtT(ms) {
    var s = Math.max(0, Math.round(ms / 1000));
    return pad2(Math.floor(s / 60)) + ':' + pad2(s % 60);
  }
  /** 确定性 SVG data 帧：离线无后端也能渲染，帧内自带"离线模拟帧/演示口径"标注。 */
  function offlineFrameUrl(f) {
    var bg = f.kind === 'board' ? '#243b33' : '#f5f7fb';
    var ink = f.kind === 'board' ? '#d7f0e4' : '#17324d';
    var lines = String(f.ocrText || '').split('\n');
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360">' +
      '<rect width="640" height="360" fill="' + bg + '"/>' +
      '<text x="32" y="56" font-size="26" font-family="sans-serif" fill="' + ink + '">' + xmlEsc(f.title) + '</text>' +
      lines.map(function (l, i) {
        return '<text x="32" y="' + (120 + i * 44) + '" font-size="22" font-family="sans-serif" fill="' + ink + '">' + xmlEsc(l) + '</text>';
      }).join('') +
      '<text x="32" y="332" font-size="14" font-family="monospace" fill="' + ink + '">离线模拟帧 ' + xmlEsc(f.pageId) + ' · ' + fmtT(f.t0Ms) + ' · 演示口径</text>' +
      '</svg>';
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  }
  function mockVisualPages() {
    return MOCK_FRAMES.map(function (f) {
      var badges = ['mock-ocr'];
      if (f.ocrConfidence < LOW_CONFIDENCE) badges.push('low-confidence');
      return {
        pageId: f.pageId, t0Ms: f.t0Ms, t1Ms: f.t1Ms, kind: f.kind,
        frameUrl: offlineFrameUrl(f), ocrText: f.ocrText, ocrConfidence: f.ocrConfidence,
        badges: badges
      };
    });
  }

  /** 离线样例结果：mock + 本地疑点锚映射 + 本地纠错（全部为本地模拟，横幅已标注）。 */
  function offlineResult(lessonId, courseId, sourceKindHint) {
    return mockResult().then(function (mock) {
      var r = JSON.parse(JSON.stringify(mock));
      var isSample = lessonId === mock.lessonId;
      r.lessonId = lessonId;
      var meta = metaGet(lessonId);
      r.courseId = courseId || (meta && meta.courseId) || (isSample ? mock.courseId : null);

      var corr = corrStore(lessonId);
      // 本地纠错回写
      r.sentences.forEach(function (s) {
        if (corr.text[s.id] != null) { s.text = corr.text[s.id]; s.corrected = true; }
      });
      // 疑点锚 → 最近句映射（模拟后端对齐后的映射）
      var marks = marksStore(lessonId);
      var localDoubts = marks.map(function (m, i) {
        var near = nearestSentence(r.sentences, m.atMs);
        var markId = m.markId || ('mk_' + String(i + 1).padStart(2, '0'));
        return {
          markId: markId, atMs: m.atMs, note: m.note || undefined,
          sentenceId: near ? near.id : null, pageNo: near ? near.pageNo : null,
          resolved: corr.resolved.indexOf(markId) >= 0
        };
      });
      if (isSample) {
        r.doubts = (mock.doubts || []).map(function (d) {
          return Object.assign({}, d, { resolved: corr.resolved.indexOf(d.markId) >= 0 || !!d.resolved });
        }).concat(localDoubts);
      } else {
        r.doubts = localDoubts;
      }
      // trustReport 按实际句子/页重算（口径与契约一致）
      var low = r.sentences.filter(function (s) { return s.confidence < LOW_CONFIDENCE; }).length;
      r.trustReport = {
        sentenceCount: r.sentences.length,
        highConfidenceSentences: r.sentences.length - low,
        lowConfidenceSentences: low,
        boundaryCount: r.pages.length,
        lowConfidenceBoundaries: r.pages.filter(function (p) { return p.confidence < LOW_CONFIDENCE; }).length,
        extensionSentenceCount: r.sentences.filter(function (s) { return s.alignState === 'gap' || s.pageNo == null; }).length,
        generatedAt: new Date().toISOString()
      };
      r.audioPolicy = { retention: 'ephemeral', serverDeletedAt: new Date().toISOString() };
      // v0.4.0-draft：视频课时携带 visualPages（离线为确定性 mock 帧，演示口径）
      r.sourceKind = sourceKindHint || (meta && meta.sourceKind) || 'audio';
      r.visualPages = r.sourceKind === 'video' ? mockVisualPages() : [];
      return r;
    });
  }

  /* ---------- 离线任务模拟（按创建时间推进，刷新页面也能恢复） ---------- */
  function offlineJobView(j) {
    var age = Date.now() - new Date(j.createdAt).getTime();
    var isVideoJob = j.type === 'video2lesson';
    var stages = isVideoJob ? [
      [1200, 'queued', 6], [2400, 'demuxing', 18], [3800, 'transcribing', 40],
      [5000, 'framing', 58], [6200, 'ocr', 72], [7400, 'aligning', 85], [8600, 'generating', 93]
    ] : [
      [1200, 'queued', 8], [2800, 'transcribing', 35],
      [4200, 'aligning', 62], [5400, 'generating', 85]
    ];
    var doneAt = isVideoJob ? 9800 : 5400;
    var status = 'done', progress = 100;
    for (var i = 0; i < stages.length; i++) {
      if (age < stages[i][0]) { status = stages[i][1]; progress = stages[i][2]; break; }
    }
    var job = {
      jobId: j.jobId, lessonId: j.lessonId, status: status, progress: progress,
      stage: JOB_STAGE_TEXT[status] + '（离线模拟）', createdAt: j.createdAt,
      finishedAt: status === 'done' ? new Date(new Date(j.createdAt).getTime() + doneAt).toISOString() : null
    };
    if (status === 'done') {
      return offlineResult(j.lessonId, j.courseId, isVideoJob ? 'video' : null).then(function (r) { job.result = r; return job; });
    }
    return Promise.resolve(job);
  }

  /* ---------- 课时元数据（本机记录；契约无课程列表接口） ---------- */
  function metaList() {
    try { return JSON.parse(localStorage.getItem(LS_LESSONS) || '[]'); } catch (e) { return []; }
  }
  function metaGet(lessonId) {
    return metaList().filter(function (m) { return m.lessonId === lessonId; })[0] || null;
  }
  function metaUpsert(m) {
    var list = metaList();
    var i = list.findIndex(function (x) { return x.lessonId === m.lessonId; });
    if (i >= 0) list[i] = Object.assign({}, list[i], m);
    else list.unshift(m);
    localStorage.setItem(LS_LESSONS, JSON.stringify(list));
    // 跨标签页「最近学习」实时刷新信号（首页监听 storage 事件立即重拉列表）
    try { localStorage.setItem('classlens.lessonsPing', String(Date.now())); } catch (e) { /* ignore */ }
  }
  function metaRemove(lessonId) {
    localStorage.setItem(LS_LESSONS, JSON.stringify(metaList().filter(function (m) { return m.lessonId !== lessonId; })));
  }

  /* ---------- 公共 API ---------- */
  function getLessonResult(lessonId) {
    if (isOffline()) return offlineResult(lessonId);
    return request('/api/v1/lessons/' + enc(lessonId) + '/result', { method: 'GET' }).catch(function (e) {
      if (e.offline) return offlineResult(lessonId);
      if (e.status === 404) {
        state.fallbackNotice = '后端没有课时 ' + lessonId + ' 的结果，当前展示内置样例数据。';
        emit();
        return offlineResult(lessonId);
      }
      throw e;
    });
  }

  function uploadAsset(lessonId, kind, file, durationMs) {
    if (isOffline()) return Promise.resolve(simAsset(lessonId, kind, file, durationMs));
    var fd = new FormData();
    fd.append('lessonId', lessonId);
    fd.append('kind', kind);
    fd.append('file', file, file.name || (lessonId + (kind === 'audio' ? '.webm' : kind === 'video' ? '.mp4' : '.bin')));
    return request('/api/v1/uploads', { method: 'POST', body: fd }, 0).catch(function (e) {
      if (e.offline) return simAsset(lessonId, kind, file, durationMs);
      throw e;
    });
  }
  function simAsset(lessonId, kind, file, durationMs) {
    var a = {
      assetId: 'ast_off_' + rand(4), lessonId: lessonId, kind: kind,
      filename: file.name || (lessonId + '.audio'), size: file.size,
      mime: file.type || (kind === 'audio' ? 'audio/webm' : kind === 'video' ? 'video/mp4' : 'application/octet-stream')
    };
    if ((kind === 'audio' || kind === 'video') && durationMs != null) a.durationMs = Math.round(durationMs);
    return a;
  }

  function createJob(req) {
    if (isOffline()) return Promise.resolve(simCreateJob(req));
    return request('/api/v1/jobs', jsonOpts('POST', req)).catch(function (e) {
      if (e.offline) return simCreateJob(req);
      throw e; // 409/422 等真实业务错误照实抛出
    });
  }
  function simCreateJob(req) {
    var j = {
      jobId: 'job_off_' + rand(6), lessonId: req.lessonId, courseId: req.courseId || null,
      type: req.type || 'align', createdAt: new Date().toISOString()
    };
    if (req.videoAssetId) j.videoAssetId = req.videoAssetId;
    if (req.options) j.options = req.options;
    var jobs = off.get('jobs', {});
    jobs[j.jobId] = j;
    off.set('jobs', jobs);
    return {
      jobId: j.jobId, lessonId: j.lessonId, status: 'queued', progress: 0,
      stage: JOB_STAGE_TEXT.queued + '（离线模拟）', createdAt: j.createdAt, finishedAt: null
    };
  }

  function getJob(jobId) {
    var jobs = off.get('jobs', {});
    if (isOffline()) {
      if (jobs[jobId]) return offlineJobView(jobs[jobId]);
      // 在线创建的任务掉线后：按本机课时记录直接展示样例结果（显式标注）
      var lid = off.get('jobLesson.' + jobId, null);
      if (lid) {
        return offlineResult(lid).then(function (r) {
          return {
            jobId: jobId, lessonId: lid, status: 'done', progress: 100,
            stage: '离线演示：无法查询真实任务，展示样例结果', createdAt: new Date().toISOString(),
            finishedAt: new Date().toISOString(), result: r
          };
        });
      }
      return Promise.reject(new Error('离线演示模式下找不到任务 ' + jobId));
    }
    return request('/api/v1/jobs/' + enc(jobId), { method: 'GET' }).catch(function (e) {
      if (e.offline && jobs[jobId]) return offlineJobView(jobs[jobId]);
      throw e;
    });
  }
  /** 在线创建任务成功后也记一份 jobId→lessonId，掉线时可降级 */
  function rememberJob(jobId, lessonId) { off.set('jobLesson.' + jobId, lessonId); }

  function postMarks(lessonId, marks) {
    if (isOffline()) return Promise.resolve(simMarks(lessonId, marks));
    return request('/api/v1/lessons/' + enc(lessonId) + '/marks', jsonOpts('POST', { marks: marks })).catch(function (e) {
      if (e.offline) return simMarks(lessonId, marks);
      throw e;
    });
  }
  function simMarks(lessonId, marks) {
    var stored = marksStore(lessonId);
    marks.forEach(function (m, i) {
      stored.push({ markId: 'mk_' + String(stored.length + 1).padStart(2, '0'), atMs: m.atMs, note: m.note });
    });
    off.set('marks.' + lessonId, stored);
    return { saved: marks.length };
  }

  function patchCorrections(lessonId, req) {
    if (isOffline()) return Promise.resolve(simCorrections(lessonId, req));
    return request('/api/v1/lessons/' + enc(lessonId) + '/corrections', jsonOpts('PATCH', req)).catch(function (e) {
      if (e.offline) return simCorrections(lessonId, req);
      throw e;
    });
  }
  function diffWords(oldText, newText) {
    function grams(s) {
      var set = new Set();
      var runs = (s || '').match(/[\u4e00-\u9fff]{2,}|[A-Za-z]{2,}/g) || [];
      runs.forEach(function (r) {
        for (var n = 2; n <= Math.min(4, r.length); n++)
          for (var i = 0; i + n <= r.length; i++) set.add(r.slice(i, i + n));
      });
      return set;
    }
    var o = grams(oldText), w = grams(newText), out = [];
    w.forEach(function (g) { if (!o.has(g) && out.length < 3) out.push(g); });
    return out;
  }
  function simCorrections(lessonId, req) {
    // 先取当前离线结果，拿到每句的"旧文本"用于差异词提取
    return offlineResult(lessonId).then(function (current) {
      var byId = {};
      current.sentences.forEach(function (s) { byId[s.id] = s.text; });
      var corr = corrStore(lessonId);
      var learned = [];
      (req.textFixes || []).forEach(function (f) {
        learned = learned.concat(diffWords(byId[f.sentenceId], f.text));
        corr.text[f.sentenceId] = f.text;
      });
      (req.anchorFixes || []).forEach(function (f) { corr.anchors.push(f); });
      (req.doubtResolves || []).forEach(function (id) {
        if (corr.resolved.indexOf(id) < 0) corr.resolved.push(id);
      });
      corr.count += (req.textFixes || []).length + (req.anchorFixes || []).length;
      off.set('corr.' + lessonId, corr);
      // 学习闭环：纠错计入本机活动积分与今日任务（离线口径）
      var appliedN = (req.textFixes || []).length + (req.anchorFixes || []).length + (req.doubtResolves || []).length;
      bumpActivity('corrections', appliedN);
      var daily = todayDaily();
      daily.resolved += (req.doubtResolves || []).length;
      off.set('daily.' + todayStr(), daily);
      learned = Array.from(new Set(learned)).slice(0, 3);
      var applied = (req.textFixes || []).length + (req.anchorFixes || []).length + (req.doubtResolves || []).length;
      return {
        applied: applied, wordlistUpdated: learned.length > 0, learnedWords: learned,
        message: learned.length > 0
          ? '已学会 ' + learned.length + ' 个词，同一课程下次课自动生效（离线模拟）'
          : '纠错已保存到本机（离线模拟，未提取到新词）'
      };
    });
  }

  function getCourseStats(courseId) {
    if (isOffline()) return offlineStats(courseId);
    return request('/api/v1/courses/' + enc(courseId) + '/stats', { method: 'GET' }).catch(function (e) {
      if (e.offline) return offlineStats(courseId);
      if (e.status === 404) return { courseId: courseId, sessions: [] };
      throw e;
    });
  }
  function offlineStats(courseId) {
    return mockStats().then(function (mock) {
      var stats = JSON.parse(JSON.stringify(mock));
      stats.courseId = courseId;
      if (courseId !== mock.courseId) {
        // 其他课程：只聚合本机该课程的课时纠错记录
        stats.sessions = metaList().filter(function (m) { return m.courseId === courseId; }).map(function (m) {
          var c = corrStore(m.lessonId);
          var n = m.sentenceCount || 0;
          return {
            lessonId: m.lessonId, createdAt: m.createdAt, sentenceCount: n,
            correctionCount: c.count, correctionsPer100: n ? Math.round(c.count / n * 1000) / 10 : 0
          };
        });
        return stats;
      }
      stats.sessions.forEach(function (s) {
        var c = corrStore(s.lessonId);
        if (c.count > 0) {
          s.correctionCount += c.count;
          s.correctionsPer100 = s.sentenceCount ? Math.round(s.correctionCount / s.sentenceCount * 1000) / 10 : 0;
        }
      });
      return stats;
    });
  }

  function deleteServerAudio(lessonId) {
    if (isOffline()) return Promise.resolve({ simulated: true });
    return request('/api/v1/lessons/' + enc(lessonId) + '/audio', { method: 'DELETE' }).catch(function (e) {
      if (e.offline) return { simulated: true };
      throw e;
    });
  }

  /** 探测后端：任何 HTTP 响应（含 404）都说明服务可达 */
  function probe() {
    if (forcedOffline()) return Promise.resolve({ reachable: false, reason: '已手动开启离线演示' });
    return rawFetch('/api/v1/jobs/__probe__', { method: 'GET' }, 2500).then(function (res) {
      setMode('online', '');
      return { reachable: true, status: res.status };
    }, function (err) {
      setMode('offline', '后端不可达（' + (err && err.message ? err.message : err) + '）');
      return { reachable: false, reason: state.reason };
    });
  }

  function setBase(v) {
    state.base = (v || DEFAULT_BASE).trim().replace(/\/+$/, '');
    localStorage.setItem(LS_BASE, state.base);
    setMode('unknown', '');
  }
  function setForceOffline(on) {
    if (on) { localStorage.setItem(LS_FORCE, '1'); setMode('offline', '手动开启离线演示'); }
    else { localStorage.removeItem(LS_FORCE); setMode('unknown', ''); }
  }

  /* ================= 学习闭环（契约 v0.3.0-draft） =================
   * 在线分支按契约调新端点；离线分支用 web/mock/learning.json ＋ localStorage
   * 状态机实现完整闭环（解释/资源/出题/判分/计划/结业测试/画像/签到/分区），
   * 计划 done、解释、画像、签到均存本机，刷新可恢复。离线 409/201 语义在此模拟。 */
  var _mockLearning = null;
  function mockLearning() {
    if (!_mockLearning) {
      _mockLearning = fetch('mock/learning.json').then(function (r) {
        if (!r.ok) throw new Error('内置学习演示数据加载失败 HTTP ' + r.status);
        return r.json();
      });
    }
    return _mockLearning;
  }
  function pad2(n) { return String(n).padStart(2, '0'); }
  function todayStr() {
    var d = new Date();
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }
  function dateShift(dayStr, delta) {
    var p = dayStr.split('-');
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]) + delta);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }
  function httpErr(status, code, message, body) {
    var e = new Error(message);
    e.status = status; e.code = code; e.body = body || { code: code, message: message };
    return e;
  }
  function activity() {
    return off.get('activity', { explanations: 0, quizzesPassed: 0, corrections: 0, checkins: 0 });
  }
  function bumpActivity(k, n) {
    if (!n) return;
    var a = activity(); a[k] = (a[k] || 0) + n; off.set('activity', a);
  }
  function todayDaily() {
    return off.get('daily.' + todayStr(), { resolved: 0, quizPassed: 0 });
  }
  function checkinDates() { return off.get('checkinDates', []); }
  function streakFrom(dates) {
    var today = todayStr();
    var set = {}; dates.forEach(function (d) { set[d] = true; });
    var anchor = set[today] ? today : (set[dateShift(today, -1)] ? dateShift(today, -1) : null);
    if (!anchor) return 0;
    var n = 0, cur = anchor;
    while (set[cur]) { n++; cur = dateShift(cur, -1); }
    return n;
  }
  function identity() {
    return off.get('profileIdentity', null);
  }
  function computeProfile(base) {
    return mockLearning().then(function (L) {
      var id = identity() || {
        displayName: base.displayName, role: base.role, major: base.major, grade: base.grade
      };
      var a = activity();
      var points = a.explanations * 10 + a.quizzesPassed * 20 + a.corrections * 5 + a.checkins * 5;
      var dates = checkinDates();
      return {
        displayName: id.displayName, role: id.role, major: id.major, grade: id.grade,
        points: points, level: 1 + Math.floor(points / 100),
        streakDays: streakFrom(dates), checkedInToday: dates.indexOf(todayStr()) >= 0,
        activity: a
      };
    });
  }
  function getProfile() {
    if (isOffline()) return mockLearning().then(function (L) { return computeProfile(L.profile); });
    return request('/api/v1/profile', { method: 'GET' }).catch(function (e) {
      if (e.offline) return mockLearning().then(function (L) { return computeProfile(L.profile); });
      if (e.status === 404 || e.status === 405 || e.status === 501) {
        return mockLearning().then(function (L) { return computeProfile(L.profile); });
      }
      throw e;
    });
  }
  function putProfile(patch) {
    function localPut() {
      return mockLearning().then(function (L) {
        var cur = identity() || {
          displayName: L.profile.displayName, role: L.profile.role,
          major: L.profile.major, grade: L.profile.grade
        };
        ['displayName', 'role', 'major', 'grade'].forEach(function (k) {
          if (patch[k] != null && patch[k] !== '') cur[k] = patch[k];
        });
        off.set('profileIdentity', cur);
        return computeProfile(L.profile);
      });
    }
    if (isOffline()) return localPut();
    return request('/api/v1/profile', jsonOpts('PUT', patch)).then(function (p) {
      var cur = identity() || {};
      ['displayName', 'role', 'major', 'grade'].forEach(function (k) {
        if (p[k] != null) cur[k] = p[k];
      });
      off.set('profileIdentity', cur);
      return p;
    }).catch(function (e) {
      if (e.offline || e.status === 404 || e.status === 405 || e.status === 501) return localPut();
      throw e;
    });
  }
  function checkin() {
    function localCheckin() {
      var dates = checkinDates();
      var today = todayStr();
      if (dates.indexOf(today) < 0) {
        dates.push(today); dates.sort();
        off.set('checkinDates', dates);
        bumpActivity('checkins', 1);
      }
      return mockLearning().then(function (L) { return computeProfile(L.profile); });
    }
    if (isOffline()) return localCheckin();
    return request('/api/v1/profile/checkin', { method: 'POST' }).catch(function (e) {
      if (e.offline || e.status === 404 || e.status === 405 || e.status === 501) return localCheckin();
      throw e;
    });
  }
  /** 签到周历用：离线返回真实本机日期数组；在线仅能确知今日（契约无历史数组）。 */
  function getCheckinDates() {
    if (isOffline()) return Promise.resolve(checkinDates());
    return getProfile().then(function (p) { return p.checkedInToday ? [todayStr()] : []; });
  }

  function allCoursesOffline() {
    return mockLearning().then(function (L) {
      var list = L.courses.map(function (c) { return Object.assign({}, c); });
      var known = {}; list.forEach(function (c) { known[c.courseId] = true; });
      (off.get('courses', [])).forEach(function (c) {
        if (!known[c.courseId]) { list.push(c); known[c.courseId] = true; }
      });
      // 本机课时带出的课程（分区维度取当前画像，诚实标注为本机记录）
      var id = identity() || { major: L.profile.major, grade: L.profile.grade };
      var counts = {};
      metaList().forEach(function (m) {
        if (m.courseId && !known[m.courseId]) counts[m.courseId] = (counts[m.courseId] || 0) + 1;
      });
      Object.keys(counts).forEach(function (cid) {
        list.push({ courseId: cid, title: cid, major: id.major, grade: id.grade, lessonCount: counts[cid] });
      });
      return list;
    });
  }
  function listCourses(params) {
    params = params || {};
    function local() {
      return allCoursesOffline().then(function (list) {
        if (params.major) list = list.filter(function (c) { return c.major === params.major; });
        if (params.grade) list = list.filter(function (c) { return c.grade === params.grade; });
        return { items: list };
      });
    }
    if (isOffline()) return local();
    var q = [];
    if (params.major) q.push('major=' + enc(params.major));
    if (params.grade) q.push('grade=' + enc(params.grade));
    return request('/api/v1/courses' + (q.length ? '?' + q.join('&') : ''), { method: 'GET' }).catch(function (e) {
      if (e.offline || e.status === 404 || e.status === 501) return local();
      throw e;
    });
  }
  function createCourse(body) {
    function local() {
      var c = {
        courseId: body.courseId || ('crs_off_' + rand(6)),
        title: body.title, major: body.major, grade: body.grade, lessonCount: 0
      };
      var list = off.get('courses', []);
      if (!list.some(function (x) { return x.courseId === c.courseId; })) list.push(c);
      off.set('courses', list);
      return c;
    }
    if (isOffline()) return Promise.resolve(local());
    return request('/api/v1/courses', jsonOpts('POST', body)).catch(function (e) {
      if (e.offline || e.status === 404 || e.status === 501) return local();
      throw e;
    });
  }

  function planProgressOf(lessonId) {
    var plan = off.get('plan.' + lessonId, null);
    if (!plan || !plan.items || !plan.items.length) return null;
    var done = plan.items.filter(function (i) { return i.status === 'done'; }).length;
    return Math.round(done / plan.items.length * 100) / 100;
  }
  function localLessonSummaries() {
    return metaList().map(function (m) {
      var corr = corrStore(m.lessonId);
      var marks = marksStore(m.lessonId);
      var unresolved = marks.filter(function (mk) {
        var mid = mk.markId; return corr.resolved.indexOf(mid) < 0;
      }).length;
      return {
        lessonId: m.lessonId, courseId: m.courseId || null, title: m.title || null,
        createdAt: m.createdAt, durationMs: m.durationMs || 0,
        sentenceCount: m.sentenceCount || 0, doubtUnresolved: unresolved,
        planProgress: planProgressOf(m.lessonId)
      };
    });
  }
  function listLessons(params) {
    params = params || {};
    function local(includeDemo) {
      return mockLearning().then(function (L) {
        var courseMajor = {};
        L.courses.forEach(function (c) { courseMajor[c.courseId] = c; });
        var items = [];
        if (includeDemo) {
          L.lessons.forEach(function (les) {
            var it = Object.assign({}, les);
            if (it.lessonId === 'les_20261215_001') {
              var corr = corrStore(it.lessonId);
              it.doubtUnresolved = (L.lessons[0].doubtUnresolved || 0);
              if (corr.resolved.indexOf('mk_01') >= 0) it.doubtUnresolved = Math.max(0, it.doubtUnresolved - 1);
            }
            it.planProgress = planProgressOf(it.lessonId);
            items.push(it);
          });
        }
        var demoIds = {}; L.lessons.forEach(function (x) { demoIds[x.lessonId] = true; });
        localLessonSummaries().forEach(function (s) { if (!demoIds[s.lessonId]) items.push(s); });
        if (params.courseId) items = items.filter(function (x) { return x.courseId === params.courseId; });
        if (params.major) items = items.filter(function (x) {
          var c = courseMajor[x.courseId]; return c && c.major === params.major;
        });
        if (params.grade) items = items.filter(function (x) {
          var c = courseMajor[x.courseId]; return c && c.grade === params.grade;
        });
        items.sort(function (a, b) { return (b.createdAt || '').localeCompare(a.createdAt || ''); });
        return { items: items };
      });
    }
    if (isOffline()) return local(true);
    var q = [];
    if (params.courseId) q.push('courseId=' + enc(params.courseId));
    if (params.major) q.push('major=' + enc(params.major));
    if (params.grade) q.push('grade=' + enc(params.grade));
    return request('/api/v1/lessons' + (q.length ? '?' + q.join('&') : ''), { method: 'GET' }).catch(function (e) {
      if (e.offline) return local(true);
      if (e.status === 404 || e.status === 501) return local(false);
      throw e;
    });
  }
  function demoLessonIds() {
    return mockLearning().then(function (L) { return L.lessons.map(function (x) { return x.lessonId; }); });
  }

  function explain(lessonId, req) {
    req = req || {};
    if (!req.sentenceId && !req.doubtMarkId && !req.question) {
      return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'sentenceId/doubtMarkId/question 至少给一个'));
    }
    function local() {
      return mockLearning().then(function (L) {
        var canned = (req.sentenceId && L.explanations[req.sentenceId]) ||
          (req.doubtMarkId && L.explanations[req.doubtMarkId]);
        var finish = function (text, keywords) {
          var exp = {
            id: 'exp_off_' + rand(6), lessonId: lessonId,
            sentenceId: req.sentenceId || (canned && canned.sentenceId) || null,
            doubtMarkId: req.doubtMarkId || null,
            text: text, keywords: keywords, provider: 'mock', createdAt: new Date().toISOString()
          };
          var store = off.get('explanations.' + lessonId, []);
          store.push(exp); off.set('explanations.' + lessonId, store);
          bumpActivity('explanations', 1);
          return exp;
        };
        if (canned) return finish(canned.text, canned.keywords.slice());
        return offlineResult(lessonId).then(function (r) {
          var s = null;
          if (req.sentenceId) s = r.sentences.filter(function (x) { return x.id === req.sentenceId; })[0];
          if (!s && req.doubtMarkId) {
            var d = r.doubts.filter(function (x) { return x.markId === req.doubtMarkId; })[0];
            if (d && d.sentenceId) s = r.sentences.filter(function (x) { return x.id === d.sentenceId; })[0];
          }
          var sentText = s ? s.text : (req.question || '该知识点');
          var text = L.explanations.fallback.text.replace('{sentence}', sentText);
          if (req.question) text += '\n追问：' + req.question;
          var kws = [];
          L.resources.forEach(function (res) {
            res.tags.forEach(function (t) {
              if (sentText.indexOf(t) >= 0 && kws.indexOf(t) < 0) kws.push(t);
            });
          });
          if (!kws.length) kws = ['课堂笔记'];
          return finish(text, kws.slice(0, 4));
        });
      });
    }
    if (isOffline()) return local();
    return request('/api/v1/lessons/' + enc(lessonId) + '/explanations', jsonOpts('POST', req)).then(function (exp) {
      var store = off.get('explanations.' + lessonId, []);
      store.push(exp); off.set('explanations.' + lessonId, store);
      return exp;
    }).catch(function (e) {
      if (e.offline) return local();
      throw e;
    });
  }
  function cachedExplanations(lessonId) { return off.get('explanations.' + lessonId, []); }

  /* ---------- 资源库 v2（2026-12-22）：AI 知识分区 / 离线我的资料 / 上传发布 ----------
   * 离线口径：
   * - 公共资源库 = web/mock/learning.json 的 72 条种子（与后端 resources_seed.json 同步）；
   * - 我的资料 = localStorage(元数据)＋IndexedDB resourceFiles(文件副本)，离线归类走确定性规则
   *   并诚实标注 classifiedBy='rule'；离线不能发布到公共资源库（明确拒绝，不伪造成功）。 */
  var RES_TAXONOMY = [
    { key: 'cs', label: '计算机与软件', icon: '💻', desc: '软件测试、编程基础、前后端、网络与人工智能', categories: [
      { name: '软件测试', subcategories: ['测试基础', '白盒测试', '黑盒测试', '单元测试', '自动化测试', '性能测试'] },
      { name: '编程基础', subcategories: ['Python', 'Java', 'JavaScript', 'Git与版本控制'] },
      { name: '前端开发', subcategories: ['Web基础', '前端框架'] },
      { name: '后端与数据库', subcategories: ['Web后端', '数据库'] },
      { name: '计算机网络', subcategories: ['网络基础', 'HTTP与Web安全'] },
      { name: '人工智能', subcategories: ['机器学习', '大模型应用'] }
    ] },
    { key: 'math', label: '数学', icon: '📐', desc: '高等数学、线性代数与概率统计', categories: [
      { name: '高等数学', subcategories: ['极限', '导数与微分', '洛必达法则', '积分', '微分中值定理'] },
      { name: '线性代数', subcategories: ['矩阵与行列式', '向量空间'] },
      { name: '概率统计', subcategories: ['概率基础', '数理统计'] }
    ] },
    { key: 'english', label: '英语', icon: '🌍', desc: '四六级、语法、词汇与听力', categories: [
      { name: '大学英语', subcategories: ['四六级', '语法', '词汇', '听力'] }
    ] },
    { key: 'general', label: '通识与工具', icon: '🧭', desc: '文献检索、效率方法、学科竞赛与学术写作', categories: [
      { name: '学习工具', subcategories: ['文献检索', '笔记与效率'] },
      { name: '竞赛与写作', subcategories: ['学科竞赛', '学术写作'] }
    ] }
  ];
  var RES_OTHER_DOMAIN = { key: 'other', label: '综合与待整理', icon: '📦', desc: '暂未匹配到学科分区的资料，可手动调整分类', categories: [
    { name: '综合资料', subcategories: ['其他资料'] }
  ] };
  var RES_ALL_DOMAINS = RES_TAXONOMY.concat([RES_OTHER_DOMAIN]);
  var RES_SUB_KEYWORDS = {
    '测试基础': ['软件测试', '测试基础', '测试模型', 'v模型', '测试流程', '测试用例', '测试分类', '测试原则', '软件质量'],
    '白盒测试': ['白盒', '逻辑覆盖', '路径覆盖', '语句覆盖', '判定覆盖', '条件覆盖', '代码覆盖率', '结构测试'],
    '黑盒测试': ['黑盒', '等价类', '边界值', '判定表', '因果图', '功能测试', '场景法', '错误推测'],
    '单元测试': ['单元测试', 'junit', 'mockito', '断言', '测试替身', 'unittest'],
    '自动化测试': ['自动化测试', 'selenium', 'pytest', 'playwright', 'webdriver', '接口测试', 'postman', '持续集成', '测试框架'],
    '性能测试': ['性能测试', 'jmeter', '负载测试', '压力测试', '容量测试', '压测', '吞吐量', '响应时间'],
    'Python': ['python', 'pip', '虚拟环境', '标准库', 'python教程'],
    'Java': ['java', 'jdk', 'jvm', '面向对象', 'spring'],
    'JavaScript': ['javascript', 'js', 'es6', 'dom', '异步编程', 'node.js', 'nodejs'],
    'Git与版本控制': ['git', '版本控制', '分支', '合并', 'github', 'gitlab', 'commit'],
    'Web基础': ['html', 'css', '网页', 'flex', 'grid', '响应式', '前端基础'],
    '前端框架': ['vue', 'react', 'angular', '组件化', '前端框架', '前端工程化', 'vite'],
    'Web后端': ['后端', 'fastapi', 'rest', 'api', 'flask', 'django', 'spring boot', '服务器'],
    '数据库': ['数据库', 'sql', 'sqlite', 'mysql', 'postgresql', '索引', '事务', '关系型'],
    '网络基础': ['计算机网络', 'tcp', 'ip', 'udp', 'osi', '路由', '交换', '网络协议', '三次握手'],
    'HTTP与Web安全': ['http', 'https', 'web安全', 'xss', 'csrf', 'cors', 'cookie', '加密', '认证'],
    '机器学习': ['机器学习', '监督学习', '分类', '回归', '聚类', 'scikit-learn', '神经网络', '深度学习', '模型训练'],
    '大模型应用': ['大模型', '大语言模型', 'llm', '提示词', 'prompt', 'rag', '智能体', 'agent', '百炼', 'dashscope', '微调'],
    '极限': ['极限', '无穷小', '无穷大', '邻域', 'ε-δ', '数列极限', '函数极限'],
    '导数与微分': ['导数', '微分', '求导', '切线', '变化率', '偏导数', '链式法则'],
    '洛必达法则': ['洛必达', '0/0', '∞/∞', '未定式'],
    '积分': ['积分', '不定积分', '定积分', '微积分基本定理', '换元积分', '分部积分'],
    '微分中值定理': ['中值定理', '罗尔', '拉格朗日', '柯西中值', '泰勒公式'],
    '矩阵与行列式': ['矩阵', '行列式', '逆矩阵', '秩', '特征值', '线性方程组'],
    '向量空间': ['向量空间', '线性空间', '基', '维数', '线性相关', '线性无关', '特征向量'],
    '概率基础': ['概率', '古典概型', '条件概率', '贝叶斯', '随机变量', '期望', '方差', '分布'],
    '数理统计': ['数理统计', '抽样', '参数估计', '假设检验', '置信区间', '回归分析', '正态分布'],
    '四六级': ['四六级', '四级', '六级', 'cet', '大学英语考试'],
    '语法': ['英语语法', '时态', '从句', '虚拟语气', '非谓语', 'grammar'],
    '词汇': ['英语词汇', '单词', '词根', '词缀', '词典', 'vocabulary'],
    '听力': ['英语听力', '听力', '听写', '口语', '发音', 'listening'],
    '文献检索': ['文献检索', '文献', '知网', '百度学术', '论文检索', 'zotero', '参考文献'],
    '笔记与效率': ['笔记', '康奈尔', '番茄工作法', '时间管理', '效率', '思维导图', '费曼'],
    '学科竞赛': ['竞赛', '挑战杯', '互联网+', '创新大赛', '数学建模', '蓝桥杯', '程序设计竞赛', '备赛'],
    '学术写作': ['学术写作', '论文写作', '摘要', '引言', '引用规范', '文献综述', 'owl', 'latex'],
    '其他资料': []
  };
  var RES_CAT_KEYWORDS = {
    '软件测试': ['测试', '白盒', '黑盒', '单元测试', '自动化', '性能', 'jmeter', 'pytest', 'selenium'],
    '编程基础': ['python', 'java', 'javascript', 'git', '编程', '代码', '语言'],
    '前端开发': ['前端', 'html', 'css', 'vue', 'react', '网页'],
    '后端与数据库': ['后端', '数据库', 'sql', 'fastapi', 'api', '服务器'],
    '计算机网络': ['网络', 'tcp', 'http', '协议', '安全'],
    '人工智能': ['人工智能', '机器学习', '大模型', 'llm', '神经网络', 'ai'],
    '高等数学': ['高等数学', '极限', '导数', '微分', '积分', '中值定理', '洛必达', '微积分'],
    '线性代数': ['线性代数', '矩阵', '行列式', '向量空间', '特征值'],
    '概率统计': ['概率', '统计', '随机变量', '分布', '贝叶斯', '假设检验'],
    '大学英语': ['英语', '四六级', '四级', '六级', '语法', '词汇', '听力', 'cet', 'english'],
    '学习工具': ['文献', '检索', '笔记', '效率', '时间管理', 'zotero', '知网'],
    '竞赛与写作': ['竞赛', '挑战杯', '写作', '论文', '建模', '创新大赛'],
    '综合资料': []
  };
  var RES_DOMAIN_KEYWORDS = {
    cs: ['软件', '测试', '编程', 'python', 'java', 'javascript', 'git', 'html', 'css', 'vue', 'react', '后端', '数据库', 'sql', '网络', 'http', '安全', '人工智能', '机器学习', '大模型', 'llm', '算法', '计算机'],
    math: ['数学', '极限', '导数', '微分', '积分', '洛必达', '中值定理', '矩阵', '行列式', '向量空间', '概率', '统计', '随机变量', '正态分布', '微积分', '线性代数'],
    english: ['英语', '四六级', '四级', '六级', '语法', '词汇', '听力', '单词', '口语', 'cet', 'english'],
    general: ['文献', '知网', '笔记', '效率', '竞赛', '挑战杯', '写作', '论文', '检索', '时间管理', 'zotero']
  };
  var RES_KINDS = ['video', 'article', 'doc', 'tool', 'course'];
  var RES_DIFFICULTIES = ['入门', '进阶', '高级'];
  var RES_FILE_EXTS = ['pdf', 'ppt', 'pptx', 'doc', 'docx', 'md', 'txt', 'png', 'jpg', 'jpeg', 'webp'];
  var RES_MAX_BYTES = 20 * 1024 * 1024;

  function resDomainInfo(key) {
    for (var i = 0; i < RES_ALL_DOMAINS.length; i++) if (RES_ALL_DOMAINS[i].key === key) return RES_ALL_DOMAINS[i];
    return RES_OTHER_DOMAIN;
  }
  function resFindSub(sub) {
    for (var i = 0; i < RES_ALL_DOMAINS.length; i++) {
      var d = RES_ALL_DOMAINS[i];
      for (var j = 0; j < d.categories.length; j++) {
        var c = d.categories[j];
        if (c.subcategories.indexOf(sub) >= 0) return { domain: d, category: c };
      }
    }
    return null;
  }
  function resHits(text, words) {
    var n = 0;
    for (var i = 0; i < words.length; i++) {
      var w = String(words[i] || '').toLowerCase();
      if (w && text.indexOf(w) >= 0) n++;
    }
    return n;
  }
  function resFormatList(v) {
    if (Array.isArray(v)) return v.map(function (x) { return String(x).trim(); }).filter(Boolean);
    return String(v || '').split(/[,，、]+/).map(function (x) { return x.trim(); }).filter(Boolean);
  }
  function resCleanList(arr, max) {
    var out = [];
    (arr || []).forEach(function (x) {
      x = String(x).trim().slice(0, 18);
      if (x && out.indexOf(x) < 0) out.push(x);
    });
    return out.slice(0, max || 5);
  }
  function resMajorForDomain(d) {
    return { cs: '软件工程', math: '数学', english: '大学英语', general: '通识' }[d] || '通识';
  }
  function resGradeForAudience(aud, d) {
    var m = String(aud || '').match(/大[一二三四]/);
    if (m) return m[0];
    return { cs: '大二', math: '大一', english: '大一', general: '大二' }[d] || '大二';
  }
  function resHost(u) {
    try { return new URL(u).hostname || '外部链接'; } catch (e) { return '外部链接'; }
  }
  function resClassify(info) {
    info = info || {};
    var title = String(info.title || '').trim();
    var note = String(info.note || '').trim();
    var excerpt = String(info.textExcerpt || '').trim().slice(0, 2000);
    var source = String(info.source || '').trim();
    var givenTags = resFormatList(info.tags || []);
    var hay = [title, note, excerpt, source, givenTags.join(' ')].join(' ').toLowerCase();
    var titleLow = title.toLowerCase();
    var subs = Object.keys(RES_SUB_KEYWORDS);
    var bestSub = null, bestScore = 0;
    subs.forEach(function (sub) {
      var kws = RES_SUB_KEYWORDS[sub];
      if (!kws.length) return;
      var score = resHits(titleLow, kws) * 4 + resHits(hay, kws);
      if (score > bestScore) { bestScore = score; bestSub = sub; }
    });
    if (!bestSub) {
      var bestCat = null, catScore = 0;
      Object.keys(RES_CAT_KEYWORDS).forEach(function (cat) {
        var kws = RES_CAT_KEYWORDS[cat];
        var sc = resHits(titleLow, kws) * 3 + resHits(hay, kws);
        if (sc > catScore) { catScore = sc; bestCat = cat; }
      });
      if (bestCat) {
        var foundCat = null;
        RES_ALL_DOMAINS.forEach(function (d) {
          d.categories.forEach(function (c) { if (c.name === bestCat && !foundCat) foundCat = c; });
        });
        if (foundCat) bestSub = foundCat.subcategories[0];
      }
    }
    var domain = RES_OTHER_DOMAIN, category = RES_OTHER_DOMAIN.categories[0];
    if (bestSub) {
      var hit = resFindSub(bestSub);
      if (hit) { domain = hit.domain; category = hit.category; }
      else { bestSub = '其他资料'; }
    } else { bestSub = '其他资料'; }
    var tags = resCleanList(givenTags.concat([bestSub, category.name, domain.label]), 5);
    var difficulty = '入门';
    if (/证明|原理|深入|高级|源码|内核|架构/.test(hay)) difficulty = '高级';
    else if (/进阶|实战|性能|框架|优化|调优|项目/.test(hay)) difficulty = '进阶';
    var audience = String(info.audience || info.grade || '').trim() || '本科通用';
    if (audience === '不限') audience = '本科通用';
    var summary = (note || excerpt.slice(0, 60) || (title + '：' + category.name + ' · ' + bestSub + ' 学习资料')).replace(/\s+/g, ' ').slice(0, 120);
    return {
      domain: domain.key, domainLabel: domain.label, category: category.name, subcategory: bestSub,
      tags: tags, difficulty: difficulty, audience: audience, summary: summary,
      aiReason: '离线模式：按标题、简介与知识点规则归入「' + domain.label + ' › ' + category.name + ' › ' + bestSub + '」，适合' + audience + '学习。'
    };
  }
  function resNormSeed(res) {
    var d = resDomainInfo(res.domain || 'other');
    return Object.assign({}, res, {
      tags: Array.isArray(res.tags) ? res.tags : [],
      domain: d.key, domainLabel: d.label,
      category: res.category || '综合资料', subcategory: res.subcategory || '其他资料',
      difficulty: res.difficulty || '入门', audience: res.audience || res.grade || '本科通用',
      summary: res.summary || res.note || '', aiReason: res.aiReason || '',
      origin: res.origin || 'seed', status: res.status || 'public',
      contributor: res.contributor || '课镜资源组', classifiedBy: res.classifiedBy || 'curated',
      fileUrl: res.fileUrl || '', fileName: res.fileName || '', fileSize: res.fileSize || 0,
      mime: res.mime || '', publishedAt: res.publishedAt || '', createdAt: res.createdAt || ''
    });
  }
  function resNormStored(res) {
    var d = resDomainInfo(res.domain || 'other');
    return Object.assign({}, res, {
      tags: Array.isArray(res.tags) ? res.tags : [],
      domain: d.key, domainLabel: d.label,
      category: res.category || '综合资料', subcategory: res.subcategory || '其他资料',
      difficulty: res.difficulty || '入门', audience: res.audience || '本科通用',
      summary: res.summary || res.note || '', aiReason: res.aiReason || '',
      origin: 'user', status: res.status === 'public' ? 'public' : 'private',
      contributor: res.contributor || '本机用户', classifiedBy: res.classifiedBy || 'rule',
      fileUrl: res.fileUrl || '', fileName: res.fileName || '', fileSize: res.fileSize || 0,
      mime: res.mime || '', publishedAt: res.publishedAt || '', createdAt: res.createdAt || ''
    });
  }
  function offlineMineList() {
    var list = off.get('resources.mine', []);
    return Array.isArray(list) ? list.map(resNormStored) : [];
  }
  function offlineMineSave(list) { off.set('resources.mine', list); }
  function offlineMineIndex(id) {
    var list = offlineMineList();
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return i;
    return -1;
  }
  function offlinePublicErr(msg) {
    var e = new Error(msg || '离线演示模式下无法发布到公共资源库：请连接后端服务后重试。');
    e.code = 'OFFLINE_PUBLISH'; e.status = 0;
    return e;
  }
  function resBuildFacets(resources) {
    var dc = {}, cc = {}, sc = {}, kc = {}, fc = {};
    resources.forEach(function (r) {
      var dk = r.domain || 'other', ck = r.category || '综合资料', sk = r.subcategory || '其他资料';
      dc[dk] = (dc[dk] || 0) + 1;
      cc[dk + '\u0001' + ck] = (cc[dk + '\u0001' + ck] || 0) + 1;
      sc[dk + '\u0001' + ck + '\u0001' + sk] = (sc[dk + '\u0001' + ck + '\u0001' + sk] || 0) + 1;
      kc[r.kind] = (kc[r.kind] || 0) + 1;
      var diff = r.difficulty || '入门';
      fc[diff] = (fc[diff] || 0) + 1;
    });
    var domains = [];
    RES_ALL_DOMAINS.forEach(function (d) {
      var cnt = dc[d.key] || 0;
      if (!cnt) return;
      var cats = [];
      d.categories.forEach(function (c) {
        var ccount = cc[d.key + '\u0001' + c.name] || 0;
        if (!ccount) return;
        var subs = [];
        c.subcategories.forEach(function (s) {
          var scount = sc[d.key + '\u0001' + c.name + '\u0001' + s] || 0;
          if (scount > 0) subs.push({ name: s, count: scount });
        });
        cats.push({ name: c.name, count: ccount, subcategories: subs });
      });
      domains.push({ key: d.key, label: d.label, icon: d.icon, desc: d.desc || '', count: cnt, categories: cats });
    });
    return {
      domains: domains,
      kinds: RES_KINDS.filter(function (k) { return kc[k]; }).map(function (k) { return { key: k, count: kc[k] }; }),
      difficulties: RES_DIFFICULTIES.filter(function (k) { return fc[k]; }).map(function (k) { return { key: k, count: fc[k] }; })
    };
  }
  function resApplyFilters(source, params) {
    params = params || {};
    var raw = Array.isArray(params.keywords) ? params.keywords.join(',') : String(params.keywords || '');
    var kws = raw.split(/[,，、\s]+/).map(function (k) { return k.trim().toLowerCase(); }).filter(Boolean);
    var scored = [];
    source.forEach(function (res, idx) {
      if (params.major && res.major != null && res.major !== params.major) return;
      if (params.grade && res.grade != null && res.grade !== params.grade) return;
      if (params.domain && res.domain !== params.domain) return;
      if (params.category && res.category !== params.category) return;
      if (params.subcategory && res.subcategory !== params.subcategory) return;
      if (params.kind && res.kind !== params.kind) return;
      if (params.difficulty && res.difficulty !== params.difficulty) return;
      var score = 0;
      if (kws.length) {
        var hay = (String(res.title || '') + ' ' + (res.tags || []).join(' ')).toLowerCase();
        kws.forEach(function (k) { if (hay.indexOf(k) >= 0) score++; });
        if (!score) return;
      }
      scored.push({ score: score, idx: idx, res: res });
    });
    if (kws.length) scored.sort(function (a, b) { return (b.score - a.score) || (a.idx - b.idx); });
    return scored.map(function (x) { return x.res; });
  }
  function resLocalList(params) {
    params = params || {};
    return mockLearning().then(function (L) {
      var seedPool = (L.resources || []).map(resNormSeed);
      var mine = offlineMineList();
      var pubUsers = mine.filter(function (r) { return r.status === 'public'; });
      var pubSource = seedPool.concat(pubUsers);
      var scope = params.scope === 'mine' ? 'mine' : 'public';
      var source = scope === 'mine' ? mine : pubSource;
      var matched = resApplyFilters(source, params);
      var limit = params.limit || 8;
      var domainsSet = {};
      pubSource.forEach(function (r) { if (r.domain) domainsSet[r.domain] = 1; });
      return {
        items: matched.slice(0, limit), matchedBy: 'pool-keyword', poolSize: source.length,
        scope: scope, total: matched.length, facets: resBuildFacets(source),
        stats: { public: pubSource.length, mine: mine.length, published: pubUsers.length, domains: Object.keys(domainsSet).length }
      };
    });
  }
  function resFormRequest(path, formData, timeoutMs) {
    if (isOffline()) return Promise.reject(offlineErr());
    return rawFetch(path, { method: 'POST', body: formData }, timeoutMs == null ? 60000 : timeoutMs).then(function (res) {
      if (state.mode !== 'online') setMode('online', '');
      return res.json().catch(function () { return null; }).then(function (body) {
        if (!res.ok) {
          var e = new Error((body && body.message) || ('HTTP ' + res.status));
          e.status = res.status; e.code = body && body.code; e.body = body;
          throw e;
        }
        return body;
      });
    }, function (err) {
      setMode('offline', '后端不可达（' + (err && err.message ? err.message : err) + '）');
      throw offlineErr();
    });
  }
  function resReadExcerpt(file) {
    if (!file || !file.slice) return Promise.resolve('');
    var name = String(file.name || '').toLowerCase();
    if (!/\.(txt|md)$/.test(name)) return Promise.resolve('');
    return new Promise(function (resolve) {
      try {
        var chunk = file.slice(0, 4000);
        if (chunk.text) {
          chunk.text().then(function (t) { resolve(String(t || '').slice(0, 2500)); }, function () { resolve(''); });
          return;
        }
        var fr = new FileReader();
        fr.onload = function () { resolve(String(fr.result || '').slice(0, 2500)); };
        fr.onerror = function () { resolve(''); };
        fr.readAsText(chunk);
      } catch (e) { resolve(''); }
    });
  }
  function resOfflineUpload(formData) {
    var file = formData.get('file');
    var url = String(formData.get('url') || '').trim();
    var title = String(formData.get('title') || '').trim();
    var note = String(formData.get('note') || '').trim();
    var kind = String(formData.get('kind') || '').trim() || 'article';
    var hasFile = !!(file && file.name);
    if (hasFile && url) return Promise.reject(httpErr(422, 'RESOURCE_AMBIGUOUS', '文件与链接请二选一，不要同时提交'));
    if (!hasFile && !url) return Promise.reject(httpErr(422, 'RESOURCE_EMPTY', '请选择要上传的文件，或填写资料链接'));
    if (hasFile) {
      var ext = (String(file.name).split('.').pop() || '').toLowerCase();
      if (RES_FILE_EXTS.indexOf(ext) < 0) return Promise.reject(httpErr(422, 'RESOURCE_BAD_FILE_TYPE', '不支持的文件类型，支持 PDF/PPT/PPTX/DOC/DOCX/MD/TXT/图片'));
      if (file.size > RES_MAX_BYTES) return Promise.reject(httpErr(413, 'RESOURCE_TOO_LARGE', '文件超过上限 20MB'));
    }
    if (!hasFile && !/^https?:\/\/\S+$/i.test(url)) return Promise.reject(httpErr(422, 'RESOURCE_BAD_URL', '链接必须以 http:// 或 https:// 开头'));
    if (RES_KINDS.indexOf(kind) < 0) kind = 'article';
    var fname = hasFile ? String(file.name) : '';
    var cleanTitle = (title || (hasFile ? fname.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ') : resHost(url) + ' 学习资料')).slice(0, 120);
    var source = hasFile ? '本机上传（离线）' : resHost(url);
    return resReadExcerpt(file).then(function (excerpt) {
      var excerptLine = String(excerpt || '').replace(/\s+/g, ' ').trim().slice(0, 140);
      var cleanNote = (note || (hasFile ? (excerptLine || '用户上传资料（离线本机保存）：' + fname) : '用户分享链接：' + url.slice(0, 120))).slice(0, 300);
      var cls = resClassify({ title: cleanTitle, note: cleanNote, source: source, tags: [], textExcerpt: excerpt, kind: kind });
      var id = 'res_local_' + Date.now().toString(36) + rand(4);
      var rec = {
        id: id, title: cleanTitle, kind: hasFile ? (/(png|jpg|jpeg|webp)$/i.test(fname) ? 'article' : 'doc') : kind,
        url: hasFile ? '' : url, source: source, tags: cls.tags,
        major: resMajorForDomain(cls.domain), grade: resGradeForAudience(cls.audience, cls.domain),
        note: cleanNote, summary: cls.summary, domain: cls.domain, domainLabel: cls.domainLabel,
        category: cls.category, subcategory: cls.subcategory, difficulty: cls.difficulty,
        audience: cls.audience, origin: 'user', status: 'private', contributor: '本机用户',
        classifiedBy: 'rule', aiReason: cls.aiReason,
        fileUrl: '', fileName: fname, fileSize: hasFile ? file.size : 0, mime: hasFile ? (file.type || '') : '',
        publishedAt: '', createdAt: new Date().toISOString()
      };
      var list = offlineMineList(); list.unshift(rec); offlineMineSave(list);
      if (hasFile && window.CLIDB && CLIDB.saveResourceFile) {
        return CLIDB.saveResourceFile(id, file, { filename: fname, mime: file.type || '' })
          .catch(function () { /* 浏览器不支持 IndexedDB 时仍保留元数据 */ })
          .then(function () { return rec; });
      }
      return rec;
    });
  }
  function resOfflineUpdate(id, patch) {
    var list = offlineMineList();
    var idx = offlineMineIndex(id);
    if (idx < 0) return Promise.reject(httpErr(404, 'RESOURCE_NOT_FOUND', '资料不存在（可能未在本机保存）'));
    var cur = list[idx], next = Object.assign({}, cur);
    patch = patch || {};
    if (patch.title !== undefined) {
      var t = String(patch.title || '').trim();
      if (!t) return Promise.reject(httpErr(422, 'INVALID_REQUEST', '标题不能为空'));
      next.title = t.slice(0, 120);
    }
    if (patch.kind !== undefined) {
      if (RES_KINDS.indexOf(patch.kind) < 0) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'kind 只能是 video|article|doc|tool|course'));
      next.kind = patch.kind;
    }
    if (patch.url !== undefined) {
      if (cur.fileName) return Promise.reject(httpErr(422, 'RESOURCE_FILE_URL_FIXED', '本机上传文件不支持修改链接'));
      if (!/^https?:\/\/\S+$/i.test(String(patch.url || '').trim())) return Promise.reject(httpErr(422, 'RESOURCE_BAD_URL', '链接必须以 http:// 或 https:// 开头'));
      next.url = String(patch.url).trim();
    }
    if (patch.note !== undefined) next.note = String(patch.note || '').trim().slice(0, 300);
    if (patch.summary !== undefined) next.summary = String(patch.summary || '').trim().slice(0, 160);
    if (patch.aiReason !== undefined) next.aiReason = String(patch.aiReason || '').trim().slice(0, 120);
    var clsChanged = false;
    var hasCls = patch.domain !== undefined || patch.category !== undefined || patch.subcategory !== undefined;
    if (hasCls) {
      var domain = patch.domain !== undefined ? patch.domain : cur.domain;
      var category = patch.category !== undefined ? patch.category : cur.category;
      var sub = patch.subcategory !== undefined ? patch.subcategory : cur.subcategory;
      var found = resFindSub(sub);
      if (!found || found.domain.key !== domain || found.category.name !== category) {
        return Promise.reject(httpErr(422, 'RESOURCE_BAD_CLASSIFICATION', '分类必须属于标准知识分区树：domain › category › subcategory'));
      }
      if (domain !== cur.domain || category !== cur.category || sub !== cur.subcategory) clsChanged = true;
      next.domain = domain; next.domainLabel = found.domain.label;
      next.category = category; next.subcategory = sub;
      next.major = resMajorForDomain(domain);
    }
    if (patch.tags !== undefined) {
      var tags = resCleanList(Array.isArray(patch.tags) ? patch.tags : resFormatList(patch.tags), 8);
      if (!tags.length) return Promise.reject(httpErr(422, 'INVALID_REQUEST', '至少保留 1 个标签'));
      next.tags = tags;
    }
    if (patch.difficulty !== undefined) {
      if (RES_DIFFICULTIES.indexOf(patch.difficulty) < 0) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'difficulty 只能是 入门|进阶|高级'));
      next.difficulty = patch.difficulty; clsChanged = true;
    }
    if (patch.audience !== undefined) {
      next.audience = String(patch.audience || '').trim().slice(0, 24); clsChanged = true;
      next.grade = resGradeForAudience(next.audience, next.domain);
    }
    if (clsChanged) next.classifiedBy = 'manual';
    next.updatedAt = new Date().toISOString();
    list[idx] = next; offlineMineSave(list);
    return Promise.resolve(next);
  }
  function getResources(params) {
    params = params || {};
    if (isOffline()) return resLocalList(params);
    var q = [];
    function push(k, v) { if (v !== undefined && v !== null && v !== '') q.push(k + '=' + enc(v)); }
    push('keywords', Array.isArray(params.keywords) ? params.keywords.join(',') : params.keywords);
    push('major', params.major);
    push('grade', params.grade);
    push('scope', params.scope);
    push('domain', params.domain);
    push('category', params.category);
    push('subcategory', params.subcategory);
    push('kind', params.kind);
    push('difficulty', params.difficulty);
    push('limit', params.limit);
    return request('/api/v1/resources' + (q.length ? '?' + q.join('&') : ''), { method: 'GET' }).catch(function (e) {
      if (e.offline) return resLocalList(params);
      throw e;
    });
  }
  function uploadResource(formData) {
    if (isOffline()) return resOfflineUpload(formData);
    return resFormRequest('/api/v1/resources/upload', formData, 60000).catch(function (e) {
      if (e.offline) return resOfflineUpload(formData);
      throw e;
    });
  }
  function updateResource(id, patch) {
    if (isOffline()) return resOfflineUpdate(id, patch);
    return request('/api/v1/resources/' + enc(id), jsonOpts('PATCH', patch), 15000).catch(function (e) {
      if (e.offline && offlineMineIndex(id) >= 0) return resOfflineUpdate(id, patch);
      throw e;
    });
  }
  function publishResource(id) {
    if (isOffline()) return Promise.reject(offlinePublicErr());
    return request('/api/v1/resources/' + enc(id) + '/publish', { method: 'POST' }, 15000).catch(function (e) {
      if (e.offline) throw offlinePublicErr();
      throw e;
    });
  }
  function withdrawResource(id) {
    if (isOffline()) return Promise.reject(offlinePublicErr('离线演示模式下无法撤回公共资源：请连接后端服务后重试。'));
    return request('/api/v1/resources/' + enc(id) + '/withdraw', { method: 'POST' }, 15000).catch(function (e) {
      if (e.offline) throw offlinePublicErr('离线演示模式下无法撤回公共资源：请连接后端服务后重试。');
      throw e;
    });
  }
  function deleteResource(id) {
    if (isOffline()) {
      var list = offlineMineList().filter(function (r) { return r.id !== id; });
      offlineMineSave(list);
      if (window.CLIDB && CLIDB.deleteResourceFile) return CLIDB.deleteResourceFile(id).catch(function () {}).then(function () {});
      return Promise.resolve();
    }
    return request('/api/v1/resources/' + enc(id), { method: 'DELETE' }, 15000).catch(function (e) {
      throw e;
    });
  }
  function getLocalResourceFile(id) {
    if (window.CLIDB && CLIDB.getResourceFile) return CLIDB.getResourceFile(id);
    return Promise.reject(new Error('当前浏览器不支持本机文件存储'));
  }

  function pickTopic(lessonId) {
    return offlineResult(lessonId).then(function (r) {
      var text = r.sentences.map(function (s) { return s.text; }).join(' ');
      cachedExplanations(lessonId).forEach(function (e) { text += ' ' + e.keywords.join(' ') + ' ' + e.text; });
      if (/洛必达|极限|导数|未定式/.test(text)) return 'lhopital';
      if (/测试|白盒|黑盒|等价类/.test(text)) return 'swtest';
      return 'generic';
    });
  }
  function buildQuiz(lessonId, kind, count) {
    return mockLearning().then(function (L) {
      return pickTopic(lessonId).then(function (topic) {
        var bank = L.quizBank[topic] || L.quizBank.generic;
        var questions = bank.slice(0, count).map(function (q) { return Object.assign({}, q); });
        var gi = 0;
        while (questions.length < count && gi < L.quizBank.generic.length) {
          questions.push(Object.assign({}, L.quizBank.generic[gi++]));
        }
        var quiz = {
          quizId: 'qz_off_' + rand(6), lessonId: lessonId, kind: kind,
          provider: 'mock', createdAt: new Date().toISOString(), questions: questions
        };
        var store = off.get('quizStore', {}); store[quiz.quizId] = quiz; off.set('quizStore', store);
        return quiz;
      });
    });
  }
  function createQuiz(lessonId, req) {
    req = req || {};
    if ((!req.sentenceIds || !req.sentenceIds.length) && !req.explanationId) {
      return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'sentenceIds/explanationId 至少给一个'));
    }
    var count = Math.max(1, Math.min(5, req.count || 2));
    function local() { return buildQuiz(lessonId, 'practice', count); }
    if (isOffline()) return local();
    return request('/api/v1/lessons/' + enc(lessonId) + '/quizzes', jsonOpts('POST', req)).then(function (quiz) {
      var store = off.get('quizStore', {}); store[quiz.quizId] = quiz; off.set('quizStore', store);
      return quiz;
    }).catch(function (e) {
      if (e.offline) return local();
      throw e;
    });
  }
  function recordQuizResult(quiz, result, bump) {
    var hist = off.get('quizHistory', []);
    hist.unshift({
      quizId: quiz.quizId, lessonId: quiz.lessonId, kind: quiz.kind || 'practice',
      provider: quiz.provider, createdAt: new Date().toISOString(),
      score: result.score, total: result.total
    });
    off.set('quizHistory', hist);
    off.set('quizResults.' + quiz.quizId, result);
    var weak = off.get('weak.' + quiz.lessonId, []);
    result.perQuestion.forEach(function (pq) {
      // 复合键 quizId:questionId，与 server/learning.py 同口径，防跨测验同题号串号；
      // 最近一次作答为准：答对即移除该键（含清理历史遗留裸 questionId 条目）。
      var key = quiz.quizId + ':' + pq.questionId;
      weak = weak.filter(function (w) { return !(w.questionId === pq.questionId && !w.quizId); });
      weak = weak.filter(function (w) { return w.refId !== key; });
      if (!pq.correct) {
        var q = (quiz.questions || []).filter(function (x) { return x.id === pq.questionId; })[0];
        weak.push({ refId: key, quizId: quiz.quizId, questionId: pq.questionId, stem: q ? q.stem : pq.questionId });
      }
    });
    off.set('weak.' + quiz.lessonId, weak);
    if (bump && result.total > 0 && result.score === result.total) {
      bumpActivity('quizzesPassed', 1);
      var daily = todayDaily(); daily.quizPassed += 1; off.set('daily.' + todayStr(), daily);
    }
  }
  function offGradeOne(q, a) {
    var opts = q.options || [];
    var qtype = q.type || 'single';
    var correct = false, mode = 'deterministic', aiJudged = false, pending = false, judgeNote = '';
    var myLabel = '', rightLabel = qbAnswerLabel(q) || q.answerText || '';
    function letter(i) { return i < 4 ? 'ABCD'[i] : String(i + 1); }
    function normTxt(s) { return String(s == null ? '' : s).normalize('NFKC').toLowerCase().replace(/\s+/g, '').replace(/[，。、；：,.;:!?？！（）()【】\[\]]/g, ''); }
    if (!a) {
      return { correct: false, mode: mode, aiJudged: false, pendingReview: false, judgeNote: '未作答', myLabel: '', rightLabel: rightLabel, choice: null };
    }
    if (qtype === 'single' || qtype === 'judge') {
      var ch = typeof a.choice === 'number' ? a.choice : null;
      correct = ch !== null && ch === q.answerIndex;
      myLabel = ch !== null && opts[ch] != null ? (qtype === 'judge' ? opts[ch] : letter(ch) + '．' + opts[ch]) : '';
      judgeNote = '客观题本地规则精确比对选项，零模型调用';
    } else if (qtype === 'multi') {
      var mine = Array.isArray(a.choices) ? a.choices.map(Number).sort(function (x, y) { return x - y; }) : (typeof a.choice === 'number' ? [a.choice] : []);
      var right = qbAnswerIndices(q).slice().sort(function (x, y) { return x - y; });
      correct = mine.length === right.length && mine.every(function (v, i) { return v === right[i]; });
      myLabel = mine.map(letter).join('、');
      mode = 'deterministic';
      judgeNote = '多选题本地全对才得分，漏选/错选判错';
    } else if (qtype === 'fill') {
      var txt = String(a.text != null ? a.text : '').trim();
      myLabel = txt;
      var alts = [q.answerText || ''].concat(Array.isArray(q.answerAliases) ? q.answerAliases : []).map(normTxt).filter(Boolean);
      correct = !!txt && alts.indexOf(normTxt(txt)) >= 0;
      mode = correct ? 'deterministic' : 'deterministic-strict';
      if (!correct) { pending = true; judgeNote = '本地严格匹配未命中标准表述，连接云端模型后可用 AI 语义核验，或人工改判'; }
      else judgeNote = '填空本地归一化精确匹配';
    } else {
      var txt2 = String(a.text != null ? a.text : '').trim();
      myLabel = txt2;
      correct = !!txt2 && normTxt(txt2) === normTxt(q.answerText || '');
      mode = 'deterministic-strict'; pending = !correct;
      judgeNote = correct ? '主观题答案与参考答案字面完全一致' : '主观题离线模式不做模糊判对，标为待核验，可对照参考答案后人工改判';
    }
    return { correct: correct, mode: mode, aiJudged: aiJudged, pendingReview: pending, judgeNote: judgeNote, myLabel: myLabel, rightLabel: rightLabel, choice: typeof a.choice === 'number' ? a.choice : null };
  }

  function submitAnswers(quizId, answers) {
    function local() {
      var store = off.get('quizStore', {});
      var quiz = store[quizId];
      if (!quiz) return Promise.reject(httpErr(404, 'NOT_FOUND', '找不到试卷 ' + quizId));
      var byId = {}; (answers || []).forEach(function (a) { byId[a.questionId] = a; });
      var hasPts = (quiz.questions || []).some(function (q) { return q.points != null; });
      var earnedPts = 0, totalPts = 0;
      var per = quiz.questions.map(function (q) {
        var a = byId[q.id];
        var g = offGradeOne(q, a);
        var p = {
          questionId: q.id, correct: g.correct,
          answerIndex: typeof q.answerIndex === 'number' ? q.answerIndex : -1, analysis: q.analysis || '',
          stem: q.stem, options: q.options || [],
          answerText: q.answerText == null ? null : q.answerText,
          answerLabel: g.rightLabel || '',
          answerIndices: q.type === 'multi' ? qbAnswerIndices(q) : undefined,
          bankQuestionId: q.bankQuestionId || null,
          qtype: q.type || 'single',
          gradingMode: g.mode, aiJudged: g.aiJudged, pendingReview: g.pendingReview, judgeNote: g.judgeNote,
          userAnswerLabel: g.myLabel || '',
          source: q.sourceName || q.source || null,
          sourceNo: q.sourceNo == null ? null : q.sourceNo,
          verified: !!q.verified,
          domain: q.domain || null, category: q.category || null,
          subcategory: q.subcategory || null, tags: q.tags || []
        };
        if (hasPts) {
          var qp = Number(q.points || 0); totalPts += qp;
          p.points = qp; p.earnedPoints = p.correct ? qp : 0;
          earnedPts += p.earnedPoints;
        }
        return p;
      });
      var score = per.filter(function (p) { return p.correct; }).length;
      var result = { quizId: quizId, score: score, total: quiz.questions.length, perQuestion: per };
      if (hasPts) { result.earnedPoints = Math.round(earnedPts * 10) / 10; result.totalPoints = Math.round(totalPts * 10) / 10; }
      if (typeof qbOfflineSyncQuiz === 'function') qbOfflineSyncQuiz(quiz, per, answers || []);
      quiz.lastResult = result; store[quizId] = quiz; off.set('quizStore', store);
      recordQuizResult(quiz, result, quiz.lessonId !== 'assessment');
      return Promise.resolve(result);
    }
    if (isOffline()) return local();
    return request('/api/v1/quizzes/' + enc(quizId) + '/answers', jsonOpts('POST', { answers: answers })).then(function (result) {
      var quiz = off.get('quizStore', {})[quizId] || { quizId: quizId, lessonId: '', kind: 'practice', provider: 'dashscope', questions: [] };
      recordQuizResult(quiz, result, false);
      return result;
    }).catch(function (e) {
      if (e.offline) return local();
      throw e;
    });
  }
  function getQuizHistory() { return Promise.resolve(off.get('quizHistory', [])); }

  function getPlan(lessonId) {
    function local() { return Promise.resolve(off.get('plan.' + lessonId, null)); }
    if (isOffline()) return local();
    return request('/api/v1/lessons/' + enc(lessonId) + '/plan', { method: 'GET' }).then(function (plan) {
      if (plan) { off.set('plan.' + lessonId, plan); indexPlan(plan); }
      return plan;
    }).catch(function (e) {
      if (e.offline) return local();
      if (e.status === 404) return null;
      throw e;
    });
  }
  function indexPlan(plan) {
    var idx = off.get('planIndex', {}); idx[plan.planId] = plan.lessonId; off.set('planIndex', idx);
  }
  function createPlan(lessonId) {
    function local() {
      return mockLearning().then(function (L) {
        return offlineResult(lessonId).then(function (r) {
          var old = off.get('plan.' + lessonId, null);
          var doneMap = {};
          if (old) old.items.forEach(function (i) { doneMap[i.kind + ':' + i.refId] = i.status; });
          var items = [];
          r.doubts.filter(function (d) { return !d.resolved; }).forEach(function (d) {
            items.push({ kind: 'doubt', refId: d.markId, title: '解决疑点：' + (d.note || ('句 ' + (d.sentenceId || d.markId))) });
          });
          (off.get('weak.' + lessonId, [])).forEach(function (w) {
            items.push({ kind: 'weak', refId: w.refId || (w.quizId ? w.quizId + ':' + w.questionId : w.questionId), title: '巩固错题：' + w.stem });
          });
          var exps = cachedExplanations(lessonId);
          var kws = [];
          exps.forEach(function (e) { e.keywords.forEach(function (k) { if (kws.indexOf(k) < 0) kws.push(k); }); });
          var addResources = function () {
            if (!kws.length) return Promise.resolve();
            return getResources({ keywords: kws.join(','), limit: 2 }).then(function (rl) {
              rl.items.forEach(function (res) {
                if (!items.some(function (i) { return i.kind === 'resource' && i.refId === res.id; })) {
                  items.push({ kind: 'resource', refId: res.id, title: '阅读资源：' + res.title + '（' + res.source + '）' });
                }
              });
            });
          };
          return addResources().then(function () {
            if (!items.length && L.planSeeds[lessonId]) {
              L.planSeeds[lessonId].forEach(function (seed) {
                if (seed.kind === 'doubt') {
                  var stillOpen = r.doubts.some(function (d) { return d.markId === seed.refId && !d.resolved; });
                  if (!stillOpen) return;
                }
                items.push({ kind: seed.kind, refId: seed.refId, title: seed.title });
              });
            }
            var plan = {
              planId: old ? old.planId : ('pl_off_' + rand(6)),
              lessonId: lessonId, generatedAt: new Date().toISOString(),
              items: items.map(function (it, i) {
                return {
                  id: 'pi_' + pad2(i + 1), kind: it.kind, refId: it.refId, title: it.title,
                  status: doneMap[it.kind + ':' + it.refId] === 'done' ? 'done' : 'pending',
                  order: i + 1
                };
              }),
              testQuizId: old ? old.testQuizId : null
            };
            off.set('plan.' + lessonId, plan); indexPlan(plan);
            return plan;
          });
        });
      });
    }
    if (isOffline()) return local();
    return request('/api/v1/lessons/' + enc(lessonId) + '/plan', { method: 'POST' }).then(function (plan) {
      off.set('plan.' + lessonId, plan); indexPlan(plan);
      return plan;
    }).catch(function (e) {
      if (e.offline) return local();
      throw e;
    });
  }
  function patchPlanItem(planId, itemId, status) {
    function local() {
      var lid = off.get('planIndex', {})[planId];
      var plan = lid ? off.get('plan.' + lid, null) : null;
      if (!plan) return Promise.reject(httpErr(404, 'NOT_FOUND', '找不到计划 ' + planId));
      var item = plan.items.filter(function (i) { return i.id === itemId; })[0];
      if (!item) return Promise.reject(httpErr(404, 'NOT_FOUND', '找不到计划项 ' + itemId));
      if (status !== 'pending' && status !== 'done') {
        return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'status 只能是 pending/done'));
      }
      item.status = status;
      off.set('plan.' + lid, plan);
      return Promise.resolve(item);
    }
    if (isOffline()) return local();
    return request('/api/v1/plans/' + enc(planId) + '/items/' + enc(itemId), jsonOpts('PATCH', { status: status })).catch(function (e) {
      if (e.offline) return local();
      throw e;
    });
  }
  function planTest(planId) {
    function local() {
      var lid = off.get('planIndex', {})[planId];
      var plan = lid ? off.get('plan.' + lid, null) : null;
      if (!plan) return Promise.reject(httpErr(404, 'NOT_FOUND', '找不到计划 ' + planId));
      var pending = plan.items.filter(function (i) { return i.status !== 'done'; });
      if (pending.length) {
        return Promise.reject(httpErr(409, 'PLAN_NOT_COMPLETE',
          '还有 ' + pending.length + ' 个计划项未完成，全部完成后才能参加结业测试',
          { code: 'PLAN_NOT_COMPLETE', message: '还有 ' + pending.length + ' 个计划项未完成', remaining: pending.length }));
      }
      return buildQuiz(plan.lessonId, 'plan-test', 2).then(function (quiz) {
        plan.testQuizId = quiz.quizId;
        off.set('plan.' + plan.lessonId, plan);
        return quiz;
      });
    }
    if (isOffline()) return local();
    return request('/api/v1/plans/' + enc(planId) + '/test', { method: 'POST' }).then(function (quiz) {
      var store = off.get('quizStore', {}); store[quiz.quizId] = quiz; off.set('quizStore', store);
      var lid = off.get('planIndex', {})[planId];
      if (lid) {
        var plan = off.get('plan.' + lid, null);
        if (plan) { plan.testQuizId = quiz.quizId; off.set('plan.' + lid, plan); }
      }
      return quiz;
    }).catch(function (e) {
      if (e.offline) return local();
      throw e;
    });
  }

  /* ---------- AI 无处不在 v1（2026-12-22）：速览 / 学伴 / 提示阶梯 / 推荐理由 / 首页简报 ---------- */
  function clipText(s, n) {
    s = String(s == null ? '' : s);
    return s.length <= n ? s : s.slice(0, Math.max(1, n - 1)) + '…';
  }
  /** 离线自动随堂自测（确定性 id：qz_off_auto_<lessonId>）：首次生成后落 quizStore 复用。 */
  function offlineAutoQuiz(lessonId) {
    var store = off.get('quizStore', {});
    var id = 'qz_off_auto_' + lessonId;
    if (store[id]) return Promise.resolve(store[id]);
    return buildQuiz(lessonId, 'practice', 3).then(function (quiz) {
      quiz.quizId = id;
      quiz.auto = true;
      var s = off.get('quizStore', {}); s[id] = quiz; off.set('quizStore', s);
      return quiz;
    });
  }
  function offlineBrief(lessonId) {
    return Promise.all([offlineResult(lessonId), offlineAutoQuiz(lessonId)]).then(function (arr) {
      var r = arr[0] || {};
      var quiz = arr[1];
      var sents = r.sentences || [];
      var joined = sents.map(function (s) { return s.text; }).join(' ');
      var kws, headline;
      if (/洛必达|极限|导数|未定式/.test(joined)) {
        kws = ['洛必达', '极限', '未定式', '导数'];
        headline = '本课时重点讲解「洛必达」，还涉及「极限」等共 4 个知识点';
      } else if (/测试|白盒|黑盒|等价类/.test(joined)) {
        kws = ['白盒测试', '逻辑覆盖', '路径覆盖'];
        headline = '本课时重点讲解「白盒测试」，还涉及「逻辑覆盖」等共 3 个知识点';
      } else {
        kws = ['课堂笔记', '要点回顾'];
        headline = '本课时共 ' + sents.length + ' 句讲解、' + (r.pages || []).length + ' 页课件';
      }
      var points = sents.slice(0, 4).map(function (s) {
        return { text: clipText(s.text, 64), sentenceId: s.id };
      });
      var plan = off.get('plan.' + lessonId, null);
      var res = off.get('quizResults.' + quiz.quizId, null);
      var na;
      if (!res) {
        na = { text: '先花 2 分钟做 3 道随堂自测，检验刚才的 AI 速览。', label: '开始自测', action: 'quiz' };
      } else if (res.score < res.total) {
        na = { text: '随堂自测答对 ' + res.score + '/' + res.total + '：用提示阶梯重做错题，再继续学习计划。', label: '重做自测', action: 'quiz' };
      } else if (!plan) {
        na = { text: '把本课时的疑点、错题和资源整理成一张可打勾的学习清单。', label: '生成学习计划', action: 'plan' };
      } else {
        var pending = plan.items.filter(function (i) { return i.status !== 'done'; }).length;
        na = pending > 0
          ? { text: '学习计划还有 ' + pending + ' 项待完成，按计划逐项打勾。', label: '查看计划', action: 'plan' }
          : { text: '还有没弄懂的点？在右侧「AI 学伴」直接追问，回答会带课堂原句出处。', label: '去提问', action: 'chat' };
      }
      return {
        lessonId: lessonId, provider: 'mock', generatedAt: '2026-12-15T10:00:00+08:00',
        headline: headline, points: points, keywords: kws,
        autoQuizId: quiz.quizId, autoQuiz: quiz,
        planId: plan ? plan.planId : null, nextAction: na
      };
    });
  }
  function getLessonBrief(lessonId) {
    if (isOffline()) return offlineBrief(lessonId);
    return request('/api/v1/lessons/' + enc(lessonId) + '/brief', { method: 'GET' }, 40000).catch(function (e) {
      if (e.offline) return offlineBrief(lessonId);
      // 后端没有该课时（如内置样例课时 les_20261215_001）或旧后端无此端点 → 离线样例口径
      if (e.status === 404 || e.status === 405 || e.status === 501) return offlineBrief(lessonId);
      throw e;
    });
  }

  /** 离线逐页学习笔记（确定性规则模板，与服务端 study_notes v2 mock 口径同构）：
   *  四段式深度讲解（①②③④）＋4–5 条要点＋知识扩展＋1–2 条易错提醒。 */
  function ruleNotesFromResult(r) {
    var vps = (r && r.visualPages) || [];
    return ((r && r.pages) || []).map(function (p, i) {
      var vp = vps[i] || null;
      var lines = vp && vp.ocrText ? String(vp.ocrText).split('\n') : [];
      lines = lines.map(function (x) { return x.trim(); }).filter(function (x) { return x.length >= 4; });
      var pts = (p.points || []).map(function (pt) {
        return String(pt && pt.text != null ? pt.text : (pt || '')).trim();
      }).filter(Boolean);
      var qs = (p.quotes || []).map(function (q) { return String(q.text || '').trim(); }).filter(Boolean);
      var material = (pts.length ? pts : (lines.length ? lines : qs)).slice(0, 5);
      var title = String(p.title || ('画面 ' + (p.pageNo || i + 1))).split(' - ')[0].trim();
      var kp = clipText(title || ('画面 ' + (p.pageNo || i + 1)), 18);
      var m0 = material[0] ? material[0].replace(/[。；;，,.]+$/, '') : '';
      var m1 = material[1] ? material[1].replace(/[。；;，,.]+$/, '') : '';
      var expl = '① 概念：本页围绕「' + kp + '」展开' +
        (m0 ? '，核心信息是：' + m0 + '。' : '，离线样例未识别出文字素材，可结合原视频画面理解。') +
        '\n② 原理：' + (m1
          ? '画面/要点进一步说明：' + m1 + '。理解时把这条信息与「' + kp + '」的定义对应起来。'
          : '先明确「' + kp + '」在整节课知识体系中的位置，再把它与前后知识点建立联系。') +
        '\n③ 用法：学习本页时按“看画面 → 读要点 → 复述操作”的顺序走一遍，把「' + kp +
        '」用自己的话讲清楚，并回到原视频对应时间点核对演示步骤。' +
        '\n④ 易错：只记住操作步骤却说不清适用条件，或忽略画面中的参数与边界提示；复习时用自测题检验是否真正掌握。';
      var kps = [];
      material.forEach(function (x) {
        var t = clipText(x.replace(/[。；;，,.]+$/, ''), 38);
        if (t && kps.indexOf(t) < 0) kps.push(t);
      });
      var fillers = [
        '先用自己的话复述「' + kp + '」的定义与作用',
        '回到原视频核对本页演示步骤与参数',
        '把本页知识点与相邻页面建立联系',
        '用一道自测题检验是否真正掌握'
      ];
      fillers.forEach(function (f) {
        if (kps.length < 4 && kps.indexOf(f) < 0) kps.push(f);
      });
      kps = kps.slice(0, 5);
      var deep = '「' + kp + '」不是孤立的知识点：它通常与上一页的概念铺垫、下一页的操作演示连成一条线。' +
        '学习时可以先回答三个问题：它解决什么问题、在什么前提下使用、用错时会出现什么现象。' +
        '把这三个答案写进自己的笔记，再回到课时页做一次随堂自测，比单纯重复阅读更容易形成长期记忆。';
      var pitfalls = [
        '只背步骤不理解适用条件，换一个场景就不会用',
        '忽略画面中的参数与边界提示，操作后未核对运行结果'
      ];
      return {
        pageNo: p.pageNo, knowledgePoint: kp, explanation: expl,
        keyPoints: kps, deepDive: deep, pitfalls: pitfalls,
        source: lines.length ? 'ocr' : (pts.length ? 'sentence' : 'none')
      };
    });
  }
  function offlineStudyNotes(lessonId) {
    return offlineResult(lessonId).then(function (r) {
      return {
        lessonId: lessonId, provider: 'mock', generatedAt: new Date().toISOString(),
        items: ruleNotesFromResult(r)
      };
    });
  }
  function getStudyNotes(lessonId) {
    if (isOffline()) return offlineStudyNotes(lessonId);
    return request('/api/v1/lessons/' + enc(lessonId) + '/study-notes', { method: 'GET' }, 150000)
      .catch(function (e) {
        if (e.offline) return offlineStudyNotes(lessonId);
        if (e.status === 404 || e.status === 405 || e.status === 501) return offlineStudyNotes(lessonId);
        throw e;
      });
  }

  function offlineChat(lessonId, question, history) {
    return Promise.all([offlineResult(lessonId), mockLearning(), offlineBrief(lessonId)]).then(function (arr) {
      var r = arr[0] || {}, L = arr[1], brief = arr[2];
      var q = String(question || '').trim();
      if (!q) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'question 不能为空'));
      var sents = r.sentences || [];
      var base = { lessonId: lessonId, provider: 'mock' };
      if (/讲什么|讲了什么|重点|总结|概括|回顾|笔记/.test(q)) {
        var lines = ['本节速览：' + brief.headline];
        brief.points.forEach(function (p, i) { lines.push((i + 1) + '. ' + p.text); });
        lines.push('（演示口径：速览由本课时转写原句抽取，逐句细节见左侧转写。）');
        var cit = brief.points.filter(function (p) { return p.sentenceId; });
        return Object.assign(base, {
          answer: lines.join('\n\n'),
          citations: cit.map(function (p) { return p.sentenceId; }),
          citationDetails: cit.map(function (p) {
            var s = sents.filter(function (x) { return x.id === p.sentenceId; })[0] || {};
            return { sentenceId: p.sentenceId, text: s.text || p.text, startMs: s.startMs || 0 };
          }),
          followups: ['「' + brief.keywords[0] + '」能再展开讲讲吗？', '帮我出几道自测题', '有哪些推荐资源？']
        });
      }
      var kws = [];
      L.resources.forEach(function (res) {
        (res.tags || []).forEach(function (t) { if (q.indexOf(t) >= 0 && kws.indexOf(t) < 0) kws.push(t); });
      });
      var frag = q.match(/[\u4e00-\u9fff]{2,6}/g) || [];
      var keys = kws.concat(frag);
      var cited = sents.filter(function (s) {
        return keys.some(function (k) { return s.text.indexOf(k) >= 0; });
      }).slice(0, 2);
      if (!cited.length) {
        return Object.assign(base, {
          answer: '在本次课时的转写与课件里，没有找到直接讲「' + clipText(q, 24) + '」的句子（演示口径）。可以换个更具体的问法，或先看顶部的 AI 速览。',
          citations: [], citationDetails: [],
          followups: ['这节课讲了哪些重点？', '帮我解释一下课上的疑点', '给我出几道自测题']
        });
      }
      var paras = cited.map(function (s) { return '课堂原句（' + s.id + '）：「' + clipText(s.text, 80) + '」'; });
      var canned = L.explanations[cited[0].id];
      paras.push(canned ? canned.text : L.explanations.fallback.text.replace('{sentence}', cited[0].text));
      paras.push('（演示口径：以上为离线模板回答，已引用课堂原句，请对照原句与课件核对。）');
      var fk = kws.length >= 2 ? kws : keys;
      var fus = [];
      if (fk.length >= 2) fus.push('「' + fk[0] + '」和「' + fk[1] + '」有什么区别？');
      fus.push('这部分最容易踩的坑是什么？', '用一句话帮我总结这部分');
      return Object.assign(base, {
        answer: paras.join('\n\n'),
        citations: cited.map(function (s) { return s.id; }),
        citationDetails: cited.map(function (s) { return { sentenceId: s.id, text: s.text, startMs: s.startMs || 0 }; }),
        followups: fus.slice(0, 3)
      });
    });
  }
  function askLessonAI(lessonId, question, history) {
    var q = String(question || '').trim();
    if (!q) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'question 不能为空'));
    var hist = (history || []).slice(-6);
    if (isOffline()) {
      return offlineChat(lessonId, q, hist).then(function (res) {
        var key = 'chatHist.' + lessonId;
        var arr = off.get(key, []);
        var nowIso = new Date().toISOString();
        arr.push({ msgId: 'cm_' + rand(8), id: 'cm_' + rand(8), role: 'user', content: q, citations: [], citationDetails: [], createdAt: nowIso });
        arr.push({ msgId: 'cm_' + rand(8), id: 'cm_' + rand(8), role: 'assistant', content: res.answer || '', citations: res.citations || [], citationDetails: res.citationDetails || [], createdAt: nowIso });
        off.set(key, arr.slice(-100));
        return res;
      });
    }
    return request('/api/v1/lessons/' + enc(lessonId) + '/chat', jsonOpts('POST', { question: q, history: hist }), 40000).catch(function (e) {
      if (e.offline) return offlineChat(lessonId, q, hist);
      if (e.status === 404 || e.status === 405 || e.status === 501) return offlineChat(lessonId, q, hist);
      throw e;
    });
  }

  function offlineHint(quizId, questionId, level) {
    var store = off.get('quizStore', {});
    var quiz = store[quizId];
    if (!quiz) return Promise.reject(httpErr(404, 'QUIZ_NOT_FOUND', '找不到试卷 ' + quizId));
    var q = quiz.questions.filter(function (x) { return x.id === questionId; })[0];
    if (!q) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'questionId 不属于该测验'));
    if (!(level >= 1 && level <= 3)) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'level 必须是 1~3'));
    var frag = (String(q.stem).match(/[\u4e00-\u9fff]{2,6}/g) || ['题干关键词'])[0];
    var out = { quizId: quizId, questionId: questionId, level: level, provider: 'mock', revealAnswer: level === 3 };
    if (level === 1) {
      out.text = '审题：先圈出题干里的「' + frag + '」，回忆老师讲这个知识点时强调的前提条件，再把四个选项逐个代回题干，看哪个同时满足「对象」与「前提」。（演示口径）';
    } else if (level === 2) {
      var wi = (q.answerIndex + 1) % q.options.length;
      out.text = '排除法：先看「' + clipText(q.options[wi], 24) + '」——它和题干讨论的对象或前提对不上，可以排除；剩下的选项里只有一个能同时满足题干条件，再对照「' + frag + '」判断一次。（演示口径）';
    } else {
      out.text = '答案是 ' + 'ABCD'[q.answerIndex] + '.「' + q.options[q.answerIndex] + '」。' + (q.analysis || '') + '（演示口径）';
    }
    return Promise.resolve(out);
  }
  function getQuizHint(quizId, questionId, level) {
    if (isOffline()) return offlineHint(quizId, questionId, level);
    return request('/api/v1/quizzes/' + enc(quizId) + '/hint', jsonOpts('POST', { questionId: questionId, level: level }), 30000).catch(function (e) {
      if (e.offline) return offlineHint(quizId, questionId, level);
      if (e.status === 404 || e.status === 405 || e.status === 501) return offlineHint(quizId, questionId, level);
      throw e;
    });
  }

  function offlineReason(res, kws) {
    var hay = (res.title + ' ' + (res.tags || []).join(' ') + ' ' + (res.note || '')).toLowerCase();
    var hit = null;
    (kws || []).some(function (k) {
      if (hay.indexOf(String(k).toLowerCase()) >= 0) { hit = k; return true; }
      return false;
    });
    if (hit) return '命中关键词「' + hit + '」' + (res.note ? '：' + res.note : '，可作为课后延伸阅读或动手练习。');
    if (kws && kws.length) return '与「' + kws[0] + '」同属本课时拓展范围，可作为课后延伸阅读或动手练习。';
    return '按你的专业与年级匹配，可作为课后延伸阅读或动手练习。';
  }
  function recommendResources(keywords, opts) {
    opts = opts || {};
    var kws = Array.isArray(keywords) ? keywords.filter(Boolean)
      : String(keywords || '').split(/[,，、\s]+/).filter(Boolean);
    if (!kws.length) return Promise.reject(httpErr(422, 'INVALID_REQUEST', 'keywords 至少提供一个关键词'));
    function local() {
      return getResources({ keywords: kws.join(','), major: opts.major, grade: opts.grade, limit: opts.limit || 8 }).then(function (rl) {
        return {
          items: rl.items.map(function (it) { return Object.assign({}, it, { reason: offlineReason(it, kws) }); }),
          keywords: kws, matchedBy: 'pool-keyword', poolSize: rl.poolSize, provider: 'mock'
        };
      });
    }
    if (isOffline()) return local();
    return request('/api/v1/resources/recommend', jsonOpts('POST', {
      keywords: kws, major: opts.major, grade: opts.grade, limit: opts.limit || 8
    }), 30000).catch(function (e) {
      if (e.offline) return local();
      if (e.status === 404 || e.status === 405 || e.status === 501) return local();
      throw e;
    });
  }

  function offlineHomeBrief() {
    return Promise.all([mockLearning(), listLessons({}), localStats(), getProfile()]).then(function (arr) {
      var L = arr[0], ls = arr[1].items || [], prof = arr[3];
      // 仅统计真实课时（离线 demo 样例不算已上传课时）
      var own = ls.filter(function (x) { return x.lessonId !== 'les_20261215_001'; });
      if (!own.length) {
        var demo = ls.filter(function (x) { return x.lessonId === 'les_20261215_001'; })[0];
        if (demo) {
          var dtitle = clipText(demo.title || demo.lessonId, 24);
          return {
            generatedAt: '2026-12-22T09:00:00+08:00', provider: 'mock',
            headline: '离线演示模式：可先看内置样例《' + dtitle + '》体验 AI 全流程。',
            points: [
              '样例课时已带 AI 速览、3 道随堂自测与学习计划种子',
              '上传一段自己的课堂录音，即可体验「完成即自动产出」',
              '进入课时可试 AI 学伴追问、提示阶梯与资源推荐理由'
            ],
            suggestion: { text: '打开样例课时，体验 AI 速览 → 自测 → 提示阶梯 → 学伴', label: '看样例', action: 'lesson', lessonId: 'les_20261215_001' }
          };
        }
        return {
          generatedAt: '2026-12-22T09:00:00+08:00', provider: 'mock',
          headline: '还没有课堂记录：上传一段课堂录音，AI 会自动产出速览、自测题与学习计划。',
          points: [
            '上传录音 → 自动转写、对齐课件页、标出疑点',
            '课时生成后自动产出 AI 速览、3 道随堂自测与学习计划',
            '学习计划的每条资源都附带推荐理由'
          ],
          suggestion: { text: '上传第一段课堂录音，体验全自动产出', label: '去上传', action: 'upload', lessonId: null }
        };
      }
      var latest = own[0];
      var title = clipText(latest.title || latest.lessonId, 24);
      var weak = [];
      own.forEach(function (x) { (off.get('weak.' + x.lessonId, [])).forEach(function (w) { weak.push(w); }); });
      var points = ['最近在学《' + title + '》，已保存 ' + own.length + ' 个课时。'];
      if (weak.length) points.push('有 ' + weak.length + ' 个薄弱点待巩固：' + clipText(String(weak[0].stem || '').replace(/[？?。.！!]+$/, ''), 18) + '。');
      else points.push('目前没有判错的薄弱点，保持这个节奏。');
      if (prof.checkedInToday) points.push('今天已打卡，已连续打卡 ' + prof.streakDays + ' 天。');
      else points.push('今天还没打卡' + (prof.streakDays ? '（已连续 ' + prof.streakDays + ' 天，别断）' : '') + '。');
      var plan = off.get('plan.' + latest.lessonId, null);
      var total = plan ? plan.items.length : 0;
      var done = plan ? plan.items.filter(function (i) { return i.status === 'done'; }).length : 0;
      if (total) points.push('学习计划完成 ' + done + '/' + total + ' 项。');
      var sug;
      if (weak.length) sug = { text: '先回《' + title + '》看错题解析，再用提示阶梯重做一遍。', label: '去巩固', action: 'lesson', lessonId: latest.lessonId };
      else if (total && done < total) sug = { text: '继续推进《' + title + '》的学习计划，完成剩余 ' + (total - done) + ' 项。', label: '去学习', action: 'plan', lessonId: latest.lessonId };
      else sug = { text: '回到《' + title + '》做一次随堂自测，或上传新的课堂录音。', label: '去自测', action: 'lesson', lessonId: latest.lessonId };
      return {
        generatedAt: '2026-12-22T09:00:00+08:00', provider: 'mock',
        headline: '最近在学《' + title + '》：' + (weak.length ? '有薄弱点待巩固' : '节奏不错，继续保持') + '。',
        points: points.slice(0, 4), suggestion: sug
      };
    });
  }
  function getHomeBrief() {
    if (isOffline()) return offlineHomeBrief();
    return request('/api/v1/home/brief', { method: 'GET' }, 30000).catch(function (e) {
      if (e.offline) return offlineHomeBrief();
      if (e.status === 404 || e.status === 405 || e.status === 501) return offlineHomeBrief();
      throw e;
    });
  }

  /** 我的学习榜：纯本机统计（学时/句数/纠错/测验正确率），不做他人排行。 */
  function localStats() {
    var metas = metaList();
    var studyMs = 0, sentences = 0, corrections = 0;
    metas.forEach(function (m) {
      studyMs += m.durationMs || 0;
      sentences += m.sentenceCount || 0;
      corrections += corrStore(m.lessonId).count;
    });
    var hist = off.get('quizHistory', []);
    var qTotal = 0, qCorrect = 0;
    hist.forEach(function (h) { qTotal += h.total || 0; qCorrect += h.score || 0; });
    return Promise.resolve({
      lessonCount: metas.length, studyMs: studyMs, sentenceCount: sentences,
      correctionCount: corrections, quizCount: hist.length,
      quizTotal: qTotal, quizCorrect: qCorrect,
      accuracy: qTotal ? Math.round(qCorrect / qTotal * 1000) / 10 : null
    });
  }
  function dailyState() {
    var today = todayStr();
    var imported = metaList().some(function (m) { return (m.createdAt || '').slice(0, 10) === today; });
    var daily = todayDaily();
    var hist = off.get('quizHistory', []);
    var quizPassed = daily.quizPassed > 0 || hist.some(function (h) {
      return (h.createdAt || '').slice(0, 10) === today && h.total > 0 && h.score === h.total;
    });
    return Promise.resolve({ imported: imported, resolved: daily.resolved > 0, quizPassed: quizPassed });
  }

  /* ---------- 视频 → PPT / 语音要点 PPT（v0.4.0-draft：deck 辅助能力，不侵入笔记主链） ---------- */
  var DECK_MODE_TEXT = {
    fusion: '融合（画面＋语音）', 'visual-recover': '画面还原', 'transcript-keypoints': '语音要点'
  };
  function deckStore() { return off.get('decks', {}); }

  /** 离线创建 deck：无结果→409 NO_RESULT；visual-recover 无画面帧→422 NO_VISUAL_SLIDES（诚实空态）。 */
  function simCreateDeck(lessonId, req) {
    req = req || {};
    var mode = req.mode || 'fusion';
    return demoLessonIds().then(function (demoIds) {
      if (!metaGet(lessonId) && demoIds.indexOf(lessonId) < 0) {
        return Promise.reject(httpErr(409, 'NO_RESULT', '该课时还没有完成的转写结果，请先完成录音/视频处理'));
      }
      return offlineResult(lessonId);
    }).then(function (r) {
      var vps = r.visualPages || [];
      if (mode === 'visual-recover' && !vps.length) {
        return Promise.reject(httpErr(422, 'NO_VISUAL_SLIDES', '该课时没有可用画面帧，无法画面还原；可改选语音要点模式'));
      }
      var deckId = 'dek_off_' + rand(6);
      var d = {
        deckId: deckId, lessonId: lessonId, mode: mode, options: req.options || {},
        provider: 'mock', createdAt: new Date().toISOString()
      };
      var decks = deckStore();
      decks[deckId] = d;
      off.set('decks', decks);
      return {
        deckId: deckId, lessonId: lessonId, mode: mode, status: 'queued', provider: 'mock',
        createdAt: d.createdAt, badges: [], slideCount: 0
      };
    });
  }

  /** 离线 outline 构造器：确定性 mock，形状与契约 DeckOutline/DeckSlide 一致。 */
  function buildOfflineOutline(d, r) {
    var opts = d.options || {};
    var maxSlides = opts.maxSlides || 24;
    var includeBoard = opts.includeBoard !== false;
    var meta = metaGet(d.lessonId);
    var title = (meta && meta.title) || '课时要点 PPT';
    var vps = (r.visualPages || []).filter(function (vp) { return includeBoard || vp.kind !== 'board'; });
    var useVisual = (d.mode === 'fusion' || d.mode === 'visual-recover') && vps.length > 0;
    var degraded = d.mode === 'fusion' && !vps.length;
    var slides = [];
    var n = 0;
    function nid() { n += 1; return 'sl_' + pad2(n); }
    var pageNotes = ruleNotesFromResult(r);
    var noteByPage = {};
    pageNotes.forEach(function (x) { noteByPage[x.pageNo] = x; });
    var kpList = [];
    pageNotes.forEach(function (x) {
      if (x.knowledgePoint && kpList.indexOf(x.knowledgePoint) < 0) kpList.push(x.knowledgePoint);
    });
    var coverBullets = ['共 ' + pageNotes.length + ' 页课件 · 演示口径模板'];
    if (kpList.length) coverBullets.push('知识点：' + kpList.slice(0, 5).join(' · '));
    var modeLabel = d.mode === 'visual-recover' ? '画面恢复'
      : d.mode === 'transcript-keypoints' ? '转写要点' : '融合';
    var coverChips = [pageNotes.length + ' 个知识点'];
    if (vps.length) coverChips.push(vps.length + ' 张教学画面');
    if ((r.sentences || []).length) coverChips.push((r.sentences || []).length + ' 句转写');
    coverChips.push('模式：' + modeLabel);
    slides.push({
      slideId: nid(), layout: 'cover', title: title, bullets: coverBullets,
      chips: coverChips,
      topicLine: kpList.length ? ('知识脉络：' + kpList.slice(0, 6).join(' · ') +
        (kpList.length > 6 ? ' 等' : '')) : '',
      footNote: '依据：画面 OCR＋AI 提炼（演示口径模板） · 课时 ' + d.lessonId,
      notes: []
    });
    var tocBullets = kpList.map(function (k, i) { return k + ' · 第 ' + (i + 1) + ' 页'; }).slice(0, 12);
    slides.push({
      slideId: nid(), layout: 'toc', title: '目录', bullets: tocBullets,
      tocTotal: kpList.length, notes: []
    });
    if (useVisual) {
      vps.forEach(function (vp, i) {
        var note = noteByPage[i + 1] || {};
        var kp = note.knowledgePoint || ((vp.kind === 'board' ? '板书还原 ' : '画面还原 ') + (i + 1));
        var sNotes = r.sentences.filter(function (s) { return s.startMs >= vp.t0Ms && s.startMs < vp.t1Ms; })
          .map(function (s) { return { sentenceId: s.id, text: s.text, atMs: s.startMs }; });
        var bullets = (note.keyPoints && note.keyPoints.length)
          ? note.keyPoints
          : (vp.ocrText ? String(vp.ocrText).split('\n').slice(1, 4) : []);
        slides.push({
          slideId: nid(), layout: vp.kind === 'board' ? 'board' : 'visual',
          title: kp, knowledgePoint: kp, explanation: note.explanation || '',
          deepDive: note.deepDive || '',
          pitfalls: (note.pitfalls || []).slice(0, 2),
          bullets: bullets,
          pageNo: i + 1, cropped: false,
          timeLabel: fmtT(vp.t0Ms) + '–' + fmtT(vp.t1Ms),
          frameUrl: vp.frameUrl, ocrText: vp.ocrText || '', ocrConfidence: vp.ocrConfidence,
          notes: sNotes
        });
      });
    }
    if (d.mode !== 'visual-recover') {
      (r.pages || []).forEach(function (p) {
        var sents = r.sentences.filter(function (s) { return s.pageNo === p.pageNo; });
        if (!sents.length) return;
        var note = noteByPage[p.pageNo] || {};
        var kp = note.knowledgePoint || p.title || ('第 ' + p.pageNo + ' 页要点');
        slides.push({
          slideId: nid(), layout: 'keypoints', title: kp,
          knowledgePoint: kp, explanation: note.explanation || '',
          deepDive: note.deepDive || '',
          pitfalls: (note.pitfalls || []).slice(0, 2),
          pageNo: p.pageNo,
          bullets: sents.slice(0, 5).map(function (s) { return s.text; }),
          notes: sents.map(function (s) { return { sentenceId: s.id, text: s.text, atMs: s.startMs }; })
        });
      });
      var gaps = r.sentences.filter(function (s) { return s.pageNo == null; });
      if (gaps.length) {
        slides.push({
          slideId: nid(), layout: 'section', title: '拓展 / 板书讲解',
          explanation: '① 概念：本段是没有对应课件页的拓展/板书讲解。\n' +
            '② 原理：老师在没有切换课件的情况下补充推导或举例，信息主要来自口头表达。\n' +
            '③ 用法：回听对应时间段的原句，把推导过程补全到笔记里。\n' +
            '④ 易错：忽略口头补充内容，导致只记住课件上的结论。',
          deepDive: '口头补充往往包含老师对重点的强调与考试提示，建议结合时间戳回听原句，把推导步骤和例子补全到对应知识点旁边。',
          pitfalls: ['只记课件结论而漏掉口头推导过程'],
          bullets: gaps.slice(0, 5).map(function (s) { return s.text; }),
          notes: gaps.map(function (s) { return { sentenceId: s.id, text: s.text, atMs: s.startMs }; })
        });
      }
    }
    var endItems = [];
    pageNotes.forEach(function (n) {
      if (!n.knowledgePoint || endItems.some(function (it) { return it.title === n.knowledgePoint; })) return;
      endItems.push({ title: n.knowledgePoint, hint: (n.keyPoints && n.keyPoints[0]) ? n.keyPoints[0].slice(0, 40) : '' });
    });
    endItems = endItems.slice(0, 6);
    var endBullets = kpList.slice(0, 4).map(function (k) { return '回顾：' + k; });
    if (!endBullets.length) endBullets = ['回顾关键结论', '结合时间戳回听原句'];
    slides.push({
      slideId: nid(), layout: 'end', title: '小结 · 复习清单',
      bullets: endBullets, endItems: endItems, notes: []
    });
    slides = slides.slice(0, Math.max(3, maxSlides));
    var badges = ['mock-outline'];
    if (useVisual) badges.push('mock-ocr', 'raster-not-editable');
    if (degraded) badges.push('degraded-no-visual');
    if (slides.some(function (s) { return s.ocrConfidence != null && s.ocrConfidence < LOW_CONFIDENCE; })) badges.push('low-confidence');
    return { outline: { title: title, slides: slides }, badges: badges };
  }

  /** 离线 deck 视图：按创建时间推进 queued→building→done（刷新可恢复）。 */
  function offlineDeckView(d) {
    var age = Date.now() - new Date(d.createdAt).getTime();
    var base = { deckId: d.deckId, lessonId: d.lessonId, mode: d.mode, provider: d.provider || 'mock', createdAt: d.createdAt };
    if (age < 900) return Promise.resolve(Object.assign(base, { status: 'queued', badges: [], slideCount: 0 }));
    if (age < 2600) return Promise.resolve(Object.assign(base, { status: 'building', badges: [], slideCount: 0 }));
    return offlineResult(d.lessonId).then(function (r) {
      var built = buildOfflineOutline(d, r);
      return Object.assign(base, {
        status: 'done', outline: built.outline, badges: built.badges,
        slideCount: built.outline.slides.length,
        pptxUrl: '/api/v1/decks/' + d.deckId + '/pptx',
        finishedAt: new Date(new Date(d.createdAt).getTime() + 2600).toISOString()
      });
    });
  }

  function createDeck(lessonId, req) {
    if (isOffline()) return simCreateDeck(lessonId, req);
    return request('/api/v1/lessons/' + enc(lessonId) + '/deck', jsonOpts('POST', req || {})).catch(function (e) {
      // 旧后端无 /deck 端点（404/405/501）或掉线 → 本地演示；409/422/502 等真实业务错误照抛
      if (e.offline || e.status === 404 || e.status === 405 || e.status === 501) return simCreateDeck(lessonId, req);
      throw e;
    });
  }
  function getDeck(deckId) {
    var decks = deckStore();
    if (isOffline()) {
      if (decks[deckId]) return offlineDeckView(decks[deckId]);
      return Promise.reject(httpErr(404, 'NOT_FOUND', '离线演示模式下找不到 PPT 任务 ' + deckId));
    }
    return request('/api/v1/decks/' + enc(deckId), { method: 'GET' }).catch(function (e) {
      if (e.offline && decks[deckId]) return offlineDeckView(decks[deckId]);
      throw e;
    });
  }
  function listDecks(lessonId) {
    function local() {
      var decks = deckStore();
      var ds = Object.keys(decks).map(function (k) { return decks[k]; })
        .filter(function (d) { return d.lessonId === lessonId; })
        .sort(function (a, b) { return String(b.createdAt).localeCompare(String(a.createdAt)); });
      return Promise.all(ds.map(offlineDeckView)).then(function (items) { return { items: items }; });
    }
    if (isOffline()) return local();
    return request('/api/v1/lessons/' + enc(lessonId) + '/decks', { method: 'GET' }).catch(function (e) {
      if (e.offline || e.status === 404 || e.status === 405 || e.status === 501) return local();
      throw e;
    });
  }

  // 初始化：强制离线标志
  if (forcedOffline()) setMode('offline', '手动开启离线演示');

  /* ================= 测评中心 v1（契约 v0.6.0-draft，2026-12-22） =================
   * 在线调用 /api/v1/assessment/*；离线读取 web/mock/question_bank.json（272 题），
   * 本地组卷/判分/错题本（localStorage classlens.off.assessment.wrong）/搜题，并诚实标注离线口径。
   * 离线搜题准确率口径与后端一致：只对已校验题库给标准答案；待校验题不冒充答案；题库外不编造。 */
  var _mockQuestionBank = null;
  var QB_TYPE_LABELS = { single: '单选题', judge: '判断题', multi: '多选题', fill: '填空题', short: '简答题', comprehensive: '综合题' };
  var QB_OBJ_TYPES = ['single', 'judge'];
  var EBB_DAYS = [1, 2, 4, 7, 15, 30];
  var MASTERY_THRESHOLD = 0.75;
  var QB_CATEGORIES = {
    '软件测试': ['测试基础', '白盒测试', '黑盒测试', '单元测试', '自动化测试', '性能测试'],
    '软件工程': ['软件工程基础', '软件过程模型', '可行性研究与需求', '软件设计', '编码与维护', '项目管理']
  };
  var QB_RESOURCE_KEYWORDS = ['软件测试', '白盒测试', '黑盒测试', '单元测试', '自动化测试', '性能测试', '测试用例', '等价类', '边界值', '逻辑覆盖', '语句覆盖', '判定覆盖', '路径覆盖', 'Selenium', 'pytest', 'JMeter', '软件工程', '瀑布模型', '敏捷', '需求分析', 'UML', '用例图', '类图', '耦合', '内聚', '软件维护'];

  function mockQuestionBank() {
    if (!_mockQuestionBank) {
      _mockQuestionBank = fetch('mock/question_bank.json').then(function (r) {
        if (!r.ok) throw new Error('内置测评题库加载失败 HTTP ' + r.status);
        return r.json();
      });
    }
    return _mockQuestionBank.then(function (base) {
      var extra = off.get('assessment.bankExtra', []);
      return base.concat(Array.isArray(extra) ? extra : []);
    });
  }
  function qbHash(str) {
    var h = 5381, s = String(str || '');
    for (var i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) >>> 0;
    return h.toString(16).padStart(8, '0');
  }
  function qbAnswerKey(q) {
    var idx = q.answerIndex, opts = q.options || [];
    if (typeof idx !== 'number' || idx < 0 || idx >= opts.length) return null;
    if (q.type === 'judge') return idx === 0 ? '正确' : '错误';
    return idx < 4 ? 'ABCD'[idx] : String(idx + 1);
  }
  function qbAnswerIndices(q) {
    if (Array.isArray(q.answerIndices) && q.answerIndices.length) return q.answerIndices.map(Number);
    if (q.type === 'multi') {
      var raw = String(q.answerKey || q.answerText || '');
      var out = [];
      for (var i = 0; i < raw.length; i++) {
        var k = 'ABCDEFGH'.indexOf(raw[i].toUpperCase());
        if (k >= 0 && out.indexOf(k) < 0) out.push(k);
      }
      if (out.length) return out.sort(function (a, b) { return a - b; });
    }
    return typeof q.answerIndex === 'number' ? [q.answerIndex] : [];
  }
  function qbAnswerLabel(q) {
    if (q.type === 'multi') {
      var idxs = qbAnswerIndices(q), optsM = q.options || [];
      var letters = idxs.map(function (i) { return i < 4 ? 'ABCD'[i] : String(i + 1); }).join('、');
      if (letters) return letters + (optsM.length ? '（' + idxs.map(function (i) { return optsM[i]; }).filter(Boolean).join('；') + '）' : '');
    }
    var idx = q.answerIndex, opts = q.options || [];
    if (typeof idx === 'number' && idx >= 0 && idx < opts.length) {
      if (q.type === 'judge') return opts[idx];
      return (idx < 4 ? 'ABCD'[idx] : String(idx + 1)) + '．' + opts[idx];
    }
    return q.answerText || '';
  }
  function qbNormText(s) {
    s = String(s == null ? '' : s).toLowerCase().replace(/\u3000/g, ' ');
    s = s.replace(/[（(]\s*[A-Da-d√×✓✗对错]?\s*[）)]/g, '');
    s = s.replace(/^\s*\d+\s*[、.．]\s*/, '');
    return s.replace(/[^\w\u4e00-\u9fff]+/g, '');
  }
  function qbBigrams(s) {
    var set = {};
    if (s.length < 2) { if (s) set[s] = 1; return set; }
    for (var i = 0; i < s.length - 1; i++) set[s.slice(i, i + 2)] = 1;
    return set;
  }
  function qbDice(a, b) {
    var A = qbBigrams(a), B = qbBigrams(b), ka = Object.keys(A), kb = Object.keys(B);
    if (!ka.length && !kb.length) return 0;
    var inter = 0;
    kb.forEach(function (k) { if (A[k]) inter++; });
    return (2 * inter) / (ka.length + kb.length || 1);
  }
  function qbAnswerLabelLegacy(q) {
    return qbAnswerLabel(q);
  }
  function qbQuestionView(q) {
    var verified = !!q.verified;
    return {
      id: q.id, source: q.source || q.sourceName || '', sourceNo: q.sourceNo == null ? null : q.sourceNo,
      type: q.type || 'single', typeLabel: QB_TYPE_LABELS[q.type] || '题目',
      stem: q.stem || '', options: q.options || [],
      answerIndex: verified ? (typeof q.answerIndex === 'number' ? q.answerIndex : null) : (typeof q.answerIndex === 'number' ? q.answerIndex : null),
      answerIndices: q.answerIndices || undefined,
      answerKey: verified ? qbAnswerKey(q) : null, answerLabel: verified ? qbAnswerLabel(q) : null,
      answerText: verified ? (q.answerText == null ? null : q.answerText) : null,
      analysis: q.analysis || '', domain: q.domain || 'cs',
      category: q.category || '软件测试', subcategory: q.subcategory || '测试基础',
      difficulty: q.difficulty || '入门', tags: q.tags || [],
      verified: verified, verifiedBy: q.verifiedBy || 'pending',
      originKind: q.originKind || 'seed', refSource: q.refSource || null
    };
  }
  function qbFacets(bank) {
    var cats = {}, subs = {}, types = {}, diffs = {}, sources = {};
    bank.forEach(function (q) {
      var c = q.category || '软件测试', s = q.subcategory || '测试基础', t = q.type || 'single', d = q.difficulty || '入门', src = q.source || '';
      cats[c] = (cats[c] || 0) + 1;
      subs[c + '\u0001' + s] = (subs[c + '\u0001' + s] || 0) + 1;
      types[t] = (types[t] || 0) + 1;
      diffs[d] = (diffs[d] || 0) + 1;
      sources[src] = (sources[src] || 0) + 1;
    });
    var subList = [];
    Object.keys(QB_CATEGORIES).forEach(function (cat) {
      if (!cats[cat]) return;
      QB_CATEGORIES[cat].forEach(function (sub) {
        var cnt = subs[cat + '\u0001' + sub] || 0;
        if (cnt > 0) subList.push({ category: cat, name: sub, count: cnt });
      });
    });
    return {
      domains: bank.length ? [{ key: 'cs', label: '计算机与软件', count: bank.length }] : [],
      categories: Object.keys(QB_CATEGORIES).filter(function (c) { return cats[c]; }).map(function (c) { return { name: c, count: cats[c] }; }),
      subcategories: subList,
      types: ['single', 'judge', 'fill', 'short', 'comprehensive'].filter(function (t) { return types[t]; }).map(function (t) { return { type: t, label: QB_TYPE_LABELS[t], count: types[t] }; }),
      difficulties: ['入门', '进阶', '高级'].filter(function (d) { return diffs[d]; }).map(function (d) { return { name: d, count: diffs[d] }; }),
      sources: Object.keys(sources).map(function (s) { return { source: s, count: sources[s] }; })
    };
  }
  function qbWrongList() {
    var list = off.get('assessment.wrong', []);
    return Array.isArray(list) ? list : [];
  }
  function qbWrongSave(list) { off.set('assessment.wrong', list); }
  function qbWrongStats(list) {
    var byStars = [0, 1, 2, 3, 4, 5].map(function (s) { return { stars: s, count: 0 }; });
    var review = 0, mastered = 0;
    list.forEach(function (w) {
      if (w.status === 'mastered') mastered++; else review++;
      var st = (typeof w.stars === 'number' && w.stars >= 0 && w.stars <= 5) ? w.stars : 0;
      byStars[st].count++;
    });
    return { total: list.length, review: review, mastered: mastered, byStars: byStars };
  }
  function qbWrongPublic(w) {
    var my = w.myChoice, opts = w.options || [];
    var myLabel = w.myAnswerText || '';
    if (!myLabel && Array.isArray(w.myChoices) && w.myChoices.length && opts.length) {
      myLabel = w.myChoices.slice().sort(function (a, b) { return a - b; }).map(function (i) { return (i < 4 ? 'ABCD'[i] : String(i + 1)); }).join('、');
    }
    if (!myLabel && typeof my === 'number' && my >= 0 && my < opts.length) {
      myLabel = w.type === 'judge' ? (my === 0 ? '正确' : '错误') : ((my < 4 ? 'ABCD'[my] : String(my + 1)) + '．' + opts[my]);
    }
    var ms = w.masteryState || (w.status === 'mastered' ? 'mastered' : ((w.attemptsCount || 0) > 0 ? 'learning' : 'new'));
    if (w.status !== 'mastered' && ms === 'mastered') ms = (Number(w.attemptsCount || 0) > 0 ? 'learning' : 'new');
    if (w.status === 'mastered') ms = 'mastered';
    return {
      id: w.id, questionId: w.questionId == null ? null : w.questionId,
      type: w.type || 'single', typeLabel: QB_TYPE_LABELS[w.type] || '题目',
      stem: w.stem || '', options: opts,
      answerIndex: typeof w.answerIndex === 'number' ? w.answerIndex : null,
      answerIndices: Array.isArray(w.answerIndices) ? w.answerIndices : undefined,
      answerKey: qbAnswerKey(w), answerLabel: qbAnswerLabel(w) || null,
      answerText: w.answerText == null ? null : w.answerText,
      myChoice: typeof w.myChoice === 'number' ? w.myChoice : null,
      myChoices: Array.isArray(w.myChoices) ? w.myChoices : undefined,
      myAnswerText: w.myAnswerText || '',
      myAnswerLabel: myLabel || null,
      analysis: w.analysis || '', domain: w.domain || 'cs', category: w.category || '软件测试',
      subcategory: w.subcategory || '测试基础', difficulty: w.difficulty || '入门', tags: w.tags || [],
      stars: Math.max(0, Math.min(5, typeof w.stars === 'number' ? w.stars : 0)),
      status: w.status === 'mastered' ? 'mastered' : 'review',
      masteryState: ms,
      masteryProb: typeof w.masteryProb === 'number' ? w.masteryProb : 0,
      attemptsCount: Number(w.attemptsCount || 0), correctAttempts: Number(w.correctAttempts || 0),
      nextReviewAt: w.nextReviewAt || null,
      wrongCount: w.wrongCount || 1, origin: w.origin || 'quiz',
      originLabel: { quiz: '测评自动收录', manual: '手动录入', paper: '试卷作答收录', variant: '举一反三练习' }[w.origin || 'quiz'] || w.origin || '测评收录',
      sourceName: w.sourceName || '', sourceNo: w.sourceNo == null ? null : w.sourceNo,
      lessonId: w.lessonId || null, sourceSentenceId: w.sourceSentenceId || null,
      sourceStartMs: typeof w.sourceStartMs === 'number' ? w.sourceStartMs : null,
      sourcePageNo: typeof w.sourcePageNo === 'number' ? w.sourcePageNo : null,
      verified: !!w.verified, sourceRef: w.sourceRef || '',
      createdAt: w.createdAt || '', updatedAt: w.updatedAt || ''
    };
  }
  function qbDedupe(q) {
    var bid = q.bankQuestionId || q.questionId || (q.id && q.verifiedBy && q.origin !== 'manual' ? q.id : null);
    if (bid) return 'bank:' + bid;
    return 'stem:' + qbHash(qbNormText(q.stem));
  }
  function qbUpsertWrongRecord(fields, opts) {
    opts = opts || {};
    var list = qbWrongList();
    var dedupe = opts.dedupeKey || fields.dedupeKey || qbDedupe(fields);
    var now = new Date().toISOString();
    var existing = null;
    for (var i = 0; i < list.length; i++) if (list[i].dedupeKey === dedupe) { existing = list[i]; break; }
    if (existing) {
      existing.myChoice = fields.myChoice != null ? fields.myChoice : existing.myChoice;
      existing.myAnswerText = fields.myAnswerText != null ? fields.myAnswerText : existing.myAnswerText;
      if (existing.answerIndex == null && typeof fields.answerIndex === 'number') existing.answerIndex = fields.answerIndex;
      if (existing.answerText == null && fields.answerText != null) existing.answerText = fields.answerText;
      if (fields.analysis) existing.analysis = fields.analysis;
      if (opts.stars != null) existing.stars = Math.max(0, Math.min(5, opts.stars));
      existing.status = opts.status || 'review';
      existing.wrongCount = (existing.wrongCount || 1) + 1;
      if (existing.origin === 'quiz' && opts.origin && opts.origin !== 'quiz') existing.origin = opts.origin;
      if (opts.sourceRef) existing.sourceRef = opts.sourceRef;
      existing.updatedAt = now;
      qbWrongSave(list);
      return existing;
    }
    var rec = {
      id: 'wq_' + qbHash(dedupe).padStart(14, 'a').slice(0, 14),
      dedupeKey: dedupe, questionId: fields.questionId == null ? null : fields.questionId,
      type: fields.type || 'single', stem: fields.stem || '', options: fields.options || [],
      answerIndex: typeof fields.answerIndex === 'number' ? fields.answerIndex : null,
      answerText: fields.answerText == null ? null : fields.answerText,
      myChoice: typeof fields.myChoice === 'number' ? fields.myChoice : null,
      myAnswerText: fields.myAnswerText || '', analysis: fields.analysis || '',
      domain: fields.domain || 'cs', category: fields.category || '其他', subcategory: fields.subcategory || '课堂测验',
      difficulty: fields.difficulty || '入门', tags: fields.tags || [],
      stars: Math.max(0, Math.min(5, opts.stars != null ? opts.stars : 0)),
      status: opts.status || 'review', wrongCount: 1,
      origin: opts.origin || fields.origin || 'quiz',
      sourceName: fields.sourceName || fields.source || '', sourceNo: fields.sourceNo == null ? null : fields.sourceNo,
      verified: !!fields.verified, sourceRef: opts.sourceRef || '',
      createdAt: now, updatedAt: now
    };
    list.unshift(rec); qbWrongSave(list);
    return rec;
  }
  function offMasteryCalc(n, c, streak) {
    if (!n) return 0;
    c = Math.min(n, Math.max(0, c || 0)); streak = Math.max(0, Math.min(n, streak || 0));
    var p = 0.55 * (c / n) * Math.min(1, n / 4) + 0.45 * (1 - Math.pow(0.55, streak));
    return Math.round(Math.min(0.99, Math.max(0, p)) * 1000) / 1000;
  }
  function offDueIso(days) {
    return new Date(Date.now() + Math.max(0, days || 0) * 86400000).toISOString();
  }
  function offIsDue(iso) {
    if (!iso) return true;
    var t = new Date(iso).getTime();
    return isNaN(t) ? true : t <= Date.now();
  }
  function offApplyAttemptToWrongRecord(w, correct, q, ansObj, nowIso) {
    w.attemptsCount = Number(w.attemptsCount || 0) + 1;
    w.correctAttempts = Number(w.correctAttempts || 0) + (correct ? 1 : 0);
    w.streak = correct ? Number(w.streak || 0) + 1 : 0;
    if (!correct) w.wrongCount = Number(w.wrongCount || 1) + 1;
    w.masteryProb = offMasteryCalc(w.attemptsCount, w.correctAttempts, w.streak);
    w.masteryState = w.masteryProb >= MASTERY_THRESHOLD ? 'mastered' : 'learning';
    w.status = w.masteryState === 'mastered' ? 'mastered' : 'review';
    w.intervalStage = correct ? Math.min(EBB_DAYS.length - 1, Number(w.intervalStage || 0) + 1) : 0;
    w.nextReviewAt = offDueIso(EBB_DAYS[w.intervalStage]);
    if (ansObj) {
      if (typeof ansObj.choice === 'number') w.myChoice = ansObj.choice;
      if (Array.isArray(ansObj.choices)) w.myChoices = ansObj.choices;
      if (ansObj.text != null) w.myAnswerText = String(ansObj.text);
    }
    if (q && q.lessonId) w.lessonId = q.lessonId;
    w.updatedAt = nowIso;
  }
  function qbOfflineSyncQuiz(quiz, per, answers) {
    quiz = quiz || {}; var qs = quiz.questions || [];
    var ansMap = {}; (answers || []).forEach(function (a) { ansMap[a.questionId] = a; });
    var list = qbWrongList(), dirty = false;
    var evs = off.get('reviewEvents', []);
    var nowIso = new Date().toISOString();
    qs.forEach(function (q, idx) {
      var ansObj = ansMap[q.id];
      if (!ansObj || !per[idx]) return;
      var p = per[idx];
      var dedupe = qbDedupe(q);
      var existing = null;
      for (var i = 0; i < list.length; i++) { if (list[i].dedupeKey === dedupe) { existing = list[i]; break; } }
      var originTag = q.sourceOrigin || (q.origin === 'paper' ? 'paper' : (q.origin === 'variant' ? 'variant' : 'quiz'));
      if (existing) {
        offApplyAttemptToWrongRecord(existing, !!p.correct, q, ansObj, nowIso);
        p.wrongId = p.correct ? null : existing.id;
        dirty = true;
      } else if (!p.correct) {
        var rec = {
          id: 'wq_' + Date.now().toString(36) + '_' + rand(5),
          dedupeKey: dedupe, questionId: q.bankQuestionId || null,
          type: q.type || 'single', typeLabel: QB_TYPE_LABELS[q.type] || '题目',
          stem: q.stem || '', options: (q.options || []).slice(),
          answerIndex: typeof q.answerIndex === 'number' ? q.answerIndex : null,
          answerText: q.answerText == null ? null : q.answerText,
          answerIndices: q.type === 'multi' ? qbAnswerIndices(q) : undefined,
          myChoice: null, analysis: q.analysis || '', domain: q.domain || 'cs',
          category: q.category || '其他', subcategory: q.subcategory || '课堂测验',
          difficulty: q.difficulty || '入门', tags: (q.tags || []).slice(),
          stars: 0, status: 'review', wrongCount: 1, origin: originTag,
          sourceName: q.sourceName || q.source || '', sourceNo: q.sourceNo == null ? null : q.sourceNo,
          verified: !!q.verified, sourceRef: quiz.quizId + ':' + q.id,
          lessonId: q.lessonId || (quiz.lessonId && quiz.lessonId !== 'assessment' && quiz.lessonId !== 'paper' ? quiz.lessonId : null),
          intervalStage: 0, attemptsCount: 0, correctAttempts: 0, streak: 0,
          createdAt: nowIso, updatedAt: nowIso
        };
        offApplyAttemptToWrongRecord(rec, false, q, ansObj, nowIso);
        rec.attemptsCount = 1; rec.correctAttempts = 0; rec.wrongCount = 1;
        rec.masteryProb = 0; rec.masteryState = 'new'; rec.status = 'review';
        list.unshift(rec); existing = rec;
        p.wrongId = rec.id;
        dirty = true;
      } else {
        p.wrongId = null;
      }
      if (existing) evs.push({ targetKind: 'wrong', targetId: existing.id, rating: p.correct ? 3 : 1, createdAt: nowIso });
    });
    off.set('reviewEvents', evs.slice(-2000));
    if (dirty) qbWrongSave(list);
  }
  function qbOfflineOverview() {
    return mockQuestionBank().then(function (bank) {
      var wrong = qbWrongList(), ws = qbWrongStats(wrong);
      var stats = {
        bankTotal: bank.length,
        objectiveTotal: bank.filter(function (q) { return q.verified && QB_OBJ_TYPES.indexOf(q.type) >= 0; }).length,
        referenceTotal: bank.filter(function (q) { return q.verified && QB_OBJ_TYPES.indexOf(q.type) < 0; }).length,
        pendingTotal: bank.filter(function (q) { return !q.verified; }).length,
        verifiedTotal: bank.filter(function (q) { return q.verified; }).length,
        wrongTotal: ws.total, wrongReview: ws.review, wrongMastered: ws.mastered
      };
      var hist = (off.get('quizHistory', []) || []).filter(function (h) { return h.lessonId === 'assessment' || h.kind === 'assessment'; });
      var answered = 0, correct = 0;
      hist.forEach(function (h) { answered += h.total || 0; correct += h.score || 0; });
      stats.attempts = hist.length; stats.answeredQuestions = answered; stats.correctQuestions = correct;
      stats.accuracy = answered ? Math.round(correct / answered * 1000) / 10 : null;
      var history = hist.slice(0, 12).map(function (h) {
        return {
          quizId: h.quizId, score: h.score, total: h.total,
          accuracy: h.total ? Math.round(h.score / h.total * 1000) / 10 : null,
          kind: h.kind || 'assessment', provider: h.provider || 'question-bank', createdAt: h.createdAt
        };
      });
      return { stats: stats, wrong: ws, facets: qbFacets(bank), history: history, provider: 'mock', generatedAt: new Date().toISOString() };
    });
  }
  function qbPick(arr, count, seed) {
    var copy = arr.slice(), rng = Math.random;
    if (typeof seed === 'number') {
      var s = seed >>> 0;
      rng = function () { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; };
    }
    for (var i = copy.length - 1; i > 0; i--) {
      var j = Math.floor(rng() * (i + 1)); var t = copy[i]; copy[i] = copy[j]; copy[j] = t;
    }
    return copy.slice(0, count);
  }
  function qbOfflinePractice(req) {
    req = req || {};
    var mode = String(req.mode || 'bank').toLowerCase();
    return mockQuestionBank().then(function (bank) {
      var count, raw = req.count;
      if (raw === undefined || raw === null || raw === '') count = 5;
      else count = Number(raw);
      if (mode !== 'bank' && mode !== 'wrong' && mode !== 'due') return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_MODE', 'mode 只能是 bank / wrong / due'));
      if (!Number.isInteger(count) || count < 1 || count > 20) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_COUNT', 'count 必须是 1~20 的整数'));
      var selected = [];
      if (mode === 'wrong' || mode === 'due') {
        var wantIds = (req.wrongIds || []).map(String);
        var ws = qbWrongList().filter(function (w) {
          if (wantIds.length) return wantIds.indexOf(w.id) >= 0;
          if (mode === 'due') return w.status !== 'mastered' && offIsDue(w.nextReviewAt);
          return w.status === 'review';
        }).filter(function (w) { return w.type === 'fill' ? !!w.answerText : (typeof w.answerIndex === 'number' && (w.options || []).length > 0); });
        ws.sort(function (a, b) { return (b.stars || 0) - (a.stars || 0) || String(b.updatedAt).localeCompare(String(a.updatedAt)); });
        if (wantIds.length) {
          ws.sort(function (a, b) { return wantIds.indexOf(a.id) - wantIds.indexOf(b.id); });
          selected = ws.slice(0, count);
        } else {
          selected = ws.length > count ? qbPick(ws, count, req.seed) : ws;
        }
        if (!selected.length) return Promise.reject(httpErr(422, 'NO_WRONG_QUESTIONS', '错题本里还没有可重做的客观题，请先在测评中答题或手动录入错题'));
        selected = selected.map(function (w) {
          return {
            stem: w.stem, options: w.options, answerIndex: w.answerIndex, answerText: w.answerText,
            analysis: w.analysis || '',
            type: w.type || 'single', domain: w.domain || 'cs', category: w.category || '软件测试',
            subcategory: w.subcategory || '测试基础', difficulty: w.difficulty || '入门', tags: w.tags || [],
            sourceName: w.sourceName || '错题本', sourceNo: w.sourceNo, verified: !!w.verified,
            bankQuestionId: w.questionId || null, wrongId: w.id, origin: 'wrong', lessonId: w.lessonId || null
          };
        });
      } else {
        if (req.questionIds && req.questionIds.length) {
          var byId = {}; bank.forEach(function (q) { byId[q.id] = q; });
          for (var i = 0; i < req.questionIds.length; i++) {
            var q0 = byId[req.questionIds[i]];
            if (!q0 || !q0.verified || QB_OBJ_TYPES.indexOf(q0.type) < 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_QUESTION', '题目不在已校验客观题库中: ' + req.questionIds[i]));
            selected.push(q0); if (selected.length >= count) break;
          }
        } else {
          var pool = bank.filter(function (q) {
            if (!q.verified || QB_OBJ_TYPES.indexOf(q.type) < 0 || typeof q.answerIndex !== 'number' || !(q.options || []).length) return false;
            if (req.domain && q.domain !== req.domain) return false;
            if (req.category && q.category !== req.category) return false;
            if (req.subcategory && q.subcategory !== req.subcategory) return false;
            if (req.difficulty && q.difficulty !== req.difficulty) return false;
            if ((req.qtype || req.type) && q.type !== (req.qtype || req.type)) return false;
            return true;
          });
          if (!pool.length) return Promise.reject(httpErr(422, 'NO_QUESTIONS', '当前筛选条件下暂无可用题目，请放宽条件重试'));
          selected = pool.length > count ? qbPick(pool, count, req.seed) : pool;
        }
        selected = selected.map(function (q) {
          return {
            stem: q.stem, options: q.options, answerIndex: q.answerIndex, analysis: q.analysis || '',
            type: q.type, domain: q.domain || 'cs', category: q.category || '软件测试',
            subcategory: q.subcategory || '测试基础', difficulty: q.difficulty || '入门', tags: q.tags || [],
            sourceName: q.source || '', sourceNo: q.sourceNo, verified: true,
            bankQuestionId: q.id, origin: 'bank'
          };
        });
      }
      var questions = selected.map(function (q, idx) { return Object.assign({}, q, { id: 'q_' + String(idx + 1).padStart(2, '0') }); });
      var quizId = 'qz_off_' + rand(6), created = new Date().toISOString();
      var store = off.get('quizStore', {});
      store[quizId] = { quizId: quizId, lessonId: 'assessment', kind: 'assessment', mode: mode, provider: 'question-bank', createdAt: created, questions: questions };
      off.set('quizStore', store);
      var sanitized = questions.map(function (q) {
        return {
          id: q.id, stem: q.stem, options: q.options, type: q.type, typeLabel: QB_TYPE_LABELS[q.type] || '题目',
          domain: q.domain, category: q.category, subcategory: q.subcategory, difficulty: q.difficulty,
          tags: q.tags, source: q.sourceName, sourceNo: q.sourceNo, verified: !!q.verified, wrongId: q.wrongId || null
        };
      });
      return { quizId: quizId, lessonId: 'assessment', kind: 'assessment', mode: mode, provider: 'question-bank', createdAt: created, total: sanitized.length, questions: sanitized };
    });
  }
  function qbOfflineWrongResources(wrongId, limit) {
    limit = limit || 3;
    var list = qbWrongList(), w = null;
    for (var i = 0; i < list.length; i++) if (list[i].id === wrongId) { w = list[i]; break; }
    if (!w) return Promise.reject(httpErr(404, 'WRONG_NOT_FOUND', '错题 ' + wrongId + ' 不存在'));
    var kws = []; [w.subcategory, w.category].concat(w.tags || []).forEach(function (k) { k = String(k || '').trim(); if (k && kws.indexOf(k) < 0) kws.push(k); });
    return resLocalList({ scope: 'public', keywords: kws.join(','), limit: limit }).then(function (r) {
      var items = r.items.map(function (it) {
        var hay = (it.title || '') + ' ' + (it.note || '') + ' ' + (it.tags || []).join(' ');
        var hit = null; kws.forEach(function (k) { if (!hit && hay.indexOf(k) >= 0) hit = k; });
        return { id: it.id, title: it.title, kind: it.kind, url: it.url || '', source: it.source || '', summary: it.summary || it.note || '', domain: it.domain || 'cs', category: it.category || '', subcategory: it.subcategory || '', difficulty: it.difficulty || '入门', tags: it.tags || [], reason: hit ? '命中知识点/标签「' + hit + '」，可用于巩固本题相关知识。' : '可作为本题知识点的延伸阅读。' };
      });
      return { wrongId: wrongId, keywords: kws, matchedBy: 'pool-keyword', poolSize: r.poolSize, items: items };
    });
  }
  function qbOfflineQuestionResources(questionId, limit) {
    limit = limit || 3;
    return mockQuestionBank().then(function (bank) {
      var q = bank.filter(function (x) { return x.id === questionId; })[0];
      if (!q) return Promise.reject(httpErr(404, 'QUESTION_NOT_FOUND', '题库题目 ' + questionId + ' 不存在'));
      var kws = []; [q.subcategory, q.category].concat(q.tags || []).forEach(function (k) { k = String(k || '').trim(); if (k && kws.indexOf(k) < 0) kws.push(k); });
      return resLocalList({ scope: 'public', keywords: kws.join(','), limit: limit }).then(function (r) {
        var items = r.items.map(function (it) {
          var hay = (it.title || '') + ' ' + (it.note || '') + ' ' + (it.tags || []).join(' ');
          var hit = null; kws.forEach(function (k) { if (!hit && hay.indexOf(k) >= 0) hit = k; });
          return { id: it.id, title: it.title, kind: it.kind, url: it.url || '', source: it.source || '', summary: it.summary || it.note || '', domain: it.domain || 'cs', category: it.category || '', subcategory: it.subcategory || '', difficulty: it.difficulty || '入门', tags: it.tags || [], reason: hit ? '命中知识点/标签「' + hit + '」，可用于巩固本题相关知识。' : '可作为本题知识点的延伸阅读。' };
        });
        return { questionId: questionId, keywords: kws, matchedBy: 'pool-keyword', poolSize: r.poolSize, items: items };
      });
    });
  }
  function qbOfflineListWrong(params) {
    params = params || {};
    var status = params.status == null ? 'all' : String(params.status);
    if (['all', 'review', 'mastered'].indexOf(status) < 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_STATUS', 'status 只能是 all / review / mastered'));
    var list = qbWrongList();
    var stars = params.stars;
    if (stars !== undefined && stars !== null && stars !== '' && (Number(stars) < 0 || Number(stars) > 5 || Number(stars) % 1 !== 0)) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_STARS', 'stars 必须是 0~5 的整数'));
    var filtered = list.filter(function (w) {
      if (status !== 'all' && w.status !== status) return false;
      if (params.masteryState && params.masteryState !== 'all' && (w.masteryState || 'new') !== params.masteryState) return false;
      if (params.origin && w.origin !== params.origin) return false;
      if (params.dueOnly && (w.status === 'mastered' || !offIsDue(w.nextReviewAt))) return false;
      if (stars !== undefined && stars !== null && stars !== '' && w.stars !== Number(stars)) return false;
      if (params.category && w.category !== params.category) return false;
      if (params.subcategory && w.subcategory !== params.subcategory) return false;
      if (params.q) { var needle = String(params.q).toLowerCase(), hay = (w.stem + ' ' + (w.tags || []).join(' ')).toLowerCase(); if (hay.indexOf(needle) < 0) return false; }
      return true;
    }).sort(function (a, b) { return (b.stars || 0) - (a.stars || 0) || String(b.updatedAt).localeCompare(String(a.updatedAt)); });
    var limit = Math.max(1, Math.min(200, Number(params.limit) || 100));
    return Promise.resolve({ items: filtered.slice(0, limit).map(qbWrongPublic), total: filtered.length, stats: qbWrongStats(list) });
  }
  function qbOfflineCreateWrong(body) {
    body = body || {};
    if (body.questionId) {
      return mockQuestionBank().then(function (bank) {
        var q = bank.filter(function (x) { return x.id === body.questionId; })[0];
        if (!q) return Promise.reject(httpErr(404, 'QUESTION_NOT_FOUND', '题库题目 ' + body.questionId + ' 不存在'));
        if (body.stars != null && (Number(body.stars) < 0 || Number(body.stars) > 5 || Number(body.stars) % 1 !== 0)) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_STARS', 'stars 必须是 0~5 的整数'));
        var rec = qbUpsertWrongRecord({
          questionId: q.id, type: q.type, stem: q.stem, options: q.options || [], answerIndex: q.answerIndex,
          answerText: q.answerText == null ? null : q.answerText, myChoice: body.myChoice, myAnswerText: body.myAnswerText,
          analysis: q.analysis || '', domain: q.domain || 'cs', category: q.category || '软件测试', subcategory: q.subcategory || '测试基础',
          difficulty: q.difficulty || '入门', tags: q.tags || [], sourceName: q.source || '', sourceNo: q.sourceNo, verified: !!q.verified
        }, { origin: 'manual', stars: body.stars == null ? 0 : Number(body.stars), dedupeKey: 'bank:' + q.id });
        return qbWrongPublic(rec);
      });
    }
    var stem = String(body.stem || '').trim();
    if (!stem) return Promise.reject(httpErr(422, 'WRONG_EMPTY_STEM', '题干不能为空'));
    if (stem.length > 4000) return Promise.reject(httpErr(422, 'WRONG_STEM_TOO_LONG', '题干不能超过 4000 字'));
    var qtype = String(body.type || 'single').trim();
    if (['single', 'judge', 'multi', 'fill', 'short', 'comprehensive'].indexOf(qtype) < 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_TYPE', '题型不合法'));
    var options = Array.isArray(body.options) ? body.options.map(function (x) { return String(x).trim(); }).filter(Boolean) : [];
    var answerIndex = typeof body.answerIndex === 'number' ? body.answerIndex : null;
    var answerIndices = Array.isArray(body.answerIndices) ? body.answerIndices.map(Number) : undefined;
    var answerText = String(body.answerText || '').trim() || null;
    if (qtype === 'judge') {
      options = ['正确', '错误'];
      if (answerIndex !== 0 && answerIndex !== 1 && !answerText) return Promise.reject(httpErr(422, 'WRONG_BAD_ANSWER', '判断题需选择 正确/错误 作为答案'));
      if (answerIndex !== 0 && answerIndex !== 1 && (answerText === '正确' || answerText === '错误')) answerIndex = answerText === '正确' ? 0 : 1;
    } else if (qtype === 'single') {
      if (options.length < 2 || options.length > 6) return Promise.reject(httpErr(422, 'WRONG_BAD_OPTIONS', '单选题需提供 2~6 个选项'));
      if (answerIndex === null || answerIndex < 0 || answerIndex >= options.length) return Promise.reject(httpErr(422, 'WRONG_BAD_ANSWER', '单选题需选择正确的选项作为答案'));
    } else if (qtype === 'multi') {
      if (options.length < 2) return Promise.reject(httpErr(422, 'WRONG_BAD_OPTIONS', '多选题需提供至少 2 个选项'));
      if (!answerIndices || !answerIndices.length) return Promise.reject(httpErr(422, 'WRONG_BAD_ANSWER', '多选题需提供 answerIndices'));
      answerIndex = answerIndices[0];
    } else if (!answerText) return Promise.reject(httpErr(422, 'WRONG_BAD_ANSWER', '简答/填空题需填写参考答案'));
    var category = String(body.category || '软件测试').trim();
    if (!QB_CATEGORIES[category]) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_CLASSIFICATION', '二级分类不合法'));
    var subcategory = String(body.subcategory || QB_CATEGORIES[category][0]).trim();
    if (QB_CATEGORIES[category].indexOf(subcategory) < 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_CLASSIFICATION', '三级知识点不合法'));
    var difficulty = String(body.difficulty || '入门').trim();
    if (['入门', '进阶', '高级'].indexOf(difficulty) < 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_CLASSIFICATION', '难度必须是 入门/进阶/高级'));
    var stars = body.stars == null ? 0 : Number(body.stars);
    if (stars < 0 || stars > 5 || stars % 1 !== 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_STARS', 'stars 必须是 0~5 的整数'));
    var tags = [category, subcategory];
    var rawTags = Array.isArray(body.tags) ? body.tags : String(body.tags || '').split(/[,，、\s]+/);
    rawTags.forEach(function (t) { t = String(t || '').trim(); if (t && tags.indexOf(t) < 0) tags.push(t); });
    var rec = qbUpsertWrongRecord({
      questionId: null, type: qtype, stem: stem, options: options, answerIndex: answerIndex,
      answerText: answerText, myChoice: typeof body.myChoice === 'number' ? body.myChoice : null, myAnswerText: body.myAnswerText || '',
      analysis: String(body.analysis || '').trim(), domain: 'cs', category: category, subcategory: subcategory,
      difficulty: difficulty, tags: tags.slice(0, 6), sourceName: '手动录入', sourceNo: null, verified: false
    }, { origin: 'manual', stars: stars, dedupeKey: 'manual:' + Date.now() + ':' + rand(4) });
    var lst = qbWrongList();
    for (var li = 0; li < lst.length; li++) {
      if (lst[li].id === rec.id) {
        if (answerIndices) lst[li].answerIndices = answerIndices;
        if (body.myChoices) lst[li].myChoices = body.myChoices;
        if (body.lessonId) lst[li].lessonId = body.lessonId;
        if (body.sourceSentenceId) lst[li].sourceSentenceId = body.sourceSentenceId;
        if (typeof body.sourceStartMs === 'number') lst[li].sourceStartMs = body.sourceStartMs;
        if (body.lessonId) { lst[li].origin = body.origin || 'quiz'; lst[li].sourceName = body.sourceName || lst[li].sourceName; }
        rec = lst[li]; qbWrongSave(lst); break;
      }
    }
    return Promise.resolve(qbWrongPublic(rec));
  }
  function qbOfflineUpdateWrong(id, patch) {
    patch = patch || {};
    var list = qbWrongList(), w = null;
    for (var i = 0; i < list.length; i++) if (list[i].id === id) { w = list[i]; break; }
    if (!w) return Promise.reject(httpErr(404, 'WRONG_NOT_FOUND', '错题 ' + id + ' 不存在'));
    if (patch.stars !== undefined && patch.stars !== null) {
      if (typeof patch.stars !== 'number' || patch.stars < 0 || patch.stars > 5 || patch.stars % 1 !== 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_STARS', 'stars 必须是 0~5 的整数'));
      w.stars = patch.stars;
    }
    if (patch.status !== undefined && patch.status !== null) {
      if (['review', 'mastered'].indexOf(patch.status) < 0) return Promise.reject(httpErr(422, 'ASSESSMENT_BAD_STATUS', 'status 只能是 review / mastered'));
      w.status = patch.status;
      if (patch.status === 'mastered') {
        w.masteryState = 'mastered';
        w.masteryProb = Math.max(Number(w.masteryProb || 0), MASTERY_THRESHOLD);
      } else {
        w.masteryState = Number(w.attemptsCount || 0) > 0 ? 'learning' : 'new';
        w.masteryProb = Math.min(Number(w.masteryProb || 0), MASTERY_THRESHOLD - 0.05);
        w.nextReviewAt = new Date().toISOString();
      }
    }
    if (patch.stars === undefined && patch.status === undefined) return Promise.reject(httpErr(422, 'INVALID_REQUEST', '至少提供 stars 或 status'));
    w.updatedAt = new Date().toISOString(); qbWrongSave(list);
    return Promise.resolve(qbWrongPublic(w));
  }
  function qbOfflineGetWrong(id) {
    var list = qbWrongList(), w = null;
    for (var i = 0; i < list.length; i++) if (list[i].id === id) { w = list[i]; break; }
    if (!w) return Promise.reject(httpErr(404, 'WRONG_NOT_FOUND', '错题 ' + id + ' 不存在'));
    return qbOfflineWrongResources(id, 3).then(function (r) {
      var out = qbWrongPublic(w); out.relatedResources = r.items; return out;
    });
  }
  function qbScore(queryNorm, q) {
    var stem = qbNormText(q.stem);
    var opts = q.options || [];
    var full = qbNormText((q.stem || '') + ' ' + opts.join(' '));
    if (!stem || !queryNorm) return 0;
    if (queryNorm === stem || queryNorm === full) return 1;
    var cont = 0;
    if (queryNorm.length >= 8) {
      if (stem.indexOf(queryNorm) >= 0) cont = Math.max(cont, 0.86 + 0.12 * queryNorm.length / stem.length);
      if (full && full.indexOf(queryNorm) >= 0) cont = Math.max(cont, 0.86 + 0.12 * queryNorm.length / full.length);
      if (queryNorm.indexOf(stem) >= 0) cont = Math.max(cont, 0.88 + 0.10 * stem.length / queryNorm.length);
      if (full && queryNorm.indexOf(full) >= 0) cont = Math.max(cont, 0.88 + 0.10 * full.length / queryNorm.length);
    }
    var sStem = qbDice(queryNorm, stem);
    var sFull = full ? qbDice(queryNorm, full) : 0;
    return Math.max(cont, 0.85 * sStem, 0.85 * sFull);
  }
  function qbGuessKeywords(text) {
    var low = String(text || '').toLowerCase(), out = [];
    QB_RESOURCE_KEYWORDS.slice().sort(function (a, b) { return b.length - a.length; }).forEach(function (k) {
      if (low.indexOf(k.toLowerCase()) >= 0 && !out.some(function (o) { return o.indexOf(k) >= 0; })) out.push(k);
    });
    return out.slice(0, 6);
  }
  function qbOfflineRelatedByKeywords(kws, limit) {
    if (!kws || !kws.length) return Promise.resolve({ items: [], keywords: [] });
    return resLocalList({ scope: 'public', keywords: kws.join(','), limit: limit || 3 }).then(function (r) {
      var items = r.items.map(function (it) {
        var hay = (it.title || '') + ' ' + (it.note || '') + ' ' + (it.tags || []).join(' ');
        var hit = null; kws.forEach(function (k) { if (!hit && hay.indexOf(k) >= 0) hit = k; });
        return { id: it.id, title: it.title, kind: it.kind, url: it.url || '', source: it.source || '', summary: it.summary || it.note || '', domain: it.domain || 'cs', category: it.category || '', subcategory: it.subcategory || '', difficulty: it.difficulty || '入门', tags: it.tags || [], reason: hit ? '命中知识点/标签「' + hit + '」，可用于巩固本题相关知识。' : '可作为本题知识点的延伸阅读。' };
      });
      return { items: items, keywords: kws };
    });
  }
  function qbOfflineSearchMatched(query, q, score) {
    var view = qbQuestionView(q), verified = !!q.verified, isObj = QB_OBJ_TYPES.indexOf(q.type) >= 0;
    var status = verified ? (isObj ? 'verified' : 'reference') : 'unverified';
    var std = null, ref = null, msg = '', label = '', expl = '', provider = 'offline-rule';
    var kps = [];
    if (status === 'verified') {
      std = view.answerLabel;
      msg = '已命中已校验题库标准答案（匹配度 ' + Math.round(score * 100) + '%），答案以题库为准（离线本地题库检索）。';
      label = '离线规则讲解（基于标准答案，不改变原答案）';
      expl = '离线演示口径：本题考查「' + q.category + ' · ' + q.subcategory + '」，题库标准答案为：' + std + '。' + (q.analysis ? '原解析：' + q.analysis : '') + '（连接后端 DashScope 后会由 AI 进一步讲解，不改变标准答案。）';
      kps = ['知识点：' + q.category + ' · ' + q.subcategory, '标准答案：' + std];
      if (q.analysis) kps.push(String(q.analysis).slice(0, 70));
    } else if (status === 'reference') {
      ref = view.answerText || view.answerLabel;
      msg = '已命中已校验题库的参考答案/解析（匹配度 ' + Math.round(score * 100) + '%），本题为开放题，请对照要点作答（离线本地题库检索）。';
      label = '离线规则讲解（基于参考答案，不改变原答案）';
      expl = '离线演示口径：本题为「' + q.category + ' · ' + q.subcategory + '」开放题，参考答案要点：' + (ref || '').slice(0, 180) + '。请对照要点作答。';
      kps = ['知识点：' + q.category + ' · ' + q.subcategory, '参考答案见题库原文要点'];
    } else {
      msg = '已命中待校验题库（匹配度 ' + Math.round(score * 100) + '%），但原文档未提供标准答案；以下仅为离线参考提示，不承诺正确率，请核对教材或咨询老师。';
      label = '离线参考提示（原题未附标准答案，仅供参考）';
      expl = '原题未附标准答案，离线模式不猜测答案。该题知识点属于「' + q.category + ' · ' + q.subcategory + '」，建议结合教材/课堂笔记核对，或查看相关资源。';
      kps = ['知识点：' + q.category + ' · ' + q.subcategory, '原题未附标准答案，请核对教材'];
    }
    var kws = [q.subcategory, q.category].concat(q.tags || []).filter(function (k, i, a) { return k && a.indexOf(k) === i; });
    return qbOfflineRelatedByKeywords(kws, 3).then(function (rel) {
      return {
        query: query, status: status, matched: true, confidence: Math.round(score * 1000) / 1000,
        message: msg, question: view, standardAnswer: std, referenceAnswer: ref,
        answerLabel: std || ref, analysis: q.analysis || '', explanation: expl,
        explanationLabel: label, explanationProvider: provider, keyPoints: kps,
        candidates: [], relatedResources: rel.items, relatedKeywords: rel.keywords, provider: 'question-bank'
      };
    });
  }
  function qbOfflineSearch(body) {
    body = body || {};
    return mockQuestionBank().then(function (bank) {
      var query = String(body.query || '').trim();
      if (body.questionId) {
        var q0 = bank.filter(function (x) { return x.id === body.questionId; })[0];
        if (!q0) return Promise.reject(httpErr(404, 'QUESTION_NOT_FOUND', '题库题目 ' + body.questionId + ' 不存在'));
        return qbOfflineSearchMatched(query || q0.stem, q0, 1.0);
      }
      if (!query) return Promise.reject(httpErr(422, 'ASSESSMENT_EMPTY_QUERY', '请输入要搜索的题目内容'));
      if (query.length > 3000) return Promise.reject(httpErr(422, 'ASSESSMENT_QUERY_TOO_LONG', '题目内容过长（最多 3000 字）'));
      var qn = qbNormText(query);
      var scored = [];
      if (qn) bank.forEach(function (q) { var sc = qbScore(qn, q); if (sc > 0.35) scored.push({ q: q, score: sc }); });
      scored.sort(function (a, b) { return (b.score - a.score) || String(a.q.id).localeCompare(String(b.q.id)); });
      var top = scored[0], second = scored[1] ? scored[1].score : 0;
      // 低置信（<0.55）或完全无候选：题库外问题，直接 not_found 拒答，不展示容易误导的低分候选
      if (!top || top.score < 0.55) {
        var kws0 = qbGuessKeywords(query);
        return qbOfflineRelatedByKeywords(kws0, 3).then(function (rel) {
          return { query: query, status: 'not_found', matched: false, confidence: top ? Math.round(top.score * 1000) / 1000 : 0, message: '题库暂未收录这道题，无法确认标准答案。为避免误导，不猜测答案；可查看相关知识点资源或换用题干原文搜索。', question: null, standardAnswer: null, referenceAnswer: null, answerLabel: null, analysis: '', explanation: '', explanationLabel: '', explanationProvider: '', keyPoints: [], candidates: [], relatedResources: rel.items, relatedKeywords: rel.keywords, provider: 'question-bank' };
        });
      }
      var ambiguous = false;
      if (top.score >= 0.82) { if (top.score < 0.99 && second >= top.score - 0.025) ambiguous = true; }
      else ambiguous = true;
      if (!ambiguous) return qbOfflineSearchMatched(query, top.q, top.score);
      var use = scored.filter(function (x) { return x.score >= 0.55; }).slice(0, 3);
      var cands = use.map(function (x) {
        return { id: x.q.id, stem: x.q.stem.length > 120 ? x.q.stem.slice(0, 120) + '…' : x.q.stem, type: x.q.type, typeLabel: QB_TYPE_LABELS[x.q.type] || '题目', category: x.q.category, subcategory: x.q.subcategory, source: x.q.source || '', sourceNo: x.q.sourceNo == null ? null : x.q.sourceNo, verified: !!x.q.verified, confidence: Math.round(x.score * 1000) / 1000 };
      });
      var kws = qbGuessKeywords(query);
      return qbOfflineRelatedByKeywords(kws, 3).then(function (rel) {
        return {
          query: query, status: 'ambiguous', matched: false, confidence: Math.round(top.score * 1000) / 1000,
          message: '找到 ' + cands.length + ' 道相似题（最高匹配度 ' + Math.round(top.score * 100) + '%）。为避免答错，请确认是哪一道题后再查看标准答案。',
          question: null, standardAnswer: null, referenceAnswer: null, answerLabel: null, analysis: '', explanation: '', explanationLabel: '', explanationProvider: '', keyPoints: [], candidates: cands, relatedResources: rel.items, relatedKeywords: rel.keywords, provider: 'question-bank'
        };
      });
    });
  }
  function qbOcrUnavailable(provider, msg) {
    return { available: false, provider: provider || 'offline', text: '', confidence: 0, message: msg || '离线演示模式不识别图片文字，不会伪造 OCR 结果；请手动输入题干后使用 AI 搜题。' };
  }
  function getAssessmentOverview() {
    if (isOffline()) return qbOfflineOverview();
    return request('/api/v1/assessment/overview', { method: 'GET' }, 15000).catch(function (e) { if (e.offline) return qbOfflineOverview(); throw e; });
  }
  function createAssessmentPractice(req) {
    if (isOffline()) return qbOfflinePractice(req);
    return request('/api/v1/assessment/practice', jsonOpts('POST', req || {}), 15000).catch(function (e) { if (e.offline) return qbOfflinePractice(req); throw e; });
  }
  function listWrongQuestions(params) {
    params = params || {};
    if (isOffline()) return qbOfflineListWrong(params);
    var q = [];
    function push(k, v) { if (v !== undefined && v !== null && v !== '') q.push(k + '=' + enc(v)); }
    push('status', params.status); push('stars', params.stars); push('q', params.q); push('category', params.category); push('subcategory', params.subcategory); push('limit', params.limit);
    push('masteryState', params.masteryState); push('origin', params.origin);
    if (params.dueOnly) q.push('dueOnly=true');
    return request('/api/v1/assessment/wrong-questions' + (q.length ? '?' + q.join('&') : ''), { method: 'GET' }, 15000).catch(function (e) { if (e.offline) return qbOfflineListWrong(params); throw e; });
  }
  function createWrongQuestion(body) {
    if (isOffline()) return qbOfflineCreateWrong(body);
    return request('/api/v1/assessment/wrong-questions', jsonOpts('POST', body || {}), 15000).catch(function (e) { if (e.offline) return qbOfflineCreateWrong(body); throw e; });
  }
  function getWrongQuestion(id) {
    if (isOffline()) return qbOfflineGetWrong(id);
    return request('/api/v1/assessment/wrong-questions/' + enc(id), { method: 'GET' }, 15000).catch(function (e) { if (e.offline) return qbOfflineGetWrong(id); throw e; });
  }
  function updateWrongQuestion(id, patch) {
    if (isOffline()) return qbOfflineUpdateWrong(id, patch);
    return request('/api/v1/assessment/wrong-questions/' + enc(id), jsonOpts('PATCH', patch || {}), 15000).catch(function (e) { if (e.offline) return qbOfflineUpdateWrong(id, patch); throw e; });
  }
  function deleteWrongQuestion(id) {
    if (isOffline()) {
      var list = qbWrongList(), before = list.length;
      var next = list.filter(function (w) { return w.id !== id; });
      if (next.length === before) return Promise.reject(httpErr(404, 'WRONG_NOT_FOUND', '错题 ' + id + ' 不存在'));
      qbWrongSave(next); return Promise.resolve();
    }
    return request('/api/v1/assessment/wrong-questions/' + enc(id), { method: 'DELETE' }, 15000).catch(function (e) {
      if (e.offline) return deleteWrongQuestion(id);
      throw e;
    });
  }
  function getWrongResources(id, limit) {
    if (isOffline()) return qbOfflineWrongResources(id, limit);
    return request('/api/v1/assessment/wrong-questions/' + enc(id) + '/resources?limit=' + (limit || 3), { method: 'GET' }, 15000).catch(function (e) { if (e.offline) return qbOfflineWrongResources(id, limit); throw e; });
  }
  function getQuestionResources(questionId, limit) {
    if (isOffline()) return qbOfflineQuestionResources(questionId, limit);
    return request('/api/v1/assessment/questions/' + enc(questionId) + '/resources?limit=' + (limit || 3), { method: 'GET' }, 15000).catch(function (e) { if (e.offline) return qbOfflineQuestionResources(questionId, limit); throw e; });
  }
  function assessmentSearch(body) {
    if (isOffline()) return qbOfflineSearch(body);
    return request('/api/v1/assessment/search', jsonOpts('POST', body || {}), 45000).catch(function (e) { if (e.offline) return qbOfflineSearch(body); throw e; });
  }
  function assessmentOcr(file) {
    if (isOffline()) return Promise.resolve(qbOcrUnavailable('offline'));
    var fd = new FormData(); fd.append('file', file);
    return resFormRequest('/api/v1/assessment/ocr', fd, 60000).catch(function (e) {
      if (e.offline) return qbOcrUnavailable('offline');
      throw e;
    });
  }

  /* ================= v0.7.0-draft：账号 / 个性化推荐 / 班级组织 =================
   * 诚实口径：账号、推荐、班级均依赖后端 SQLite 与 Bearer 会话；离线演示模式
   * 直接抛出 e.offline=true（不伪造登录态、不伪造班级/推荐结果）。 */
  function authRegister(payload) {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法注册账号：请连接后端服务后重试。'));
    return request('/api/v1/auth/register', jsonOpts('POST', payload || {}), 20000).then(function (d) {
      setToken(d.token); authState.user = d.user; authState.profile = d.profile; emitAuth();
      return d;
    });
  }
  function authLogin(payload) {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法登录账号：请连接后端服务后重试。'));
    return request('/api/v1/auth/login', jsonOpts('POST', payload || {}), 20000).then(function (d) {
      setToken(d.token); authState.user = d.user; authState.profile = d.profile; emitAuth();
      return d;
    });
  }
  function authLogout() {
    if (!getToken()) { clearAuthLocal(); return Promise.resolve(); }
    if (isOffline()) { clearAuthLocal(); return Promise.resolve(); }
    return request('/api/v1/auth/logout', { method: 'POST' }, 8000).catch(function () { /* 网络失败也清除本机会话 */ }).then(function () {
      clearAuthLocal();
    });
  }
  function authMe() {
    if (!getToken()) return Promise.resolve(null);
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法校验账号：请连接后端服务后重试。'));
    return request('/api/v1/auth/me', { method: 'GET' }, 8000).then(function (d) {
      authState.user = d.user; authState.profile = d.profile; emitAuth();
      return d;
    }).catch(function (e) {
      if (e.status === 401) { clearAuthLocal(); return null; }
      throw e;
    });
  }
  function updateAuthProfile(patch) {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法更新账号档案：请连接后端服务后重试。'));
    return request('/api/v1/auth/profile', jsonOpts('PUT', patch || {}), 15000).then(function (d) {
      authState.user = d.user; authState.profile = d.profile; emitAuth();
      return d;
    });
  }
  function changePassword(oldPassword, newPassword) {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法修改密码：请连接后端服务后重试。'));
    return request('/api/v1/auth/password', jsonOpts('POST', { oldPassword: oldPassword, newPassword: newPassword }), 15000).then(function (d) {
      if (d.token) setToken(d.token);
      authState.user = d.user; authState.profile = d.profile; emitAuth();
      return d;
    });
  }
  function getAuthOptions() {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法加载账号选项：请连接后端服务后重试。'));
    return request('/api/v1/auth/options', { method: 'GET' }, 8000);
  }
  function getRecommendations(opts) {
    opts = opts || {};
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式不支持个性化推荐：请连接后端并登录账号后查看。'));
    var q = [];
    if (opts.scene) q.push('scene=' + enc(opts.scene));
    if (opts.limit) q.push('limit=' + enc(opts.limit));
    return request('/api/v1/recommendations/resources' + (q.length ? '?' + q.join('&') : ''), { method: 'GET' }, 30000);
  }
  function getRecommendationExplain(resourceId) {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式不支持个性化推荐：请连接后端并登录账号后查看。'));
    return request('/api/v1/recommendations/explain?resourceId=' + enc(resourceId || ''), { method: 'GET' }, 15000);
  }
  function classReq(path, opts, timeoutMs) {
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法使用班级组织：班级数据存于服务端，请连接后端并登录后重试。'));
    return request('/api/v1/classes' + (path || ''), opts || { method: 'GET' }, timeoutMs || 15000);
  }
  function listClasses() { return classReq('', { method: 'GET' }); }
  function createClass(payload) { return classReq('', jsonOpts('POST', payload || {})); }
  function joinClass(inviteCode) { return classReq('/join', jsonOpts('POST', { inviteCode: inviteCode })); }
  function getClass(classId) { return classReq('/' + enc(classId), { method: 'GET' }); }
  function updateClass(classId, patch) { return classReq('/' + enc(classId), jsonOpts('PATCH', patch || {})); }
  function deleteClass(classId) { return classReq('/' + enc(classId), { method: 'DELETE' }); }
  function leaveClass(classId) { return classReq('/' + enc(classId) + '/leave', { method: 'POST' }); }
  function getClassMembers(classId) { return classReq('/' + enc(classId) + '/members', { method: 'GET' }); }
  function removeClassMember(classId, userId) { return classReq('/' + enc(classId) + '/members/' + enc(userId), { method: 'DELETE' }); }
  function listClassResources(classId) { return classReq('/' + enc(classId) + '/resources', { method: 'GET' }); }
  function addClassResource(classId, payload) { return classReq('/' + enc(classId) + '/resources', jsonOpts('POST', payload || {})); }
  function deleteClassResource(classId, resId) { return classReq('/' + enc(classId) + '/resources/' + enc(resId), { method: 'DELETE' }); }
  function listClassAnnouncements(classId) { return classReq('/' + enc(classId) + '/announcements', { method: 'GET' }); }
  function createClassAnnouncement(classId, content) { return classReq('/' + enc(classId) + '/announcements', jsonOpts('POST', { content: content })); }
  function deleteClassAnnouncement(classId, annId) { return classReq('/' + enc(classId) + '/announcements/' + enc(annId), { method: 'DELETE' }); }
  function listClassTasks(classId) { return classReq('/' + enc(classId) + '/tasks', { method: 'GET' }); }
  function createClassTask(classId, payload) { return classReq('/' + enc(classId) + '/tasks', jsonOpts('POST', payload || {})); }
  function completeClassTask(classId, taskId, done) { return classReq('/' + enc(classId) + '/tasks/' + enc(taskId) + '/complete', jsonOpts('POST', { done: done !== false })); }
  function deleteClassTask(classId, taskId) { return classReq('/' + enc(classId) + '/tasks/' + enc(taskId), { method: 'DELETE' }); }
  function getClassTaskSubmissions(classId, taskId) { return classReq('/' + enc(classId) + '/tasks/' + enc(taskId) + '/submissions', { method: 'GET' }); }
  function getClassOverview(classId) { return classReq('/' + enc(classId) + '/overview', { method: 'GET' }); }

  /* ============================================================
     第三、四期扩展 API（同源学习包 / 闪卡 / 艾宾浩斯今日复习 / 机械审计 /
     举一反三双轨 / 受控题库导入 / 均衡与 A-B 组卷 / 笔记资产化 / 分级判分改判）
     —— 全部提供真实在线请求与可用本地离线实现；不能离线模拟的（公共发布、班级任务）诚实拒绝。
     ============================================================ */
  function requestText(path, timeoutMs) {
    if (isOffline()) return Promise.reject(offlineErr());
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, timeoutMs || 30000) : null;
    var opts = { method: 'GET', headers: {} };
    if (getToken()) opts.headers['Authorization'] = 'Bearer ' + getToken();
    if (ctrl) opts.signal = ctrl.signal;
    var u = path.indexOf('http') === 0 ? path : (state.base || '') + path;
    return fetch(u, opts).then(function (res) {
      if (timer) clearTimeout(timer);
      if (res.status !== 200) return res.text().then(function (t) { throw httpErr(res.status, 'HTTP_' + res.status, t.slice(0, 160) || ('HTTP ' + res.status)); });
      return res.text();
    }).catch(function (e) {
      if (timer) clearTimeout(timer);
      if (e && e.status) throw e;
      throw offlineErr();
    });
  }
  function offHashStr(s) {
    var h1 = 0x811c9dc5, h2 = 0x01000193;
    s = String(s || '');
    for (var i = 0; i < s.length; i++) {
      h1 ^= s.charCodeAt(i); h1 = (h1 * 0x01000193) >>> 0;
      h2 ^= s.charCodeAt(s.length - 1 - i); h2 = (h2 * 0x85ebca6b) >>> 0;
    }
    return (h1.toString(16) + h2.toString(16) + s.length.toString(16)).slice(0, 16);
  }
  function offUid() {
    try { return (authState && authState.user && (authState.user.id || authState.user.userId)) || 'u_demo'; } catch (e) { return 'u_demo'; }
  }
  function offFindMine(arr, idKey, id) {
    for (var i = 0; i < arr.length; i++) if (arr[i][idKey] === id) return arr[i];
    return null;
  }
  function offSaveMyResource(rid, title, md, publicFlag) {
    var mine = offlineMineList();
    var exist = null;
    for (var i = 0; i < mine.length; i++) if (mine[i].id === rid) { exist = mine[i]; break; }
    var fname = (String(title || '笔记').replace(/[\\/:*?"<>|\u0000-\u001f]/g, '').slice(0, 60) || '笔记') + '.md';
    var nowIso = new Date().toISOString();
    var blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
    var entry = exist || { id: rid, origin: 'user' };
    entry.title = title; entry.note = '我的笔记本沉淀'; entry.summary = md.replace(/\s+/g, ' ').slice(0, 120);
    entry.fileName = fname; entry.fileSize = blob.size; entry.format = 'Markdown';
    entry.mime = 'text/markdown'; entry.status = publicFlag ? 'public' : 'private';
    entry.domain = 'other'; entry.domainLabel = '综合资料'; entry.category = '学习笔记'; entry.subcategory = '课堂复盘';
    entry.kind = 'doc'; entry.source = '我的笔记本'; entry.ownerId = offUid(); entry.userId = offUid();
    entry.createdAt = entry.createdAt || nowIso; entry.updatedAt = nowIso; entry.publishedAt = publicFlag ? nowIso : null;
    entry.fileUrl = ''; entry.tags = ['课堂笔记', '学习复盘']; entry.verified = false;
    if (!exist) mine.unshift(entry);
    off.set('resources.mine', mine);
    var saveP = window.CLIDB && window.CLIDB.saveResourceFile
      ? window.CLIDB.saveResourceFile(rid, blob, { filename: fname, mime: 'text/markdown;charset=utf-8' })
      : Promise.resolve();
    return Promise.resolve(saveP).catch(function () {}).then(function () {
      var pub = JSON.parse(JSON.stringify(entry));
      delete pub.userId; delete pub.ownerId;
      return pub;
    });
  }

  /* ---------- 1. 同源学习包 / 闪卡 / 今日复习 ---------- */
  function offlineLessonCards(lid, allVersions, mh) {
    var all = off.get('flashcards', []);
    return all.filter(function (c) {
      return c.lessonId === lid && (allVersions || !mh || c.materialHash === mh);
    });
  }
  function offlineLessonHash(lid, sents) {
    return offHashStr(lid + '|' + (sents || []).length + '|' + (sents || []).map(function (s) { return s.id + ':' + s.text; }).join(''));
  }
  function offlineBuildCardsFromSentences(lid, title, sents, mh, target) {
    var all = off.get('flashcards', []);
    var curFronts = {};
    all.forEach(function (c) { if (c.lessonId === lid && c.materialHash === mh) curFronts[c.front] = true; });
    var added = 0, nowIso = new Date().toISOString();
    var stopChars = /^(的|了|和|与|是|在|我们|这个|那个|可以|进行|一个|什么|就是|如果|通过|所以|因为)$/;
    (sents || []).forEach(function (s) {
      if (added >= target || !s.text || s.text.length < 12) return;
      var txt = String(s.text).trim();
      var m = txt.match(/[A-Za-z][A-Za-z0-9_\-\.]{2,18}/) || txt.match(/[《“"]([^《》“”"]{2,12})[》”"]/) ||
        txt.match(/([\u4e00-\u9fff]{3,8})(?=是|用于|可以|指|表示|通过|负责|采用|包含)/);
      var kw = m ? (m[1] || m[0]) : '';
      if (!kw || stopChars.test(kw) || txt.indexOf(kw) < 0) return;
      var front = '【要点完形】' + txt.replace(kw, '______');
      if (front.length > 130) front = front.slice(0, 130) + '…';
      if (curFronts[front]) return;
      curFronts[front] = true;
      var card = {
        cardId: 'fc_' + offHashStr(front + lid).slice(0, 12), id: 'fc_' + offHashStr(front + lid).slice(0, 12),
        lessonId: lid, lessonTitle: title || lid, deckKey: 'lesson', materialHash: mh,
        front: front, back: kw + ' ｜ 课堂原句：' + txt,
        keywords: [kw], sourceSentenceId: s.id || null, sourceQuote: txt,
        sourceStartMs: s.startMs != null ? s.startMs : 0, sourcePageNo: s.pageNo || null,
        category: '课堂闪卡', status: 'new', intervalStage: 0, intervalDays: 0,
        nextReviewAt: nowIso, lastReviewedAt: null, isDue: true, reps: 0, lapses: 0,
        createdAt: nowIso, updatedAt: nowIso
      };
      all.push(card); added++;
    });
    off.set('flashcards', all);
    return added;
  }
  function offlineLearningPack(lid) {
    return Promise.all([offlineResult(lid), getStudyNotes(lid), offlineBrief(lid)]).then(function (arr) {
      var r = arr[0] || {}, nv = arr[1] || { items: [] }, brief = arr[2] || {};
      var sents = r.sentences || [];
      var mh = offlineLessonHash(lid, sents);
      var store = off.get('quizStore', {});
      var qz = null;
      Object.keys(store).forEach(function (k) {
        if (!qz && store[k].lessonId === lid && store[k].provider !== 'exam-paper') qz = store[k];
      });
      var cards = offlineLessonCards(lid, false, mh).map(function (c) {
        return Object.assign({}, c, { isDue: offIsDue(c.nextReviewAt) });
      });
      var bState = {
        present: true, headline: brief.headline || '', keywords: brief.keywords || [],
        pointCount: (brief.points || []).length, materialHash: mh,
        generatedAt: new Date().toISOString(), upToDate: true
      };
      var qState = {
        present: !!qz, quizId: qz ? qz.quizId : null, total: qz ? (qz.questions || []).length : 0,
        provider: qz ? (qz.provider || 'local') : '', materialHash: qz ? (qz.materialHash || mh) : '',
        upToDate: !!qz
      };
      var nItems = nv.items || [];
      var nState = {
        present: nItems.length > 0, total: nItems.length, pages: nItems.length,
        materialHash: mh, canonicalHash: mh, notesHash: mh, upToDate: nItems.length > 0,
        cached: true, provider: nv.provider || 'rule'
      };
      var cState = { present: cards.length > 0, count: cards.length, materialHash: mh, upToDate: cards.length > 0 };
      var stale = [];
      if (!bState.upToDate) stale.push('brief');
      if (!qState.upToDate) stale.push('quiz');
      if (!nState.upToDate) stale.push('notes');
      if (!cState.upToDate) stale.push('flashcards');
      var mt = metaGet(lid) || {};
      var title = mt.title || r.title || '课堂学习包';
      return {
        lessonId: lid, title: title, materialHash: mh, generatedAt: new Date().toISOString(),
        brief: bState, quiz: qState, notes: nState, flashcards: cState, cards: cards.slice(0, 30),
        syncStatus: {
          materialHash: mh, allUpToDate: stale.length === 0,
          staleItems: stale, upToDateCount: 4 - stale.length, totalKinds: 4
        }
      };
    });
  }
  function getLearningPack(lessonId) {
    if (isOffline()) return offlineLearningPack(lessonId);
    return request('/api/v1/lessons/' + enc(lessonId) + '/learning-pack', { method: 'GET' }, 30000);
  }
  function syncLearningPack(lessonId, opts) {
    opts = opts || {};
    if (isOffline()) {
      return Promise.all([
        offlineAutoQuiz(lessonId).catch(function () { return null; }),
        getStudyNotes(lessonId)
      ]).then(function (arr) {
        if (arr[0] && arr[0].quizId) {
          var st = off.get('quizStore', {});
          st[arr[0].quizId] = Object.assign({}, arr[0], { lessonId: lessonId });
          off.set('quizStore', st);
        }
        return offlineLearningPack(lessonId).then(function (p) {
          return offlineResult(lessonId).then(function (r) {
            offlineBuildCardsFromSentences(lessonId, p.title, r.sentences || [], p.materialHash, opts.flashcardTarget || 10);
            return offlineLearningPack(lessonId);
          });
        });
      });
    }
    return request('/api/v1/lessons/' + enc(lessonId) + '/learning-pack/sync',
      jsonOpts('POST', { withFlashcards: opts.withFlashcards !== false, flashcardTarget: Math.max(4, Math.min(30, opts.flashcardTarget || 10)) }), 180000);
  }
  function listFlashcards(lessonId, allVersions) {
    if (isOffline()) {
      return offlineResult(lessonId).then(function (r) {
        var sents = r.sentences || [];
        var mh = offlineLessonHash(lessonId, sents);
        var cards = offlineLessonCards(lessonId, !!allVersions, mh).map(function (c) {
          return Object.assign({}, c, { isDue: offIsDue(c.nextReviewAt) });
        });
        return { lessonId: lessonId, materialHash: mh, count: cards.length, cards: cards };
      });
    }
    return request('/api/v1/lessons/' + enc(lessonId) + '/flashcards' + (allVersions ? '?allVersions=true' : ''), { method: 'GET' }, 20000);
  }
  function generateFlashcards(lessonId, target) {
    target = Math.max(4, Math.min(30, target || 10));
    if (isOffline()) {
      return offlineResult(lessonId).then(function (r) {
        var sents = r.sentences || [];
        var mh = offlineLessonHash(lessonId, sents);
        var mt = metaGet(lessonId) || {};
        var added = offlineBuildCardsFromSentences(lessonId, mt.title || '课时学习闪卡', sents, mh, target);
        return listFlashcards(lessonId, false).then(function (res) {
          res.added = added;
          return res;
        });
      });
    }
    return request('/api/v1/lessons/' + enc(lessonId) + '/flashcards/generate', jsonOpts('POST', { target: target }), 120000);
  }
  function reviewFlashcard(cardId, rating) {
    rating = Number(rating);
    if (isOffline()) {
      var all = off.get('flashcards', []);
      var c = offFindMine(all, 'cardId', cardId);
      if (!c) return Promise.reject(httpErr(404, 'CARD_NOT_FOUND', '闪卡不存在'));
      var stage = Number(c.intervalStage || 0), days;
      if (rating <= 1) { stage = 0; days = 1; }
      else if (rating === 2) { days = stage === 0 ? 2 : EBB_DAYS[Math.max(0, Math.min(EBB_DAYS.length - 1, stage - 1))]; }
      else { stage = Math.min(EBB_DAYS.length - 1, stage + 1); days = EBB_DAYS[Math.max(0, stage - 1)]; }
      c.intervalStage = stage; c.intervalDays = days;
      c.nextReviewAt = offDueIso(days); c.lastReviewedAt = new Date().toISOString();
      c.reps = Number(c.reps || 0) + 1;
      if (rating <= 1) c.lapses = Number(c.lapses || 0) + 1;
      c.status = rating === 3 && stage >= 4 ? 'mastered' : (c.reps === 0 ? 'new' : 'learning');
      c.isDue = false; c.updatedAt = c.lastReviewedAt;
      off.set('flashcards', all);
      var evs = off.get('reviewEvents', []);
      evs.push({ targetKind: 'flashcard', targetId: cardId, rating: rating, createdAt: new Date().toISOString() });
      off.set('reviewEvents', evs.slice(-2000));
      return Promise.resolve(Object.assign({}, c));
    }
    return request('/api/v1/flashcards/' + enc(cardId) + '/review', jsonOpts('POST', { rating: rating }), 15000);
  }
  function deleteFlashcard(cardId) {
    if (isOffline()) {
      off.set('flashcards', off.get('flashcards', []).filter(function (c) { return c.cardId !== cardId; }));
      return Promise.resolve(null);
    }
    return request('/api/v1/flashcards/' + enc(cardId), { method: 'DELETE' }, 15000);
  }
  function listDueFlashcards() {
    if (isOffline()) {
      var due = off.get('flashcards', []).filter(function (c) { return offIsDue(c.nextReviewAt); }).map(function (c) {
        return Object.assign({}, c, { isDue: true });
      });
      return Promise.resolve({ count: due.length, cards: due });
    }
    return request('/api/v1/flashcards/due', { method: 'GET' }, 15000);
  }
  function getTodayReview(limit) {
    if (isOffline()) {
      var wrongs = qbWrongList().filter(function (w) {
        return w.status !== 'mastered' && (w.masteryState || 'new') !== 'mastered' && offIsDue(w.nextReviewAt);
      });
      var cards = off.get('flashcards', []).filter(function (c) { return offIsDue(c.nextReviewAt); });
      var merged = [];
      wrongs.forEach(function (w) {
        merged.push({
          kind: 'wrong', id: w.id, wrongId: w.id, title: (w.stem || '').slice(0, 80), stem: w.stem,
          qtype: w.type, typeLabel: w.typeLabel || QB_TYPE_LABELS[w.type] || '题目', options: w.options || [],
          stars: w.stars || 0, masteryState: w.masteryState || 'new', masteryProb: w.masteryProb || 0,
          wrongCount: w.wrongCount || 1, nextReviewAt: w.nextReviewAt || w.createdAt || '',
          lessonId: w.lessonId || null, sourceSentenceId: w.sourceSentenceId || null,
          sourceStartMs: w.sourceStartMs == null ? null : w.sourceStartMs, originLabel: '错题复习'
        });
      });
      cards.forEach(function (v) {
        merged.push({
          kind: 'flashcard', id: v.cardId, cardId: v.cardId, title: (v.front || '').slice(0, 80),
          front: v.front, back: v.back, sourceQuote: v.sourceQuote || '', sourceStartMs: v.sourceStartMs,
          sourcePageNo: v.sourcePageNo, lessonId: v.lessonId, lessonTitle: v.lessonTitle || '',
          intervalDays: v.intervalDays || 0, nextReviewAt: v.nextReviewAt || v.createdAt || ''
        });
      });
      merged.sort(function (a, b) { return String(a.nextReviewAt).localeCompare(String(b.nextReviewAt)); });
      var todayPrefix = new Date().toISOString().slice(0, 10);
      var todayEvs = off.get('reviewEvents', []).filter(function (e) { return String(e.createdAt || '').indexOf(todayPrefix) === 0; });
      var wDone = todayEvs.filter(function (e) { return e.targetKind === 'wrong'; }).length;
      var fDone = todayEvs.filter(function (e) { return e.targetKind === 'flashcard'; }).length;
      return Promise.resolve({
        date: todayPrefix, wrongDue: wrongs.length, flashcardDue: cards.length, total: merged.length,
        completedToday: todayEvs.length, wrongReviewedToday: wDone, flashcardsReviewedToday: fDone,
        intervalDays: EBB_DAYS.slice(), items: merged.slice(0, limit || 50)
      });
    }
    return request('/api/v1/review/today?limit=' + (limit || 50), { method: 'GET' }, 15000);
  }

  /* ---------- 2. 机械证据审计（离线规则版与在线 /audit 同构） ---------- */
  var AUDIT_TOOL_WORDS = ['JMeter', 'LoadRunner', 'VuGen', 'Selenium', 'Appium', 'Postman', 'Python', 'Java', 'JUnit', 'pytest', 'Spring', 'MySQL', 'Redis', 'Docker', 'Kubernetes', 'Linux', 'Git', 'Fiddler', 'Charles', 'SoapUI', 'Cypress', 'Playwright', 'Tomcat', 'Nginx'];
  function offAuditTextEntities(text) {
    var found = [];
    AUDIT_TOOL_WORDS.forEach(function (w) {
      var re = new RegExp('(^|[^a-zA-Z])' + w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '($|[^a-zA-Z])', 'i');
      if (re.test(text)) found.push(w.toLowerCase());
    });
    return found;
  }
  function offAuditLesson(lessonId) {
    return Promise.all([
      offlineResult(lessonId).catch(function () { return { sentences: [] }; }),
      offlineBrief(lessonId).catch(function () { return null; }),
      getStudyNotes(lessonId).catch(function () { return { items: [] }; }),
      listFlashcards(lessonId, false).catch(function () { return { cards: [] }; })
    ]).then(function (arr) {
      var r = arr[0], brief = arr[1], nv = arr[2], fc = arr[3];
      var sents = r.sentences || [];
      var sMap = {}; sents.forEach(function (s) { sMap[s.id] = s; });
      var corpus = sents.map(function (s) { return s.text || ''; }).join(' ') + ' ' +
        ((r.visualPages || []).concat(r.pages || [])).map(function (p) { return (p.ocrText || '') + ' ' + (p.points || []).join(' '); }).join(' ');
      var corpusEnt = offAuditTextEntities(corpus);
      var allToolLower = AUDIT_TOOL_WORDS.map(function (x) { return x.toLowerCase(); });
      var artifacts = {}, issues = [];
      var scoreTotal = 0, scorePass = 0;
      function check(cond, w, msg, ev, sev) {
        scoreTotal++;
        if (cond) { scorePass++; return true; }
        issues.push({ artifact: w || 'general', severity: sev || 'error', message: msg, evidence: ev || '' });
        return false;
      }
      function overlap(a, b) {
        var ca = String(a || '').replace(/[^\u4e00-\u9fffA-Za-z0-9]/g, '');
        var cb = String(b || '').replace(/[^\u4e00-\u9fffA-Za-z0-9]/g, '');
        if (!ca || !cb) return 0;
        var bigrams = {}, hit = 0, cnt = 0;
        for (var i = 0; i < ca.length - 1; i++) bigrams[ca.slice(i, i + 2)] = 1;
        for (var j = 0; j < cb.length - 1; j++) { cnt++; if (bigrams[cb.slice(j, j + 2)]) hit++; }
        return cnt ? hit / cnt : 0;
      }
      if (brief) {
        var bItems = (brief.points || []);
        var bOk = 0;
        bItems.forEach(function (pt) {
          var sid = pt.sentenceId || ((pt.citations || [])[0]);
          var s = sid && sMap[sid];
          var goodRef = check(!!s || (!sid && sents.length === 0), 'brief', '速览要点「' + String(pt.text || '').slice(0, 30) + '…」引用的原句编号不存在', sid || '', 'error');
          var ent = offAuditTextEntities(pt.text || '');
          var badEnt = ent.filter(function (e) { return corpusEnt.indexOf(e) < 0 && allToolLower.indexOf(e) >= 0; });
          var entOk = check(badEnt.length === 0, 'brief', '速览要点出现了课堂未提及的工具/实体：' + badEnt.join('、'), pt.text || '', 'error');
          var simOk = check(!s || overlap(pt.text, s.text) >= 0.08 || sents.length === 0, 'brief', '速览要点与所引原句词面重叠过低，疑似脱离课堂语境', pt.text || '', 'warn');
          if (goodRef && entOk && simOk) bOk++;
        });
        artifacts.brief = { present: true, checkedItems: bItems.length, grounded: bOk, citedItems: bItems.filter(function (x) { return x.sentenceId || (x.citations || []).length; }).length };
      } else artifacts.brief = { present: false, checkedItems: 0, grounded: 0, citedItems: 0 };
      var store = off.get('quizStore', {}), qz = null;
      Object.keys(store).forEach(function (k) { if (!qz && store[k].lessonId === lessonId && store[k].provider !== 'exam-paper') qz = store[k]; });
      var qOk = 0, qCnt = 0;
      if (qz) {
        (qz.questions || []).forEach(function (q) {
          qCnt++;
          var ansOk = q.type === 'multi' ? (qbAnswerIndices(q).length > 0) : ((typeof q.answerIndex === 'number' && q.answerIndex < (q.options || []).length) || (q.type === 'fill' && !!q.answerText));
          var aOk = check(ansOk, 'quiz', '自测题答案字段缺失或下标越界', q.stem || '', 'error');
          var ent = offAuditTextEntities(q.stem || '');
          var bad = ent.filter(function (e) { return corpusEnt.indexOf(e) < 0; });
          var eOk = check(bad.length === 0, 'quiz', '自测题干出现了课堂未提及的工具/实体：' + bad.join('、'), q.stem || '', 'error');
          if (aOk && eOk) qOk++;
        });
      }
      artifacts.quiz = { present: !!qz, checkedItems: qCnt, grounded: qOk, citedItems: 0 };
      var nItems = nv.items || [], nOk = 0;
      nItems.forEach(function (it) {
        var page = (r.pages || []).concat(r.visualPages || []).filter(function (p) { return p.pageNo === it.pageNo; })[0];
        var baseText = (page ? (page.ocrText || '') + ' ' + (page.points || []).join(' ') : '') + ' ' +
          sents.filter(function (s) { return s.pageNo === it.pageNo; }).map(function (s) { return s.text || ''; }).join(' ');
        var refTxt = (it.knowledgePoints || []).map(function (k) { return typeof k === 'string' ? k : (k.point || ''); }).join(' ') + ' ' +
          (it.explanation || it.lecture || it.summary || '');
        var o1 = check(!!page || sents.some(function (s) { return s.pageNo === it.pageNo; }), 'notes', '第 ' + it.pageNo + ' 页笔记找不到对应页面', String(it.pageNo), 'error');
        var o2 = check(!refTxt.trim() || overlap(refTxt, baseText) >= 0.03 || !baseText.trim(), 'notes', '第 ' + it.pageNo + ' 页笔记与页内转写/OCR 文本重叠过低', String(it.pageNo || ''), 'warn');
        if (o1 && o2) nOk++;
      });
      artifacts.notes = { present: nItems.length > 0, checkedItems: nItems.length, grounded: nOk, citedItems: nItems.length };
      var cards = fc.cards || [], cOk = 0;
      cards.forEach(function (c) {
        var ok1 = check(!c.sourceSentenceId || !!sMap[c.sourceSentenceId], 'flashcards', '闪卡绑定的课堂原句编号不存在', c.sourceSentenceId || '', 'error');
        var ok2 = check(overlap(c.back || '', (c.sourceQuote || '') + ' ' + (c.sourceSentenceId && sMap[c.sourceSentenceId] ? sMap[c.sourceSentenceId].text : '')) >= 0.1, 'flashcards', '闪卡背面与课堂原句内容不相关', c.front || '', 'error');
        if (ok1 && ok2) cOk++;
      });
      artifacts.flashcards = { present: cards.length > 0, checkedItems: cards.length, grounded: cOk, citedItems: cards.filter(function (c) { return c.sourceSentenceId; }).length };
      var errs = issues.filter(function (x) { return x.severity === 'error'; }).length;
      var warns = issues.filter(function (x) { return x.severity !== 'error'; }).length;
      var rate = scoreTotal ? Math.round((scorePass / scoreTotal) * 1000) / 10 : 100;
      return {
        lessonId: lessonId, passed: errs === 0, score: scorePass, maxScore: scoreTotal,
        evidenceRate: rate, generatedAt: new Date().toISOString(), artifacts: artifacts, issues: issues,
        summary: { totalChecks: scoreTotal, passedChecks: scorePass, errors: errs, warnings: warns, evidenceRate: rate },
        message: '离线演示口径：基于本地存储的速览/自测/逐页笔记/闪卡与课堂原句做规则审计（未调用云端模型）。'
      };
    });
  }
  function getLessonAudit(lessonId) {
    if (isOffline()) return offAuditLesson(lessonId);
    return request('/api/v1/lessons/' + enc(lessonId) + '/audit', { method: 'GET' }, 30000);
  }
  function auditMarkdownFromObj(a) {
    var lines = ['# 课镜 ClassLens · 课堂内容机械证据审计报告', '',
      '- 课时 ID：`' + a.lessonId + '`', '- 审计时间：' + (a.generatedAt || new Date().toISOString()),
      '- 总体结论：**' + (a.passed ? '通过（无错误级问题）' : '未通过（发现错误级问题）') + '**',
      '- 审计核对条目：' + (a.summary && a.summary.totalItems != null ? a.summary.totalItems : ((a.summary && a.summary.totalChecks) || a.maxScore || 0)) +
      '，规则通过检查项：' + ((a.summary && a.summary.passedChecks) != null ? a.summary.passedChecks : (a.score || '—')) +
      '，错误 ' + ((a.summary && a.summary.errors) || 0) + '，告警 ' + ((a.summary && a.summary.warnings) || 0), '',
      '## 四件套概览', '', '| 组件 | 是否生成 | 检查条目 | 实体一致性 | 引用绑定条目 |', '| --- | --- | --- | --- | --- |'];
    var names = { brief: 'AI 速览', quiz: '随堂自测', notes: '逐页笔记', flashcards: '知识闪卡' };
    Object.keys(names).forEach(function (k) {
      var v = (a.artifacts || {})[k] || {};
      var gt = (typeof v.grounded === 'boolean') ? (v.grounded ? '一致' : '存在异常') : (v.grounded || 0) + ' 项通过';
      lines.push('| ' + names[k] + ' | ' + (v.present ? '是' : '否') + ' | ' + (v.checkedItems || 0) + ' | ' + gt + ' | ' + (v.citedItems || 0) + ' |');
    });
    lines.push('', '## 问题明细（' + ((a.issues || []).length) + ' 条）', '');
    if (!(a.issues || []).length) lines.push('✅ 未发现无证据引用或跨课实体冲突问题。');
    (a.issues || []).forEach(function (it, i) {
      lines.push((i + 1) + '. **[' + (it.severity === 'error' ? '错误' : '告警') + '][' + (it.artifact || '') + ']** ' + it.message +
        (it.evidence ? '\n   - 证据摘录：' + String(it.evidence).replace(/\n/g, ' ').slice(0, 200) : ''));
    });
    lines.push('', '> 本报告由机械规则审计生成（零模型幻觉），不替代人工专业判断。');
    return lines.join('\n');
  }
  function downloadAuditReport(lessonId) {
    function saveBlob(text) {
      var blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var aEl = document.createElement('a');
      aEl.href = url; aEl.download = 'classlens-audit-' + String(lessonId).replace(/[^\w\-]/g, '') + '.md';
      document.body.appendChild(aEl); aEl.click(); aEl.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      return text;
    }
    if (isOffline()) return getLessonAudit(lessonId).then(function (a) { return saveBlob(auditMarkdownFromObj(a)); });
    return requestText('/api/v1/lessons/' + enc(lessonId) + '/audit/report.md', 30000).then(saveBlob).catch(function (e) {
      if (e.offline) return getLessonAudit(lessonId).then(function (a) { return saveBlob(auditMarkdownFromObj(a)); });
      throw e;
    });
  }

  /* ---------- 3. 分级判分：结果查询与人工改判 ---------- */
  function getQuizResult(quizId) {
    if (isOffline()) {
      var store = off.get('quizStore', {}), quiz = store[quizId];
      if (!quiz) return Promise.reject(httpErr(404, 'QUIZ_NOT_FOUND', '测验不存在'));
      var res = quiz.lastResult;
      if (!res) return Promise.reject(httpErr(404, 'RESULT_NOT_FOUND', '该测验尚未提交作答'));
      return Promise.resolve(res);
    }
    return request('/api/v1/quizzes/' + enc(quizId) + '/result', { method: 'GET' }, 15000);
  }
  function regradeQuizItem(quizId, questionId, payload) {
    payload = payload || {};
    if (isOffline()) {
      var store = off.get('quizStore', {}), quiz = store[quizId];
      if (!quiz || !quiz.lastResult) return Promise.reject(httpErr(404, 'RESULT_NOT_FOUND', '该测验尚未提交作答'));
      var per = quiz.lastResult.perQuestion || [], target = null;
      for (var i = 0; i < per.length; i++) if (per[i].questionId === questionId) target = per[i];
      if (!target) return Promise.reject(httpErr(404, 'QUESTION_NOT_FOUND', '该题不属于本试卷'));
      var toCorrect = !!payload.correct;
      if (target.correct !== toCorrect) {
        target.correct = toCorrect;
        target.overridden = true;
        target.gradingMode = 'manual-override';
        target.judgeNote = '人工改判：' + (payload.reason || '用户核对后调整判分');
        var q = (quiz.questions || []).filter(function (x) { return x.id === questionId; })[0] || {};
        target.answerLabel = qbAnswerLabel(q);
        target.wrongId = toCorrect ? null : target.wrongId;
        var wl = qbWrongList();
        for (var k = 0; k < wl.length; k++) {
          var match = wl[k].stem === (target.stem || q.stem || '');
          if (match && (target.bankQuestionId ? wl[k].questionId === target.bankQuestionId : match)) {
            var n = Math.max(1, Number(wl[k].attemptsCount || 1)), c = Math.max(0, Math.min(n, Number(wl[k].correctAttempts || 0) + (toCorrect ? 1 : -1)));
            wl[k].correctAttempts = c;
            wl[k].masteryProb = offMasteryCalc(n, c, toCorrect ? 1 : 0);
            wl[k].masteryState = wl[k].masteryProb >= MASTERY_THRESHOLD ? 'mastered' : 'learning';
            wl[k].status = wl[k].masteryState === 'mastered' ? 'mastered' : 'review';
            break;
          }
        }
        qbWrongSave(wl);
      }
      quiz.lastResult.score = per.filter(function (p) { return p.correct; }).length;
      if (quiz.lastResult.totalPoints != null) {
        quiz.lastResult.earnedPoints = Math.round(per.reduce(function (s, p) { return s + (p.correct ? Number(p.points || 0) : 0); }, 0) * 10) / 10;
      }
      store[quizId] = quiz;
      off.set('quizStore', store);
      return Promise.resolve(quiz.lastResult);
    }
    return request('/api/v1/quizzes/' + enc(quizId) + '/regrade',
      jsonOpts('POST', { questionId: questionId, correct: !!payload.correct, reason: payload.reason || '' }), 20000)
      .then(function (r) { return (r && r.perQuestion) ? r : getQuizResult(quizId); });
  }

  function offSanitizeQ(q, idx) {
    var t = q.type || q.qtype || 'single';
    return {
      id: q.id || ('q_' + String(idx + 1).padStart(2, '0')), stem: q.stem || '', options: q.options || [],
      type: t, qtype: t, typeLabel: QB_TYPE_LABELS[t] || '题目',
      domain: q.domain || 'cs', category: q.category || '软件测试', subcategory: q.subcategory || '测试基础',
      difficulty: q.difficulty || '入门', tags: q.tags || [], source: q.sourceName || q.source || '',
      sourceNo: q.sourceNo == null ? null : q.sourceNo, verified: !!q.verified, wrongId: q.wrongId || null,
      bankQuestionId: q.bankQuestionId || (q.bankId ? q.bankId : null), sentenceId: q.sentenceId || null,
      points: q.points != null ? q.points : undefined, paperItemNo: q.paperItemNo
    };
  }
  /* ---------- 4. 举一反三双轨 ---------- */
  function generateVariants(body) {
    body = body || {};
    if (isOffline()) {
      var mode = body.mode || 'auto', count = Math.max(1, Math.min(6, body.count || 3));
      var src = null;
      return mockQuestionBank().then(function (bank) {
        if (body.wrongId) {
          var wl = qbWrongList();
          src = wl.filter(function (w) { return w.id === body.wrongId; })[0] || null;
          if (!src) throw httpErr(404, 'WRONG_NOT_FOUND', '错题不存在');
        } else {
          src = bank.filter(function (q) { return q.id === body.questionId; })[0] || null;
          if (!src) throw httpErr(404, 'QUESTION_NOT_FOUND', '题目不存在');
        }
        var origQid = src.questionId || src.id;
        var cands = bank.filter(function (q) {
          return q.verified && q.type === 'single' && q.id !== origQid && q.id !== src.id && q.id !== src.questionId;
        }).map(function (q) {
          var sim = qbDice(qbNormText((src.stem || '') + ' ' + (src.category || '')), qbNormText((q.stem || '') + ' ' + (q.category || '')));
          var tagBonus = (q.subcategory && q.subcategory === src.subcategory) ? 0.2 : (q.category === src.category ? 0.1 : 0);
          return { q: q, score: sim + tagBonus };
        }).filter(function (x) { return x.score > 0.06; }).sort(function (a, b) { return b.score - a.score; });
        var bankItems = cands.slice(0, count).map(function (x) {
          var q = qbQuestionView(x.q);
          q.verifyStatus = 'bank'; q.sourceKind = 'bank'; q.bankQuestionId = q.id;
          q.similarity = Math.round(x.score * 100) / 100;
          return q;
        });
        var warnings = [];
        if (mode === 'ai' || (mode === 'auto' && bankItems.length < count)) {
          warnings.push('离线演示模式未连接 DashScope 云端模型，AI 变式轨未生成；以上全部来自本地已校验题库的真实同考点真题。');
        }
        return {
          bankItems: bankItems, aiVariants: [], bankCount: bankItems.length, aiCount: 0,
          aiAvailable: false, mode: mode, warnings: warnings,
          sourceStem: src.stem || '', originQuestionId: src.questionId || src.id || null, originWrongId: body.wrongId || null
        };
      });
    }
    return request('/api/v1/variants/generate', jsonOpts('POST', body), 120000);
  }
  function listVariants(limit) {
    if (isOffline()) {
      var items = off.get('variants.ai', []).slice(0, limit || 50);
      return Promise.resolve({ total: items.length, items: items });
    }
    return request('/api/v1/variants?limit=' + (limit || 50), { method: 'GET' }, 15000);
  }
  function confirmVariant(variantId, body) {
    if (typeof body === 'boolean') body = { approved: body };
    body = body || { approved: true };
    if (isOffline()) {
      var arr = off.get('variants.ai', []);
      var idx = -1;
      for (var i = 0; i < arr.length; i++) if (arr[i].variantId === variantId) { idx = i; break; }
      if (idx < 0) return Promise.reject(httpErr(404, 'VARIANT_NOT_FOUND', 'AI 变式不存在或已处理'));
      var v = arr[idx];
      if (!body.approved) {
        arr.splice(idx, 1); off.set('variants.ai', arr);
        return Promise.resolve({ variantId: variantId, approved: false, promoted: false, deleted: true, bankQuestionId: null, message: '已删除未采用的 AI 变式' });
      }
      var newId = 'qb_u' + offHashStr('var:' + variantId + ':' + Date.now());
      var q = {
        id: newId, source: '举一反三变式（人工确认入库）', sourceNo: null, type: v.qtype || v.type || 'single',
        stem: v.stem, options: v.options || [], answerIndex: v.answerIndex, answerText: v.answerText || null,
        analysis: (body.analysis != null ? body.analysis : v.analysis) || '', domain: 'cs',
        category: v.category || '软件测试', subcategory: v.subcategory || '测试基础', difficulty: v.difficulty || '入门',
        tags: v.tags || [], verified: true, verifiedBy: 'human-confirmed', originKind: 'variant', refSource: variantId
      };
      var extra = off.get('assessment.bankExtra', []);
      extra.push(q); off.set('assessment.bankExtra', extra);
      arr.splice(idx, 1);
      off.set('variants.ai', arr);
      return Promise.resolve({ variantId: variantId, approved: true, promoted: true, bankQuestionId: newId, deleted: false, item: qbQuestionView(q), message: '已确认收入标准题库' });
    }
    return request('/api/v1/variants/' + enc(variantId) + '/confirm', jsonOpts('POST', body), 20000);
  }
  function startVariantPractice(body) {
    body = body || {};
    if (isOffline()) {
      return mockQuestionBank().then(function (bank) {
        var bankIds = body.bankQuestionIds || [], varIds = body.variantIds || [];
        var variants = off.get('variants.ai', []);
        var picked = [];
        bankIds.forEach(function (bid) {
          var q = bank.filter(function (x) { return x.id === bid; })[0];
          if (q && q.verified) picked.push({
            stem: q.stem, options: (q.options || []).slice(), answerIndex: q.answerIndex, answerText: q.answerText,
            analysis: q.analysis || '', type: q.type || 'single', category: q.category || '软件测试', subcategory: q.subcategory || '测试基础',
            domain: q.domain || 'cs', difficulty: q.difficulty || '入门', tags: q.tags || [], sourceName: q.source || '题库变式', sourceNo: null,
            verified: true, bankQuestionId: q.id, sourceOrigin: 'variant'
          });
        });
        varIds.forEach(function (vid) {
          var v = variants.filter(function (x) { return x.variantId === vid; })[0];
          if (v) picked.push({
            stem: v.stem, options: (v.options || []).slice(), answerIndex: v.answerIndex, answerText: v.answerText,
            analysis: v.analysis || '', type: v.qtype || v.type || 'single', category: v.category || '软件测试', subcategory: v.subcategory || '测试基础',
            domain: 'cs', difficulty: v.difficulty || '入门', tags: v.tags || [], sourceName: 'AI 举一反三变式', sourceNo: null,
            verified: false, variantId: v.variantId, sourceOrigin: 'variant'
          });
        });
        if (!picked.length) return Promise.reject(httpErr(422, 'VARIANT_EMPTY', '请至少勾选一道真题或变式题再开始练习'));
        var qs = picked.slice(0, 20).map(function (q, i) {
          return Object.assign({ id: 'q_' + String(i + 1).padStart(2, '0') }, q);
        });
        var quiz = { quizId: 'qz_var_' + Date.now().toString(36), lessonId: 'assessment', kind: 'assessment', mode: 'variant', provider: 'variant-practice', createdAt: new Date().toISOString(), total: qs.length, questions: qs };
        var store = off.get('quizStore', {});
        store[quiz.quizId] = quiz; off.set('quizStore', store);
        return Object.assign({}, quiz, { questions: qs.map(function (q, i) { return offSanitizeQ(q, i); }) });
      });
    }
    return request('/api/v1/variants/practice', jsonOpts('POST', body), 20000);
  }

  /* ---------- 5. 受控题库导入与人工确认 ---------- */
  function offParseQuestionsText(text, defaults) {
    defaults = defaults || {};
    var lines = String(text || '').replace(/\r/g, '').split('\n');
    var items = [], cur = null, mode = '';
    function pushCur() {
      if (!cur || !cur.stem) { cur = null; return; }
      var opts = cur.options.map(function (s) { return s.trim(); }).filter(Boolean);
      var type = cur.type || (opts.length >= 2 ? 'single' : 'fill');
      if (cur.answerRaw != null && cur.answerRaw !== '') {
        var ar = String(cur.answerRaw).trim().toUpperCase();
        if (type === 'single' || type === 'multi') {
          var inds = [];
          for (var k = 0; k < ar.length; k++) {
            var ci = 'ABCDEFGH'.indexOf(ar[k]);
            if (ci >= 0 && ci < opts.length && inds.indexOf(ci) < 0) inds.push(ci);
          }
          if (inds.length === 1) cur.answerIndex = inds[0];
          if (inds.length > 1) { type = 'multi'; cur.answerIndices = inds; cur.answerIndex = inds[0]; }
          if (!inds.length && (ar === '对' || ar === '正确' || ar === 'TRUE')) { type = 'judge'; opts.splice(0, opts.length, '正确', '错误'); cur.answerIndex = 0; }
          if (!inds.length && (ar === '错' || ar === '错误' || ar === 'FALSE')) { type = 'judge'; opts.splice(0, opts.length, '正确', '错误'); cur.answerIndex = 1; }
        }
      }
      items.push({
        stem: cur.stem, type: type, options: type === 'judge' ? (opts.length ? opts : ['正确', '错误']) : opts,
        answerIndex: cur.answerIndex, answerIndices: cur.answerIndices,
        answerText: (type === 'fill' || type === 'short') ? String(cur.answerRaw || '').trim() : (type === 'judge' ? (cur.answerIndex === 1 ? '错误' : '正确') : null),
        analysis: cur.analysis || defaults.analysis || '（用户导入题目，解析待补充）',
        category: defaults.category || '软件测试', subcategory: defaults.subcategory || '测试基础',
        difficulty: defaults.difficulty || '入门', tags: defaults.tags || [],
        sourceNo: cur.no || null
      });
      cur = null;
    }
    lines.forEach(function (raw) {
      var line = raw.trim();
      if (!line) { mode = ''; return; }
      var mStem = line.match(/^(?:第\s*(\d+)\s*题|[（(]?(\d+)[）)\.]|[一二三四五六七八九十]+[、\.])\s*[、\.：:]?\s*(.+)$/);
      if (mStem && !line.match(/^[A-Ha-h][\.、\s]/)) {
        pushCur();
        cur = { no: Number(mStem[1] || mStem[2] || 0) || null, stem: mStem[3].trim(), options: [], answerIndex: null, answerIndices: null, answerRaw: null, analysis: '', type: null };
        mode = 'stem';
        return;
      }
      if (line.match(/^([A-Ha-h])\s*[\.、\s：:]\s*(.+)$/)) {
        if (cur) {
          var segments = line.split(/\s+(?=[A-Ha-h]\s*[\.、])/);
          segments.forEach(function (seg) {
            var mm = seg.trim().match(/^([A-Ha-h])\s*[\.、\s：:]\s*(.+)$/);
            if (mm) cur.options.push(mm[2].trim());
          });
          mode = 'opt';
        }
        return;
      }
      var mAns = line.match(/^(?:【?答案】?|正确答案)\s*[：:是为]?\s*(.+)$/i);
      if (mAns && cur) { cur.answerRaw = mAns[1].trim(); mode = 'ans'; return; }
      var mAna = line.match(/^(?:【?解析】?|答案解析)\s*[：:]?\s*(.+)$/);
      if (mAna && cur) { cur.analysis = mAna[1].trim(); mode = 'ana'; return; }
      if (cur) {
        if (mode === 'ana') cur.analysis += '\n' + line;
        else if (mode === 'ans') cur.answerRaw = (cur.answerRaw || '') + ' ' + line;
        else if (mode === 'stem') cur.stem += '\n' + line;
      }
    });
    pushCur();
    return items;
  }
  function importBankQuestions(body) {
    body = body || {};
    if (isOffline()) {
      var parsed = Array.isArray(body.items) && body.items.length ? body.items.map(function (it) {
        var opts = Array.isArray(it.options) ? it.options.map(String) : [];
        var t = it.type || (opts.length >= 2 ? 'single' : 'fill');
        var ai = typeof it.answerIndex === 'number' ? it.answerIndex : null;
        var at = it.answerText || null;
        if (t === 'single' && ai == null && it.answerText) {
          var u = String(it.answerText).trim().toUpperCase();
          if (/^[A-H]$/.test(u)) ai = 'ABCDEFGH'.indexOf(u);
          else ai = opts.indexOf(it.answerText);
        }
        if (t === 'judge' && ai == null) ai = (String(at) === '错误' || String(at) === 'B') ? 1 : 0;
        return {
          stem: String(it.stem || '').trim(), type: t, options: t === 'judge' ? (opts.length ? opts : ['正确', '错误']) : opts,
          answerIndex: ai, answerIndices: it.answerIndices || null,
          answerText: (t === 'fill' || t === 'short') ? (at || '') : (t === 'judge' ? (ai === 1 ? '错误' : '正确') : at),
          analysis: it.analysis || '（用户导入题目，解析待补充）',
          category: body.category || it.category || '软件测试', subcategory: body.subcategory || it.subcategory || '测试基础',
          difficulty: body.difficulty || it.difficulty || '入门', tags: body.tags || [], sourceNo: it.sourceNo || null
        };
      }).filter(function (x) { return x.stem; }) : offParseQuestionsText(body.rawText, {
        category: body.category || '软件测试', subcategory: body.subcategory || '测试基础',
        difficulty: body.difficulty || '入门', tags: body.tags || []
      });
      if (!parsed.length) return Promise.reject(httpErr(422, 'BANK_IMPORT_EMPTY', '未解析到有效题目：请检查题干以「1. 」开头、选项以「A. 」开头、答案以「答案：」标注'));
      var verifiedFlag = !!body.confirmAnswers;
      var validCount = parsed.filter(function (p) {
        if (p.type === 'fill' || p.type === 'short') return !!p.answerText;
        if (p.type === 'multi') return (p.answerIndices || []).length > 0;
        return p.answerIndex != null && p.answerIndex >= 0 && p.answerIndex < (p.options || []).length;
      }).length;
      if (verifiedFlag && validCount !== parsed.length) {
        return Promise.reject(httpErr(422, 'BANK_IMPORT_ANSWER_MISSING', '勾选了「直接标为已校验」，但部分题目未识别到合法答案；请取消勾选以「待确认」导入后再逐题核对'));
      }
      var nowIso = new Date().toISOString();
      var extra = off.get('assessment.bankExtra', []);
      var outItems = parsed.map(function (p) {
        var id = 'qb_u' + offHashStr(p.stem + nowIso + rand(6));
        var q = Object.assign({}, p, {
          id: id, source: body.sourceName || '用户导入题库', sourceName: body.sourceName || '用户导入题库',
          verified: verifiedFlag, verifiedBy: verifiedFlag ? 'user-import-confirmed' : 'pending-user-confirm',
          originKind: 'upload', domain: 'cs', createdAt: nowIso
        });
        extra.push(q);
        var v = qbQuestionView(q);
        v.answerIndex = typeof q.answerIndex === 'number' ? q.answerIndex : null;
        return v;
      });
      off.set('assessment.bankExtra', extra);
      return Promise.resolve({
        imported: outItems.length, verifiedCount: verifiedFlag ? outItems.length : 0,
        pendingCount: verifiedFlag ? 0 : outItems.length, items: outItems,
        sourceName: body.sourceName || '用户导入题库',
        message: verifiedFlag ? ('已导入并直接标为已校验 ' + outItems.length + ' 题') : ('已导入 ' + outItems.length + ' 题（待确认状态，确认答案后才会参与自动判分）')
      });
    }
    return request('/api/v1/assessment/bank/import', jsonOpts('POST', body), 45000);
  }
  function confirmBankQuestion(questionId, body) {
    body = body || {};
    if (isOffline()) {
      var extra = off.get('assessment.bankExtra', []);
      var q = offFindMine(extra, 'id', questionId);
      if (!q) return Promise.reject(httpErr(404, 'QUESTION_NOT_FOUND', '内置种子题无需确认；只能确认用户导入的题目'));
      if (body.answerIndex !== undefined && body.answerIndex !== null) q.answerIndex = Number(body.answerIndex);
      if (body.answerIndices) q.answerIndices = body.answerIndices;
      if (body.answerText !== undefined && body.answerText !== null) q.answerText = body.answerText;
      if (body.analysis) q.analysis = body.analysis;
      if (body.options) q.options = body.options;
      var ver = body.verified !== false;
      if (ver) {
        var ok = q.type === 'multi' ? ((q.answerIndices || []).length > 0) :
          ((q.type === 'fill' || q.type === 'short') ? !!q.answerText : (typeof q.answerIndex === 'number' && q.answerIndex >= 0 && q.answerIndex < (q.options || []).length));
        if (!ok) return Promise.reject(httpErr(422, 'BANK_CONFIRM_ANSWER', '该题尚无合法标准答案，无法标为已校验'));
      }
      q.verified = ver; q.verifiedBy = ver ? 'manual-confirmed' : 'pending-user-confirm';
      off.set('assessment.bankExtra', extra);
      var out = qbQuestionView(q);
      out.answerIndex = typeof q.answerIndex === 'number' ? q.answerIndex : null;
      return Promise.resolve(out);
    }
    return request('/api/v1/assessment/bank/' + enc(questionId) + '/confirm', jsonOpts('POST', body), 20000);
  }

  /* ---------- 6. 均衡组卷 / A-B 平行卷 / 在线作答 / 打印 / 发布班级 ---------- */
  function offSeededRng(seed) {
    var s = (typeof seed === 'number' && seed > 0) ? (seed >>> 0) : (Date.now() >>> 0);
    return function () {
      s ^= s << 13; s >>>= 0; s ^= s >> 17; s ^= s << 5; s >>>= 0;
      return s / 4294967296;
    };
  }
  function offScoreNormalize(count, totalScore) {
    var per = Math.round((totalScore / Math.max(1, count)) * 10) / 10;
    var scores = [];
    for (var i = 0; i < count; i++) scores.push(per);
    var sum = Math.round(scores.reduce(function (a, b) { return a + b; }, 0) * 10) / 10;
    scores[count - 1] = Math.round((scores[count - 1] + (totalScore - sum)) * 10) / 10;
    return scores;
  }
  function offPaperView(p, withAnswers) {
    var out = JSON.parse(JSON.stringify(p));
    if (!withAnswers) {
      out.items = (out.items || []).map(function (it) {
        var c = Object.assign({}, it);
        delete c.answerIndex; delete c.answerIndices; delete c.answerText; delete c.analysis;
        return c;
      });
    }
    return out;
  }
  function offBuildPaperHtml(p, showAnswers) {
    function esc(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
    var rows = (p.items || []).map(function (it, idx) {
      var opts = (it.options || []).map(function (o, j) {
        return '<div class="opt">' + 'ABCD'[j] + '. ' + esc(o) + '</div>';
      }).join('');
      var ans = '';
      if (showAnswers) {
        var al = it.answerLabel || (typeof it.answerIndex === 'number' ? 'ABCD'[it.answerIndex] : (it.answerText || '略'));
        ans = '<div class="ans"><b>参考答案：' + esc(al) + '</b><p><b>解析：</b>' + esc(it.analysis || '（见教材对应知识点）') + '</p></div>';
      }
      return '<div class="q"><div class="qt"><span class="qn">' + (idx + 1) + '.</span> <span class="tag">[' + esc(it.typeLabel || '题目') + '｜' + it.score + ' 分]</span> ' + esc(it.stem) + '</div>' +
        (opts ? '<div class="opts">' + opts + '</div>' : '<div class="blank">答：____________________________________________________________</div>') + ans + '</div>';
    }).join('');
    return '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>' + esc(p.title) + (showAnswers ? '（参考答案与解析）' : '（学生作答版）') + '</title>' +
      '<style>@page{size:A4;margin:16mm 18mm}body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;color:#111827;font-size:13px;line-height:1.65;margin:0}' +
      '.bar{position:sticky;top:0;background:#f3f4f6;padding:10px 14px;border-bottom:1px solid #d1d5db;display:flex;gap:10px;align-items:center;margin-bottom:14px}' +
      'button{padding:7px 16px;border:1px solid #2563eb;background:#2563eb;color:#fff;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600}' +
      'button.ghost{background:#fff;color:#1d4ed8}.tip{font-size:12px;color:#4b5563}' +
      'h1{text-align:center;font-size:20px;margin:4px 0 6px}.sub{text-align:center;color:#4b5563;font-size:12px;margin-bottom:10px}' +
      '.info{display:flex;justify-content:space-between;border-top:1.5px solid #111827;border-bottom:1.5px solid #111827;padding:7px 2px;margin-bottom:14px;font-size:13px}' +
      '.q{page-break-inside:avoid;margin-bottom:14px}.qt{font-weight:600}.qn{font-weight:700}.tag{font-weight:400;color:#374151;font-size:11px}' +
      '.opts{display:grid;grid-template-columns:1fr 1fr;gap:3px 18px;margin:4px 0 0 24px}.blank{margin:5px 0 0 24px;color:#6b7280}' +
      '.ans{margin:6px 0 0 24px;background:#f0fdf4;border-left:3px solid #16a34a;padding:6px 10px}.ans p{margin:3px 0 0;color:#1f2937}' +
      '@media print{.bar{display:none}}</style></head><body>' +
      '<div class="bar"><button onclick="window.print()">🖨 打印试卷（A4）</button>' +
      '<button class="ghost" onclick="window.close()">关闭窗口</button>' +
      '<span class="tip">' + (showAnswers ? '教师阅卷版：含参考答案与详细解析' : '学生作答版：不含答案与解析') + ' · 建议在打印对话框勾选“背景图形”</span></div>' +
      '<h1>' + esc(p.title) + '</h1><div class="sub">课镜 ClassLens · 课堂知识评测 ｜ ' + (p.groupLabel ? ('卷别：' + esc(p.groupLabel) + ' 卷 ｜ ') : '') + '建议用时：60 分钟</div>' +
      '<div class="info"><span>姓名：______________</span><span>班级：______________</span><span>学号：______________</span><span>得分：______________</span></div>' +
      rows + '</body></html>';
  }

  function assemblePapers(body) {
    body = body || {};
    if (isOffline()) {
      var qCount = Math.max(2, Math.min(40, Number(body.questionCount || 10)));
      var totalScore = Math.max(10, Math.min(300, Number(body.totalScore || 100)));
      var parallel = body.parallel !== false;
      var originFilter = body.originFilter || 'bank';
      var rng = offSeededRng(body.seed != null ? Number(body.seed) : null);
      return Promise.all([mockQuestionBank(), Promise.resolve(qbWrongList())]).then(function (arr) {
        var bankPool = arr[0].filter(function (q) {
          if (!q.verified) return false;
          if (q.type !== 'single' && q.type !== 'judge') return false;
          if (body.category && q.category !== body.category) return false;
          if (Array.isArray(body.subcategories) && body.subcategories.length && body.subcategories.indexOf(q.subcategory) < 0) return false;
          return true;
        });
        var wrongPool = arr[1].map(function (w) {
          return {
            id: w.id, bankId: w.questionId || w.id, stem: w.stem, options: w.options || [], type: w.type || 'single',
            typeLabel: w.typeLabel || QB_TYPE_LABELS[w.type] || '题目', answerIndex: w.answerIndex, answerText: w.answerText,
            analysis: w.analysis || '复习原错题：重点回顾错因与对应知识点。', category: w.category || '软件测试',
            subcategory: w.subcategory || '测试基础', difficulty: w.difficulty || '入门', _wrong: true
          };
        }).filter(function (w) { return typeof w.answerIndex === 'number' && w.options.length >= 2 && (!body.category || w.category === body.category); });
        var pool = originFilter === 'wrong' ? wrongPool : originFilter === 'mixed' ? bankPool.concat(wrongPool) : bankPool;
        if (!pool.length) return Promise.reject(httpErr(422, 'PAPER_POOL_EMPTY', '当前筛选条件下可抽取的客观题不足，请放宽分类或改用题库＋错题混合'));

        function pickSet(excludeKeys) {
          var groups = {};
          pool.forEach(function (q) {
            var k = q.subcategory || q.category || '综合';
            if (!groups[k]) groups[k] = [];
            groups[k].push(q);
          });
          var keys = Object.keys(groups);
          function shuffle(a) {
            for (var i = a.length - 1; i > 0; i--) { var j = Math.floor(rng() * (i + 1)); var t = a[i]; a[i] = a[j]; a[j] = t; }
            return a;
          }
          Object.keys(groups).forEach(function (k) { shuffle(groups[k]); });
          shuffle(keys);
          var chosen = [], used = {}, cursors = {};
          keys.forEach(function (k) { cursors[k] = 0; });
          var guard = 0;
          while (chosen.length < qCount && guard < qCount * 20) {
            guard++;
            var progressed = false;
            for (var gi = 0; gi < keys.length && chosen.length < qCount; gi++) {
              var gk = keys[gi], arr2 = groups[gk];
              while (cursors[gk] < arr2.length) {
                var cand = arr2[cursors[gk]++];
                var ck = cand.id || cand.stem;
                if (used[ck]) continue;
                if (excludeKeys && excludeKeys[ck]) continue;
                used[ck] = true; chosen.push(cand); progressed = true; break;
              }
            }
            if (!progressed) break;
          }
          if (chosen.length < qCount) {
            for (var pi = 0; pi < pool.length && chosen.length < qCount; pi++) {
              var cq = pool[pi], ckk = cq.id || cq.stem;
              if (used[ckk]) continue;
              used[ckk] = true; chosen.push(cq);
            }
          }
          return { list: chosen };
        }

        var nowIso = new Date().toISOString();
        var pairId = 'pg_' + nowIso.replace(/\D/g, '').slice(2, 14) + rand(3);
        function materialize(listInfo, label) {
          var lst = listInfo.list;
          var scores = offScoreNormalize(lst.length, totalScore);
          var items = lst.map(function (q, i) {
            var key = q.id || ('w:' + q.stem.slice(0, 30));
            return {
              number: i + 1, key: key, bankId: q.bankId || (q._wrong ? null : q.id), wrongId: q._wrong ? q.id : null,
              type: q.type, typeLabel: q.typeLabel || QB_TYPE_LABELS[q.type] || '题目',
              stem: q.stem, options: (q.options || []).slice(), score: scores[i],
              category: q.category, subcategory: q.subcategory, difficulty: q.difficulty,
              answerIndex: q.answerIndex, answerIndices: q.answerIndices, answerText: q.answerText, analysis: q.analysis || ''
            };
          });
          var subCount = {};
          items.forEach(function (it) { subCount[it.subcategory] = (subCount[it.subcategory] || 0) + 1; });
          var subDist = Object.keys(subCount).map(function (k) { return { subcategory: k, count: subCount[k] }; });
          return {
            paperId: 'pap_' + rand(10), userId: offUid(), title: body.title || ((body.category || '综合') + '课堂测验卷'),
            groupLabel: label, pairGroupId: parallel ? pairId : null,
            config: { questionCount: qCount, totalScore: totalScore, parallel: parallel, originFilter: originFilter, category: body.category || null, seed: body.seed != null ? Number(body.seed) : null },
            totalScore: totalScore, questionCount: items.length, items: items,
            overlapWithPair: 0, overlapRate: 0, subDistribution: subDist,
            classId: null, classTaskId: null, createdAt: nowIso, warnings: []
          };
        }
        var pa = materialize(pickSet(null), parallel ? 'A' : '');
        var papers = [pa], warnings = [];
        if (parallel) {
          var usedMap = {};
          pa.items.forEach(function (it) { usedMap[it.key] = true; });
          var pb = materialize(pickSet(usedMap), 'B');
          var bKeys = pb.items.map(function (it) { return it.key; });
          var overlap = bKeys.filter(function (k) { return !!usedMap[k]; }).length;
          pb.overlapWithPair = overlap;
          pb.overlapRate = pb.items.length ? Math.round((overlap / pb.items.length) * 1000) / 10 : 0;
          pa.overlapWithPair = overlap; pa.overlapRate = pb.overlapRate;
          if (overlap > 0) pb.warnings.push('题库该分类下剩余题量不足，B 卷有 ' + overlap + ' 题与 A 卷重合（已如实标注）');
          papers.push(pb);
        }
        papers.forEach(function (p) { warnings = warnings.concat(p.warnings || []); });
        var store = off.get('papers', []);
        papers.forEach(function (p) { store.unshift(p); });
        off.set('papers', store.slice(0, 80));
        return Promise.resolve({ papers: papers.map(function (p) { return offPaperView(p, true); }), warnings: warnings, parallel: parallel, pairGroupId: parallel ? pairId : null });
      });
    }
    return request('/api/v1/papers/assemble', jsonOpts('POST', body), 45000);
  }
  function listPapers(limit) {
    if (isOffline()) {
      var items = off.get('papers', []).slice(0, limit || 30).map(function (p) {
        var v = offPaperView(p, false); delete v.items; return v;
      });
      return Promise.resolve({ total: items.length, items: items });
    }
    return request('/api/v1/papers?limit=' + (limit || 30), { method: 'GET' }, 15000);
  }
  function getPaper(paperId, withAnswers) {
    if (isOffline()) {
      var p = offFindMine(off.get('papers', []), 'paperId', paperId);
      if (!p) return Promise.reject(httpErr(404, 'PAPER_NOT_FOUND', '试卷不存在'));
      return Promise.resolve(offPaperView(p, !!withAnswers));
    }
    return request('/api/v1/papers/' + enc(paperId) + (withAnswers ? '?withAnswers=true' : ''), { method: 'GET' }, 15000);
  }
  function startPaperQuiz(paperId) {
    if (isOffline()) {
      return getPaper(paperId, true).then(function (p) {
        var qs = (p.items || []).map(function (it, i) {
          return {
            id: 'q_' + String(i + 1).padStart(2, '0'), type: it.type, stem: it.stem, options: it.options,
            answerIndex: it.answerIndex, answerIndices: it.answerIndices, answerText: it.answerText,
            analysis: it.analysis || '', category: it.category, subcategory: it.subcategory, difficulty: it.difficulty,
            points: it.score, origin: 'paper', sourceOrigin: 'paper', bankQuestionId: it.bankId || null, paperItemNo: it.number
          };
        });
        var quiz = {
          quizId: 'qz_pap_' + Date.now().toString(36), lessonId: 'assessment', paperId: paperId,
          kind: 'assessment', mode: 'paper', provider: 'exam-paper', createdAt: new Date().toISOString(),
          total: qs.length, totalPoints: p.totalScore, title: p.title, paperTitle: p.title, questions: qs
        };
        var store = off.get('quizStore', {}); store[quiz.quizId] = quiz; off.set('quizStore', store);
        var pub = Object.assign({}, quiz, { questions: qs.map(function (q, qi) {
          var c = offSanitizeQ(q, qi);
          c.points = q.points; c.paperItemNo = q.paperItemNo;
          return c;
        }) });
        return Promise.resolve(pub);
      });
    }
    return request('/api/v1/papers/' + enc(paperId) + '/start', jsonOpts('POST', {}), 20000);
  }
  function openPaperPrintWindow(paperId, withAnswers) {
    var win = window.open('about:blank', '_blank');
    function writeHtml(html) {
      if (!win) { CLUI.toast('浏览器拦截了打印窗口，请允许本站弹窗后重试', 'error'); return; }
      win.document.open(); win.document.write(html); win.document.close();
    }
    if (win) {
      win.document.open();
      win.document.write('<!DOCTYPE html><html><head><meta charset="utf-8"><title>正在准备试卷…</title></head><body style="font-family:sans-serif;padding:32px;color:#334155">正在生成 A4 打印试卷，请稍候…</body></html>');
      win.document.close();
    }
    if (isOffline()) {
      return getPaper(paperId, true).then(function (p) {
        writeHtml(offBuildPaperHtml(p, !!withAnswers));
        return true;
      }).catch(function (e) {
        if (win) win.close();
        throw e;
      });
    }
    return requestText('/api/v1/papers/' + enc(paperId) + '/print?answers=' + (withAnswers ? '1' : '0'), 30000).then(function (html) {
      writeHtml(html); return true;
    }).catch(function (e) {
      if (win) win.close();
      throw e;
    });
  }
  function publishPaperToClass(paperId, payload) {
    if (typeof payload === 'string') payload = { classId: payload };
    payload = payload || {};
    if (isOffline()) return Promise.reject(offlineFeatureErr('离线演示模式无法把试卷发布为班级任务：请连接后端服务并登录教师/班级创建者账号后再发布。'));
    return request('/api/v1/papers/' + enc(paperId) + '/publish', jsonOpts('POST', payload), 20000);
  }

  /* ---------- 7. 学伴对话持久化与笔记资产化 ---------- */
  function getChatHistory(lessonId, limit) {
    if (isOffline()) {
      var all = off.get('chatHist.' + lessonId, []);
      var items = all.slice(-(limit || 50));
      return Promise.resolve({ lessonId: lessonId, count: items.length, items: items });
    }
    return request('/api/v1/lessons/' + enc(lessonId) + '/chat/history?limit=' + (limit || 50), { method: 'GET' }, 15000);
  }
  function clearChatHistory(lessonId) {
    if (isOffline()) { off.set('chatHist.' + lessonId, []); return Promise.resolve(null); }
    return request('/api/v1/lessons/' + enc(lessonId) + '/chat/history', { method: 'DELETE' }, 15000);
  }
  function offNoteView(r) { return JSON.parse(JSON.stringify(r)); }
  function offMakeDigestMarkdown(turns, lessonTitle) {
    var lines = ['# ' + (lessonTitle || '课堂问答') + ' · 问答沉淀', '', '> 由课镜问答学伴对话整理沉淀，回答均围绕课堂原句展开。', ''];
    var qn = 0;
    for (var i = 0; i < turns.length; i++) {
      if (turns[i].role !== 'user') continue;
      qn++;
      var a = turns[i + 1] && turns[i + 1].role === 'assistant' ? turns[i + 1] : null;
      lines.push('## Q' + qn + '：' + turns[i].content, '');
      if (a) lines.push(a.content, '');
      var cits = (a && a.citationDetails) || [];
      if (cits.length) {
        lines.push('**课堂原句依据**：');
        cits.forEach(function (c) {
          var sec = Math.floor((c.startMs || 0) / 1000), mm = String(Math.floor(sec / 60)).padStart(2, '0'), ss = String(sec % 60).padStart(2, '0');
          lines.push('- `[' + mm + ':' + ss + ']` ' + (c.text || c.sentenceId || ''));
        });
      }
      lines.push('');
    }
    return lines.join('\n');
  }
  function saveChatAsNote(lessonId, body) {
    body = body || {};
    if (isOffline()) {
      var hist = off.get('chatHist.' + lessonId, []);
      if (!hist.length) return Promise.reject(httpErr(422, 'CHAT_EMPTY', '当前课时还没有可沉淀的问答对话，请先与学伴对话后再沉淀'));
      var lastN = Math.max(2, Math.min(30, body.turns || 8));
      var slice = hist.slice(-lastN);
      var title = body.title || ('课堂问答沉淀 · ' + new Date().toLocaleDateString('zh-CN'));
      var content = offMakeDigestMarkdown(slice, title);
      var nowIso = new Date().toISOString();
      var id = 'un_' + rand(10);
      var note = {
        noteId: id, id: id, userId: offUid(), title: title, contentMd: content,
        noteKind: 'chat-digest', kindLabel: '问答沉淀', lessonId: lessonId, wrongId: null,
        category: '学习笔记', subcategory: '课堂问答', tags: ['学伴问答', '课堂沉淀'], resourceId: null,
        status: 'draft', createdAt: nowIso, updatedAt: nowIso
      };
      var arr = off.get('userNotes', []); arr.unshift(note); off.set('userNotes', arr);
      return Promise.resolve(offNoteView(note));
    }
    return request('/api/v1/lessons/' + enc(lessonId) + '/chat/save-note', jsonOpts('POST', body), 30000);
  }
  function listUserNotes(params) {
    params = params || {};
    if (isOffline()) {
      var q = String(params.q || '').trim().toLowerCase();
      var kind = params.noteKind || '', lid = params.lessonId || '';
      var items = off.get('userNotes', []).filter(function (n) {
        if (kind && n.noteKind !== kind) return false;
        if (lid && n.lessonId !== lid) return false;
        if (q && (String(n.title || '').toLowerCase().indexOf(q) < 0 && String(n.contentMd || '').toLowerCase().indexOf(q) < 0)) return false;
        return true;
      });
      return Promise.resolve({ total: items.length, items: items.map(function (n) {
        var v = offNoteView(n); delete v.contentMd; v.excerpt = String(n.contentMd || '').replace(/[#>*`\-]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120); return v;
      }) });
    }
    var qp = [];
    if (params.noteKind) qp.push('noteKind=' + encodeURIComponent(params.noteKind));
    if (params.q) qp.push('q=' + encodeURIComponent(params.q));
    if (params.lessonId) qp.push('lessonId=' + encodeURIComponent(params.lessonId));
    return request('/api/v1/notes' + (qp.length ? '?' + qp.join('&') : ''), { method: 'GET' }, 15000);
  }
  function getUserNote(noteId) {
    if (isOffline()) {
      var n = offFindMine(off.get('userNotes', []), 'noteId', noteId);
      if (!n) return Promise.reject(httpErr(404, 'NOTE_NOT_FOUND', '笔记不存在'));
      return Promise.resolve(offNoteView(n));
    }
    return request('/api/v1/notes/' + enc(noteId), { method: 'GET' }, 15000);
  }
  function createUserNote(body) {
    body = body || {};
    if (isOffline()) {
      if (!String(body.title || '').trim() || !String(body.contentMd || '').trim()) return Promise.reject(httpErr(422, 'NOTE_BAD_INPUT', '笔记标题与正文不能为空'));
      var nowIso = new Date().toISOString();
      var kindMap = { note: '自由笔记', 'wrong-review': '错题复盘', 'chat-digest': '问答沉淀' };
      var nk = body.noteKind || 'note';
      var id = 'un_' + rand(10);
      var note = {
        noteId: id, id: id, userId: offUid(), title: String(body.title).trim().slice(0, 160),
        contentMd: String(body.contentMd), noteKind: nk, kindLabel: kindMap[nk] || '自由笔记',
        lessonId: body.lessonId || null, wrongId: body.wrongId || null,
        category: body.category || '综合笔记', subcategory: body.subcategory || '', tags: body.tags || [],
        resourceId: null, status: 'draft', createdAt: nowIso, updatedAt: nowIso
      };
      var arr = off.get('userNotes', []); arr.unshift(note); off.set('userNotes', arr);
      return Promise.resolve(offNoteView(note));
    }
    return request('/api/v1/notes', jsonOpts('POST', body), 15000);
  }
  function updateUserNote(noteId, patch) {
    if (isOffline()) {
      var arr = off.get('userNotes', []), n = offFindMine(arr, 'noteId', noteId);
      if (!n) return Promise.reject(httpErr(404, 'NOTE_NOT_FOUND', '笔记不存在'));
      ['title', 'contentMd', 'category', 'subcategory', 'tags'].forEach(function (k) {
        if (patch && patch[k] !== undefined && patch[k] !== null) n[k] = patch[k];
      });
      n.updatedAt = new Date().toISOString();
      off.set('userNotes', arr);
      return Promise.resolve(offNoteView(n));
    }
    return request('/api/v1/notes/' + enc(noteId), jsonOpts('PATCH', patch || {}), 15000);
  }
  function deleteUserNote(noteId) {
    if (isOffline()) {
      off.set('userNotes', off.get('userNotes', []).filter(function (n) { return n.noteId !== noteId; }));
      return Promise.resolve(null);
    }
    return request('/api/v1/notes/' + enc(noteId), { method: 'DELETE' }, 15000);
  }
  function offBuildWrongNote(w, aiTip) {
    var sec = w.sourceStartMs != null ? Math.floor(w.sourceStartMs / 1000) : null;
    var tc = sec != null ? String(Math.floor(sec / 60)).padStart(2, '0') + ':' + String(sec % 60).padStart(2, '0') : '';
    var optsMd = (w.options || []).length ? w.options.map(function (o, i) { return '- ' + 'ABCDEFGH'[i] + '．' + o; }).join('\n') + '\n\n' : '';
    var lines = [
      '# 错题复盘：' + String(w.stem || '').slice(0, 60), '',
      '> 自动生成自课镜错题本 · 重要度 ' + '★'.repeat(w.stars || 0) + '（' + (w.stars || 0) + '/5） · 掌握状态 ' +
      ({ new: '待复习', learning: '复习中', mastered: '已掌握' }[w.masteryState || 'new'] || '待复习') +
      '（掌握概率 ' + Math.round((w.masteryProb || 0) * 100) + '%）', '',
      '## 一、原题与选项', '', w.stem || '', '', optsMd + '## 二、我的作答 vs 标准答案', '',
      '- **我的作答**：' + (w.myAnswerLabel || '（未记录）'), '- **标准答案**：' + (w.answerLabel || w.answerText || '见解析'), '',
      '## 三、解析与考点', '', w.analysis || '（本题暂无文字解析，建议结合关联资料复习。）', ''
    ];
    if (w.lessonId) {
      lines.push('## 四、课堂原句出处', '');
      lines.push('> 课堂时间点：' + (tc || '00:00') + '（课时 ' + w.lessonId + '）' + (w.sourcePageNo ? ' · 课件第 ' + w.sourcePageNo + ' 页' : ''), '');
    }
    lines.push('## 五、错因复盘自检三问', '',
      '1. 我错在概念混淆、审题漏条件，还是公式/步骤记错？',
      '2. 这道题的题干里哪一个关键词决定了答案方向？',
      '3. 下次见到同类题，我先用哪一步检验排除错误选项？', '');
    if (aiTip) {
      lines.push('## 六、错因提示（本地规则生成）', '',
        '围绕「' + (w.subcategory || w.category || '本知识点') + '」对比「我的作答」与「标准答案」的差异：先回到课堂原句核对老师给出的定义前提，再用排除法逐项验证干扰项。', '');
    }
    return lines.join('\n');
  }
  function createNoteFromWrong(wrongId, payload) {
    payload = payload || {};
    if (isOffline()) {
      return Promise.resolve(qbOfflineGetWrong(wrongId)).then(function (w) {
        var md = offBuildWrongNote(w, payload.aiTip !== false);
        var arr = off.get('userNotes', []);
        var exist = null;
        arr.forEach(function (n) { if (n.noteKind === 'wrong-review' && n.wrongId === wrongId && !exist) exist = n; });
        var nowIso = new Date().toISOString();
        var title = '错题复盘 · ' + String(w.stem || '').slice(0, 36);
        if (exist) {
          exist.contentMd = md; exist.title = title; exist.updatedAt = nowIso;
          var out0 = offNoteView(exist); out0.updatedExisting = true; return out0;
        }
        var id = 'un_' + rand(10);
        var note = {
          noteId: id, id: id, userId: offUid(), title: title, contentMd: md,
          noteKind: 'wrong-review', kindLabel: '错题复盘', lessonId: w.lessonId || null, wrongId: wrongId,
          category: w.category || '软件测试', subcategory: w.subcategory || '', tags: [w.category || '错题复盘', w.subcategory || ''].filter(Boolean),
          resourceId: null, status: 'draft', createdAt: nowIso, updatedAt: nowIso
        };
        arr.unshift(note); off.set('userNotes', arr);
        var out = offNoteView(note); out.updatedExisting = false; return out;
      });
    }
    return request('/api/v1/notes/from-wrong/' + enc(wrongId), jsonOpts('POST', payload || {}), 60000);
  }
  function publishUserNote(noteId, body) {
    if (typeof body === 'boolean') body = { publishPublic: body };
    body = body || { publishPublic: true };
    var pubFlag = body.publishPublic !== false;
    if (isOffline()) {
      if (pubFlag) return Promise.reject(offlinePublicErr('离线演示模式下无法发布到公共资源库：请连接后端服务后发布，或先选择「存入我的资料」。'));
      return getUserNote(noteId).then(function (n) {
        return offSaveMyResource(n.resourceId || ('res_note_' + offHashStr(noteId)), n.title, n.contentMd, false).then(function (resObj) {
          var arr = off.get('userNotes', []), cur = offFindMine(arr, 'noteId', noteId);
          cur.resourceId = resObj.id; cur.status = 'private'; cur.updatedAt = new Date().toISOString();
          off.set('userNotes', arr);
          return { noteId: noteId, resourceId: resObj.id, status: 'private', note: offNoteView(cur), resource: resObj, message: '已保存 Markdown 文件到本机「我的资料」' };
        });
      });
    }
    return request('/api/v1/notes/' + enc(noteId) + '/publish',
      jsonOpts('POST', { publishPublic: pubFlag }), 30000);
  }
  function unpublishUserNote(noteId) {
    if (isOffline()) {
      var arr = off.get('userNotes', []), cur = offFindMine(arr, 'noteId', noteId);
      if (!cur) return Promise.reject(httpErr(404, 'NOTE_NOT_FOUND', '笔记不存在'));
      cur.status = cur.resourceId ? 'private' : 'draft'; cur.updatedAt = new Date().toISOString();
      off.set('userNotes', arr);
      return Promise.resolve({ noteId: noteId, status: 'private', message: '已撤回发布（保留在我的资料）' });
    }
    return request('/api/v1/notes/' + enc(noteId) + '/unpublish', jsonOpts('POST', {}), 20000);
  }
  function getWrongSource(wrongId) {
    if (isOffline()) {
      return Promise.resolve(qbOfflineGetWrong(wrongId)).then(function (w) {
        if (!w.lessonId) return { wrongId: wrongId, hasSource: false, lessonId: null, sentenceId: null, pageNo: null, startMs: null, endMs: null, text: '', title: '', frameUrl: null, lessonUrl: null, message: '该错题来自题库练习或手动录入，未关联具体课堂视频。' };
        return offlineResult(w.lessonId).then(function (r) {
          var s = (r.sentences || []).filter(function (x) { return x.id === w.sourceSentenceId; })[0];
          if (!s && w.sourceStartMs != null) {
            var best = null, bd = 1e18;
            (r.sentences || []).forEach(function (x) { var d = Math.abs((x.startMs || 0) - w.sourceStartMs); if (d < bd) { bd = d; best = x; } });
            s = best;
          }
          var startMs = (s && s.startMs) != null ? s.startMs : (w.sourceStartMs || 0);
          return {
            wrongId: wrongId, hasSource: !!s || w.sourceStartMs != null, lessonId: w.lessonId,
            sentenceId: (s && s.id) || w.sourceSentenceId || null, pageNo: (s && s.pageNo) || w.sourcePageNo || null,
            startMs: startMs, endMs: s ? s.endMs : null,
            text: s ? s.text : '（本地课时原句暂未匹配，可跳转到时间点回听）',
            title: (metaGet(w.lessonId) && metaGet(w.lessonId).title) || '关联课堂',
            frameUrl: null, lessonUrl: 'lesson.html?lessonId=' + enc(w.lessonId) + '&seekMs=' + startMs,
            message: ''
          };
        });
      });
    }
    return request('/api/v1/assessment/wrong-questions/' + enc(wrongId) + '/source', { method: 'GET' }, 15000);
  }

  window.CLApi = {
    state: state,
    LOW_CONFIDENCE: LOW_CONFIDENCE,
    JOB_STAGE_TEXT: JOB_STAGE_TEXT,
    DEFAULT_BASE: DEFAULT_BASE,
    isOffline: isOffline,
    setBase: setBase,
    setForceOffline: setForceOffline,
    probe: probe,
    getLessonResult: getLessonResult,
    uploadAsset: uploadAsset,
    createJob: createJob,
    getJob: getJob,
    rememberJob: rememberJob,
    postMarks: postMarks,
    patchCorrections: patchCorrections,
    getCourseStats: getCourseStats,
    deleteServerAudio: deleteServerAudio,
    metaList: metaList,
    metaGet: metaGet,
    metaUpsert: metaUpsert,
    metaRemove: metaRemove,
    // 学习闭环（v0.3.0-draft）
    getProfile: getProfile,
    putProfile: putProfile,
    checkin: checkin,
    getCheckinDates: getCheckinDates,
    listCourses: listCourses,
    createCourse: createCourse,
    listLessons: listLessons,
    demoLessonIds: demoLessonIds,
    explain: explain,
    cachedExplanations: cachedExplanations,
    getResources: getResources,
    // 资源库 v2（2026-12-22）：我的资料 / AI 归类 / 上传发布
    uploadResource: uploadResource,
    updateResource: updateResource,
    publishResource: publishResource,
    withdrawResource: withdrawResource,
    deleteResource: deleteResource,
    getLocalResourceFile: getLocalResourceFile,
    resourceTaxonomy: RES_ALL_DOMAINS,
    resourceClassify: resClassify,
    createQuiz: createQuiz,
    submitAnswers: submitAnswers,
    getQuizHistory: getQuizHistory,
    getPlan: getPlan,
    createPlan: createPlan,
    patchPlanItem: patchPlanItem,
    planTest: planTest,
    // AI 无处不在 v1（2026-12-22）
    getLessonBrief: getLessonBrief,
    // AI 无处不在 v2（2026-12-22）：逐页学习笔记（知识点/讲解/要点）
    getStudyNotes: getStudyNotes,
    askLessonAI: askLessonAI,
    getQuizHint: getQuizHint,
    recommendResources: recommendResources,
    getHomeBrief: getHomeBrief,
    localStats: localStats,
    dailyState: dailyState,
    // 视频 → PPT / 语音要点 PPT（v0.4.0-draft）
    createDeck: createDeck,
    getDeck: getDeck,
    listDecks: listDecks,
    DECK_MODE_TEXT: DECK_MODE_TEXT,
    // 测评中心 v1（2026-12-22）：题库 / 组卷 / 错题本 / AI 搜题
    getAssessmentOverview: getAssessmentOverview,
    createAssessmentPractice: createAssessmentPractice,
    listWrongQuestions: listWrongQuestions,
    createWrongQuestion: createWrongQuestion,
    getWrongQuestion: getWrongQuestion,
    updateWrongQuestion: updateWrongQuestion,
    deleteWrongQuestion: deleteWrongQuestion,
    getWrongResources: getWrongResources,
    getQuestionResources: getQuestionResources,
    assessmentSearch: assessmentSearch,
    assessmentOcr: assessmentOcr,
    assessmentCategories: QB_CATEGORIES,
    // v0.7.0-draft：账号 / 个性化推荐 / 班级组织
    getToken: getToken,
    authState: authState,
    authRegister: authRegister,
    authLogin: authLogin,
    authLogout: authLogout,
    authMe: authMe,
    updateAuthProfile: updateAuthProfile,
    changePassword: changePassword,
    getAuthOptions: getAuthOptions,
    getRecommendations: getRecommendations,
    getRecommendationExplain: getRecommendationExplain,
    listClasses: listClasses,
    createClass: createClass,
    joinClass: joinClass,
    getClass: getClass,
    updateClass: updateClass,
    deleteClass: deleteClass,
    leaveClass: leaveClass,
    getClassMembers: getClassMembers,
    removeClassMember: removeClassMember,
    listClassResources: listClassResources,
    addClassResource: addClassResource,
    deleteClassResource: deleteClassResource,
    listClassAnnouncements: listClassAnnouncements,
    createClassAnnouncement: createClassAnnouncement,
    deleteClassAnnouncement: deleteClassAnnouncement,
    listClassTasks: listClassTasks,
    createClassTask: createClassTask,
    completeClassTask: completeClassTask,
    deleteClassTask: deleteClassTask,
    getClassTaskSubmissions: getClassTaskSubmissions,
    getClassOverview: getClassOverview,
    getQuizResult: getQuizResult, regradeQuizItem: regradeQuizItem,
    getLearningPack: getLearningPack, syncLearningPack: syncLearningPack,
    listFlashcards: listFlashcards, generateFlashcards: generateFlashcards,
    reviewFlashcard: reviewFlashcard, deleteFlashcard: deleteFlashcard,
    listDueFlashcards: listDueFlashcards, getTodayReview: getTodayReview,
    getLessonAudit: getLessonAudit, downloadAuditReport: downloadAuditReport,
    generateVariants: generateVariants, listVariants: listVariants,
    confirmVariant: confirmVariant, startVariantPractice: startVariantPractice,
    importBankQuestions: importBankQuestions, confirmBankQuestion: confirmBankQuestion,
    assemblePapers: assemblePapers, listPapers: listPapers, getPaper: getPaper,
    startPaperQuiz: startPaperQuiz, openPaperPrintWindow: openPaperPrintWindow, publishPaperToClass: publishPaperToClass,
    getChatHistory: getChatHistory, clearChatHistory: clearChatHistory, saveChatAsNote: saveChatAsNote,
    listUserNotes: listUserNotes, getUserNote: getUserNote, createUserNote: createUserNote,
    updateUserNote: updateUserNote, deleteUserNote: deleteUserNote, createNoteFromWrong: createNoteFromWrong,
    publishUserNote: publishUserNote, unpublishUserNote: unpublishUserNote, getWrongSource: getWrongSource,
    _off: off // 供 e2e 断言本地模拟存储
  };
})();
