/* ==========================================================================
   设置页「应用到其它机器人」目标选择器

   需求：点「把某一类应用到其它机器人」或「全部应用到其它机器人」时，先弹出
   目标机器人列表，让用户勾选具体机器人（可以只勾一个，也可以勾多个），
   只复制到勾选的机器人。

   本测试分两部分：
     A. util.js 的 confirmDialog 支持 validate：校验不通过时弹窗不关闭，
        错误显示在 [data-confirm-error] 里；通过后才关闭并 resolve(true)。
     B. settings.js：两个按钮都会走 applyToBots；弹窗列出除来源机器人外的
        其它机器人（含停用标记）、有全选与错误位置；未勾选时 validate 拦住；
        确认后 copy_to_all 请求只带勾选的 targets（全部复制时不带 section，
        分类复制时带 section）。

   运行：`node tests/dom_test_copy_targets.js`
   ========================================================================== */

'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..');
const PASSED = [];
const FAILED = [];

function check(name, ok, detail) {
  if (ok) {
    PASSED.push(name);
    console.log('  [OK] ' + name);
  } else {
    FAILED.push([name, detail || '']);
    console.log('  [FAIL] ' + name + '  ' + (detail || ''));
  }
}

const utilSrc = fs.readFileSync(path.join(ROOT, 'web', 'static', 'js', 'util.js'), 'utf8');
const settingsSrc = fs.readFileSync(path.join(ROOT, 'web', 'static', 'js', 'settings.js'), 'utf8');
const indexHtml = fs.readFileSync(path.join(ROOT, 'web', 'templates', 'index.html'), 'utf8');

function makeElement(id) {
  const listeners = {};
  const node = {
    id,
    style: {},
    dataset: {},
    value: '',
    checked: false,
    textContent: '',
    _innerHTML: '',
    _listeners: listeners,
    setAttribute(k, v) { this.dataset[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.dataset, k) ? this.dataset[k] : null; },
    removeAttribute(k) { delete this.dataset[k]; },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener(type, fn) {
      const list = listeners[type] || [];
      const index = list.indexOf(fn);
      if (index >= 0) list.splice(index, 1);
    },
    _fire(type, event) {
      const list = (listeners[type] || []).slice();
      for (const fn of list) fn(event || {});
      return list.length;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    insertAdjacentHTML() {},
    matches() { return false; },
  };
  Object.defineProperty(node, 'innerHTML', {
    get() { return this._innerHTML; },
    set(v) { this._innerHTML = String(v); },
  });
  return node;
}

/* ---------------- A. confirmDialog 的 validate ---------------- */
async function partA() {
  console.log('\n[A] confirmDialog 支持 validate（校验失败不关窗）');
  const elements = {};
  const errorBox = makeElement('error-box');
  const confirmBody = makeElement('confirmBody');
  confirmBody.querySelector = function (sel) {
    return sel === '[data-confirm-error]' ? errorBox : null;
  };
  elements.confirmBody = confirmBody;

  const documentStub = {
    getElementById(id) { return elements[id] || (elements[id] = makeElement(id)); },
    addEventListener() {}, removeEventListener() {},
  };
  const sandbox = {
    console, setTimeout, clearTimeout,
    URLSearchParams, Promise, JSON, Math, Date, Object, Array, String, Number, Boolean,
    Error, RegExp, parseInt, parseFloat, isNaN,
    encodeURIComponent, decodeURIComponent,
    localStorage: { _d: {}, getItem(k) { return this._d[k] ?? null; },
                    setItem(k, v) { this._d[k] = String(v); }, removeItem(k) { delete this._d[k]; } },
    location: { search: '', hash: '', pathname: '/' },
    document: documentStub,
    __URL_TOKEN__: '',
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(utilSrc, sandbox, { filename: 'util.js' });

  let valid = false;
  let resolved = null;
  const promise = sandbox.Util.confirm({
    title: '全部应用到其它机器人', html: '<div>targets</div>', okText: '确认复制',
    validate() { return valid ? '' : '请至少勾选一个目标机器人'; },
  });
  promise.then((value) => { resolved = value; });

  const modal = elements.confirmModal;
  const okBtn = elements.confirmOk;
  const cancelBtn = elements.confirmCancel;
  check('弹窗打开（display=flex）', modal.style.display === 'flex', modal.style.display);
  check('确认按钮文案来自 okText', okBtn.textContent === '确认复制', okBtn.textContent);
  check('标题正确', elements.confirmTitle.textContent === '全部应用到其它机器人',
        elements.confirmTitle.textContent);

  okBtn._fire('click');
  await new Promise((r) => setTimeout(r, 0));
  check('validate 失败：弹窗不关闭', modal.style.display === 'flex', modal.style.display);
  check('validate 失败：显示错误原因',
        errorBox.textContent === '请至少勾选一个目标机器人', errorBox.textContent);
  check('validate 失败：错误框显示', errorBox.style.display === 'block', errorBox.style.display);
  check('validate 失败：Promise 还没 resolve', resolved === null, String(resolved));

  valid = true;
  okBtn._fire('click');
  await new Promise((r) => setTimeout(r, 0));
  check('validate 通过：弹窗关闭', modal.style.display === 'none', modal.style.display);
  check('validate 通过：resolve(true)', resolved === true, String(resolved));

  /* 取消：resolve(false) */
  resolved = null;
  sandbox.Util.confirm({ title: 'x', html: 'y' }).then((value) => { resolved = value; });
  cancelBtn._fire('click');
  await new Promise((r) => setTimeout(r, 0));
  check('点取消：resolve(false)', resolved === false, String(resolved));
}

/* ---------------- B. settings.js 的目标选择器 ---------------- */
async function partB() {
  console.log('\n[B] settings.js：弹窗列出目标机器人，只复制勾选的');
  const elements = {};
  function el(id) { return elements[id] || (elements[id] = makeElement(id)); }

  // confirmBody 需要能被 settings.js 用 querySelectorAll('[data-target-bot]') 读取
  const confirmBody = el('confirmBody');
  confirmBody.querySelector = function (sel) {
    if (sel === '[data-target-all]') return this._allBox || null;
    return makeElement('q');
  };
  confirmBody.querySelectorAll = function (sel) {
    if (sel === '[data-target-bot]') return this._targetBoxes || [];
    return [];
  };
  confirmBody.insertAdjacentHTML = function () {};

  const documentStub = {
    readyState: 'complete', hidden: false, body: makeElement('body'),
    getElementById: el,
    createElement(tag) { return makeElement(tag); },
    querySelector() { return null; }, querySelectorAll() { return []; },
    addEventListener() {}, removeEventListener() {},
  };
  const windowStub = {
    document: documentStub, location: { search: '', hash: '', pathname: '/' },
    addEventListener() {}, removeEventListener() {},
    setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {},
    localStorage: { _d: {}, getItem(k) { return this._d[k] ?? null; },
                    setItem(k, v) { this._d[k] = String(v); }, removeItem(k) { delete this._d[k]; } },
    __BOOT__: { ui: {}, limits: {}, auth_required: false },
    __URL_TOKEN__: '',
  };
  const sandbox = {
    window: windowStub, document: documentStub, console,
    setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {},
    Promise, JSON, Math, Date, Object, Array, String, Number, Boolean, Error, RegExp,
    parseInt, parseFloat, isNaN, encodeURIComponent, decodeURIComponent,
    localStorage: windowStub.localStorage, location: windowStub.location,
    __BOOT__: windowStub.__BOOT__, __URL_TOKEN__: '',
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(utilSrc, sandbox, { filename: 'util.js' });
  vm.runInContext(settingsSrc, sandbox, { filename: 'settings.js' });

  const U = sandbox.window.Util;
  const Settings = sandbox.window.Settings;
  check('Util 与 Settings 已加载', !!U && !!Settings, '');

  // 替换掉真实的网络/弹窗/toast，便于观察调用参数
  const confirms = [];
  const posts = [];
  const toasts = [];
  let confirmResult = true;
  U.confirm = function (opts) { confirms.push(opts); return Promise.resolve(confirmResult); };
  U.postJSON = function (url, body) {
    posts.push({ url, body });
    return Promise.resolve({ message: '已复制到选中的 1 个机器人' });
  };
  U.getJSON = function () { return new Promise(function () {}); }; // load() 不渲染
  U.toast = function (message, kind) { toasts.push({ message, kind }); };

  Settings.spec = {
    active_bot: 'bot1',
    sections: [{ key: 'ai', title: 'AI 服务' }],
    fields: {},
    config: {
      bots: [
        { id: 'bot1', name: '甲', enabled: true },
        { id: 'bot2', name: '乙', enabled: true },
        { id: 'bot3', name: '丙', enabled: false },
        { id: 'bot2', name: '重复的乙', enabled: true },
      ],
    },
  };

  Settings.init();
  const applyAll = el('settingsApplyAll');
  const tick = () => new Promise((r) => setTimeout(r, 0));

  // --- 顶部「全部应用」按钮
  applyAll._fire('click');
  check('点顶部按钮会先弹窗（不直接复制）', confirms.length === 1, String(confirms.length));
  const optsAll = confirms[0] || {};
  check('弹窗标题是「全部应用到其它机器人」',
        optsAll.title === '全部应用到其它机器人', optsAll.title);
  check('弹窗正文列出目标机器人复选框（data-target-bot）',
        typeof optsAll.html === 'string' && optsAll.html.indexOf('data-target-bot') >= 0, '');
  check('列出 bot2 和 bot3', optsAll.html.indexOf('value="bot2"') >= 0
        && optsAll.html.indexOf('value="bot3"') >= 0, '');
  check('**不列出来源机器人 bot1**', optsAll.html.indexOf('value="bot1"') < 0, '');
  check('重复的机器人 id 只列一次',
        (optsAll.html.match(/value="bot2"/g) || []).length === 1, '');
  check('停用的机器人有标记', optsAll.html.indexOf('已停用') >= 0, '');
  check('有全选复选框（data-target-all）', optsAll.html.indexOf('data-target-all') >= 0, '');
  check('有错误提示容器（data-confirm-error）',
        optsAll.html.indexOf('data-confirm-error') >= 0, '');
  check('确认按钮是「确认复制」', optsAll.okText === '确认复制', optsAll.okText);

  // 未勾选 → validate 返回非空
  confirmBody._targetBoxes = [{ checked: false, value: 'bot2' }, { checked: false, value: 'bot3' }];
  check('一个都没勾时 validate 拦住并给出原因',
        typeof optsAll.validate === 'function' && optsAll.validate() === '请至少勾选一个目标机器人',
        optsAll.validate ? optsAll.validate() : 'no validate');

  // 只勾 bot2 → validate 通过，确认后只提交 bot2
  confirmBody._targetBoxes = [{ checked: true, value: 'bot2' }, { checked: false, value: 'bot3' }];
  check('只勾一个时 validate 通过', optsAll.validate() === '', optsAll.validate());
  await tick(); await tick();
  const copyCall = posts.filter((p) => p.url === '/api/admin/config/copy_to_all')[0];
  check('确认后调用了 copy_to_all', !!copyCall, JSON.stringify(posts.map((p) => p.url)));
  check('copy_to_all 的 targets 只有勾选的 bot2',
        !!copyCall && JSON.stringify(copyCall.body.targets) === JSON.stringify(['bot2']),
        copyCall ? JSON.stringify(copyCall.body) : '');
  check('全部复制时不带 section', !!copyCall && !('section' in copyCall.body),
        copyCall ? JSON.stringify(copyCall.body) : '');
  check('复制前先保存了当前机器人配置',
        posts.length >= 2 && posts[0].url === '/api/admin/config'
        && posts[0].body.bot_id === 'bot1', JSON.stringify(posts[0] || {}).slice(0, 120));
  check('成功提示来自后端返回的 message',
        toasts.some((t) => t.message === '已复制到选中的 1 个机器人'),
        JSON.stringify(toasts));

  // --- 勾选两个 → targets 两个都带上
  confirms.length = 0; posts.length = 0;
  applyAll._fire('click');
  confirmBody._targetBoxes = [{ checked: true, value: 'bot2' }, { checked: true, value: 'bot3' }];
  await tick(); await tick();
  const copyTwo = posts.filter((p) => p.url === '/api/admin/config/copy_to_all')[0];
  check('勾两个：targets 两个都带上',
        !!copyTwo && JSON.stringify(copyTwo.body.targets) === JSON.stringify(['bot2', 'bot3']),
        copyTwo ? JSON.stringify(copyTwo.body) : '');

  // --- 用户点取消 → 不发请求
  confirms.length = 0; posts.length = 0;
  confirmResult = false;
  applyAll._fire('click');
  await tick(); await tick();
  check('点取消后不调用任何接口', posts.length === 0, JSON.stringify(posts));
  confirmResult = true;

  // --- 来源机器人没有别的机器人 → 提示，不弹窗
  const savedBots = Settings.spec.config.bots;
  Settings.spec.config.bots = [{ id: 'bot1', name: '甲', enabled: true }];
  confirms.length = 0; toasts.length = 0;
  applyAll._fire('click');
  check('没有其它机器人时不弹窗', confirms.length === 0, String(confirms.length));
  check('没有其它机器人时给提示',
        toasts.some((t) => t.message.indexOf('没有别的机器人') >= 0), JSON.stringify(toasts));
  Settings.spec.config.bots = savedBots;

  // --- 源码级：分组按钮走同一个选择器，并带 section
  check('分组按钮（data-copyall）调用 applyToBots(sectionKey)',
        settingsSrc.indexOf('applyToBots(target.getAttribute(\'data-copyall\'))') >= 0, '');
  check('分类复制请求会带上 section',
        /var req = \{ bot_id: botId, targets: chosen \};\s*if \(!isAll\) req\.section = sectionKey;/.test(settingsSrc), '');
  check('不再有旧的 applyToAllBots 函数名', settingsSrc.indexOf('applyToAllBots') < 0, '');
  check('分组按钮文案改成「应用到其它机器人…」并提示可勾选',
        settingsSrc.indexOf('应用到其它机器人…') >= 0
        && settingsSrc.indexOf('点开后可勾选目标机器人') >= 0, '');
  check('顶部提示说明可以只勾一个/多个',
        settingsSrc.indexOf('可以只勾一个，也可以勾多个') >= 0, '');
  check('index.html 顶部按钮是「全部应用到其它机器人…」',
        indexHtml.indexOf('全部应用到其它机器人…') >= 0
        && indexHtml.indexOf('全部应用到所有机器人') < 0, '');
}

async function main() {
  console.log('='.repeat(66));
  console.log('  设置页：应用到其它机器人（目标选择器）');
  console.log('='.repeat(66));
  await partA();
  await partB();
  console.log('\n' + '='.repeat(66));
  console.log('  通过 ' + PASSED.length + ' 项，失败 ' + FAILED.length + ' 项');
  for (const [name, detail] of FAILED) {
    console.log('   [FAIL] ' + name + '  ' + detail);
  }
  console.log('='.repeat(66));
  return FAILED.length ? 1 : 0;
}

main().then((code) => process.exit(code));
