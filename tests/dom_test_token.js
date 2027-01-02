/* ==========================================================================
   访问令牌：地址里带了 ?token= 之后，刷新/切换页面不应该又变回「需要访问令牌」

   两个问题：
     1. app.js 的 go() 用 `history.replaceState(null, '', '#' + page)` 改 hash，
        **把查询串整段丢了** —— 加载完页面地址栏里的 ?token=... 就没了，
        一刷新 / 复制地址又被拦。
     2. 启动提示说「浏览器会记住这次的令牌」，但前端根本没存，刷新就丢。

   本测试验证 util.js 的 readToken：地址里的 token 优先并记到 localStorage；
   地址里没有时回退到记住的令牌；新 token 会覆盖旧记录。
   并检查 app.js 的 replaceState 保留了 location.search。

   运行：`node tests/dom_test_token.js`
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

const utilSrc = fs.readFileSync(
  path.join(ROOT, 'web', 'static', 'js', 'util.js'), 'utf8');

function makeStorage(initial) {
  const data = Object.assign({}, initial || {});
  return {
    _d: data,
    getItem(k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
    setItem(k, v) { data[k] = String(v); },
    removeItem(k) { delete data[k]; },
  };
}

function loadUtil(search, storage, urlToken) {
  const lastSearch = search;
  const sandbox = {
    console,
    setTimeout, clearTimeout,
    URLSearchParams, Promise, JSON, Math, Date, Object, Array, String, Number, Boolean,
    Error, RegExp, parseInt, parseFloat, isNaN,
    encodeURIComponent, decodeURIComponent,
    localStorage: storage,
    location: { search: lastSearch, hash: '', pathname: '/' },
    document: {
      getElementById() { return null; },
      createElement() { return { style: {}, setAttribute() {}, appendChild() {} }; },
    },
    __URL_TOKEN__: urlToken || '',
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(utilSrc, sandbox, { filename: 'util.js' });
  return sandbox;
}

console.log('='.repeat(66));
console.log('  访问令牌：记住与地址保留');
console.log('='.repeat(66));

console.log('\n[1] 地址里带 ?token= → 采用它并记住');
let storage = makeStorage();
let sb = loadUtil('?token=ABC123', storage);
check('Util.TOKEN 取自地址', sb.Util.TOKEN === 'ABC123', sb.Util.TOKEN);
check('写进了 localStorage', storage.getItem('qbm-token') === 'ABC123',
      String(storage.getItem('qbm-token')));
check('apiUrl 会自动带 token',
      sb.Util.apiUrl('/api/bots').indexOf('token=ABC123') >= 0,
      sb.Util.apiUrl('/api/bots'));
check('apiUrl 给已有查询串用 & 连接',
      sb.Util.apiUrl('/api/bots?x=1').indexOf('&token=ABC123') >= 0,
      sb.Util.apiUrl('/api/bots?x=1'));

console.log('\n[2] 地址里没有 token（比如刷新后）→ 用记住的');
sb = loadUtil('', storage);
check('回退到 localStorage 里的令牌', sb.Util.TOKEN === 'ABC123', sb.Util.TOKEN);

console.log('\n[3] 地址里带了新 token → 覆盖旧的并记住');
sb = loadUtil('?token=NEW999', storage);
check('以地址里的为准', sb.Util.TOKEN === 'NEW999', sb.Util.TOKEN);
check('本地记录也更新', storage.getItem('qbm-token') === 'NEW999',
      String(storage.getItem('qbm-token')));

console.log('\n[4] 地址没带、本地也没记住 → 令牌为空（会引导去加 ?token=）');
sb = loadUtil('', makeStorage());
check('令牌为空', sb.Util.TOKEN === '', JSON.stringify(sb.Util.TOKEN));

console.log('\n[5] 地址 token 优先于旧的 __URL_TOKEN__ 兼容值');
sb = loadUtil('?token=FROMURL', makeStorage(), 'OLDCOMPAT');
check('地址里的优先', sb.Util.TOKEN === 'FROMURL', sb.Util.TOKEN);
sb = loadUtil('', makeStorage(), 'OLDCOMPAT');
check('没有地址/本地时回退兼容值', sb.Util.TOKEN === 'OLDCOMPAT', sb.Util.TOKEN);

console.log('\n[6] app.js 切换页面时保留 ?token=（不再整段丢掉查询串）');
const appSrc = fs.readFileSync(
  path.join(ROOT, 'web', 'static', 'js', 'app.js'), 'utf8');
const rep = /replaceState\([^)]*\)/.exec(appSrc);
check('replaceState 保留了 location.search',
      !!rep && rep[0].indexOf('location.search') >= 0,
      rep ? rep[0] : '找不到 replaceState');
check('没有再用裸 #page 覆盖（丢查询串）',
      appSrc.indexOf("replaceState(null, '', '#' + page)") < 0);

console.log('\n' + '='.repeat(66));
console.log('  通过 ' + PASSED.length + ' 项，失败 ' + FAILED.length + ' 项');
for (const [name, detail] of FAILED) {
  console.log('   [FAIL] ' + name + '  ' + detail);
}
console.log('='.repeat(66));
process.exit(FAILED.length ? 1 : 0);
