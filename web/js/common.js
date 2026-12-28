/**
 * 课镜 ClassLens · 通用 UI 工具（横幅 / toast / 格式化 / DOM）
 * 暴露全局 window.CLUI。依赖 CLApi（banner 状态）。
 */
(function () {
  'use strict';

  function qs(name) {
    return new URLSearchParams(location.search).get(name);
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  /** 毫秒 → mm:ss（超过 1 小时 h:mm:ss） */
  function fmtMs(ms) {
    ms = Math.max(0, Math.round(ms || 0));
    var s = Math.floor(ms / 1000);
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
    function p(n) { return String(n).padStart(2, '0'); }
    return h > 0 ? h + ':' + p(m) + ':' + p(ss) : p(m) + ':' + p(ss);
  }
  function fmtPct(x, digits) {
    if (x == null || isNaN(x)) return '—';
    return (x * 100).toFixed(digits == null ? 1 : digits) + '%';
  }
  function fmtDateTime(iso) {
    if (!iso) return '—';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    function p(n) { return String(n).padStart(2, '0'); }
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }
  function fmtSize(bytes) {
    if (bytes == null) return '—';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / 1048576).toFixed(1) + ' MB';
  }
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (k === 'class') node.className = attrs[k];
      else if (k === 'text') node.textContent = attrs[k];
      else if (k === 'html') node.innerHTML = attrs[k];
      else if (k.slice(0, 2) === 'on' && typeof attrs[k] === 'function') node.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] != null) node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) {
      if (c == null) return;
      node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return node;
  }

  /* ---------- toast ---------- */
  function toast(msg, kind, ms) {
    var root = document.getElementById('toast-root');
    if (!root) {
      root = el('div', { id: 'toast-root' });
      document.body.appendChild(root);
    }
    var t = el('div', { class: 'toast' + (kind ? ' ' + kind : ''), text: msg, role: 'status' });
    root.appendChild(t);
    setTimeout(function () { t.remove(); }, ms || 3800);
  }

  /* ---------- 离线横幅 + 模式徽标（诚实标注） ---------- */
  function renderBanner() {
    var slot = document.getElementById('banner-slot');
    var chip = document.getElementById('mode-chip');
    var st = window.CLApi ? CLApi.state : { mode: 'unknown' };
    if (chip) {
      chip.className = 'mode-chip ' + (st.mode === 'online' ? 'online' : st.mode === 'offline' ? 'offline' : '');
      chip.textContent = st.mode === 'online' ? '在线 · 后端已连接' : st.mode === 'offline' ? '离线演示模式' : '后端状态未知';
      chip.title = st.reason || '';
    }
    if (!slot) return;
    slot.innerHTML = '';
    if (st.mode === 'offline') {
      slot.appendChild(el('div', { class: 'banner-offline', id: 'offline-banner', role: 'alert' }, [
        el('strong', { text: '离线演示模式' }),
        el('span', { text: '后端不可达或已手动开启离线演示：以下数据与处理流程为本地模拟（内置样例课时 les_20261215_001），不代表真实课堂结果。' }),
        el('div', { class: 'reason', text: st.reason || '' })
      ]));
    } else if (st.fallbackNotice) {
      slot.appendChild(el('div', { class: 'banner-offline', id: 'offline-banner', role: 'alert' }, [
        el('strong', { text: '样例数据回退' }),
        el('span', { text: st.fallbackNotice })
      ]));
    }
  }
  function initBanner() {
    renderBanner();
    window.addEventListener('cl-mode', renderBanner);
  }

  /* ---------- 模态可访问性（共享渲染层）：焦点困留 + ESC ----------
   * 不改变各模态业务逻辑：deck 模态自带 ESC 关闭（deck.js），此处只补
   * Tab 焦点困留；其余模态 ESC 等价于点击其既有「关闭/取消」按钮。 */
  function topOverlay() {
    var list = document.querySelectorAll('.modal-overlay');
    for (var i = list.length - 1; i >= 0; i--) {
      if (list[i].getClientRects().length > 0) return list[i];
    }
    return null;
  }
  function focusables(overlay) {
    var sel = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    return Array.prototype.filter.call(overlay.querySelectorAll(sel), function (n) {
      return n.getClientRects().length > 0;
    });
  }
  document.addEventListener('keydown', function (e) {
    var ov = topOverlay();
    if (!ov) return;
    if (e.key === 'Escape') {
      if (ov.id === 'deck-modal') return; // deck.js 已处理
      var closeBtn = ov.querySelector('#quiz-close-btn, #profile-cancel-btn');
      if (closeBtn) { e.preventDefault(); closeBtn.click(); }
      return;
    }
    if (e.key !== 'Tab') return;
    var f = focusables(ov);
    if (!f.length) { e.preventDefault(); return; }
    var first = f[0], last = f[f.length - 1];
    var active = document.activeElement;
    if (!ov.contains(active)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); return; }
    if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
  });
  // 模态打开时把焦点移入（新插入的 .modal-overlay）
  new MutationObserver(function (muts) {
    muts.forEach(function (m) {
      Array.prototype.forEach.call(m.addedNodes, function (n) {
        if (n.nodeType !== 1) return;
        var ov = n.classList && n.classList.contains('modal-overlay') ? n
          : (n.querySelector ? n.querySelector('.modal-overlay') : null);
        if (!ov || ov.contains(document.activeElement)) return;
        var f = focusables(ov);
        if (f.length) f[0].focus();
      });
    });
  }).observe(document.body, { childList: true, subtree: true });

  window.CLUI = {
    qs: qs, esc: esc, el: el, toast: toast,
    fmtMs: fmtMs, fmtPct: fmtPct, fmtDateTime: fmtDateTime, fmtSize: fmtSize,
    initBanner: initBanner, renderBanner: renderBanner,
    modalFocusables: focusables
  };
})();
