/* 课镜 ClassLens · 首页逻辑（学习闭环 UI · 设计 §3） */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  CLUI.initBanner();
  CLTopbar.init('home');

  /* ---------- 设置区（保留既有行为） ---------- */
  var baseInput = $('api-base-input');
  baseInput.value = CLApi.state.base;
  $('force-offline').checked = localStorage.getItem('classlens.forceOffline') === '1';

  $('save-base-btn').addEventListener('click', function () {
    CLApi.setBase(baseInput.value);
    CLUI.toast('API 基地址已保存：' + CLApi.state.base, 'ok');
    $('probe-status').textContent = '未检测';
  });
  $('force-offline').addEventListener('change', function (e) {
    CLApi.setForceOffline(e.target.checked);
    CLUI.toast(e.target.checked ? '已开启强制离线演示' : '已关闭强制离线演示', 'warn');
    refreshAll();
  });
  $('probe-btn').addEventListener('click', function () {
    $('probe-status').textContent = '检测中…';
    CLApi.probe().then(function (r) {
      $('probe-status').textContent = r.reachable
        ? '后端可达（' + CLApi.state.base + '，探测响应 HTTP ' + r.status + '）'
        : '后端不可达：' + (r.reason || '网络错误') + '。页面将自动降级离线演示。';
      refreshAll();
    });
  });

  /* ---------- 本地音频清理 ---------- */
  function refreshLocalCount() {
    CLIDB.listKeys().then(function (keys) {
      $('local-audio-count').textContent = '当前存有 ' + keys.length + ' 条音频副本';
    }).catch(function () {
      $('local-audio-count').textContent = 'IndexedDB 不可用';
    });
  }
  $('clear-local-btn').addEventListener('click', function () {
    if (!confirm('确定清空本机全部音频副本？清空后课后回跳需重新导入音频。')) return;
    CLIDB.clearAll().then(function () {
      CLUI.toast('本地音频副本已清空', 'ok');
      refreshLocalCount();
      renderRecent();
    }).catch(function (e) { CLUI.toast('清空失败：' + e.message, 'err'); });
  });

  /* ---------- 分区过滤状态 ---------- */
  var filter = { major: null, grade: null };

  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function dayStr(d) { return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
  function todayStr() { return dayStr(new Date()); }

  /* ---------- chips ---------- */
  function buildChips(container, values, current, onPick) {
    container.innerHTML = '';
    var all = CLUI.el('button', { class: 'chip' + (current == null ? ' active' : ''), text: '全部', onclick: function () { onPick(null); } });
    container.appendChild(all);
    values.forEach(function (v) {
      container.appendChild(CLUI.el('button', {
        class: 'chip' + (current === v ? ' active' : ''), text: v,
        onclick: function () { onPick(v); }
      }));
    });
  }

  function renderChips() {
    return CLApi.listCourses({}).then(function (r) {
      var majors = [], grades = [];
      r.items.forEach(function (c) {
        if (c.major && majors.indexOf(c.major) < 0) majors.push(c.major);
        if (c.grade && grades.indexOf(c.grade) < 0) grades.push(c.grade);
      });
      buildChips($('major-chips'), majors, filter.major, function (v) { filter.major = v; renderChips(); renderCourses(); renderRecent(); });
      buildChips($('grade-chips'), grades, filter.grade, function (v) { filter.grade = v; renderChips(); renderCourses(); renderRecent(); });
    });
  }

  /* ---------- 课程列表 ---------- */
  function renderCourses() {
    return Promise.all([
      CLApi.listCourses({ major: filter.major, grade: filter.grade }),
      CLApi.listLessons({})
    ]).then(function (rs) {
      var r = rs[0], allLessons = rs[1].items || [];
      var list = $('course-list');
      list.innerHTML = '';
      if (!r.items.length) {
        list.appendChild(CLUI.el('div', { class: 'loop-empty', text: '该分区下暂无课程。' }));
        return;
      }
      var THUMB_ICONS = ['📐', '💻', '🧪', '📚'];
      r.items.forEach(function (c, ci) {
        // 诚实口径：课程进度 = 该课程课时学习计划进度均值（mock 无课程级进度字段）
        var ls = allLessons.filter(function (m) { return m.courseId === c.courseId; });
        var planned = ls.filter(function (m) { return m.planProgress != null; });
        var pct = planned.length ? Math.round(planned.reduce(function (a, m) { return a + m.planProgress; }, 0) / planned.length * 100) : 0;
        var status = !planned.length ? '待开始' : (pct >= 100 ? '已掌握' : '进行中');
        var latest = ls[0];
        var chap = (ci % 4) + 1;
        list.appendChild(CLUI.el('div', { class: 'course-row', 'data-course-id': c.courseId }, [
          CLUI.el('div', {
            class: 'course-thumb',
            style: 'background:linear-gradient(135deg,color-mix(in srgb,var(--cl-chap-' + chap + ') 26%,var(--cl-bg-base-subtle)),var(--cl-bg-base-strong));display:grid;place-items:center;font-size:34px',
            'aria-hidden': 'true', text: THUMB_ICONS[ci % 4]
          }),
          CLUI.el('div', { class: 'course-body' }, [
            CLUI.el('div', { class: 'course-title', text: c.title }),
            CLUI.el('div', { class: 'course-meta', text: (c.major || '—') + ' · ' + (c.grade || '—') + ' · ' + (c.lessonCount || 0) + ' 课时' }),
            CLUI.el('div', { class: 'course-progress', title: '学习计划进度（本机聚合）' }, [
              CLUI.el('div', { class: 'course-progress-fill', style: 'width:' + pct + '%' })
            ]),
            CLUI.el('div', { class: 'cap', text: planned.length ? '计划进度 ' + pct + '%' : '尚未生成学习计划' }),
            CLUI.el('div', { class: 'course-foot' }, [
              CLUI.el('span', { class: 'badge' + (pct >= 100 ? ' badge-ok' : ''), text: status }),
              CLUI.el('a', {
                class: 'btn btn-sm',
                href: latest ? 'lesson.html?lessonId=' + encodeURIComponent(latest.lessonId) : 'record.html',
                text: latest ? '继续学习' : '导入课时'
              })
            ])
          ])
        ]));
      });
    });
  }

  /* ---------- 最近学习卡片（实时更新 · 按日期分组 · 一次一块 · 可分开移出/恢复） ---------- */
  var RECENT_HIDDEN_KEY = 'classlens.hiddenRecent';
  var WD = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  var recentState = {
    items: null, demoIds: [], sig: '', ids: null, rendered: false,
    day: null, block: {}, seq: 0, liveAt: null, _bp: null
  };

  function recentHidden() {
    try { return JSON.parse(localStorage.getItem(RECENT_HIDDEN_KEY) || '[]'); } catch (e) { return []; }
  }
  function recentHideSet() { var s = {}; recentHidden().forEach(function (id) { s[id] = true; }); return s; }
  function recentHide(ids) {
    var cur = recentHidden();
    ids.forEach(function (id) { if (cur.indexOf(id) < 0) cur.push(id); });
    try { localStorage.setItem(RECENT_HIDDEN_KEY, JSON.stringify(cur)); } catch (e) { /* 存储不可用时忽略 */ }
  }
  function recentRestoreAll() { try { localStorage.removeItem(RECENT_HIDDEN_KEY); } catch (e) { /* ignore */ } }

  function recentDayKey(m) {
    if (!m.createdAt) return 'unknown';
    var d = new Date(m.createdAt);
    if (isNaN(d.getTime())) return 'unknown';
    return dayStr(d);
  }
  function recentDayInfo(key) {
    if (key === 'unknown') return { short: '日期未知', full: '日期未知' };
    var p = key.split('-');
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    var now = new Date();
    var t0 = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var diff = Math.round((t0 - d) / 86400000);
    var md = (d.getMonth() + 1) + '月' + d.getDate() + '日';
    var mdShort = pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
    var wd = WD[d.getDay()];
    var rel = diff === 0 ? '今天' : diff === 1 ? '昨天' : diff === 2 ? '前天' : null;
    if (rel) return { short: rel + ' ' + mdShort, full: rel + ' · ' + md + ' ' + wd };
    var y = d.getFullYear() !== now.getFullYear() ? d.getFullYear() + '年' : '';
    return { short: mdShort + ' ' + wd, full: y + md + ' · ' + wd };
  }
  /** 一块显示几张：按 #lesson-list 实际可容纳的列数（与 CSS auto-fill minmax(min(220px,100%),1fr) 对齐），1–3 张 */
  function recentBlockSize() {
    var list = $('lesson-list');
    var w = list ? list.clientWidth : 0;
    if (!w) return window.innerWidth < 480 ? 1 : 3;
    var n = Math.floor((w + 12) / (220 + 12));
    return Math.max(1, Math.min(3, n));
  }
  function recentClock(d) {
    function p(n) { return n < 10 ? '0' + n : '' + n; }
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  function updateRecentLive(text, isErr) {
    var el = $('recent-live-text');
    var live = $('recent-live');
    var tail = (!isErr && recentState.liveAt) ? ' · ' + recentClock(recentState.liveAt) : '';
    if (el) el.textContent = text + tail;
    if (live) live.classList.toggle('err', !!isErr);
  }

  function buildRecentCard(m, i, isDemo) {
    var prog = (m.planProgress == null) ? null : m.planProgress;
    var pct = prog == null ? 0 : Math.round(prog * 100);
    var link = CLUI.el('a', {
      class: 'recent-card-link', href: 'lesson.html?lessonId=' + encodeURIComponent(m.lessonId)
    }, [
      CLUI.el('div', { class: 'recent-cover c' + ((i % 4) + 1) }, [
        CLUI.el('span', { class: 'recent-badge' + (isDemo ? '' : ' local'), text: isDemo ? '演示' : '本机' })
      ]),
      CLUI.el('div', { class: 'recent-body' }, [
        CLUI.el('div', { class: 'recent-title', text: m.title || m.lessonId, title: m.title || m.lessonId }),
        CLUI.el('div', { class: 'recent-meta', text: (m.sentenceCount || 0) + ' 句 · ' + (m.doubtUnresolved || 0) + ' 疑点待解' + (m.createdAt ? ' · ' + CLUI.fmtDateTime(m.createdAt) : '') }),
        CLUI.el('div', { class: 'recent-progress' }, [
          CLUI.el('div', { class: 'recent-progress-fill', style: 'width:' + pct + '%' })
        ]),
        CLUI.el('div', { class: 'recent-progress-label', text: prog == null ? '尚未生成学习计划' : '计划进度 ' + pct + '%' })
      ])
    ]);
    var hideBtn = CLUI.el('button', {
      class: 'recent-hide-btn', type: 'button', title: '从最近学习移出（仅本机隐藏，可恢复）',
      'aria-label': '移出 ' + (m.title || m.lessonId)
    }, ['✕']);
    hideBtn.addEventListener('click', function (e) {
      e.preventDefault(); e.stopPropagation();
      recentHide([m.lessonId]);
      CLUI.toast('已移出「' + (m.title || m.lessonId) + '」（仅本机隐藏，可在下方恢复）', 'ok');
      paintRecent();
    });
    return CLUI.el('div', { class: 'recent-card', 'data-lesson-id': m.lessonId }, [link, hideBtn]);
  }

  /** 只重绘 UI：日期分组 tabs ＋ 当前日期组的一块卡片（每块 3 张＝一行） */
  function paintRecent() {
    var items = recentState.items || [];
    var hideSet = recentHideSet();
    var visible = items.filter(function (m) { return !hideSet[m.lessonId]; });
    var hiddenCount = items.length - visible.length;
    var demoMap = {};
    (recentState.demoIds || []).forEach(function (id) { demoMap[id] = true; });

    // 按日期分组（items 已按 createdAt 倒序，组顺序即最近优先）
    var groups = [], byKey = {};
    visible.forEach(function (m) {
      var k = recentDayKey(m);
      if (!byKey[k]) { byKey[k] = { key: k, items: [] }; groups.push(byKey[k]); }
      byKey[k].items.push(m);
    });
    var keys = groups.map(function (g) { return g.key; });
    if (recentState.day == null || keys.indexOf(recentState.day) < 0) {
      var todayK = todayStr();
      recentState.day = keys.indexOf(todayK) >= 0 ? todayK : (keys.length ? keys[0] : null);
    }

    // 日期 tabs（横向滑动；每个日期＝一个独立分组，可分开查看/处理）
    var tabs = $('recent-tabs');
    tabs.innerHTML = '';
    tabs.classList.toggle('hidden', groups.length <= 1);
    groups.forEach(function (g) {
      var info = recentDayInfo(g.key);
      var active = g.key === recentState.day;
      var tab = CLUI.el('button', {
        class: 'chip recent-tab' + (active ? ' active' : ''), type: 'button', role: 'tab',
        'aria-selected': active ? 'true' : 'false', 'data-day': g.key,
        title: info.full + ' · ' + g.items.length + ' 节'
      }, [
        CLUI.el('span', { text: info.short }),
        CLUI.el('span', { class: 'rt-count', text: String(g.items.length) })
      ]);
      tab.addEventListener('click', function () {
        if (recentState.day === g.key) return;
        recentState.day = g.key;
        paintRecent();
        var cur = tabs.querySelector('.recent-tab.active');
        if (cur && cur.scrollIntoView) {
          try { cur.scrollIntoView({ block: 'nearest', inline: 'center', behavior: 'smooth' }); } catch (e) { /* ignore */ }
        }
      });
      tabs.appendChild(tab);
    });

    var group = null;
    groups.forEach(function (g) { if (g.key === recentState.day) group = g; });
    var list = $('lesson-list');
    list.innerHTML = '';
    $('empty-hint').classList.toggle('hidden', items.length > 0);
    $('recent-all-hidden').classList.toggle('hidden', !(items.length > 0 && visible.length === 0));
    $('recent-hidden-bar').classList.toggle('hidden', hiddenCount === 0);
    if (hiddenCount > 0) $('recent-hidden-count').textContent = String(hiddenCount);
    $('recent-group').classList.toggle('hidden', !group);
    if (!group) return;

    // 组内分块：一次只展示一块（默认 3 张＝一行），超出用上一块/下一块
    var size = recentBlockSize();
    var totalBlocks = Math.max(1, Math.ceil(group.items.length / size));
    var b = recentState.block[group.key] || 0;
    if (b >= totalBlocks) b = totalBlocks - 1;
    if (b < 0) b = 0;
    recentState.block[group.key] = b;
    var slice = group.items.slice(b * size, b * size + size);

    var gi = recentDayInfo(group.key);
    var title = $('recent-group-title');
    title.innerHTML = '';
    title.appendChild(CLUI.el('b', { text: gi.full }));
    title.appendChild(CLUI.el('span', {
      class: 'muted',
      text: ' · 共 ' + group.items.length + ' 节 · 显示第 ' + (b * size + 1) + '–' + (b * size + slice.length) + ' 节'
    }));
    slice.forEach(function (m, i) { list.appendChild(buildRecentCard(m, i, !!demoMap[m.lessonId])); });

    var pager = $('recent-pager');
    pager.classList.toggle('hidden', totalBlocks <= 1);
    if (totalBlocks > 1) {
      $('recent-page-info').textContent = '第 ' + (b + 1) + ' / ' + totalBlocks + ' 块（每块 ' + size + ' 节）';
      $('recent-prev').disabled = b <= 0;
      $('recent-next').disabled = b >= totalBlocks - 1;
      $('recent-prev').onclick = function () { recentState.block[group.key] = b - 1; paintRecent(); };
      $('recent-next').onclick = function () { recentState.block[group.key] = b + 1; paintRecent(); };
    }
    $('recent-group-hide').onclick = function () {
      var ids = group.items.map(function (m) { return m.lessonId; });
      recentHide(ids);
      CLUI.toast('已从最近学习移出本组 ' + ids.length + ' 节（仅本机隐藏，可恢复）', 'ok');
      paintRecent();
    };
  }

  /** 拉取课时列表：数据没变不重绘；变了重绘并提示新课时；每次更新「实时更新」时间 */
  function renderRecent(opts) {
    opts = opts || {};
    var seq = ++recentState.seq;
    return Promise.all([
      CLApi.listLessons({ major: filter.major, grade: filter.grade }),
      CLApi.demoLessonIds()
    ]).then(function (rs) {
      if (seq !== recentState.seq) return; // 丢弃过期响应
      var items = rs[0].items || [];
      var demoIds = rs[1] || [];
      var sig = JSON.stringify(items.map(function (m) {
        return [m.lessonId, m.title, m.createdAt, m.sentenceCount, m.doubtUnresolved, m.planProgress];
      }));
      var prevIds = recentState.ids;
      var changed = sig !== recentState.sig;
      recentState.items = items;
      recentState.demoIds = demoIds;
      recentState.sig = sig;
      recentState.ids = {};
      items.forEach(function (m) { recentState.ids[m.lessonId] = true; });
      recentState.liveAt = new Date();
      updateRecentLive(opts.manual ? '已刷新' : '实时更新', false);
      if (!changed && recentState.rendered && !opts.force) return;
      var fresh = (changed && prevIds) ? items.filter(function (m) { return !prevIds[m.lessonId]; }) : [];
      if (fresh.length && recentState.day !== todayStr()) {
        var todayK = todayStr();
        // 有「今天」的新课时 → 自动切到今天这一组，新建后马上能看到
        if (fresh.some(function (m) { return recentDayKey(m) === todayK; })) recentState.day = todayK;
      }
      recentState.rendered = true;
      paintRecent();
      if (fresh.length) {
        CLUI.toast('最近学习已更新：新增 ' + fresh.length + ' 节（' + (fresh[0].title || fresh[0].lessonId) +
          (fresh.length > 1 ? ' 等' : '') + '）', 'ok');
        // 新课时也会影响「继续学习」/统计/课程进度
        renderHero(items);
        renderHome();
        renderCourses();
        renderLeaderboard();
      }
    }).catch(function () {
      if (seq !== recentState.seq) return;
      updateRecentLive('更新失败，稍后自动重试', true);
      if (!recentState.rendered) {
        $('lesson-list').innerHTML = '';
        $('empty-hint').classList.remove('hidden');
      }
    });
  }

  /* ---------- 最近学习 · 实时刷新（轮询 ＋ 切回页面/聚焦 ＋ 跨标签页 ping） ---------- */
  function startRecentLive() {
    recentState._bp = String(recentBlockSize());
    $('recent-refresh-btn').addEventListener('click', function () {
      var btn = $('recent-refresh-btn');
      btn.disabled = true;
      renderRecent({ force: true, manual: true }).then(function () {
        btn.disabled = false;
        CLUI.toast('最近学习已刷新', 'ok');
      }, function () { btn.disabled = false; });
    });
    $('recent-restore-btn').addEventListener('click', function () {
      recentRestoreAll();
      CLUI.toast('已恢复全部被移出的课时', 'ok');
      paintRecent();
    });
    // 每 8 秒自动检查（页面不可见时跳过）
    setInterval(function () {
      if (document.hidden) return;
      renderRecent({ auto: true });
    }, 8000);
    // 切回标签页 / 窗口重新聚焦 → 立即检查
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) renderRecent({ auto: true });
    });
    window.addEventListener('focus', function () { renderRecent({ auto: true }); });
    // 其他标签页新建课时（metaUpsert 写 classlens.lessonsPing）或改了移出名单 → 即时同步
    window.addEventListener('storage', function (e) {
      if (!e.key || e.key.indexOf('classlens.') !== 0) return;
      if (e.key === RECENT_HIDDEN_KEY) { paintRecent(); return; }
      if (e.key === 'classlens.lessonsPing') renderRecent({ auto: true });
    });
    // 窗口宽度变化导致每块张数变化（3 ↔ 2 ↔ 1）→ 只重排当前块
    window.addEventListener('resize', function () {
      var bp = String(recentBlockSize());
      if (bp === recentState._bp) return;
      recentState._bp = bp;
      if (recentState.rendered) paintRecent();
    });
  }

  /* 测验历史已随测评中心迁出到 assessment.html（首页不再渲染旧 #assessment 卡片） */

  /* ---------- 每日任务 / 签到 ---------- */
  var WEEK = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  function renderDaily() {
    return Promise.all([CLApi.getCheckinDates(), CLApi.getProfile(), CLApi.dailyState()]).then(function (rs) {
      var dates = rs[0], profile = rs[1], daily = rs[2];
      var now = new Date();
      var dow = (now.getDay() + 6) % 7; // 0=周一
      var monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - dow);
      var row = $('checkin-row');
      row.innerHTML = '';
      for (var i = 0; i < 7; i++) {
        var d = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
        var ds = dayStr(d);
        var checked = dates.indexOf(ds) >= 0;
        var isToday = ds === todayStr();
        row.appendChild(CLUI.el('div', {
          class: 'checkin-day' + (checked ? ' checked' : '') + (isToday ? ' today' : ''),
          'data-date': ds
        }, [
          CLUI.el('span', { class: 'cd-label', text: WEEK[i] }),
          CLUI.el('span', { class: 'cd-dot', text: checked ? '✓' : '' })
        ]));
      }
      $('checkin-status').textContent = '连续签到 ' + profile.streakDays + ' 天 · ' + (profile.checkedInToday ? '今日已签到' : '今日未签到');
      var btn = $('checkin-btn');
      btn.disabled = !!profile.checkedInToday;
      btn.textContent = profile.checkedInToday ? '今日已签到 ✓' : '今日签到';
      var tasks = [
        { key: 'imported', text: '导入 / 复习一节课' },
        { key: 'resolved', text: '弄懂一个疑点' },
        { key: 'quizPassed', text: '完成一次测验' }
      ];
      var box = $('daily-tasks');
      box.innerHTML = '';
      tasks.forEach(function (t) {
        var done = !!daily[t.key];
        box.appendChild(CLUI.el('div', { class: 'daily-task' + (done ? ' done' : ''), 'data-task': t.key }, [
          CLUI.el('span', { class: 'dt-check', text: done ? '✓' : '' }),
          CLUI.el('span', { class: 'dt-text', text: t.text })
        ]));
      });
    });
  }
  $('checkin-btn').addEventListener('click', function () {
    CLApi.checkin().then(function (p) {
      CLUI.toast('签到成功，连续 ' + p.streakDays + ' 天', 'ok');
      CLTopbar.refresh();
      renderDaily(); renderLeaderboard();
    }).catch(function (e) { CLUI.toast('签到失败：' + e.message, 'err'); });
  });

  /* ---------- 我的学习榜（本机） ---------- */
  function renderLeaderboard() {
    return CLApi.localStats().then(function (s) {
      var rows = [
        ['学习课时', s.lessonCount + ' 节'],
        ['学习时长', Math.round(s.studyMs / 60000) + ' 分钟'],
        ['转写句数', s.sentenceCount + ' 句'],
        ['纠错次数', s.correctionCount + ' 次'],
        ['测验次数', s.quizCount + ' 次'],
        ['测验正确率', s.accuracy == null ? '—' : s.accuracy + '%']
      ];
      var box = $('local-stats');
      box.innerHTML = '';
      rows.forEach(function (r) {
        box.appendChild(CLUI.el('div', { class: 'stat-row' }, [
          CLUI.el('span', { text: r[0] }),
          CLUI.el('span', { class: 'stat-val', text: r[1] })
        ]));
      });
    });
  }

  /* ---------- 汇总刷新 ---------- */
  /* ---------- 首屏 hero / 统计卡 / 双环 / 热力 / streak（渲染层） ----------
   * 诚实口径：mock 无「周分钟/掌握度/热力」字段，按现有字段映射并在 #viz-note 标注：
   * 分钟=本机累计 studyMs；掌握度=测验正确率；热力=课时 createdAt 日期分布。 */
  var SVG_NS = 'http://www.w3.org/2000/svg';
  function svgEl(tag, attrs) {
    var n = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    return n;
  }
  function sparkSVG(vals) {
    var svg = svgEl('svg', { class: 'stat-spark', viewBox: '0 0 100 26', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
    if (!vals.length) return svg;
    var max = Math.max.apply(null, vals.concat([1]));
    var pts = vals.map(function (v, i) {
      var x = vals.length === 1 ? 50 : 4 + 92 * i / (vals.length - 1);
      var y = 23 - 20 * (v / max);
      return x.toFixed(1) + ',' + y.toFixed(1);
    }).join(' ');
    svg.appendChild(svgEl('polyline', { points: pts }));
    return svg;
  }
  function statCard(label, value, note, sparkVals) {
    var card = CLUI.el('div', { class: 'stat-card' }, [
      CLUI.el('div', { class: 'stat-label', text: label }),
      CLUI.el('div', { class: 'stat-value', text: String(value) })
    ]);
    if (sparkVals && sparkVals.length) card.appendChild(sparkSVG(sparkVals));
    card.appendChild(CLUI.el('div', { class: 'stat-note', text: note }));
    return card;
  }

  function renderHero(items) {
    var latest = items[0];
    var link = $('hero-continue-link');
    var sub = $('hero-sub');
    if (latest) {
      link.href = 'lesson.html?lessonId=' + encodeURIComponent(latest.lessonId);
      sub.textContent = '最近学习：' + (latest.title || latest.lessonId) + ' · ' + (latest.sentenceCount || 0) + ' 句 · ' + (latest.doubtUnresolved || 0) + ' 疑点待解';
    } else {
      link.href = 'lesson.html?lessonId=les_20261215_001';
      sub.textContent = '录音 → 对齐 → 笔记 → 疑点 → 解释 / 资源 / 练习 → 计划与结业测试。';
    }
  }

  function renderHome() {
    return Promise.all([
      CLApi.localStats(),
      CLApi.getProfile(),
      CLApi.listLessons({}),
      CLApi.getCourseStats('crs_math2026').catch(function () { return null; })
    ]).then(function (rs) {
      var stats = rs[0], profile = rs[1], items = rs[2].items || [], cs = rs[3];
      renderHero(items);

      // 2×2 StatCard
      var box = $('home-stats');
      box.innerHTML = '';
      var sessions = (cs && cs.sessions) || [];
      var minutes = Math.round((stats.studyMs || 0) / 60000);
      var acc = stats.accuracy == null ? null : stats.accuracy;
      var unresolved = items.reduce(function (a, m) { return a + (m.doubtUnresolved || 0); }, 0);
      box.appendChild(statCard('学习分钟 · 累计', minutes,
        '演示口径 · 本机累计（近 ' + sessions.length + ' 次课句数走势）',
        sessions.map(function (s) { return s.sentenceCount || 0; })));
      box.appendChild(statCard('掌握度 · 测验正确率', acc == null ? '—' : acc + '%',
        acc == null ? '完成一次测验后生成（映射口径）' : '演示口径 · 以测验正确率映射掌握度'));
      box.appendChild(statCard('疑点待解', unresolved, '来自全部课时的未解决疑点锚'));
      box.appendChild(statCard('连续签到', (profile.streakDays || 0) + ' 天',
        profile.checkedInToday ? '今日已签到' : '今日未签到 · 右侧每日任务可签到'));

      // 双环（外=掌握度代理，内=计划完成均值；70% 参照刻度）＋ 热力 ＋ streak
      var viz = $('viz-row');
      viz.innerHTML = '';
      var outerPct = acc == null ? 0 : Math.max(0, Math.min(100, acc)) / 100;
      var planned = items.filter(function (m) { return m.planProgress != null; });
      var innerPct = planned.length ? planned.reduce(function (a, m) { return a + m.planProgress; }, 0) / planned.length : 0;
      var C_OUT = 2 * Math.PI * 46, C_IN = 2 * Math.PI * 35;
      var ring = CLUI.el('div', { class: 'ring', role: 'img', 'aria-label': '掌握度 ' + (acc == null ? '暂无' : acc + '%') + '，计划完成 ' + Math.round(innerPct * 100) + '%' });
      var svg = svgEl('svg', { width: '104', height: '104', viewBox: '0 0 104 104' });
      svg.appendChild(svgEl('circle', { class: 'ring-track', cx: 52, cy: 52, r: 46, 'stroke-width': 8 }));
      svg.appendChild(svgEl('circle', { class: 'ring-track', cx: 52, cy: 52, r: 35, 'stroke-width': 6 }));
      svg.appendChild(svgEl('circle', { class: 'ring-outer', cx: 52, cy: 52, r: 46, 'stroke-width': 8, 'stroke-dasharray': (outerPct * C_OUT).toFixed(1) + ' ' + C_OUT.toFixed(1) }));
      svg.appendChild(svgEl('circle', { class: 'ring-inner', cx: 52, cy: 52, r: 35, 'stroke-width': 6, 'stroke-dasharray': (innerPct * C_IN).toFixed(1) + ' ' + C_IN.toFixed(1) }));
      var refA = (-90 + 0.7 * 360) * Math.PI / 180; // 70% 参照线
      svg.appendChild(svgEl('line', {
        class: 'ring-ref',
        x1: (52 + Math.cos(refA) * 41).toFixed(1), y1: (52 + Math.sin(refA) * 41).toFixed(1),
        x2: (52 + Math.cos(refA) * 51).toFixed(1), y2: (52 + Math.sin(refA) * 51).toFixed(1)
      }));
      ring.appendChild(svg);
      ring.appendChild(CLUI.el('div', { class: 'ring-c' }, [
        CLUI.el('div', {}, [
          CLUI.el('b', { text: acc == null ? '—' : acc + '%' }),
          CLUI.el('span', { text: '掌握度·代理' })
        ])
      ]));
      var ringWrap = CLUI.el('div', { style: 'display:flex;flex-direction:column;align-items:center;gap:4px' }, [
        ring,
        CLUI.el('span', { class: 'cap', text: '外环=掌握度 · 内环=计划完成 · 刻度=70%参照' })
      ]);
      viz.appendChild(ringWrap);

      // 12 周 × 7 天热力（课时 createdAt 分布）
      var counts = {};
      items.forEach(function (m) {
        if (!m.createdAt) return;
        var d = new Date(m.createdAt);
        if (isNaN(d.getTime())) return;
        var k = dayStr(d);
        counts[k] = (counts[k] || 0) + 1;
      });
      var now = new Date();
      var dow = (now.getDay() + 6) % 7;
      var start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - dow - 77); // 本周一往前 11 周
      var heat = CLUI.el('div', { class: 'heat', role: 'img', 'aria-label': '近 12 周学习热力图' });
      for (var i = 0; i < 84; i++) {
        var d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
        var ds = dayStr(d);
        var n = counts[ds] || 0;
        var lvl = n === 0 ? 0 : n === 1 ? 1 : n === 2 ? 2 : 3;
        heat.appendChild(CLUI.el('i', { class: lvl ? 'l' + lvl : '', title: ds + ' · ' + n + ' 节课' }));
      }
      viz.appendChild(CLUI.el('div', { class: 'viz-mid' }, [
        CLUI.el('div', { class: 'label', style: 'text-align:center', text: '近 12 周学习热力' }),
        heat,
        CLUI.el('div', { class: 'cap', style: 'text-align:center;margin-top:6px', text: '格色深浅 = 当日课时数（0/1/2/≥3）' })
      ]));

      var streakN = profile.streakDays || 0;
      viz.appendChild(CLUI.el('div', { class: 'streak' + (streakN ? '' : ' streak-zero') }, [
        CLUI.el('span', { class: 'streak-flame', 'aria-hidden': 'true', text: '🔥' }),
        CLUI.el('b', { text: String(streakN) }),
        CLUI.el('span', { class: 'cap', text: '连续签到 / 天' })
      ]));
    });
  }

  /* ---------- v0.7 首页个性化资源推荐（仅在线且已登录时显示） ---------- */
  var homeRec = { loaded: false, data: null, seq: 0 };
  function homeRecKind(kind) {
    return ({ doc: '📘 文档', article: '📄 文章', video: '🎬 视频', tool: '🧰 工具', course: '🎓 课程' }[kind] || '🔗 资源');
  }
  function renderHomeRecData(r) {
    var body = $('home-rec-body'), badge = $('home-rec-provider'), summary = $('home-rec-summary'), refresh = $('home-rec-refresh');
    if (!r) return;
    var isAi = r.provider === 'dashscope';
    badge.textContent = isAi ? 'DashScope 真模型推荐' : '规则推荐（非真模型）';
    badge.className = 'badge ' + (isAi ? 'badge-ok' : 'badge-low');
    badge.title = (r.providerLabel || '') + (r.note ? ' · ' + r.note : '');
    var ps = r.profileSummary || {};
    var who = ps.role === 'teacher'
      ? ('教师 · ' + (ps.subject || '—') + ' · 授课 ' + (ps.teachGrade || '—'))
      : ('学生 · ' + (ps.grade || '—') + ' · ' + (ps.major || '—'));
    var items = r.items || [];
    var s = '依据：' + who + '；从 ' + (r.totalCandidates != null ? r.totalCandidates : '—') + ' 条公共候选中精选 ' + items.length + ' 条。';
    if (r.behavior && r.behavior.wrongTopics && r.behavior.wrongTopics.length) s += ' 近期错题薄弱点：' + r.behavior.wrongTopics.join('、') + '。';
    if (r.cached) s += '（命中 5 分钟缓存）';
    if (r.note) s += ' ' + r.note;
    summary.textContent = s;
    refresh.classList.remove('hidden');
    body.innerHTML = '';
    if (!items.length) {
      body.appendChild(CLUI.el('div', { class: 'rec-empty', text: '暂无可推荐资源：请到账号中心补全你的年级/专业或学科/授课年级。' }));
      return;
    }
    items.forEach(function (it) {
      var tags = [];
      if (it.grade) tags.push(it.grade);
      if (it.subject) tags.push(it.subject);
      if (it.teachStage) tags.push(it.teachStage);
      var href = 'resources.html?q=' + encodeURIComponent(it.title || '');
      body.appendChild(CLUI.el('article', { class: 'rec-card' }, [
        CLUI.el('div', { class: 'rec-card-top' }, [
          CLUI.el('span', { class: 'rec-kind', text: homeRecKind(it.kind) }),
          CLUI.el('span', { class: 'rec-score', text: it.provider === 'dashscope' ? 'AI 推荐' : '规则匹配' })
        ]),
        CLUI.el('h3', { class: 'rec-title' }, [CLUI.el('a', { href: href, text: it.title || '未命名资源' })]),
        CLUI.el('p', { class: 'rec-reason', text: it.reason || '与你的身份匹配' }),
        CLUI.el('div', { class: 'rec-tags' }, tags.map(function (t) { return CLUI.el('span', { class: 'rec-tag', text: t }); })),
        CLUI.el('div', { class: 'rec-card-foot' }, [
          CLUI.el('span', { class: 'rec-match', text: (it.matchTags || []).slice(0, 2).join(' · ') }),
          CLUI.el('a', { class: 'rec-link', href: href, text: '去资源库查看 →' })
        ])
      ]));
    });
  }
  function renderHomeRecommend(force) {
    var wrap = $('home-recommend');
    if (!wrap) return;
    if (CLApi.isOffline() || !CLApi.getToken()) { wrap.classList.add('hidden'); return; }
    wrap.classList.remove('hidden');
    var body = $('home-rec-body'), badge = $('home-rec-provider'), summary = $('home-rec-summary'), refresh = $('home-rec-refresh');
    if (!force && homeRec.loaded && homeRec.data) { renderHomeRecData(homeRec.data); return; }
    var seq = ++homeRec.seq;
    badge.textContent = '加载中'; badge.className = 'badge'; badge.title = '';
    summary.textContent = '正在根据你的身份与学习行为生成推荐…';
    refresh.classList.add('hidden');
    body.innerHTML = '';
    for (var i = 0; i < 4; i++) {
      body.appendChild(CLUI.el('div', { class: 'rec-card rec-card-skeleton', 'aria-hidden': 'true' }, [
        CLUI.el('div', { class: 'rec-sk-line rec-sk-40' }), CLUI.el('div', { class: 'rec-sk-line rec-sk-90' }),
        CLUI.el('div', { class: 'rec-sk-line rec-sk-70' }), CLUI.el('div', { class: 'rec-sk-line rec-sk-55' })
      ]));
    }
    CLApi.getRecommendations({ scene: 'home', limit: 4 }).then(function (r) {
      if (seq !== homeRec.seq) return;
      homeRec.loaded = true; homeRec.data = r;
      renderHomeRecData(r);
    }).catch(function (e) {
      if (seq !== homeRec.seq) return;
      homeRec.loaded = false; homeRec.data = null;
      if (e && (e.status === 401 || e.code === 'AUTH_REQUIRED' || e.code === 'AUTH_INVALID')) { wrap.classList.add('hidden'); return; }
      if (e && e.offline) { wrap.classList.add('hidden'); return; }
      badge.textContent = '加载失败'; badge.className = 'badge badge-low';
      summary.textContent = '推荐加载失败：' + ((e && e.message) || '请稍后重试');
      refresh.classList.remove('hidden');
      body.innerHTML = '';
      body.appendChild(CLUI.el('div', { class: 'rec-empty' }, [
        CLUI.el('p', { text: '暂时无法获取个性化推荐：' + ((e && e.message) || '请稍后重试') }),
        CLUI.el('button', { type: 'button', class: 'btn btn-sm', text: '重新加载推荐', onclick: function () { renderHomeRecommend(true); } })
      ]));
    });
  }

  function refreshAll() {
    renderChips();
    renderCourses();
    renderRecent();
    renderDaily();
    renderLeaderboard();
    renderHome();
    if (window.CLAi && CLAi.renderHomeBrief) CLAi.renderHomeBrief(); // AI 学情简报（AI 无处不在 v1）
    renderHomeRecommend(false);
    refreshLocalCount();
    CLTopbar.refresh();
  }
  document.addEventListener('cl-profile', function () { refreshAll(); });
  window.addEventListener('cl-auth', function () {
    homeRec.loaded = false; homeRec.data = null;
    renderHomeRecommend(true);
  });
  window.addEventListener('cl-mode', function () {
    homeRec.loaded = false; homeRec.data = null;
    renderHomeRecommend(false);
  });
  if ($('home-rec-refresh')) $('home-rec-refresh').addEventListener('click', function () { renderHomeRecommend(true); });

  startRecentLive();
  refreshAll();
  // 首次进入自动探测一次后端（强制离线时不发网络请求）
  if (CLApi.isOffline()) {
    $('probe-status').textContent = '离线演示模式（不请求后端）。';
  } else {
    CLApi.probe().then(function (r) {
      $('probe-status').textContent = r.reachable
        ? '后端可达（' + CLApi.state.base + '）'
        : '后端不可达：' + (r.reason || '网络错误') + '。已降级离线演示。';
      refreshAll();
    });
  }
})();
