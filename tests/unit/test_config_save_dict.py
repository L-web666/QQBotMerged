# -*- coding: utf-8 -*-
"""配置保存：dict 类型配置项（精确匹配回复 / 模糊匹配回复）不能丢。

**问题**：`apply_incoming` 先用 `schema.flatten(incoming)` 把提交的嵌套
配置拍平。`filters.exact_match_responses` 是 **dict 类型**的配置项
（键=关键词，值=回复），原来的 `flatten` 会把它继续递归成
`filters.exact_match_responses.你好` —— 不在 FIELDS 里，被当未知键静默跳过。
所以改完精确匹配回复点保存会提示「没有变化」，值根本没写进去。

`flatten` 改成：**FIELDS 里登记过的路径就当叶子，不再往下拆**。
"""
import copy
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


WORK = os.path.join(PROJECT, "data", "_selftest", "dict_save")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK, exist_ok=True)
CFG = os.path.join(WORK, "config.json")


def make_cm():
    """新建 ConfigManager 并放一个机器人，避免测试碰到真实 config。"""
    cm = ConfigManager(CFG)
    bots = [{"id": "bot1", "name": "A", "enabled": True}]
    cm._file_data["bots"] = copy.deepcopy(bots)
    cm.config.data["bots"] = copy.deepcopy(bots)
    cm.set_active_bot("bot1")
    cm.save()
    return cm


def main() -> int:
    print("=" * 70)
    print("  dict 类型配置项能正常保存")
    print("=" * 70)

    # ---- 1. flatten 不能再把 dict 字段拆开
    print("\n[1] flatten 把 FIELDS 里登记过的路径当叶子")
    flat = schema.flatten({"filters": {"exact_match_responses": {"你好": "你好呀"}}})
    check("精确匹配回复保持完整路径",
          "filters.exact_match_responses" in flat, str(flat))
    check("不再拆成 .关键词 子路径",
          "filters.exact_match_responses.你好" not in flat, str(flat))
    check("值就是原来的 dict",
          flat.get("filters.exact_match_responses") == {"你好": "你好呀"}, str(flat))

    # 对**所有** FIELDS 路径做一遍：把值构造成嵌套 dict 喂给 flatten，
    # 出来的键必须还是那条路径（防止以后再加 dict 字段又踩同一个坑）
    bad = []
    for path in schema.FIELDS:
        # 用 <path> 充当占位值；嵌套构造
        nested = {}
        node = nested
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = "X"
        out = schema.flatten(nested)
        if path not in out:
            bad.append(path)
    check("所有字段路径在 flatten 后都还在（%d 个）" % len(schema.FIELDS),
          not bad, str(bad[:5]))

    # ---- 2. 精确匹配回复：保存 → 报有变化 → 重读还在
    print("\n[2] 精确匹配回复：保存后能写进去")
    cm = make_cm()
    incoming = {"filters": {"exact_match_responses": {"你好": "你好呀"}}}
    _, _, changed = cm.apply_incoming(incoming, "bot1")
    check("changed 里报出了这个字段",
          any("filters.exact_match_responses" in c for c in changed), str(changed))
    got = cm.get_for_bot("bot1", "filters.exact_match_responses")
    check("内存里的值对了", got == {"你好": "你好呀"}, str(got))

    # 重新从磁盘读
    cm2 = ConfigManager(CFG)
    check("重新加载后值还在",
          cm2.get_for_bot("bot1", "filters.exact_match_responses") == {"你好": "你好呀"},
          str(cm2.get_for_bot("bot1", "filters.exact_match_responses")))

    # 再保存同样的值 → 应该真的「没有变化」
    _, _, changed_same = cm2.apply_incoming(incoming, "bot1")
    check("相同值再保存 -> changed 为空（这时才该提示没有变化）",
          changed_same == [], str(changed_same))

    # 改成新值 / 追加
    incoming2 = {"filters": {"exact_match_responses": {"你好": "你好呀", "再见": "拜拜"}}}
    _, _, changed2 = cm2.apply_incoming(incoming2, "bot1")
    check("追加/修改能检测到变化",
          any("filters.exact_match_responses" in c for c in changed2), str(changed2))

    # 清空
    _, _, changed3 = cm2.apply_incoming({"filters": {"exact_match_responses": {}}}, "bot1")
    check("清空 dict 也能检测到",
          any("filters.exact_match_responses" in c for c in changed3), str(changed3))
    check("清空后值是空 dict",
          cm2.get_for_bot("bot1", "filters.exact_match_responses") == {}, "")

    # ---- 3. 模糊匹配回复（同一类型）也要正常
    print("\n[3] 模糊匹配回复同样能保存")
    cm3 = make_cm()
    _, _, changed4 = cm3.apply_incoming(
        {"filters": {"fuzzy_match_responses": {"天气": "今天不错"}}}, "bot1")
    check("模糊匹配回复报出变化",
          any("filters.fuzzy_match_responses" in c for c in changed4), str(changed4))
    check("模糊匹配回复写进去了",
          cm3.get_for_bot("bot1", "filters.fuzzy_match_responses") == {"天气": "今天不错"}, "")

    # ---- 4. 主题 ui.theme 能正常保存（顶部主题按钮也走这个字段）
    print("\n[4] ui.theme 保存")
    cm4 = make_cm()
    _, _, changed5 = cm4.apply_incoming({"ui": {"theme": "light"}}, "bot1")
    check("ui.theme 报出变化", changed5 == ["ui.theme"], str(changed5))
    check("ui.theme 写进去了", cm4.get_path("ui.theme") == "light",
          str(cm4.get_path("ui.theme")))
    _, _, changed6 = cm4.apply_incoming({"ui": {"theme": "light"}}, "bot1")
    check("相同主题不报变化", changed6 == [], str(changed6))

    # ---- 5. payload 里能读到保存后的值（前端重新加载能显示）
    print("\n[5] payload 里能读到保存后的值")
    cm5 = make_cm()
    cm5.apply_incoming({"filters": {"exact_match_responses": {"在吗": "在的"}}}, "bot1")
    payload = cm5.payload()
    bot_cfg = (payload.get("bot_config") or {}).get("filters") or {}
    check("payload.bot_config 带出精确匹配回复",
          bot_cfg.get("exact_match_responses") == {"在吗": "在的"},
          str(bot_cfg.get("exact_match_responses")))

    # ---- 6. 全字段扫描：每个配置项改一下都应被检测到变化
    # 这是为了确认「没有别的字段也像 dict 那样保存了却没反应」。
    print("\n[6] 全字段扫描：每个配置项改一下都能被检测到")
    cm6 = make_cm()

    def current_value(path):
        if schema.is_per_bot(path):
            return cm6.get_for_bot("bot1", path)
        return cm6.get_path(path)

    def next_value(meta, current):
        t = meta.get("type")
        if t == "bool":
            return not bool(current)
        if t == "enum":
            for opt in (meta.get("options") or []):
                val = opt[0] if isinstance(opt, (list, tuple)) else opt
                if val != current:
                    return val
            return current
        if t in ("int", "float"):
            low, high = meta.get("min"), meta.get("max")
            base = current if isinstance(current, (int, float)) else (0 if t == "int" else 0.0)
            cand = base + (1 if t == "int" else 1.0)
            if high is not None and cand > high:
                cand = base - (1 if t == "int" else 1.0)
            if low is not None and cand < low:
                cand = low
            if cand == current:
                if high is not None and high != current:
                    cand = high
                elif low is not None and low != current:
                    cand = low
            return cand
        if t == "list":
            return ["__x__"]
        if t == "dict":
            return {"__k__": "__v__"}
        if t == "secret":
            return "secret-x"
        return "__changed__"

    def build_incoming(path, value):
        node = {}
        cur = node
        parts = path.split(".")
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value
        return node

    undetected = []
    scanned = 0
    skipped = []
    for path in schema.FIELDS:
        if path == "bots":
            skipped.append(path)
            continue
        meta = schema.FIELDS[path]
        current = current_value(path)
        new_val = next_value(meta, current)
        if new_val == current:
            skipped.append(path)
            continue
        _, _, changed7 = cm6.apply_incoming(build_incoming(path, new_val), "bot1")
        scanned += 1
        if not any(c == path or c.startswith(path + "（") for c in changed7):
            undetected.append((path, meta.get("type"), str(changed7)[:80]))
    check("所有配置项改一下都能检测到变化（扫描 %d 项，跳过 %d 项）" % (scanned, len(skipped)),
          not undetected, str(undetected[:5]))

    shutil.rmtree(WORK, ignore_errors=True)
    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
