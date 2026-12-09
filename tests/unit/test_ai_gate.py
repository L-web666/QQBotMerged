# -*- coding: utf-8 -*-
"""单元测试：回复门卫（`core/ai_gate.py`）的判断与降级策略

**这个模块的风险点在哪**：
  · 解析模型输出 —— 模型不会老实只说 true/false，解析错了就会乱回或不回；
  · 失败时怎么办 —— 模型挂了如果按"不回"处理，机器人就等于哑了；
  · 三种模式的行为 —— observe 只记录，绝不能真的拦消息。

运行：`python tests/unit/test_ai_gate.py`
"""

import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from core.ai_gate import (AIGate, parse_decision,
                          LOCAL_CONTEXT_LINES, LOCAL_CONTEXT_CHARS)   # noqa: E402

PASSED = []
FAILED = []


def check(name, condition, detail=""):
    if condition:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


class FakeResponse:
    def __init__(self, content, status=200):
        self.status_code = status
        self.text = content if isinstance(content, str) else ""
        self._content = content

    def json(self):
        if isinstance(self._content, dict):
            return self._content
        return {"choices": [{"message": {"content": str(self._content)}}]}


class FakeSession:
    """桩：记录请求，返回预设回答。"""

    def __init__(self, reply="true", status=200, raises=None):
        self.reply = reply
        self.status = status
        self.raises = raises
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self.raises:
            raise self.raises
        if isinstance(self.reply, dict):
            return FakeResponse(self.reply, self.status)
        return FakeResponse(
            {"choices": [{"message": {"content": self.reply}}]}, self.status)


def main():
    print("=" * 70)
    print("  回复门卫")
    print("=" * 70)

    # ============ A. 解析模型输出
    print("\n[A] 解析模型输出（模型不会老实只说一个词）")
    cases = [
        ("true", True), ("True", True), ("TRUE.", True),
        ("false", False), ("False", False), ("false.", False),
        ("应该回复", True), ("不需要回复", False),
        ("是", True), ("否", False),
        ("可以回复，因为对方在提问。", True),
        ("不用回，这只是附和。", False),
        ('{"reply": true}', True),
        ('{"reply": false}', False),
        ('{"should_reply": true}', True),
        ("  true  ", True),
        ("1", True), ("0", False),
        ("yes", True), ("no", False),
    ]
    for text, expect in cases:
        got = parse_decision(text)
        check("解析 %r → %s" % (text, expect), got is expect, f"得到 {got}")

    print("\n[A2] 认不出来时返回 None（交给失败策略处理，不瞎猜）")
    for text in ("", None, "嗯……", "我不知道", "～～～"):
        check("认不出 %r → None" % (text,), parse_decision(text) is None,
              f"得到 {parse_decision(text)}")

    # ============ B. 配置解析
    print("\n[B] 配置与可用性")
    gate = AIGate({"mode": "off"})
    check("默认模式是 off", gate.mode == "off", gate.mode)
    check("off 时 enabled 为假", gate.enabled is False, "")
    check("off 时可用性为假", gate.usable() is False, "")
    check("off 时 judge 一律返回 True（老行为：都当该回）",
          gate.judge("随便一句话") is True, "")

    gate = AIGate({"mode": "observe", "base_url": "https://x/y", "model": "m"})
    check("observe 模式生效", gate.mode == "observe", gate.mode)
    check("配好地址和模型后可用", gate.usable() is True, "")

    gate = AIGate({"mode": "enforce", "base_url": "", "model": ""})
    check("没配地址/模型时不可用", gate.usable() is False, "")

    gate = AIGate({"mode": "乱七八糟"})
    check("非法模式回落到 off", gate.mode == "off", gate.mode)

    gate = AIGate({"mode": "observe", "on_error": "skip"})
    check("on_error=skip 生效", gate.on_error == "skip", gate.on_error)
    gate = AIGate({"mode": "observe", "on_error": "xxx"})
    check("非法 on_error 回落到 reply", gate.on_error == "reply", gate.on_error)

    # ============ C. LLM 后端调用
    print("\n[C] LLM 后端")
    session = FakeSession("true")
    gate = AIGate({"mode": "enforce", "backend": "llm",
                   "base_url": "https://api.example.com/v1",
                   "api_key": "sk-test", "model": "small"},
                  session=session)
    result = gate.judge("这个怎么弄")
    check("判为该回", result is True, str(result))
    check("发起了 1 次请求", len(session.calls) == 1, str(len(session.calls)))
    call = session.calls[0]
    check("接口地址补上了 /chat/completions",
          call["url"].endswith("/chat/completions"), call["url"])
    check("带上了 Authorization", call["headers"].get("Authorization") == "Bearer sk-test",
          str(call["headers"].get("Authorization")))
    check("温度是 0（判断任务要稳定）", call["json"]["temperature"] == 0.0,
          str(call["json"]["temperature"]))
    check("max_tokens 很小（只要一个词）", call["json"]["max_tokens"] <= 16,
          str(call["json"]["max_tokens"]))
    check("提示词里带了判断规则",
          any("true" in str(m.get("content", "")).lower()
              for m in call["json"]["messages"]), "")

    print("\n[C2] 已有 /chat/completions 时不再重复拼")
    session = FakeSession("true")
    gate = AIGate({"mode": "enforce",
                   "base_url": "https://api.example.com/v1/chat/completions",
                   "model": "m"}, session=session)
    gate.judge("x")
    check("地址没有重复拼接",
          session.calls[0]["url"] == "https://api.example.com/v1/chat/completions",
          session.calls[0]["url"])

    print("\n[C3] 带上下文时把上下文一起给模型")
    session = FakeSession("true")
    gate = AIGate({"mode": "enforce", "base_url": "https://x/v1", "model": "m"},
                  session=session)
    gate.judge("怎么办", ["我在装软件", "装不上"])
    user_msg = session.calls[0]["json"]["messages"][-1]["content"]
    check("上下文出现在发给模型的内容里",
          "我在装软件" in user_msg and "装不上" in user_msg, user_msg[:120])
    check("当前消息也在", "怎么办" in user_msg, "")

    # ============ D. 失败处理
    print("\n[D] 判断失败时（这是最容易出事的地方）")
    session = FakeSession(raises=RuntimeError("网络不通"))
    gate = AIGate({"mode": "enforce", "base_url": "https://x/v1", "model": "m"},
                  session=session)
    result = gate.judge("你好")
    check("请求异常时返回 None（不是 False）", result is None, str(result))
    check("记下了失败原因", bool(gate.last_error), gate.last_error)
    check("失败计数 +1", gate.stats["failed"] == 1, str(gate.stats))

    session = FakeSession("garbage", status=500)
    gate = AIGate({"mode": "enforce", "base_url": "https://x/v1", "model": "m"},
                  session=session)
    result = gate.judge("你好")
    check("HTTP 500 时返回 None", result is None, str(result))
    check("错误里带上了状态码", "500" in gate.last_error, gate.last_error)

    session = FakeSession("我觉得还行")   # 认不出来的回答
    gate = AIGate({"mode": "enforce", "base_url": "https://x/v1", "model": "m"},
                  session=session)
    result = gate.judge("你好")
    check("看不懂的回答 → None（不当成不回）", result is None, str(result))

    print("\n[D2] 统计能反映判断结果")
    session = FakeSession("true")
    gate = AIGate({"mode": "enforce", "base_url": "https://x/v1", "model": "m"},
                  session=session)
    gate.judge("a")
    session.reply = "false"
    gate.judge("b")
    check("问了 2 次", gate.stats["asked"] == 2, str(gate.stats))
    check("该回 1 次", gate.stats["yes"] == 1, str(gate.stats))
    check("不回 1 次", gate.stats["no"] == 1, str(gate.stats))

    # ============ E. 边界
    print("\n[E] 边界情况")
    session = FakeSession("true")
    gate = AIGate({"mode": "enforce", "base_url": "https://x/v1", "model": "m"},
                  session=session)
    check("空消息直接判不回（不浪费时间请求）",
          gate.judge("") is False, "")
    check("空消息没有发起请求", len(session.calls) == 0, str(len(session.calls)))
    check("纯空白也算空消息", gate.judge("   ") is False, "")

    print("\n[E2] 状态接口")
    status = gate.status()
    for key in ("mode", "backend", "enabled", "usable", "on_error", "stats"):
        check("状态里有 %s" % key, key in status, str(sorted(status)))

    print("\n[E3] 热更新配置")
    gate = AIGate({"mode": "off"})
    check("初始没开", gate.enabled is False, "")
    gate.update_config({"mode": "observe", "base_url": "https://x/v1", "model": "m"})
    check("更新后打开了", gate.enabled is True, "")
    check("更新后可用", gate.usable() is True, "")

    # ============ F. 本地后端（不加载模型，只测分支）
    print("\n[F] 本地后端")
    gate = AIGate({"mode": "observe", "backend": "local",
                   "local_model": "/不存在的/model.pkl",
                   "local_config": "/不存在的/model.json"})
    check("本地后端模式识别正确", gate.backend == "local", gate.backend)
    check("模型文件不存在时不可用", gate.usable() is False, "")
    result = gate.judge("测试")
    check("模型加载不了时返回 None（按失败处理）", result is None, str(result))

    # ============ G. 关闭思考过程（reasoning_effort）
    # 小模型默认会先写一大段思考再回答。实测 qwen3.5:0.8b 不关思考时
    # 要生成 2371 个 token、耗时 65 秒 —— 门卫超时只有 10 秒，必失败。
    print("\n[G] 关闭思考过程")
    session = FakeSession("true")
    gate = AIGate({"mode": "enforce", "backend": "llm",
                   "base_url": "https://x/v1", "model": "m"},
                  session=session)
    gate.judge("测试")
    check("默认会带上 reasoning_effort=none",
          session.calls[0]["json"].get("reasoning_effort") == "none",
          str(session.calls[0]["json"].get("reasoning_effort")))

    session = FakeSession("true")
    gate = AIGate({"mode": "enforce", "backend": "llm",
                   "base_url": "https://x/v1", "model": "m",
                   "disable_thinking": False},
                  session=session)
    gate.judge("测试")
    check("关掉该选项时不带 reasoning_effort",
          "reasoning_effort" not in session.calls[0]["json"], "")

    print("\n[G2] 服务端不认这个字段时自动重试")
    class PickySession(FakeSession):
        """第一次返回 400，第二次（去掉字段后）成功。"""

        def post(self, url, **kwargs):
            self.calls.append({"url": url, **kwargs})
            field = kwargs.get("json", {}).get("reasoning_effort")
            if field is not None:
                return FakeResponse("bad request", status=400)
            return FakeResponse({"choices": [{"message": {"content": "true"}}]})

    session = PickySession()
    gate = AIGate({"mode": "enforce", "backend": "llm",
                   "base_url": "https://x/v1", "model": "m"},
                  session=session)
    result = gate.judge("测试")
    check("400 后去掉字段重试", len(session.calls) == 2, str(len(session.calls)))
    check("重试后拿到了结果", result is True, str(result))
    check("第二次请求里没有 reasoning_effort",
          "reasoning_effort" not in session.calls[1]["json"], "")

    print("\n[G3] 答案在 reasoning_content 里时也能读出来")
    class ReasoningSession(FakeSession):
        def post(self, url, **kwargs):
            self.calls.append({"url": url, **kwargs})
            return FakeResponse({"choices": [{
                "message": {"content": "", "reasoning_content": "结论：false"}}]})

    session = ReasoningSession()
    gate = AIGate({"mode": "enforce", "backend": "llm",
                   "base_url": "https://x/v1", "model": "m"},
                  session=session)
    result = gate.judge("测试")
    check("从 reasoning_content 里取到了答案", result is False, str(result))

    # ============ H. 门卫自己的限速与预算（审计 AIGATE-001）
    # 门卫在普通回复限速**之前**执行，所以普通限速管不住它 —— 必须单独设闸。
    print("\n[H] 门卫限速与预算")

    def make_gate(**extra):
        cfg = {"mode": "enforce", "backend": "llm",
               "base_url": "https://x/v1", "model": "m"}
        cfg.update(extra)
        session = FakeSession("true")
        return AIGate(cfg, session=session), session

    gate, session = make_gate(max_calls_per_minute=3)
    for _ in range(12):
        gate.judge("测试消息", scope="bot1:group:user")
    calls = len(session.calls)
    check("每分钟上限生效（≤3 次真实请求）", calls <= 3, f"实际 {calls} 次")
    check("超限被计数", gate.stats.get("throttled", 0) >= 9,
          str(gate.stats.get("throttled")))

    print("\n[H2] 超限不吞消息（返回 None = 按 on_error 处理）")
    gate, session = make_gate(max_calls_per_minute=1)
    gate.judge("第一条", scope="a")
    r = gate.judge("第二条", scope="a")
    check("超限时返回 None（不是 False）", r is None, str(r))
    check("确实没有发第二次请求", len(session.calls) == 1, str(len(session.calls)))

    print("\n[H3] 不同发送者互不影响")
    gate, session = make_gate(max_calls_per_minute=1)
    gate.judge("A 说的", scope="bot1:group:userA")
    gate.judge("B 说的", scope="bot1:group:userB")
    check("两个不同 scope 各算一次", len(session.calls) == 2, str(len(session.calls)))

    print("\n[H4] 每日预算是硬上限")
    gate, session = make_gate(max_calls_per_day=2)
    for i in range(6):
        gate.judge(f"消息{i}", scope=f"u{i}")   # 每次换 scope，绕过每分钟限制
    check("每天最多 2 次", len(session.calls) <= 2, str(len(session.calls)))

    print("\n[H5] 填 0 表示不限制")
    gate, session = make_gate(max_calls_per_minute=0, max_calls_per_hour=0,
                              max_calls_per_day=0)
    for _ in range(8):
        gate.judge("测试", scope="same")
    check("不限时全部放行", len(session.calls) == 8, str(len(session.calls)))

    print("\n[H6] observe 模式也要限速")
    gate, session = make_gate(max_calls_per_minute=2, mode="observe")
    for _ in range(8):
        gate.judge("测试", scope="same")
    check("observe 下同样受每分钟上限约束",
          len(session.calls) <= 2, str(len(session.calls)))

    print("\n[H7] 状态里能看到配额")
    gate, _ = make_gate(max_calls_per_minute=5, max_calls_per_hour=100,
                        max_calls_per_day=1000)
    st = gate.status()
    check("有 quota 字段", "quota" in st, "")
    q = st.get("quota") or {}
    check("quota 里有每分钟/每小时/每天",
          all(k in q for k in ("per_minute", "per_hour", "per_day")), str(q))
    check("quota 记录了今日已用", "used_today" in q, str(q))

    # ============ I. 本地后端：训练端与推理端的拼接必须一致
    # **这条很容易踩**：`train_gate.py` 与 `ai_gate.py` 各拼一次文本，
    # 任何一边改（顺序、条数、截断长度）都会让"训练时学的"和"推理时喂的"
    # 不是一回事 —— 准确率会悄悄掉，日志里看不出任何异常。
    # 真的出过一次：推理端多了个 `[::-1]`，只取 1 条上下文时看不出来，
    # 调成 2 条以上就会把上下文顺序弄反。
    print("\n[I] 本地后端：训练端与推理端的拼接一致")
    try:
        from tools import train_gate as _train_gate

        check("常数一致（上下文条数）",
              _train_gate.CONTEXT_LINES == LOCAL_CONTEXT_LINES,
              "%s vs %s" % (_train_gate.CONTEXT_LINES, LOCAL_CONTEXT_LINES))
        check("常数一致（每条截断字数）",
              _train_gate.CONTEXT_CHARS == LOCAL_CONTEXT_CHARS,
              "%s vs %s" % (_train_gate.CONTEXT_CHARS, LOCAL_CONTEXT_CHARS))

        def _infer_text(history, message, lines, chars):
            """按 `_judge_local` 的规则拼（与实现同构，参数化便于测多条）。"""
            parts = [message]
            ctxs = [c for c in (history or []) if c]
            if lines > 0:
                for h in ctxs[-lines:]:
                    parts.append(str(h)[:chars])
            return "\n".join(parts)

        _history = ["第一条", "第二条", "第三条"]
        for _lines in (0, 1, 2, 3):
            _t = _train_gate.build_text(
                {"context": _history, "message": "怎么办"},
                context_lines=_lines, context_chars=_train_gate.CONTEXT_CHARS)
            _i = _infer_text(_history, "怎么办", _lines, LOCAL_CONTEXT_CHARS)
            check("取 %d 条上下文时两边一致" % _lines, _t == _i,
                  "%r vs %r" % (_t, _i))

        check("空上下文时一致",
              _train_gate.build_text({"context": [], "message": "你好"}) ==
              _infer_text([], "你好", LOCAL_CONTEXT_LINES, LOCAL_CONTEXT_CHARS), "")
        check("上下文含空串时一致",
              _train_gate.build_text(
                  {"context": ["", "  ", "有效"], "message": "好"}) ==
              _infer_text(["", "  ", "有效"], "好",
                          LOCAL_CONTEXT_LINES, LOCAL_CONTEXT_CHARS), "")
    except ImportError as exc:
        check("能导入 tools/train_gate.py", False, str(exc))

    # ============ J. 返回值必须是 Python 的 bool，不能是 numpy 的
    # **为什么单独测这个**：调用方写的是 `if verdict is False:`，
    # 而 `np.False_ is False` 是 **False** —— numpy 的假值会被当成
    # "既不是真也不是假"，于是"不该回"的消息**根本拦不住**。
    # 用 `==` 测不出来（`np.False_ == False` 是 True），必须用 `is`。
    # 真实模型（纯 numpy 算点积）就会返回 `np.bool_`，这个坑真踩过。
    print("\n[J] 判断结果是 Python 原生 bool（不是 numpy 的）")
    try:
        import numpy as _np

        class _NumpyGate(AIGate):
            """本地后端返回 numpy 布尔，模拟真实模型的行为。"""

            def _judge_local(self, message, history):
                # 模拟 `prob >= threshold`：numpy float64 比较后得到 np.bool_
                return _np.float64(0.3) >= 0.5

        _g = _NumpyGate({"mode": "enforce", "backend": "local",
                         "local_model": "x", "local_config": "x"})
        _r = _g.judge("测试", [])
        check("返回值不是 None", _r is not None, str(_r))
        check("返回值的类型是内置 bool", type(_r) is bool, type(_r).__name__)
        check("`is False` 判定成立（调用方就是这么写的）", _r is False, repr(_r))

        class _NumpyGateTrue(AIGate):
            def _judge_local(self, message, history):
                return _np.float64(0.9) >= 0.5

        _g2 = _NumpyGateTrue({"mode": "enforce", "backend": "local",
                              "local_model": "x", "local_config": "x"})
        _r2 = _g2.judge("测试", [])
        check("真值时类型也是内置 bool", type(_r2) is bool, type(_r2).__name__)
        check("`is True` 判定成立", _r2 is True, repr(_r2))
    except ImportError:
        print("      （没装 numpy，跳过）")

    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
