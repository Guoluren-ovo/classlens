/* 课镜 ClassLens · 资源库 v2 逻辑（2026-12-22）
 * 功能：
 *  - 公共资源库：AI 知识分区（学科 → 二级分类 → 三级知识点）· 搜索/类型/难度筛选 · 分组卡片 ·
 *    资源详情抽屉（AI 摘要/归类理由/知识点/相关资源/外链）· URL 参数同步 · 空态/错误态；
 *  - 我的资料：上传文件或链接 → AI 自动归类 → 可编辑整理卡 → 保存/发布公共/撤回/删除 · 预览本机文件；
 *  - 离线口径：公共资源来自 mock/learning.json（72 条）；我的资料存 localStorage＋IndexedDB；
 *    离线归类标 classifiedBy=rule，离线发布公共会被明确拒绝（不伪造成功）。
 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var ALL = '__all__';
  CLUI.initBanner();
  CLTopbar.init('resources');

  var KIND_ORDER = ['course', 'article', 'doc', 'video', 'tool'];
  var KIND_META = {
    article: { icon: '📄', label: '文章' },
    doc: { icon: '📘', label: '文档' },
    video: { icon: '🎬', label: '视频' },
    tool: { icon: '🧰', label: '工具' },
    course: { icon: '🎓', label: '课程' }
  };
  var DIFF_META = { '入门': '🌱 入门', '进阶': '🚀 进阶', '高级': '🏔️ 高级' };
  var CLASSIFIED_META = {
    dashscope: { label: '真模型归类', cls: 'badge badge-ok', desc: '由 DashScope qwen-plus 真实调用归类' },
    mock: { label: '演示口径归类', cls: 'badge badge-low', desc: 'Mock 演示口径（未调用真实模型）' },
    rule: { label: '规则归类', cls: 'badge badge-low', desc: 'AI 未启用或调用失败，按关键词规则归类' },
    manual: { label: '手动调整', cls: 'badge', desc: '用户手动调整过分类' },
    curated: { label: '精选预分类', cls: 'badge badge-ok', desc: '内置精选资源的预分类（人工整理）' }
  };
  var QUICK_TERMS = ['白盒测试', '洛必达法则', '自动化测试', '四六级', '文献检索'];

  var state = {
    tab: 'public',
    q: '',
    kind: null,
    difficulty: null,
    domain: null,
    category: null,
    subcategory: null,
    facets: { domains: [], kinds: [], difficulties: [] },
    stats: {},
    poolSize: 0,
    publicItems: [],
    publicTotal: 0,
    publicLoaded: false,
    publicSeq: 0,
    mineItems: [],
    mineFilter: 'all',
    mineLoaded: false,
    mineLoading: false,
    mineSeq: 0,
    drawerItem: null,
    uploadMode: 'file',
    uploadFile: null,
    uploadBusy: false,
    organizeItem: null,
    organizeBusy: false,
    recLoaded: false,
    recSeq: 0,
    recData: null
  };

  function el(tag, attrs, children) { return CLUI.el(tag, attrs, children); }
  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }
  function taxonomy() { return CLApi.resourceTaxonomy || []; }
  function domainByKey(key) {
    var list = taxonomy();
    for (var i = 0; i < list.length; i++) if (list[i].key === key) return list[i];
    return list[0] || null;
  }
  function domainLabel(key) {
    var d = domainByKey(key);
    return d ? d.label : (key || '未分区');
  }
  function kindMeta(kind) { return KIND_META[kind] || { icon: '🔗', label: kind || '资源' }; }
  function classifiedMeta(by) {
    return CLASSIFIED_META[by] || { label: by || '未标注', cls: 'badge', desc: '未标注归类来源' };
  }
  function isOffline() { return CLApi.isOffline(); }
  function splitTags(text) {
    return String(text || '').split(/[,，、]+/).map(function (x) { return x.trim(); }).filter(Boolean);
  }
  function friendlyError(e) {
    if (!e) return '操作失败，请稍后重试';
    if (e.code === 'OFFLINE_PUBLISH') return e.message || '离线演示模式下无法发布到公共资源库，请连接后端后重试。';
    if (e.offline) return '后端不可达，请检查服务是否已启动后重试。';
    return e.message || '操作失败，请稍后重试';
  }
  function fullUrl(u) {
    if (!u) return '';
    if (/^https?:\/\//i.test(u)) return u;
    if (u.charAt(0) === '/') return String(CLApi.state.base || '').replace(/\/+$/, '') + u;
    return u;
  }
  function findPublicItem(id) {
    for (var i = 0; i < state.publicItems.length; i++) if (state.publicItems[i].id === id) return state.publicItems[i];
    return null;
  }
  function findMineItem(id) {
    for (var i = 0; i < state.mineItems.length; i++) if (state.mineItems[i].id === id) return state.mineItems[i];
    return null;
  }
  function deriveFacets(items) {
    var dc = {}, cc = {}, sc = {}, kc = {}, fc = {};
    (items || []).forEach(function (r) {
      var d = r.domain || 'other', c = r.category || '综合资料', s = r.subcategory || '其他资料';
      dc[d] = (dc[d] || 0) + 1;
      cc[d + '|' + c] = (cc[d + '|' + c] || 0) + 1;
      sc[d + '|' + c + '|' + s] = (sc[d + '|' + c + '|' + s] || 0) + 1;
      kc[r.kind] = (kc[r.kind] || 0) + 1;
      var f = r.difficulty || '入门'; fc[f] = (fc[f] || 0) + 1;
    });
    var domains = [];
    taxonomy().forEach(function (d) {
      if (!dc[d.key]) return;
      var cats = [];
      d.categories.forEach(function (c) {
        if (!cc[d.key + '|' + c.name]) return;
        var subs = [];
        c.subcategories.forEach(function (s) {
          if (sc[d.key + '|' + c.name + '|' + s]) subs.push({ name: s, count: sc[d.key + '|' + c.name + '|' + s] });
        });
        cats.push({ name: c.name, count: cc[d.key + '|' + c.name], subcategories: subs });
      });
      domains.push({ key: d.key, label: d.label, icon: d.icon, desc: d.desc || '', count: dc[d.key], categories: cats });
    });
    return {
      domains: domains,
      kinds: KIND_ORDER.filter(function (k) { return kc[k]; }).map(function (k) { return { key: k, count: kc[k] }; }),
      difficulties: ['入门', '进阶', '高级'].filter(function (k) { return fc[k]; }).map(function (k) { return { key: k, count: fc[k] }; })
    };
  }

  /* ---------- URL 参数 ---------- */
  function readUrlState() {
    try {
      var sp = new URLSearchParams(window.location.search);
      state.tab = sp.get('tab') === 'mine' ? 'mine' : 'public';
      state.q = (sp.get('q') || '').trim();
      var k = sp.get('kind'); state.kind = k && KIND_META[k] ? k : null;
      var df = sp.get('difficulty'); state.difficulty = DIFF_META[df] ? df : null;
      state.domain = sp.get('domain') || null;
      state.category = sp.get('category') || null;
      state.subcategory = sp.get('subcategory') || null;
      // 旧链接兼容：?major=数学 → 对应分区
      var major = sp.get('major');
      if (major && !state.domain) {
        var map = { '软件工程': 'cs', '数学': 'math', '大学英语': 'english', '通识': 'general' };
        if (map[major]) state.domain = map[major];
      }
    } catch (e) { /* 忽略非法 URL 参数 */ }
  }
  function syncUrl() {
    try {
      var sp = new URLSearchParams();
      if (state.tab === 'mine') sp.set('tab', 'mine');
      if (state.q) sp.set('q', state.q);
      if (state.kind) sp.set('kind', state.kind);
      if (state.difficulty) sp.set('difficulty', state.difficulty);
      if (state.domain) sp.set('domain', state.domain);
      if (state.category) sp.set('category', state.category);
      if (state.subcategory) sp.set('subcategory', state.subcategory);
      var qs = sp.toString();
      window.history.replaceState(null, '', window.location.pathname + (qs ? '?' + qs : ''));
    } catch (e) { /* 忽略 */ }
  }
  function hasPublicFilters() {
    return !!(state.q || state.kind || state.difficulty || state.domain || state.category || state.subcategory);
  }

  /* ---------- 统计 / 模式 / Tab ---------- */
  function updateModeBadge() {
    var badge = $('resource-mode-badge');
    if (badge) {
      if (!state.publicLoaded && !state.mineLoaded) {
        badge.textContent = '数据加载中'; badge.className = 'badge';
      } else if (isOffline()) {
        badge.textContent = '离线演示数据（内置种子＋本机资料）'; badge.className = 'badge badge-low';
      } else {
        badge.textContent = '在线后端资源（AI 自动归类）'; badge.className = 'badge badge-ok';
      }
    }
    var hint = $('mine-mode-hint');
    if (hint) hint.textContent = isOffline() ? '离线演示：资料保存在本机，发布公共需连接后端' : '在线：上传后由 AI 自动归类，可发布到公共资源库';
    updateOfflineHints();
  }
  function renderStats() {
    var st = state.stats || {};
    var pub = st.public != null ? st.public : (state.publicLoaded ? state.poolSize : null);
    var mine = st.mine != null ? st.mine : (state.mineLoaded ? state.mineItems.length : null);
    var published = st.published != null ? st.published : null;
    var domains = st.domains != null ? st.domains : (state.facets && state.facets.domains ? state.facets.domains.length : null);
    $('resource-stat-total').textContent = pub == null ? '—' : String(pub);
    $('resource-stat-domains').textContent = domains == null ? '—' : String(domains);
    $('resource-stat-mine').textContent = mine == null ? '—' : String(mine);
    $('resource-stat-published').textContent = published == null ? '—' : String(published);
    $('res-tab-public-count').textContent = pub == null ? '—' : String(pub);
    $('res-tab-mine-count').textContent = mine == null ? '—' : String(mine);
  }
  function setTabUi(tab) {
    state.tab = tab === 'mine' ? 'mine' : 'public';
    var tabs = document.querySelectorAll('.res-tab');
    Array.prototype.forEach.call(tabs, function (b) {
      var active = b.getAttribute('data-res-tab') === state.tab;
      b.classList.toggle('active', active);
      b.setAttribute('aria-selected', String(active));
    });
    $('res-panel-public').classList.toggle('hidden', state.tab !== 'public');
    $('res-panel-mine').classList.toggle('hidden', state.tab !== 'mine');
    $('res-tabs-note').textContent = state.tab === 'public'
      ? '公共资源 = 内置精选 + 同学分享'
      : '我的资料默认仅自己可见，可发布到公共资源库';
  }
  function switchTab(tab) {
    var next = tab === 'mine' ? 'mine' : 'public';
    setTabUi(next);
    syncUrl();
    if (next === 'mine') refreshMine(false);
    else refreshPublic(!state.publicLoaded);
  }

  /* ---------- 公共资源库：加载与渲染 ---------- */
  function renderSkeleton() {
    var list = $('resource-list');
    clear(list);
    var wrap = el('div', { class: 'res-skeleton-grid', 'aria-hidden': 'true' });
    for (var i = 0; i < 6; i++) {
      wrap.appendChild(el('div', { class: 'res-skeleton-card' }, [
        el('div', { class: 'res-skeleton-line res-sk-30' }),
        el('div', { class: 'res-skeleton-line res-sk-80' }),
        el('div', { class: 'res-skeleton-line res-sk-55' }),
        el('div', { class: 'res-skeleton-line res-sk-95' }),
        el('div', { class: 'res-skeleton-line res-sk-65' })
      ]));
    }
    list.appendChild(wrap);
  }
  function renderError(err) {
    clear($('resource-list'));
    var empty = $('resource-empty');
    clear(empty);
    empty.classList.remove('hidden');
    empty.appendChild(el('div', { class: 'res-state-icon', 'aria-hidden': 'true', text: '⚠️' }));
    empty.appendChild(el('h3', { text: '资源加载失败' }));
    empty.appendChild(el('p', { text: friendlyError(err) }));
    empty.appendChild(el('div', { class: 'res-state-actions' }, [
      el('button', { type: 'button', class: 'btn btn-primary', text: '重新加载', onclick: function () { refreshPublic(true); } })
    ]));
    $('resource-result-count').textContent = '加载失败';
    $('resource-reset-btn').classList.add('hidden');
  }
  function refreshPublic(showSkeleton) {
    var seq = ++state.publicSeq;
    if (showSkeleton || !state.publicLoaded) {
      renderSkeleton();
      $('resource-empty').classList.add('hidden');
      $('resource-result-count').textContent = '正在加载资源…';
    }
    return CLApi.getResources({
      scope: 'public',
      keywords: state.q || undefined,
      kind: state.kind || undefined,
      difficulty: state.difficulty || undefined,
      domain: state.domain || undefined,
      category: state.category || undefined,
      subcategory: state.subcategory || undefined,
      limit: 100
    }).then(function (r) {
      if (seq !== state.publicSeq) return;
      r = r || {};
      var items = r.items || [];
      var facets = r.facets && Array.isArray(r.facets.domains) ? r.facets : deriveFacets(items);
      state.facets = facets;
      state.poolSize = r.poolSize != null ? r.poolSize : items.length;
      state.publicItems = items;
      state.publicTotal = r.total != null ? r.total : items.length;
      if (r.stats) state.stats = r.stats;
      else state.stats = {
        public: state.poolSize, mine: state.mineItems.length,
        published: state.mineItems.filter(function (m) { return m.status === 'public'; }).length,
        domains: facets.domains.length
      };
      state.publicLoaded = true;
      updateModeBadge();
      renderStats();
      renderKindChips();
      renderDifficultyChips();
      renderDomainNav();
      renderSubPanel();
      renderActiveFilters();
      renderPublicList();
      renderResultBar();
    }).catch(function (e) {
      if (seq !== state.publicSeq) return;
      state.publicLoaded = false;
      updateModeBadge();
      renderError(e);
    });
  }

  function renderKindChips() {
    var box = $('resource-kind-chips');
    clear(box);
    var kinds = (state.facets && state.facets.kinds) || [];
    var total = state.stats && state.stats.public != null ? state.stats.public : state.poolSize;
    function chip(label, value, count) {
      var btn = el('button', {
        type: 'button', class: 'chip res-chip res-chip-kind' + (!state.kind && value === ALL ? ' active' : '') + (state.kind === value ? ' active' : ''),
        'data-kind': value === ALL ? '' : value, 'aria-pressed': String((value === ALL && !state.kind) || state.kind === value)
      }, [el('span', { class: 'res-chip-label', text: label })]);
      if (count != null) btn.appendChild(el('span', { class: 'res-chip-count', text: String(count) }));
      return btn;
    }
    box.appendChild(chip('全部', ALL, total));
    kinds.forEach(function (k) {
      var meta = kindMeta(k.key);
      box.appendChild(chip(meta.icon + ' ' + meta.label, k.key, k.count));
    });
  }
  function renderDifficultyChips() {
    var box = $('resource-difficulty-chips');
    clear(box);
    var diffs = (state.facets && state.facets.difficulties) || [];
    var total = state.stats && state.stats.public != null ? state.stats.public : state.poolSize;
    function chip(label, value, count) {
      return el('button', {
        type: 'button', class: 'chip res-chip res-chip-diff' + (!state.difficulty && value === ALL ? ' active' : '') + (state.difficulty === value ? ' active' : ''),
        'data-difficulty': value === ALL ? '' : value, 'aria-pressed': String((value === ALL && !state.difficulty) || state.difficulty === value)
      }, [
        el('span', { class: 'res-chip-label', text: label }),
        el('span', { class: 'res-chip-count', text: String(count == null ? '' : count) })
      ]);
    }
    box.appendChild(chip('全部', ALL, total));
    diffs.forEach(function (d) {
      box.appendChild(chip(DIFF_META[d.key] || d.key, d.key, d.count));
    });
  }
  function renderDomainNav() {
    var nav = $('res-domain-nav');
    clear(nav);
    var domains = (state.facets && state.facets.domains) || [];
    var total = state.stats && state.stats.public != null ? state.stats.public : state.poolSize;
    function btn(key, icon, label, desc, count, active) {
      return el('button', {
        type: 'button', class: 'res-domain-btn' + (active ? ' active' : ''), 'data-domain': key || '',
        'aria-pressed': String(active), title: desc || label
      }, [
        el('span', { class: 'res-domain-ico', 'aria-hidden': 'true', text: icon }),
        el('span', { class: 'res-domain-copy' }, [
          el('b', { text: label }),
          el('small', { text: desc || '' })
        ]),
        el('span', { class: 'res-domain-count', text: String(count == null ? 0 : count) })
      ]);
    }
    nav.appendChild(btn('', '🗂️', '全部资源', '查看全部知识分区', total, !state.domain));
    domains.forEach(function (d) {
      nav.appendChild(btn(d.key, d.icon || '📁', d.label, d.desc || '', d.count, state.domain === d.key));
    });
  }
  function findFacetDomain(key) {
    var domains = (state.facets && state.facets.domains) || [];
    for (var i = 0; i < domains.length; i++) if (domains[i].key === key) return domains[i];
    return null;
  }
  function renderSubPanel() {
    var box = $('res-sub-panel');
    clear(box);
    if (!state.domain) {
      var domains = (state.facets && state.facets.domains) || [];
      var cats = 0, subs = 0;
      domains.forEach(function (d) {
        (d.categories || []).forEach(function (c) { cats++; subs += (c.subcategories || []).length; });
      });
      box.appendChild(el('div', { class: 'res-side-tip' }, [
        el('div', { class: 'res-side-tip-title', text: 'AI 已按知识点完成归类' }),
        el('p', { text: '当前公共资源覆盖 ' + domains.length + ' 个学科分区、' + cats + ' 个二级分类、' + subs + ' 个三级知识点；所有分组均有真实资源。' }),
        el('p', { class: 'res-side-tip-hint', text: '选择左侧分区，可继续按二级分类 / 三级知识点细分。' })
      ]));
      return;
    }
    var d = findFacetDomain(state.domain);
    if (!d) {
      box.appendChild(el('div', { class: 'res-side-tip' }, [
        el('p', { text: '当前分区下没有匹配资源，换一个分区或清除筛选试试。' })
      ]));
      return;
    }
    var head = el('div', { class: 'res-sub-head' }, [
      el('div', { class: 'res-sub-head-title' }, [
        el('span', { 'aria-hidden': 'true', text: (d.icon || '📁') + ' ' }),
        el('b', { text: d.label }),
        el('span', { class: 'res-sub-head-count', text: d.count + ' 条' })
      ]),
      el('button', { type: 'button', class: 'res-link-btn', 'data-domain-clear': '1', text: '查看全部' })
    ]);
    box.appendChild(head);
    if (d.desc) box.appendChild(el('p', { class: 'res-sub-desc', text: d.desc }));
    box.appendChild(el('button', {
      type: 'button',
      class: 'res-cat-all' + (!state.category ? ' active' : ''),
      'data-cat': '', 'aria-pressed': String(!state.category)
    }, [
      el('span', { text: '全部分类' }),
      el('span', { class: 'res-cat-count', text: String(d.count) })
    ]));
    (d.categories || []).forEach(function (c) {
      var activeCat = state.category === c.name && !state.subcategory;
      var catBtn = el('button', {
        type: 'button', class: 'res-cat-btn' + (activeCat ? ' active' : ''),
        'data-cat': c.name, 'aria-pressed': String(activeCat)
      }, [
        el('span', { text: c.name }),
        el('span', { class: 'res-cat-count', text: String(c.count) })
      ]);
      var group = el('div', { class: 'res-sub-group' }, [catBtn]);
      if (state.category === c.name && c.subcategories && c.subcategories.length) {
        var subBox = el('div', { class: 'res-sub-chips' });
        c.subcategories.forEach(function (s) {
          var activeSub = state.subcategory === s.name;
          subBox.appendChild(el('button', {
            type: 'button', class: 'res-sub-chip' + (activeSub ? ' active' : ''),
            'data-cat': c.name, 'data-sub': s.name, 'aria-pressed': String(activeSub)
          }, [
            el('span', { text: s.name }),
            el('span', { class: 'res-sub-count', text: String(s.count) })
          ]));
        });
        group.appendChild(subBox);
      }
      box.appendChild(group);
    });
  }
  function renderActiveFilters() {
    var box = $('res-active-filters');
    clear(box);
    var chips = [];
    if (state.q) chips.push({ key: 'q', label: '关键词：' + state.q });
    if (state.domain) chips.push({ key: 'domain', label: '分区：' + domainLabel(state.domain) });
    if (state.category) chips.push({ key: 'category', label: '分类：' + state.category });
    if (state.subcategory) chips.push({ key: 'subcategory', label: '知识点：' + state.subcategory });
    if (state.kind) chips.push({ key: 'kind', label: '类型：' + kindMeta(state.kind).label });
    if (state.difficulty) chips.push({ key: 'difficulty', label: '难度：' + state.difficulty });
    if (!chips.length) { box.classList.add('hidden'); return; }
    box.classList.remove('hidden');
    box.appendChild(el('span', { class: 'res-active-label', text: '当前筛选' }));
    chips.forEach(function (c) {
      box.appendChild(el('button', {
        type: 'button', class: 'res-filter-chip', 'data-filter': c.key, title: '点击移除「' + c.label + '」'
      }, [el('span', { text: c.label }), el('span', { class: 'res-filter-x', 'aria-hidden': 'true', text: '✕' })]));
    });
    box.appendChild(el('button', { type: 'button', class: 'res-filter-clear', 'data-filter': 'all', text: '清除全部' }));
  }
  function buildPublicCard(res) {
    var meta = kindMeta(res.kind);
    var title = res.title || '未命名资源';
    var titleBtn = el('button', {
      type: 'button', class: 'res-title-btn', text: title, 'data-resource-id': res.id || '',
      title: '查看资源详情'
    });
    var tags = (res.tags || []).map(function (t) {
      return el('button', {
        type: 'button', class: 'resource-tag', text: t, title: '按标签「' + t + '」检索',
        'data-resource-tag': t
      });
    });
    var top = [
      el('span', { class: 'res-kind-badge kind-' + (res.kind || 'other') }, [
        el('span', { class: 'resource-kind', 'aria-hidden': 'true', text: meta.icon }),
        el('span', { text: meta.label })
      ]),
      el('span', { class: 'res-badge-row' }, [
        el('span', { class: 'res-diff-badge diff-' + (res.difficulty || '入门'), text: DIFF_META[res.difficulty] || res.difficulty || '入门' }),
        res.origin === 'user' ? el('span', { class: 'res-user-badge', text: '同学分享' }) : null
      ])
    ];
    var crumb = el('div', { class: 'res-card-crumb', title: 'AI 知识分区路径' }, [
      el('span', { class: 'res-crumb-domain', text: res.domainLabel || domainLabel(res.domain) }),
      el('span', { class: 'res-crumb-sep', 'aria-hidden': 'true', text: '›' }),
      el('span', { class: 'res-crumb-cat', text: res.category || '综合资料' }),
      el('span', { class: 'res-crumb-sep', 'aria-hidden': 'true', text: '›' }),
      el('span', { class: 'res-crumb-sub', text: res.subcategory || '其他资料' })
    ]);
    return el('article', { class: 'resource-card res-card', 'data-resource-id': res.id || '', 'data-domain': res.domain || '' }, [
      el('div', { class: 'res-card-top' }, top),
      crumb,
      el('div', { class: 'resource-head' }, [
        el('div', { class: 'resource-title' }, [titleBtn])
      ]),
      el('div', { class: 'resource-summary', text: res.summary || res.note || '暂无摘要' }),
      el('div', { class: 'resource-source', text: '来源：' + (res.source || '未标注') }),
      tags.length ? el('div', { class: 'resource-tags' }, tags) : null,
      el('div', { class: 'res-card-foot' }, [
        el('span', { class: 'res-card-grade', text: '适合：' + (res.audience || res.grade || '本科通用') }),
        el('button', {
          type: 'button', class: 'res-open-detail', 'data-resource-id': res.id || '',
          'aria-label': '查看资源详情：' + title, text: '查看详情 →'
        })
      ])
    ]);
  }
  function renderPublicList() {
    var list = $('resource-list');
    var empty = $('resource-empty');
    clear(list);
    if (!state.publicItems.length) {
      clear(empty);
      empty.classList.remove('hidden');
      var descParts = [];
      if (state.q) descParts.push('关键词「' + state.q + '」');
      if (state.domain) descParts.push('分区「' + domainLabel(state.domain) + '」');
      if (state.category) descParts.push('分类「' + state.category + '」');
      if (state.subcategory) descParts.push('知识点「' + state.subcategory + '」');
      if (state.kind) descParts.push('类型「' + kindMeta(state.kind).label + '」');
      if (state.difficulty) descParts.push('难度「' + state.difficulty + '」');
      var hasFilter = descParts.length > 0;
      empty.appendChild(el('div', { class: 'res-state-icon', 'aria-hidden': 'true', text: '🔍' }));
      empty.appendChild(el('h3', { text: hasFilter ? '没有找到匹配的资源' : '资源库暂时为空' }));
      empty.appendChild(el('p', {
        text: hasFilter
          ? '当前筛选：' + descParts.join(' · ') + '。可以换一个关键词，或清除筛选查看全部资源。'
          : '后端与内置样例中都没有可用资源，请稍后重试。'
      }));
      var actions = [];
      if (hasFilter) actions.push(el('button', { type: 'button', class: 'btn btn-primary', text: '清除全部筛选', onclick: resetPublicFilters }));
      actions.push(el('button', { type: 'button', class: 'btn btn-ghost', text: '重新加载', onclick: function () { refreshPublic(true); } }));
      empty.appendChild(el('div', { class: 'res-state-actions' }, actions));
      var suggestRow = el('div', { class: 'res-empty-suggest' }, [el('span', { class: 'res-quick-label', text: '试试这些关键词：' })]);
      QUICK_TERMS.forEach(function (term) {
        suggestRow.appendChild(el('button', {
          type: 'button', class: 'res-suggest-chip', text: term,
          onclick: function () { setQuery(term); }
        }));
      });
      empty.appendChild(suggestRow);
      return;
    }
    empty.classList.add('hidden');
    var groups = [], byKey = {};
    state.publicItems.forEach(function (res) {
      var key = res.category || '综合资料';
      if (!byKey[key]) {
        byKey[key] = {
          name: key, domainKey: res.domain || '', domainLabel: res.domainLabel || domainLabel(res.domain),
          items: []
        };
        groups.push(byKey[key]);
      }
      byKey[key].items.push(res);
    });
    var frag = document.createDocumentFragment();
    groups.forEach(function (g) {
      var head = el('div', { class: 'res-group-head' }, [
        el('div', { class: 'res-group-heading' }, [
          el('h3', { class: 'res-group-title', text: g.name }),
          el('span', { class: 'res-group-domain', text: g.domainLabel }),
          el('span', { class: 'res-group-count', text: g.items.length + ' 条' })
        ])
      ]);
      if (state.category !== g.name) {
        head.appendChild(el('button', {
          type: 'button', class: 'res-group-filter btn btn-sm btn-ghost', text: '只看该分类',
          'data-domain-key': g.domainKey, 'data-cat': g.name
        }));
      }
      var grid = el('div', { class: 'res-grid res-public-grid' });
      g.items.forEach(function (res) { grid.appendChild(buildPublicCard(res)); });
      frag.appendChild(el('section', { class: 'res-group', 'data-category': g.name }, [head, grid]));
    });
    list.appendChild(frag);
  }
  function renderResultBar() {
    var box = $('resource-result-count');
    clear(box);
    box.appendChild(el('b', { text: String(state.publicItems.length) }));
    box.appendChild(document.createTextNode(' 条资源'));
    var filters = [];
    if (state.q) filters.push('关键词「' + state.q + '」');
    if (state.domain) filters.push('分区「' + domainLabel(state.domain) + '」');
    if (state.category) filters.push('分类「' + state.category + '」');
    if (state.subcategory) filters.push('知识点「' + state.subcategory + '」');
    if (state.kind) filters.push('类型「' + kindMeta(state.kind).label + '」');
    if (state.difficulty) filters.push('难度「' + state.difficulty + '」');
    if (filters.length) box.appendChild(document.createTextNode(' · 已筛选：' + filters.join(' / ')));
    else box.appendChild(document.createTextNode(' · 当前展示全部'));
    $('resource-reset-btn').classList.toggle('hidden', !hasPublicFilters());
    $('resource-search-clear').classList.toggle('hidden', !state.q);
  }

  /* ---------- 筛选动作 ---------- */
  function setQuery(q) {
    state.q = String(q || '').trim();
    $('resource-search').value = state.q;
    $('resource-search-clear').classList.toggle('hidden', !state.q);
    refreshPublic(false);
    syncUrl();
  }
  function resetPublicFilters() {
    state.q = ''; state.kind = null; state.difficulty = null;
    state.domain = null; state.category = null; state.subcategory = null;
    $('resource-search').value = '';
    refreshPublic(false);
    syncUrl();
  }
  function removeFilter(key) {
    if (key === 'all') { resetPublicFilters(); return; }
    if (key === 'q') { state.q = ''; $('resource-search').value = ''; }
    if (key === 'domain') { state.domain = null; state.category = null; state.subcategory = null; }
    if (key === 'category') { state.category = null; state.subcategory = null; }
    if (key === 'subcategory') state.subcategory = null;
    if (key === 'kind') state.kind = null;
    if (key === 'difficulty') state.difficulty = null;
    refreshPublic(false);
    syncUrl();
  }
  function pickDomain(key) {
    state.domain = key || null;
    state.category = null;
    state.subcategory = null;
    refreshPublic(false);
    syncUrl();
  }
  function pickCategory(domainKey, category, keepDomain) {
    if (domainKey) state.domain = domainKey;
    state.category = category || null;
    state.subcategory = null;
    refreshPublic(false);
    syncUrl();
  }
  function pickSubcategory(cat, sub) {
    state.category = cat || null;
    state.subcategory = sub || null;
    refreshPublic(false);
    syncUrl();
  }

  /* ---------- 公共列表事件 ---------- */
  function onPublicListClick(e) {
    var t = e.target;
    var tagBtn = t.closest ? t.closest('.resource-tag') : null;
    if (tagBtn) {
      var tag = tagBtn.getAttribute('data-resource-tag');
      if (tag) setQuery(tag);
      return;
    }
    var filterBtn = t.closest ? t.closest('.res-group-filter') : null;
    if (filterBtn) {
      pickCategory(filterBtn.getAttribute('data-domain-key'), filterBtn.getAttribute('data-cat'), true);
      return;
    }
    var openBtn = t.closest ? t.closest('.res-title-btn, .res-open-detail') : null;
    if (openBtn) {
      var item = findPublicItem(openBtn.getAttribute('data-resource-id'));
      if (item) openDrawer(item);
    }
  }

  /* ---------- 我的资料 ---------- */
  function renderMineLoading() {
    var list = $('mine-list');
    clear(list);
    $('mine-empty').classList.add('hidden');
    list.appendChild(el('div', { class: 'card res-mine-loading', text: '正在读取我的资料…' }));
  }
  function renderMine() {
    var list = $('mine-list');
    var empty = $('mine-empty');
    clear(list);
    renderMineFilterChips();
    var items = state.mineItems || [];
    var all = items.length;
    var priv = items.filter(function (r) { return r.status !== 'public'; }).length;
    var pub = items.filter(function (r) { return r.status === 'public'; }).length;
    $('mine-result-count').textContent = '共 ' + all + ' 份资料 · 私有 ' + priv + ' · 已发布公共 ' + pub;
    var filtered = items.filter(function (r) {
      if (state.mineFilter === 'private') return r.status !== 'public';
      if (state.mineFilter === 'public') return r.status === 'public';
      return true;
    });
    if (!filtered.length) {
      clear(empty);
      empty.classList.remove('hidden');
      if (!all) {
        empty.appendChild(el('div', { class: 'res-state-icon', 'aria-hidden': 'true', text: '🗂️' }));
        empty.appendChild(el('h3', { text: '还没有我的资料' }));
        empty.appendChild(el('p', { text: '上传课件、笔记、PDF、图片或分享学习链接，AI 会自动归入知识分区并生成可编辑整理卡；确认后可发布到公共资源库。' }));
        empty.appendChild(el('div', { class: 'res-state-actions' }, [
          el('button', { type: 'button', class: 'btn btn-primary', text: '＋ 上传第一份资料', onclick: openUploadModal })
        ]));
      } else {
        empty.appendChild(el('div', { class: 'res-state-icon', 'aria-hidden': 'true', text: '📂' }));
        empty.appendChild(el('h3', { text: state.mineFilter === 'public' ? '还没有发布到公共资源的资料' : '没有私有资料' }));
        empty.appendChild(el('p', { text: state.mineFilter === 'public' ? '在资料卡上点「发布公共」，你的资料会立刻出现在公共资源库对应分区，贡献者显示为同学分享。' : '当前资料都已发布到公共资源库，可随时撤回。' }));
        var acts = [el('button', { type: 'button', class: 'btn btn-primary', text: '查看全部资料', onclick: function () { state.mineFilter = 'all'; renderMine(); } })];
        if (state.mineFilter === 'public') acts.push(el('button', { type: 'button', class: 'btn btn-ghost', text: '＋ 上传资料', onclick: openUploadModal }));
        empty.appendChild(el('div', { class: 'res-state-actions' }, acts));
      }
      return;
    }
    empty.classList.add('hidden');
    var frag = document.createDocumentFragment();
    filtered.forEach(function (res) { frag.appendChild(buildMineCard(res)); });
    list.appendChild(frag);
  }
  function renderMineFilterChips() {
    var box = $('mine-filter-chips');
    clear(box);
    var items = state.mineItems || [];
    var defs = [
      { key: 'all', label: '全部', count: items.length },
      { key: 'private', label: '私有', count: items.filter(function (r) { return r.status !== 'public'; }).length },
      { key: 'public', label: '已发布公共', count: items.filter(function (r) { return r.status === 'public'; }).length }
    ];
    defs.forEach(function (d) {
      var active = state.mineFilter === d.key;
      box.appendChild(el('button', {
        type: 'button', class: 'chip res-chip res-chip-mine' + (active ? ' active' : ''),
        'data-mine-filter': d.key, 'aria-pressed': String(active)
      }, [
        el('span', { class: 'res-chip-label', text: d.label }),
        el('span', { class: 'res-chip-count', text: String(d.count) })
      ]));
    });
  }
  function buildMineCard(res) {
    var meta = kindMeta(res.kind);
    var cm = classifiedMeta(res.classifiedBy);
    var isPub = res.status === 'public';
    var title = res.title || '未命名资料';
    var canPreview = !!(res.fileName || res.url);
    var offline = isOffline();
    var actions = [];
    if (canPreview) {
      actions.push(el('button', {
        type: 'button', class: 'btn btn-sm btn-ghost mine-action-btn', 'data-action': 'preview',
        'data-id': res.id, text: res.fileName ? '预览文件' : '打开链接'
      }));
    }
    actions.push(el('button', {
      type: 'button', class: 'btn btn-sm btn-ghost mine-action-btn', 'data-action': 'edit', 'data-id': res.id, text: '编辑'
    }));
    if (isPub) {
      actions.push(el('button', {
        type: 'button', class: 'btn btn-sm btn-ghost mine-action-btn', 'data-action': 'withdraw', 'data-id': res.id,
        text: '撤回公共', disabled: offline || null, title: offline ? '离线演示模式无法撤回公共资源，请连接后端' : '撤回后仅自己可见'
      }));
    } else {
      actions.push(el('button', {
        type: 'button', class: 'btn btn-sm btn-primary mine-action-btn', 'data-action': 'publish', 'data-id': res.id,
        text: '发布公共', disabled: offline || null, title: offline ? '离线演示模式无法发布到公共资源库，请连接后端' : '发布后进入公共资源库对应分区'
      }));
    }
    actions.push(el('button', {
      type: 'button', class: 'btn btn-sm btn-ghost mine-action-btn mine-delete-btn', 'data-action': 'delete', 'data-id': res.id, text: '删除'
    }));
    return el('article', { class: 'resource-card res-card mine-card', 'data-resource-id': res.id, 'data-status': res.status || 'private' }, [
      el('div', { class: 'res-card-top' }, [
        el('span', { class: 'res-kind-badge kind-' + (res.kind || 'other') }, [
          el('span', { class: 'resource-kind', 'aria-hidden': 'true', text: meta.icon }),
          el('span', { text: meta.label })
        ]),
        el('span', { class: 'res-badge-row' }, [
          el('span', { class: 'res-status-badge ' + (isPub ? 'is-public' : 'is-private'), text: isPub ? '已发布公共' : '私有 · 仅自己可见' }),
          el('span', { class: cm.cls, text: cm.label, title: cm.desc })
        ])
      ]),
      el('div', { class: 'res-card-crumb' }, [
        el('span', { class: 'res-crumb-domain', text: res.domainLabel || domainLabel(res.domain) }),
        el('span', { class: 'res-crumb-sep', 'aria-hidden': 'true', text: '›' }),
        el('span', { class: 'res-crumb-cat', text: res.category || '综合资料' }),
        el('span', { class: 'res-crumb-sep', 'aria-hidden': 'true', text: '›' }),
        el('span', { class: 'res-crumb-sub', text: res.subcategory || '其他资料' })
      ]),
      el('div', { class: 'resource-head' }, [
        el('div', { class: 'resource-title' }, [
          el('button', { type: 'button', class: 'res-title-btn', text: title, 'data-action': 'detail', 'data-id': res.id, title: '查看资源详情' })
        ])
      ]),
      el('div', { class: 'resource-summary', text: res.summary || res.note || '暂无摘要' }),
      el('div', { class: 'resource-source', text: '来源：' + (res.source || '未标注') + (res.fileName ? ' · ' + res.fileName + (res.fileSize ? '（' + CLUI.fmtSize(res.fileSize) + '）' : '') : '') }),
      (res.tags || []).length ? el('div', { class: 'resource-tags' }, (res.tags || []).map(function (t) {
        return el('span', { class: 'resource-tag res-tag-static', text: t });
      })) : null,
      res.aiReason ? el('div', { class: 'mine-ai-reason' }, [
        el('span', { class: 'mine-ai-spark', 'aria-hidden': 'true', text: '✨' }),
        el('span', { text: res.aiReason })
      ]) : null,
      el('div', { class: 'res-card-foot mine-card-foot' }, [
        el('span', { class: 'res-card-grade', text: '适合：' + (res.audience || res.grade || '本科通用') + ' · ' + (res.difficulty || '入门') }),
        el('div', { class: 'mine-actions' }, actions)
      ])
    ]);
  }
  function refreshMine(showLoading) {
    var seq = ++state.mineSeq;
    if (showLoading || !state.mineLoaded) { state.mineLoading = true; renderMineLoading(); }
    return CLApi.getResources({ scope: 'mine', limit: 100 }).then(function (r) {
      if (seq !== state.mineSeq) return;
      r = r || {};
      state.mineItems = r.items || [];
      state.mineLoaded = true;
      state.mineLoading = false;
      if (r.stats) state.stats = r.stats;
      updateModeBadge();
      renderStats();
      renderMine();
    }).catch(function (e) {
      if (seq !== state.mineSeq) return;
      state.mineLoading = false;
      var list = $('mine-list');
      clear(list);
      list.appendChild(el('div', { class: 'card res-mine-loading', text: '我的资料加载失败：' + friendlyError(e) }));
      CLUI.toast('我的资料加载失败：' + friendlyError(e), 'error');
    });
  }
  function refreshAfterChange() {
    return Promise.all([refreshMine(false), refreshPublic(false)]);
  }
  function onMineListClick(e) {
    var btn = e.target.closest ? e.target.closest('button') : null;
    if (!btn) return;
    var id = btn.getAttribute('data-id');
    var item = id ? findMineItem(id) : null;
    if (!item) return;
    var action = btn.getAttribute('data-action');
    if (action === 'preview') { openResourceFile(item); return; }
    if (action === 'detail' || action === 'edit') {
      if (action === 'detail') openDrawer(item);
      else openOrganize(item);
      return;
    }
    if (action === 'publish') { handlePublish(item); return; }
    if (action === 'withdraw') { handleWithdraw(item); return; }
    if (action === 'delete') { handleDelete(item); return; }
  }

  /* ---------- 我的资料动作 ---------- */
  function handlePublish(item) {
    if (isOffline()) { CLUI.toast('离线演示模式无法发布到公共资源库，请连接后端服务后重试。', 'error'); return; }
    var btns = document.querySelectorAll('[data-action="publish"][data-id="' + item.id + '"]');
    Array.prototype.forEach.call(btns, function (b) { b.disabled = true; b.textContent = '发布中…'; });
    CLApi.publishResource(item.id).then(function (updated) {
      CLUI.toast('已发布到公共资源库，可在对应分区看到「同学分享」资源。', 'success');
      if (state.drawerItem && state.drawerItem.id === item.id) closeDrawer();
      return refreshAfterChange().then(function () { return updated; });
    }).catch(function (e) {
      CLUI.toast('发布失败：' + friendlyError(e), 'error');
      refreshMine(false);
    });
  }
  function handleWithdraw(item) {
    if (isOffline()) {
      CLUI.toast('离线演示模式无法撤回公共资源，请连接后端服务后重试。', 'error');
      return;
    }
    var btns = document.querySelectorAll('[data-action="withdraw"][data-id="' + item.id + '"]');
    Array.prototype.forEach.call(btns, function (b) { b.disabled = true; b.textContent = '撤回中…'; });
    CLApi.withdrawResource(item.id).then(function () {
      CLUI.toast('已撤回，该资料现在仅自己可见。', 'success');
      if (state.drawerItem && state.drawerItem.id === item.id) closeDrawer();
      return refreshAfterChange();
    }).catch(function (e) {
      CLUI.toast('撤回失败：' + friendlyError(e), 'error');
      refreshMine(false);
    });
  }
  function handleDelete(item) {
    var ok = window.confirm ? window.confirm('确定删除「' + (item.title || '这份资料') + '」吗？删除后不可恢复（若已发布公共也会一并移除）。') : true;
    if (!ok) return;
    CLApi.deleteResource(item.id).then(function () {
      CLUI.toast('已删除资料。', 'success');
      if (state.drawerItem && state.drawerItem.id === item.id) closeDrawer();
      return refreshAfterChange();
    }).catch(function (e) {
      CLUI.toast('删除失败：' + friendlyError(e), 'error');
    });
  }
  function openResourceFile(res) {
    if (res.fileName) {
      var offline = isOffline();
      if (offline || !res.fileUrl) {
        CLApi.getLocalResourceFile(res.id).then(function (rec) {
          if (!rec || !rec.blob) {
            CLUI.toast('本机未找到文件副本：该资料可能只保存在后端，请连接后端服务后预览。', 'error');
            return;
          }
          var url = URL.createObjectURL(rec.blob);
          window.open(url, '_blank', 'noopener');
          setTimeout(function () { try { URL.revokeObjectURL(url); } catch (e) {} }, 60000);
        }).catch(function () {
          CLUI.toast('本机未找到文件副本：该资料可能只保存在后端，请连接后端服务后预览。', 'error');
        });
        return;
      }
      var u = fullUrl(res.fileUrl || res.url);
      if (u) { window.open(u, '_blank', 'noopener'); return; }
      CLUI.toast('该资料没有可预览的文件。', 'error');
      return;
    }
    if (res.url) { window.open(fullUrl(res.url), '_blank', 'noopener'); return; }
    CLUI.toast('该资料没有可打开的文件或链接。', 'error');
  }

  /* ---------- 资源详情抽屉 ---------- */
  function openDrawer(item) {
    state.drawerItem = item;
    renderDrawer(item);
    $('res-drawer-backdrop').classList.remove('hidden');
    $('res-detail-drawer').classList.remove('hidden');
    document.body.classList.add('res-overlay-open');
    var closeBtn = $('res-drawer-close');
    if (closeBtn && closeBtn.focus) closeBtn.focus();
  }
  function closeDrawer() {
    state.drawerItem = null;
    $('res-drawer-backdrop').classList.add('hidden');
    $('res-detail-drawer').classList.add('hidden');
    document.body.classList.remove('res-overlay-open');
  }
  function renderDrawer(res) {
    var body = $('res-drawer-body');
    clear(body);
    var meta = kindMeta(res.kind);
    var cm = classifiedMeta(res.classifiedBy);
    var isUser = res.origin === 'user';
    var isPub = res.status === 'public';
    var offline = isOffline();
    var tags = [];
    (res.tags || []).forEach(function (t) {
      tags.push(el('button', {
        type: 'button', class: 'resource-tag res-drawer-tag', text: t,
        title: '在公共资源库检索「' + t + '」',
        onclick: function () {
          closeDrawer();
          setTabUi('public'); syncUrl();
          setQuery(t);
        }
      }));
    });
    var actions = [];
    if (res.fileName) {
      actions.push(el('button', {
        type: 'button', class: 'btn btn-primary', id: 'drawer-open-file', text: '预览 / 下载文件',
        onclick: function () { openResourceFile(res); }
      }));
    } else if (res.url) {
      actions.push(el('a', {
        class: 'btn btn-primary', href: fullUrl(res.url), target: '_blank', rel: 'noopener noreferrer',
        text: '打开原资源 ↗'
      }));
    }
    if (isUser) {
      actions.push(el('button', {
        type: 'button', class: 'btn btn-ghost', text: '编辑整理卡',
        onclick: function () { closeDrawer(); openOrganize(res); }
      }));
      if (isPub) {
        actions.push(el('button', {
          type: 'button', class: 'btn btn-ghost', text: '撤回公共', disabled: offline || null,
          title: offline ? '离线演示模式无法撤回公共资源' : '撤回后仅自己可见',
          onclick: function () { handleWithdraw(res); }
        }));
      } else {
        actions.push(el('button', {
          type: 'button', class: 'btn btn-ghost', text: '发布公共', disabled: offline || null,
          title: offline ? '离线演示模式无法发布到公共资源库' : '发布到公共资源库对应分区',
          onclick: function () { handlePublish(res); }
        }));
      }
      actions.push(el('button', {
        type: 'button', class: 'btn btn-ghost mine-delete-btn', text: '删除',
        onclick: function () { handleDelete(res); }
      }));
    }
    body.appendChild(el('div', { class: 'res-drawer-badges' }, [
      el('span', { class: 'res-kind-badge kind-' + (res.kind || 'other') }, [
        el('span', { class: 'resource-kind', 'aria-hidden': 'true', text: meta.icon }),
        el('span', { text: meta.label })
      ]),
      el('span', { class: 'res-diff-badge diff-' + (res.difficulty || '入门'), text: DIFF_META[res.difficulty] || res.difficulty || '入门' }),
      el('span', { class: cm.cls, text: cm.label, title: cm.desc }),
      isUser ? el('span', { class: 'res-status-badge ' + (isPub ? 'is-public' : 'is-private'), text: isPub ? '已发布公共' : '私有 · 仅自己可见' }) : el('span', { class: 'res-user-badge', text: '内置精选' })
    ]));
    body.appendChild(el('h2', { id: 'res-drawer-title', class: 'res-drawer-title', text: res.title || '未命名资源' }));
    body.appendChild(el('div', { class: 'res-drawer-path' }, [
      el('span', { text: res.domainLabel || domainLabel(res.domain) }),
      el('span', { class: 'res-crumb-sep', 'aria-hidden': 'true', text: '›' }),
      el('span', { text: res.category || '综合资料' }),
      el('span', { class: 'res-crumb-sep', 'aria-hidden': 'true', text: '›' }),
      el('span', { class: 'res-drawer-sub', text: res.subcategory || '其他资料' })
    ]));
    body.appendChild(el('div', { class: 'res-drawer-block' }, [
      el('div', { class: 'res-drawer-label', text: 'AI 摘要' }),
      el('p', { class: 'res-drawer-summary', text: res.summary || res.note || '暂无摘要' })
    ]));
    body.appendChild(el('div', { class: 'res-drawer-block res-drawer-ai' }, [
      el('div', { class: 'res-drawer-label', text: '为什么这样归类 / AI 理由' }),
      el('p', { class: 'res-drawer-reason', text: res.aiReason || '该资源由内置精选预分类或人工整理。' }),
      el('div', { class: 'res-drawer-meta-line' }, [
        el('span', { class: cm.cls, text: cm.label, title: cm.desc }),
        el('span', { text: ' ' + cm.desc })
      ])
    ]));
    if (res.note && res.note !== res.summary) {
      body.appendChild(el('div', { class: 'res-drawer-block' }, [
        el('div', { class: 'res-drawer-label', text: isUser ? '我的备注' : '资料说明' }),
        el('p', { class: 'res-drawer-note', text: res.note })
      ]));
    }
    if (tags.length) {
      body.appendChild(el('div', { class: 'res-drawer-block' }, [
        el('div', { class: 'res-drawer-label', text: '知识点标签（点击检索公共资源）' }),
        el('div', { class: 'resource-tags res-drawer-tags' }, tags)
      ]));
    }
    var infoRows = [
      ['来源', res.source || '未标注'],
      ['适合对象', res.audience || res.grade || '本科通用'],
      ['贡献者', res.contributor || (isUser ? '本机用户' : '课镜资源组')]
    ];
    if (res.fileName) infoRows.push(['文件', res.fileName + (res.fileSize ? '（' + CLUI.fmtSize(res.fileSize) + '）' : '')]);
    if (isUser && res.publishedAt) infoRows.push(['发布时间', CLUI.fmtDateTime ? CLUI.fmtDateTime(res.publishedAt) : res.publishedAt]);
    if (isUser && res.createdAt) infoRows.push(['创建时间', CLUI.fmtDateTime ? CLUI.fmtDateTime(res.createdAt) : res.createdAt]);
    var infoGrid = el('dl', { class: 'res-drawer-info' });
    infoRows.forEach(function (row) {
      infoGrid.appendChild(el('div', { class: 'res-info-row' }, [
        el('dt', { text: row[0] }), el('dd', { text: String(row[1]) })
      ]));
    });
    body.appendChild(el('div', { class: 'res-drawer-block' }, [
      el('div', { class: 'res-drawer-label', text: '资料信息' }), infoGrid
    ]));
    if (actions.length) body.appendChild(el('div', { class: 'res-drawer-actions' }, actions));
    body.appendChild(el('div', { class: 'res-drawer-block res-related-block' }, [
      el('div', { class: 'res-drawer-label', text: '同知识点相关资源' }),
      el('div', { id: 'res-related-box', class: 'res-related-box', text: '正在查找同知识点资源…' })
    ]));
    loadRelated(res);
  }
  function loadRelated(res) {
    CLApi.getResources({ scope: 'public', subcategory: res.subcategory || undefined, limit: 4 }).then(function (r) {
      var box = $('res-related-box');
      if (!box || !state.drawerItem || state.drawerItem.id !== res.id) return;
      clear(box);
      var items = ((r && r.items) || []).filter(function (x) { return x.id !== res.id; }).slice(0, 3);
      if (!items.length) { box.textContent = '当前知识点下暂无其他公共资源。'; return; }
      items.forEach(function (it) {
        var km = kindMeta(it.kind);
        box.appendChild(el('button', {
          type: 'button', class: 'res-related-item',
          onclick: function () { openDrawer(it); }
        }, [
          el('span', { class: 'res-related-kind', 'aria-hidden': 'true', text: km.icon }),
          el('span', { class: 'res-related-copy' }, [
            el('b', { text: it.title || '未命名资源' }),
            el('small', { text: (it.domainLabel || '') + ' › ' + (it.category || '') + ' › ' + (it.subcategory || '') })
          ]),
          el('span', { class: 'res-related-arrow', 'aria-hidden': 'true', text: '→' })
        ]));
      });
    }).catch(function () {
      var box = $('res-related-box');
      if (box && state.drawerItem && state.drawerItem.id === res.id) box.textContent = '相关资源加载失败。';
    });
  }

  /* ---------- 上传弹窗 ---------- */
  function openUploadModal() {
    state.uploadMode = 'file';
    state.uploadFile = null;
    state.uploadBusy = false;
    $('upload-form').reset();
    $('upload-kind').value = 'doc';
    $('upload-title').value = '';
    $('upload-note').value = '';
    $('upload-url').value = '';
    $('upload-error').classList.add('hidden');
    $('upload-file-info').classList.add('hidden');
    $('upload-dropzone').classList.remove('dragging');
    setUploadMode('file');
    updateOfflineHints();
    $('res-upload-backdrop').classList.remove('hidden');
    document.body.classList.add('res-overlay-open');
    var closeBtn = $('upload-modal-close');
    if (closeBtn && closeBtn.focus) closeBtn.focus();
  }
  function closeUploadModal() {
    if (state.uploadBusy) return;
    $('res-upload-backdrop').classList.add('hidden');
    document.body.classList.remove('res-overlay-open');
  }
  function setUploadMode(mode) {
    state.uploadMode = mode === 'url' ? 'url' : 'file';
    var btns = document.querySelectorAll('.res-upload-mode');
    Array.prototype.forEach.call(btns, function (b) {
      var active = b.getAttribute('data-upload-mode') === state.uploadMode;
      b.classList.toggle('active', active);
      b.setAttribute('aria-selected', String(active));
    });
    $('upload-pane-file').classList.toggle('hidden', state.uploadMode !== 'file');
    $('upload-pane-url').classList.toggle('hidden', state.uploadMode !== 'url');
    if ($('upload-kind').value === 'doc' || $('upload-kind').value === 'article') {
      $('upload-kind').value = state.uploadMode === 'file' ? 'doc' : 'article';
    }
    $('upload-error').classList.add('hidden');
  }
  function showUploadFile(file) {
    state.uploadFile = file || null;
    var info = $('upload-file-info');
    if (!file) { info.classList.add('hidden'); clear(info); return; }
    clear(info);
    info.appendChild(el('span', { class: 'res-file-ico', 'aria-hidden': 'true', text: '📎' }));
    info.appendChild(el('b', { text: file.name }));
    info.appendChild(el('span', { class: 'res-file-size', text: ' · ' + CLUI.fmtSize(file.size) }));
    info.appendChild(el('button', { type: 'button', class: 'res-file-remove', text: '移除', onclick: function () { $('upload-file').value = ''; showUploadFile(null); } }));
    info.classList.remove('hidden');
  }
  function showUploadError(msg) {
    var node = $('upload-error');
    node.textContent = msg || '';
    node.classList.toggle('hidden', !msg);
  }
  function submitUpload(e) {
    if (e && e.preventDefault) e.preventDefault();
    if (state.uploadBusy) return;
    showUploadError('');
    var fd = new FormData();
    var title = $('upload-title').value.trim();
    var note = $('upload-note').value.trim();
    var kind = $('upload-kind').value || 'doc';
    if (state.uploadMode === 'file') {
      var file = state.uploadFile || ($('upload-file').files && $('upload-file').files[0]) || null;
      if (!file) { showUploadError('请选择要上传的文件（PDF / PPT / Word / Markdown / TXT / 图片）。'); return; }
      var ext = (String(file.name).split('.').pop() || '').toLowerCase();
      var allowed = ['pdf', 'ppt', 'pptx', 'doc', 'docx', 'md', 'txt', 'png', 'jpg', 'jpeg', 'webp'];
      if (allowed.indexOf(ext) < 0) { showUploadError('不支持的文件类型（.' + ext + '），请上传 PDF / PPT / PPTX / DOC / DOCX / MD / TXT / 图片。'); return; }
      if (file.size > 20 * 1024 * 1024) { showUploadError('文件超过 20MB 上限，请压缩或拆分后再上传。'); return; }
      fd.append('file', file, file.name);
      if (kind === 'article') kind = 'doc';
    } else {
      var url = $('upload-url').value.trim();
      if (!/^https?:\/\/\S+$/i.test(url)) { showUploadError('请填写以 http:// 或 https:// 开头的资料链接。'); return; }
      fd.append('url', url);
    }
    fd.append('kind', kind);
    if (title) fd.append('title', title);
    if (note) fd.append('note', note);
    state.uploadBusy = true;
    var btn = $('upload-submit');
    var oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = isOffline() ? '正在保存到本机…' : 'AI 正在自动归类…';
    CLApi.uploadResource(fd).then(function (created) {
      state.uploadBusy = false;
      btn.disabled = false;
      btn.textContent = oldText;
      closeUploadModalForce();
      CLUI.toast(isOffline() ? '已保存到「我的资料」（离线本机），AI 已按规则归类。' : '上传成功，AI 已自动归类，请确认整理卡。', 'success');
      refreshAfterChange();
      openOrganize(created);
    }).catch(function (err) {
      state.uploadBusy = false;
      btn.disabled = false;
      btn.textContent = oldText;
      showUploadError(friendlyError(err));
    });
  }
  function closeUploadModalForce() {
    state.uploadBusy = false;
    $('res-upload-backdrop').classList.add('hidden');
    document.body.classList.remove('res-overlay-open');
  }

  /* ---------- AI 整理卡弹窗 ---------- */
  function fillDomainSelect(selected) {
    var sel = $('organize-domain');
    clear(sel);
    taxonomy().forEach(function (d) {
      sel.appendChild(el('option', { value: d.key, text: (d.icon || '') + ' ' + d.label }));
    });
    if (selected) sel.value = selected;
    if (!sel.value && sel.options.length) sel.selectedIndex = 0;
  }
  function fillCategorySelect(domainKey, selected) {
    var sel = $('organize-category');
    clear(sel);
    var d = domainByKey(domainKey);
    ((d && d.categories) || []).forEach(function (c) {
      sel.appendChild(el('option', { value: c.name, text: c.name }));
    });
    if (selected) sel.value = selected;
    if (!sel.value && sel.options.length) sel.selectedIndex = 0;
  }
  function fillSubSelect(domainKey, categoryName, selected) {
    var sel = $('organize-subcategory');
    clear(sel);
    var d = domainByKey(domainKey);
    var cat = null;
    if (d) {
      (d.categories || []).forEach(function (c) { if (c.name === categoryName) cat = c; });
    }
    ((cat && cat.subcategories) || []).forEach(function (s) {
      sel.appendChild(el('option', { value: s, text: s }));
    });
    if (selected) sel.value = selected;
    if (!sel.value && sel.options.length) sel.selectedIndex = 0;
  }
  function openOrganize(item) {
    state.organizeItem = Object.assign({}, item);
    state.organizeBusy = false;
    $('organize-error').classList.add('hidden');
    $('organize-title').value = item.title || '';
    $('organize-kind').value = item.kind || 'doc';
    if (!$('organize-kind').value) $('organize-kind').value = 'doc';
    fillDomainSelect(item.domain || 'other');
    var dom = $('organize-domain').value;
    var cat = item.category || '';
    fillCategorySelect(dom, cat);
    var catVal = $('organize-category').value;
    fillSubSelect(dom, catVal, item.subcategory || '');
    $('organize-difficulty').value = item.difficulty || '入门';
    if (!$('organize-difficulty').value) $('organize-difficulty').value = '入门';
    $('organize-audience').value = item.audience || item.grade || '';
    $('organize-tags').value = (item.tags || []).join('，');
    $('organize-summary').value = item.summary || '';
    $('organize-note').value = item.note || '';
    renderOrganizeBanner(item);
    updateOfflineHints();
    $('organize-backdrop').classList.remove('hidden');
    document.body.classList.add('res-overlay-open');
    var closeBtn = $('organize-close');
    if (closeBtn && closeBtn.focus) closeBtn.focus();
  }
  function renderOrganizeBanner(item) {
    var cm = classifiedMeta(item.classifiedBy);
    var badge = $('organize-ai-badge');
    badge.textContent = cm.label;
    badge.className = cm.cls;
    badge.title = cm.desc;
    $('organize-ai-reason').textContent = item.aiReason || '已根据标题、简介与内容自动归类，可手动调整。';
    $('organize-ai-meta').textContent = '来源：' + (item.source || '未标注') + ' · 当前状态：' + (item.status === 'public' ? '已发布公共' : '私有（仅自己可见）') + ' · 归类：' + cm.desc;
  }
  function updateOfflineHints() {
    var offline = isOffline();
    var up = $('upload-offline-hint');
    if (up) {
      up.textContent = offline ? '当前离线演示：资料会保存在本机「我的资料」，归类标注为「规则归类」；发布到公共资源库需连接后端服务。' : '';
      up.classList.toggle('hidden', !offline);
    }
    var submit = $('upload-submit');
    if (submit && !state.uploadBusy) submit.textContent = offline ? '保存到我的资料（本机）' : '上传并由 AI 自动归类';
    var orgHint = $('organize-offline-hint');
    if (orgHint) {
      orgHint.textContent = offline ? '离线演示模式：修改只保存在本机「我的资料」；发布到公共资源库需连接后端服务。' : '';
      orgHint.classList.toggle('hidden', !offline);
    }
    var pubBtn = $('organize-publish');
    if (pubBtn) {
      var disabled = offline || state.organizeBusy;
      pubBtn.disabled = disabled;
      pubBtn.title = offline ? '离线演示模式无法发布到公共资源库，请连接后端服务后重试' : '保存当前修改并发布到公共资源库';
    }
  }
  function closeOrganize() {
    if (state.organizeBusy) return;
    var had = !!state.organizeItem;
    $('organize-backdrop').classList.add('hidden');
    state.organizeItem = null;
    if (state.drawerItem || !$('res-upload-backdrop').classList.contains('hidden')) {
      // 保持抽屉/上传的滚动锁；否则恢复
    } else {
      document.body.classList.remove('res-overlay-open');
    }
    if (had) refreshAfterChange();
  }
  function showOrganizeError(msg) {
    var node = $('organize-error');
    node.textContent = msg || '';
    node.classList.toggle('hidden', !msg);
  }
  function collectOrganizePatch() {
    var title = $('organize-title').value.trim();
    if (!title) return { error: '标题不能为空，请填写后再保存。' };
    var tags = splitTags($('organize-tags').value);
    if (!tags.length) return { error: '请至少保留 1 个知识点标签（用逗号分隔）。' };
    if (tags.length > 8) tags = tags.slice(0, 8);
    return {
      patch: {
        title: title,
        kind: $('organize-kind').value || 'doc',
        domain: $('organize-domain').value,
        category: $('organize-category').value,
        subcategory: $('organize-subcategory').value,
        difficulty: $('organize-difficulty').value || '入门',
        audience: $('organize-audience').value.trim() || '本科通用',
        tags: tags,
        summary: $('organize-summary').value.trim(),
        note: $('organize-note').value.trim()
      }
    };
  }
  function setOrganizeBusy(busy) {
    state.organizeBusy = busy;
    $('organize-save').disabled = busy;
    $('organize-close-btn').disabled = busy;
    $('organize-close').disabled = busy;
    $('organize-save').textContent = busy ? '保存中…' : '保存修改';
    updateOfflineHints();
    if (!busy && $('organize-publish')) {
      $('organize-publish').textContent = '保存并发布公共';
    } else if (busy && $('organize-publish')) {
      $('organize-publish').textContent = '处理中…';
    }
  }
  function saveOrganize(alsoPublish) {
    if (state.organizeBusy || !state.organizeItem) return;
    showOrganizeError('');
    var res = collectOrganizePatch();
    if (res.error) { showOrganizeError(res.error); return; }
    if (alsoPublish && isOffline()) {
      showOrganizeError('离线演示模式无法发布到公共资源库：修改可先「保存修改」保存在本机，连接后端后再发布。');
      return;
    }
    setOrganizeBusy(true);
    var itemId = state.organizeItem.id;
    CLApi.updateResource(itemId, res.patch).then(function (updated) {
      state.organizeItem = updated;
      renderOrganizeBanner(updated);
      refreshAfterChange();
      if (!alsoPublish) {
        CLUI.toast('已保存修改' + (updated.classifiedBy === 'manual' ? '（分类已标记为手动调整）' : ''), 'success');
        setOrganizeBusy(false);
        return null;
      }
      return CLApi.publishResource(itemId).then(function () {
        CLUI.toast('已保存并发布到公共资源库，对应分区已可看到。', 'success');
        setOrganizeBusy(false);
        closeOrganize();
        refreshAfterChange();
      });
    }).catch(function (err) {
      setOrganizeBusy(false);
      showOrganizeError(friendlyError(err));
    });
  }

  /* ---------- 事件绑定 ---------- */
  function buildQuickChips() {
    var box = $('resource-quick-chips');
    clear(box);
    box.appendChild(el('span', { class: 'res-quick-label', text: '热门检索' }));
    QUICK_TERMS.forEach(function (term) {
      box.appendChild(el('button', {
        type: 'button', class: 'res-quick-chip', text: term, title: '搜索「' + term + '」',
        onclick: function () {
          setTabUi('public');
          setQuery(term);
          syncUrl();
        }
      }));
    });
  }
  var searchTimer = null;
  $('resource-search').addEventListener('input', function (e) {
    state.q = e.target.value.trim();
    $('resource-search-clear').classList.toggle('hidden', !state.q);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () { refreshPublic(false); syncUrl(); }, 220);
  });
  $('resource-search').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') {
      e.preventDefault(); clearTimeout(searchTimer);
      state.q = $('resource-search').value.trim();
      refreshPublic(false); syncUrl();
    } else if (e.key === 'Escape' && state.q) {
      setQuery('');
    }
  });
  $('resource-search-clear').addEventListener('click', function () {
    setQuery(''); $('resource-search').focus();
  });
  $('resource-reset-btn').addEventListener('click', function () {
    resetPublicFilters(); $('resource-search').focus();
  });
  $('resource-kind-chips').addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-kind]') : null;
    if (!btn) return;
    var v = btn.getAttribute('data-kind') || null;
    state.kind = state.kind === v ? null : v;
    refreshPublic(false); syncUrl();
  });
  $('resource-difficulty-chips').addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-difficulty]') : null;
    if (!btn) return;
    var v = btn.getAttribute('data-difficulty') || null;
    state.difficulty = state.difficulty === v ? null : v;
    refreshPublic(false); syncUrl();
  });
  $('res-domain-nav').addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-domain]') : null;
    if (!btn) return;
    pickDomain(btn.getAttribute('data-domain') || null);
  });
  $('res-sub-panel').addEventListener('click', function (e) {
    var clearBtn = e.target.closest ? e.target.closest('[data-domain-clear]') : null;
    if (clearBtn) { pickDomain(null); return; }
    var subBtn = e.target.closest ? e.target.closest('[data-sub]') : null;
    if (subBtn) {
      var cat = subBtn.getAttribute('data-cat');
      var sub = subBtn.getAttribute('data-sub');
      if (state.category === cat && state.subcategory === sub) pickSubcategory(cat, null);
      else pickSubcategory(cat, sub);
      return;
    }
    var catBtn = e.target.closest ? e.target.closest('[data-cat]') : null;
    if (catBtn) {
      var c = catBtn.getAttribute('data-cat') || null;
      if (c === null) pickSubcategory(null, null);
      else if (state.category === c && !state.subcategory) pickSubcategory(null, null);
      else pickSubcategory(c, null);
    }
  });
  $('res-active-filters').addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-filter]') : null;
    if (!btn) return;
    removeFilter(btn.getAttribute('data-filter'));
  });
  $('resource-list').addEventListener('click', onPublicListClick);
  $('resource-list').addEventListener('keydown', function (e) {
    if (e.key === 'Enter' || e.key === ' ') {
      var t = e.target;
      if (t && t.classList && (t.classList.contains('res-title-btn') || t.classList.contains('res-open-detail'))) {
        e.preventDefault(); onPublicListClick(e);
      }
    }
  });

  // 双 Tab
  Array.prototype.forEach.call(document.querySelectorAll('.res-tab'), function (btn) {
    btn.addEventListener('click', function () { switchTab(btn.getAttribute('data-res-tab')); });
  });

  // 我的资料
  $('mine-list').addEventListener('click', onMineListClick);
  $('mine-filter-chips').addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-mine-filter]') : null;
    if (!btn) return;
    state.mineFilter = btn.getAttribute('data-mine-filter') || 'all';
    renderMine();
  });
  $('res-upload-open').addEventListener('click', openUploadModal);
  $('mine-upload-open').addEventListener('click', openUploadModal);

  // 上传弹窗
  $('upload-modal-close').addEventListener('click', closeUploadModal);
  $('upload-cancel').addEventListener('click', closeUploadModal);
  $('res-upload-backdrop').addEventListener('click', function (e) { if (e.target === $('res-upload-backdrop')) closeUploadModal(); });
  Array.prototype.forEach.call(document.querySelectorAll('.res-upload-mode'), function (b) {
    b.addEventListener('click', function () { setUploadMode(b.getAttribute('data-upload-mode')); });
  });
  $('upload-file').addEventListener('change', function (e) {
    showUploadFile((e.target.files && e.target.files[0]) || null);
    showUploadError('');
  });
  (function bindDropzone() {
    var zone = $('upload-dropzone');
    if (!zone) return;
    ['dragenter', 'dragover'].forEach(function (ev) {
      zone.addEventListener(ev, function (e) { e.preventDefault(); e.stopPropagation(); zone.classList.add('dragging'); });
    });
    ['dragleave', 'drop'].forEach(function (ev) {
      zone.addEventListener(ev, function (e) { e.preventDefault(); e.stopPropagation(); zone.classList.remove('dragging'); });
    });
    zone.addEventListener('drop', function (e) {
      var f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) { showUploadFile(f); showUploadError(''); }
    });
  })();
  $('upload-form').addEventListener('submit', submitUpload);

  // AI 整理卡
  $('organize-close').addEventListener('click', closeOrganize);
  $('organize-close-btn').addEventListener('click', closeOrganize);
  $('organize-backdrop').addEventListener('click', function (e) { if (e.target === $('organize-backdrop')) closeOrganize(); });
  $('organize-domain').addEventListener('change', function () {
    var dom = $('organize-domain').value;
    fillCategorySelect(dom, null);
    fillSubSelect(dom, $('organize-category').value, null);
  });
  $('organize-category').addEventListener('change', function () {
    fillSubSelect($('organize-domain').value, $('organize-category').value, null);
  });
  $('organize-save').addEventListener('click', function () { saveOrganize(false); });
  $('organize-publish').addEventListener('click', function () { saveOrganize(true); });

  // 详情抽屉
  $('res-drawer-close').addEventListener('click', closeDrawer);
  $('res-drawer-backdrop').addEventListener('click', closeDrawer);

  // ESC 关闭最上层弹层
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    if (!$('organize-backdrop').classList.contains('hidden')) { closeOrganize(); return; }
    if (!$('res-upload-backdrop').classList.contains('hidden')) { closeUploadModal(); return; }
    if (!$('res-detail-drawer').classList.contains('hidden')) closeDrawer();
  });

  window.addEventListener('cl-mode', function () {
    updateModeBadge();
    if (!$('organize-backdrop').classList.contains('hidden')) updateOfflineHints();
    state.recLoaded = false;
    loadResRecommendations(false);
  });
  window.addEventListener('cl-auth', function () {
    state.recLoaded = false; state.recData = null;
    loadResRecommendations(true);
  });

  /* ---------- v0.7 AI 个性化推荐（登录后按身份 + 行为推送公共资源） ---------- */
  function recLoginCta(body, text, linkText) {
    clear(body);
    body.appendChild(el('div', { class: 'rec-empty' }, [
      el('p', { text: text }),
      el('a', { class: 'btn btn-sm btn-primary', href: 'account.html?next=resources.html', text: linkText || '登录 / 注册账号' })
    ]));
  }
  function recSkeleton(body) {
    clear(body);
    for (var i = 0; i < 4; i++) {
      body.appendChild(el('div', { class: 'rec-card rec-card-skeleton', 'aria-hidden': 'true' }, [
        el('div', { class: 'rec-sk-line rec-sk-40' }),
        el('div', { class: 'rec-sk-line rec-sk-90' }),
        el('div', { class: 'rec-sk-line rec-sk-70' }),
        el('div', { class: 'rec-sk-line rec-sk-55' })
      ]));
    }
  }
  function loadResRecommendations(force) {
    var wrap = $('res-recommend');
    if (!wrap) return;
    var body = $('res-rec-body'), badge = $('res-rec-provider'), summary = $('res-rec-summary'), refresh = $('res-rec-refresh');
    wrap.classList.remove('hidden');
    if (isOffline()) {
      badge.textContent = '离线不可用'; badge.className = 'badge badge-low'; badge.title = '离线演示模式不伪造个性化推荐';
      summary.textContent = '离线演示模式：个性化推荐需要连接后端并登录账号，不会伪造推荐结果。';
      refresh.classList.add('hidden');
      recLoginCta(body, '连接后端并登录账号后，这里会按你的年级/专业或学科/授课年级推送公共资源。', '去账号中心登录');
      return;
    }
    if (!CLApi.getToken()) {
      badge.textContent = '未登录'; badge.className = 'badge'; badge.title = '登录后开启个性化推荐';
      summary.textContent = '登录后按身份（学生：年级 + 专业；教师：学科 + 授课年级）与错题薄弱点个性化推荐公共资源。';
      refresh.classList.add('hidden');
      recLoginCta(body, '公共资源仍可自由浏览；登录账号后解锁「AI 为你推荐」。', '登录 / 注册账号');
      return;
    }
    if (!force && state.recLoaded && state.recData) { renderResRecommendations(state.recData); return; }
    var seq = ++state.recSeq;
    badge.textContent = '加载中'; badge.className = 'badge'; badge.title = '';
    summary.textContent = '正在根据你的身份与学习行为生成推荐…';
    refresh.classList.add('hidden');
    recSkeleton(body);
    CLApi.getRecommendations({ scene: 'home', limit: 4 }).then(function (r) {
      if (seq !== state.recSeq) return;
      state.recLoaded = true; state.recData = r;
      renderResRecommendations(r);
    }).catch(function (e) {
      if (seq !== state.recSeq) return;
      state.recLoaded = false; state.recData = null;
      if (e && (e.status === 401 || e.code === 'AUTH_REQUIRED' || e.code === 'AUTH_INVALID')) {
        badge.textContent = '登录已失效'; badge.className = 'badge badge-low';
        summary.textContent = '登录已失效，请重新登录后查看个性化推荐。';
        refresh.classList.add('hidden');
        recLoginCta(body, '请重新登录账号以恢复个性化推荐。', '重新登录');
        return;
      }
      badge.textContent = '加载失败'; badge.className = 'badge badge-low'; badge.title = friendlyError(e);
      summary.textContent = '推荐加载失败：' + friendlyError(e);
      refresh.classList.remove('hidden');
      clear(body);
      body.appendChild(el('div', { class: 'rec-empty' }, [
        el('p', { text: '暂时无法获取个性化推荐：' + friendlyError(e) }),
        el('button', { type: 'button', class: 'btn btn-sm', text: '重新加载推荐', onclick: function () { loadResRecommendations(true); } })
      ]));
    });
  }
  function renderResRecommendations(r) {
    var body = $('res-rec-body'), badge = $('res-rec-provider'), summary = $('res-rec-summary'), refresh = $('res-rec-refresh');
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
    clear(body);
    if (!items.length) {
      body.appendChild(el('div', { class: 'rec-empty', text: '暂无可推荐资源：请到账号中心补全你的年级/专业或学科/授课年级。' }));
      return;
    }
    items.forEach(function (it) {
      var tags = [];
      if (it.grade) tags.push(it.grade);
      if (it.subject) tags.push(it.subject);
      if (it.teachStage) tags.push(it.teachStage);
      if (it.difficulty) tags.push(it.difficulty);
      var card = el('article', { class: 'rec-card' }, [
        el('div', { class: 'rec-card-top' }, [
          el('span', { class: 'rec-kind', text: kindMeta(it.kind).icon + ' ' + kindMeta(it.kind).label }),
          el('span', { class: 'rec-score', text: it.provider === 'dashscope' ? 'AI 推荐' : '规则匹配' })
        ]),
        el('h3', { class: 'rec-title', text: it.title || '未命名资源' }),
        el('p', { class: 'rec-reason', text: it.reason || '与你的身份匹配' }),
        el('p', { class: 'rec-summary', text: it.summary || it.note || '' }),
        el('div', { class: 'rec-tags' }, tags.map(function (t) { return el('span', { class: 'rec-tag', text: t }); })),
        el('div', { class: 'rec-card-foot' }, [
          el('span', { class: 'rec-match', text: (it.matchTags || []).slice(0, 2).join(' · ') }),
          el('button', {
            type: 'button', class: 'rec-link', text: '查看推荐理由与详情 →',
            onclick: function () {
              var copy = Object.assign({}, it, { aiReason: '推荐理由：' + (it.reason || '与你的身份匹配') });
              openDrawer(copy);
            }
          })
        ])
      ]);
      body.appendChild(card);
    });
  }

  /* ---------- 启动 ---------- */
  if ($('res-rec-refresh')) $('res-rec-refresh').addEventListener('click', function () { loadResRecommendations(true); });
  loadResRecommendations(false);
  readUrlState();
  buildQuickChips();
  $('resource-search').value = state.q;
  $('resource-search-clear').classList.toggle('hidden', !state.q);
  setTabUi(state.tab);
  updateModeBadge();
  if (state.tab === 'mine') { refreshMine(true); refreshPublic(false); }
  else refreshPublic(true);
})();