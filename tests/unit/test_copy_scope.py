# -*- coding: utf-8 -*-
"""「应用到所有机器人」的作用范围。

**为什么要单独测**：这个按钮会**覆盖别的机器人**的配置，一旦范围搞错，
用户几十个设置就没了，而且很难发现（页面看起来"只是复制了一下"）。

两种范围必须严格区分：
  · 分组按钮 → 只复制**那一个分组**里按机器人隔离的字段，其它分组原样保留；
  · 顶部按钮 → 复制该机器人的**全部**自定义设置（覆盖）。

历史问题：原来只有一个函数，分组按钮也在调它 —— 点一下"应用到所有机器人"
就把**所有分组**都覆盖掉了，和按钮上写的意思完全不符。
"""
import copy
import json
import os
import shutil
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
sys.path.insert(0, PROJECT)

from core import config_schema as schema          # noqa: E402
from core.config_manager import ConfigManager    # noqa: E402

PASSED = []
FAILED = []


def check(name, passed, detail=""):
    if passed:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


WORK = os.path.join(PROJECT, "data", "_selftest", "copy_scope")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
CFG = os.path.join(WORK, "config.json")

BOTS = [
    {"id": "bot1", "name": "A", "enabled": True,
     "overrides": {"ai.model": "deepseek-chat",
                   "ai.temperature": 0.9,
                   "reply.require_mention": True,
                   "reply.max_history": 20}},
    {"id": "bot2", "name": "B", "enabled": True,
     "overrides": {"reply.max_history": 99, "send.max_retries": 7}},
    {"id": "bot3", "name": "C", "enabled": True},
]


def seed(cm, bots=None):
    """两个副本都要写：bot_overrides() 读 config.data，save() 写 _file_data。"""
    data = copy.deepcopy(bots if bots is not None else BOTS)
    cm._file_data["bots"] = data
    cm.config.data["bots"] = copy.deepcopy(data)
    cm.save()


def main() -> int:
    print("=" * 70)
    print("  「应用到所有机器人」的作用范围")
    print("=" * 70)

    cm = ConfigManager(CFG)
    seed(cm)
    ai_paths = [p for p in schema.SECTION_FIELDS["ai"] if schema.is_per_bot(p)]

    # ---- 1. 分组复制只动那一组
    print("\n[1] 分组复制：只动当前这一组")
    result = cm.copy_bot_settings_to_all("bot1", only_paths=ai_paths)
    b2 = cm.bot_overrides("bot2")
    b3 = cm.bot_overrides("bot3")

    check("目标机器人拿到了这一组的字段", b2.get("ai.model") == "deepseek-chat")
    check("目标机器人拿到了这一组的第二个字段",
          b2.get("ai.temperature") == 0.9)
    check("**目标机器人其它分组的设置没被冲掉**",
          b2.get("reply.max_history") == 99 and b2.get("send.max_retries") == 7,
          json.dumps(b2, ensure_ascii=False))
    check("**源机器人其它分组的字段没有被复制过去**",
          b2.get("reply.require_mention") is None,
          str(b2.get("reply.require_mention")))
    check("第三个机器人也拿到了", b3.get("ai.model") == "deepseek-chat")
    check("只统计真正复制过的字段数", result.get("fields") == 2,
          str(result.get("fields")))
    check("提示里说明是「这一类」", "这一类" in result.get("message", ""),
          result.get("message", ""))

    # ---- 2. 分组复制不能把别的分组**写空**
    print("\n[2] 分组复制不会把其它分组清空")
    check("bot2 仍有 reply 分组", "reply.max_history" in b2)
    check("bot2 仍有 send 分组", "send.max_retries" in b2)

    # ---- 3. 全部复制是覆盖
    print("\n[3] 全部复制：覆盖该机器人的全部自定义设置")
    r2 = cm.copy_bot_settings_to_all("bot1")
    b2b = cm.bot_overrides("bot2")
    check("全部复制后拿到了 reply 分组", b2b.get("reply.require_mention") is True)
    check("全部复制是**覆盖**（目标原来的值被替换）",
          b2b.get("reply.max_history") == 20, str(b2b.get("reply.max_history")))
    check("全部复制也覆盖了 send（目标原来的 7 没了）",
          b2b.get("send.max_retries") is None, str(b2b.get("send.max_retries")))
    check("全部复制统计的字段数更多", (r2.get("fields") or 0) > 2,
          str(r2.get("fields")))
    check("全部复制的提示不带「这一类」",
          "这一类" not in (r2.get("message") or ""), r2.get("message", ""))

    # ---- 4. 边界：源机器人这一组没有自定义设置
    print("\n[4] 边界情况")
    seed(cm)
    r3 = cm.copy_bot_settings_to_all("bot3", only_paths=ai_paths)
    check("没有可复制时返回 0", r3.get("copied") == 0, str(r3))
    check("提示里说「这一类」", "这一类" in r3.get("message", ""),
          r3.get("message", ""))

    seed(cm)
    r4 = cm.copy_bot_settings_to_all("bot1", only_paths=["no.such.field"])
    check("不存在的路径 → 复制 0 条", r4.get("copied") == 0, str(r4))
    check("不存在的路径不会报错", r4.get("fields", 0) == 0, str(r4))

    # ---- 5. 分组里的「全局」字段不该被复制
    print("\n[5] 全局字段不参与分组复制")
    web_per_bot = [p for p in schema.SECTION_FIELDS["web"] if schema.is_per_bot(p)]
    check("web 分组里没有按机器人隔离的字段", web_per_bot == [], str(web_per_bot))
    seed(cm)
    cm.copy_bot_settings_to_all("bot1", only_paths=web_per_bot)
    check("复制空字段表时什么都不改",
          cm.bot_overrides("bot2").get("reply.max_history") == 99, "")

    # ---- 6. 指定目标机器人（弹窗勾选）
    print("\n[6] 指定目标：只改勾选的机器人")
    seed(cm)
    r6 = cm.copy_bot_settings_to_all("bot1", only_paths=ai_paths, targets=["bot2"])
    check("只指定 bot2：bot2 拿到这一类字段",
          cm.bot_overrides("bot2").get("ai.model") == "deepseek-chat",
          str(cm.bot_overrides("bot2")))
    check("只指定 bot2：**bot3 完全没被动**",
          cm.bot_overrides("bot3").get("ai.model") is None,
          str(cm.bot_overrides("bot3")))
    check("只指定 bot2：bot2 其它分组保留",
          cm.bot_overrides("bot2").get("reply.max_history") == 99
          and cm.bot_overrides("bot2").get("send.max_retries") == 7,
          str(cm.bot_overrides("bot2")))
    check("结果里的 copied 只算选中的（1 个）", r6.get("copied") == 1, str(r6))
    check("结果里带 targets", r6.get("targets") == ["bot2"], str(r6.get("targets")))
    check("提示说复制到「选中的」而不是「其它」",
          "选中的" in r6.get("message", ""), r6.get("message", ""))

    print("\n[7] 指定多个目标 / 全部复制覆盖")
    seed(cm)
    r7 = cm.copy_bot_settings_to_all("bot1", targets=["bot2", "bot3"])
    check("多目标：bot2、bot3 都拿到了全部设置",
          cm.bot_overrides("bot2").get("reply.require_mention") is True
          and cm.bot_overrides("bot3").get("reply.require_mention") is True,
          str([cm.bot_overrides("bot2"), cm.bot_overrides("bot3")]))
    check("多目标：目标原来的 send 被覆盖掉（全部复制是替换）",
          cm.bot_overrides("bot2").get("send.max_retries") is None,
          str(cm.bot_overrides("bot2")))
    check("多目标：copied = 2", r7.get("copied") == 2, str(r7.get("copied")))
    check("多目标：targets 排好序", r7.get("targets") == ["bot2", "bot3"],
          str(r7.get("targets")))

    print("\n[8] 非法目标：不做任何修改")
    seed(cm)
    r8 = cm.copy_bot_settings_to_all("bot1", targets=[])
    check("空目标列表 → copied 0", r8.get("copied") == 0, str(r8))
    check("空目标列表：bot2 没被改",
          cm.bot_overrides("bot2").get("ai.model") is None,
          str(cm.bot_overrides("bot2")))
    r8b = cm.copy_bot_settings_to_all("bot1", targets=["bot1"])
    check("只选了来源机器人自己 → copied 0（不能复制给自己）",
          r8b.get("copied") == 0, str(r8b))
    check("只选了来源自己：bot2/bot3 都没被改",
          cm.bot_overrides("bot2").get("ai.model") is None
          and cm.bot_overrides("bot3").get("ai.model") is None, "")
    r8c = cm.copy_bot_settings_to_all("bot1", targets=["bot2", "ghost"])
    check("未知目标不影响选中目标（manager 层只按 id 过滤）",
          r8c.get("copied") == 1
          and cm.bot_overrides("bot2").get("ai.model") == "deepseek-chat", str(r8c))

    print("\n[9] 向后兼容：不传 targets 仍是所有其它机器人")
    seed(cm)
    r9 = cm.copy_bot_settings_to_all("bot1", only_paths=ai_paths)
    check("不传 targets：bot2 和 bot3 都拿到",
          cm.bot_overrides("bot2").get("ai.model") == "deepseek-chat"
          and cm.bot_overrides("bot3").get("ai.model") == "deepseek-chat", "")
    check("不传 targets：copied = 2", r9.get("copied") == 2, str(r9.get("copied")))
    check("不传 targets：targets 为空列表", r9.get("targets") == [], str(r9.get("targets")))

    shutil.rmtree(WORK, ignore_errors=True)
    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
