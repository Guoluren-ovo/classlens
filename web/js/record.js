/* 课镜 ClassLens · 录音页逻辑
 * 状态机：idle → recording → review → uploading → done / failed
 * 疑点锚：录音中点"这里没听懂"，atMs=当前录音毫秒（相对音频起点）。
 * 上传：先存 IndexedDB，再 POST /uploads → POST /marks → POST /jobs → 每 2s 轮询 /jobs/{id}。
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  CLUI.initBanner();

  var MAX_UPLOAD = 200 * 1048576; // 契约 413：200MB
  var MAX_VIDEO = 500 * 1048576;  // 契约 v0.4.0-draft：视频 500MB
  var lessonId = CLUI.qs('lessonId') || genLessonId();
  $('lesson-id-label').textContent = lessonId;

  function genLessonId() {
    var d = new Date();
    function p(n) { return String(n).padStart(2, '0'); }
    return 'les_' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '_' + String(Math.floor(Math.random() * 900) + 100);
  }

  var state = 'idle';
  var source = null;           // mic | import | demo | import-video
  var isVideo = false;         // v0.4.0-draft：视频课时走 video2lesson
  var recorder = null, chunks = [], micStream = null;
  var startTs = 0, timerId = null, elapsedMs = 0;
  var blob = null, blobName = '', durationMs = null, previewUrl = null;
  var marks = [];
  var slidesFile = null;
  var pollTimer = null;

  /* ---------- 课件选择 ---------- */
  $('slides-file').addEventListener('change', function (e) {
    slidesFile = e.target.files[0] || null;
    $('slides-name').textContent = slidesFile ? ('已选课件：' + slidesFile.name + '（' + CLUI.fmtSize(slidesFile.size) + '）') : '';
  });

  /* ---------- 计时与疑点锚 ---------- */
  function startTimer() {
    startTs = Date.now();
    timerId = setInterval(function () {
      elapsedMs = Date.now() - startTs;
      $('rec-timer').textContent = CLUI.fmtMs(elapsedMs);
    }, 250);
  }
  function stopTimer() {
    if (timerId) clearInterval(timerId);
    timerId = null;
    elapsedMs = Date.now() - startTs;
    $('rec-timer').textContent = CLUI.fmtMs(elapsedMs);
  }
  function renderAnchors() {
    $('anchor-count').textContent = String(marks.length);
    var list = $('anchor-list');
    list.innerHTML = '';
    marks.forEach(function (m, i) {
      list.appendChild(CLUI.el('span', { class: 'anchor-chip', 'data-at-ms': m.atMs }, [
        CLUI.el('span', { text: '🚩 ' + CLUI.fmtMs(m.atMs) + (m.note ? ' · ' + m.note : '') }),
        CLUI.el('button', {
          'aria-label': '删除该疑点锚', text: '×',
          onclick: function () { marks.splice(i, 1); renderAnchors(); }
        })
      ]));
    });
  }
  $('doubt-btn').addEventListener('click', function () {
    if (state !== 'recording') return;
    var atMs = Date.now() - startTs;
    var note = $('doubt-note').value.trim();
    marks.push({ atMs: atMs, note: note || undefined });
    $('doubt-note').value = '';
    renderAnchors();
    var btn = $('doubt-btn');
    btn.classList.remove('flash');
    void btn.offsetWidth; // 重启动画
    btn.classList.add('flash');
  });

  function setRecordingUI(on, label) {
    $('record-btn').textContent = label;
    $('record-btn').classList.toggle('recording', on);
    $('rec-dot').classList.toggle('live', on);
    $('doubt-btn').disabled = !on;
    $('doubt-note').disabled = !on;
    $('import-audio-btn').disabled = on;
    $('import-video-btn').disabled = on;
    $('demo-audio-btn').disabled = on;
    $('audio-file-input').disabled = on;
    $('video-file-input').disabled = on;
  }

  /* ---------- 真实录音 ---------- */
  function pickMime() {
    if (!window.MediaRecorder) return null;
    var cands = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
    for (var i = 0; i < cands.length; i++) {
      if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(cands[i])) return cands[i];
    }
    return '';
  }

  $('record-btn').addEventListener('click', function () {
    if (state === 'idle') startMicRecording();
    else if (state === 'recording') stopRecording();
  });

  function startMicRecording() {
    var mime = pickMime();
    if (mime === null || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showMicWarning('当前浏览器不支持录音（MediaRecorder / getUserMedia 不可用）。可导入音频文件，或使用演示音频体验完整流程。');
      return;
    }
    $('rec-status').textContent = '正在请求麦克风权限…';
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      micStream = stream;
      chunks = [];
      recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      recorder.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
      recorder.onstop = function () {
        var type = recorder.mimeType || mime || 'audio/webm';
        var b = new Blob(chunks, { type: type });
        cleanupMic();
        enterReview(b, 'mic', elapsedMs, lessonId + '.webm');
      };
      recorder.start(1000);
      state = 'recording'; source = 'mic';
      $('mic-warning').classList.add('hidden');
      $('rec-status').textContent = '录音中 · 没听懂就点下方大按钮';
      setRecordingUI(true, '停止录音');
      startTimer();
    }).catch(function (err) {
      var why = err && err.name === 'NotAllowedError' ? '麦克风权限被拒绝'
        : err && err.name === 'NotFoundError' ? '未检测到麦克风设备'
        : '无法访问麦克风（' + (err && err.message ? err.message : err) + '）';
      showMicWarning(why + '。降级方案：① 导入已有音频文件；② 使用演示音频（本地合成提示音）体验完整流程。');
      $('rec-status').textContent = '选择录音、导入音频/视频或使用演示音频';
    });
  }
  function showMicWarning(msg) {
    var w = $('mic-warning');
    w.textContent = msg;
    w.classList.remove('hidden');
  }
  function cleanupMic() {
    if (micStream) { micStream.getTracks().forEach(function (t) { t.stop(); }); micStream = null; }
    recorder = null;
  }

  function stopRecording() {
    stopTimer();
    if (source === 'mic' && recorder && recorder.state !== 'inactive') {
      recorder.stop(); // onstop 里进入 review
      state = 'stopping';
      setRecordingUI(false, '开始录音');
      $('rec-status').textContent = '正在保存录音…';
    } else if (source === 'demo') {
      enterReview(blob, 'demo', 1260000, lessonId + '.demo.wav');
    }
  }

  /* ---------- 演示音频 ---------- */
  $('demo-audio-btn').addEventListener('click', function () {
    if (state !== 'idle') return;
    $('demo-audio-btn').disabled = true;
    $('rec-status').textContent = '正在生成演示音频（约 20MB，请稍候）…';
    setTimeout(function () {
      try {
        blob = CLDemo.makeDemoWav();
        blobName = lessonId + '.demo.wav';
        durationMs = 1260000;
        source = 'demo';
        state = 'recording';
        $('demo-notice').classList.remove('hidden');
        $('rec-status').textContent = '演示录音中 · 音频为合成提示音，可点"这里没听懂"记锚';
        setRecordingUI(true, '停止（演示）');
        startTimer();
      } catch (e) {
        $('rec-status').textContent = '演示音频生成失败：' + e.message;
        $('demo-audio-btn').disabled = false;
      }
    }, 30);
  });

  /* ---------- 导入音频 ---------- */
  $('import-audio-btn').addEventListener('click', function () {
    if (state === 'idle') $('audio-file-input').click();
  });
  $('audio-file-input').addEventListener('change', function (e) {
    var f = e.target.files[0];
    if (!f) return;
    if (f.size > MAX_UPLOAD) { CLUI.toast('文件超过契约上限 200MB', 'err'); return; }
    var okType = /^audio\//.test(f.type) || /\.(mp3|wav|m4a|webm|ogg|flac|aac)$/i.test(f.name);
    if (!okType) { CLUI.toast('仅支持音频文件（mp3 / wav / m4a / webm 等）', 'err'); return; }
    // 读取时长（部分容器可能读不到，允许为空）
    var url = URL.createObjectURL(f);
    var a = new Audio();
    a.preload = 'metadata';
    var done = function (dur) {
      URL.revokeObjectURL(url);
      enterReview(f, 'import', dur, f.name);
    };
    a.onloadedmetadata = function () { done(isFinite(a.duration) ? Math.round(a.duration * 1000) : null); };
    a.onerror = function () { done(null); };
    a.src = url;
  });

  /* ---------- 导入视频（v0.4.0-draft：video2lesson，转写＋画面帧 OCR） ---------- */
  $('import-video-btn').addEventListener('click', function () {
    if (state === 'idle') $('video-file-input').click();
  });
  $('video-file-input').addEventListener('change', function (e) {
    var f = e.target.files[0];
    if (!f) return;
    if (f.size > MAX_VIDEO) { CLUI.toast('视频超过契约上限 500MB', 'err'); return; }
    var okType = /^video\//.test(f.type) || /\.(mp4|webm|mkv|mov)$/i.test(f.name);
    if (!okType) { CLUI.toast('仅支持视频文件（mp4 / webm / mkv / mov）', 'err'); return; }
    // 读取时长（部分容器可能读不到，允许为空）
    var url = URL.createObjectURL(f);
    var v = document.createElement('video');
    v.preload = 'metadata';
    var done = function (dur) {
      URL.revokeObjectURL(url);
      enterReview(f, 'import-video', dur, f.name);
    };
    v.onloadedmetadata = function () { done(isFinite(v.duration) ? Math.round(v.duration * 1000) : null); };
    v.onerror = function () { done(null); };
    v.src = url;
  });

  /* ---------- review：先存 IndexedDB ---------- */
  function enterReview(b, src, dur, name) {
    state = 'review'; source = src; blob = b; durationMs = dur; blobName = name || (lessonId + '.audio');
    isVideo = src === 'import-video';
    setRecordingUI(false, '开始录音');
    $('record-btn').disabled = true;
    $('rec-status').textContent = '录音结束 · 请确认后上传';
    $('rec-dot').classList.remove('live');
    $('review-info').textContent = '保存本地副本中…';
    $('review-panel').classList.remove('hidden');
    $('upload-btn').disabled = true;

    CLIDB.saveAudio(lessonId, blob, { filename: blobName, durationMs: durationMs }).then(function (rec) {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(blob);
      $('preview-audio').classList.toggle('hidden', isVideo);
      $('preview-video').classList.toggle('hidden', !isVideo);
      $('video-badge').classList.toggle('hidden', !isVideo);
      $('video-retention-note').classList.toggle('hidden', !isVideo);
      $('cloud-consent-line').classList.toggle('hidden', !isVideo);
      if (isVideo) $('preview-video').src = previewUrl;
      else $('preview-audio').src = previewUrl;
      $('review-info').textContent =
        '来源：' + (src === 'mic' ? '麦克风录音' : src === 'import' ? '导入文件 ' + blobName : src === 'import-video' ? '导入视频 ' + blobName : '演示音频（合成提示音）') +
        ' · 时长：' + (durationMs != null ? CLUI.fmtMs(durationMs) : '未知') +
        ' · 大小：' + CLUI.fmtSize(blob.size) +
        ' · 疑点锚：' + marks.length + ' 个' +
        ' · 本地副本已存入 IndexedDB ✓';
      $('upload-btn').disabled = false;
      $('review-panel').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }).catch(function (e) {
      $('review-info').textContent = 'IndexedDB 保存失败：' + e.message + '（仍可上传，但课后回跳将不可用）';
      $('upload-btn').disabled = false;
    });
  }

  $('rerecord-btn').addEventListener('click', function () {
    if (previewUrl) { URL.revokeObjectURL(previewUrl); previewUrl = null; }
    $('preview-audio').removeAttribute('src');
    $('preview-video').removeAttribute('src');
    $('preview-audio').classList.remove('hidden');
    $('preview-video').classList.add('hidden');
    $('video-badge').classList.add('hidden');
    $('video-retention-note').classList.add('hidden');
    $('cloud-consent-line').classList.add('hidden');
    isVideo = false;
    $('review-panel').classList.add('hidden');
    $('record-btn').disabled = false;
    $('demo-audio-btn').disabled = false;
    $('demo-notice').classList.add('hidden');
    marks = []; renderAnchors();
    blob = null; durationMs = null; elapsedMs = 0;
    $('rec-timer').textContent = '00:00';
    $('rec-status').textContent = '选择录音、导入音频/视频或使用演示音频';
    state = 'idle'; source = null;
  });

  /* ---------- 上传 + 建任务 + 轮询 ---------- */
  $('upload-btn').addEventListener('click', startUpload);
  $('retry-btn').addEventListener('click', function () {
    $('error-panel').classList.add('hidden');
    $('progress-panel').classList.add('hidden');
    $('review-panel').classList.remove('hidden');
    state = 'review';
  });

  function setStage(text, statusText) {
    $('job-stage').textContent = text;
    if (statusText != null) $('job-status-text').textContent = statusText;
  }

  function startUpload() {
    if (state !== 'review' || !blob) return;
    state = 'uploading';
    $('review-panel').classList.add('hidden');
    $('error-panel').classList.add('hidden');
    $('progress-panel').classList.remove('hidden');
    $('progress-fill').style.width = '4%';
    setStage('准备上传…', '');

    var title = $('lesson-title').value.trim() || ('课堂录音 ' + new Date().toLocaleDateString('zh-CN'));
    var courseId = $('course-id').value.trim() || undefined;
    CLApi.metaUpsert({
      lessonId: lessonId, title: title, courseId: courseId || null,
      createdAt: new Date().toISOString(), source: source, sourceKind: isVideo ? 'video' : 'audio', durationMs: durationMs
    });

    var mediaKind = isVideo ? 'video' : 'audio';
    var mediaAssetId = null, slidesAssetId = null;
    var mediaFile = new File([blob], blobName, { type: blob.type || (isVideo ? 'video/mp4' : 'audio/webm') });

    Promise.resolve().then(function () {
      if (slidesFile) {
        setStage('上传课件…', 'POST /api/v1/uploads (kind=slides)');
        return CLApi.uploadAsset(lessonId, 'slides', slidesFile).then(function (a) { slidesAssetId = a.assetId; });
      }
    }).then(function () {
      setStage(isVideo ? '上传视频…' : '上传音频…', 'POST /api/v1/uploads (kind=' + mediaKind + ')');
      $('progress-fill').style.width = '18%';
      return CLApi.uploadAsset(lessonId, mediaKind, mediaFile, durationMs);
    }).then(function (a) {
      mediaAssetId = a.assetId;
      if (marks.length) {
        setStage('提交疑点锚…', 'POST /api/v1/lessons/' + lessonId + '/marks');
        return CLApi.postMarks(lessonId, marks.map(function (m) { return { atMs: m.atMs, note: m.note }; }));
      }
    }).then(function () {
      setStage('创建处理任务…', 'POST /api/v1/jobs');
      $('progress-fill').style.width = '30%';
      var req;
      if (isVideo) {
        // v0.4.0-draft：video2lesson（音轨转写＋画面帧 OCR）；consentCloud 由 review 面板勾选（默认勾选=真实模型）
        var consentCloud = !!($('cloud-consent') && $('cloud-consent').checked);
        req = {
          lessonId: lessonId, type: 'video2lesson', videoAssetId: mediaAssetId,
          options: { ocr: true, videoRetention: 'ephemeral', consentCloud: consentCloud }
        };
        if (courseId) req.courseId = courseId;
      } else {
        req = {
          lessonId: lessonId,
          audioAssetId: mediaAssetId,
          options: { language: 'zh', alignThreshold: 0.6, audioRetention: 'ephemeral', allowBacktrack: true, gapThreshold: 0.35 }
        };
        if (courseId) req.courseId = courseId;
        if (slidesAssetId) req.slidesAssetId = slidesAssetId;
      }
      return CLApi.createJob(req);
    }).then(function (job) {
      CLApi.rememberJob(job.jobId, lessonId);
      pollJob(job.jobId);
    }).catch(function (err) {
      if (err && err.status === 409) {
        var existingJobId = err.body && err.body.jobId;
        if (existingJobId) {
          // 契约 v0.2.1：409 响应体带已有 jobId → 直接续接轮询该任务
          state = 'uploading';
          $('progress-panel').classList.remove('hidden');
          CLUI.toast('该课时已有进行中的任务，续接其进度（jobId=' + existingJobId + '）', 'warn', 5000);
          CLApi.rememberJob(existingJobId, lessonId);
          pollJob(existingJobId);
        } else {
          showError('该课时已有进行中的任务（HTTP 409），但响应未携带 jobId（旧版后端；契约 v0.2.1 起为必填），无法续接轮询；请稍后打开课时页查看结果，或更换课时 ID 重试。', true);
        }
      } else {
        showError((err && err.message) || String(err), false);
      }
    });
  }

  function pollJob(jobId) {
    setStage('排队中…', 'GET /api/v1/jobs/' + jobId + '（每 2 秒轮询）');
    var tick = function () {
      CLApi.getJob(jobId).then(function (job) {
        $('progress-fill').style.width = Math.max(4, job.progress || 0) + '%';
        setStage(job.stage || CLApi.JOB_STAGE_TEXT[job.status] || job.status,
          'status=' + job.status + ' progress=' + job.progress + (CLApi.isOffline() ? '（离线模拟）' : ''));
        if (job.status === 'done') {
          finishDone(job);
        } else if (job.status === 'failed') {
          showError('处理失败：' + ((job.error && job.error.message) || '未知错误'), false);
        } else {
          pollTimer = setTimeout(tick, 2000); // 契约：每 2 秒轮询
        }
      }).catch(function (err) {
        showError('查询任务失败：' + ((err && err.message) || err), false);
      });
    };
    tick();
  }

  function finishDone(job) {
    state = 'done';
    $('progress-panel').classList.add('hidden');
    $('done-panel').classList.remove('hidden');
    var r = job.result || {};
    var tr = r.trustReport || {};
    $('done-summary').textContent =
      '课时 ' + lessonId + ' · 转写 ' + (tr.sentenceCount != null ? tr.sentenceCount : (r.sentences || []).length) + ' 句 · 课件页 ' + (r.pages || []).length +
      ' · 疑点 ' + (r.doubts || []).length + ' 个' +
      (r.sourceKind === 'video' ? ' · 视频画面帧 ' + (r.visualPages || []).length + ' 张（可在课时页生成 PPT）' : '') +
      (r.audioPolicy && r.audioPolicy.retention === 'ephemeral' ? ' · 服务端音频已按即焚策略删除，回跳用本地副本' : '') +
      (CLApi.isOffline() ? ' · 以上为离线模拟结果' : '');
    $('open-lesson').href = 'lesson.html?lessonId=' + encodeURIComponent(lessonId);
    CLApi.metaUpsert({ lessonId: lessonId, sentenceCount: tr.sentenceCount != null ? tr.sentenceCount : (r.sentences || []).length });
    $('done-panel').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  function showError(msg, is409) {
    state = 'failed';
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
    $('progress-panel').classList.add('hidden');
    $('error-panel').classList.remove('hidden');
    $('error-text').textContent = msg;
    var link = $('error-lesson-link');
    if (is409) {
      link.href = 'lesson.html?lessonId=' + encodeURIComponent(lessonId);
      link.classList.remove('hidden');
    } else {
      link.classList.add('hidden');
    }
  }

  window.addEventListener('beforeunload', function (e) {
    if (state === 'recording' || state === 'uploading') {
      e.preventDefault();
      e.returnValue = '';
    }
  });
})();
