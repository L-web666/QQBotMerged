# -*- coding: utf-8 -*-
"""门卫：判断一条群消息「值不值得回复」。

**要解决什么**：
  群里开着「接收所有消息」但关掉「需要 @ 才回复」时，机器人会对每条消息都回复 ——
  包括"哈哈哈""666""对"这类根本不需要接话的内容。全回会显得很傻，也不礼貌。
  这个模块用一个小模型先判断一次「该不该回」，再决定往不往下走。

**三种工作模式**（配置项 `ai_gate.mode`）：

  off      —— 完全不问（默认）。行为和以前一模一样。
  observe  —— **只记录，不拦截**。判断结果写日志和统计，但消息照常往下走。
              先这样跑几天，看判断准不准，再决定要不要真的拦。
  enforce  —— 真拦。判为"不回"就直接结束这条消息。

**两种判断后端**（配置项 `ai_gate.backend`）：

  llm      —— 用对话模型判断（填 ai_gate.base_url / model）。
              不需要训练数据，现在就能用；每次多一次模型调用。
  local    —— 用本地训好的分类器（tools/train_gate.py 的产物）。
              判得快（毫秒级）、不花钱；但需要自己标注数据训练。

**失败时怎么办**（配置项 `ai_gate.on_error`）：

  reply    —— 判断失败就当"该回"（默认）。模型挂了机器人还能正常工作，
              只是会多回几句 —— 这比"模型一挂机器人就哑了"要好得多。
  skip     —— 判断失败就当"不回"。只在你能接受机器人可能不吭声时用。
"""

import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------- 提示词
# 为什么这么写：
#   · 明确要求只输出 true/false —— 模型爱解释，解释多了就不好解析；
#   · 给几条判断依据 —— 比只给一句"你来判断"准得多；
#   · 强调"宁可该回" —— 误判成不回比多回一句伤害大（用户会觉得机器人坏了）。
DEFAULT_PROMPT = """你是群聊里的助手，负责判断一条消息需不需要你来接话。

判断为 true（需要回复）的情况：
- 有人在提问、求助、找答案（"这个怎么弄""有谁知道吗"）
- 有人在找助手、叫机器人、问功能（"机器人在吗"）
- 话题明显在等回应，不接会显得冷场

判断为 false（不需要回复）的情况：
- 纯情绪表达、附和、感叹（"哈哈""666""对""嗯""..."）
- 无意义的刷屏内容、乱码、纯表情
- 别人之间在聊、跟你无关的对话
- 自言自语、转发内容

拿不准时回答 true（宁可多接一句，也不要该说话时一声不吭）。

只输出一个单词：true 或 false。不要解释，不要加标点。"""

DEFAULT_MODEL_PROMPT = """以下是一段群聊记录，最后一行是刚刚收到的新消息。

{history}

新消息：{message}

这条新消息需要你接话吗？只回答 true 或 false。"""

# ---------------------------------------------------------------- 解析
_TRUE_WORDS = ("true", "yes", "1", "是", "需要", "应该", "该回", "回复")
_FALSE_WORDS = ("false", "no", "0", "否", "不需要", "不用", "不该", "不回")

# 本地后端拼文本时用几条上下文、每条最多多少字。
# **必须与 `tools/train_gate.py` 的 `CONTEXT_LINES` / `CONTEXT_CHARS` 一致** ——
# 训练和推理看到的"输入形态"不一样，模型就会判歪（原因见 `_judge_local`）。
LOCAL_CONTEXT_LINES = 1
LOCAL_CONTEXT_CHARS = 20


def parse_decision(text: str) -> Optional[bool]:
    """把模型的输出解析成 True/False；认不出来返回 None。

    **为什么不能直接 `text == "true"`**：模型不会老实只输出一个词。
    实测常见输出有：
        true
        True.
        应该回复
        {"reply": true}
        可以回复，因为对方在提问。
    所以取开头若干字符，按关键词匹配；两边都能匹配时以**先出现的**为准。
    """
    if not text:
        return None
    lowered = str(text).strip().lower()[:200]
    if not lowered:
        return None

    # 先看是不是 JSON（有的模型会按 schema 输出）
    if lowered.startswith("{"):
        try:
            data = json.loads(str(text).strip())
            for key in ("reply", "should_reply", "result", "answer", "decision"):
                if key in data:
                    value = data[key]
                    if isinstance(value, bool):
                        return value
                    return parse_decision(str(value))
        except Exception:
            pass

    # 按"最先出现的那个词"决定
    first_true = len(lowered) + 1
    first_false = len(lowered) + 1
    for word in _TRUE_WORDS:
        pos = lowered.find(word)
        if pos != -1 and pos < first_true:
            first_true = pos
    for word in _FALSE_WORDS:
        pos = lowered.find(word)
        if pos != -1 and pos < first_false:
            first_false = pos

    if first_true == first_false == len(lowered) + 1:
        return None
    return first_true <= first_false


# ---------------------------------------------------------------- 本地分类器
class LocalGate:
    """加载 tools/train_gate.py 训出来的分类器。

    **懒加载**：只有真要用的时候才 import torch / sentence-transformers
    和加载 bge 模型（约 200MB 内存）。没配门卫的机器不该为它付代价。
    """

    def __init__(self, model_path: str, config_path: str, logger_obj=None):
        self.log = logger_obj or logging.getLogger("qqbot")
        self.model_path = model_path
        self.config_path = config_path
        self._model = None
        self._clf = None
        self._config: Dict[str, Any] = {}
        self._load_error = ""

    @staticmethod
    def _embedding_dim(model) -> Optional[int]:
        """读基座输出的向量维度，兼容新旧两套 API。

        sentence-transformers 把 `get_sentence_embedding_dimension()` 改名成了
        `get_embedding_dimension()`，旧名还能用但会打 FutureWarning。两个都试。
        """
        for name in ("get_embedding_dimension", "get_sentence_embedding_dimension"):
            method = getattr(model, name, None)
            if callable(method):
                try:
                    value = method()
                    if value:
                        return int(value)
                except Exception:
                    continue
        return None

    def _ensure_loaded(self) -> bool:
        if self._model is not None:
            return True
        if self._load_error:
            return False
        try:
            with open(self.config_path, "r", encoding="utf-8") as fh:
                self._config = json.load(fh)
            # **不再用 pickle.load**（审计 AIGATE-002）。
            #
            # pickle 反序列化等于执行文件里的任意代码 —— 加载一个别人给的
            # `.pkl` 就等于运行对方的程序。而门卫模型本来就是"从网上下一个
            # 训好的模型"这种用法，风险是实实在在的。
            #
            # 现在只认两种格式：
            #   ① 新版 `.json`（只有 coef/intercept 几个浮点数）—— 推荐
            #   ② 旧版 `.pkl` 会被**直接拒绝**，并给出转换提示
            # 这样"下载别人的模型"最多让门卫判错，不会变成任意代码执行。
            weights = self._read_weights()
            self._clf = weights
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self._config["base_model"])

            # **维度校验**：训练用的基座和推理用的基座必须一致。
            # 反例：用 bge-small（512 维）训了模型，后来配置里改成 bge-base（768 维），
            # 特征维度对不上 —— sklearn 会抛错，但如果没抛错而是静默出错更难查。
            # 模型权重里有 n_features_in_，直接跟基座的实际维度比。
            expected = self._config.get("dim")
            actual = self._embedding_dim(self._model)
            trained = weights.get("dim")
            if expected and actual and int(expected) != int(actual):
                raise RuntimeError(
                    "基座维度对不上：模型是按 %s 维训练的，但 %s 输出 %s 维。"
                    "训练与推理必须用同一个基座模型。"
                    % (expected, self._config.get("base_model"), actual))
            if trained and actual and int(trained) != int(actual):
                raise RuntimeError(
                    "分类器维度对不上：分类器要求 %s 维，基座输出 %s 维。"
                    % (trained, actual))

            self.log.info("本地门卫模型已加载：%s（%s 维，准确率 %s）",
                          self._config.get("base_model"), actual,
                          (self._config.get("metrics") or {}).get("cv_accuracy"))
            return True
        except Exception as exc:
            self._load_error = str(exc)
            self.log.error("本地门卫模型加载失败：%s", exc)
            return False

    def _read_weights(self) -> Dict[str, Any]:
        """读出分类器权重（不执行任何代码）。

        只认 `.json`：里面是 `coef`（一维数组）、`intercept`、`dim` 三个字段，
        全是最普通的数字，**读它最多读到一堆数字，不可能执行代码**。

        旧版 `.pkl` 会被明确拒绝，并告诉用户怎么转换 —— 因为一旦用
        `pickle.load` 打开它，就等于执行了写这个文件的人的程序。
        """
        path = self.model_path
        if not path or not os.path.isfile(path):
            raise RuntimeError("模型文件不存在：%s" % path)
        if path.lower().endswith((".pkl", ".pickle")):
            raise RuntimeError(
                "不支持旧的 .pkl 模型文件（加载它会执行任意代码，有安全风险）。"
                "请用新版的 tools/train_gate.py 重新训练，它会产出 .json。"
                "已有的 .pkl 可以用 tools/train_gate.py --convert <旧.pkl> 转换。")
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or "coef" not in data:
            raise RuntimeError("模型文件格式不对：缺少 coef（应为本工具训练出的 .json）")
        coef = data["coef"]
        if not isinstance(coef, list) or not coef:
            raise RuntimeError("模型文件的 coef 不是非空数组")
        return data

    def decide(self, text: str) -> Optional[float]:
        """返回"该回"的概率（0~1）；失败返回 None。"""
        if not self._ensure_loaded():
            return None
        try:
            vec = self._model.encode([text], normalize_embeddings=True)[0]
            # 纯 numpy 做点积 + sigmoid，不再依赖 sklearn 的 predict_proba
            import numpy as np
            coef = np.asarray(self._clf["coef"], dtype=float).ravel()
            intercept = float(self._clf.get("intercept", 0.0))
            z = float(np.dot(vec, coef) + intercept)
            return 1.0 / (1.0 + np.exp(-z))
        except Exception as exc:
            self.log.error("本地门卫判断失败：%s", exc)
            return None

    @property
    def threshold(self) -> float:
        try:
            return float(self._config.get("threshold", 0.5))
        except (TypeError, ValueError):
            return 0.5


# ---------------------------------------------------------------- 主类
class AIGate:
    """门卫：判断消息该不该回。

    每个机器人一个实例（配置是按机器人的）。
    """

    def __init__(self, config: Dict[str, Any] = None, logger_obj=None,
                 session=None):
        self.log = logger_obj or logging.getLogger("qqbot")
        self.config: Dict[str, Any] = dict(config or {})
        self.session = session
        self._local: Optional[LocalGate] = None
        self.last_error = ""
        self.stats = {"asked": 0, "yes": 0, "no": 0, "failed": 0,
                      "throttled": 0}
        # 限速/预算用的窗口（见 _allow）
        self._win: Dict[str, list] = {}   # scope -> [窗口起点, 次数]
        self._hour: list = []             # [起点, 次数]
        self._day: list = ["", 0]         # [日期, 次数]

    # ------------------------------------------------------------ 配置
    def update_config(self, config: Dict[str, Any]):
        self.config = dict(config or {})
        self._local = None          # 配置变了，本地模型要重新加载

    def _str(self, key: str, default: str = "") -> str:
        return str(self.config.get(key, default) or default).strip()

    def _bool(self, key: str, default: bool = False) -> bool:
        value = self.config.get(key, default)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    @property
    def mode(self) -> str:
        mode = self._str("mode", "off").lower()
        return mode if mode in ("off", "observe", "enforce") else "off"

    @property
    def backend(self) -> str:
        backend = self._str("backend", "llm").lower()
        return backend if backend in ("llm", "local") else "llm"

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    @property
    def on_error(self) -> str:
        value = self._str("on_error", "reply").lower()
        return value if value in ("reply", "skip") else "reply"

    # ------------------------------------------------------------ 可用性
    def usable(self) -> bool:
        """门卫是否真的能用（配好了）。"""
        if not self.enabled:
            return False
        if self.backend == "local":
            model_path = self._str("local_model")
            config_path = self._str("local_config")
            return bool(model_path and config_path and os.path.isfile(model_path))
        # llm 后端
        return bool(self._str("base_url") and self._str("model"))

    # ------------------------------------------------------------ 限速与预算
    def _allow(self, scope: str = "") -> bool:
        """门卫自己的限速和预算检查（审计 AIGATE-001）。

        **为什么必须单独限速**：门卫在普通回复限速**之前**执行 ——
        这是有意的（被拦掉的消息不该触发"请稍等"的提示，也不该消耗 AI 额度）。
        但代价是：普通限速管不住门卫。群成员连发消息时，
        每条都会问一次模型，哪怕机器人早就进入"请稍等"状态了。
        所以这里另设一道闸，**只针对门卫自己的模型调用**。

        三层限制：
          ① 每分钟最多 N 次（按 scope 分别计；scope 传 bot:群:人，粒度最细）
          ② 整个进程每小时最多 N 次（防"换个号刷"）
          ③ 每天最多 N 次（硬预算，防止账单失控）
        任何一层超了都直接放行（返回 True 已判断为"不确定"→ 调用方按该回处理），
        **绝不让限速导致消息被吞** —— 门卫是辅助功能，不能因为它挂了就不回话。
        """
        now = time.time()

        # ① 按 scope 的每分钟窗口
        per_minute = self._int("max_calls_per_minute", 0)
        if per_minute > 0 and scope:
            window = self._win.get(scope)
            if not window or now - window[0] >= 60:
                self._win[scope] = [now, 1]
            elif window[1] >= per_minute:
                self.stats["throttled"] += 1
                return False
            else:
                window[1] += 1

        # ② 每小时全局上限
        per_hour = self._int("max_calls_per_hour", 0)
        if per_hour > 0:
            if not self._hour or now - self._hour[0] >= 3600:
                self._hour = [now, 1]
            elif self._hour[1] >= per_hour:
                self.stats["throttled"] += 1
                return False
            else:
                self._hour[1] += 1

        # ③ 每日预算（跨天自动归零）
        per_day = self._int("max_calls_per_day", 0)
        if per_day > 0:
            today = time.strftime("%Y-%m-%d")
            if self._day[0] != today:
                self._day = [today, 1]
            elif self._day[1] >= per_day:
                self.stats["throttled"] += 1
                return False
            else:
                self._day[1] += 1

        # 内存兜底：scope 窗口太多时清掉过期项
        if len(self._win) > 2000:
            self._win = {k: v for k, v in self._win.items() if now - v[0] < 60}
        return True

    def _int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.config.get(key, default) or 0)
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------ 判断
    def judge(self, message: str, history: List[str] = None,
              scope: str = "") -> Optional[bool]:
        """判断这条消息该不该回。

        返回 True（该回）/ False（不回）/ None（判断不了，调用方按 on_error 处理）。
        """
        if not self.enabled:
            return True             # 没开门卫 = 一律该回（老行为）
        if not message or not str(message).strip():
            return False            # 空消息不用回

        # 限速/预算超了就**不判断**（返回 None = 调用方按 on_error，
        # 默认当该回），绝不因为超限把消息吞掉。
        if not self._allow(scope):
            self.log.debug("门卫限速/预算已到上限，本条不判断（按该回处理）")
            return None

        self.stats["asked"] += 1
        started = time.time()

        if self.backend == "local":
            result = self._judge_local(message, history)
        else:
            result = self._judge_llm(message, history)

        elapsed = (time.time() - started) * 1000

        if result is None:
            self.stats["failed"] += 1
            self.log.warning("门卫判断失败（%s 后端，耗时 %.0fms）：%s",
                             self.backend, elapsed, self.last_error or "未知原因")
            return None

        # **在这里统一转成 Python 的 bool**（第二道保险）。
        # 后端可能返回 numpy 的 `np.bool_`（本地模型算点积时很自然就会这样），
        # 而调用方用的是 `if verdict is False:` —— `np.False_ is False` 是 False，
        # 会被当成"既不是 True 也不是 False"，于是该拦的不拦。
        # 在出口处转一次，以后加新后端也不会再踩。
        result = bool(result)

        if result:
            self.stats["yes"] += 1
        else:
            self.stats["no"] += 1
        self.log.debug("门卫判断：%s（%s 后端，耗时 %.0fms）| %s",
                       "该回" if result else "不回", self.backend, elapsed,
                       str(message)[:40])
        return result

    # ------------------------------------------------------------ LLM 后端
    def _judge_llm(self, message: str, history: List[str]) -> Optional[bool]:
        base_url = self._str("base_url")
        model = self._str("model")
        api_key = self._str("api_key")
        if not base_url or not model:
            self.last_error = "没配 ai_gate.base_url / model"
            return None

        # 组装提示词：有上下文就带上下文
        prompt_template = self._str("prompt") or DEFAULT_PROMPT
        if history:
            history_text = "\n".join("- " + h for h in history if h)
            model_prompt = (self.config.get("model_prompt") or
                            DEFAULT_MODEL_PROMPT).format(history=history_text,
                                                         message=message)
        else:
            model_prompt = message

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": prompt_template},
                {"role": "user", "content": model_prompt},
            ],
            "temperature": 0.0,          # 判断任务要稳定
            "max_tokens": 8,             # 只要一个词
            "stream": False,
        }
        # **关掉"思考过程"**（很重要）。
        #
        # 现在很多小模型（qwen3.5、deepseek-r1 等）默认会先写一大段思考再给答案。
        # 实测 qwen3.5:0.8b 不关思考时要生成 2371 个 token、耗时 65 秒 ——
        # 而门卫的超时只有 10 秒，等于每次判断都失败。
        # 加上 reasoning_effort="none" 后只剩 2 个 token、约 0.2~0.4 秒。
        #
        # 这个字段是 OpenAI 的规范字段，但**不是所有服务商都认**。
        # 有的会直接报 400。所以下面发送时会做容错：被拒就去掉重试一次。
        if self._bool("disable_thinking", True):
            payload["reasoning_effort"] = "none"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key

        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"

        try:
            import requests
            session = self.session or requests
            timeout = float(self._str("timeout_seconds", "10") or 10)
            response = session.post(endpoint, headers=headers, json=payload,
                                    timeout=timeout)

            # **服务商不认 reasoning_effort 时自动重试一次**（去掉该字段）。
            # 认它的服务（Ollama、部分 OpenAI 兼容网关）正常走第一条路径；
            # 不认的（返回 400）走第二条，只是会多一次请求。
            if response.status_code == 400 and "reasoning_effort" in payload:
                self.log.debug("服务端不接受 reasoning_effort，去掉后重试")
                payload.pop("reasoning_effort", None)
                response = session.post(endpoint, headers=headers, json=payload,
                                        timeout=timeout)

            if response.status_code != 200:
                self.last_error = "HTTP %s: %s" % (
                    response.status_code, (response.text or "")[:120])
                return None
            data = response.json()
            message_obj = ((data.get("choices") or [{}])[0].get("message", {})
                           or {})
            content = message_obj.get("content") or ""
            # 有些服务把答案放在 reasoning_content 里（思考关不彻底时）
            if not str(content).strip():
                content = message_obj.get("reasoning_content") or ""
            decision = parse_decision(content)
            if decision is None:
                self.last_error = "看不懂模型的回答：%r" % str(content)[:80]
            return decision
        except Exception as exc:
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
            return None

    # ------------------------------------------------------------ 本地后端
    def _judge_local(self, message: str, history: List[str]) -> Optional[bool]:
        if self._local is None:
            self._local = LocalGate(self._str("local_model"),
                                    self._str("local_config"),
                                    logger_obj=self.log)
        # 本地模型训练时用的是「消息 + 最近 1 条上下文（截到 20 字）」拼起来的文本。
        #
        # **消息放最前面、上下文只留很短一条**（2026-12-07 实测结论，与
        # `tools/train_gate.py` 的 `CONTEXT_LINES` / `CONTEXT_CHARS` 必须一致）：
        # 群消息一般只有十来个字，而 3 条上下文里的签到/抽奖模板有六七十字，
        # 全给进去时向量主要在描述「上一个人在聊什么」，分类器于是学成了
        # 「这个话题要不要接」而不是「这句话要不要回」—— 整群留出准确率从
        # 84.7%（只喂消息）掉到 53.2%，比全判该回的 56.8% 还差。
        ctx_chars = LOCAL_CONTEXT_CHARS
        parts = [message]
        # **取最后 N 条、保持时间正序** —— 与 `train_gate.build_text()` 完全对齐。
        #
        # 以前这里多写了个 `[::-1]`（倒序）。只取 1 条时看不出来（单个元素
        # 倒序还是它自己），但哪天把 `LOCAL_CONTEXT_LINES` 调成 2 条以上，
        # 训练端喂「旧→新」、推理端喂「新→旧」，模型就会静默判歪，
        # 而且极难查（准确率悄悄掉，日志里看不出任何异常）。
        # `tests/unit/test_ai_gate.py` 的 [I] 节会守住这条。
        ctxs = [c for c in (history or []) if c]
        for h in ctxs[-LOCAL_CONTEXT_LINES:] if LOCAL_CONTEXT_LINES > 0 else []:
            parts.append(str(h)[:ctx_chars])
        text = "\n".join(parts)

        prob = self._local.decide(text)
        if prob is None:
            self.last_error = self._local._load_error or "本地模型判断失败"
            return None
        # **必须转成 Python 的 bool**：`prob` 是 numpy 的 float64，
        # `np.float64 >= 0.46` 得到的是 **`np.bool_`**，不是 `bool`。
        # 而调用方写的是 `if verdict is False:` —— `np.False_ is False` 是
        # **False**，所以"不该回"的消息根本拦不住，门卫等于没开。
        # 这个坑在 `test_ai_gate` 里也测不出来（`np.False_ == False` 是 True），
        # 只有用真实模型跑才会暴露。
        return bool(prob >= self._local.threshold)

    # ------------------------------------------------------------ 状态
    def status(self) -> Dict[str, Any]:
        per_day = self._int("max_calls_per_day", 0)
        return {
            "mode": self.mode,
            "backend": self.backend,
            "enabled": self.enabled,
            "usable": self.usable(),
            "on_error": self.on_error,
            "stats": dict(self.stats),
            "quota": {
                "per_minute": self._int("max_calls_per_minute", 0),
                "per_hour": self._int("max_calls_per_hour", 0),
                "per_day": per_day,
                "used_today": self._day[1] if self._day[0] == time.strftime("%Y-%m-%d") else 0,
            },
            "last_error": self.last_error,
        }


# ---------------------------------------------------------------- 工厂
def load_gate_config(config) -> Dict[str, Any]:
    """从全局配置对象里取出 ai_gate 这一段。

    `Config` 只有 `get(*keys)`（返回整段），没有 `section()`。
    """
    try:
        section = config.get("ai_gate") if hasattr(config, "get") else {}
    except Exception:
        section = {}
    if not isinstance(section, dict):
        return {}
    return dict(section)
