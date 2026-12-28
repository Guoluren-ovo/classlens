/**
 * 课镜 ClassLens · 共享顶栏（深 navy）＋账号/演示画像下拉卡。
 * 依赖 CLApi / CLUI。渲染到 #topbar-slot；#mode-chip 由 CLUI.renderBanner 驱动。
 *
 * v0.7.0-draft 账号口径：
 *  - 在线且带 Bearer 会话：显示真实账号（学生：年级/专业；教师：学科/授课年级），
 *    数据（错题本/我的资料/班级/推荐）按账号隔离存于服务端 SQLite；
 *  - 未登录 / 离线演示：保持单用户演示画像与既有「编辑画像」模态（兼容旧流程），
 *    明确标注未登录，不伪造账号态。
 */
(function () {
  'use strict';
  var el = CLUI.el;
  var profile = null; // 旧 /profile（演示或账号统计：等级/积分/连续签到）
  var auth = { user: null, profile: null, loaded: false };
  var refreshingProfile = false;

  var NAV = [
    { key: 'home', label: '首页', href: 'index.html' },
    { key: 'center', label: '学习中心', href: 'index.html#learning-center' },
    { key: 'record', label: '课堂实录', href: 'record.html' },
    { key: 'assessment', label: '测评', href: 'assessment.html' },
    { key: 'resources', label: '资源库', href: 'resources.html' },
    { key: 'classes', label: '班级', href: 'classes.html' }
  ];
  var TAB_ICONS = { home: '🏠', center: '📚', record: '🎙', assessment: '📝', resources: '🗂', classes: '👥' };

  /* ---------- 亮暗主题（规范§5：localStorage 记忆，默认亮） ---------- */
  var THEME_KEY = 'classlens.theme';
  function currentTheme() {
    try { return localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light'; } catch (e) { return 'light'; }
  }
  function applyTheme(t) {
    if (t === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
    else document.documentElement.removeAttribute('data-theme');
    var btn = document.getElementById('theme-toggle-btn');
    if (btn) {
      btn.textContent = t === 'dark' ? '☀' : '🌙';
      btn.setAttribute('aria-label', t === 'dark' ? '切换到亮色模式' : '切换到暗色模式');
      btn.title = t === 'dark' ? '切换到亮色模式' : '切换到暗色模式';
      btn.setAttribute('aria-pressed', String(t === 'dark'));
    }
  }
  applyTheme(currentTheme()); // 脚本求值即应用，避免暗色记忆用户闪白

  function avatarChar(p) {
    var n = (p && p.displayName) || '演示';
    return n.trim().charAt(0) || '镜';
  }
  function isLoggedIn() { return !!(auth.user && auth.profile); }
  function identityLine(p) {
    if (!p) return '未登录';
    if (p.role === 'teacher') {
      var t = '教师 · ' + (p.subject || '未设置学科');
      if (p.teachGrade) t += ' · 授课 ' + p.teachGrade;
      return t;
    }
    return '学生 · ' + (p.grade || '—') + ' · ' + (p.major || '—');
  }
  function updateAvatarBtn() {
    var ab = document.getElementById('avatar-btn');
    if (!ab) return;
    var p = isLoggedIn() ? auth.profile : profile;
    ab.textContent = avatarChar(p);
    ab.classList.toggle('logged-in', isLoggedIn());
    ab.title = isLoggedIn()
      ? ('已登录：' + (auth.user.username || '') + ' · 账号中心')
      : '未登录 · 演示画像（点击查看/登录账号）';
    ab.setAttribute('aria-label', ab.title);
  }

  function buildTopbar(active) {
    var slot = document.getElementById('topbar-slot');
    if (!slot) return;
    slot.innerHTML = '';

    var brand = el('a', { class: 'topbar-brand', href: 'index.html', title: '课镜 ClassLens · 可验证的 AI 课堂记录' }, [
      el('span', { class: 'logo-mark', text: '镜' }),
      el('span', { class: 'logo-text', html: '课镜 <em>ClassLens</em>' })
    ]);

    var nav = el('nav', { class: 'topbar-nav', 'aria-label': '主导航' });
    NAV.forEach(function (n) {
      nav.appendChild(el('a', {
        href: n.href, 'data-nav': n.key,
        class: 'topnav-link' + (n.key === active ? ' active' : ''),
        text: n.label
      }));
    });

    var modeChip = el('span', { id: 'mode-chip', class: 'mode-chip', text: '后端状态未知' });
    var themeBtn = el('button', {
      id: 'theme-toggle-btn', class: 'theme-toggle', type: 'button',
      'aria-pressed': 'false', text: '🌙', title: '切换到暗色模式',
      onclick: function () {
        var next = currentTheme() === 'dark' ? 'light' : 'dark';
        try { localStorage.setItem(THEME_KEY, next); } catch (e) { /* 隐私模式降级：仅本次生效 */ }
        applyTheme(next);
        window.dispatchEvent(new CustomEvent('cl-theme-change', { detail: { theme: next } }));
      }
    });
    var avatarBtn = el('button', {
      id: 'avatar-btn', class: 'avatar-btn', 'aria-haspopup': 'true', 'aria-expanded': 'false',
      title: '我的画像', text: avatarChar(profile)
    });
    var card = el('div', { id: 'avatar-card', class: 'avatar-card hidden', role: 'dialog', 'aria-label': '我的账号与画像' });
    var right = el('div', { class: 'topbar-right' }, [modeChip, themeBtn, avatarBtn, card]);

    var header = el('header', { class: 'topbar' }, [
      el('div', { class: 'topbar-inner' }, [brand, nav, right])
    ]);
    slot.appendChild(header);
    applyTheme(currentTheme()); // 同步按钮图标/aria

    // 移动底部 tab（<900px 由 CSS 显示；纯既有链接，无新路由）
    var tabbar = el('nav', { class: 'tabbar', 'aria-label': '底部导航' });
    NAV.forEach(function (n) {
      tabbar.appendChild(el('a', {
        href: n.href, 'data-nav': n.key,
        class: 'tab-link' + (n.key === active ? ' active' : ''),
        'aria-current': n.key === active ? 'page' : null
      }, [
        el('span', { class: 'tab-ico', 'aria-hidden': 'true', text: TAB_ICONS[n.key] || '•' }),
        el('span', { text: n.label })
      ]));
    });
    slot.appendChild(tabbar);

    avatarBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      var open = card.classList.toggle('hidden') === false;
      avatarBtn.setAttribute('aria-expanded', String(open));
      if (open) {
        renderAvatarCard();
        if (!auth.loaded && CLApi.getToken() && !CLApi.isOffline()) {
          refreshAuth().then(function () { renderAvatarCard(); });
        }
      }
    });
    document.addEventListener('click', function (e) {
      if (!card.classList.contains('hidden') && !card.contains(e.target) && e.target !== avatarBtn) {
        card.classList.add('hidden');
        avatarBtn.setAttribute('aria-expanded', 'false');
      }
    });

    updateAvatarBtn();
    renderAvatarCard();
    CLUI.renderBanner(); // 让 #mode-chip 立即上色
  }

  function stat(label, value, id) {
    return el('div', { class: 'avatar-stat' }, [
      el('div', { class: 'avatar-stat-val', id: id || null, text: String(value) }),
      el('div', { class: 'avatar-stat-label', text: label })
    ]);
  }

  function renderAvatarCard() {
    var card = document.getElementById('avatar-card');
    if (!card) return;
    card.innerHTML = '';
    var logged = isLoggedIn();
    var p = logged ? auth.profile : (profile || { displayName: '演示同学', level: 1, points: 0, streakDays: 0, role: 'student', major: '—', grade: '—' });
    var legacy = profile || {};
    var points = legacy.points != null ? legacy.points : 0;
    var level = legacy.level != null ? legacy.level : 1;
    var streak = p.streakDays != null ? p.streakDays : (legacy.streakDays != null ? legacy.streakDays : 0);

    card.appendChild(el('div', { class: 'avatar-head' }, [
      el('div', { class: 'avatar-big avatar-c-' + (p.avatarColor || 'blue'), text: avatarChar(p) }),
      el('div', { class: 'avatar-head-copy' }, [
        el('div', { class: 'avatar-name', id: 'avatar-name', text: p.displayName || '同学' }),
        el('div', { class: 'avatar-sub', text: identityLine(p) }),
        logged
          ? el('div', { class: 'avatar-account', text: '@' + (auth.user.username || '') + ' · 已登录 · 数据按账号隔离' })
          : el('div', { class: 'avatar-account avatar-account-guest', text: '未登录 · 使用单用户演示画像' })
      ])
    ]));
    card.appendChild(el('div', { class: 'avatar-stats' }, [
      stat('等级', 'Lv.' + level, 'avatar-level'),
      stat('积分', points, 'avatar-points'),
      stat('连续签到', streak + ' 天', 'avatar-streak')
    ]));
    card.appendChild(el('div', { class: 'avatar-grid cl-quick-grid' }, [
      el('a', { class: 'avatar-entry', id: 'avatar-entry-notes', href: 'notes.html', text: '📓 我的笔记本' }),
      el('a', { class: 'avatar-entry', id: 'avatar-entry-paper', href: 'assessment.html#paper', text: '🗂️ 智能组卷' }),
      el('a', { class: 'avatar-entry', id: 'avatar-entry-review', href: 'assessment.html#wrong', text: '📅 错题复习' })
    ]));

    if (logged) {
      card.appendChild(el('div', { class: 'avatar-grid' }, [
        el('a', { class: 'avatar-entry', href: 'account.html', text: '账号中心' }),
        el('a', { class: 'avatar-entry', href: 'classes.html', text: '我的班级' }),
        el('a', { class: 'avatar-entry', href: 'assessment.html?tab=wrong', text: '错题本' })
      ]));
      card.appendChild(el('a', {
        id: 'account-center-link', class: 'btn btn-cta btn-block avatar-cta', href: 'account.html', text: '账号与身份设置'
      }));
      var logoutBtn = el('button', {
        id: 'logout-btn', class: 'btn btn-sm btn-block avatar-logout', type: 'button', text: '退出登录',
        onclick: function (e) {
          e.stopPropagation();
          logoutBtn.disabled = true;
          CLApi.authLogout().then(function () {
            CLUI.toast('已退出登录，本机会话已清除', 'ok');
            var c = document.getElementById('avatar-card');
            if (c) c.classList.add('hidden');
            var ab = document.getElementById('avatar-btn');
            if (ab) ab.setAttribute('aria-expanded', 'false');
          });
        }
      });
      card.appendChild(logoutBtn);
      card.appendChild(el('p', { class: 'avatar-honest', text: '已登录：错题本/我的资料/班级按账号隔离，个性化推荐由服务端生成。' }));
    } else {
      card.appendChild(el('div', { class: 'avatar-grid' }, [
        el('a', { class: 'avatar-entry', href: 'index.html#recent', text: '我的课时' }),
        el('a', { class: 'avatar-entry', href: 'index.html#daily', text: '学习任务' }),
        el('a', { class: 'avatar-entry', href: 'index.html#learning-center', text: '我的计划' })
      ]));
      card.appendChild(el('a', {
        id: 'avatar-login-link', class: 'btn btn-cta btn-block avatar-cta', href: 'account.html',
        text: '登录 / 注册账号'
      }));
      card.appendChild(el('button', {
        id: 'profile-edit-btn', class: 'btn btn-sm btn-block', text: '编辑演示画像',
        onclick: function (e) { e.stopPropagation(); openProfileModal(); }
      }));
      card.appendChild(el('p', {
        class: 'avatar-honest',
        text: CLApi.isOffline()
          ? '离线演示模式：无法登录账号；以下为单用户演示画像（仅本机）。'
          : '未登录：当前用单用户演示画像；登录后错题本/资料/班级按账号隔离，并获得 AI 个性化推荐。'
      }));
    }
  }

  /* ---------- 演示画像编辑模态（仅未登录 / 离线兼容流程） ---------- */
  function openProfileModal() {
    var old = document.getElementById('profile-modal');
    if (old) old.remove();
    var p = profile || { displayName: '演示同学', role: 'student', major: '数学', grade: '大一' };
    var nameI = el('input', { type: 'text', id: 'profile-name', value: p.displayName || '' });
    var roleI = el('select', { id: 'profile-role' }, [
      el('option', { value: 'student', text: '学生', selected: p.role !== 'teacher' ? '' : null }),
      el('option', { value: 'teacher', text: '教师', selected: p.role === 'teacher' ? '' : null })
    ]);
    var majorI = el('input', { type: 'text', id: 'profile-major', value: p.major || '', placeholder: '如：数学 / 软件工程' });
    var gradeI = el('input', { type: 'text', id: 'profile-grade', value: p.grade || '', placeholder: '如：大一 / 大三' });
    var save = el('button', { id: 'profile-save-btn', class: 'btn btn-cta', text: '保存画像' });
    var cancel = el('button', { id: 'profile-cancel-btn', class: 'btn', text: '取消' });
    var box = el('div', { class: 'modal-box', role: 'dialog', 'aria-label': '编辑演示画像' }, [
      el('h3', { text: '编辑演示画像' }),
      el('p', { class: 'muted', text: '未登录的单用户演示画像（无账号鉴权）；专业/年级用于学习中心分区过滤。注册登录后可拥有独立账号与个性化推荐。' }),
      el('label', { class: 'field', for: 'profile-name' }, ['昵称', nameI]),
      el('label', { class: 'field', for: 'profile-role' }, ['角色', roleI]),
      el('label', { class: 'field', for: 'profile-major' }, ['专业 major', majorI]),
      el('label', { class: 'field', for: 'profile-grade' }, ['年级 grade', gradeI]),
      el('div', { class: 'row', style: 'margin-top:12px;justify-content:flex-end' }, [cancel, save])
    ]);
    var overlay = el('div', { id: 'profile-modal', class: 'modal-overlay' }, [box]);
    document.body.appendChild(overlay);
    cancel.addEventListener('click', function () { overlay.remove(); });
    overlay.addEventListener('click', function (e) { if (e.target === overlay) overlay.remove(); });
    save.addEventListener('click', function () {
      var patch = {
        displayName: nameI.value.trim(),
        role: roleI.value,
        major: majorI.value.trim(),
        grade: gradeI.value.trim()
      };
      save.disabled = true;
      CLApi.putProfile(patch).then(function (p2) {
        profile = p2;
        overlay.remove();
        if (!isLoggedIn()) renderAvatarCard();
        var ab = document.getElementById('avatar-btn');
        if (ab && !isLoggedIn()) ab.textContent = avatarChar(p2);
        CLUI.toast('画像已更新（演示）', 'ok');
        window.dispatchEvent(new CustomEvent('cl-profile', { detail: p2 }));
      }).catch(function (err) {
        save.disabled = false;
        CLUI.toast('画像保存失败：' + ((err && err.message) || err), 'err');
      });
    });
    nameI.focus();
  }

  function refreshAuth() {
    if (CLApi.isOffline()) {
      auth = { user: null, profile: null, loaded: true };
      updateAvatarBtn();
      return Promise.resolve(null);
    }
    if (!CLApi.getToken()) {
      auth = { user: null, profile: null, loaded: true };
      updateAvatarBtn();
      return Promise.resolve(null);
    }
    return CLApi.authMe().then(function (d) {
      auth.user = d ? d.user : null;
      auth.profile = d ? d.profile : null;
      auth.loaded = true;
      updateAvatarBtn();
      if (document.getElementById('avatar-card')) renderAvatarCard();
      return d;
    }).catch(function () {
      auth.loaded = true;
      // 不伪造登录态：网络异常时保留本地 token 由下次在线重试；离线模式由 cl-mode 清空显示
      updateAvatarBtn();
      return null;
    });
  }

  function refresh() {
    if (refreshingProfile) return Promise.resolve(profile);
    refreshingProfile = true;
    return CLApi.getProfile().then(function (p) {
      profile = p;
      refreshingProfile = false;
      updateAvatarBtn();
      renderAvatarCard();
      return p;
    }).catch(function () { refreshingProfile = false; /* 顶栏不阻塞页面 */ });
  }

  function init(active) {
    buildTopbar(active);
    refresh();
    refreshAuth().then(function () { if (isLoggedIn()) refresh(); });
    window.addEventListener('cl-profile', function (e) {
      profile = e.detail;
      if (!isLoggedIn()) { updateAvatarBtn(); renderAvatarCard(); }
    });
    window.addEventListener('cl-auth', function (e) {
      var d = e.detail || {};
      var wasLogged = isLoggedIn();
      auth.user = d.user || null;
      auth.profile = d.profile || null;
      auth.loaded = true;
      updateAvatarBtn();
      renderAvatarCard();
      if (auth.user && !wasLogged) refresh();
    });
    window.addEventListener('cl-mode', function () {
      if (CLApi.isOffline()) {
        if (isLoggedIn()) {
          auth = { user: null, profile: null, loaded: true };
          updateAvatarBtn();
          renderAvatarCard();
        }
      } else {
        refreshAuth().then(function () { if (isLoggedIn()) refresh(); });
      }
    });
  }

  window.CLTopbar = {
    init: init,
    refresh: refresh,
    refreshAuth: refreshAuth,
    getProfile: function () { return profile; },
    getAuth: function () { return auth; },
    isLoggedIn: isLoggedIn
  };
})();