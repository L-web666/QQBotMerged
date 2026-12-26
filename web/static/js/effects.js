/* ==========================================================================
   视觉动效：按钮涟漪、会话列表错峰入场、图片渐显、平滑滚动、主题与动画强度
   ========================================================================== */
(function (global) {
  'use strict';
  var U = global.Util;

  /* ---------------- 主题与动画强度 ---------------- */
  function applyUiPrefs() {
    var ui = (U.BOOT.ui || {});
    document.body.setAttribute('data-theme', ui.theme || 'auto');
    document.body.setAttribute('data-anim', ui.animation || 'full');
    document.body.setAttribute('data-compact', ui.compact ? '1' : '0');
    // 用了服务端配置当准，本地缓存跟着写一份，避免旧缓存和配置打架
    try { localStorage.setItem('qbm-theme', ui.theme || 'auto'); } catch (e) { /* 忽略 */ }
  }

  /* 顶栏主题按钮改的是配置项 `ui.theme`（全局）。把它同步到设置页的
     「主题」下拉框与已缓存的配置里 —— 否则用户切了主题以后一点保存设置，
     表单里那个旧值又把主题改回去了。 */
  function syncThemeToSettingsUi(theme) {
    var spec = global.Settings && global.Settings.spec;
    if (spec && spec.config && spec.config.ui) spec.config.ui.theme = theme;
    try {
      var select = document.querySelector('[data-field="ui.theme"] [data-enum]');
      if (select) select.value = theme;
    } catch (e) { /* 忽略 */ }
  }

  function applyTheme(theme) {
    document.body.setAttribute('data-theme', theme);
    try { localStorage.setItem('qbm-theme', theme); } catch (e) { /* 忽略隐私模式限制 */ }
    syncThemeToSettingsUi(theme);
  }

  // 连点主题按钮时把保存请求排成一队，避免响应乱序把最终主题改回中间值
  var themeSaveChain = Promise.resolve();

  function cycleTheme() {
    var order = ['auto', 'light', 'dark'];
    var current = document.body.getAttribute('data-theme') || 'auto';
    var next = order[(order.indexOf(current) + 1) % order.length];
    applyTheme(next);
    // **必须写回服务端**：主题是配置项 ui.theme（全局设置）。
    // 不写回的话，刷新后启动数据（BOOT）里还是旧主题；而且只要点一下
    // 「保存配置」，表单里旧的主题值就会把刚切好的主题改回去。
    if (U.postJSON) {
      themeSaveChain = themeSaveChain.then(function () {
        return U.postJSON('/api/admin/config', { config: { ui: { theme: next } } });
      }).catch(function (error) {
        U.toast('主题没能保存：' + (error && error.message ? error.message : error),
                'err', 5000);
      });
    }
    U.toast('主题：' + ({ auto: '跟随系统', light: '浅色', dark: '深色' })[next], 'ok', 1800);
  }

  function restoreTheme() {
    try {
      var saved = localStorage.getItem('qbm-theme');
      if (saved) document.body.setAttribute('data-theme', saved);
    } catch (e) { /* 忽略 */ }
  }

  /* ---------------- 涟漪反馈 ---------------- */
  function attachRipple(root) {
    (root || document).addEventListener('pointerdown', function (event) {
      var target = event.target.closest('.btn, .icon-btn, .nav-item, .tool-btn, .ghost-btn');
      if (!target || document.body.getAttribute('data-anim') === 'off') return;
      var rect = target.getBoundingClientRect();
      var ripple = document.createElement('span');
      ripple.className = 'ripple';
      ripple.style.left = (event.clientX - rect.left) + 'px';
      ripple.style.top = (event.clientY - rect.top) + 'px';
      target.appendChild(ripple);
      setTimeout(function () { if (ripple.parentNode) ripple.parentNode.removeChild(ripple); }, 560);
    }, { passive: true });
  }

  /* ---------------- 列表错峰 ---------------- */
  function stagger(container, selector) {
    if (!container) return;
    var items = container.querySelectorAll(selector || '.conv-item');
    for (var i = 0; i < items.length; i++) {
      items[i].style.setProperty('--i', Math.min(i, 12));
    }
  }

  /* ---------------- 图片渐显 ---------------- */
  function fadeImages(root) {
    if (!root) return;
    var images = root.querySelectorAll('img:not(.loaded)');
    for (var i = 0; i < images.length; i++) {
      (function (img) {
        if (img.complete && img.naturalWidth) {
          img.classList.add('loaded');
        } else {
          img.addEventListener('load', function () { img.classList.add('loaded'); });
          img.addEventListener('error', function () { img.classList.add('loaded'); });
        }
      })(images[i]);
    }
  }

  /* ---------------- 平滑滚动 ---------------- */
  function scrollToBottom(node) {
    if (!node) return;
    try {
      node.scrollTo({ top: node.scrollHeight, behavior: 'smooth' });
    } catch (e) {
      node.scrollTop = node.scrollHeight;
    }
  }

  function nearBottom(node, threshold) {
    if (!node) return true;
    return node.scrollHeight - node.scrollTop - node.clientHeight < (threshold || 120);
  }

  /* ---------------- 本地存储（会话/页面记忆） ---------------- */
  function remember(key, value) {
    try { localStorage.setItem('qbm-' + key, value); } catch (e) { /* 忽略 */ }
  }
  function recall(key) {
    try { return localStorage.getItem('qbm-' + key); } catch (e) { return null; }
  }

  global.Effects = {
    applyUiPrefs: applyUiPrefs,
    cycleTheme: cycleTheme,
    restoreTheme: restoreTheme,
    attachRipple: attachRipple,
    stagger: stagger,
    fadeImages: fadeImages,
    scrollToBottom: scrollToBottom,
    nearBottom: nearBottom,
    remember: remember,
    recall: recall
  };
  // 防止整个对象被别人替换掉（对象内部字段照旧可改，见 util.js 的 protectGlobal）
  if (typeof global.__qbmProtect === 'function') global.__qbmProtect('Effects', global.Effects);
})(window);
