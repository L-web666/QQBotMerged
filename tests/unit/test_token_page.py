# -*- coding: utf-8 -*-
"""单元测试：令牌相关的两条界面行为

  A. **不带令牌不加载页面**：以前是先渲染整个后台、再由页面脚本发现 401 弹提示，
     等于"先把页面给你看，再告诉你没权限"。现在服务端直接判断，令牌不对只返回
     一页极简提示，**绝不下发后台页面**（含前端路由回落 404 那条路）。

  B. **令牌出现在启动日志那一行里**：不再单独用 print 打印一个带令牌的地址框，
     令牌直接跟在「网页后台已就绪：…?token=…」后面 —— 复制一行就能进后台。
     因此日志文件里也会有令牌（令牌本来就存 config.json，日志也是本机文件）。

不联网、不碰真实 data/。

运行：`python tests/unit/test_token_page.py`
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)
os.chdir(PROJECT)

from core import config_schema as schema        # noqa: E402
from core.config_manager import load_config     # noqa: E402
from web.server import create_app               # noqa: E402

PASSED = []
FAILED = []
TOKEN = "ABCDEFGH12345678abcdefgh"


def check(name, condition, detail=""):
    if condition:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


def make_client(root, token):
    cfg = schema.default_config()
    cfg["web"].update({"host": "127.0.0.1", "token": token, "port": 8666})
    path = os.path.join(root, "cfg_%d.json" % abs(hash(token)))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(cfg, handle, ensure_ascii=False)
    return create_app(load_config(path)).test_client()


def main():
    print("=" * 70)
    print("  令牌页面门禁 + 控制台/日志分离")
    print("=" * 70)

    root = os.path.join(PROJECT, "data", "_selftest",
                        "unit_tokenpage_%d" % int(time.time() * 1000))
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)

    try:
        client = make_client(root, TOKEN)

        # ---------- A. 不带令牌不加载页面 ----------
        print("\n[A1] 不带令牌访问首页：只返回提示页")
        response = client.get("/")
        body = response.get_data(as_text=True)
        check("返回 401", response.status_code == 401, str(response.status_code))
        check("是提示页", "需要访问令牌" in body, body[:60])
        check("没有下发后台页面（无 boot-data）", "boot-data" not in body, "")
        check("没有下发后台页面（无导航栏标记）", "app-nav" not in body, "")
        check("体积很小（不是整份前端）", len(body) < 4000, str(len(body)))
        check("提示里说明了去哪里看令牌",
              "控制台" in body or "config.json" in body, "")

        print("\n[A2] 错误令牌同样拒绝")
        response = client.get("/?token=WRONG")
        body = response.get_data(as_text=True)
        check("错误令牌返回 401", response.status_code == 401, str(response.status_code))
        check("错误令牌也只给提示页", "boot-data" not in body, "")
        check("提示页会说明「带了令牌但没通过」（方便自查）",
              "校验没通过" in body, body[:80])

        print("\n[A1b] 没带令牌时提示页会说是「没带 token」")
        response = client.get("/")
        check("提示「没有带 token 参数」",
              "没有带 token 参数" in response.get_data(as_text=True), "")

        print("\n[A3] 正确令牌正常加载")
        response = client.get("/?token=" + TOKEN)
        body = response.get_data(as_text=True)
        check("返回 200", response.status_code == 200, str(response.status_code))
        check("是完整的后台页面", "boot-data" in body, "")
        # **不要硬编码版本号**：以前写的是 `"1.3." in body`，
        # 项目升到 1.6 之后这条必然失败（审查 v6 的 NEW6-04 就是这么发现的）。
        # 改成读实际版本号来断言，升级版本时这条测试自动跟着走。
        from core.version import __version__ as _ver
        check("带上了当前版本号 %s" % _ver,
              _ver in body or ("v" + _ver) in body,
              "页面里没找到 %s" % _ver)

        print("\n[A4] 前端路由回落（404 那条路）不能绕过")
        anon = make_client(root, TOKEN)     # 新客户端：不带刚才的记住 cookie
        response = anon.get("/some/route")
        body = response.get_data(as_text=True)
        check("回落也返回 401", response.status_code == 401, str(response.status_code))
        check("回落也只看得到提示页", "boot-data" not in body, "")

        print("\n[A5] 用请求头带令牌也能进")
        response = client.get("/", headers={"X-Auth-Token": TOKEN})
        check("请求头令牌 → 200", response.status_code == 200, str(response.status_code))

        print("\n[A6] 未配置令牌时不加门禁（但启动流程会拒绝无令牌运行）")
        # 说明：`check_token()` 本身在"令牌为空"时仍然放行 —— 这是历史行为，
        # 真正的把关在启动阶段（run.py 的 ensure_access_token + 拒绝启动）。
        # 这条用例只描述**服务层**语义，不再把"无鉴权可用"当成推荐配置：
        # 启动侧由 test_auth.py 与 test_security_v135.py 保证"生成失败即拒绝启动"。
        open_client = make_client(root, "")
        response = open_client.get("/")
        check("服务层：无令牌配置不做门禁", response.status_code == 200,
              str(response.status_code))

        print("\n[A7] 令牌错误次数过多时首页也是提示页（并说明被锁定）")
        hammer = make_client(root, TOKEN)
        for index in range(12):
            hammer.get("/?token=BAD%d" % index)
        response = hammer.get("/")
        body = response.get_data(as_text=True)
        check("被锁定后首页不是后台页面",
              "boot-data" not in body,
              str(response.status_code))
        check("被锁定返回 429（不再冒充 401）",
              response.status_code == 429, str(response.status_code))
        check("提示页说明了「错误次数过多」",
              "错误次数过多" in body, body[:80])
        response2 = hammer.get("/?token=" + TOKEN)
        body2 = response2.get_data(as_text=True)
        check("被锁定期间正确令牌也暂时被拒，并说明原因",
              response2.status_code == 429 and "错误次数过多" in body2,
              "%s %s" % (response2.status_code, body2[:60]))

        print("\n[A8] 带对令牌访问过一次后：浏览器记住它（HttpOnly Cookie）")
        cookie_token = "COOKIE-TOKEN-0123456789abcdef"
        cookie_client = make_client(root, cookie_token)
        response = cookie_client.get("/?token=" + cookie_token)
        check("首次带 token 能进", response.status_code == 200, str(response.status_code))
        set_cookie = response.headers.get("Set-Cookie", "")
        check("响应设置了 qbm_token cookie", "qbm_token=" in set_cookie, set_cookie[:80])
        check("cookie 是 HttpOnly + SameSite=Lax",
              "HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie, set_cookie[:120])
        response = cookie_client.get("/")
        check("之后不带 ?token= 也能进", response.status_code == 200,
              str(response.status_code))
        check("不带 token 进的是完整后台页面",
              "boot-data" in response.get_data(as_text=True), "")
        response = cookie_client.get("/?token=WRONG")
        check("地址里显式带了错误 token 仍然拒绝（不拿 cookie 糊弄）",
              response.status_code == 401, str(response.status_code))

        print("\n[A9] 没带令牌的普通访问不按「猜令牌」计数（刷新不会把自己锁住）")
        fresh2 = make_client(root, "ANOTHER-TOKEN-FOR-TEST-xyz")
        codes = []
        for _ in range(14):
            codes.append(fresh2.get("/").status_code)
        check("连续 14 次空访问仍是 401（不是 429）",
              set(codes) == {401}, str(codes))
        ok = fresh2.get("/?token=ANOTHER-TOKEN-FOR-TEST-xyz")
        check("之后带正确令牌立刻能进", ok.status_code == 200, str(ok.status_code))

        # ---------- B. 令牌打印方式 ----------
        # 现在的行为（与旧版相反）：**不再**用 print 单独打印一个带令牌的地址框，
        # 而是把令牌直接跟在「网页后台已就绪」这一行日志后面。
        # 因此日志文件里**也会有**令牌 —— 这是明确的选择（令牌本来就存在
        # config.json 里，日志也是本机文件），换取"启动后复制一行就能进后台"。
        print("\n[B1] 打码函数（仍供其它地方使用）")
        code = ("import sys; sys.path.insert(0, %r)\n"
                "import run\n"
                "print('M1:', run._mask_token(%r))\n"
                "print('M2:', run._mask_token('short'))\n"
                "print('M3:', repr(run._mask_token('')))\n"
                % (PROJECT, TOKEN))
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
        out = proc.stdout or ""
        check("长令牌打码成 头…尾", "ABCD…efgh" in out, out.strip())
        check("短令牌整体打码", "M2: ***" in out, "")
        check("空令牌返回空串", "M3: ''" in out, "")
        check("打码结果不含完整令牌", TOKEN not in out, "")

        print("\n[B2] 令牌只出现在控制台，日志文件里是打码的")
        source = open(os.path.join(PROJECT, "run.py"), encoding="utf-8").read()
        main_src = source.split("def main()")[-1]
        # **日志行不能带完整令牌**（审计 NEW6-01）：
        # 日志是最容易被"发给别人排障"的东西，完整令牌进了日志就跟着出去了。
        log_line = re.search(r'log\.info\("网页后台已就绪：[^"]*"', main_src)
        check("找到了启动日志行", log_line is not None, "")
        if log_line:
            # 日志调用跨两行：第一行是格式串，第二行是参数（base_url, _masked）
            chunk = main_src[log_line.start():log_line.start() + 300]
            check("日志参数用的是打码后的变量",
                  ", _masked)" in chunk,
                  chunk.splitlines()[-1][:70] if chunk else "")
            check("调用了 _mask_token 打码",
                  "_mask_token(token)" in main_src, "")
            check("日志行里没有裸的完整令牌格式化",
                  "%s?token=%s\", base_url, token)" not in main_src, "")
        # 控制台（print）带完整令牌 —— 终端输出易失，且本来就是你自己的屏幕
        check("控制台仍然打印完整地址",
              re.search(r'print\("  网页后台：%s\?token=%s"', main_src) is not None, "")
        check("有 --show-token 可以按需重看",
              "--show-token" in source and 'get_path("web.token"' in source, "")
        check("不再打印「后台访问地址」框",
              "后台访问地址" not in source, "")
        check("无令牌时仍打印普通地址",
              re.search(r'log\.info\("网页后台已就绪：%s"', source) is not None, "")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
