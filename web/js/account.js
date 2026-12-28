/* 课镜 ClassLens · 账号中心逻辑（v0.7.0-draft）
 * - 在线：注册 / 登录 / 退出 / 身份档案编辑 / 改密 / 个性化推荐预览；
 * - 离线：诚实提示不可用（不伪造登录态与推荐），支持重新检测连接；
 * - 依赖 CLApi / CLUI / CLTopbar；登录成功支持 ?next=classes.html 等同源跳转。 */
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
    roles: [{ key: 'student', label: '学生' }, { key: 'teacher', label: '教师' }],
    grades: ['大一', '大二', '大三', '大四', '研究生'],
    subjects: ['软件工程', '软件测试', '高等数学', '大学英语', '通识'],
    majors: ['软件工程', '数学', '大学英语', '通识'],
    avatarColors: ['blue', 'green', 'amber', 'rose', 'violet', 'cyan']
  };
  var ROLE_DESC = {
    student: '学生：按「年级 + 专业」推荐课程与学习资源；公共教师资源同样可自由查阅。',
    teacher: '教师：按「学科 + 授课年级 + 教学重点」推荐备课、课堂讲授、作业与测评、复习资源，并可创建班级。'
  };

  var state = {
    options: null,
    me: null,
    authTab: 'login',
    regRole: 'student',
    editRole: 'student',
    regColor: 'blue',
    editColor: 'blue',
    next: ''
  };

  CLUI.initBanner();
  CLTopbar.init('account');

  function sanitizeNext(raw) {
    var s = String(raw || '').trim();
    if (!s) return '';
    if (!/^(index|resources|assessment|classes|record|lesson|account)\.html(\?[^#]*)?(#.*)?$/i.test(s)) return '';
    if (/^account\.html/i.test(s)) return '';
    return s;
  }

  function friendlyErr(e) {
    if (!e) return '操作失败，请稍后重试';
    if (e.offline) return e.message || '离线演示模式：该功能需要连接后端服务后重试。';
    if (e.code === 'INVALID_CREDENTIALS' || e.status === 401) return '用户名或密码不正确，请重新输入。';
    if (e.code === 'USERNAME_TAKEN') return '该用户名已被注册，请换一个用户名。';
    if (e.code === 'AUTH_BAD_USERNAME') return '用户名需为 3~24 位中文、字母、数字或下划线。';
    if (e.code === 'AUTH_BAD_PASSWORD') return '密码长度需为 6~64 位。';
    if (e.code === 'AUTH_BAD_GRADE') return '年级仅支持：大一 / 大二 / 大三 / 大四 / 研究生。';
    if (e.code === 'AUTH_BAD_SUBJECT') return '任教学科不在可选范围内，请重新选择。';
    if (e.code === 'AUTH_REQUIRED' || e.code === 'AUTH_INVALID') return '登录已失效，请重新登录。';
    return e.message || '操作失败，请稍后重试';
  }

  function setHero(a, b, c) {
    if ($('acc-hero-state')) $('acc-hero-state').textContent = a;
    if ($('acc-hero-role')) $('acc-hero-role').textContent = b;
    if ($('acc-hero-rec')) $('acc-hero-rec').textContent = c;
  }
  function showOnly(id) {
    ['acc-loading', 'acc-offline', 'acc-auth-wrap', 'acc-dash-wrap'].forEach(function (x) {
      var n = $(x); if (n) n.classList.toggle('hidden', x !== id);
    });
  }

  function opts() { return state.options || FALLBACK_OPTIONS; }
  function fillSelect(id, items, value) {
    var s = $(id);
    if (!s) return;
    clear(s);
    (items || []).forEach(function (it) {
      s.appendChild(el('option', { value: it, text: it, selected: it === value ? '' : null }));
    });
    if (value && s.value !== value && (items || []).indexOf(value) >= 0) s.value = value;
  }
  function populateOptions() {
    var o = opts();
    var defGrade = (o.grades && o.grades[2]) || '大三';
    fillSelect('reg-grade', o.grades, defGrade);
    fillSelect('reg-major', o.majors, (o.majors && o.majors[0]) || '软件工程');
    fillSelect('reg-subject', o.subjects, (o.subjects && o.subjects[1]) || '软件测试');
    fillSelect('reg-teach-grade', o.grades, defGrade);
    fillSelect('edit-grade', o.grades, defGrade);
    fillSelect('edit-major', o.majors, (o.majors && o.majors[0]) || '软件工程');
    fillSelect('edit-subject', o.subjects, (o.subjects && o.subjects[1]) || '软件测试');
    fillSelect('edit-teach-grade', o.grades, defGrade);
  }

  /* ---------- 注册：身份/颜色切换 ---------- */
  function setRegRole(role) {
    state.regRole = role === 'teacher' ? 'teacher' : 'student';
    Array.prototype.forEach.call(document.querySelectorAll('#reg-role-opts .acc-role-btn'), function (b) {
      var on = b.getAttribute('data-role') === state.regRole;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', String(on));
    });
    $('reg-student-fields').classList.toggle('hidden', state.regRole !== 'student');
    $('reg-teacher-fields').classList.toggle('hidden', state.regRole !== 'teacher');
    $('reg-role-desc').textContent = ROLE_DESC[state.regRole];
  }
  function setColors(groupId, color, which) {
    var box = $(groupId);
    if (!box) return;
    var allowed = opts().avatarColors || FALLBACK_OPTIONS.avatarColors;
    if (allowed.indexOf(color) < 0) color = allowed[0] || 'blue';
    if (which === 'reg') state.regColor = color; else state.editColor = color;
    Array.prototype.forEach.call(box.querySelectorAll('.acc-color-btn'), function (b) {
      var on = b.getAttribute('data-color') === color;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', String(on));
    });
  }
  function setEditRole(role) {
    state.editRole = role === 'teacher' ? 'teacher' : 'student';
    $('edit-student-fields').classList.toggle('hidden', state.editRole !== 'student');
    $('edit-teacher-fields').classList.toggle('hidden', state.editRole !== 'teacher');
  }

  function setAuthTab(tab) {
    state.authTab = tab === 'register' ? 'register' : 'login';
    Array.prototype.forEach.call(document.querySelectorAll('.acc-auth-tab'), function (b) {
      var on = b.getAttribute('data-acc-tab') === state.authTab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', String(on));
    });
    $('acc-login-pane').classList.toggle('hidden', state.authTab !== 'login');
    $('acc-register-pane').classList.toggle('hidden', state.authTab !== 'register');
    showErr('login-error', ''); showErr('register-error', '');
    if (state.authTab === 'login' && $('login-username')) $('login-username').focus();
    else if ($('reg-username')) $('reg-username').focus();
  }

  function showAuth() {
    state.me = null;
    showOnly('acc-auth-wrap');
    setHero('未登录', '—', '待登录');
    setAuthTab(state.authTab || 'login');
  }
  function showOffline(e) {
    showOnly('acc-offline');
    var reason = (e && e.message) || (window.CLApi && CLApi.state && CLApi.state.reason) || '';
    $('acc-offline-reason').textContent = reason ? ('原因：' + reason) : '';
    setHero('离线', '—', '不可用');
  }

  /* ---------- 个性化推荐预览 ---------- */
  function renderRecLoading() {
    var list = $('acc-rec-list'); clear(list);
    for (var i = 0; i < 2; i++) list.appendChild(el('div', { class: 'rec-card rec-card-skeleton', 'aria-hidden': 'true' }, [
      el('div', { class: 'rec-sk-line rec-sk-40' }),
      el('div', { class: 'rec-sk-line rec-sk-90' }),
      el('div', { class: 'rec-sk-line rec-sk-70' }),
      el('div', { class: 'rec-sk-line rec-sk-55' })
    ]));
  }
  function loadRecommendations(force) {
    if (!state.me) return;
    var badge = $('acc-rec-provider'), summary = $('acc-rec-summary'), list = $('acc-rec-list');
    if (force) {
      badge.textContent = '加载中'; badge.className = 'badge';
      summary.textContent = '正在根据你的身份与学习行为生成推荐…';
      renderRecLoading();
    }
    CLApi.getRecommendations({ scene: 'home', limit: 4 }).then(function (r) {
      renderRecommendations(r);
    }).catch(function (e) {
      badge.textContent = '加载失败'; badge.className = 'badge badge-low'; badge.title = friendlyErr(e);
      summary.textContent = friendlyErr(e);
      clear(list);
      list.appendChild(el('div', { class: 'rec-empty' }, [
        el('p', { text: '个性化推荐暂时无法加载：' + friendlyErr(e) }),
        el('button', { type: 'button', class: 'btn btn-sm', text: '重新加载推荐', onclick: function () { loadRecommendations(true); } })
      ]));
    });
  }
  function renderRecommendations(r) {
    var badge = $('acc-rec-provider'), summary = $('acc-rec-summary'), list = $('acc-rec-list');
    if (!r) { summary.textContent = '暂无推荐数据'; return; }
    var isAi = r.provider === 'dashscope';
    badge.textContent = isAi ? 'DashScope 真模型推荐' : '规则推荐（非真模型）';
    badge.className = 'badge ' + (isAi ? 'badge-ok' : 'badge-low');
    badge.title = (r.providerLabel || '') + (r.note ? ' · ' + r.note : '');
    var ps = r.profileSummary || {};
    var who = ps.role === 'teacher'
      ? ('教师 · ' + (ps.subject || '—') + ' · 授课 ' + (ps.teachGrade || '—'))
      : ('学生 · ' + (ps.grade || '—') + ' · ' + (ps.major || '—'));
    var b = r.behavior || {};
    var s = '依据：' + who + '；从 ' + (r.totalCandidates != null ? r.totalCandidates : '—') + ' 条公共候选中精选 ' + (r.items ? r.items.length : 0) + ' 条。';
    if (b.wrongTopics && b.wrongTopics.length) s += ' 近期错题薄弱点：' + b.wrongTopics.join('、') + '。';
    if (r.cached) s += '（命中 5 分钟缓存）';
    if (r.note) s += ' ' + r.note;
    summary.textContent = s;

    clear(list);
    var items = r.items || [];
    if (!items.length) {
      list.appendChild(el('div', { class: 'rec-empty', text: '暂无可推荐资源：请确认身份档案中的年级/专业或学科已填写完整。' }));
      return;
    }
    items.forEach(function (it) {
      var tags = [];
      if (it.grade) tags.push(it.grade);
      if (it.subject) tags.push(it.subject);
      if (it.teachStage) tags.push(it.teachStage);
      if (it.difficulty) tags.push(it.difficulty);
      var href = 'resources.html?q=' + encodeURIComponent(it.title || '');
      var card = el('article', { class: 'rec-card' }, [
        el('div', { class: 'rec-card-top' }, [
          el('span', { class: 'rec-kind', text: ({ doc: '📘 文档', article: '📄 文章', video: '🎬 视频', tool: '🧰 工具', course: '🎓 课程' }[it.kind] || '🔗 资源') }),
          el('span', { class: 'rec-score', text: it.provider === 'dashscope' ? 'AI 推荐' : '规则匹配' })
        ]),
        el('h3', { class: 'rec-title' }, [
          el('a', { href: href, text: it.title || '未命名资源' })
        ]),
        el('p', { class: 'rec-reason', text: it.reason || '与你的身份匹配' }),
        el('p', { class: 'rec-summary', text: it.summary || it.note || '' }),
        el('div', { class: 'rec-tags' }, tags.map(function (t) { return el('span', { class: 'rec-tag', text: t }); })),
        el('div', { class: 'rec-card-foot' }, [
          el('span', { class: 'rec-match', text: (it.matchTags || []).slice(0, 2).join(' · ') }),
          el('a', { class: 'rec-link', href: href, text: '去资源库查看 →' })
        ])
      ]);
      list.appendChild(card);
    });
  }

  /* ---------- 已登录工作台 ---------- */
  function identityText(p) {
    if (!p) return '—';
    if (p.role === 'teacher') return '教师 · ' + (p.subject || '未设置学科') + (p.teachGrade ? ' · 授课 ' + p.teachGrade : '');
    return '学生 · ' + (p.grade || '—') + ' · ' + (p.major || '—');
  }
  function renderIdGrid(p) {
    var grid = $('acc-id-grid'); clear(grid);
    var cells = p.role === 'teacher' ? [
      ['身份', '教师'],
      ['任教学科', p.subject || '未设置'],
      ['授课年级', p.teachGrade || '未设置'],
      ['教学重点', p.teachingFocus || '未填写'],
      ['学校', p.school || '未填写'],
      ['简介', p.bio || '未填写']
    ] : [
      ['身份', '学生'],
      ['年级', p.grade || '未设置'],
      ['专业', p.major || '未设置'],
      ['学习目标', p.learningGoal || '未填写'],
      ['学校', p.school || '未填写'],
      ['简介', p.bio || '未填写']
    ];
    cells.forEach(function (c) {
      grid.appendChild(el('div', { class: 'acc-id-cell' }, [
        el('dt', { text: c[0] }), el('dd', { text: c[1] })
      ]));
    });
  }
  function fillDashboard() {
    var me = state.me; if (!me || !me.user || !me.profile) return;
    var p = me.profile, u = me.user;
    var av = $('acc-avatar');
    av.className = 'acc-avatar acc-c-' + (p.avatarColor || 'blue');
    av.textContent = firstChar(p.displayName);
    $('acc-display-name').textContent = p.displayName || '同学';
    $('acc-role-badge').textContent = p.roleLabel || (p.role === 'teacher' ? '教师' : '学生');
    $('acc-profile-meta').textContent = '@' + (u.username || '') + ' · ' + identityText(p) + (p.school ? ' · ' + p.school : '');
    renderIdGrid(p);
    setHero('已登录', p.roleLabel || (p.role === 'teacher' ? '教师' : '学生'), '已开启');

    // 档案编辑表单
    $('edit-display-name').value = p.displayName || '';
    $('edit-role').value = p.role === 'teacher' ? 'teacher' : 'student';
    $('edit-school').value = p.school || '';
    fillSelect('edit-grade', opts().grades, p.grade || opts().grades[2] || '大三');
    fillSelect('edit-major', opts().majors, p.major || opts().majors[0] || '软件工程');
    $('edit-learning-goal').value = p.learningGoal || '';
    fillSelect('edit-subject', opts().subjects, p.subject || opts().subjects[1] || '软件测试');
    fillSelect('edit-teach-grade', opts().grades, p.teachGrade || opts().grades[2] || '大三');
    $('edit-teaching-focus').value = p.teachingFocus || '';
    $('edit-bio').value = p.bio || '';
    setEditRole(p.role === 'teacher' ? 'teacher' : 'student');
    setColors('edit-color-opts', p.avatarColor || 'blue', 'edit');
    $('acc-edit-form').classList.add('hidden');
    $('acc-edit-toggle').setAttribute('aria-expanded', 'false');
    showErr('edit-error', '');

    // 账号安全
    $('acc-username').textContent = u.username || '—';
    $('acc-created-at').textContent = u.createdAt ? CLUI.fmtDateTime(u.createdAt) : '—';
    ['pwd-old', 'pwd-new', 'pwd-confirm'].forEach(function (id) { if ($(id)) $(id).value = ''; });
    showErr('pwd-error', '');
  }
  function enterDashboard(d, redirect) {
    if (!d || !d.user || !d.profile) { showAuth(); return; }
    state.me = d;
    if (redirect && state.next) {
      window.location.href = state.next;
      return;
    }
    showOnly('acc-dash-wrap');
    fillDashboard();
    loadRecommendations(true);
  }
  function updateMeFromAuth(e) {
    var d = e.detail || {};
    if (d.user && d.profile) {
      if (state.me) { state.me = { user: d.user, profile: d.profile }; fillDashboard(); }
    } else if (state.me) {
      // 顶栏退出登录 → 本页切回登录/注册
      showAuth();
    }
  }

  /* ---------- 动作 ---------- */
  function boot() {
    showOnly('acc-loading');
    showErr('login-error', ''); showErr('register-error', '');
    CLApi.probe().then(function (st) {
      if (!st || !st.reachable) { showOffline(); return; }
      var optP = CLApi.getAuthOptions().catch(function () { return FALLBACK_OPTIONS; });
      var meP = CLApi.getToken() ? CLApi.authMe() : Promise.resolve(null);
      return Promise.all([optP, meP]).then(function (arr) {
        state.options = arr[0] || FALLBACK_OPTIONS;
        populateOptions();
        var me = arr[1];
        if (me) enterDashboard(me, true); else showAuth();
      });
    }).catch(function (e) {
      if (e && e.offline) { showOffline(e); return; }
      state.options = state.options || FALLBACK_OPTIONS;
      populateOptions();
      showAuth();
      CLUI.toast('账号信息加载失败：' + friendlyErr(e), 'err');
    });
  }

  function submitLogin(ev) {
    ev.preventDefault();
    showErr('login-error', '');
    var u = val('login-username'), p = val('login-password');
    if (!u || !p) { showErr('login-error', '请输入用户名和密码。'); return; }
    var btn = $('login-submit');
    setBusy(btn, true, '正在登录…');
    CLApi.authLogin({ username: u, password: p }).then(function (d) {
      setBusy(btn, false);
      $('login-password').value = '';
      CLUI.toast('登录成功，欢迎回来 ' + (d.profile && d.profile.displayName ? d.profile.displayName : '') + '！', 'ok');
      enterDashboard(d, true);
    }).catch(function (e) {
      setBusy(btn, false);
      showErr('login-error', friendlyErr(e));
      if (e && e.offline) showOffline(e);
    });
  }

  function submitRegister(ev) {
    ev.preventDefault();
    showErr('register-error', '');
    var username = val('reg-username'), displayName = val('reg-display-name'), password = val('reg-password');
    if (!/^[A-Za-z0-9_\u4e00-\u9fff]{3,24}$/.test(username)) { showErr('register-error', '用户名需为 3~24 位中文、字母、数字或下划线。'); return; }
    if (!password || password.length < 6 || password.length > 64) { showErr('register-error', '密码长度需为 6~64 位。'); return; }
    if (displayName && (displayName.length < 1 || displayName.length > 24)) { showErr('register-error', '显示名最多 24 字。'); return; }
    var payload = { username: username, password: password, displayName: displayName || username, role: state.regRole, avatarColor: state.regColor };
    if (state.regRole === 'student') {
      payload.grade = val('reg-grade'); payload.major = val('reg-major'); payload.learningGoal = val('reg-learning-goal');
      if (!payload.grade || !payload.major) { showErr('register-error', '请选择年级与专业。'); return; }
    } else {
      payload.subject = val('reg-subject'); payload.teachGrade = val('reg-teach-grade'); payload.teachingFocus = val('reg-teaching-focus');
      if (!payload.subject || !payload.teachGrade) { showErr('register-error', '请选择任教学科与授课年级。'); return; }
    }
    var btn = $('register-submit');
    setBusy(btn, true, '正在注册…');
    CLApi.authRegister(payload).then(function (d) {
      setBusy(btn, false);
      $('reg-password').value = '';
      CLUI.toast('注册成功，已自动登录', 'ok');
      enterDashboard(d, true);
    }).catch(function (e) {
      setBusy(btn, false);
      showErr('register-error', friendlyErr(e));
      if (e && e.offline) showOffline(e);
    });
  }

  function submitEdit(ev) {
    ev.preventDefault();
    showErr('edit-error', '');
    var role = val('edit-role') === 'teacher' ? 'teacher' : 'student';
    var displayName = val('edit-display-name');
    if (!displayName) { showErr('edit-error', '显示名不能为空。'); return; }
    var patch = {
      displayName: displayName, role: role, school: val('edit-school'), bio: val('edit-bio'),
      avatarColor: state.editColor
    };
    if (role === 'student') {
      patch.grade = val('edit-grade'); patch.major = val('edit-major'); patch.learningGoal = val('edit-learning-goal');
      patch.subject = ''; patch.teachGrade = ''; patch.teachingFocus = '';
      if (!patch.grade || !patch.major) { showErr('edit-error', '请选择年级与专业。'); return; }
    } else {
      patch.subject = val('edit-subject'); patch.teachGrade = val('edit-teach-grade'); patch.teachingFocus = val('edit-teaching-focus');
      patch.grade = ''; patch.major = ''; patch.learningGoal = '';
      if (!patch.subject || !patch.teachGrade) { showErr('edit-error', '请选择任教学科与授课年级。'); return; }
    }
    var btn = $('edit-save');
    setBusy(btn, true, '正在保存…');
    CLApi.updateAuthProfile(patch).then(function (d) {
      setBusy(btn, false);
      state.me = d;
      fillDashboard();
      populateOptions();
      CLUI.toast('身份档案已更新，正在按新身份重新生成推荐', 'ok');
      loadRecommendations(true);
    }).catch(function (e) {
      setBusy(btn, false);
      showErr('edit-error', friendlyErr(e));
    });
  }

  function submitPassword(ev) {
    ev.preventDefault();
    showErr('pwd-error', '');
    var oldP = val('pwd-old'), newP = val('pwd-new'), confirmP = val('pwd-confirm');
    if (!oldP) { showErr('pwd-error', '请输入原密码。'); return; }
    if (!newP || newP.length < 6 || newP.length > 64) { showErr('pwd-error', '新密码长度需为 6~64 位。'); return; }
    if (newP !== confirmP) { showErr('pwd-error', '两次输入的新密码不一致。'); return; }
    if (newP === oldP) { showErr('pwd-error', '新密码不能与原密码相同。'); return; }
    var btn = $('pwd-submit');
    setBusy(btn, true, '正在修改…');
    CLApi.changePassword(oldP, newP).then(function (d) {
      setBusy(btn, false);
      state.me = { user: d.user, profile: d.profile };
      fillDashboard();
      CLUI.toast('密码已修改，旧会话已失效并已刷新当前会话', 'ok');
    }).catch(function (e) {
      setBusy(btn, false);
      showErr('pwd-error', friendlyErr(e));
    });
  }

  /* ---------- 事件绑定 ---------- */
  function bind() {
    Array.prototype.forEach.call(document.querySelectorAll('.acc-auth-tab'), function (b) {
      b.addEventListener('click', function () { setAuthTab(b.getAttribute('data-acc-tab')); });
    });
    $('acc-go-register').addEventListener('click', function () { setAuthTab('register'); });
    Array.prototype.forEach.call(document.querySelectorAll('#reg-role-opts .acc-role-btn'), function (b) {
      b.addEventListener('click', function () { setRegRole(b.getAttribute('data-role')); });
    });
    $('reg-color-opts').addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.acc-color-btn') : null;
      if (b) setColors('reg-color-opts', b.getAttribute('data-color'), 'reg');
    });
    $('edit-color-opts').addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.acc-color-btn') : null;
      if (b) setColors('edit-color-opts', b.getAttribute('data-color'), 'edit');
    });
    $('edit-role').addEventListener('change', function () { setEditRole($('edit-role').value); });
    $('login-form').addEventListener('submit', submitLogin);
    $('register-form').addEventListener('submit', submitRegister);
    $('acc-edit-form').addEventListener('submit', submitEdit);
    $('pwd-form').addEventListener('submit', submitPassword);
    $('acc-edit-toggle').addEventListener('click', function () {
      var form = $('acc-edit-form');
      var open = form.classList.toggle('hidden') === false;
      $('acc-edit-toggle').setAttribute('aria-expanded', String(open));
      if (open) { showErr('edit-error', ''); $('edit-display-name').focus(); }
    });
    $('edit-cancel').addEventListener('click', function () {
      $('acc-edit-form').classList.add('hidden');
      $('acc-edit-toggle').setAttribute('aria-expanded', 'false');
      showErr('edit-error', '');
      if (state.me) fillDashboard();
    });
    $('acc-rec-refresh').addEventListener('click', function () { loadRecommendations(true); });
    $('acc-retry').addEventListener('click', function () {
      try { localStorage.removeItem('classlens.forceOffline'); } catch (e) { /* ignore */ }
      CLApi.setForceOffline(false);
      CLUI.toast('已关闭强制离线，正在重新检测连接…', 'ok');
      boot();
    });
    window.addEventListener('cl-auth', updateMeFromAuth);
    window.addEventListener('cl-mode', function () {
      if (CLApi.isOffline() && state.me) {
        // 网络断开：保留本页可见内容但不伪造在线，顶栏横幅会显示离线演示模式
      }
    });
  }

  state.next = sanitizeNext(CLUI.qs('next'));
  state.options = FALLBACK_OPTIONS;
  populateOptions();
  setRegRole('student');
  setColors('reg-color-opts', 'blue', 'reg');
  setColors('edit-color-opts', 'blue', 'edit');
  bind();
  boot();
})();