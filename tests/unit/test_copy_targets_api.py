# -*- coding: utf-8 -*-
"""/api/admin/config/copy_to_all 的「指定目标机器人」接口测试。

-web 设置页弹窗勾选目标后，会带 `targets: ["bot2", ...]` 调用这个接口；
- 不带 `targets` 时保留旧行为（所有其它机器人），供旧脚本兼容。

这里从 HTTP 接口层验证：只改选中的机器人、校验非法目标（空/非数组/自己/不存在），
以及向后兼容。不联网，不碰真实 data/。
"""
import copy
import json
import os
import shutil
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)
os.chdir(PROJECT)

from core import config_schema as schema          # noqa: E402
from core import paths                              # noqa: E402
from core.config_manager import load_config        # noqa: E402
from web.server import create_app                   # noqa: E402

PASSED = []
FAILED = []


def check(name, passed, detail=""):
    if passed:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


BOTS = [
    {"id": "bot1", "name": "甲", "enabled": True,
     "app_id": "1", "app_secret": "s1",
     "overrides": {"ai.model": "model-from-bot1",
                   "ai.temperature": 0.55,
                   "reply.require_mention": True,
                   "reply.max_history": 20}},
    {"id": "bot2", "name": "乙", "enabled": True,
     "app_id": "2", "app_secret": "s2",
     "overrides": {"reply.max_history": 99, "send.max_retries": 7}},
    {"id": "bot3", "name": "丙", "enabled": False,
     "app_id": "3", "app_secret": "s3"},
]


def make_client(root):
    cfg = schema.default_config()
    cfg["web"].update({"host": "127.0.0.1", "token": "", "port": 8666})
    cfg["update"]["check_on_start"] = False
    cfg["bots"] = copy.deepcopy(BOTS)
    path = os.path.join(root, "cfg.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(cfg, handle, ensure_ascii=False)
    manager = load_config(path)
    return manager, create_app(manager).test_client()


def reset(manager):
    """把机器人列表恢复成 BOTS（每个用例开始前）。"""
    data = copy.deepcopy(BOTS)
    manager._file_data["bots"] = copy.deepcopy(data)
    manager.config.data["bots"] = data
    manager.save()


def main():
    print("=" * 70)
    print("  copy_to_all：指定目标机器人（接口）")
    print("=" * 70)

    root = os.path.join(PROJECT, "data", "_selftest",
                        "unit_copy_targets_%d" % int(time.time() * 1000))
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root, exist_ok=True)
    original_log = paths.LOG_DIR
    original_audit = getattr(paths, "AUDIT_DIR", None)

    try:
        paths.LOG_DIR = os.path.join(root, "logs")
        os.makedirs(paths.LOG_DIR, exist_ok=True)
        if original_audit is not None:
            paths.AUDIT_DIR = os.path.join(root, "audit")
            os.makedirs(paths.AUDIT_DIR, exist_ok=True)
        manager, client = make_client(root)

        print("\n[1] 设置页数据里有可选的目标机器人")
        payload = client.get("/api/admin/config").get_json()
        bots = (payload.get("config") or {}).get("bots") or []
        check("GET /api/admin/config 返回 config.bots",
              isinstance(bots, list) and len(bots) == 3, str(bots)[:120])
        check("每个机器人有 id/name/enabled（弹窗靠它列目标）",
              all(item.get("id") and item.get("name") and "enabled" in item
                  for item in bots), str(bots)[:160])

        print("\n[2] 只指定 bot2：只改它，bot3 不动")
        reset(manager)
        body = client.post("/api/admin/config/copy_to_all", json={
            "bot_id": "bot1", "section": "ai", "targets": ["bot2"]}).get_json()
        check("接口成功", body.get("success") is True, str(body))
        check("copied = 1", body.get("copied") == 1, str(body))
        check("响应 targets 回显 ['bot2']", body.get("targets") == ["bot2"],
              str(body.get("targets")))
        check("bot2 拿到 ai 字段",
              manager.bot_overrides("bot2").get("ai.model") == "model-from-bot1",
              str(manager.bot_overrides("bot2")))
        check("bot3 **完全没被动**（没有 ai 字段）",
              manager.bot_overrides("bot3").get("ai.model") is None,
              str(manager.bot_overrides("bot3")))
        check("bot2 其它分组保留（reply / send）",
              manager.bot_overrides("bot2").get("reply.max_history") == 99
              and manager.bot_overrides("bot2").get("send.max_retries") == 7,
              str(manager.bot_overrides("bot2")))
        check("来源 bot1 自己的设置不变",
              manager.bot_overrides("bot1").get("ai.temperature") == 0.55, "")

        print("\n[3] 指定多个目标：全部复制是覆盖选中的那些")
        reset(manager)
        body = client.post("/api/admin/config/copy_to_all", json={
            "bot_id": "bot1", "targets": ["bot2", "bot3", "bot2"]}).get_json()
        check("接口成功", body.get("success") is True, str(body))
        check("重复目标去重后 copied = 2", body.get("copied") == 2, str(body))
        check("响应 targets 去重", body.get("targets") == ["bot2", "bot3"],
              str(body.get("targets")))
        check("bot2 和 bot3 都拿到 reply 字段",
              manager.bot_overrides("bot2").get("reply.require_mention") is True
              and manager.bot_overrides("bot3").get("reply.require_mention") is True, "")
        check("bot2 原来的 send 被全部复制覆盖掉（旧行为保留）",
              manager.bot_overrides("bot2").get("send.max_retries") is None,
              str(manager.bot_overrides("bot2")))

        print("\n[4] 非法目标：400 且不改任何配置")
        reset(manager)
        before = copy.deepcopy({b: manager.bot_overrides(b)
                                for b in ("bot1", "bot2", "bot3")})

        def unchanged():
            return all(manager.bot_overrides(b) == before[b]
                       for b in ("bot1", "bot2", "bot3"))

        cases = [
            ("targets=[]", {"bot_id": "bot1", "targets": []}),
            ("targets 不是数组（字符串）", {"bot_id": "bot1", "targets": "bot2"}),
            ("targets 不是数组（对象）", {"bot_id": "bot1", "targets": {"id": "bot2"}}),
            ("targets 只有空项", {"bot_id": "bot1", "targets": ["", "  "]}),
            ("targets 含来源机器人自己", {"bot_id": "bot1", "targets": ["bot1"]}),
            ("targets 含来源+其它（整单拒绝）",
             {"bot_id": "bot1", "targets": ["bot1", "bot2"]}),
            ("targets 含不存在的机器人", {"bot_id": "bot1", "targets": ["ghost"]}),
            ("targets 含存在+不存在（整单拒绝）",
             {"bot_id": "bot1", "targets": ["bot2", "ghost"]}),
        ]
        for label, req in cases:
            response = client.post("/api/admin/config/copy_to_all", json=req)
            data = response.get_json() or {}
            check(f"{label} → 400", response.status_code == 400,
                  f"{response.status_code} {data}")
            check(f"{label} → success=false 且有原因",
                  data.get("success") is False and bool(data.get("message")),
                  str(data)[:120])
        check("以上非法请求都没有改动任何机器人", unchanged(), "")

        print("\n[5] 向后兼容：不传 targets 仍然复制到所有其它机器人")
        reset(manager)
        body = client.post("/api/admin/config/copy_to_all", json={
            "bot_id": "bot1", "section": "ai"}).get_json()
        check("接口成功", body.get("success") is True, str(body))
        check("copied = 2（bot2、bot3 都复制）", body.get("copied") == 2, str(body))
        check("响应 targets 为空数组（表示旧版全部）",
              body.get("targets") == [], str(body.get("targets")))
        check("bot2、bot3 都拿到 ai.model",
              manager.bot_overrides("bot2").get("ai.model") == "model-from-bot1"
              and manager.bot_overrides("bot3").get("ai.model") == "model-from-bot1", "")

        print("\n[6] 不存在的分组仍然被拒绝")
        reset(manager)
        response = client.post("/api/admin/config/copy_to_all", json={
            "bot_id": "bot1", "section": "no_such_section", "targets": ["bot2"]})
        check("未知分组 → 400", response.status_code == 400,
              str(response.status_code))
        check("未知分组：bot2 没被改",
              manager.bot_overrides("bot2").get("ai.model") is None, "")

    finally:
        paths.LOG_DIR = original_log
        if original_audit is not None:
            paths.AUDIT_DIR = original_audit
        shutil.rmtree(root, ignore_errors=True)

    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
