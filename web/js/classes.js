/* 课镜 ClassLens · 班级组织逻辑（v0.7.0-draft）
 * - 教师建班 / 邀请码入班（学生=student，教师=teacher 成员）
 * - 概览 / 公告 / 资源（引用公共资源库或外部链接）/ 轻量任务与完成情况 / 成员管理
 * - 所有权限以服务端为准；离线/未登录明确提示，不伪造班级数据。 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var el = CLUI.el;
  function clear(n) { while (n && n.firstChild) n.removeChild(n.firstChild); }
  function val(id) { var n = $(id); return n ? String(n.value || '').trim() : ''; }
  function showErr(id, msg) { var n = $(id); if (!n) return; n.textContent = msg; n.classList.toggle('hidden', !msg); }
  function setBusy(btn, busy, text) {
    if (!btn) return;
    if (busy) { btn.dataset.label = btn.textContent; btn.disabled = true; btn.textContent = text || '处理中…'; }
    else { btn.disabled = false; if (btn.dataset.label) btn.textContent = btn.dataset.label; }
  }
  function firstChar(name) { return (String(name || '同').trim().charAt(0)) || '同'; }

  var FALLBACK_OPTIONS = {
    grades: ['大一', '大二', '大三', '大四', '研究生'],
    subjects: ['软件工程', '软件测试', '高等数学', '大学英语', '通识']
  };
  var KIND_META = {
    article: { icon: '📄', label: '文章 / 链接' }, doc: { icon: '📘', label: '文档 / 讲义' },
    video: { icon: '🎬', label: '视频' }, tool: { icon: '🧰', label: '工具' }, course: { icon: '🎓', label: '课程' }
  };

  var state = {
    options: FALLBACK_OPTIONS,
    me: null,
    classes: [],
    selectedId: null,
    seq: 0,
    detail: null,
    overview: null,
    members: [],
    announcements: [],
    resources: [],
    tasks: [],
    tab: 'overview',
    editOpen: false,
    resMode: 'public',
    publicResources: [],
    publicResourceId: '',
    publicSearchSeq: 0,
    booting: false,
    confirmCb: null
  };

  CLUI.initBanner();
  CLTopbar.init('classes');

  function roleMeta() {
    var p = state.me && state.me.profile;
    return p || { role: 'student', roleLabel: '学生' };
  }
  function roleBadge(role) {
    if (role === 'owner') return { text: '创建者', cls: 'badge badge-ok' };
    if (role === 'teacher') return { text: '教师成员', cls: 'badge badge-ok' };
    if (role === 'student') return { text: '学生', cls: 'badge' };
    return { text: role || '成员', cls: 'badge' };
  }
  function memberRoleBadge(role) {
    if (role === 'owner') return { text: '创建者', cls: 'badge badge-ok' };
    if (role === 'teacher') return { text: '教师', cls: 'badge badge-ok' };
    return { text: '学生', cls: 'badge' };
  }
  function kindMeta(kind) { return KIND_META[kind] || { icon: '🔗', label: kind || '资源' }; }

  function friendlyErr(e) {
    if (!e) return '操作失败，请稍后重试';
    if (e.offline) return e.message || '离线演示模式：班级功能需要连接后端服务后重试。';
    var map = {
      CLASS_NOT_FOUND: '班级不存在或已被删除。',
      CLASS_TEACHER_ONLY: '仅教师账号可以创建班级。',
      CLASS_INVITE_REQUIRED: '请输入邀请码。',
      CLASS_INVITE_INVALID: '邀请码无效，请确认后重试。',
      CLASS_ALREADY_JOINED: '你已经加入该班级了。',
      CLASS_NOT_MEMBER: '你不是该班级成员，或已被移出。',
      CLASS_FORBIDDEN: '你没有该班级的操作权限。',
      CLASS_OWNER_CANNOT_LEAVE: '班级创建者不能退出班级，可选择删除班级。',
      CLASS_CANNOT_REMOVE_OWNER: '不能移除班级创建者。',
      CLASS_MEMBER_NOT_FOUND: '成员不存在或已被移出。',
      CLASS_RESOURCE_NOT_FOUND: '班级资源不存在或已被删除。',
      CLASS_ANNOUNCEMENT_NOT_FOUND: '公告不存在或已被删除。',
      CLASS_TASK_NOT_FOUND: '任务不存在或已被删除。',
      CLASS_BAD_URL: '链接地址需以 http:// 或 https:// 开头。',
      CLASS_BAD_REQUEST: '请检查填写内容后重试。',
      AUTH_REQUIRED: '请先登录账号。',
      AUTH_INVALID: '登录已失效，请重新登录。'
    };
    return map[e.code] || e.message || '操作失败，请稍后重试';
  }

  /* ---------- 状态卡 ---------- */
  function showState(opt) {
    var box = $('cls-state');
    clear(box);
    $('cls-app').classList.add('hidden');
    box.classList.remove('hidden');
    box.appendChild(el('div', { class: 'cls-state-ico', 'aria-hidden': 'true', text: opt.icon || 'ℹ️' }));
    box.appendChild(el('h2', { text: opt.title || '' }));
    if (opt.desc) box.appendChild(el('p', { text: opt.desc }));
    if (opt.reason) box.appendChild(el('p', { class: 'muted', text: '原因：' + opt.reason }));
    if (opt.actions && opt.actions.length) {
      var row = el('div', { class: 'cls-state-actions' });
      opt.actions.forEach(function (a) {
        if (a.href) row.appendChild(el('a', { class: 'btn ' + (a.cls || 'btn-primary'), href: a.href, text: a.label }));
        else row.appendChild(el('button', { type: 'button', class: 'btn ' + (a.cls || 'btn-primary'), text: a.label, onclick: a.onclick }));
      });
      box.appendChild(row);
    }
  }
  function showLoading() {
    showState({ icon: '⏳', title: '正在加载班级…', desc: '正在检测后端连接并校验账号会话。' });
  }
  function showOffline(e) {
    showState({
      icon: '📡', title: '离线演示模式：无法使用班级组织',
      desc: '班级、成员、公告与任务存储在服务端 SQLite，离线时不会伪造班级数据。请启动后端并连接后再使用。',
      reason: (e && e.message) || (CLApi.state && CLApi.state.reason) || '',
      actions: [
        { label: '重新检测连接', cls: 'btn-primary', onclick: retryConnect },
        { label: '返回首页', cls: 'btn-ghost', href: 'index.html' }
      ]
    });
    $('cls-stat-total').textContent = '—'; $('cls-stat-manage').textContent = '—';
    $('cls-stat-join').textContent = '—'; $('cls-stat-pending').textContent = '—';
  }
  function showLoginRequired(msg) {
    showState({
      icon: '🔐', title: '登录后使用班级组织',
      desc: msg || '班级数据与你的账号绑定（学生/教师皆可加入班级，教师可创建班级）。请先登录或注册一个账号。',
      actions: [
        { label: '去账号中心登录 / 注册', cls: 'btn-primary', href: 'account.html?next=classes.html' },
        { label: '返回首页', cls: 'btn-ghost', href: 'index.html' }
      ]
    });
    $('cls-stat-total').textContent = '—'; $('cls-stat-manage').textContent = '—';
    $('cls-stat-join').textContent = '—'; $('cls-stat-pending').textContent = '—';
  }
  function retryConnect() {
    try { localStorage.removeItem('classlens.forceOffline'); } catch (e) { /* ignore */ }
    CLApi.setForceOffline(false);
    boot();
  }

  /* ---------- 启动 ---------- */
  function boot() {
    if (state.booting) return;
    state.booting = true;
    showLoading();
    state.me = null; state.detail = null; state.selectedId = null; state.classes = [];
    function finishBoot() { state.booting = false; }
    CLApi.probe().then(function (st) {
      if (!st || !st.reachable) { finishBoot(); showOffline(); return; }
      if (!CLApi.getToken()) { finishBoot(); showLoginRequired(); return; }
      return CLApi.getAuthOptions().catch(function () { return FALLBACK_OPTIONS; }).then(function (opts) {
        state.options = opts && opts.grades ? opts : FALLBACK_OPTIONS;
        return CLApi.authMe();
      }).then(function (me) {
        if (!me || !me.user) { finishBoot(); showLoginRequired('登录已失效，请重新登录。'); return; }
        state.me = me;
        finishBoot();
        $('cls-state').classList.add('hidden');
        $('cls-app').classList.remove('hidden');
        var p = me.profile || {};
        $('cls-role-badge-side').textContent = p.roleLabel || (p.role === 'teacher' ? '教师' : '学生');
        var isTeacher = p.role === 'teacher';
        $('cls-create-open').classList.toggle('hidden', !isTeacher);
        $('cls-student-create-note').classList.toggle('hidden', isTeacher);
        $('cls-side-hint').textContent = isTeacher
          ? '创建班级并生成邀请码；作为创建者或教师成员可管理公告、资源与任务。'
          : '输入老师给的邀请码加入班级，查看公告/资源并完成班级任务。';
        var pre = '';
        try { pre = new URLSearchParams(location.search).get('class') || ''; } catch (e) { /* ignore */ }
        return loadClasses(pre);
      });
    }).catch(function (e) {
      finishBoot();
      if (e && e.offline) { showOffline(e); return; }
      if (e && (e.code === 'AUTH_REQUIRED' || e.code === 'AUTH_INVALID' || e.status === 401)) { showLoginRequired('登录已失效，请重新登录。'); return; }
      showState({
        icon: '⚠️', title: '班级加载失败', desc: friendlyErr(e),
        actions: [
          { label: '重新加载', cls: 'btn-primary', onclick: boot },
          { label: '返回首页', cls: 'btn-ghost', href: 'index.html' }
        ]
      });
    });
  }

  function loadClasses(selectId) {
    return CLApi.listClasses().then(function (r) {
      state.classes = (r && r.items) || [];
      renderClassList();
      updateHeroStats();
      var want = selectId || state.selectedId;
      var exists = state.classes.some(function (c) { return c.classId === want; });
      if (!exists) want = state.classes.length ? state.classes[0].classId : null;
      if (want) return selectClass(want);
      state.selectedId = null; state.detail = null; state.overview = null;
      $('cls-detail').classList.add('hidden');
      $('cls-empty-main').classList.remove('hidden');
      updateHeroStats();
      renderClassList();
    }).catch(function (e) {
      if (e && e.offline) { showOffline(e); return; }
      if (e && (e.status === 401 || e.code === 'AUTH_REQUIRED' || e.code === 'AUTH_INVALID')) { showLoginRequired('登录已失效，请重新登录。'); return; }
      CLUI.toast('加载班级列表失败：' + friendlyErr(e), 'err');
    });
  }

  function renderClassList() {
    var box = $('cls-list'); clear(box);
    $('cls-list-empty').classList.toggle('hidden', state.classes.length > 0);
    state.classes.forEach(function (c) {
      var rb = roleBadge(c.myRole);
      var active = c.classId === state.selectedId;
      var btn = el('button', {
        type: 'button', class: 'cls-class-item' + (active ? ' active' : ''), 'data-class-id': c.classId,
        'aria-pressed': String(active),
        onclick: function () { selectClass(c.classId); }
      }, [
        el('div', { class: 'cls-class-item-top' }, [
          el('b', { class: 'cls-class-item-name', text: c.name || '未命名班级' }),
          el('span', { class: rb.cls, text: rb.text })
        ]),
        el('div', { class: 'cls-class-item-meta', text: [c.subject, c.grade, c.term].filter(Boolean).join(' · ') || '未设置学科/年级' }),
        el('div', { class: 'cls-class-item-stats' }, [
          el('span', { text: '👥 ' + (c.memberCount != null ? c.memberCount : 0) }),
          el('span', { text: '🗂️ ' + (c.resourceCount != null ? c.resourceCount : 0) }),
          el('span', { text: '✅ ' + (c.taskCount != null ? c.taskCount : 0) })
        ])
      ]);
      box.appendChild(btn);
    });
  }

  function updateHeroStats() {
    var total = state.classes.length;
    var manage = state.classes.filter(function (c) { return c.canManage; }).length;
    $('cls-stat-total').textContent = String(total);
    $('cls-stat-manage').textContent = String(manage);
    $('cls-stat-join').textContent = String(total - manage);
    var pt = state.overview && state.overview.pendingTasks ? state.overview.pendingTasks.length : 0;
    $('cls-stat-pending').textContent = state.selectedId ? String(pt) : '—';
  }

  function selectClass(id) {
    if (!id) return;
    state.selectedId = id;
    state.editOpen = false;
    renderClassList();
    var seq = ++state.seq;
    $('cls-empty-main').classList.add('hidden');
    // 若已有该班级缓存详情先展示，避免闪烁；否则显示加载骨架
    if (!state.detail || state.detail.classId !== id) {
      $('cls-detail').classList.remove('hidden');
      $('cls-detail-title').textContent = '正在加载班级…';
      $('cls-detail-desc').textContent = '';
      $('cls-detail-meta').textContent = '';
      ['cls-detail-badges', 'cls-overview-stats', 'cls-ann-list', 'cls-res-list', 'cls-task-list', 'cls-members-list'].forEach(function (x) {
        var n = $(x); if (n) clear(n);
      });
    }
    return loadBundle(id, seq);
  }

  function loadBundle(id, seq) {
    return Promise.all([
      CLApi.getClassOverview(id), CLApi.getClassMembers(id), CLApi.listClassAnnouncements(id),
      CLApi.listClassResources(id), CLApi.listClassTasks(id)
    ]).then(function (arr) {
      if (seq !== state.seq) return;
      state.overview = arr[0];
      state.detail = arr[0].class || arr[0];
      state.members = (arr[1] && arr[1].items) || [];
      state.announcements = (arr[2] && arr[2].items) || [];
      state.resources = (arr[3] && arr[3].items) || [];
      state.tasks = (arr[4] && arr[4].items) || [];
      // 同步侧栏列表中的类视图
      for (var i = 0; i < state.classes.length; i++) {
        if (state.classes[i].classId === state.detail.classId) {
          state.classes[i] = Object.assign({}, state.classes[i], state.detail);
          break;
        }
      }
      renderClassList();
      renderDetail();
      renderPanels();
      updateHeroStats();
      if (state.tab === 'resources' && isManager()) ensurePublicResources(val('cls-res-search'));
    }).catch(function (e) {
      if (seq !== state.seq) return;
      if (e && e.offline) { showOffline(e); return; }
      if (e && (e.status === 403 || e.status === 404 || e.code === 'CLASS_NOT_FOUND' || e.code === 'CLASS_NOT_MEMBER' || e.code === 'CLASS_FORBIDDEN')) {
        CLUI.toast(friendlyErr(e), 'err');
        state.selectedId = null; state.detail = null; state.overview = null;
        state.classes = state.classes.filter(function (c) { return c.classId !== id; });
        $('cls-detail').classList.add('hidden');
        $('cls-empty-main').classList.remove('hidden');
        renderClassList(); updateHeroStats();
        return;
      }
      if (e && (e.status === 401 || e.code === 'AUTH_REQUIRED' || e.code === 'AUTH_INVALID')) { showLoginRequired('登录已失效，请重新登录。'); return; }
      CLUI.toast('加载班级详情失败：' + friendlyErr(e), 'err');
    });
  }

  function refreshBundle() {
    if (!state.selectedId) return Promise.resolve();
    return loadBundle(state.selectedId, state.seq);
  }
  function isManager() { return !!(state.overview && state.overview.canManage); }
  function myRole() { return (state.overview && state.overview.myRole) || (state.detail && state.detail.myRole) || 'student'; }

  /* ---------- 详情头部 ---------- */
  function fillSelect(id, items, value) {
    var s = $(id); if (!s) return;
    clear(s);
    (items || []).forEach(function (v) { s.appendChild(el('option', { value: v, text: v, selected: v === value ? '' : null })); });
    if (value && (items || []).indexOf(value) < 0) {
      s.appendChild(el('option', { value: value, text: value, selected: '' }));
    }
    if (value) s.value = value;
  }
  function renderDetail() {
    var c = state.detail; if (!c) return;
    $('cls-empty-main').classList.add('hidden');
    $('cls-detail').classList.remove('hidden');
    var badges = $('cls-detail-badges'); clear(badges);
    if (c.subject) badges.appendChild(el('span', { class: 'cls-pill', text: '📘 ' + c.subject }));
    if (c.grade) badges.appendChild(el('span', { class: 'cls-pill', text: '🎓 ' + c.grade }));
    if (c.term) badges.appendChild(el('span', { class: 'cls-pill', text: '🗓 ' + c.term }));
    var rb = roleBadge(myRole());
    badges.appendChild(el('span', { class: rb.cls + ' cls-role-pill', text: '我的身份：' + rb.text }));

    $('cls-detail-title').textContent = c.name || '未命名班级';
    $('cls-detail-desc').textContent = c.description || '暂无班级简介';
    $('cls-detail-desc').classList.toggle('muted', !c.description);
    $('cls-detail-meta').textContent = '创建者 ' + (c.ownerName || '—') + ' · ' + (c.memberCount || 0) + ' 名成员 · 创建于 ' + CLUI.fmtDateTime(c.createdAt);
    $('cls-invite-code').textContent = c.inviteCode || '—';

    var manager = isManager();
    $('cls-edit-btn').classList.toggle('hidden', !manager);
    $('cls-delete-btn').classList.toggle('hidden', myRole() !== 'owner');
    $('cls-leave-btn').classList.toggle('hidden', myRole() === 'owner');

    // 编辑表单
    $('cls-edit-form').classList.toggle('hidden', !state.editOpen);
    if (state.editOpen) {
      $('cls-edit-name').value = c.name || '';
      fillSelect('cls-edit-subject', state.options.subjects || FALLBACK_OPTIONS.subjects, c.subject || '');
      fillSelect('cls-edit-grade', state.options.grades || FALLBACK_OPTIONS.grades, c.grade || '');
      $('cls-edit-term').value = c.term || '';
      $('cls-edit-desc').value = c.description || '';
      showErr('cls-edit-error', '');
    }
    $('cls-edit-btn').setAttribute('aria-expanded', String(state.editOpen));

    // Tab 计数
    $('cls-tab-count-ann').textContent = String(state.overview ? state.overview.announcementCount : state.announcements.length);
    $('cls-tab-count-res').textContent = String(state.overview ? state.overview.resourceCount : state.resources.length);
    $('cls-tab-count-task').textContent = String(state.overview ? state.overview.taskCount : state.tasks.length);
    $('cls-tab-count-mem').textContent = String(state.overview ? state.overview.memberCount : state.members.length);
  }

  /* ---------- Tab 切换 ---------- */
  function setTab(tab) {
    var tabs = ['overview', 'announcements', 'resources', 'tasks', 'members'];
    state.tab = tabs.indexOf(tab) >= 0 ? tab : 'overview';
    Array.prototype.forEach.call(document.querySelectorAll('.cls-tab'), function (b) {
      var on = b.getAttribute('data-cls-tab') === state.tab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', String(on));
    });
    tabs.forEach(function (t) {
      var p = $('cls-panel-' + t);
      if (p) p.classList.toggle('hidden', t !== state.tab);
    });
    if (state.tab === 'resources') ensurePublicResources(val('cls-res-search'));
  }
  function renderPanels() {
    renderOverview(); renderAnnouncements(); renderResources(); renderTasks(); renderMembers();
    setTab(state.tab);
  }

  /* ---------- 概览 ---------- */
  function miniEmpty(text) { return el('p', { class: 'cls-mini-empty', text: text }); }
  function renderOverview() {
    var ov = state.overview; if (!ov) return;
    var box = $('cls-overview-stats'); clear(box);
    var stats = [
      { label: '成员', value: ov.memberCount != null ? ov.memberCount : state.members.length, icon: '👥', tone: 'blue' },
      { label: '班级资源', value: ov.resourceCount != null ? ov.resourceCount : state.resources.length, icon: '🗂️', tone: 'green' },
      { label: '公告', value: ov.announcementCount != null ? ov.announcementCount : state.announcements.length, icon: '📢', tone: 'amber' },
      { label: '任务', value: ov.taskCount != null ? ov.taskCount : state.tasks.length, icon: '✅', tone: 'violet' }
    ];
    var ts = ov.taskStats || {};
    if (ov.canManage) {
      stats.push({ label: '任务完成率', value: (ts.completionRate != null ? ts.completionRate : 0) + '%', icon: '📈', tone: 'blue',
        sub: (ts.assignmentsDone || 0) + ' / ' + (ts.assignmentsTotal || 0) + ' 人次已完成' });
    } else {
      stats.push({ label: '我的已完成', value: ts.myDone != null ? ts.myDone : 0, icon: '🏁', tone: 'green', sub: '待办 ' + (ov.pendingTasks ? ov.pendingTasks.length : 0) + ' 项' });
    }
    stats.forEach(function (s) {
      box.appendChild(el('div', { class: 'cls-ov-stat cls-tone-' + s.tone }, [
        el('div', { class: 'cls-ov-stat-ico', 'aria-hidden': 'true', text: s.icon }),
        el('div', { class: 'cls-ov-stat-copy' }, [
          el('b', { text: String(s.value) }),
          el('span', { text: s.label }),
          s.sub ? el('small', { text: s.sub }) : null
        ])
      ]));
    });

    // 最近公告
    var annBox = $('cls-ov-ann'); clear(annBox);
    var anns = (state.announcements || []).slice(0, 3);
    if (!anns.length) annBox.appendChild(miniEmpty('暂无公告'));
    anns.forEach(function (a) {
      annBox.appendChild(el('div', { class: 'cls-mini-item' }, [
        el('p', { class: 'cls-mini-main', text: a.content }),
        el('div', { class: 'cls-mini-meta', text: (a.authorName || '—') + ' · ' + CLUI.fmtDateTime(a.createdAt) })
      ]));
    });

    // 待办任务
    var taskBox = $('cls-ov-tasks'); clear(taskBox);
    var pend = (ov.pendingTasks || []).slice(0, 4);
    if (!pend.length) taskBox.appendChild(miniEmpty('当前没有待办任务 🎉'));
    pend.forEach(function (t) {
      taskBox.appendChild(el('div', { class: 'cls-mini-item cls-mini-task' }, [
        el('div', { class: 'cls-mini-task-copy' }, [
          el('p', { class: 'cls-mini-main', text: t.title }),
          el('div', { class: 'cls-mini-meta', text: (t.dueAt ? '截止 ' + t.dueAt + ' · ' : '') + (t.description || '轻量任务') })
        ]),
        el('button', { type: 'button', class: 'btn btn-sm btn-primary', text: '标记完成', onclick: function () { completeTask(t.id, true); } })
      ]));
    });

    // 最近资源
    var resBox = $('cls-ov-res'); clear(resBox);
    var res = (state.resources || []).slice(0, 3);
    if (!res.length) resBox.appendChild(miniEmpty('暂无班级资源'));
    res.forEach(function (r) {
      var km = kindMeta(r.kind);
      resBox.appendChild(el('div', { class: 'cls-mini-item cls-mini-res' }, [
        el('span', { class: 'cls-mini-ico', 'aria-hidden': 'true', text: km.icon }),
        el('div', { class: 'cls-mini-res-copy' }, [
          r.url ? el('a', { class: 'cls-mini-main cls-ext-link', href: r.url, target: '_blank', rel: 'noopener noreferrer', text: r.title || '未命名资源' })
            : el('span', { class: 'cls-mini-main', text: r.title || '未命名资源' }),
          el('div', { class: 'cls-mini-meta', text: (r.note || km.label) + ' · ' + (r.uploaderName || '—') + ' · ' + CLUI.fmtDateTime(r.createdAt) })
        ])
      ]));
    });
  }

  /* ---------- 公告 ---------- */
  function renderAnnouncements() {
    var manager = isManager();
    $('cls-ann-form').classList.toggle('hidden', !manager);
    $('cls-ann-readonly').classList.toggle('hidden', manager);
    $('cls-ann-readonly-badge').classList.toggle('hidden', manager);
    $('cls-ann-empty-text').textContent = manager ? '在下方输入内容发布第一条公告。' : '管理者发布公告后会显示在这里。';
    var list = $('cls-ann-list'); clear(list);
    $('cls-ann-empty').classList.toggle('hidden', state.announcements.length > 0);
    state.announcements.forEach(function (a) {
      var card = el('article', { class: 'card cls-ann-item' }, [
        el('div', { class: 'cls-ann-head' }, [
          el('div', { class: 'cls-ann-author' }, [
            el('span', { class: 'cls-avatar-sm', 'aria-hidden': 'true', text: firstChar(a.authorName) }),
            el('div', {}, [
              el('b', { text: a.authorName || '—' }),
              el('span', { class: 'cls-ann-time', text: CLUI.fmtDateTime(a.createdAt) })
            ])
          ]),
          manager ? el('button', {
            type: 'button', class: 'btn btn-sm btn-ghost cls-danger-ghost', text: '删除',
            onclick: function () { askDeleteAnnouncement(a); }
          }) : null
        ]),
        el('p', { class: 'cls-ann-content', text: a.content || '' })
      ]);
      list.appendChild(card);
    });
  }
  function submitAnnouncement(ev) {
    ev.preventDefault();
    showErr('cls-ann-error', '');
    var content = val('cls-ann-content');
    if (!content) { showErr('cls-ann-error', '请输入公告内容。'); return; }
    if (content.length > 500) { showErr('cls-ann-error', '公告内容最多 500 字。'); return; }
    var btn = $('cls-ann-submit');
    setBusy(btn, true, '发布中…');
    CLApi.createClassAnnouncement(state.selectedId, content).then(function () {
      setBusy(btn, false);
      $('cls-ann-content').value = '';
      CLUI.toast('公告已发布', 'ok');
      return refreshBundle();
    }).catch(function (e) { setBusy(btn, false); showErr('cls-ann-error', friendlyErr(e)); });
  }
  function askDeleteAnnouncement(a) {
    askConfirm('删除公告', '确定删除这条公告吗？删除后班级成员将不再看到它。', '删除公告', function () {
      return CLApi.deleteClassAnnouncement(state.selectedId, a.id).then(function () {
        CLUI.toast('公告已删除', 'ok');
        return refreshBundle();
      });
    });
  }

  /* ---------- 资源 ---------- */
  function applyResMode() {
    Array.prototype.forEach.call(document.querySelectorAll('.cls-res-mode'), function (b) {
      var on = b.getAttribute('data-res-mode') === state.resMode;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', String(on));
    });
    $('cls-res-public-pane').classList.toggle('hidden', state.resMode !== 'public');
    $('cls-res-link-pane').classList.toggle('hidden', state.resMode !== 'link');
  }
  function renderResources() {
    var manager = isManager();
    $('cls-res-readonly').classList.toggle('hidden', manager);
    $('cls-res-readonly-badge').classList.toggle('hidden', manager);
    Array.prototype.forEach.call(document.querySelectorAll('.cls-res-mode'), function (b) { b.classList.toggle('hidden', !manager); });
    if (manager) applyResMode();
    else { $('cls-res-public-pane').classList.add('hidden'); $('cls-res-link-pane').classList.add('hidden'); }
    $('cls-res-empty-text').textContent = manager ? '在下方从公共资源库引用，或添加外部链接。' : '管理者添加班级资源后会显示在这里。';

    var list = $('cls-res-list'); clear(list);
    $('cls-res-empty').classList.toggle('hidden', state.resources.length > 0);
    state.resources.forEach(function (r) {
      var km = kindMeta(r.kind);
      var card = el('article', { class: 'card cls-res-item' }, [
        el('div', { class: 'cls-res-item-main' }, [
          el('div', { class: 'cls-res-ico', 'aria-hidden': 'true', text: km.icon }),
          el('div', { class: 'cls-res-copy' }, [
            el('div', { class: 'cls-res-title-row' }, [
              r.url ? el('a', { class: 'cls-res-title cls-ext-link', href: r.url, target: '_blank', rel: 'noopener noreferrer', text: r.title || '未命名资源' })
                : el('span', { class: 'cls-res-title', text: r.title || '未命名资源' }),
              r.resourceId ? el('span', { class: 'badge badge-ok', text: '引用公共资源' }) : el('span', { class: 'badge', text: km.label })
            ]),
            r.note ? el('p', { class: 'cls-res-note', text: r.note }) : null,
            el('div', { class: 'cls-mini-meta', text: (r.uploaderName || '—') + ' 添加于 ' + CLUI.fmtDateTime(r.createdAt) })
          ])
        ]),
        manager ? el('button', {
          type: 'button', class: 'btn btn-sm btn-ghost cls-danger-ghost', text: '移除',
          onclick: function () { askDeleteClassResource(r); }
        }) : null
      ]);
      list.appendChild(card);
    });
  }
  function ensurePublicResources(keywords) {
    if (!isManager() || state.resMode !== 'public') return;
    var sel = $('cls-res-public-select');
    var seq = ++state.publicSearchSeq;
    clear(sel);
    sel.appendChild(el('option', { value: '', text: '正在搜索公共资源…' }));
    CLApi.getResources({ scope: 'public', keywords: keywords || undefined, limit: 60 }).then(function (r) {
      if (seq !== state.publicSearchSeq) return;
      state.publicResources = (r && r.items) || [];
      clear(sel);
      if (!state.publicResources.length) {
        sel.appendChild(el('option', { value: '', text: '没有匹配的公共资源，请换个关键词' }));
        $('cls-res-public-count').textContent = '共 0 条匹配';
        state.publicResourceId = '';
        return;
      }
      state.publicResources.forEach(function (res) {
        sel.appendChild(el('option', { value: res.id, text: res.title + ' · ' + (res.subject || res.domainLabel || '') + ' · ' + kindMeta(res.kind).label }));
      });
      var keep = state.publicResources.some(function (x) { return x.id === state.publicResourceId; });
      if (!keep) state.publicResourceId = state.publicResources[0].id;
      sel.value = state.publicResourceId;
      var total = r.total != null ? r.total : state.publicResources.length;
      $('cls-res-public-count').textContent = '共 ' + total + ' 条匹配' + (total > state.publicResources.length ? '，显示前 ' + state.publicResources.length + ' 条' : '');
    }).catch(function (e) {
      if (seq !== state.publicSearchSeq) return;
      clear(sel);
      sel.appendChild(el('option', { value: '', text: '公共资源加载失败：' + friendlyErr(e) }));
      $('cls-res-public-count').textContent = '';
      showErr('cls-res-error', friendlyErr(e));
    });
  }
  function submitPublicResource() {
    showErr('cls-res-error', '');
    var rid = val('cls-res-public-select');
    if (!rid) { showErr('cls-res-error', '请先选择一条公共资源。'); return; }
    var btn = $('cls-res-submit');
    setBusy(btn, true, '添加中…');
    CLApi.addClassResource(state.selectedId, { resourceId: rid, note: val('cls-res-public-note') }).then(function () {
      setBusy(btn, false);
      $('cls-res-public-note').value = '';
      CLUI.toast('已引用到班级资源', 'ok');
      return refreshBundle();
    }).catch(function (e) { setBusy(btn, false); showErr('cls-res-error', friendlyErr(e)); });
  }
  function submitLinkResource() {
    showErr('cls-res-link-error', '');
    var title = val('cls-res-link-title'), url = val('cls-res-link-url');
    if (!title) { showErr('cls-res-link-error', '请输入资源标题。'); return; }
    if (!/^https?:\/\//i.test(url)) { showErr('cls-res-link-error', '链接地址需以 http:// 或 https:// 开头。'); return; }
    var btn = $('cls-res-link-submit');
    setBusy(btn, true, '添加中…');
    CLApi.addClassResource(state.selectedId, { title: title, url: url, kind: val('cls-res-link-kind') || 'article', note: val('cls-res-link-note') }).then(function () {
      setBusy(btn, false);
      $('cls-res-link-title').value = ''; $('cls-res-link-url').value = ''; $('cls-res-link-note').value = '';
      CLUI.toast('外部链接已添加到班级资源', 'ok');
      return refreshBundle();
    }).catch(function (e) { setBusy(btn, false); showErr('cls-res-link-error', friendlyErr(e)); });
  }
  function askDeleteClassResource(r) {
    askConfirm('移除班级资源', '确定从班级中移除「' + (r.title || '未命名资源') + '」吗？不会影响公共资源库原资源。', '移除资源', function () {
      return CLApi.deleteClassResource(state.selectedId, r.id).then(function () {
        CLUI.toast('班级资源已移除', 'ok');
        return refreshBundle();
      });
    });
  }

  /* ---------- 任务 ---------- */
  function renderTasks() {
    var manager = isManager();
    $('cls-task-form').classList.toggle('hidden', !manager);
    $('cls-task-readonly').classList.toggle('hidden', manager);
    $('cls-task-readonly-badge').classList.toggle('hidden', manager);
    $('cls-task-empty-text').textContent = manager ? '在上方布置第一条任务，成员可标记完成。' : '管理者布置任务后，你可以在这里标记完成。';

    var sel = $('cls-task-resource');
    var prev = sel.value;
    clear(sel);
    sel.appendChild(el('option', { value: '', text: '不关联资源' }));
    state.resources.forEach(function (r) { sel.appendChild(el('option', { value: r.id, text: (kindMeta(r.kind).icon) + ' ' + (r.title || '未命名资源') })); });
    if (prev && Array.prototype.some.call(sel.options, function (o) { return o.value === prev; })) sel.value = prev;

    var list = $('cls-task-list'); clear(list);
    $('cls-task-empty').classList.toggle('hidden', state.tasks.length > 0);
    state.tasks.forEach(function (t) {
      var done = t.myStatus === 'done';
      var linked = null;
      for (var i = 0; i < state.resources.length; i++) if (state.resources[i].id === t.resourceId) { linked = state.resources[i]; break; }
      var comp = t.completion || null;
      var kids = [
        el('div', { class: 'cls-task-head' }, [
          el('div', { class: 'cls-task-title-row' }, [
            el('button', {
              type: 'button', class: 'cls-task-check' + (done ? ' done' : ''),
              'aria-pressed': String(done), title: done ? '点击撤销完成' : '点击标记完成',
              onclick: function () { completeTask(t.id, !done); }
            }, [el('span', { 'aria-hidden': 'true', text: done ? '✓' : '' })]),
            el('h3', { class: 'cls-task-title' + (done ? ' done' : ''), text: t.title || '未命名任务' }),
            el('span', { class: 'badge ' + (done ? 'badge-ok' : 'badge-low'), text: done ? '我已完成' : '待完成' })
          ]),
          manager ? el('div', { class: 'cls-task-item-actions' }, [
            el('button', { type: 'button', class: 'btn btn-sm', text: '查看提交', onclick: function () { openSubmissions(t); } }),
            el('button', { type: 'button', class: 'btn btn-sm btn-ghost cls-danger-ghost', text: '删除', onclick: function () { askDeleteTask(t); } })
          ]) : null
        ])
      ];
      if (t.description) kids.push(el('p', { class: 'cls-task-desc', text: t.description }));
      var metaBits = [];
      if (t.dueAt) metaBits.push('截止：' + t.dueAt);
      if (t.createdByName) metaBits.push('布置人：' + t.createdByName);
      if (t.completedAt && done) metaBits.push('完成于：' + CLUI.fmtDateTime(t.completedAt));
      if (metaBits.length) kids.push(el('div', { class: 'cls-task-meta', text: metaBits.join(' · ') }));
      if (linked) {
        kids.push(el('div', { class: 'cls-task-linked' }, [
          el('span', { text: '关联资源：' + kindMeta(linked.kind).icon + ' ' }),
          linked.url ? el('a', { class: 'cls-ext-link', href: linked.url, target: '_blank', rel: 'noopener noreferrer', text: linked.title || '未命名资源' })
            : el('span', { text: linked.title || '未命名资源' })
        ]));
      }
      if (manager && comp) {
        var pct = comp.total ? Math.round((comp.done / comp.total) * 100) : 0;
        kids.push(el('div', { class: 'cls-task-progress' }, [
          el('div', { class: 'cls-task-progress-head' }, [
            el('span', { text: '班级完成情况' }),
            el('b', { text: comp.done + ' / ' + comp.total + ' 人已完成（' + pct + '%）' })
          ]),
          el('div', { class: 'cls-progressbar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(pct), 'aria-label': '任务完成率' }, [
            el('span', { class: 'cls-progressbar-fill', style: 'width:' + pct + '%' })
          ])
        ]));
      }
      kids.push(el('div', { class: 'cls-task-actions' }, [
        el('button', {
          type: 'button', class: 'btn btn-sm ' + (done ? 'btn-ghost' : 'btn-primary'),
          text: done ? '撤销完成' : '标记为已完成',
          onclick: function () { completeTask(t.id, !done); }
        })
      ]));
      list.appendChild(el('article', { class: 'card cls-task-item' + (done ? ' is-done' : '') }, kids));
    });
  }
  function submitTask(ev) {
    ev.preventDefault();
    showErr('cls-task-error', '');
    var title = val('cls-task-title');
    if (!title) { showErr('cls-task-error', '请输入任务标题。'); return; }
    var payload = { title: title, description: val('cls-task-desc'), dueAt: val('cls-task-due') || undefined, resourceId: val('cls-task-resource') || undefined };
    var btn = $('cls-task-submit');
    setBusy(btn, true, '布置中…');
    CLApi.createClassTask(state.selectedId, payload).then(function () {
      setBusy(btn, false);
      $('cls-task-title').value = ''; $('cls-task-desc').value = ''; $('cls-task-due').value = ''; $('cls-task-resource').value = '';
      CLUI.toast('任务已布置', 'ok');
      return refreshBundle();
    }).catch(function (e) { setBusy(btn, false); showErr('cls-task-error', friendlyErr(e)); });
  }
  function completeTask(taskId, done) {
    CLApi.completeClassTask(state.selectedId, taskId, done).then(function () {
      CLUI.toast(done ? '已标记为完成' : '已撤销完成', 'ok');
      return refreshBundle();
    }).catch(function (e) { CLUI.toast('操作失败：' + friendlyErr(e), 'err'); });
  }
  function askDeleteTask(t) {
    askConfirm('删除任务', '确定删除任务「' + (t.title || '未命名任务') + '」吗？成员的完成记录也会一并删除。', '删除任务', function () {
      return CLApi.deleteClassTask(state.selectedId, t.id).then(function () {
        CLUI.toast('任务已删除', 'ok');
        return refreshBundle();
      });
    });
  }

  /* ---------- 提交明细 ---------- */
  function openSubmissions(t) {
    $('cls-sub-title').textContent = '提交情况 · ' + (t.title || '任务');
    $('cls-sub-backdrop').classList.remove('hidden');
    var body = $('cls-sub-body'); clear(body);
    body.appendChild(el('p', { class: 'muted', text: '正在加载提交明细…' }));
    CLApi.getClassTaskSubmissions(state.selectedId, t.id).then(function (r) {
      clear(body);
      var total = r.total || 0, done = r.done || 0, rate = r.rate != null ? r.rate : (total ? Math.round(done / total * 100) : 0);
      body.appendChild(el('div', { class: 'cls-sub-summary' }, [
        el('div', { class: 'cls-sub-summary-nums' }, [
          el('b', { text: done + ' / ' + total }), el('span', { text: '人已完成（' + rate + '%）' })
        ]),
        el('div', { class: 'cls-progressbar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(rate), 'aria-label': '完成率' }, [
          el('span', { class: 'cls-progressbar-fill', style: 'width:' + rate + '%' })
        ])
      ]));
      var list = el('div', { class: 'cls-sub-list' });
      (r.items || []).forEach(function (m) {
        var mb = memberRoleBadge(m.memberRole);
        list.appendChild(el('div', { class: 'cls-sub-row' }, [
          el('span', { class: 'cls-avatar-sm', 'aria-hidden': 'true', text: firstChar(m.displayName) }),
          el('div', { class: 'cls-sub-copy' }, [
            el('b', { text: m.displayName || '—' }),
            el('span', { class: mb.cls, text: mb.text })
          ]),
          el('div', { class: 'cls-sub-status' }, [
            el('span', { class: 'badge ' + (m.status === 'done' ? 'badge-ok' : 'badge-low'), text: m.status === 'done' ? '已完成' : '待完成' }),
            m.completedAt ? el('small', { text: CLUI.fmtDateTime(m.completedAt) }) : null
          ])
        ]));
      });
      body.appendChild(list);
    }).catch(function (e) {
      clear(body);
      body.appendChild(el('p', { class: 'acc-error', text: '加载提交明细失败：' + friendlyErr(e) }));
    });
  }
  function closeSubmissions() { $('cls-sub-backdrop').classList.add('hidden'); }

  /* ---------- 成员 ---------- */
  function renderMembers() {
    var manager = isManager(), owner = myRole() === 'owner', meId = state.me && state.me.user ? state.me.user.userId : '';
    $('cls-members-count').textContent = String(state.overview ? state.overview.memberCount : state.members.length);
    var box = $('cls-members-list'); clear(box);
    state.members.forEach(function (m) {
      var mb = memberRoleBadge(m.memberRole);
      var meta = [];
      if (m.role === 'teacher') { if (m.subject) meta.push(m.subject); if (m.teachGrade) meta.push('授课 ' + m.teachGrade); }
      else { if (m.grade) meta.push(m.grade); if (m.major) meta.push(m.major); }
      if (m.roleLabel) meta.unshift(m.roleLabel);
      var canRemove = manager && m.memberRole !== 'owner' && m.userId !== meId && (owner || m.memberRole !== 'teacher');
      box.appendChild(el('div', { class: 'cls-member-row' }, [
        el('span', { class: 'cls-avatar-md acc-c-' + (m.avatarColor || 'blue'), 'aria-hidden': 'true', text: firstChar(m.displayName) }),
        el('div', { class: 'cls-member-copy' }, [
          el('div', { class: 'cls-member-name-row' }, [
            el('b', { text: m.displayName || '—' }),
            el('span', { class: mb.cls, text: mb.text }),
            m.userId === meId ? el('span', { class: 'badge', text: '我' }) : null
          ]),
          el('div', { class: 'cls-member-meta', text: (meta.join(' · ') || '—') + ' · 加入于 ' + CLUI.fmtDateTime(m.joinedAt) })
        ]),
        canRemove ? el('button', {
          type: 'button', class: 'btn btn-sm btn-ghost cls-danger-ghost', text: '移出班级',
          onclick: function () { askRemoveMember(m); }
        }) : null
      ]));
    });
  }
  function askRemoveMember(m) {
    askConfirm('移出班级', '确定把「' + (m.displayName || '该成员') + '」移出班级吗？移出后对方将无法查看班级内容。', '移出班级', function () {
      return CLApi.removeClassMember(state.selectedId, m.userId).then(function () {
        CLUI.toast('已移出班级', 'ok');
        return refreshBundle();
      });
    });
  }

  /* ---------- 编辑 / 删除 / 退出 ---------- */
  function openEdit() {
    if (!isManager()) return;
    state.editOpen = true;
    renderDetail();
    setTimeout(function () { var n = $('cls-edit-name'); if (n) { n.focus(); n.scrollIntoView({ block: 'nearest' }); } }, 0);
  }
  function submitEdit(ev) {
    ev.preventDefault();
    showErr('cls-edit-error', '');
    var name = val('cls-edit-name');
    if (!name) { showErr('cls-edit-error', '班级名称不能为空。'); return; }
    var patch = { name: name, subject: val('cls-edit-subject'), grade: val('cls-edit-grade'), term: val('cls-edit-term'), description: val('cls-edit-desc') };
    var btn = $('cls-edit-save');
    setBusy(btn, true, '保存中…');
    CLApi.updateClass(state.selectedId, patch).then(function () {
      setBusy(btn, false);
      state.editOpen = false;
      CLUI.toast('班级信息已更新', 'ok');
      return loadClasses(state.selectedId);
    }).catch(function (e) { setBusy(btn, false); showErr('cls-edit-error', friendlyErr(e)); });
  }
  function askDeleteClass() {
    var c = state.detail; if (!c) return;
    askConfirm('删除班级', '确定删除「' + (c.name || '该班级') + '」吗？班级的公告、资源、任务与成员关系都会一并删除，且不可恢复。', '删除班级', function () {
      return CLApi.deleteClass(c.classId).then(function () {
        CLUI.toast('班级已删除', 'ok');
        state.selectedId = null; state.detail = null; state.overview = null; state.editOpen = false;
        $('cls-detail').classList.add('hidden');
        $('cls-empty-main').classList.remove('hidden');
        return loadClasses();
      });
    });
  }
  function askLeaveClass() {
    var c = state.detail; if (!c) return;
    askConfirm('退出班级', '确定退出「' + (c.name || '该班级') + '」吗？退出后需重新输入邀请码才能加入。', '退出班级', function () {
      return CLApi.leaveClass(c.classId).then(function () {
        CLUI.toast('已退出班级', 'ok');
        state.selectedId = null; state.detail = null; state.overview = null; state.editOpen = false;
        $('cls-detail').classList.add('hidden');
        $('cls-empty-main').classList.remove('hidden');
        return loadClasses();
      });
    });
  }

  /* ---------- 创建班级模态 ---------- */
  function openCreateModal() {
    if (roleMeta().role !== 'teacher') { CLUI.toast('仅教师账号可以创建班级', 'err'); return; }
    var old = $('cls-create-modal'); if (old) old.remove();
    var nameI = el('input', { type: 'text', id: 'cls-create-name', maxlength: '40', placeholder: '例如：软件测试 2024 级' });
    var subjS = el('select', { id: 'cls-create-subject' });
    (state.options.subjects || FALLBACK_OPTIONS.subjects).forEach(function (x) { subjS.appendChild(el('option', { value: x, text: x })); });
    subjS.value = roleMeta().subject && (state.options.subjects || FALLBACK_OPTIONS.subjects).indexOf(roleMeta().subject) >= 0 ? roleMeta().subject : subjS.value;
    var gradeS = el('select', { id: 'cls-create-grade' });
    (state.options.grades || FALLBACK_OPTIONS.grades).forEach(function (x) { gradeS.appendChild(el('option', { value: x, text: x })); });
    if (roleMeta().teachGrade) gradeS.value = roleMeta().teachGrade;
    var termI = el('input', { type: 'text', id: 'cls-create-term', maxlength: '20', placeholder: '如：2026 秋' });
    var descI = el('input', { type: 'text', id: 'cls-create-desc', maxlength: '160', placeholder: '如：周三晚答疑，作业周五前提交' });
    var errP = el('p', { id: 'cls-create-error', class: 'acc-error hidden', role: 'alert' });
    var cancel = el('button', { type: 'button', id: 'cls-create-cancel', class: 'btn btn-ghost', text: '取消' });
    var ok = el('button', { type: 'submit', id: 'cls-create-submit', class: 'btn btn-primary', text: '创建并生成邀请码' });
    var form = el('form', { id: 'cls-create-form', novalidate: true }, [
      el('div', { class: 'cls-form-grid' }, [
        el('label', { class: 'acc-field cls-field-span2', for: 'cls-create-name' }, [el('span', { class: 'cls-field-label', text: '班级名称 ' }), nameI]),
        el('label', { class: 'acc-field', for: 'cls-create-subject' }, [el('span', { class: 'cls-field-label', text: '学科' }), subjS]),
        el('label', { class: 'acc-field', for: 'cls-create-grade' }, [el('span', { class: 'cls-field-label', text: '年级' }), gradeS]),
        el('label', { class: 'acc-field', for: 'cls-create-term' }, [el('span', { class: 'cls-field-label', text: '学期（可选）' }), termI]),
        el('label', { class: 'acc-field', for: 'cls-create-desc' }, [el('span', { class: 'cls-field-label', text: '简介（可选）' }), descI])
      ]),
      errP,
      el('div', { class: 'cls-form-actions' }, [cancel, ok])
    ]);
    var box = el('div', { class: 'modal-box cls-create-box', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'cls-create-title' }, [
      el('div', { class: 'cls-card-eyebrow', text: 'NEW CLASS' }),
      el('h3', { id: 'cls-create-title', text: '创建班级' }),
      el('p', { class: 'muted', text: '创建后系统自动生成 6 位邀请码（CL 开头）；你将成为班级创建者，可管理公告、资源与任务。' }),
      form
    ]);
    var overlay = el('div', { id: 'cls-create-modal', class: 'modal-overlay' }, [box]);
    document.body.appendChild(overlay);
    cancel.addEventListener('click', function () { overlay.remove(); });
    overlay.addEventListener('click', function (e) { if (e.target === overlay) overlay.remove(); });
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      showErr('cls-create-error', '');
      var name = nameI.value.trim();
      if (!name) { showErr('cls-create-error', '请输入班级名称。'); nameI.focus(); return; }
      setBusy(ok, true, '创建中…');
      CLApi.createClass({ name: name, subject: subjS.value, grade: gradeS.value, term: termI.value.trim(), description: descI.value.trim() }).then(function (c) {
        overlay.remove();
        CLUI.toast('班级已创建，邀请码：' + (c.inviteCode || '—'), 'ok');
        return loadClasses(c.classId);
      }).catch(function (err) {
        setBusy(ok, false);
        showErr('cls-create-error', friendlyErr(err));
      });
    });
    nameI.focus();
  }

  /* ---------- 确认模态 ---------- */
  function askConfirm(title, msg, okLabel, cb) {
    state.confirmCb = cb;
    $('cls-confirm-title').textContent = title || '确认操作';
    $('cls-confirm-msg').textContent = msg || '';
    var ok = $('cls-confirm-ok');
    ok.textContent = okLabel || '确认'; ok.disabled = false;
    $('cls-confirm-backdrop').classList.remove('hidden');
    $('cls-confirm-cancel').focus();
  }
  function closeConfirm() {
    $('cls-confirm-backdrop').classList.add('hidden');
    state.confirmCb = null;
    var ok = $('cls-confirm-ok'); ok.disabled = false;
  }
  function runConfirm() {
    var cb = state.confirmCb; if (!cb) return;
    var ok = $('cls-confirm-ok');
    ok.disabled = true;
    Promise.resolve().then(cb).then(function () { ok.disabled = false; closeConfirm(); }).catch(function (e) {
      ok.disabled = false;
      CLUI.toast('操作失败：' + friendlyErr(e), 'err');
    });
  }

  /* ---------- 复制邀请码 ---------- */
  function copyInvite() {
    var code = state.detail && state.detail.inviteCode;
    if (!code) { CLUI.toast('暂无可复制的邀请码', 'err'); return; }
    function fallback() {
      try {
        var ta = document.createElement('textarea');
        ta.value = code; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        var ok = document.execCommand('copy');
        ta.remove();
        if (ok) CLUI.toast('邀请码已复制：' + code, 'ok');
        else CLUI.toast('复制失败，请手动记下邀请码：' + code, 'err');
      } catch (e) { CLUI.toast('复制失败，请手动记下邀请码：' + code, 'err'); }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(code).then(function () { CLUI.toast('邀请码已复制：' + code, 'ok'); }, fallback);
    } else fallback();
  }

  /* ---------- 事件绑定 ---------- */
  function bind() {
    $('cls-join-form').addEventListener('submit', function (e) {
      e.preventDefault();
      showErr('cls-join-error', '');
      var code = val('cls-join-code');
      if (!code) { showErr('cls-join-error', '请输入邀请码。'); return; }
      var btn = $('cls-join-btn');
      setBusy(btn, true, '加入中…');
      CLApi.joinClass(code).then(function (c) {
        setBusy(btn, false);
        $('cls-join-code').value = '';
        CLUI.toast('已加入「' + (c.name || '班级') + '」', 'ok');
        return loadClasses(c.classId);
      }).catch(function (err) {
        setBusy(btn, false);
        showErr('cls-join-error', friendlyErr(err));
      });
    });
    $('cls-create-open').addEventListener('click', openCreateModal);

    Array.prototype.forEach.call(document.querySelectorAll('.cls-tab'), function (b) {
      b.addEventListener('click', function () { setTab(b.getAttribute('data-cls-tab')); });
    });
    $('cls-panel-overview').addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('[data-goto-tab]') : null;
      if (b) setTab(b.getAttribute('data-goto-tab'));
    });

    $('cls-copy-code').addEventListener('click', copyInvite);
    $('cls-edit-btn').addEventListener('click', function () {
      if (state.editOpen) { state.editOpen = false; renderDetail(); }
      else openEdit();
    });
    $('cls-edit-cancel').addEventListener('click', function () { state.editOpen = false; renderDetail(); });
    $('cls-edit-form').addEventListener('submit', submitEdit);
    $('cls-delete-btn').addEventListener('click', askDeleteClass);
    $('cls-leave-btn').addEventListener('click', askLeaveClass);

    $('cls-ann-form').addEventListener('submit', submitAnnouncement);
    Array.prototype.forEach.call(document.querySelectorAll('.cls-res-mode'), function (b) {
      b.addEventListener('click', function () { state.resMode = b.getAttribute('data-res-mode') === 'link' ? 'link' : 'public'; applyResMode(); if (state.resMode === 'public') ensurePublicResources(val('cls-res-search')); });
    });
    var searchTimer = null;
    $('cls-res-search').addEventListener('input', function () {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () { ensurePublicResources(val('cls-res-search')); }, 320);
    });
    $('cls-res-public-select').addEventListener('change', function () { state.publicResourceId = $('cls-res-public-select').value; });
    $('cls-res-submit').addEventListener('click', submitPublicResource);
    $('cls-res-link-submit').addEventListener('click', submitLinkResource);
    $('cls-task-form').addEventListener('submit', submitTask);

    $('cls-sub-close').addEventListener('click', closeSubmissions);
    $('cls-sub-backdrop').addEventListener('click', function (e) { if (e.target === $('cls-sub-backdrop')) closeSubmissions(); });
    $('cls-confirm-cancel').addEventListener('click', closeConfirm);
    $('cls-confirm-ok').addEventListener('click', runConfirm);
    $('cls-confirm-backdrop').addEventListener('click', function (e) { if (e.target === $('cls-confirm-backdrop')) closeConfirm(); });

    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      var cm = $('cls-create-modal'); if (cm) { cm.remove(); return; }
      if (!$('cls-confirm-backdrop').classList.contains('hidden')) { closeConfirm(); return; }
      if (!$('cls-sub-backdrop').classList.contains('hidden')) closeSubmissions();
    });

    window.addEventListener('cl-auth', function (e) {
      var d = e.detail || {};
      if (!d.user && state.me) {
        state.me = null; showLoginRequired('你已退出登录，请重新登录后使用班级组织。');
      } else if (d.user && !state.me) {
        boot();
      }
    });
    window.addEventListener('cl-mode', function () {
      if (CLApi.isOffline() && state.me) showOffline();
    });
  }

  bind();
  boot();
})();