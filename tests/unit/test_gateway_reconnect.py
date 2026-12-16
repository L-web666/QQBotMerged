# -*- coding: utf-8 -*-
"""网关重连节奏：服务端要求重连（op 7）时不该等退避。

**问题**：原来无论哪种断开都走同一段退避等待。平台发 RECONNECT 的语义是
「你现在就换条线路重连」，客户端干等 5~30 秒只会把断线窗口拉长 ——
平台侧已经把你踢下线，这段时间的消息可能丢。

改法：`_handle_frame` 见到 op 7 时记一个标志，主循环看到后**跳过 sleep 立刻重连**，
并把退避基数复位（否则一次服务端重连会把后续退避顶到上限）。

**怎么测**：记录「建了连接」和「sleep 了」的先后顺序。
关键断言是「下次建连接之前没有 sleep」，而不是「全程没 sleep」——
循环会跑很多轮，后面的轮次本来就该退避。
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
sys.path.insert(0, PROJECT)

from core.gateway import QQGateway   # noqa: E402


PASSED = []
FAILED = []


def check(name, passed, detail=""):
    if passed:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


class FakeAPI:
    configured = True
    ws_gateway = "ws://fake"
    last_error = ""

    def get_access_token(self):
        return "fake-token"


def make_env():
    """返回 (事件序列, 替换用的 FakeWS 工厂, 恢复函数)。"""
    events = []

    class FakeWS:
        def __init__(self, url, **kwargs):
            events.append("connect")

        def run_forever(self):
            return None

        def close(self):
            pass

        def send(self, text):
            pass

    return events, FakeWS


def main() -> int:
    print("=" * 70)
    print("  服务端要求重连（op 7）不该等退避")
    print("=" * 70)

    import core.gateway as gateway_module

    real_ws = gateway_module.websocket.WebSocketApp
    real_sleep = gateway_module.time.sleep

    # ---------------------------------------------------------------- 1
    print("\n[1] 收到 op 7 会置位标志、要求恢复会话、关闭连接")
    g = QQGateway("bot1", FakeAPI())
    check("初始为 False", g._server_requested_reconnect is False)

    g.session_id = "sess-1"
    closed = []

    class FakeCloseWS:
        def close(self):
            closed.append(True)

    g._handle_frame(FakeCloseWS(), {"op": 7})
    check("标志被置位", g._server_requested_reconnect is True)
    check("要求恢复会话", g._should_resume is True)
    check("关闭了当前连接", closed == [True])

    # ---------------------------------------------------------------- 2
    print("\n[2] 主循环：置位后的下一次连接之前**没有** sleep")
    events, FakeWS = make_env()
    gateway_module.websocket.WebSocketApp = FakeWS
    holder = {}

    def fake_sleep(seconds):
        events.append(("sleep", seconds))
        # 第一次 sleep 就停，避免死循环
        holder["g"]._running = False

    gateway_module.time.sleep = fake_sleep
    try:
        g2 = QQGateway("bot2", FakeAPI(), reconnect_interval=5.0,
                       max_reconnect_interval=30.0)
        holder["g"] = g2
        g2._running = True
        g2._server_requested_reconnect = True
        g2.session_id = "sess-2"
        g2._run_loop()
    finally:
        gateway_module.websocket.WebSocketApp = real_ws
        gateway_module.time.sleep = real_sleep

    # 事件序列应为 connect, connect, sleep(5.0), ...
    idx_first_sleep = next((i for i, e in enumerate(events)
                            if isinstance(e, tuple)), len(events))
    connects_before_sleep = [e for e in events[:idx_first_sleep] if e == "connect"]
    check("第一次 sleep 之前建了 ≥2 次连接（第 2 次是立即重连）",
          len(connects_before_sleep) >= 2, f"events={events[:6]}")
    check("中间没有先 sleep 再重连",
          events[:2] == ["connect", "connect"], f"events={events[:4]}")
    check("标志用完后被复位", g2._server_requested_reconnect is False)
    check("普通退避仍在 sleep 里继续跑",
          any(isinstance(e, tuple) for e in events), f"events={events[:6]}")

    # ---------------------------------------------------------------- 3
    print("\n[3] 普通断开仍然走退避（没被改坏）")
    events2, FakeWS2 = make_env()
    gateway_module.websocket.WebSocketApp = FakeWS2
    gateway_module.time.sleep = lambda s: (events2.append(("sleep", s)),
                                           setattr(holder["g3"], "_running", False))
    try:
        g3 = QQGateway("bot3", FakeAPI(), reconnect_interval=5.0,
                       max_reconnect_interval=30.0)
        holder["g3"] = g3
        g3._running = True
        g3._server_requested_reconnect = False
        g3.session_id = "sess-3"
        g3._run_loop()
    finally:
        gateway_module.websocket.WebSocketApp = real_ws
        gateway_module.time.sleep = real_sleep

    check("普通断开时先 sleep 再重连",
          events2[:2] == ["connect", ("sleep", 5.0)], f"events={events2[:4]}")
    check("第一次 sleep 用的是 reconnect_interval",
          ("sleep", 5.0) in events2, f"events={events2[:4]}")

    # ---------------------------------------------------------------- 4
    print("\n[4] 退避基数被复位：服务端重连不让后续退避越涨越高")
    events3, FakeWS3 = make_env()
    gateway_module.websocket.WebSocketApp = FakeWS3

    def sleep3(seconds):
        events3.append(("sleep", seconds))
        # 让循环跑两轮后停
        if sum(1 for e in events3 if isinstance(e, tuple)) >= 1:
            holder["g4"]._running = False

    gateway_module.time.sleep = sleep3
    try:
        g4 = QQGateway("bot4", FakeAPI(), reconnect_interval=5.0,
                       max_reconnect_interval=30.0)
        holder["g4"] = g4
        g4._running = True
        g4._server_requested_reconnect = True
        g4._run_loop()
    finally:
        gateway_module.websocket.WebSocketApp = real_ws
        gateway_module.time.sleep = real_sleep

    # 第一次 sleep 应是 5.0（复位的值），而不是被顶高的 7.5/11/...
    first_sleep = next((e[1] for e in events3 if isinstance(e, tuple)), None)
    check("服务端重连后第一次退避回到 reconnect_interval（5.0）",
          first_sleep == 5.0, f"first_sleep={first_sleep} events={events3[:6]}")

    # ---------------------------------------------------------------- 5
    print("\n[5] stop() 会清掉标志（避免下次启动误判）")
    g5 = QQGateway("bot5", FakeAPI())
    g5._server_requested_reconnect = True
    g5.stop()
    check("stop 后标志复位", g5._server_requested_reconnect is False)

    # ---------------------------------------------------------------- 6
    print("\n[6] 连上过（收到 READY）→ 退避基数复位")
    g6 = QQGateway("bot6", FakeAPI())
    g6._backoff_reset_pending = False
    g6._handle_dispatch({"t": "READY", "s": 1,
                         "d": {"session_id": "sess-6"}})
    check("READY 之后标记「该复位退避」", g6._backoff_reset_pending is True)

    # 跑一轮：run_forever 返回后应看到退避被复位成 reconnect_interval，
    # 随后 sleep 用它而不是之前涨上去的值
    events6, FakeWS6 = make_env()
    gateway_module.websocket.WebSocketApp = FakeWS6
    gateway_module.time.sleep = lambda s: (
        events6.append(("sleep", s)), setattr(holder["g6"], "_running", False))
    try:
        g6b = QQGateway("bot6", FakeAPI(), reconnect_interval=5.0,
                        max_reconnect_interval=30.0)
        holder["g6"] = g6b
        g6b._running = True
        # 模拟「上一次把退避顶高了、这次连上过」
        g6b._backoff_reset_pending = True
        g6b._run_loop()
    finally:
        gateway_module.websocket.WebSocketApp = real_ws
        gateway_module.time.sleep = real_sleep

    first_sleep6 = next((e[1] for e in events6 if isinstance(e, tuple)), None)
    check("READY 之后第一次退避回到 reconnect_interval（5.0）",
          first_sleep6 == 5.0, f"first_sleep={first_sleep6} events={events6[:4]}")
    check("复位标记被消费掉", holder["g6"]._backoff_reset_pending is False)

    # ---------------------------------------------------------------- 7
    print("\n[7] op 9（会话无效）也立刻重连")
    g9 = QQGateway("bot9", FakeAPI())
    g9.session_id = "sess-9"
    closed9 = []

    class FakeCloseWS9:
        def close(self):
            closed9.append(True)

    g9._handle_frame(FakeCloseWS9(), {"op": 9, "d": False})
    check("op 9 d=false 置位立即重连", g9._server_requested_reconnect is True)
    check("op 9 会清掉 session（要重新 identify）", g9.session_id is None)
    check("op 9 关闭了连接", closed9 == [True])

    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
