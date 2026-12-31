# -*- coding: utf-8 -*-
"""统一配置体系（合并版）

合并了原 `API_qqbot`（AI 机器人 / 插件 / 云同步 / 指令面板 / 定时任务）与
原 `app`（网页控制台 / 消息存储 / 发送策略 / 接收器）的全部可配置项，
并按功能类别归入 13 个分组，供后台「设置」页分类渲染。

关键约定：
- 所有配置项都必须是 `DEFAULT_CONFIG` 里已存在的路径（后台只认识这些键）；
- `FIELDS` 提供每项的中文名称、说明与类型，`SECTION_LABELS` 提供分组中文名；
- `LIST_FIELDS` / `TEXT_FIELDS` 决定网页用哪种控件渲染；
- 说明键（以 `_` 开头）不会被当成可编辑项。
"""

from typing import Any, Dict, List

# ======================================================================================
# 分组：键 → (中文名, 图标, 一句话说明)
# ======================================================================================
SECTION_LABELS: Dict[str, Dict[str, str]] = {
    "web": {"label": "网页后台", "icon": "🌐", "desc": "后台监听地址、端口与访问令牌"},
    "bots": {"label": "机器人账号", "icon": "🤖", "desc": "支持多个 QQ 机器人（各自独立连接）"},
    "ai": {"label": "AI 服务", "icon": "🧠", "desc": "OpenAI 兼容接口、模型与人设"},
    "ai_gate": {"label": "回复门卫", "icon": "🚦",
                "desc": "先判断「这条消息值不值得回」，避免对凑热闹的话乱接"},
    "reply": {"label": "回复与消息", "icon": "💬", "desc": "回复策略、分段、队列、无意义过滤"},
    "filters": {"label": "过滤与安全", "icon": "🛡️", "desc": "关键词回复、敏感词、回复限速"},
    "features": {"label": "功能开关", "icon": "🎛️", "desc": "群聊 @ 要求、图片留存、群成员管理"},
    "send": {"label": "发送策略", "icon": "📤", "desc": "引用方式、图片上限、重试与超时"},
    "storage": {"label": "存储与留存", "icon": "🗄️", "desc": "消息库、媒体留存与自动清理"},
    "receiver": {"label": "连接与重连", "icon": "🔌", "desc": "WebSocket 重连与心跳超时"},
    "scheduler": {"label": "定时任务", "icon": "⏰", "desc": "按北京时间定时推送"},
    "panels": {"label": "指令面板", "icon": "🎯", "desc": "QQ 聊天界面里的指令列表"},
    "plugins": {"label": "插件系统", "icon": "🧩", "desc": "plugins/ 目录扩展功能"},
    "update": {"label": "自动更新", "icon": "🔄", "desc": "从 GitHub 检查新版本（全局设置）"},
    "cloud": {"label": "云同步", "icon": "☁️", "desc": "数据同步到 Cloudflare D1"},
    "logging": {"label": "日志", "icon": "📜", "desc": "日志级别、分割大小与控制台着色"},
    "ui": {"label": "界面与动画", "icon": "✨", "desc": "主题、动画强度与刷新频率"},
    "security": {"label": "权限与告警", "icon": "🔐", "desc": "管理员名单、出错告警主人"},
    "context": {"label": "对话上下文", "icon": "🧵", "desc": "记忆条数与开关"},
}

# ------------------------------------------------------------------------------------
# 分组的上层分类：「19 个分组」对第一次用的人来说太多了，先按「你想干什么」分成 5 类。
#
# 依据是**使用者的意图**而不是代码结构 —— 比如「回复门卫」和「过滤与安全」都属于
# "定规矩"（什么该回、什么不该回），放在一起找起来最方便。
#
# `sections_payload()` 会带出 `group` / `group_label` 字段，设置页据此分类显示。
# **新增分组时必须同时在这里登记**，否则会落到"其它"里（`check_frontend` 会查）。
SECTION_GROUPS: Dict[str, Dict[str, Any]] = {
    "start": {
        "label": "先做这些",
        "desc": "第一次用从这里开始：连上机器人、能打开后台",
        "sections": ["bots", "web"],
    },
    "talk": {
        "label": "机器人的说话方式",
        "desc": "怎么接话、什么时候不接话、说什么",
        "sections": ["ai", "ai_gate", "reply", "filters", "send"],
    },
    "behavior": {
        "label": "功能与行为",
        "desc": "开哪些功能、数据存多久、连不上怎么办",
        "sections": ["features", "security", "storage", "receiver", "context"],
    },
    "extend": {
        "label": "扩展与自动化",
        "desc": "插件、定时任务、指令面板",
        "sections": ["plugins", "scheduler", "panels"],
    },
    "system": {
        "label": "运维与外观",
        "desc": "云同步、自动更新、日志、界面",
        "sections": ["cloud", "update", "logging", "ui"],
    },
}

# 分组名 → 它属于哪个大类（反查表；由 SECTION_GROUPS 自动生成，别手写）
SECTION_TO_GROUP: Dict[str, str] = {
    section: key
    for key, info in SECTION_GROUPS.items()
    for section in info["sections"]
}

# ======================================================================================
# 默认配置
# ======================================================================================
DEFAULT_CONFIG: Dict[str, Any] = {
    # 当前选中的机器人（左侧导航栏顶部的选择器；设置页与聊天窗口都以它为准）
    "active_bot_id": "bot1",

    # ---------------- 网页后台 ----------------
    "web": {
        "host": "127.0.0.1",
        "port": 8666,
        "token": "",
        # 对外可访问的站点地址：发文件下载链接（平台不支持文件消息时的退化方案）要用它。
        # 留空时自动取监听地址；监听 0.0.0.0 时自动换成局域网地址。
        "public_base_url": "",
        "debug": False,
        # 只有确实放在反向代理后面才打开；直接对公网开放时不要开（X-Forwarded-For 可伪造）
        "trust_proxy": False,
        "poll_interval_ms": 2000,
        "log_access_requests": False,
        "log_polling_requests": False,
        "page_size": 200,
        "_note": "host 默认仅本机可访问；改成 0.0.0.0 时务必设置 token（留空=不校验）。",
    },

    # ---------------- 机器人账号（可多个，各自一条独立 WebSocket 连接） ----------------
    # 默认只给一个空条目：需要更多机器人时在「设置 → 机器人账号」点"添加一个机器人"
    "bots": [
        {
            "id": "bot1",
            "name": "机器人 1",
            "enabled": True,
            "app_id": "",
            "app_secret": "",
            "sandbox": False,
            "intents": 100663296,
            "reconnect_attempts": 5,
            "reconnect_interval": 10,
            "__intents_note": "群@+单聊 = 1<<25 | 1<<26 = 100663296（默认）。要接收群内所有消息，"
                              "需在 QQ 后台申请权限并让群管理员开启“接收所有消息”（事件挂在 1<<25 上）；"
                              "群成员变动事件可再加 1<<24（16777216）。订阅未获权限的位置会导致网关拒绝连接，"
                              "程序会自动降级重试。",
        },
    ],

    # ---------------- AI 服务 ----------------
    "ai": {
        "enabled": True,
        "api_key": "",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "system_prompt": "你是一个智能、友好的 AI 助手，请用中文简洁地回复用户。",
        "temperature": 0.8,
        "max_tokens": 1024,
        "timeout_seconds": 60,
        "no_ai_reply": "抱歉，我暂时没办法回答这个问题。",
        # AI 暂时连不上时先把消息存起来，等恢复后再交给 AI 回复
        "defer_when_unavailable": True,
        "defer_timeout_seconds": 300,
        "defer_max_messages": 100,
        "vision_enabled": True,
        "vision_prompt": "请用中文描述这张图片的内容。",
    },

    # ---------------- 回复门卫（该不该回） ----------------
    # 用一个小模型先判断「这条消息值不值得回」，避免机器人对"666""哈哈哈"
    # 这类消息也一本正经地接话。默认关闭，行为和以前完全一样。
    "ai_gate": {
        "mode": "off",
        "backend": "llm",
        "base_url": "",
        "api_key": "",
        "model": "",
        "timeout_seconds": 10,
        "disable_thinking": True,
        "max_calls_per_minute": 10,
        "max_calls_per_hour": 200,
        "max_calls_per_day": 1000,
        "on_error": "reply",
        "prompt": "",
        "local_model": "",
        "local_config": "",
    },

    # ---------------- 回复与消息 ----------------
    "reply": {
        "require_mention": True,
        "context_enabled": True,
        "max_history": 20,
        "max_segment_length": 2000,
        "max_queue_size": 10,
        "filter_meaningless": True,
        "strip_markdown": True,
        "quote_reply": False,
    },

    # ---------------- 过滤与安全 ----------------
    "filters": {
        "keywords_enabled": True,
        "exact_match_responses": {},
        "fuzzy_match_responses": {},
        "sensitive_enabled": True,
        "sensitive_list": [],
        "sensitive_replacement": "***",
        "sensitive_block_input": True,
        "rate_limit_enabled": True,
        "rate_limit_seconds": 3,
    },

    # ---------------- 功能开关 ----------------
    # 禁言方式不在这里配置：请在「群管理」页对具体群/成员选择"本地"还是"官方接口"
    "features": {
        "save_received_media": True,
        "media_download_timeout": 20,
        "group_management": True,
        "auto_reply_in_group": True,
        "auto_reply_in_private": True,
        "notify_on_error": True,
    },

    # ---------------- 发送策略 ----------------
    "send": {
        "reply_style": "both",
        "message_format": "text",
        "message_max_length": 4000,
        # QQ 官方的软/硬限制：图片软 20MB、视频软 30MB、语音软 20MB、文件软 200MB，
        # 硬限制统一 200MB（超过软限制会降级为"文件"类型上传，超过硬限制报错）。
        # 这两个值只是"我们自己再收一收"的开关，默认取官方上限。
        "max_file_mb": 200,
        "max_image_mb": 20,
        "max_retries": 3,
        "retry_backoff_factor": 1.0,
        "request_timeout_seconds": 30,
        "token_refresh_buffer_seconds": 60,
        "upload_keep_days": 7,
        "_reply_style_note": "both=同时带 msg_id+msg_seq 与 message_reference；msg_id=仅被动回复；message_reference=仅引用字段。",
    },

    # ---------------- 存储与留存 ----------------
    "storage": {
        "enabled": True,
        "db_path": "data/messages.db",
        "media_dir": "data/media",
        "max_messages": 20000,
        "max_conversations": 500,
        "messages_per_page": 200,
        "retention_days": 30,
        "trim_every_writes": 100,
        "group_members_refresh_hours": 6,
    },

    # ---------------- 连接与重连 ----------------
    "receiver": {
        "reconnect_interval_seconds": 5,
        "max_reconnect_interval_seconds": 30,
        "heartbeat_timeout_factor": 3,
    },

    # ---------------- 定时任务 ----------------
    "scheduler": {
        "enabled": False,
        "tasks": [],
        "_tasks_note": "格式：[{\"time\":\"08:00\",\"bot_id\":\"bot1\",\"target_type\":\"group\",\"target_id\":\"群openid\",\"content\":\"早安\"}]",
    },

    # ---------------- 指令面板 ----------------
    "panels": {
        "enabled": True,
        "commands": [
            {"type": "command", "name": "/帮助", "desc": "显示可用指令"},
            {"type": "command", "name": "/清空上下文", "desc": "清空本会话记忆"},
        ],
        "c2c_target_type": "all",
        "c2c_openids": [],
        "group_target_type": "all",
        "group_openids": [],
        "remark": "QQBotMerged 指令面板",
    },

    # ---------------- 插件系统 ----------------
    "plugins": {
        "enabled": True,
        "dir": "plugins",
        # 插件沙箱档位：off / loose / strict（进程内软限制，见 core/plugin_sandbox.py）
        # 默认 loose：只拦"执行系统命令/起子进程"，不影响现有插件。
        "sandbox": "loose",
        # 按机器人隔离插件（在「插件管理」页勾选，或在这里手写插件名）
        "enabled_names": [],        # 该机器人的插件白名单；空 = 不限制
        "disabled_names": [],       # 该机器人的插件黑名单（优先级高于白名单）
    },

    # ---------------- 自动更新 ----------------
    # 更新源固定写在 core/version.py，**不放进配置**：能改配置就能改下载源 = 远程代码执行
    "update": {
        "enabled": True,            # 允许联网检查更新（关掉后网页也不让装）
        "check_on_start": True,     # 启动后异步查一次
        "auto_install": False,      # 发现新版本直接装（装完需重启才生效）
        "check_interval_minutes": 30,
    },

    # ---------------- 云同步 ----------------
    "cloud_sync": {
        "enabled": False,
        "provider": "cloudflare_d1",
        "account_id": "",
        "database_id": "",
        "api_token": "",
        "interval_seconds": 300,
        "pull_on_start": True,
        "upload_logs": False,
        "skip_secret_files": True,
        "max_file_mb": 10,
        "tombstone_days": 30,
        "apply_remote_deletes": False,
        "error_pause_minutes": 30,
        "startup_buffer": True,
        "startup_buffer_minutes": 3,
        "startup_buffer_max_mb": 8,
        "startup_buffer_keep_remote": True,
    },

    # ---------------- 日志 ----------------
    "logging": {
        "level": "INFO",
        "max_size_mb": 10,
        "console_color": True,
        "keep_days": 30,
    },

    # ---------------- 界面与动画 ----------------
    "ui": {
        "theme": "auto",
        "animation": "full",
        "poll_interval_ms": 2000,
        "message_bubbles": True,
        "compact_mode": False,
        "show_avatar": True,
        "image_lightbox": True,
    },

    # ---------------- 权限与告警（按机器人隔离，见 PER_BOT_SECTIONS） ----------------
    # 这里只是"没有机器人时的兜底默认值"；真正生效的值按机器人各自存。
    # 为什么整组按机器人隔离：openid 本身就是**按机器人隔离**的 —— 同一个人
    # 在每个机器人下拿到的 openid 都不一样，所以"谁的管理员""告警发给谁"
    # 天然就该跟着机器人走，用一份全局值根本表达不了。
    "security": {
        "admin_openids": [],
        "alert_enabled": True,
        "alert_owner_openid": "",
        # 冷却时间（秒）：同一类问题在这段时间内只发一次，避免刷屏。
        "alert_cooldown_seconds": 600,
    },

    # ---------------- 上下文（保留兼容顶层便捷项） ----------------
    "context": {
        "max_history": 20,
        "enabled": True,
    },
}


# ======================================================================================
# 字段元信息：(类型, 中文名, 说明, 单位/选项)
#   type: bool | int | float | str | secret | textarea | list | dict
#         | enum | bots | scheduler_tasks | panel_commands
#   —— 类型名与前端渲染器一一对应（renderField 按 type 分派控件）
# ======================================================================================
def _f(kind: str, label: str, hint: str = "", **extra) -> Dict[str, Any]:
    item = {"type": kind, "label": label, "hint": hint}
    item.update(extra)
    return item


FIELDS: Dict[str, Dict[str, Any]] = {
    # ---------------- web ----------------
    "web.host": _f("str", "监听地址", "127.0.0.1=仅本机；0.0.0.0=局域网可访问（务必设置令牌）"),
    "web.port": _f("int", "监听端口", "网页后台监听的端口。默认 8666；改动后需要重启程序才生效，被别的程序占用时程序会拒绝启动并提示", min=1, max=65535),
    "web.token": _f("secret", "访问令牌", "留空不校验；填了则用 ?token=xxx 访问"),
    "web.public_base_url": _f("str", "对外访问地址",
                              "发文件下载链接时用；例 http://1.2.3.4:8666 或 https://bot.example.com。"
                              "留空自动取监听地址（0.0.0.0 会换成局域网 IP）"),
    "web.debug": _f("bool", "调试模式", "仅本机调试用，不要对公网开启"),
    "web.trust_proxy": _f("bool", "信任反向代理的来源头",
                          "只有确实放在 Nginx/CDN 后面才打开：打开后按 X-Forwarded-For "
                          "识别来源、用于令牌失败计数；直接对公网开放时**不要**打开"
                          "（该头可被客户端伪造）"),
    "web.poll_interval_ms": _f("int", "网页刷新间隔", "网页每隔多久去后台要一次新消息（毫秒）。越小越实时、越耗资源；默认 3000，网络差或机器慢时调大可减轻负担", min=500, max=60000),
    "web.log_access_requests": _f("bool", "记录 HTTP 访问日志", "把每个 HTTP 请求（含网页每几秒的轮询）都写进日志。排查访问问题才开，平时关着免得日志被刷屏"),
    "web.log_polling_requests": _f("bool", "记录轮询请求日志", "单独控制「轮询请求」要不要写进日志。这些请求每几秒一次、内容重复，默认关闭"),
    "web.page_size": _f("int", "单页消息条数", "聊天记录一次加载多少条。调大能少翻页，但首次打开更慢；默认 50", min=20, max=2000),

    # ---------------- bots（列表项，网页用专用卡片渲染） ----------------
    "bots": _f("bots", "机器人账号列表", "每个启用的账号会建立一条独立 WebSocket 连接"),

    # ---------------- ai ----------------
    "ai.enabled": _f("bool", "启用内置 AI", "关闭后普通消息交给插件/关键词回复"),
    "ai.api_key": _f("secret", "API 密钥", "任意 OpenAI 兼容服务"),
    "ai.base_url": _f("str", "接口地址", "如 https://api.deepseek.com 或 https://api.openai.com/v1"),
    "ai.model": _f("str", "模型名称", "如 deepseek-chat / gpt-4o-mini"),
    "ai.temperature": _f("float", "温度", "模型回答的发散程度：0 最稳定、每次都差不多；越大越随机、也越容易跑题。聊天场景 0.7 左右比较自然", min=0, max=2, step=0.1),
    "ai.max_tokens": _f("int", "最大回复长度", "模型一次最多输出多少 tokens（大致等于字数的一半）。设太小回复会被截断，设太大遇到跑题时比较费钱", min=16, max=32768),
    "ai.timeout_seconds": _f("int", "请求超时", "等模型回复最长等多久（秒）。超时按出错处理，会走兜底回复。慢模型要调大，否则频繁超时", min=5, max=600),
    "ai.no_ai_reply": _f("str", "兜底回复", "没配 AI 且没人接管时的回复，留空=不回复"),
    "ai.defer_when_unavailable": _f("bool", "AI 不可用时暂存消息",
                                     "开启后，AI 暂时连不上（网络/接口报错/还没配好）时先把消息存起来，等恢复后再交给 AI 回复；AI 被禁用时不生效。会有延迟，但不会丢消息"),
    "ai.defer_timeout_seconds": _f("int", "暂存时长（秒）",
                                    "AI 不可用时最多暂存多久。超过这个时间还没恢复就丢弃并记日志；填 0 表示不暂存（沿用原来的立即失败处理）。默认 300 秒（5 分钟）",
                                    min=0, max=86400),
    "ai.defer_max_messages": _f("int", "最多暂存条数",
                                 "每个机器人最多暂存多少条待回复消息。超出时丢掉最旧的，避免占用太多内存；默认 100",
                                 min=1, max=1000),
    "ai.system_prompt": _f("textarea", "AI 人设（全局提示词）", "所有对话都会带上这段系统提示"),
    "ai.vision_enabled": _f("bool", "图片识别", "收到图片时交给多模态模型描述"),
    "ai.vision_prompt": _f("str", "图片识别提示词", "发给多模态模型的默认提示"),

    # ---------------- ai_gate（回复门卫） ----------------
    "ai_gate.mode": _f("enum", "工作模式",
                       "建议先选「只记录不拦截」跑几天，看判断准不准再改成「真的拦」",
                       options=[["off", "不启用"],
                                ["observe", "只记录不拦截"],
                                ["enforce", "真的拦"]]),
    "ai_gate.backend": _f("enum", "判断方式",
                          "llm 不用训练数据，现在就能用；local 更快更省但要自己训",
                          options=[["llm", "用对话模型判断"],
                                   ["local", "用本地小模型"]]),
    "ai_gate.base_url": _f("str", "判断模型接口地址",
                           "留空=沿用上面「AI 服务」的地址"),
    "ai_gate.api_key": _f("secret", "判断模型密钥", "留空=沿用上面「AI 服务」的密钥"),
    "ai_gate.model": _f("str", "判断模型名称",
                        "建议用便宜或本地的小模型（判断任务不需要大模型）"),
    "ai_gate.timeout_seconds": _f("int", "判断超时", "秒；超时就按下面的失败策略处理",
                                  min=3, max=120),
    "ai_gate.disable_thinking": _f("bool", "关闭思考过程",
                                   "小模型（qwen3.5 等）默认会先写一大段思考再回答，"
                                   "慢几十倍。开着这个会要求它直接给答案。"
                                   "服务商不支持时会自动退回普通请求"),
    "ai_gate.max_calls_per_minute": _f(
        "int", "每分钟最多判断几次",
        "按「机器人+会话+发送者」分别计数。防止一个人狂刷消息把模型费用刷爆。"
        "填 0 表示不限制", min=0, max=600),
    "ai_gate.max_calls_per_hour": _f(
        "int", "每小时最多判断几次", "全程序合计。填 0 表示不限制",
        min=0, max=100000),
    "ai_gate.max_calls_per_day": _f(
        "int", "每天最多判断几次",
        "硬预算，防止账单失控。到上限后不再调用模型，按「该回」处理。"
        "填 0 表示不限制", min=0, max=1000000),
    "ai_gate.on_error": _f("enum", "判断失败时",
                           "推荐「当成该回」：模型挂了机器人还能正常工作",
                           options=[["reply", "当成该回"],
                                    ["skip", "当成不回"]]),
    "ai_gate.prompt": _f("textarea", "判断提示词",
                         "留空用内置规则。想调判断标准就改这里"),
    "ai_gate.local_model": _f("str", "本地模型文件",
                              "tools/train_gate.py 产出的 .json 路径（判断方式选 local 时用）。"
                              "**只加载自己训练的文件** —— 虽然新格式只是普通数字，"
                              "但旧版 .pkl 会被拒绝加载"),
    "ai_gate.local_config": _f("str", "本地模型配置",
                               "与模型同名的 .json 路径（新格式下这两个填同一个文件即可）"),

    # ---------------- reply ----------------
    "reply.require_mention": _f("bool", "群聊需 @ 才回复", "关闭后回复群内所有消息（需平台权限）"),
    "reply.context_enabled": _f("bool", "启用上下文记忆", "让机器人记住最近几轮对话，回复能接上文。关掉则每条消息都当全新话题处理、也更省 token"),
    "reply.max_history": _f("int", "上下文条数", "每个用户/群最多记住多少条", min=0, max=200),
    "reply.max_segment_length": _f("int", "单条消息长度上限", "一条回复超过这个长度就自动拆成多条发出（QQ 单条有上限）。别设太短，否则一句完整的话会被拆碎", min=100, max=5000),
    "reply.max_queue_size": _f("int", "消息队列上限", "同时排队的消息最多多少条。超出就丢弃新消息并提示对方稍等；调大可容忍更多突发", min=1, max=500),
    "reply.filter_meaningless": _f("bool", "过滤无意义消息", "纯数字/符号/表情不回复"),
    "reply.strip_markdown": _f("bool", "清理 Markdown 符号", "AI 输出去掉 **、#、表格等符号，QQ 显示更干净"),
    "reply.quote_reply": _f("bool", "回复时引用原消息", "私聊/群聊回复都带上引用"),

    # ---------------- filters ----------------
    "filters.keywords_enabled": _f("bool", "启用关键词回复", "命中关键词直接回复，不调用 AI"),
    "filters.exact_match_responses": _f("dict", "精确匹配回复", "键=完全一致的关键词，值=回复内容"),
    "filters.fuzzy_match_responses": _f("dict", "模糊匹配回复", "键=包含即触发，值=回复内容"),
    "filters.sensitive_enabled": _f("bool", "启用敏感词过滤", "开启后检查消息里有没有敏感词。要同时填下面的「敏感词列表」才会生效"),
    "filters.sensitive_list": _f("list", "敏感词列表", "每行写一个词，只要消息里包含这个词就算命中（不要求完整匹配）。命中后按「直接拦截输入」决定是忽略还是打码"),
    "filters.sensitive_replacement": _f("str", "替换符号", "命中敏感词后，把它替换成什么符号。默认 * ；想让对方看出被过滤了可以改成【已屏蔽】"),
    "filters.sensitive_block_input": _f("bool", "直接拦截输入", "开启=含敏感词的消息不回复；关闭=打码后正常回复"),
    "filters.rate_limit_enabled": _f("bool", "回复限速", "同一用户频繁提问自动降频"),
    "filters.rate_limit_seconds": _f("float", "限速间隔", "同一个人在这么多秒内连续发消息时，只回第一条、其余提示等一等。防止刷屏耗光 AI 额度；默认 3 秒，填 0 关闭限速", min=0.5, max=600, step=0.5),

    # ---------------- features ----------------
    "features.save_received_media": _f("bool", "自动留存收到的图片/表情包",
                                       "收到即下载到本地并入库，避免 QQ 链接过期后失效"),
    "features.media_download_timeout": _f("int", "媒体下载超时", "下载对方发来的图片/表情包最多等多久（秒）。超时就放弃这一张、不影响消息本身；QQ 图床慢时可调大", min=3, max=120),
    "features.group_management": _f("bool", "启用群管理页",
                                    "成员列表、禁言（禁言方式在群管理页里按群选择）、群配置"),
    "features.auto_reply_in_group": _f("bool", "群聊自动回复", "群聊里是否让机器人自动回复（总开关）。关掉后群消息仍会入库，只是不触发 AI 回复"),
    "features.auto_reply_in_private": _f("bool", "私聊自动回复", "私聊里是否让机器人自动回复（总开关）。关掉后私聊消息仍会入库，只是不触发 AI 回复"),
    "features.notify_on_error": _f("bool", "出错告警", "连接失败等异常时私聊通知主人"),

    # ---------------- send ----------------
    "send.reply_style": _f("enum", "引用消息字段", "引用的字段名，两种写法二选一。如果平台返回参数错误，改成另一个试试；不确定就保持默认",
                           options=[["both", "两种都带（兼容性最好）"], ["msg_id", "仅 msg_id"], ["message_reference", "仅引用字段"]]),
    "send.message_format": _f("enum", "消息格式",
                              "markdown = 用 QQ 原生 markdown 发送（标题/加粗/列表等）；需要机器人有对应权限，被平台拒绝时会自动回退为纯文本",
                              options=[["text", "纯文本"], ["markdown", "Markdown"]]),
    "send.message_max_length": _f("int", "发送文本上限", "单条消息最多多少字符，超出会自动拆成多条。QQ 有平台上限，设太大也会被平台拦；默认 2000", min=100, max=20000),
    "send.max_file_mb": _f("float", "发送文件上限", "网页后台往 QQ 发文件时单个文件最大多少 MB。QQ 官方上限是 200，调大也不会突破这个数", min=0.1, max=200),
    "send.max_image_mb": _f("float", "图片大小上限", "网页后台发图片时单张最大多少 MB。超过会被拒绝，请先压缩；QQ 对图片也有自己的上限", min=0.1, max=100),
    "send.max_retries": _f("int", "失败重试次数", "发送失败后自动重试几次。网络抖动时很有用；设太大碰上平台持续报错会拖慢后续消息", min=1, max=10),
    "send.retry_backoff_factor": _f("float", "重试退避系数", "重试等待时间按这个系数指数增长（秒）：第一次等 1 倍、第二次 2 倍、第三次 4 倍……避免猛刷平台", min=0, max=10, step=0.5),
    "send.request_timeout_seconds": _f("float", "请求超时", "调用平台接口（发消息、上传文件等）最多等多久（秒）。超时按发送失败处理并触发重试", min=3, max=300),
    "send.token_refresh_buffer_seconds": _f("float", "Token 提前刷新", "提前多少秒去刷新平台的 access token。留点余量能避免刚好过期那一下发送失败；默认 60", min=0, max=3600),
    "send.upload_keep_days": _f("int", "上传文件保留天数", "网页上传的临时文件清理周期", min=0, max=365),

    # ---------------- storage ----------------
    "storage.enabled": _f("bool", "使用 SQLite 持久化", "关闭则改用内存存储（重启清空）"),
    "storage.db_path": _f("str", "数据库路径", "SQLite 数据库放哪，相对路径基于程序目录。改路径不会自动搬数据，要自己把旧库拷过去"),
    "storage.media_dir": _f("str", "媒体目录", "收到的图片/表情包保存位置"),
    "storage.max_messages": _f("int", "最多保留消息数", "消息最多保留多少条，超出后自动删最旧的。0 = 不限制（库会一直变大）；按每条约 1KB 估算磁盘", min=0, max=1000000),
    "storage.max_conversations": _f("int", "最多会话数", "最多保留多少个会话（每个群/私聊各算一个）。超出后清理最久没说话的；0 = 不限制", min=0, max=100000),
    "storage.messages_per_page": _f("int", "单次读取条数", "从数据库一次读多少条消息出来。调大能少查几次库，但单次更慢；默认 50", min=20, max=5000),
    "storage.retention_days": _f("int", "消息保留天数", "消息保留多少天，到期自动清理。0 = 永久保留（库会持续变大，注意磁盘）", min=0, max=3650),
    "storage.trim_every_writes": _f("int", "每写入多少条裁剪一次", "每写入这么多条消息才执行一次清理。设 1 = 每条都检查（最准但最慢）；调大能减少数据库写入压力", min=10, max=10000),
    "storage.group_members_refresh_hours": _f("int", "群成员缓存时长", "群成员名单缓存多久（小时）。到期自动重新拉取；调小更新更及时但更费请求", min=1, max=720),

    # ---------------- receiver ----------------
    "receiver.reconnect_interval_seconds": _f("float", "重连间隔", "断开后隔多少秒重连。太小会被平台判定为频繁请求，建议不少于 5 秒", min=1, max=600),
    "receiver.max_reconnect_interval_seconds": _f("float", "最大重连间隔", "重连间隔最多涨到多少秒（指数退避上限）。一直连不上时不会无限拉长等待，到这个值就固定下来", min=1, max=3600),
    "receiver.heartbeat_timeout_factor": _f("float", "心跳超时倍数", "超过 N 个心跳周期无响应则重连", min=1, max=20),

    # ---------------- scheduler ----------------
    "scheduler.enabled": _f("bool", "启用定时任务", "按北京时间 HH:MM 触发"),
    "scheduler.tasks": _f("scheduler_tasks", "定时任务列表", "时间 + 目标会话 + 内容"),

    # ---------------- panels ----------------
    "panels.enabled": _f("bool", "注册指令面板", "在 QQ 聊天界面显示可点指令"),
    "panels.remark": _f("str", "面板备注", "面板的备注文字，只给自己看，不显示给用户。留空即可；想标记「这是测试面板」之类可以写在这里"),
    "panels.commands": _f("panel_commands", "指令列表", "type=command 需填名称与描述；type=link 填名称与链接"),
    "panels.c2c_target_type": _f("enum", "私聊面板范围", "私聊里把指令面板显示给谁。选「所有用户」= 谁私聊都能看到；选「指定用户」= 只显示给下面列表里的人", options=[["all", "所有用户"], ["specific", "指定用户"]]),
    "panels.c2c_openids": _f("list", "私聊面板指定用户", "每行一个 user openid"),
    "panels.group_target_type": _f("enum", "群聊面板范围", "群聊里把指令面板显示给谁。选「所有群」= 每个群都能看到；选「指定群」= 只在下面列表的群里显示", options=[["all", "所有群"], ["specific", "指定群"]]),
    "panels.group_openids": _f("list", "群聊面板指定群", "每行一个 group openid"),

    # ---------------- plugins ----------------
    "plugins.enabled": _f("bool", "启用插件系统", "关闭后不加载任何插件（全局设置）"),
    "plugins.dir": _f("str", "插件目录",
                      "相对程序根目录；里面放 AstrBot 插件目录（metadata.yaml + main.py）（全局设置）"),
    "plugins.sandbox": _f("enum", "插件沙箱档位",
                          "off=不限制；loose=只拦执行系统命令/起子进程（默认）；"
                          "strict=另加导入白名单 + 只允许写插件数据目录 + 联网域名白名单。"
                          "补丁只对**插件自己的执行线程**生效，宿主其它线程不受影响。"
                          "**不要把它当安全边界**：插件自行创建的线程不受任何约束"
                          "（一行 threading.Thread 即可绕过），真正的隔离需要独立进程。"
                          "安装失败时插件页会显示「沙箱未生效」（全局设置）",
                          options=[["off", "不限制"],
                                   ["loose", "只拦执行命令（默认）"],
                                   ["strict", "导入白名单+写入+联网限制"]]),
    "plugins.enabled_names": _f("list", "本机器人启用的插件",
                                "每行一个插件名（插件管理页的名字）；留空=该机器人启用所有已启用插件"),
    "plugins.disabled_names": _f("list", "本机器人停用的插件",
                                 "每行一个插件名；该机器人不运行这些插件（优先级高于上面的白名单）"),

    # ---------------- update ----------------
    "update.enabled": _f("bool", "启用自动更新检查",
                         "关闭后既不联网检查，也不允许从网页安装更新（全局设置）"),
    "update.check_on_start": _f("bool", "启动时检查更新",
                                "启动后异步查一次 GitHub，有新版本会在日志里提示（不阻塞启动）"),
    "update.auto_install": _f("bool", "启动时自动下载并安装",
                              "**谨慎开启**：发现新版本会直接下载并覆盖代码，装完需要重启才生效。"
                              "更新源固定为本项目仓库，不会去别处下载（全局设置）"),
    "update.check_interval_minutes": _f("int", "检查结果缓存时间",
                                        "分钟；避免频繁请求 GitHub 触发限流",
                                        min=1, max=1440),

    # ---------------- cloud_sync ----------------
    "cloud_sync.enabled": _f("bool", "启用云同步", "把 data/ 下的用户数据同步到 Cloudflare D1"),
    "cloud_sync.account_id": _f("str", "Cloudflare 账户 ID", "Cloudflare 账号 ID。登录 Cloudflare 后台，在「Workers 和 Pages」页右侧能看到；不是邮箱、也不是域名"),
    "cloud_sync.database_id": _f("str", "D1 数据库 ID", "Cloudflare D1 数据库的 ID。在 D1 页面点进你的数据库，概览里能找到；一串 UUID 形式"),
    "cloud_sync.api_token": _f("secret", "Cloudflare API 令牌", "Cloudflare API 令牌，权限必须包含 D1 的编辑。建议单独建一个只有 D1 权限的令牌，别用全局密钥"),
    "cloud_sync.interval_seconds": _f("int", "同步间隔", "每隔多少秒同步一次。太频繁会触发 Cloudflare 免费额度限制；默认 300 秒", min=30, max=86400),
    "cloud_sync.pull_on_start": _f("bool", "启动时拉取云端数据", "启动时先把云端数据拉下来。换机器恢复数据就靠它；只在一台机器上可以关掉"),
    "cloud_sync.upload_logs": _f("bool", "日志也上云", "是否把日志文件也同步到云端。日志体积大、且含运行细节，默认关闭；排查线上问题时可临时打开"),
    "cloud_sync.skip_secret_files": _f("bool", "含密钥的文件不上传",
                                       "上传前按字段名扫一遍：出现 api_key/secret/token/password "
                                       "等字段就跳过上传（本地文件不动）"),
    "cloud_sync.max_file_mb": _f("float", "单文件大小上限", "单个文件超过这么大（MB）就不同步。避免一个大视频把同步整个拖住；默认 10", min=0.1, max=200),
    "cloud_sync.tombstone_days": _f("int", "删除标记保留天数", "删除记录（墓碑）保留多少天。保留期内删掉的东西不会在别的设备上「复活」；0 = 永久保留", min=0, max=3650),
    "cloud_sync.apply_remote_deletes": _f("bool", "跟随云端删除本地", "关闭则本地永不因云端删除而消失"),
    "cloud_sync.error_pause_minutes": _f("int", "连续失败暂停", "连续同步失败后暂停多少分钟再试。0 = 失败后就一直停着，需要你手动去网页点恢复", min=0, max=1440),
    "cloud_sync.startup_buffer": _f("bool", "启动写缓存", "首次同步完成前的改动先缓存在内存"),
    "cloud_sync.startup_buffer_minutes": _f("int", "写缓存等待上限", "启动后最多等多久完成首次同步（分钟）。等超时就把缓存内容直接写盘；0 = 一直等到同步完", min=0, max=120),
    "cloud_sync.startup_buffer_max_mb": _f("float", "写缓存容量上限", "启动阶段先攒在内存里的改动最多多少 MB。超了就提前写盘，避免占满内存", min=1, max=512),
    "cloud_sync.startup_buffer_keep_remote": _f("bool", "冲突时以云端为准", "启动那段时间如果本地和云端都改了同一个文件，以云端为准（开）还是以本地为准（关）"),

    # ---------------- logging ----------------
    "logging.level": _f("enum", "日志级别", "日志详细程度：DEBUG 最啰嗦（排查问题用）、INFO 常规、WARNING 只看问题、ERROR 只看错误。平时用 INFO 即可", options=[["DEBUG", "DEBUG"], ["INFO", "INFO"],
                                                        ["WARNING", "WARNING"], ["ERROR", "ERROR"]]),
    "logging.max_size_mb": _f("float", "单个日志文件上限", "单个日志文件涨到多大（MB）就切一个新文件。切出来的旧文件按「保留天数」清理；默认 10", min=0.5, max=500),
    "logging.console_color": _f("bool", "控制台彩色输出", "控制台输出要不要带颜色。只影响屏幕上显示，日志文件始终是纯文本"),
    "logging.keep_days": _f("int", "日志保留天数", "日志文件保留多少天，到期自动删。0 = 不自动清理（注意磁盘空间）", min=0, max=3650),

    # ---------------- ui ----------------
    "ui.theme": _f("enum", "主题", "界面配色。选「跟随系统」会在你切换系统深色模式时自动跟着变", options=[["auto", "跟随系统"], ["light", "浅色"], ["dark", "深色"]]),
    "ui.animation": _f("enum", "动画强度", "影响页面切换与消息出现的过渡效果",
                       options=[["full", "完整动画"], ["lite", "精简（省电）"], ["off", "关闭动画"]]),
    "ui.poll_interval_ms": _f("int", "消息轮询间隔", "聊天页多久刷新一次新消息（毫秒）。调大能省流量和 CPU；默认 3000", min=500, max=60000),
    "ui.message_bubbles": _f("bool", "气泡样式", "消息用气泡样式还是平铺列表。气泡更像聊天软件；列表更紧凑、一屏能看更多"),
    "ui.compact_mode": _f("bool", "紧凑模式", "缩小行间距和留白，一屏显示更多内容。小屏幕上比较实用；觉得拥挤可以关掉"),
    "ui.show_avatar": _f("bool", "显示头像", "消息旁边要不要显示头像。关掉能少加载图片、界面更清爽"),
    "ui.image_lightbox": _f("bool", "图片点击放大", "点一下图片就全屏放大查看。关掉后点图片没反应；想右键另存为时可关"),

    # ---------------- security（按机器人隔离） ----------------
    "security.admin_openids": _f("list", "管理员 openid",
                                 "每行一个，拥有**本机器人**指令的管理权限；"
                                 "必须是本机器人下看到的 openid（openid 按机器人隔离）"),
    "security.alert_enabled": _f("bool", "启用出错告警",
                                 "**本机器人**出严重问题时（凭据失效、长时间连不上、"
                                 "插件加载失败、存储降级）用它自己私聊通知你。普通日志不通知"),
    "security.alert_owner_openid": _f("str", "告警接收人 openid",
                                      "填**本机器人**私聊到你时显示的 openid（不是 QQ 号）。"
                                      "各机器人的 openid 不能混用 —— openid 本身就是按机器人隔离的"),
    "security.alert_cooldown_seconds": _f("int", "告警冷却（秒）",
                                          "同一类问题在这段时间内只通知一次，避免刷屏",
                                          min=60, max=86400),

    # ---------------- context（兼容项） ----------------
    "context.enabled": _f("bool", "启用上下文（兼容项）", "与「回复与消息」里的开关同步"),
    "context.max_history": _f("int", "上下文条数（兼容项）", "与「回复与消息」里的同步", min=0, max=200),
}

# 需要按“每行一项”解析成列表的字段
LIST_FIELDS = {"filters.sensitive_list", "panels.c2c_openids", "panels.group_openids",
               "security.admin_openids"}
# 需要按 JSON 解析的字段
JSON_FIELDS = {"filters.exact_match_responses", "filters.fuzzy_match_responses"}
# 特殊控件（由前端专用渲染器处理）
BOTS_FIELD = "bots"
TASKS_FIELD = "scheduler.tasks"
COMMANDS_FIELD = "panels.commands"
# 需要重启才生效的字段（连接类、端口、存储引擎）
RESTART_REQUIRED = {
    "web.host", "web.port", "web.debug",
    "bots", "storage.enabled", "storage.db_path", "storage.media_dir",
    "receiver.reconnect_interval_seconds", "receiver.max_reconnect_interval_seconds",
}
# 密码类字段：网页留空=不修改
SECRET_FIELDS = {"web.token", "ai.api_key", "cloud_sync.api_token", "security.alert_owner_openid"}
# 密钥类字段（用于打码显示）
MASKED_FIELDS = {"web.token", "ai.api_key", "cloud_sync.api_token"}
SECRET_MASK = "********"


# 每个机器人自己的设置（在「设置」页里，这些分组作用于**当前选中的机器人**）
# 未列出的分组都是全局设置（网页后台 / 存储 / 日志 / 界面 / 云同步 …）
PER_BOT_SECTIONS = ("ai", "ai_gate", "reply", "filters", "features", "send", "scheduler",
                    "panels", "plugins", "security")

# 分组虽然按机器人隔离，但这两项是"整台程序"的开关/目录：按机器人覆盖它们没有意义
# （插件只加载一次），所以在上面统一判定的基础上单独放行成全局项。
GLOBAL_ONLY_PATHS = {"plugins.enabled", "plugins.dir", "plugins.sandbox"}

# 各分组在「设置」页里的作用域说明
SCOPE_HINTS: Dict[str, str] = {
    "bots": "这里配置每个机器人的账号与连接参数；选中的机器人会作用于整个后台",
    "ai": "以下设置只作用于**当前选中的机器人**",
    "ai_gate": "以下设置只作用于**当前选中的机器人**：每个机器人可以有各自的判断模型与提示词。"
               "建议先用「只记录不拦截」跑几天，看判断准不准再改成「真的拦」",
    "reply": "以下设置只作用于**当前选中的机器人**",
    "filters": "以下设置只作用于**当前选中的机器人**",
    "features": "以下设置只作用于**当前选中的机器人**",
    "send": "以下设置只作用于**当前选中的机器人**",
    "scheduler": "定时任务只由**当前选中的机器人**执行",
    "panels": "指令面板只注册到**当前选中的机器人**",
    "web": "全局设置（所有机器人共用）",
    "storage": "全局设置（所有机器人共用）",
    "receiver": "全局设置（所有机器人共用）",
    "plugins": "「本机器人启用/停用的插件」只作用于**当前选中的机器人**；"
               "插件总开关与插件目录是全局设置（所有机器人共用）",
    "cloud": "全局设置（所有机器人共用）",
    "security": "以下设置只作用于**当前选中的机器人**：管理员 openid 与出错告警都按机器人分开 —— "
                "openid 本身就是按机器人隔离的，同一个人在每个机器人下看到的都不一样",
    "logging": "全局设置（所有机器人共用）",
    "ui": "全局设置（所有机器人共用）",
    "context": "只作用于**当前选中的机器人**",
}


def per_bot_paths() -> set:
    """所有属于"每个机器人自己"的配置路径。"""
    return {path for path in FIELDS if is_per_bot(path)}


def is_per_bot(path: str) -> bool:
    path = str(path or "")
    if path in GLOBAL_ONLY_PATHS:
        return False
    return path.split(".")[0] in PER_BOT_SECTIONS


def default_config() -> Dict[str, Any]:
    import copy
    return copy.deepcopy(DEFAULT_CONFIG)


def field_meta() -> Dict[str, Dict[str, Any]]:
    return {path: dict(meta) for path, meta in FIELDS.items()}


def section_labels() -> Dict[str, Dict[str, str]]:
    return {key: dict(value) for key, value in SECTION_LABELS.items()}


def flatten(data: Any, prefix: str = "") -> Dict[str, Any]:
    """把嵌套配置拍平成 {"a.b.c": value}，跳过以 `_` 开头的说明键。

    **FIELDS 里登记过的路径当作叶子，不再继续往下拆。**
    `filters.exact_match_responses` / `filters.fuzzy_match_responses` 这类
    `dict` 类型的配置项，值本身就是 {关键词: 回复}；如果照旧递归，
    会变成 `filters.exact_match_responses.你好` —— 不在 FIELDS 里，
    `apply_incoming` 会把它当未知键静默丢掉，表现就是
    「改了精确匹配回复点保存提示没有变化」。
    """
    flat: Dict[str, Any] = {}
    for key, value in (data or {}).items():
        if str(key).startswith("_"):
            continue
        path = f"{prefix}{key}"
        if path in FIELDS:
            flat[path] = value
        elif isinstance(value, dict):
            flat.update(flatten(value, path + "."))
        elif isinstance(value, list) and key != "bots":
            flat[path] = value
        else:
            flat[path] = value
    return flat


def field_paths() -> List[str]:
    """所有可编辑的配置路径（列表项 bots 单独处理）。"""
    return sorted(FIELDS.keys())


# 每个分组里展示哪些字段（顺序即页面顺序）
SECTION_FIELDS: Dict[str, List[str]] = {
    "bots": ["bots"],
    "web": ["web.host", "web.port", "web.token", "web.public_base_url", "web.debug",
            "web.trust_proxy", "web.poll_interval_ms", "web.page_size",
            "web.log_access_requests", "web.log_polling_requests"],
    "ai": ["ai.enabled", "ai.api_key", "ai.base_url", "ai.model", "ai.temperature", "ai.max_tokens",
           "ai.timeout_seconds", "ai.no_ai_reply", "ai.system_prompt",
           "ai.defer_when_unavailable", "ai.defer_timeout_seconds", "ai.defer_max_messages",
           "ai.vision_enabled", "ai.vision_prompt"],
    "ai_gate": ["ai_gate.mode", "ai_gate.backend", "ai_gate.base_url", "ai_gate.api_key",
                "ai_gate.model", "ai_gate.timeout_seconds",
                "ai_gate.disable_thinking",
                "ai_gate.max_calls_per_minute", "ai_gate.max_calls_per_hour",
                "ai_gate.max_calls_per_day", "ai_gate.on_error",
                "ai_gate.prompt", "ai_gate.local_model", "ai_gate.local_config"],
    "reply": ["reply.require_mention", "reply.context_enabled", "reply.max_history",
              "reply.max_segment_length", "reply.max_queue_size", "reply.filter_meaningless",
              "reply.strip_markdown", "reply.quote_reply"],
    "filters": ["filters.keywords_enabled", "filters.exact_match_responses",
                "filters.fuzzy_match_responses", "filters.sensitive_enabled",
                "filters.sensitive_list", "filters.sensitive_replacement",
                "filters.sensitive_block_input", "filters.rate_limit_enabled",
                "filters.rate_limit_seconds"],
    "features": ["features.save_received_media", "features.media_download_timeout",
                 "features.group_management",
                 "features.auto_reply_in_group", "features.auto_reply_in_private",
                 "features.notify_on_error"],
    "send": ["send.reply_style", "send.message_format", "send.message_max_length",
             "send.max_file_mb", "send.max_image_mb",
             "send.max_retries", "send.retry_backoff_factor", "send.request_timeout_seconds",
             "send.token_refresh_buffer_seconds", "send.upload_keep_days"],
    "storage": ["storage.enabled", "storage.db_path", "storage.media_dir", "storage.max_messages",
                "storage.max_conversations", "storage.messages_per_page", "storage.retention_days",
                "storage.trim_every_writes", "storage.group_members_refresh_hours"],
    "receiver": ["receiver.reconnect_interval_seconds", "receiver.max_reconnect_interval_seconds",
                 "receiver.heartbeat_timeout_factor"],
    "scheduler": ["scheduler.enabled", "scheduler.tasks"],
    "panels": ["panels.enabled", "panels.remark", "panels.commands", "panels.c2c_target_type",
               "panels.c2c_openids", "panels.group_target_type", "panels.group_openids"],
    "plugins": ["plugins.enabled", "plugins.sandbox", "plugins.enabled_names",
                "plugins.disabled_names", "plugins.dir"],
    "update": ["update.enabled", "update.check_on_start", "update.auto_install",
               "update.check_interval_minutes"],
    "cloud": ["cloud_sync.enabled", "cloud_sync.account_id", "cloud_sync.database_id",
              "cloud_sync.api_token", "cloud_sync.interval_seconds", "cloud_sync.pull_on_start",
              "cloud_sync.upload_logs", "cloud_sync.skip_secret_files", "cloud_sync.max_file_mb",
              "cloud_sync.tombstone_days",
              "cloud_sync.apply_remote_deletes", "cloud_sync.error_pause_minutes",
              "cloud_sync.startup_buffer", "cloud_sync.startup_buffer_minutes",
              "cloud_sync.startup_buffer_max_mb", "cloud_sync.startup_buffer_keep_remote"],
    "security": ["security.admin_openids", "security.alert_enabled",
                 "security.alert_owner_openid", "security.alert_cooldown_seconds"],
    "logging": ["logging.level", "logging.max_size_mb", "logging.console_color",
                "logging.keep_days"],
    "ui": ["ui.theme", "ui.animation", "ui.poll_interval_ms", "ui.message_bubbles",
           "ui.compact_mode", "ui.show_avatar", "ui.image_lightbox"],
    "context": ["context.enabled", "context.max_history"],
}

SECTION_ORDER = ["bots", "web", "ai", "ai_gate", "reply", "filters", "features", "send",
                 "storage", "receiver", "scheduler", "panels", "plugins", "update", "cloud",
                 "security", "logging", "ui", "context"]


def sections_payload() -> List[Dict[str, Any]]:
    """给设置页的分组结构：[{key, title, icon, tip, group, group_label, ...}]

    `group` / `group_label` 用来在设置页里把 19 个分组**先按 5 大类分**，
    否则一屏列 19 项找起来很累。没登记的落到 `"other"`。

    **顺序按大类重排**，不是直接沿用 `SECTION_ORDER`：那里面
    `receiver` / `context` / `security` 这些是散落的，如果照搬，
    设置页会出现「功能与行为」标题出现好几次、同一类被拆成几段的情况。
    现在的顺序 = 大类顺序 → 类内按 `SECTION_ORDER` 的相对次序。
    """
    # 先按 SECTION_ORDER 建好每个分组的条目
    built: List[Dict[str, Any]] = []
    for key in SECTION_ORDER:
        fields = [path for path in SECTION_FIELDS.get(key, []) if path in FIELDS]
        if not fields:
            continue
        info = SECTION_LABELS.get(key, {})
        group_key = SECTION_TO_GROUP.get(key, "other")
        group_info = SECTION_GROUPS.get(group_key, {})
        built.append({
            "key": key,
            "title": info.get("label", key),
            "icon": info.get("icon", ""),
            "tip": info.get("desc", ""),
            "group": group_key,
            "group_label": group_info.get("label", "其它"),
            "scope_hint": SCOPE_HINTS.get(key, ""),
            # 只要分组里有"按机器人"的字段就算按机器人隔离（plugins 里两项是全局的，
            # 但它们只是同一分组下的例外，见 GLOBAL_ONLY_PATHS）
            "per_bot": any(is_per_bot(path) for path in fields),
            "fields": fields,
        })

    # 再按大类归拢：先按 SECTION_GROUPS 的顺序，类内保持上面 built 的相对次序；
    # 没登记大类的（"other"）统一排最后。
    order_index = {g: i for i, g in enumerate(SECTION_GROUPS)}
    built.sort(key=lambda item: order_index.get(item["group"], len(order_index)))
    return built


def section_groups_payload() -> List[Dict[str, Any]]:
    """大类的顺序与说明：[{key, label, desc, sections}]（给设置页画分类标题用）"""
    out = []
    for key, info in SECTION_GROUPS.items():
        out.append({
            "key": key,
            "label": info["label"],
            "desc": info.get("desc", ""),
            "sections": list(info["sections"]),
        })
    return out
