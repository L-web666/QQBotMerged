/* ==========================================================================
   设置页：按类别聚合两个程序的所有可配置项（由后端字段元信息驱动渲染）
   支持控件：text / number / bool / textarea / secret / list / dict / enum /
             bots（机器人账号）/ scheduler_tasks（定时任务）/ panel_commands（指令面板）
   ========================================================================== */
(function (global) {
  'use strict';
  var U = global.Util;

  var CLEAR_MARKER = '__CLEAR__';

  var Settings = {
    spec: null,
    dirty: false
  };

  /* ============================ 字段渲染 ============================ */
  function fieldHtml(path, meta, value) {
    var label = meta.label || path;
    var badge = '';
    if (Settings.spec && Settings.spec.restart_required &&
        Settings.spec.restart_required.indexOf(path) >= 0) {
      badge += '<span class="badge warn">需重启</span>';
    }
    if (Settings.spec && Settings.spec.env_overrides &&
        Settings.spec.env_overrides.indexOf(path) >= 0) {
      badge += '<span class="badge">被环境变量覆盖</span>';
    }
    var head = '<div class="field-head"><span class="field-label">' + U.esc(label) + '</span>' +
      badge + '<span class="field-path">' + U.esc(path) + '</span></div>';
    var tip = meta.hint ? '<div class="field-tip">' + U.esc(meta.hint) + '</div>' : '';
    var control = controlHtml(path, meta, value);
    return '<div class="field" data-field="' + U.esc(path) + '">' + head + control + tip + '</div>';
  }

  function controlHtml(path, meta, value) {
    var type = meta.type || 'str';
    if (type === 'bool') {
      return '<label class="chk"><input type="checkbox" data-bool' +
        (value ? ' checked' : '') + '> ' + U.esc(meta.label || '') + '</label>';
    }
    if (type === 'enum') {
      var options = meta.options || [];
      return '<select data-enum>' + options.map(function (pair) {
        var optionValue = Array.isArray(pair) ? pair[0] : pair;
        var optionLabel = Array.isArray(pair) ? pair[1] : pair;
        return '<option value="' + U.esc(optionValue) + '"' +
          (String(value) === String(optionValue) ? ' selected' : '') + '>' +
          U.esc(optionLabel) + '</option>';
      }).join('') + '</select>';
    }
    if (type === 'int' || type === 'float') {
      var step = type === 'float' ? '0.1' : '1';
      return '<input type="number" data-number step="' + step + '"' +
        (meta.min !== undefined ? ' min="' + meta.min + '"' : '') +
        (meta.max !== undefined ? ' max="' + meta.max + '"' : '') +
        ' value="' + U.esc(value === undefined || value === null ? '' : value) + '">';
    }
    if (type === 'textarea') {
      return '<textarea data-text rows="5">' + U.esc(value || '') + '</textarea>';
    }
    if (type === 'secret') {
      return '<div class="row"><input type="password" data-text autocomplete="new-password" ' +
        'placeholder="留空则不修改（当前：' + (value ? '已设置' : '未设置') + '）">' +
        '<label class="chk"><input type="checkbox" data-clear> 清空此值</label></div>';
    }
    if (type === 'list') {
      var items = Array.isArray(value) ? value : [];
      if (!items.length) items = [''];
      return '<div data-listbox>' + items.map(itemRowHtml).join('') +
        '<button class="row-add" type="button" data-addrow="item">➕ 添加一行</button></div>';
    }
    if (type === 'dict') {
      var dict = (value && typeof value === 'object') ? value : {};
      var keys = Object.keys(dict);
      if (!keys.length) {
        return '<div data-dictbox>' + dictRowHtml('', '') +
          '<button class="row-add" type="button" data-addrow="dict">➕ 添加一条</button></div>';
      }
      return '<div data-dictbox>' + keys.map(function (key) {
        return dictRowHtml(key, dict[key]);
      }).join('') + '<button class="row-add" type="button" data-addrow="dict">➕ 添加一条</button></div>';
    }
    if (type === 'bots') {
      return botsEditorHtml(value);
    }
    if (type === 'scheduler_tasks') {
      return tasksEditorHtml(value);
    }
    if (type === 'panel_commands') {
      return commandsEditorHtml(value);
    }
    return '<input type="text" data-text value="' +
      U.esc(value === undefined || value === null ? '' : value) + '">';
  }

  function itemRowHtml(value) {
    return '<div class="item-row"><input type="text" class="item" value="' + U.esc(value || '') +
      '" placeholder="每行一项"><button class="row-del" type="button" data-delrow>✕</button></div>';
  }

  function dictRowHtml(key, value) {
    return '<div class="kv-row"><input type="text" class="kv-key" value="' + U.esc(key || '') +
      '" placeholder="关键词"><input type="text" class="kv-val" value="' + U.esc(value || '') +
      '" placeholder="回复内容"><button class="row-del" type="button" data-delrow>✕</button></div>';
  }

  /* ---------------- 机器人账号 ---------------- */
  function botsEditorHtml(bots) {
    var list = Array.isArray(bots) ? bots : [];
    return '<div data-botsbox>' + list.map(botEditorHtml).join('') + '</div>' +
      '<button class="row-add" type="button" data-addbot>➕ 添加一个机器人</button>' +
      '<div class="field-tip">每个启用的机器人会建立一条独立的 WebSocket 连接，' +
      '可以同时管理多个 QQ 机器人账号。留空的 AppSecret 表示不修改已有值。</div>';
  }

  function botEditorHtml(bot) {
    var data = bot || {};
    return '<div class="bot-editor" data-bot>' +
      '<div class="bot-editor-head">' +
      '<label class="chk"><input type="checkbox" data-bot-enabled' +
      (data.enabled ? ' checked' : '') + '> 启用</label>' +
      /* 名称不再让用户填：保存时用凭据去平台自动取，之后每小时校正一次。 */
      '<input class="name" data-bot-name value="' + U.esc(data.name || '') + '"' +
      ' placeholder="名称自动获取" readonly' +
      ' title="名称由程序自动从 QQ 开放平台获取：填好 AppID 与 AppSecret 后保存即可">' +
      '<input data-bot-id value="' + U.esc(data.id || '') + '" placeholder="内部 id（如 bot1）" style="width:110px">' +
      '<button class="row-del" type="button" data-delbot>✕</button>' +
      '</div>' +
      '<div class="row">' +
      '<input data-bot-appid value="' + U.esc(data.app_id || '') + '" placeholder="AppID" style="min-width:150px">' +
      '<input type="password" data-bot-secret placeholder="AppSecret（留空=不修改）" style="min-width:190px">' +
      '<label class="chk" title="勾选后保存会真的清掉这个机器人的 AppSecret（用于停用某段凭据）">' +
      '<input type="checkbox" data-bot-secret-clear> 清空密钥</label>' +
      '<label class="chk"><input type="checkbox" data-bot-sandbox' +
      (data.sandbox ? ' checked' : '') + '> 沙箱</label>' +
      '</div>' +
      '<div class="row" style="margin-top:6px">' +
      '<label class="tiny">intents <input type="number" data-bot-intents value="' +
      U.esc(data.intents === undefined || data.intents === null ? 100663296 : data.intents) +
      '" style="width:160px"></label>' +
      '<label class="tiny">重连次数 <input type="number" data-bot-attempts value="' +
      U.esc(data.reconnect_attempts || 5) + '" style="width:80px"></label>' +
      '<label class="tiny">重连间隔(秒) <input type="number" data-bot-interval value="' +
      U.esc(data.reconnect_interval || 10) + '" style="width:80px"></label>' +
      '</div>' +
      '<div class="field-tip">intents 默认 100663296（群@ + 单聊）。' +
      '要接收群内所有消息需在 QQ 后台申请权限并让群管理员开启“接收所有消息”；' +
      '群成员变动事件可加 1&lt;&lt;24（16777216）。订阅未授权的位置会导致网关拒绝连接，' +
      '程序会自动降级重试。</div>' +
      '</div>';
  }

  /* ---------------- 定时任务 ---------------- */
  function tasksEditorHtml(tasks) {
    var list = Array.isArray(tasks) ? tasks : [];
    var rows = list.length ? list.map(taskRowHtml).join('') : taskRowHtml({});
    return '<div data-tasksbox>' + rows + '</div>' +
      '<button class="row-add" type="button" data-addtask>➕ 添加任务</button>' +
      '<div class="field-tip">时间为北京时间 HH:MM。目标 id 为群 openid 或用户 openid；' +
      '机器人 id 留空表示用第一个可用的机器人。</div>';
  }

  function taskRowHtml(task) {
    var data = task || {};
    return '<div class="task-row">' +
      '<input type="text" class="t-time" value="' + U.esc(data.time || '08:00') + '" placeholder="08:00" style="width:80px">' +
      '<select class="t-type"><option value="group"' + (data.target_type === 'group' ? ' selected' : '') +
      '>群聊</option><option value="c2c"' + (data.target_type === 'c2c' ? ' selected' : '') +
      '>私聊</option></select>' +
      '<input type="text" class="t-bot" value="' + U.esc(data.bot_id || '') + '" placeholder="机器人 id" style="width:90px">' +
      '<input type="text" class="t-id" value="' + U.esc(data.target_id || '') + '" placeholder="目标 openid">' +
      '<input type="text" class="t-content" value="' + U.esc(data.content || '') + '" placeholder="发送内容">' +
      '<button class="row-del" type="button" data-delrow>✕</button></div>';
  }

  /* ---------------- 指令面板 ---------------- */
  function commandsEditorHtml(commands) {
    var list = Array.isArray(commands) ? commands : [];
    var rows = list.length ? list.map(commandRowHtml).join('') : commandRowHtml({});
    return '<div data-cmdsbox>' + rows + '</div>' +
      '<button class="row-add" type="button" data-addcmd>➕ 添加指令</button>' +
      '<div class="field-tip">type=command 填名称与描述；type=link 填名称与链接。' +
      '名称最长 14 字符，描述最长 30 字符（超出会被平台截断）。</div>';
  }

  function commandRowHtml(command) {
    var data = command || {};
    var isLink = String(data.type || 'command') === 'link';
    return '<div class="cmd-row">' +
      '<select class="cmd-type"><option value="command"' + (isLink ? '' : ' selected') +
      '>指令</option><option value="link"' + (isLink ? ' selected' : '') + '>链接</option></select>' +
      '<input type="text" class="cmd-name" value="' + U.esc(data.name || '') + '" placeholder="名称" style="max-width:150px">' +
      '<input type="text" class="cmd-desc" value="' + U.esc(isLink ? (data.link || '') : (data.desc || '')) +
      '" placeholder="描述 / 链接">' +
      '<button class="row-del" type="button" data-delrow>✕</button></div>';
  }

  /* ============================ 整页渲染 ============================ */
  function render() {
    var spec = Settings.spec;
    if (!spec) return;
    var form = U.el('settingsForm');
    var keyword = (U.el('settingsSearch').value || '').trim().toLowerCase();
    var html = [];
    // 提示"设置作用于哪个机器人"：避免改了半天下错对象
    html.push('<div class="card" style="border-color:rgba(79,70,229,.35)">' +
      '<h3>🤖 当前机器人：<b>' + U.esc(spec.active_bot || '（未选择）') + '</b>' +
      ' <span class="badge">可在左侧导航栏顶部切换</span></h3>' +
      '<div class="field-tip">带 <b>「作用于：…」</b> 标记的分组只影响当前机器人；' +
      '带 <b>「全局」</b> 标记的分组对所有机器人共用。' +
      '<br>分组右上角的 <b>「把「…」应用到其它机器人」</b> 只复制<b>那一个分组</b>；' +
      '想一次复制<b>全部</b>设置，用页面右上角的 <b>「全部应用到其它机器人」</b>。' +
      '点这两个按钮时都会<b>先让你勾选要应用到哪些机器人</b>（可以只勾一个，也可以勾多个）。</div>' +
      '</div>');
    // 顶部提示"程序实际在用的地址"：改了端口没重启时最容易在这里看明白
    var runtimeWeb = spec.runtime_web;
    if (runtimeWeb && runtimeWeb.port) {
      var configuredPort = U.getPath(spec.config, 'web.port');
      var mismatch = configuredPort && Number(configuredPort) !== Number(runtimeWeb.port);
      html.push('<div class="card" style="border-color:' +
        (mismatch ? 'rgba(220,38,38,.45)' : 'var(--line)') + '">' +
        '<h3>🌐 当前网页地址</h3>' +
        '<div class="field-tip">程序正在监听：<code>' + U.esc(runtimeWeb.url) + '</code>' +
        (mismatch
          ? '<br><b class="err-text">注意：你配置的端口是 ' + U.esc(configuredPort) +
            '，但程序实际还在 ' + U.esc(runtimeWeb.port) +
            ' 上运行。端口/地址改动必须<b>重启程序</b>才生效 —— 请继续用上面的地址访问，' +
            '重启后再用新端口。</b>'
          : '') +
        '<br>' + U.esc(runtimeWeb.note || '') + '</div></div>');
    }
    // 机器人 id 重复：改设置只会写进第一个，必须让用户看到
    var dupIds = spec.duplicate_bot_ids || [];
    if (dupIds.length) {
      html.push('<div class="card" style="border-color:rgba(220,38,38,.45)">' +
        '<h3>⚠️ 有机器人用了重复的 id</h3>' +
        '<div class="field-tip">这些 id 出现了多次：<b>' +
        dupIds.map(function (id) { return '<code>' + U.esc(id) + '</code>'; }).join('、') +
        '</b>。<br>程序按 id 匹配机器人，重复时<b>只有第一个会生效</b>' +
        '（改设置看起来"没反应"，或者"改一个另一个也变了"）。' +
        '请到下面的「机器人账号」把 id 改成互不相同（例如 bot1 / bot2）。</div></div>');
    }
    // 环境变量没匹配上：以前是静默忽略，用户根本查不出为什么没生效
    var envUnknown = spec.env_unknown || [];
    if (envUnknown.length) {
      html.push('<div class="card" style="border-color:rgba(217,119,6,.4)">' +
        '<h3>⚠️ 有环境变量没匹配到配置项</h3>' +
        '<div class="field-tip">' +
        envUnknown.map(function (name) { return '<code>' + U.esc(name) + '</code>'; }).join('、') +
        ' 已被忽略。写法示例：<code>QQBOT_WEB_PORT</code>、<code>QQBOT_AI_API_KEY</code>、' +
        '<code>QQBOT_CLOUD_SYNC_ENABLED</code>，也可以用双下划线表示层级' +
        '（<code>QQBOT_AI__API_KEY</code>）。</div></div>');
    }
    var sections = spec.sections || [];
    for (var i = 0; i < sections.length; i++) {
      var section = sections[i];
      var perBot = !!section.per_bot;
      // 按机器人的分组读"该机器人的生效配置"，全局分组读全局配置
      var source = (perBot && spec.bot_config) ? spec.bot_config : spec.config;
      var fieldsHtml = [];
      for (var j = 0; j < (section.fields || []).length; j++) {
        var path = section.fields[j];
        var meta = spec.fields[path];
        if (!meta) continue;
        if (keyword && (path + ' ' + (meta.label || '') + ' ' + (meta.hint || '')).toLowerCase()
            .indexOf(keyword) < 0) continue;
        var value = U.getPath(source, path);
        if (value === undefined) value = U.getPath(spec.defaults, path);
        fieldsHtml.push(fieldHtml(path, meta, value));
      }
      if (!fieldsHtml.length) continue;
      var scopeBadge = perBot
        ? '<span class="badge ok" title="只作用于当前选中的机器人">作用于：' +
          U.esc(spec.active_bot || '当前机器人') + '</span>'
        : '<span class="badge" title="所有机器人共用">全局</span>';
      var actions = perBot
        ? '<button class="btn tiny" data-copyall="' + U.esc(section.key) +
          '" title="只把当前机器人**这一类**的设置（' + U.esc(section.title) +
          '）复制到所选的其它机器人；其它分组不受影响。点开后可勾选目标机器人">' +
          '📋 把「' + U.esc(section.title) + '」应用到其它机器人…</button>'
        : '';
      html.push('<div class="card cfg-section" data-section="' + U.esc(section.key) + '"' +
        ' data-title="' + U.esc(section.title) + '"' +
        ' data-icon="' + U.esc(section.icon || '•') + '"' +
        ' data-group="' + U.esc(section.group || '') + '"' +
        ' data-group-label="' + U.esc(section.group_label || '') + '"' +
        ' data-perbot="' + (perBot ? '1' : '0') + '">' +
        '<h3>' + U.esc(section.icon || '') + ' ' + U.esc(section.title) + ' ' + scopeBadge +
        '</h3>' +
        (section.scope_hint || section.tip
          ? '<div class="field-tip" style="margin-bottom:8px">' +
            U.esc(section.scope_hint || section.tip) + '</div>' : '') +
        (actions ? '<div style="margin-bottom:8px">' + actions + '</div>' : '') +
        fieldsHtml.join('') + '</div>');
    }
    form.innerHTML = html.join('') || '<div class="card"><div class="tiny">没有匹配的配置项</div></div>';
    U.el('settingsPath').innerHTML = '配置文件：<code>' + U.esc(spec.path) + '</code>' +
      ' · 密钥类字段以掩码显示，留空保存表示不修改';
    renderNav(keyword);
    bindFormEvents();
  }

  /* ============================ 左侧分类导航 ============================
     配置项太多，一整列卡片翻起来很难找。这里把每个分组列成左侧清单：
       · 点一下平滑滚到对应卡片，并短暂高亮；
       · 显示每个分组有多少项、是否按机器人隔离；
       · 搜索时只留下"还有匹配项"的分组；
       · 滚动右侧内容时自动高亮当前所在分组。
     导航内容完全由 render() 产出的卡片决定，所以搜索过滤后点哪都能对上。
  */
  var navMounted = false;      // 事件是否已绑定（只绑一次，避免累积）
  var navObserver = null;      // IntersectionObserver，用来跟随滚动高亮

  function sectionCards() {
    var form = U.el('settingsForm');
    if (!form) return [];
    var nodes = form.querySelectorAll('.cfg-section');
    var out = [];
    for (var i = 0; i < nodes.length; i++) out.push(nodes[i]);
    return out;
  }

  function renderNav(keyword) {
    var list = U.el('settingsNavList');
    if (!list) return;
    var cards = sectionCards();
    if (!cards.length) {
      list.innerHTML = '<div class="settings-nav-empty">' +
        (keyword ? '没有匹配的配置项' : '暂无可配置项') + '</div>';
      return;
    }
    /* **按大类分组显示**：19 个分组平铺太长，分 5 类之后一眼能找到。
       分类信息来自后端 `section.group` / `section.group_label`，
       分组顺序就是卡片在页面里的顺序（后端已按 SECTION_ORDER 排好）。 */
    var html = [];
    var currentGroup = null;
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var groupLabel = card.getAttribute('data-group-label') || '';
      // 进入新的一大类 → 插一条小标题
      if (groupLabel && groupLabel !== currentGroup) {
        currentGroup = groupLabel;
        html.push('<div class="settings-nav-group">' + U.esc(groupLabel) + '</div>');
      }
      var key = card.getAttribute('data-section') || '';
      var title = card.getAttribute('data-title') || key;
      var icon = card.getAttribute('data-icon') || '•';
      var count = card.querySelectorAll('.field').length;
      var perBot = card.getAttribute('data-perbot') === '1';
      html.push('<button class="settings-nav-item" type="button" data-goto="' +
        U.esc(key) + '" title="' + U.esc(title) + '">' +
        '<span class="nav-ico">' + U.esc(icon) + '</span>' +
        '<span class="nav-text">' + U.esc(title) + '</span>' +
        '<span class="nav-scope">' + (perBot ? '机器人' : '全局') + '</span>' +
        '<span class="nav-count">' + count + '</span>' +
        '</button>');
    }
    list.innerHTML = html.join('');
    bindNavEvents();
    highlightByScroll();
  }

  function bindNavEvents() {
    if (navMounted) return;           // **只绑一次**：render 会反复调用
    var list = U.el('settingsNavList');
    if (!list) return;
    navMounted = true;
    list.addEventListener('click', function (event) {
      var button = event.target.closest('[data-goto]');
      if (!button) return;
      var key = button.getAttribute('data-goto');
      var target = document.querySelector('.cfg-section[data-section="' +
        (window.CSS && CSS.escape ? CSS.escape(key) : key) + '"]');
      if (target) {
        target.scrollIntoView({ behavior: 'smooth', block: 'start' });
        target.classList.remove('flash');
        // 强制回流后再加，保证重复点击也能重新播放高亮动画
        void target.offsetWidth;
        target.classList.add('flash');
        setActive(key);
      }
    }, false);
  }

  function setActive(key) {
    var items = document.querySelectorAll('.settings-nav-item');
    for (var i = 0; i < items.length; i++) {
      items[i].classList.toggle('active', items[i].getAttribute('data-goto') === key);
    }
  }

  function highlightByScroll() {
    var cards = sectionCards();
    if (!cards.length) return;
    var best = null;
    var bestTop = -Infinity;
    for (var i = 0; i < cards.length; i++) {
      var top = cards[i].getBoundingClientRect().top;
      // 取"已经滚过视口顶部（或最接近）"的那一个
      if (top - 90 <= 0 && top > bestTop) {
        bestTop = top;
        best = cards[i];
      }
    }
    if (!best) best = cards[0];
    setActive(best.getAttribute('data-section'));
  }

  function onSettingsScroll() {
    if (U.debounce) {
      onSettingsScroll.handler = onSettingsScroll.handler ||
        U.debounce(highlightByScroll, 120);
      onSettingsScroll.handler();
    } else {
      highlightByScroll();
    }
  }

  function bindFormEvents() {
    var form = U.el('settingsForm');
    /* **只绑定一次**（审计修复）：
       render() 每次都会调用本函数，而 #settingsForm 这个元素本身不会被替换
       （只改它的 innerHTML），所以在它上面反复 addEventListener 会**累积监听器**：
       渲染 N 次后点一次"添加机器人"就会插入 N 个编辑框，真正的根因不是按钮坏了。
       用 data 标记判断"已绑定"，重绘只换内容、不再重复挂事件。 */
    if (form.getAttribute('data-events-bound') === '1') return;
    form.setAttribute('data-events-bound', '1');
    form.addEventListener('click', function (event) {
      var target = event.target;
      if (target.matches('[data-copyall]')) {
        // 分组右上角：**只复制这一个分组**（目标机器人由弹窗勾选）
        applyToBots(target.getAttribute('data-copyall'));
        return;
      }
      if (target.matches('[data-addrow]')) {
        var kind = target.getAttribute('data-addrow');
        var box = target.parentNode;
        var html = kind === 'dict' ? dictRowHtml('', '') : itemRowHtml('');
        /* 新行插在**按钮之前**：按钮本身也在容器里，用 beforeend 会插到按钮后面，
           看起来像"点在按钮上、内容跑到按钮下方"。
           insertBefore(按钮) 让新行紧跟已有行，按钮始终留在最后。 */
        target.insertAdjacentHTML('beforebegin', html);
        return;
      }
      if (target.matches('[data-delrow]')) {
        var row = target.closest('.item-row, .kv-row, .task-row, .cmd-row');
        if (row) row.parentNode.removeChild(row);
        return;
      }
      if (target.matches('[data-addbot]')) {
        /* 同样插在按钮之前：按钮在容器里，beforeend 会把它挤到新行上面 */
        target.insertAdjacentHTML('beforebegin',
          botEditorHtml({ id: 'bot' + (Date.now() % 1000), name: '', enabled: false,
                          intents: 100663296, reconnect_attempts: 5, reconnect_interval: 10 }));
        return;
      }
      if (target.matches('[data-delbot]')) {
        var editor = target.closest('[data-bot]');
        if (editor) editor.parentNode.removeChild(editor);
        return;
      }
      if (target.matches('[data-addtask]')) {
        target.insertAdjacentHTML('beforebegin', taskRowHtml({}));
        return;
      }
      if (target.matches('[data-addcmd]')) {
        target.insertAdjacentHTML('beforebegin', commandRowHtml({}));
      }
    });
    form.addEventListener('change', function () {
      Settings.dirty = true;
    });
  }

  /* ============================ 收集 ============================ */
  function collect() {
    var spec = Settings.spec;
    var out = {};
    var fields = U.el('settingsForm').querySelectorAll('.field');
    for (var i = 0; i < fields.length; i++) {
      var node = fields[i];
      var path = node.getAttribute('data-field');
      var meta = spec.fields[path] || {};
      var type = meta.type || 'str';
      try {
        if (type === 'bool') {
          U.setPath(out, path, node.querySelector('[data-bool]').checked);
        } else if (type === 'enum') {
          U.setPath(out, path, node.querySelector('[data-enum]').value);
        } else if (type === 'int' || type === 'float') {
          var raw = node.querySelector('[data-number]').value;
          if (raw !== '') U.setPath(out, path, type === 'int' ? parseInt(raw, 10) : parseFloat(raw));
        } else if (type === 'secret') {
          var clearBox = node.querySelector('[data-clear]');
          var input = node.querySelector('[data-text]');
          if (clearBox && clearBox.checked) U.setPath(out, path, CLEAR_MARKER);
          else if (input && input.value) U.setPath(out, path, input.value);
        } else if (type === 'list') {
          var items = [];
          var rows = node.querySelectorAll('.item');
          for (var j = 0; j < rows.length; j++) {
            if (rows[j].value.trim()) items.push(rows[j].value.trim());
          }
          U.setPath(out, path, items);
        } else if (type === 'dict') {
          var dict = {};
          var kvRows = node.querySelectorAll('.kv-row');
          for (var k = 0; k < kvRows.length; k++) {
            var key = kvRows[k].querySelector('.kv-key').value.trim();
            var value = kvRows[k].querySelector('.kv-val').value;
            if (key) dict[key] = value;
          }
          U.setPath(out, path, dict);
        } else if (type === 'bots') {
          out.bots = collectBots(node);
        } else if (type === 'scheduler_tasks') {
          U.setPath(out, path, collectTasks(node));
        } else if (type === 'panel_commands') {
          U.setPath(out, path, collectCommands(node));
        } else if (type === 'textarea') {
          U.setPath(out, path, node.querySelector('[data-text]').value);
        } else {
          U.setPath(out, path, node.querySelector('[data-text]').value);
        }
      } catch (error) {
        throw new Error('配置项「' + (meta.label || path) + '」填写有误：' + error.message);
      }
    }
    return out;
  }

  function collectBots(node) {
    var editors = node.querySelectorAll('[data-bot]');
    var bots = [];
    for (var i = 0; i < editors.length; i++) {
      var editor = editors[i];
      /* 名称不由用户填写：留空让后端按凭据获取；已有只读值带上供后端沿用。 */
      var nameNode = editor.querySelector('[data-bot-name]');
      var name = nameNode ? nameNode.value.trim() : '';
      var id = editor.querySelector('[data-bot-id]').value.trim() || ('bot' + (i + 1));
      var secretInput = editor.querySelector('[data-bot-secret]');
      var clearBox = editor.querySelector('[data-bot-secret-clear]');
      var secret = secretInput ? secretInput.value.trim() : '';
      if (clearBox && clearBox.checked && !secret) secret = CLEAR_MARKER;   // 显式清空
      bots.push({
        id: id,
        name: name || id,
        enabled: editor.querySelector('[data-bot-enabled]').checked,
        app_id: editor.querySelector('[data-bot-appid]').value.trim(),
        app_secret: secret,
        sandbox: editor.querySelector('[data-bot-sandbox]').checked,
        intents: parseInt(editor.querySelector('[data-bot-intents]').value, 10) || 100663296,
        reconnect_attempts: parseInt(editor.querySelector('[data-bot-attempts]').value, 10) || 5,
        reconnect_interval: parseInt(editor.querySelector('[data-bot-interval]').value, 10) || 10
      });
    }
    return bots;
  }

  function collectTasks(node) {
    var rows = node.querySelectorAll('.task-row');
    var tasks = [];
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      var time = row.querySelector('.t-time').value.trim();
      var targetId = row.querySelector('.t-id').value.trim();
      var content = row.querySelector('.t-content').value.trim();
      if (!time || !targetId || !content) continue;
      tasks.push({
        time: time,
        target_type: row.querySelector('.t-type').value,
        bot_id: row.querySelector('.t-bot').value.trim(),
        target_id: targetId,
        content: content
      });
    }
    return tasks;
  }

  function collectCommands(node) {
    var rows = node.querySelectorAll('.cmd-row');
    var commands = [];
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      var type = row.querySelector('.cmd-type').value;
      var name = row.querySelector('.cmd-name').value.trim();
      var extra = row.querySelector('.cmd-desc').value.trim();
      if (!name) continue;
      commands.push(type === 'link'
        ? { type: 'link', name: name, link: extra }
        : { type: 'command', name: name, desc: extra });
    }
    return commands;
  }

  /* ============================ 应用到其它机器人 ============================
     **两种范围，别混**：
       · applyToBots(sectionKey)  只复制这一个分组（分组右上角的按钮）
       · applyToBots()           复制这个机器人的**全部**设置（页面顶部按钮）
     **目标机器人由用户勾选**（可以只勾一个，也可以勾多个）。以前固定复制给
     "所有其它机器人"，多机器人时想只同步给其中一个做不到。

     `isAll` 还控制「先保存再复制」：分组复制只保留**这一组**的当前输入值，
     免得把表单里其它分组没保存的改动也捎带写进去。 */
  function applyToBots(sectionKey) {
    var botId = (Settings.spec && Settings.spec.active_bot) || U.ActiveBot.id || '';
    var isAll = !sectionKey;
    var sectionTitle = '';
    if (!isAll) {
      var secs = (Settings.spec && Settings.spec.sections) || [];
      for (var i = 0; i < secs.length; i++) {
        if (secs[i].key === sectionKey) { sectionTitle = secs[i].title || sectionKey; break; }
      }
      if (!sectionTitle) sectionTitle = sectionKey;
    }

    // 目标机器人：除当前来源机器人外的所有机器人（去重；停用的也列出，可能想先配好）
    var bots = (Settings.spec && Settings.spec.config && Settings.spec.config.bots) || [];
    var others = [];
    var seen = {};
    for (var bi = 0; bi < bots.length; bi++) {
      var bot = bots[bi] || {};
      var id = String(bot.id || '').trim();
      if (!id || id === String(botId) || seen[id]) continue;
      seen[id] = true;
      others.push({ id: id, name: String(bot.name || id), enabled: !!bot.enabled });
    }
    if (!others.length) {
      U.toast('没有别的机器人可以应用（当前只有这一个机器人）', 'warn', 5000);
      return;
    }

    var targetHtml = others.map(function (item) {
      return '<label class="chk" style="display:flex;align-items:center;gap:6px;margin:4px 0">' +
        '<input type="checkbox" data-target-bot value="' + U.esc(item.id) + '"> ' +
        U.esc(item.name) + ' <span class="tiny">' + U.esc(item.id) +
        (item.enabled ? '' : '（已停用）') + '</span></label>';
    }).join('');

    var html =
      (isAll
        ? '把 <b>' + U.esc(botId) + '</b> 的<b>全部</b>设置（AI 人设、回复、过滤、功能开关、发送、' +
          '定时任务、指令面板、权限与告警…）复制给下面<b>勾选的机器人</b>，' +
          '覆盖它们各自的这些设置。'
        : '只把 <b>' + U.esc(botId) + '</b> 在「<b>' + U.esc(sectionTitle) + '</b>」' +
          '这一类的设置复制给下面<b>勾选的机器人</b>；<b>它们其它分组的设置不受影响</b>。') +
      '<div class="tiny" style="margin:6px 0">未勾选的机器人不受影响；来源机器人 <b>' +
      U.esc(botId) + '</b> 不在列表里。</div>' +
      '<label class="chk" style="display:flex;align-items:center;gap:6px;margin:8px 0 4px;font-weight:600">' +
      '<input type="checkbox" data-target-all> 全选（共 ' + others.length + ' 个）</label>' +
      '<div style="max-height:220px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px 10px">' +
      targetHtml + '</div>' +
      '<div data-confirm-error style="margin-top:8px;color:#dc2626;display:none"></div>';

    var chosen = [];
    function readChosen() {
      chosen = [];
      var boxes = [];
      try {
        var bodyEl = U.el('confirmBody');
        if (bodyEl && typeof bodyEl.querySelectorAll === 'function') {
          boxes = bodyEl.querySelectorAll('[data-target-bot]');
        }
      } catch (e) { boxes = []; }
      for (var j = 0; j < boxes.length; j++) {
        if (boxes[j].checked) chosen.push(String(boxes[j].value || ''));
      }
      return chosen;
    }

    U.confirm({
      title: isAll ? '全部应用到其它机器人' : '把「' + sectionTitle + '」应用到其它机器人',
      html: html,
      okText: '确认复制',
      validate: function () {
        return readChosen().length ? '' : '请至少勾选一个目标机器人';
      }
    }).then(function (ok) {
      if (!ok) return;
      if (!readChosen().length) return;
      // 先把当前表单存一遍，确保复制的是最新值。
      // 分组复制时只交这一组的字段，不把其它分组未保存的改动一起写进去。
      var payload;
      try {
        payload = collect();
      } catch (error) {
        U.toast('有配置项填写有误：' + error.message, 'err', 7000);
        return;
      }
      if (!isAll) payload = pickSectionPayload(payload, sectionKey);

      var body = { config: payload, bot_id: botId };
      U.postJSON('/api/admin/config', body).then(function () {
        var req = { bot_id: botId, targets: chosen };
        if (!isAll) req.section = sectionKey;
        return U.postJSON('/api/admin/config/copy_to_all', req);
      }).then(function (data) {
        U.toast(data.message || '已应用到选中的机器人', 'ok', 6000);
        load();
      }).catch(function (error) {
        U.toast('复制失败：' + error.message, 'err', 7000);
      });
    });
  }

  /* 从完整配置里只挑出某个分组的字段（保留原有的层级结构）。
     `config` 是 `{section: {...}}` 形状，分组 key 就是顶层键。 */
  function pickSectionPayload(config, sectionKey) {
    var out = {};
    if (config && Object.prototype.hasOwnProperty.call(config, sectionKey)) {
      out[sectionKey] = config[sectionKey];
    }
    return out;
  }

  /* ============================ 加载 / 保存 ============================ */
  function load() {
    return U.getJSON('/api/admin/config').then(function (data) {
      Settings.spec = data;
      Settings.dirty = false;
      render();
      return data;
    }).catch(function (error) {
      U.el('settingsForm').innerHTML = '<div class="card"><div class="err-text">加载配置失败：' +
        U.esc(error.message) + '</div></div>';
      throw error;
    });
  }

  function save() {
    var message = U.el('settingsMsg');
    var payload;
    try {
      payload = collect();
    } catch (error) {
      message.className = 'cfg-msg err';
      message.textContent = '❌ ' + error.message;
      return Promise.resolve();
    }
    var button = U.el('settingsSave');
    button.disabled = true;
    message.className = 'cfg-msg';
    message.textContent = '保存中…';
    return U.postJSON('/api/admin/config', {
      config: payload,
      bot_id: (Settings.spec && Settings.spec.active_bot) || U.ActiveBot.id || ''
    }).then(function (data) {
      message.className = 'cfg-msg ok';
      message.textContent = '✅ ' + (data.message || '已保存');
      Settings.spec = data;
      render();
      var ui = data.config && data.config.ui;
      if (ui) {
        document.body.setAttribute('data-anim', ui.animation || 'full');
        document.body.setAttribute('data-theme', ui.theme || 'auto');
        document.body.setAttribute('data-compact', ui.compact_mode ? '1' : '0');
        // 主题是全局配置，和顶栏主题按钮共用同一个值：本地缓存与启动数据
        // 一起更新，免得下次打开页面又回到旧主题。
        try { localStorage.setItem('qbm-theme', ui.theme || 'auto'); } catch (e) { /* 忽略 */ }
        if (U.BOOT && U.BOOT.ui) U.BOOT.ui.theme = ui.theme || 'auto';
        if (ui.poll_interval_ms && global.App) global.App.restartPolling(ui.poll_interval_ms);
      }
      // 改了端口/地址：必须让用户知道"现在还得用旧地址访问"
      if (data.restart_notice) {
        U.toast(data.restart_notice, 'warn', 15000);
        message.className = 'cfg-msg err';
        message.textContent = data.restart_notice;
      } else {
        U.toast(data.message || '配置已保存', 'ok', 4000);
      }
    }).catch(function (error) {
      message.className = 'cfg-msg err';
      message.textContent = '❌ ' + error.message;
    }).then(function () {
      button.disabled = false;
    });
  }

  function init() {
    U.el('settingsSave').addEventListener('click', save);
    U.el('settingsReload').addEventListener('click', function () { load(); });
    // 顶部按钮：**全部**设置复制给所选的其它机器人（分组按钮只复制那一类）
    var applyAll = U.el('settingsApplyAll');
    if (applyAll) {
      applyAll.addEventListener('click', function () { applyToBots(); });
    }
    // 应用目标弹窗里的「全选」：confirmBody 是常驻节点（只换 innerHTML），
    // 在这里挂一次 change 监听（事件委托）即可，弹窗重开也仍然生效。
    var confirmBody = U.el('confirmBody');
    if (confirmBody && confirmBody.getAttribute('data-target-events-bound') !== '1') {
      confirmBody.setAttribute('data-target-events-bound', '1');
      confirmBody.addEventListener('change', function (event) {
        var t = event.target;
        if (!t || !t.matches) return;
        if (t.matches('[data-target-all]')) {
          var boxes = confirmBody.querySelectorAll('[data-target-bot]');
          for (var i = 0; i < boxes.length; i++) boxes[i].checked = t.checked;
        } else if (t.matches('[data-target-bot]')) {
          var all = confirmBody.querySelector('[data-target-all]');
          if (all) {
            var list = confirmBody.querySelectorAll('[data-target-bot]');
            var checked = 0;
            for (var j = 0; j < list.length; j++) {
              if (list[j].checked) checked++;
            }
            all.checked = checked === list.length;
          }
        }
      });
    }
    U.el('settingsSearch').addEventListener('input', U.debounce(function () { render(); }, 200));
    // 滚动右侧内容时，左侧导航跟随高亮当前所在分组。
    // 滚动容器是 `.page` 自己（CSS 里 .page{overflow-y:auto}），不是 app-main。
    var page = U.el('page-settings');
    if (page) page.addEventListener('scroll', onSettingsScroll, { passive: true });
    window.addEventListener('resize', U.debounce(highlightByScroll, 150));
    window.addEventListener('beforeunload', function (event) {
      if (Settings.dirty) {
        event.preventDefault();
        event.returnValue = '';
      }
    });
  }

  Settings.init = init;
  Settings.load = load;
  Settings.save = save;
  Settings.render = render;
    // 防止整个对象被别人替换掉（对象内部字段照旧可改，见 util.js 的 protectGlobal）
  if (typeof global.__qbmProtect === 'function') global.__qbmProtect('Settings', Settings);
  else global.Settings = Settings;
})(window);
