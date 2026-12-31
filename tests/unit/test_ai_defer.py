# -*- coding: utf-8 -*-
"""AI 暂时连不上时：把消息暂存起来，等恢复后再交给 AI 回复。

背景：QQ 连接正常、但 AI 接口不可用（网络不通 / 超时 / 还没配好）时，
原来这条消息直接按失败处理（兜底回复或静默丢弃）。现在默认把消息暂存一段时间，
等 AI 恢复后自动重放。

相关配置（`ai` 分组）：
  · ai.defer_when_unavailable  bool  默认开
  · ai.defer_timeout_seconds   int   默认 300 秒；0 = 不暂存（沿用旧行为）
  · ai.defer_max_messages      int   默认 100 条（满了丢最旧的）

本测试用假 Runtime / 假 AI 客户端验证：
  1. AI 不可用 / 调用失败 → 不立刻回话，消息进暂存队列
  2. AI 恢复 → 重放并回复，暂存队列清空
  3. 超过暂存时长 → 丢弃（不再调 AI）
  4. 关闭暂存 / timeout=0 / AI 被禁用 → 保持原来的立即处理行为
  5. 超过最大条数 → 丢最旧的
  6. 失败后按间隔重试，不会每条消息都狂打接口
"""
import copy
import logging
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
sys.path.insert(0, PROJECT)

from core import config_schema as schema          # noqa: E402
from core.message_processor import MessageProcessor  # noqa: E402

PASSED = []
FAILED = []


def check(name, passed, detail=""):
    if passed:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


BASE_CONFIG = {
    "ai": {
        "enabled": True,
        "no_ai_reply": "兜底回复",
        "system_prompt": "你是测试助手",
        "vision_prompt": "描述图片",
        "defer_when_unavailable": True,
        "defer_timeout_seconds": 300,
        "defer_max_messages": 100,
    },
    "reply": {"strip_markdown": False, "context_enabled": False,
              "quote_reply": False, "max_segment_length": 2000},
    "features": {"auto_reply_in_group": True, "auto_reply_in_private": True},
    "filters": {"keywords_enabled": False, "rate_limit_enabled": False},
    "send": {"message_format": "text"},
}


class FakeConfig:
    def __init__(self, values=None):
        self.values = copy.deepcopy(values if values is not None else BASE_CONFIG)

    def _get(self, section, key, default=None):
        node = self.values.get(section) or {}
        return node.get(key, default)

    def bool_of(self, section, key, default=False):
        value = self._get(section, key, default)
        return bool(value)

    def int_of(self, section, key, default=0):
        try:
            return int(self._get(section, key, default))
        except (TypeError, ValueError):
            return default

    def str_of(self, section, key, default=""):
        value = self._get(section, key, default)
        return default if value is None else str(value)

    def float_of(self, section, key, default=0.0):
        try:
            return float(self._get(section, key, default))
        except (TypeError, ValueError):
            return default


class FakeAI:
    def __init__(self):
        self.usable = False
        self.last_error = "假 AI 未连接"
        self.answer = None
        self.calls = 0
        self.seen = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.seen.append(messages[-1].get("content") if messages else "")
        return self.answer

    def chat_with_images(self, messages, images, prompt, **kwargs):
        self.calls += 1
        self.seen.append(prompt)
        return self.answer

    def filter_thinking(self, text):
        return text


class FakeFilter:
    sensitive_block_input = False

    def contains_sensitive(self, text):
        return False

    def mask_sensitive(self, text):
        return text

    def is_meaningless(self, text):
        return False

    def match_keyword(self, text):
        return None


class FakePluginManager:
    host = None

    def dispatch_message(self, payload):
        return {}


class FakeGroupManager:
    def effective(self, group_openid="", key="", default=None, **kwargs):
        return default


class FakeContextManager:
    def format_for_prompt(self, bot_id, context_type, openid, system_prompt,
                          max_history=None):
        return [{"role": "system", "content": system_prompt}]

    def append(self, *args, **kwargs):
        pass


class FakeStats:
    def __init__(self):
        self.counts = {}

    def record(self, key, count=1):
        self.counts[key] = self.counts.get(key, 0) + count


class FakeRuntime:
    def __init__(self, config=None, ai=None):
        self.log = logging.getLogger("test-ai-defer")
        self.config = FakeConfig(config)
        self.ai = ai or FakeAI()
        self.bot_filter = FakeFilter()
        self.plugin_manager = FakePluginManager()
        self.group_manager = FakeGroupManager()
        self.context_manager = FakeContextManager()
        self.stats = FakeStats()
        self.replies = []
        self.replied = []
        self.rate_limited_calls = 0

    def bot_config(self, bot_id):
        return self.config

    def bot_ai_client(self, bot_id):
        return self.ai

    def bot_message_filter(self, bot_id):
        return self.bot_filter

    def send_text(self, target_type, target_id, text, bot_id="", reply_msg_id=""):
        self.replies.append((target_type, target_id, text, bot_id))

    def mark_replied(self, key):
        self.replied.append(key)

    def rate_limited(self, key, interval):
        self.rate_limited_calls += 1
        return False


def make_msg(content, msg_id="M1", openid="USER1"):
    return {"type": "private", "bot_id": "bot1", "openid": openid,
            "username": "测试用户", "msg_id": msg_id, "content": content}


def new_processor(config=None, ai=None):
    runtime = FakeRuntime(config, ai)
    proc = MessageProcessor(runtime)
    proc._running = True
    return runtime, proc


def main() -> int:
    print("=" * 70)
    print("  AI 暂时不可用时：消息暂存、恢复后重放")
    print("=" * 70)

    # ---- 0. 配置项存在且默认开启
    print("\n[0] 配置项（ai 分组）")
    check("默认开启暂存", schema.DEFAULT_CONFIG["ai"]["defer_when_unavailable"] is True,
          str(schema.DEFAULT_CONFIG["ai"].get("defer_when_unavailable")))
    check("默认暂存 300 秒", schema.DEFAULT_CONFIG["ai"]["defer_timeout_seconds"] == 300,
          str(schema.DEFAULT_CONFIG["ai"].get("defer_timeout_seconds")))
    check("默认最多 100 条", schema.DEFAULT_CONFIG["ai"]["defer_max_messages"] == 100,
          str(schema.DEFAULT_CONFIG["ai"].get("defer_max_messages")))
    for _path in ("ai.defer_when_unavailable", "ai.defer_timeout_seconds",
                  "ai.defer_max_messages"):
        check(f"FIELDS 里有 {_path}", _path in schema.FIELDS)
        check(f"SECTION_FIELDS[ai] 里有 {_path}",
              _path in schema.SECTION_FIELDS["ai"])
        check(f"{_path} 有说明", bool((schema.FIELDS[_path].get("hint") or "").strip()))

    # ---- 1. AI 不可用 → 暂存，不立刻回话
    print("\n[1] AI 不可用：消息进暂存队列，不立刻回话")
    runtime, proc = new_processor()
    proc.process(make_msg("你好，在吗"))
    items = proc._deferred.get("bot1") or []
    check("暂存了 1 条", len(items) == 1, str(len(items)))
    check("暂存内容正确", items and items[0].get("content") == "你好，在吗",
          str(items[:1]))
    check("没有立刻发兜底回复", runtime.replies == [], str(runtime.replies))
    check("统计里记了 ai_deferred", runtime.stats.counts.get("ai_deferred") == 1,
          str(runtime.stats.counts))

    # ---- 2. AI 恢复 → 重放并回复
    print("\n[2] AI 恢复后重放并回复")
    runtime.ai.usable = True
    runtime.ai.answer = "恢复后的回复"
    proc._retry_deferred("bot1")
    check("已经回复了", len(runtime.replies) == 1, str(runtime.replies))
    check("回复内容正确",
          runtime.replies and runtime.replies[0][2] == "恢复后的回复",
          str(runtime.replies[:1]))
    check("暂存队列清空", not (proc._deferred.get("bot1") or []), "")
    check("统计里记了 ai_deferred_replied",
          runtime.stats.counts.get("ai_deferred_replied") == 1,
          str(runtime.stats.counts))

    # ---- 3. AI 可用但调用失败（返回 None）→ 同样暂存
    print("\n[3] AI 调用失败（网络/接口报错）：也暂存，不立刻发提示")
    runtime, proc = new_processor()
    runtime.ai.usable = True
    runtime.ai.answer = None
    proc.process(make_msg("帮我查个东西", "M2"))
    check("调用失败后暂存了", len(proc._deferred.get("bot1") or []) == 1, "")
    check("没有立刻发「AI 服务暂时不可用」", runtime.replies == [], str(runtime.replies))

    # 重试仍失败 → 留在队列里，且记一个重试冷却时间
    runtime.ai.answer = None
    proc._retry_deferred("bot1")
    check("重试失败后仍在队列", len(proc._deferred.get("bot1") or []) == 1, "")
    _retry_at = proc._deferred_retry_at.get("bot1", 0)
    check("失败后记了下次重试时间", _retry_at > time.time(), str(_retry_at))
    _calls = runtime.ai.calls
    proc._retry_deferred("bot1")          # 立刻再调一次：应被冷却挡住
    check("冷却期内不会连续重试", runtime.ai.calls == _calls,
          f"calls={runtime.ai.calls} vs {_calls}")

    # 冷却过去 + AI 恢复 → 重放
    proc._deferred_retry_at["bot1"] = 0
    runtime.ai.answer = "这次好了"
    proc._retry_deferred("bot1")
    check("冷却过后重放成功",
          any(r[2] == "这次好了" for r in runtime.replies), str(runtime.replies))
    check("重放后队列清空", not (proc._deferred.get("bot1") or []), "")

    # ---- 4. 超过暂存时长 → 丢弃（不再调 AI）
    print("\n[4] 超过暂存时长：丢弃")
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["ai"]["defer_timeout_seconds"] = 5
    runtime, proc = new_processor(cfg)
    proc.process(make_msg("过期测试", "M3"))
    check("先暂存了", len(proc._deferred.get("bot1") or []) == 1, "")
    proc._deferred["bot1"][0]["queued_at"] = time.time() - 10
    runtime.ai.usable = True
    runtime.ai.answer = "不该出现"
    runtime.ai.calls = 0
    proc._retry_deferred("bot1")
    check("过期的被丢掉", not (proc._deferred.get("bot1") or []), "")
    check("过期后不再调 AI（也不回话）",
          runtime.ai.calls == 0 and runtime.replies == [],
          f"calls={runtime.ai.calls} replies={runtime.replies}")
    check("统计里记了 ai_deferred_expired",
          runtime.stats.counts.get("ai_deferred_expired") == 1,
          str(runtime.stats.counts))

    # ---- 5. 关闭暂存 / timeout=0 / AI 被禁用 → 保持原行为
    print("\n[5] 关闭暂存 / timeout=0 / AI 被禁用：保持原来的立即处理")
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["ai"]["defer_when_unavailable"] = False
    runtime, proc = new_processor(cfg)
    proc.process(make_msg("关闭暂存", "M4"))
    check("关闭暂存时不入队", not (proc._deferred.get("bot1") or []), "")
    check("关闭暂存时照旧发兜底回复", len(runtime.replies) == 1, str(runtime.replies))

    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["ai"]["defer_timeout_seconds"] = 0
    runtime, proc = new_processor(cfg)
    proc.process(make_msg("timeout=0", "M5"))
    check("timeout=0 时不入队", not (proc._deferred.get("bot1") or []), "")
    check("timeout=0 时照旧发兜底回复", len(runtime.replies) == 1, str(runtime.replies))

    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["ai"]["enabled"] = False
    runtime, proc = new_processor(cfg)
    proc.process(make_msg("AI 禁用", "M6"))
    check("AI 被禁用时不入队（这是特意关的，不是连不上）",
          not (proc._deferred.get("bot1") or []), "")
    check("AI 被禁用时照旧发兜底回复", len(runtime.replies) == 1, str(runtime.replies))

    # 可用但失败 + 关闭暂存 → 应恢复原来的「AI 服务暂时不可用」提示
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["ai"]["defer_when_unavailable"] = False
    runtime, proc = new_processor(cfg)
    runtime.ai.usable = True
    runtime.ai.answer = None
    proc.process(make_msg("失败且关闭暂存", "M7"))
    check("关闭暂存时失败会立刻提示",
          any("AI 服务暂时不可用" in r[2] for r in runtime.replies),
          str(runtime.replies))

    # ---- 6. 超过最大条数 → 丢最旧的
    print("\n[6] 暂存超过上限：丢最旧的")
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg["ai"]["defer_max_messages"] = 2
    runtime, proc = new_processor(cfg)
    proc.process(make_msg("第一条", "M8"))
    proc.process(make_msg("第二条", "M9"))
    proc.process(make_msg("第三条", "M10"))
    items = proc._deferred.get("bot1") or []
    check("只留了 2 条", len(items) == 2, str(len(items)))
    check("最旧的被挤掉了",
          [it.get("content") for it in items] == ["第二条", "第三条"],
          str([it.get("content") for it in items]))

    # ---- 7. 多机器人互不影响
    print("\n[7] 每个机器人各自暂存")
    runtime, proc = new_processor()
    runtime.bot_config = lambda bot_id: runtime.config
    proc.process(make_msg("bot1 的消息", "M11"))
    msg2 = make_msg("bot2 的消息", "M12")
    msg2["bot_id"] = "bot2"
    proc.process(msg2)
    check("bot1 有 1 条", len(proc._deferred.get("bot1") or []) == 1, "")
    check("bot2 有 1 条", len(proc._deferred.get("bot2") or []) == 1, "")

    # ---- 8. 重试时按顺序（先进先出）
    print("\n[8] AI 恢复后按先后顺序回复")
    runtime, proc = new_processor()
    proc.process(make_msg("先来的", "M13"))
    proc.process(make_msg("后来的", "M14"))
    runtime.ai.usable = True
    runtime.ai.answer = "回"
    proc._retry_deferred("bot1")
    check("两条都回复了（共 2 次发送）", len(runtime.replies) == 2, str(runtime.replies))
    check("按先进先出交给 AI", runtime.ai.seen == ["先来的", "后来的"],
          str(runtime.ai.seen))
    check("暂存队列清空", not (proc._deferred.get("bot1") or []), "")

    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
