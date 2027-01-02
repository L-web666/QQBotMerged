/* ==========================================================================
   公共工具（命名空间：Util / App / Chat / Settings / Admin / Groups）
   注意：原两个程序的前端脚本存在 7 组同名全局函数（loadConfig/saveConfig/show/url/TOKEN 等），
   合并时已全部收进各自的命名空间对象，避免互相覆盖。
   ========================================================================== */
(function (global) {
  'use strict';

  /* 启动数据来自模板里的 `#boot-data`（type="application/json"，不会被 CSP 当内联脚本拦住）。
     访问令牌直接从 URL 读，不再需要模板里的内联赋值（CSP 的 script-src 会拒绝内联脚本）。
     两者都做兼容：万一以后有人放回 window.__BOOT__ 也仍然能取到。 */
  function readBoot() {
    var node = global.document ? global.document.getElementById('boot-data') : null;
    if (node && node.textContent) {
      try {
        var parsed = JSON.parse(node.textContent);
        if (parsed && typeof parsed === 'object') return parsed;
      } catch (e) { /* 解析失败就退回下面的兼容路径 */ }
    }
    return global.__BOOT__ || {};
  }

  function storeToken(token) {
    try {
      if (token && global.localStorage) global.localStorage.setItem('qbm-token', token);
    } catch (e) { /* 忽略隐私模式限制 */ }
  }

  function readToken() {
    // 1) 地址里带了 ?token=：以它为准，并记到本地 —— 之后刷新 / 去掉查询串也能进
    try {
      var params = new URLSearchParams(global.location ? global.location.search : '');
      var fromUrl = params.get('token') || '';
      if (fromUrl) {
        storeToken(fromUrl);
        return fromUrl;
      }
    } catch (e) { /* 老浏览器没有 URLSearchParams */ }
    // 2) 本地记住的令牌（启动提示里说的"浏览器会记住这次的令牌"）
    try {
      var saved = global.localStorage ? global.localStorage.getItem('qbm-token') : '';
      if (saved) return saved;
    } catch (e) { /* 忽略 */ }
    return global.__URL_TOKEN__ || '';
  }

  var BOOT = readBoot();
  var TOKEN = readToken();

  function apiUrl(path) {
    if (!TOKEN) return path;
    return path + (path.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN);
  }

  function el(id) { return document.getElementById(id); }

  /* 把一个命名空间挂成"只读的全局绑定"：
     目的不是冻结对象本身（那会让 `Chat.byKey = {}` 这类整字段重新赋值全部失效），
     而是防止**整个对象被别人替换掉**（别的脚本 / 控制台 / 被注入的页面）。
     做法：先普通赋值保证一定挂得上，再重定义成 writable=false / configurable=false。 */
  function protectGlobal(name, value) {
    try {
      global[name] = value;
    } catch (e) { /* 只读环境下普通赋值会失败：下面用 defineProperty 再试 */ }
    try {
      // 用裸 Object（浏览器里就是 window.Object；某些测试/沙箱环境的 window 桩上没有挂 Object）
      Object.defineProperty(global, name, {
        value: value, writable: false, enumerable: true, configurable: false
      });
    } catch (e) { /* 环境不支持 / 已定义过：保留普通赋值的结果 */ }
    return value;
  }
  global.__qbmProtect = protectGlobal;      // 供其它几个脚本文件使用

  function esc(text) {
    return String(text === undefined || text === null ? '' : text)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function getPath(obj, path) {
    var parts = String(path || '').split('.');
    var node = obj;
    for (var i = 0; i < parts.length; i++) {
      if (node === null || node === undefined) return undefined;
      node = node[parts[i]];
    }
    return node;
  }

  function setPath(obj, path, value) {
    var parts = String(path || '').split('.');
    var node = obj;
    for (var i = 0; i < parts.length - 1; i++) {
      if (typeof node[parts[i]] !== 'object' || node[parts[i]] === null) node[parts[i]] = {};
      node = node[parts[i]];
    }
    node[parts[parts.length - 1]] = value;
    return obj;
  }

  /* ---------------- 网络 ---------------- */
  function getJSON(path) {
    return fetch(apiUrl(path), { credentials: 'same-origin' }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (response.status === 401) {
          throw new Error('访问令牌无效：请在网址后面加上 ?token=你的令牌');
        }
        // 非 2xx 时优先用后端文案，并把响应体一起抛出来，页面才能显示真实原因
        if (!response.ok) {
          var error = new Error(data && data.message ? data.message : ('HTTP ' + response.status));
          error.payload = data || {};
          throw error;
        }
        return data;
      });
    });
  }

  /* ---------------- 当前机器人（全局） ----------------
     左侧导航栏顶部的选择器决定"整个后台针对哪个机器人"：
     设置页写进它的覆盖、聊天窗口只显示它的会话、群管理用它调接口。
  */
  var ActiveBot = {
    id: '',
    listeners: [],
    onChange: function (fn) { if (typeof fn === 'function') ActiveBot.listeners.push(fn); },
    emit: function () {
      for (var i = 0; i < ActiveBot.listeners.length; i++) {
        try { ActiveBot.listeners[i](ActiveBot.id); } catch (e) { /* 忽略单个订阅者错误 */ }
      }
    },
  };

  function qs(name) {
    if (ActiveBot.id) return name + (name.indexOf('?') >= 0 ? '&' : '?') + 'bot=' +
      encodeURIComponent(ActiveBot.id);
    return name;
  }

  function setActiveBot(botId) {
    ActiveBot.id = botId || '';
    try { localStorage.setItem('qbm-active-bot', ActiveBot.id); } catch (e) { /* 忽略 */ }
    ActiveBot.emit();
  }

  function restoreActiveBot() {
    try { ActiveBot.id = localStorage.getItem('qbm-active-bot') || ''; } catch (e) { ActiveBot.id = ''; }
    if (ActiveBot.id === 'all') ActiveBot.id = '';
    return ActiveBot.id;
  }

  function postJSON(path, body) {
    var payload = body || {};
    if (ActiveBot.id && payload.bot_id === undefined) payload.bot_id = ActiveBot.id;
    return fetch(apiUrl(path), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          var error = new Error(data && data.message ? data.message : ('HTTP ' + response.status));
          error.payload = data;
          throw error;
        }
        return data;
      });
    });
  }

  /* 上传表单（支持进度回调：大文件走官方分片上传时，用户能看到"传到哪了"） */
  function upload(path, formData, onProgress) {
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      xhr.open('POST', apiUrl(path), true);
      xhr.withCredentials = true;
      if (onProgress && xhr.upload) {
        xhr.upload.onprogress = function (event) {
          if (!event.lengthComputable) return;
          try { onProgress(event.loaded, event.total); } catch (e) { /* 忽略 */ }
        };
      }
      xhr.onerror = function () { reject(new Error('网络错误，上传失败')); };
      xhr.ontimeout = function () { reject(new Error('上传超时')); };
      xhr.onabort = function () { reject(new Error('上传已取消')); };
      xhr.onload = function () {
        var data = {};
        try { data = JSON.parse(xhr.responseText || '{}') || {}; }
        catch (e) { data = {}; }
        if (xhr.status < 200 || xhr.status >= 300) {
          var message = (data && data.message) || ('HTTP ' + xhr.status);
          if (xhr.status === 413) message = '文件太大，服务端拒收（上限 256MB）';
          var error = new Error(message);
          error.payload = data;
          reject(error);
          return;
        }
        resolve(data);
      };
      xhr.send(formData);
    });
  }

  /* ---------------- 提示 ---------------- */
  function toast(message, kind, timeout) {
    var wrap = el('toastWrap');
    if (!wrap) return;
    var node = document.createElement('div');
    node.className = 'toast ' + (kind || '');
    node.innerHTML = esc(message);
    wrap.appendChild(node);
    setTimeout(function () {
      node.classList.add('hide');
      setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 240);
    }, timeout || 3200);
  }

  function confirmDialog(options) {
    var opts = options || {};
    return new Promise(function (resolve) {
      var modal = el('confirmModal');
      el('confirmTitle').textContent = opts.title || '请确认';
      var bodyEl = el('confirmBody');
      bodyEl.innerHTML = opts.html || esc(opts.text || '确定要执行该操作吗？');
      var okBtn = el('confirmOk');
      var cancelBtn = el('confirmCancel');
      okBtn.textContent = opts.okText || '确认';
      okBtn.className = 'btn ' + (opts.danger === false ? 'primary' : 'danger');
      modal.style.display = 'flex';

      function showValidationError(message) {
        if (!bodyEl) return;
        var box = null;
        try {
          if (typeof bodyEl.querySelector === 'function') {
            box = bodyEl.querySelector('[data-confirm-error]');
          }
        } catch (e) { box = null; }
        if (!box) {
          try {
            if (typeof bodyEl.insertAdjacentHTML === 'function') {
              bodyEl.insertAdjacentHTML('beforeend',
                '<div data-confirm-error style="margin-top:8px;color:#dc2626"></div>');
              box = typeof bodyEl.querySelector === 'function'
                ? bodyEl.querySelector('[data-confirm-error]') : null;
            }
          } catch (e) { box = null; }
        }
        if (box) {
          box.textContent = message || '';
          box.style.display = message ? 'block' : 'none';
        }
      }

      function cleanup(result) {
        modal.style.display = 'none';
        okBtn.removeEventListener('click', onOk);
        cancelBtn.removeEventListener('click', onCancel);
        el('confirmClose').removeEventListener('click', onCancel);
        modal.removeEventListener('click', onBackdrop);
        document.removeEventListener('keydown', onKey);
        resolve(result);
      }
      function onOk() {
        // 可选校验：返回非空字符串时不关闭弹窗，并把原因显示在正文里
        if (typeof opts.validate === 'function') {
          var message = '';
          try {
            message = opts.validate() || '';
          } catch (e) {
            message = '请检查填写内容';
          }
          if (message) {
            showValidationError(message);
            return;
          }
        }
        cleanup(true);
      }
      function onCancel() { cleanup(false); }
      function onBackdrop(event) { if (event.target === modal) cleanup(false); }
      function onKey(event) { if (event.key === 'Escape') cleanup(false); }

      okBtn.addEventListener('click', onOk);
      cancelBtn.addEventListener('click', onCancel);
      el('confirmClose').addEventListener('click', onCancel);
      modal.addEventListener('click', onBackdrop);
      document.addEventListener('keydown', onKey);
    });
  }

  function fmtTime(value) {
    if (!value) return '';
    var text = String(value);
    return text.length >= 16 ? text.slice(11, 16) : text;
  }

  function humanSize(bytes) {
    var value = Number(bytes || 0);
    if (value < 1024) return value + ' B';
    if (value < 1048576) return (value / 1024).toFixed(1) + ' KB';
    if (value < 1073741824) return (value / 1048576).toFixed(1) + ' MB';
    return (value / 1073741824).toFixed(2) + ' GB';
  }

  function humanDuration(seconds) {
    var s = Math.max(0, Math.floor(Number(seconds) || 0));
    if (s < 60) return s + ' 秒';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟';
    if (s < 86400) return Math.floor(s / 3600) + ' 小时' + Math.floor((s % 3600) / 60) + ' 分';
    return Math.floor(s / 86400) + ' 天' + Math.floor((s % 86400) / 3600) + ' 小时';
  }

  function debounce(fn, wait) {
    var timer = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(self, args); }, wait || 200);
    };
  }

  global.Util = {
    BOOT: BOOT,
    TOKEN: TOKEN,
    apiUrl: apiUrl,
    qs: qs,
    ActiveBot: ActiveBot,
    setActiveBot: setActiveBot,
    restoreActiveBot: restoreActiveBot,
    el: el,
    esc: esc,
    getPath: getPath,
    setPath: setPath,
    getJSON: getJSON,
    postJSON: postJSON,
    upload: upload,
    toast: toast,
    confirm: confirmDialog,
    fmtTime: fmtTime,
    humanSize: humanSize,
    humanDuration: humanDuration,
    debounce: debounce,
    protectGlobal: protectGlobal
  };

  // 自己的全局绑定同样锁成只读（防止别的脚本把 Util 整个换掉）
  protectGlobal('Util', global.Util);
})(window);
