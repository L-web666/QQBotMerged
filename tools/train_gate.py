# -*- coding: utf-8 -*-
"""训练「这条消息该不该回」的判断器。

**思路**（为什么这么做）：
  · 不要微调 bge —— 你只需要一个「向量 → 是/否」的分类器，
    用逻辑回归在这 512 维向量上训，几秒完成，CPU 就行，GTX 1050 也够；
  · bge 保持**冻结**（不训练它），这样通用语义能力全保留；
  · 产物只有**一个 JSON 文件**（几十 KB），可以公开分发。

**为什么是 JSON 而不是 pickle**：
  pickle 反序列化会**执行文件里的任意代码** —— 加载别人给的 `.pkl`
  就等于运行对方的程序。而门卫模型的典型用法恰恰是"从网上下一个训好的"。
  所以现在把权重直接写进 JSON：`coef` 是一维浮点数组，`intercept` 是一个数，
  读到的最多是一串数字，**不可能执行代码**。

**产出的文件**（只有一个）：
  gate.json —— 模型权重 + 基座模型名 + 维度 + 阈值 + 指标 + 预处理规则

**重要：训练数据必须**先**脱敏**（用 tools/anonymize.py），
拿到 <USER_1> / <PATH> 这种占位符之后再喂进来。
否则模型会学到"锋跃"这类专有名词的语义，虽然权重里看不出原文，
但别人拿同一个名字去试探时能测出来（成员推断）。

用法：

    # 1. 先脱敏
    python tools/anonymize.py raw.jsonl -o clean.jsonl

    # 2. 人工标注 should_reply（true / false）

    # 3. 训练
    python tools/train_gate.py clean.jsonl -o gate

    # 4. 看看结果
    python tools/train_gate.py clean.jsonl --dry-run
"""

import argparse
import json
import os
import sys

# 默认基座：bge-base-zh-v1.5（102M 参数 / 409 MB / 768 维）
#
# 为什么用 base 而不是 small（24M / 96 MB / 512 维）：
#   base 在中文语义上更准，判断"这句话该不该接"这种需要读懂语境的任务，
#   向量质量直接决定上限 —— 逻辑回归只是接在后面的薄薄一层，基座弱了它救不回来。
#
# 代价（要心里有数）：
#   · 模型大 4 倍，首次下载 ~400 MB（国内要配 HF_ENDPOINT=https://hf-mirror.com）；
#   · 每次判断多花一点时间（CPU 上 base 大约是 small 的 2.5 倍）；
#   · 内存占用 ~500 MB（懒加载，没开回复门卫不会占）。
#   这些在"每条群消息多一次判断"的场景下可以接受。
#
# 想换回轻量的：--base-model BAAI/bge-small-zh-v1.5
# **但训练与推理必须用同一个基座**，否则向量维度对不上（768 vs 512），模型直接不可用。
DEFAULT_BASE_MODEL = "BAAI/bge-base-zh-v1.5"
MIN_SAMPLES = 30          # 少于这个数不建议训（会过拟合）

# 拼文本时用几条上下文、每条最多多少字（见 `build_text` 的实测数据）。
# **训练与推理必须用同一组值** —— `core/ai_gate.py` 的
# `LOCAL_CONTEXT_LINES` / `LOCAL_CONTEXT_CHARS` 是同一组数字，改这里要同步改那里。
CONTEXT_LINES = 1
CONTEXT_CHARS = 20


# ---------------------------------------------------------------- 读数据
def load_samples(path):
    """读 JSONL；只保留标了 should_reply 的。

    每条记录可以带一个可选的 `weight` 字段（正数，默认 1.0），
    用来表达"这条样本有多可信 / 多重要"（见 `sample_weight_for()`）。
    没有这个字段时行为与以前完全一致。
    """
    rows = []
    skipped = {"not_json": 0, "no_label": 0, "empty": 0}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                skipped["not_json"] += 1
                continue
            label = item.get("should_reply")
            if label is None:
                skipped["no_label"] += 1
                continue
            text = build_text(item)
            if not text:
                skipped["empty"] += 1
                continue
            rows.append({"text": text, "label": 1 if label else 0,
                         "weight": _weight_of(item),
                         "group": str(item.get("group") or item.get("conv_key") or "")})
    return rows, skipped


def _weight_of(item):
    """读一条记录的可选权重。缺省 / 非法 / 非正数 → 1.0（即老行为）。"""
    try:
        value = float(item.get("weight", 1.0))
    except (TypeError, ValueError):
        return 1.0
    return value if value > 0 else 1.0


# ---------------------------------------------------------------- 样本权重
# **为什么需要这个**：`class_weight="balanced"` 只平衡「该回 / 不该回」**两类**，
# 但样本之间的**可信度**并不一样。已知的两种情况：
#   · 群里只有 1 个人和机器人 —— 那实际上是私聊，几乎每条都该回，
#     这类样本会把模型往"一律该回"上带，应该降权；
#   · 没人工确认、只是规则/自动标注的样本，可信度低于人手工标过的。
# 规则集中写在这里，造数据的脚本和训练共用一份，免得各写一套慢慢跑偏。
WEIGHT_SINGLE_HUMAN_GROUP = 0.5   # 群内只有 1 个会说话的人类 → ×0.5
WEIGHT_AUTO_LABELED = 0.8         # 规则/自动标注、未人工确认 → ×0.8


def sample_weight_for(single_human_group=False, auto_labeled=False):
    """按上面的规则算单条样本的权重。

    两个标记都为 False 时返回 1.0（普通样本，等同于不设权重）。
    要加新规则就改这里 + 上面的常量，别在调用方就地写魔数。
    """
    weight = 1.0
    if single_human_group:
        weight *= WEIGHT_SINGLE_HUMAN_GROUP
    if auto_labeled:
        weight *= WEIGHT_AUTO_LABELED
    return weight


def build_text(item, context_chars=CONTEXT_CHARS, context_lines=CONTEXT_LINES):
    """把「当前消息 + 上下文」拼成一段给 bge 编码的文本。

    **为什么把消息放最前面、而且只留很短的上下文**（2026-12-07 实测结论）：
      这条消息本身通常只有 10 个字，而 3 条上下文里有「✅ 签到成功！……」
      「🎰 消耗 10 分抽奖……」这类五六十字的模板。bge 会把整段当一句话编码，
      上下文一长，向量就主要在描述"上一个人在聊什么"，分类器于是学成
      「这个话题要不要接」而不是「这句话要不要回」。

      在真实数据上实测（整群留出，见下方数据），上下文越长越差：

          只有消息本身                84.7%
          消息 + 最近 1 条上下文 10 字   77.5%
          消息 + 最近 1 条上下文 20 字   76.6%
          消息 + 全部 3 条上下文 20 字   54.1%   ← 比"全判该回"的 56.8% 还差
          原来那样（上下文全量）         53.2%

      所以现在：**消息放最前面**（bge 对开头的注意力更强），
      上下文只保留**最新 1 条**并截到 `CONTEXT_CHARS` 字，
      让「怎么办」「对」这类脱离语境判不了的消息还能看到上一个人在说什么，
      同时不让签到模板把消息淹掉。

    `context_chars=0` 或 `context_lines=0` 可以关掉上下文（老行为见 git 历史）。
    推理端 `core/ai_gate.py` 的 `_judge_local` 用同样的方式拼，**两边必须一致**。
    """
    message = item.get("message") or ""
    parts = []
    if isinstance(message, str) and message.strip():
        parts.append(message.strip())

    if context_lines > 0:
        ctxs = [c.strip() for c in (item.get("context") or [])
                if isinstance(c, str) and c.strip()]
        for ctx in ctxs[-context_lines:]:
            if context_chars and len(ctx) > context_chars:
                ctx = ctx[:context_chars]
            parts.append(ctx)
    return "\n".join(parts)


# ---------------------------------------------------------------- 编码
def encode_texts(texts, model_name, progress=None):
    """用 bge 把文本编码成向量。返回 numpy 数组。"""
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        print("缺少 sentence-transformers。请先装：", file=sys.stderr)
        print("    pip install sentence-transformers", file=sys.stderr)
        print("（它会把 torch 一起装，CPU 版约 200MB）", file=sys.stderr)
        raise SystemExit(2)

    if progress:
        progress("加载基座模型：%s" % model_name)
    model = SentenceTransformer(model_name)

    if progress:
        progress("编码 %d 条样本 …" % len(texts))
    vectors = model.encode(texts, normalize_embeddings=True,
                           show_progress_bar=False, batch_size=32)
    return vectors


# ---------------------------------------------------------------- 训练
def train(vectors, labels, weights=None, test_size=0.25, seed=42):
    """训逻辑回归并做交叉验证 + 留出集评估。

    `weights`：每条样本的权重（可选）。不传 = 全部 1.0 = 老行为。
    **注意交叉验证的 5 折不按群切分**，所以它偏乐观；真正该看的是
    `holdout`（尤其是 `group_holdout`，按会话切分的那份）。
    """
    try:
        import numpy as np
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import GroupKFold, cross_val_score, train_test_split
        from sklearn.metrics import (accuracy_score, precision_score,
                                     recall_score, f1_score, confusion_matrix)
    except ImportError:
        print("缺少 scikit-learn / numpy。请先装：", file=sys.stderr)
        print("    pip install scikit-learn numpy", file=sys.stderr)
        raise SystemExit(2)

    X = np.asarray(vectors)
    y = np.asarray(labels)
    sw = None if weights is None else np.asarray(weights, dtype=float)

    n_pos = int(y.sum())
    n_neg = len(y) - n_pos

    # 样本太少时不做交叉验证（意义不大）
    def _fit(X_, y_, w_=None):
        clf = LogisticRegression(max_iter=2000, class_weight="balanced")
        clf.fit(X_, y_, sample_weight=w_)
        return clf

    clf = _fit(X, y, sw)

    result = {
        "samples": len(y),
        "positive": n_pos,
        "negative": n_neg,
    }
    if sw is not None:
        result["weighted"] = {
            "min": float(sw.min()), "max": float(sw.max()),
            "mean": float(sw.mean()), "sum": float(sw.sum()),
            "below_one": int((sw < 1.0).sum()),
        }

    # ---- 交叉验证（反映真实水平，比训练集准确率高）
    if len(y) >= MIN_SAMPLES and n_pos >= 5 and n_neg >= 5:
        folds = min(5, min(n_pos, n_neg))
        try:
            scores = cross_val_score(_fit(X, y, sw), X, y,
                                     params={"sample_weight": sw},
                                     cv=folds, scoring="accuracy")
            result["cv_folds"] = folds
            result["cv_accuracy"] = float(scores.mean())
            result["cv_std"] = float(scores.std())
        except Exception as exc:
            # 老版本 sklearn 不支持 params= 传样本权重时，退回不带权重的 CV
            try:
                scores = cross_val_score(_fit(X, y), X, y, cv=folds,
                                         scoring="accuracy")
                result["cv_folds"] = folds
                result["cv_accuracy"] = float(scores.mean())
                result["cv_std"] = float(scores.std())
                result["cv_note"] = "交叉验证未使用样本权重"
            except Exception:
                result["cv_error"] = str(exc)

    # ---- 留出集（真正没见过的数据）
    if len(y) >= MIN_SAMPLES and n_pos >= 3 and n_neg >= 3:
        try:
            X_tr, X_te, y_tr, y_te, w_tr, _ = train_test_split(
                X, y, sw if sw is not None else np.ones(len(y)),
                test_size=test_size, random_state=seed, stratify=y)
            probe = _fit(X_tr, y_tr, w_tr)
            pred = probe.predict(X_te)
            result["holdout"] = {
                "test_samples": int(len(y_te)),
                "accuracy": float(accuracy_score(y_te, pred)),
                "precision": float(precision_score(y_te, pred, zero_division=0)),
                "recall": float(recall_score(y_te, pred, zero_division=0)),
                "f1": float(f1_score(y_te, pred, zero_division=0)),
                "confusion": confusion_matrix(y_te, pred).tolist(),
            }
        except Exception as exc:
            result["holdout_error"] = str(exc)

    return clf, result


def group_holdout(vectors, labels, groups, seed=42, weights=None, fraction=0.25):
    """**按会话（群）整组切分**的留出评估 —— 这才是可信的性能估计。

    为什么需要：同一个群里的对话高度相似（复读、互相接话、同一段话题），
    随机切分会让测试集里混进训练集"看过"的句子，准确率虚高。
    整群留出 = 模型真的没见过那个群，更接近线上第一次遇到新群的处境。

    返回 dict；组太少或某一边没样本时返回 None。
    """
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                                 precision_score, recall_score)

    X = np.asarray(vectors)
    y = np.asarray(labels)
    g = np.asarray(groups)
    w = None if weights is None else np.asarray(weights, dtype=float)

    uniq = sorted(set(g.tolist()))
    if len(uniq) < 2:
        return None
    # 用固定种子抽若干个群当测试集，取样本量最接近 fraction 的那个组合
    best = None
    rng = np.random.RandomState(seed)
    for _ in range(200):
        pick = [u for u in uniq if rng.rand() < fraction]
        if not pick or len(pick) == len(uniq):
            continue
        mask = np.isin(g, pick)
        if mask.sum() < 3 or (~mask).sum() < 3:
            continue
        if len(set(y[mask].tolist())) < 2:
            continue
        size_gap = abs(mask.mean() - fraction)
        if best is None or size_gap < best[0]:
            best = (size_gap, pick)
    if best is None:
        return None
    pick = best[1]
    mask = np.isin(g, pick)
    clf = LogisticRegression(max_iter=2000, class_weight="balanced")
    clf.fit(X[~mask], y[~mask], sample_weight=None if w is None else w[~mask])
    pred = clf.predict(X[mask])
    return {
        "test_groups": [str(p) for p in pick],
        "test_samples": int(mask.sum()),
        "train_samples": int((~mask).sum()),
        "accuracy": float(accuracy_score(y[mask], pred)),
        "precision": float(precision_score(y[mask], pred, zero_division=0)),
        "recall": float(recall_score(y[mask], pred, zero_division=0)),
        "f1": float(f1_score(y[mask], pred, zero_division=0)),
        "confusion": confusion_matrix(y[mask], pred).tolist(),
    }


# ---------------------------------------------------------------- 评估报告
def print_report(result, save_path=""):
    print()
    print("=" * 70)
    print("  训练结果")
    print("=" * 70)
    print("  样本总数    %d" % result["samples"])
    print("  该回的      %d" % result["positive"])
    print("  不该回的    %d" % result["negative"])

    if result["samples"] < MIN_SAMPLES:
        print()
        print("  ⚠️ 样本量偏少（建议 %d 条以上）。这次训出来的模型只能当" % MIN_SAMPLES)
        print("     流程验证用，别指望准确率。")

    if "cv_accuracy" in result:
        print()
        print("  交叉验证准确率  %.1f%%  (±%.1f%%，%d 折)"
              % (result["cv_accuracy"] * 100, result["cv_std"] * 100,
                 result["cv_folds"]))
        print("     （随机切分的 5 折 —— 同一个群的句子会同时出现在训练和验证里，")
        print("       所以这个数字**偏乐观**，别拿它对外报。）")
        if result["cv_accuracy"] < 0.75:
            print("     ⚠️ 偏低。多半是数据问题，不是模型问题：")
            print("        · 标注前后不一致（同样的句子标了不同结果）")
            print("        · 样本太单一")
            print("        · 正负样本严重不平衡")

    if "weighted" in result:
        w = result["weighted"]
        print()
        print("  样本权重  %.2f ~ %.2f（均值 %.2f，合计 %.1f；%d 条被降权）"
              % (w["min"], w["max"], w["mean"], w["sum"], w["below_one"]))

    for key, title in (("group_holdout", "整群留出（**最可信**，模型真的没见过这个群）"),
                       ("holdout", "随机留出（偏乐观，仅供参考）")):
        h = result.get(key)
        if not h:
            continue
        print()
        print("  %s：%d 条 / %d 条" % (title, h.get("test_samples", 0),
                                       h.get("train_samples", 0))
              if "train_samples" in h else
              "  %s：%d 条" % (title, h["test_samples"]))
        print("    准确率 %.1f%%   精确率 %.1f%%   召回率 %.1f%%   F1 %.1f%%"
              % (h["accuracy"] * 100, h["precision"] * 100,
                 h["recall"] * 100, h["f1"] * 100))
        try:
            tn, fp, fn, tp = h["confusion"][0][0], h["confusion"][0][1], \
                             h["confusion"][1][0], h["confusion"][1][1]
            print("    混淆矩阵：真实要回 %d（判对 %d）· 真实不回 %d（判对 %d）"
                  % (tp + fn, tp, tn + fp, tn))
            print("    误判：该回没回 %d 次 · 不该回却回了 %d 次" % (fn, fp))
            if fn > fp:
                print("    ⚠️ 「该回没回」更多 —— 实际上线会把机器人弄得像坏了，")
                print("       建议降低阈值（把 threshold 调小一点）")
        except Exception:
            pass

    for key in ("cv_error", "holdout_error", "group_holdout_error"):
        if key in result:
            print()
            print("  %s: %s" % (key, result[key]))

    if save_path:
        print()
        print("  已保存：")
        print("    %s.json  模型权重 + 配置 + 指标（可公开分发）" % save_path)
        print("    **只有一个文件**：权重是 JSON 里的普通数字，不含可执行内容。")


# ---------------------------------------------------------------- 转换旧模型
def convert_pickle(pkl_path: str, output: str) -> int:
    """把旧版 `.pkl` 里的系数搬进安全的 `.json`。

    **这个方法本身需要加载 pickle**，所以它是个**离线手动操作** ——
    由用户自己在他的机器上对**他自己训练的文件**跑一次。
    程序运行时（`core/ai_gate.py`）永远不碰 pickle。

    这里会明确提醒用户：只对自己训练的文件用。
    """
    import datetime
    import json as _json
    import pickle

    if not os.path.isfile(pkl_path):
        print("找不到文件：%s" % pkl_path, file=sys.stderr)
        return 2

    print("=" * 70)
    print("  转换旧模型：%s" % pkl_path)
    print("=" * 70)
    print()
    print("  ⚠️  这一步会**加载 pickle**，等于执行该文件里的代码。")
    print("      只对**你自己训练出来的**文件用这个方法，")
    print("      不要拿它去转换从网上下载的、来源不明的 .pkl。")
    print()

    with open(pkl_path, "rb") as fh:
        clf = pickle.load(fh)

    # 旧的 .json 配置文件（同名，带基座模型名和维度）
    sidecar = os.path.splitext(pkl_path)[0] + ".json"
    config = {}
    if os.path.isfile(sidecar):
        with open(sidecar, "r", encoding="utf-8") as fh:
            config = _json.load(fh)
        print("  已读到同目录的配置：%s" % os.path.basename(sidecar))
    else:
        print("  ⚠️ 没找到同名 .json 配置，基座模型名需要你手动补")

    coef = [float(x) for x in clf.coef_.ravel()]
    intercept = float(clf.intercept_.ravel()[0])

    config.update({
        "format_version": 2,
        "coef": coef,
        "intercept": intercept,
        "dim": len(coef),
        "converted_from": os.path.basename(pkl_path),
        "converted_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "note": ("从旧版 .pkl 转换而来。权重是普通数字，不含可执行内容。"
                 "建议核对 metrics 是否与旧模型一致。"),
    })

    out_path = output + ".json"
    with open(out_path, "w", encoding="utf-8") as fh:
        _json.dump(config, fh, ensure_ascii=False, indent=2)

    print()
    print("  已转换：%s" % out_path)
    print("    维度：%d" % len(coef))
    print("    基座：%s" % config.get("base_model", "（未知，请手动补）"))
    print()
    print("  接下来：")
    print("    设置 → 回复门卫 → 判断方式 = 本地小模型")
    print("    本地模型文件 / 配置 都填：%s" % out_path)
    print()
    print("  原 .pkl 可以删了 —— 程序不会再加载它。")
    return 0


# ---------------------------------------------------------------- 主流程
def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="train_gate",
        description="训练「这条消息该不该回」的判断器（bge 冻结 + 逻辑回归）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python tools/train_gate.py clean.jsonl -o gate\n"
            "  python tools/train_gate.py clean.jsonl --dry-run\n"
            "  python tools/train_gate.py --convert 旧模型.pkl\n"
            "\n"
            "**训练数据必须先脱敏**（tools/anonymize.py），否则模型会学到真实昵称。\n"
        ))
    parser.add_argument("input", nargs="?", help="脱敏并标注好的 JSONL")
    parser.add_argument("-o", "--output", default="gate",
                        help="输出前缀（会生成 <前缀>.json）")
    parser.add_argument("--base-model", default=DEFAULT_BASE_MODEL,
                        help="基座向量模型（默认 %s）" % DEFAULT_BASE_MODEL)
    parser.add_argument("--dry-run", action="store_true",
                        help="只统计样本，不训练（检查数据质量用）")
    parser.add_argument("--allow-few", action="store_true",
                        help="样本少于 %d 条时也照样训练" % MIN_SAMPLES)
    parser.add_argument("--convert", metavar="旧.pkl",
                        help="把旧版的 .pkl 模型转换成安全的 .json（不重新训练）")
    args = parser.parse_args(argv)

    # ---- 转换模式：只把旧 .pkl 里的系数搬进 JSON，不训练
    if args.convert:
        return convert_pickle(args.convert, args.output)

    if not args.input:
        print("需要输入文件（或者用 --convert 转换旧模型）", file=sys.stderr)
        return 2

    if not os.path.isfile(args.input):
        print("找不到输入文件：%s" % args.input, file=sys.stderr)
        return 2

    rows, skipped = load_samples(args.input)
    print("=" * 70)
    print("  读取样本：%s" % args.input)
    print("=" * 70)
    print("  可用样本：%d 条" % len(rows))
    if skipped["no_label"]:
        print("  未标注：  %d 条（should_reply 是 null，跳过）" % skipped["no_label"])
    if skipped["not_json"]:
        print("  格式错误：%d 行" % skipped["not_json"])
    if skipped["empty"]:
        print("  空内容：  %d 条" % skipped["empty"])

    if not rows:
        print()
        print("没有可用样本。每条记录需要有 should_reply: true/false。")
        return 1

    n_pos = sum(1 for r in rows if r["label"] == 1)
    n_neg = len(rows) - n_pos
    print()
    print("  该回：  %d 条" % n_pos)
    print("  不该回：%d 条" % n_neg)
    if n_pos == 0 or n_neg == 0:
        print()
        print("只有一种标签，没法训练。需要同时有 true 和 false 的样本。")
        return 1

    if args.dry_run:
        print()
        print("  （--dry-run：只统计，不训练）")
        print()
        print("  样本示例：")
        for row in rows[:3]:
            print("    [%s] %s" % ("该回" if row["label"] else "不回",
                                   row["text"].replace("\n", " ⏎ ")[:70]))
        return 0

    if len(rows) < MIN_SAMPLES and not args.allow_few:
        print()
        print("样本只有 %d 条，少于建议的 %d 条。" % (len(rows), MIN_SAMPLES))
        print("先用 --dry-run 检查数据，攒够了再训。")
        print("确实要现在训（只验证流程）：加 --allow-few")
        return 1

    def progress(msg):
        print("  · %s" % msg)

    texts = [r["text"] for r in rows]
    labels = [r["label"] for r in rows]
    weights = [r.get("weight", 1.0) for r in rows]
    groups = [r.get("group") or "" for r in rows]

    print()
    vectors = encode_texts(texts, args.base_model, progress=progress)

    print()
    print("  训练分类器 …")
    use_weights = None if all(abs(w - 1.0) < 1e-9 for w in weights) else weights
    clf, result = train(vectors, labels, weights=use_weights)

    # ---- 整群留出：真正可信的性能估计（同一个群的样本只出现在一边）
    if len(set(g for g in groups if g)) >= 2 and len(rows) >= MIN_SAMPLES:
        try:
            gh = group_holdout(vectors, labels, groups, weights=use_weights)
            if gh:
                result["group_holdout"] = gh
        except Exception as exc:
            result["group_holdout_error"] = str(exc)

    # ---- 保存
    #
    # **不再产出 .pkl**（审计 AIGATE-002）：pickle 反序列化会执行文件里的代码，
    # 而门卫模型的典型用法就是"从网上下一个训好的"—— 那等于执行陌生人的程序。
    # 现在把权重直接写进 JSON：里面只有一维系数和截距，读它最多读到一串数字。
    out_dir = os.path.dirname(os.path.abspath(args.output))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)

    json_path = args.output + ".json"

    # sklearn 的二分类：coef_ 形状是 (1, n_features)，intercept_ 是 (1,)
    coef = [float(x) for x in clf.coef_.ravel()]
    intercept = float(clf.intercept_.ravel()[0])

    config = {
        "format_version": 2,          # 2 = 权重内嵌在 JSON 里（旧版是 1 + 外部 .pkl）
        "task": "should_reply_gate",
        "base_model": args.base_model,
        "dim": int(vectors.shape[1]),
        "normalize_embeddings": True,
        "threshold": 0.5,
        "coef": coef,
        "intercept": intercept,
        "how_to_build_text": (
            "把 context 里的每条 + message 用换行拼起来，"
            "再用 base_model 编码（normalize_embeddings=True）"
        ),
        "metrics": result,
        "trained_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "note": ("模型权重不含任何原文；训练数据未随模型分发。"
                 "本文件可以安全地公开分发 —— 它只是一串数字，不含可执行内容。"),
    }
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)

    print_report(result, save_path=args.output)
    print()
    print("  **发布前提醒**：只发 %s.json，"
          % os.path.basename(args.output))
    print("     不要把训练用的 jsonl 一起发出去。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
