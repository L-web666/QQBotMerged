/* ==========================================================================
   顶栏主题按钮与设置页保存的主题一致性

   现象：用顶栏「🌗 主题」把深色切成浅色，之后在设置页点「保存配置」，
   主题又变回深色，还提示「没有变化」。

   根因一：顶栏主题按钮只改了页面属性 + localStorage，**没有写回配置**；
   而设置页的「主题」下拉框里还是旧值，保存时整份配置提交，就把主题覆盖回去了。
   根因二：设置页打开过一次后不会重新加载，配置被别处改过也看不到旧值。

   本测试验证：cycleTheme 会
     · 改 data-theme / localStorage
     · 同步设置页缓存的配置和下拉框（避免保存时把主题改回去）
     · POST /api/admin/config 持久化 {config:{ui:{theme}}}，并且多次点击串行保存

   运行：`node tests/dom_test_theme.js`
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

/* ---------------- 最小 DOM / 环境桩 ---------------- */
const bodyAttrs = {};
const body = {
  attrs: bodyAttrs,
  setAttribute(k, v) { bodyAttrs[k] = String(v); },
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(bodyAttrs, k) ? bodyAttrs[k] : null; },
};
const selectStub = { value: '' };
const documentStub = {
  body,
  readyState: 'complete',
  querySelector(sel) {
    if (String(sel).indexOf('ui.theme') >= 0) return selectStub;
    return null;
  },
  querySelectorAll() { return []; },
  getElementById() { return null; },
  createElement() { return { style: {}, setAttribute() {}, appendChild() {} }; },
  addEventListener() {}, removeEventListener() {}, dispatchEvent() {},
};

const storage = {};
const localStorage = {
  getItem(k) { return Object.prototype.hasOwnProperty.call(storage, k) ? storage[k] : null; },
  setItem(k, v) { storage[k] = String(v); },
  removeItem(k) { delete storage[k]; },
};

const posts = [];
const toasts = [];
const Util = {
  BOOT: { ui: { theme: 'auto' } },
  toast(msg, kind) { toasts.push([msg, kind]); },
  postJSON(path, payload) {
    posts.push({ path, payload });
    return Promise.resolve({ success: true });
  },
};

const Settings = { spec: { config: { ui: { theme: 'auto' } } } };

const sandbox = {
  document: documentStub,
  localStorage,
  Util,
  Settings,
  console,
  Promise, JSON, Math, Date, Object, Array, String, Number, Boolean, Error, RegExp,
  setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {},
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

vm.runInContext(
  fs.readFileSync(path.join(ROOT, 'web', 'static', 'js', 'effects.js'), 'utf8'),
  sandbox, { filename: 'effects.js' });

const Effects = sandbox.Effects;

async function flush() {
  // 等待 Promise 链执行完
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
}

async function main() {
  console.log('='.repeat(66));
  console.log('  主题切换与设置页保存的一致性');
  console.log('='.repeat(66));

  console.log('\n[1] cycleTheme 会改页面主题并持久化到配置');
  body.setAttribute('data-theme', 'auto');
  Effects.cycleTheme();
  await flush();

  check('data-theme 切到 light', body.getAttribute('data-theme') === 'light',
        body.getAttribute('data-theme'));
  check('localStorage 也记下了', localStorage.getItem('qbm-theme') === 'light',
        localStorage.getItem('qbm-theme'));
  check('同步了设置页缓存的配置',
        Settings.spec.config.ui.theme === 'light', Settings.spec.config.ui.theme);
  check('同步了设置页「主题」下拉框', selectStub.value === 'light', selectStub.value);
  check('往 /api/admin/config 发了保存', posts.length === 1, String(posts.length));
  check('发的就是 ui.theme=light',
        posts.length === 1 &&
        posts[0].path === '/api/admin/config' &&
        posts[0].payload && posts[0].payload.config &&
        posts[0].payload.config.ui &&
        posts[0].payload.config.ui.theme === 'light',
        JSON.stringify(posts));

  console.log('\n[2] 再点一次：light -> dark（同样同步）');
  Effects.cycleTheme();
  await flush();
  check('data-theme 变成 dark', body.getAttribute('data-theme') === 'dark',
        body.getAttribute('data-theme'));
  check('下拉框也跟着变 dark', selectStub.value === 'dark', selectStub.value);
  check('第二次也发了保存', posts.length === 2, String(posts.length));
  check('第二次发的是 dark',
        posts.length === 2 && posts[1].payload.config.ui.theme === 'dark',
        JSON.stringify(posts[1] || {}));

  console.log('\n[3] applyUiPrefs 用服务端配置并同步 localStorage');
  Util.BOOT.ui.theme = 'light';
  body.setAttribute('data-theme', 'dark');
  Effects.applyUiPrefs();
  check('data-theme 以服务端配置为准', body.getAttribute('data-theme') === 'light',
        body.getAttribute('data-theme'));
  check('localStorage 同步成服务端值',
        localStorage.getItem('qbm-theme') === 'light', localStorage.getItem('qbm-theme'));

  console.log('\n[4] 设置页保存后也同步本地缓存与启动数据');
  const settingsSrc = fs.readFileSync(
    path.join(ROOT, 'web', 'static', 'js', 'settings.js'), 'utf8');
  check("settings.js 保存后写 localStorage('qbm-theme')",
        settingsSrc.indexOf("localStorage.setItem('qbm-theme'") >= 0);
  check('settings.js 保存后同步 U.BOOT.ui.theme',
        settingsSrc.indexOf('U.BOOT.ui.theme') >= 0);

  console.log('\n[5] 进入设置页时按最新配置刷新（别的页面改过配置不会覆盖回去）');
  const appSrc = fs.readFileSync(
    path.join(ROOT, 'web', 'static', 'js', 'app.js'), 'utf8');
  const settingsBlock = /page === 'settings'\)\s*\{([\s\S]*?)\}\s*else if \(page === 'plugins'\)/.exec(appSrc);
  check('进入设置页时会 load()', !!settingsBlock && settingsBlock[1].indexOf('Settings.load()') >= 0,
        settingsBlock ? settingsBlock[1].trim() : '找不到分支');
  check('没有未保存改动时才刷新（不冲掉正在填的表单）',
        !!settingsBlock && settingsBlock[1].indexOf('Settings.dirty') >= 0,
        settingsBlock ? settingsBlock[1].trim() : '找不到分支');

  console.log('\n' + '='.repeat(66));
  console.log('  通过 ' + (PASSED.length) + ' 项，失败 ' + FAILED.length + ' 项');
  for (const [name, detail] of FAILED) {
    console.log('   [FAIL] ' + name + '  ' + detail);
  }
  console.log('='.repeat(66));
  process.exit(FAILED.length ? 1 : 0);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
