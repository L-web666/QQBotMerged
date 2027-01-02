# 变更记录（CHANGELOG）

> 这份文件记录**每一次改了什么、为什么改、怎么验证**。
> `AGENTS.md` 只保留最近 2 条摘要，更早的都在这里。
>
> 面向使用者的"这个版本改了什么"看 [GitHub Releases](https://github.com/L-web666/QQBotMerged/releases)；
> 这份是给维护者和 AI 看的开发记录。

## 书写规范

每条记录只写**四件事**：

1. **日期**
2. **改了什么**
3. **为什么改**（问题是什么、怎么发现的）
4. **怎么验证**（测试项数、手动验证方式）

**不要写入**：谁提出/谁反馈的需求来源、对话过程、个人身份或口径、
真实配置内容、真实数据规模（群数/成员数/消息条数等）、
实例环境的操作过程、截图来源。

## 目录结构

- **[CHANGELOG.md](CHANGELOG.md)** —— 本文件，全部变更记录
- **[CHANGELOG-archive-2026-11-15.md](PROGRESS-archive-2026-11-15.md)** ——
  2026-10-06 ~ 2026-11-07 的 47 条早期记录（只读快照）

---

- 2027-01-03：**v2.3.0 —— 新增「应用到其它机器人」目标选择器 + 访问令牌记住与误锁修复**：
  - **目标选择器**（`web/static/js/settings.js`、`util.js`、`web/templates/index.html`）：
    · 页面右上角「全部应用到其它机器人…」和各分组右上角「把『…』应用到其它机器人…」
      点开后**先弹目标选择框**，不再默认改所有其它机器人；列出除来源外的机器人
      （名称 + id，停用的标注「已停用」，重复 id 只列一次），可只勾一个或多个，带「全选」；
      来源机器人不在可选列表里；
    · 一个都不勾时点「确认复制」被拦住并提示「请至少勾选一个目标机器人」，弹窗不关闭；
      `util.js` 的 `confirmDialog` 新增 `validate` 回调：返回非空字符串时不关窗，
      原因写进 `[data-confirm-error]`；
    · 确认后先保存当前表单（分组复制只提交该分组的字段），再带 `targets` 调
      `/api/admin/config/copy_to_all`；分类复制带 `section`（按路径合并，**不冲掉目标
      其它分组**），全部复制不带 `section`（**覆盖选中目标的 overrides**）；未勾选的
      机器人完全不受影响。
  - **后端**（`core/config_manager.py`、`web/server.py`）：
    · `copy_bot_settings_to_all(..., targets=None)` 只处理 `targets` 里的机器人，
      结果新增 `targets`；`targets=[]` 或只含来源机器人 → copied 0、不做修改；
      不传 `targets` 保留旧行为「所有其它机器人」（旧调用/脚本兼容）；
    · `/api/admin/config/copy_to_all` 校验 `targets`：必须是数组、去重后至少一个、
      不能包含来源机器人、必须都存在于 `bots`；不合法返回 400 且整单拒绝、不改任何配置；
      响应回显 `targets`。
  - **访问令牌修复**（`web/server.py`、`web/static/js/app.js`、`web/static/js/util.js`）：
    · 切换页面改地址时保留 `location.search`，不再把 `?token=` 整段丢掉；
    · 带对令牌访问一次后写 `qbm_token` Cookie（HttpOnly、SameSite=Lax、30 天）；
      `check_token()` 在没有 URL/Header token 时回退读该 Cookie；显式带了错误 token 仍拒绝；
    · 「没带令牌的普通访问」不再计为猜令牌失败（只有带了但不对才计数），刷新页面或
      本机扫描请求不会把来源 IP 锁 5 分钟；被锁时首页返回 429 并显示「错误次数过多」；
      提示页区分「没带 token」「带了但没通过（复制不完整/URL 编码）」「被锁」；
    · 前端 `readToken` 依次取 URL 参数、localStorage、`__URL_TOKEN__`，URL 里的 token 会记到本地。
  - **测试**：`test_copy_scope.py` 20→38 项、`test_token_page.py` 28→41 项；新增
    `tests/unit/test_copy_targets_api.py`（37 项）、`tests/dom_test_copy_targets.js`（38 项）、
    `tests/dom_test_token.js`（12 项）。全套通过（23 个 Python 测试文件 +
    `check_frontend.py` / `run.py --check` + 10 个 Node DOM）。

- 2026-12-31：**v2.2.0 —— 新增：AI 暂时连不上时先暂存消息，恢复后自动补回复**：
  - **问题**：QQ 连接正常、但 AI 接口暂时不可用（网络不通 / 超时 / 接口报错 /
    还没配好）时，消息直接按失败处理（发兜底回复或静默丢弃），不会补回。
  - **改法**（`core/message_processor.py`）：
    · `_ai_reply()` 返回状态（`ok` / `defer` / `dropped` / `disabled`）；
      当 AI 已启用但连不上（`ai_client.usable` 为假，或 `chat()` 返回空）且开启暂存时
      返回 `defer`，**不立刻发「AI 服务暂时不可用」或兜底回复**（避免之后回两次）；
    · `process()` 收到 `defer` 就把这次「消息 + 上下文参数」放进**每个机器人各自的**
      内存暂存队列（先进先出，有上限、有超时）；
    · 工作线程空闲时（及处理新消息前）调用 `_retry_deferred()`，按 10 秒间隔重试；
      AI 恢复后按先后顺序重放，正常回复、写上下文、计入统计；失败继续留在队列；
    · 超过暂存时长 → 丢弃并记日志；超过条数上限 → 丢最旧的。
  - **新增配置（`ai` 分组，按机器人隔离）**：
    · `ai.defer_when_unavailable`（bool，默认开）
    · `ai.defer_timeout_seconds`（int，默认 **300 秒 = 5 分钟**；`0` = 不暂存）
    · `ai.defer_max_messages`（int，默认 **100** 条）
    设置页说明已写好；`README.md` 配置项计数同步为 135，补了这条功能说明。
  - **边界**：`ai.enabled` 被手动关闭时**不暂存**（那是特意关的，仍走兜底回复）；
    关掉暂存或时长为 0 时行为与改动前完全一致。
    暂存队列在内存中，**进程重启会清空**（避免多落一份聊天内容）；
    图片消息重放时若 QQ 临时链接过期可能失败（会按正常失败重试/超时）。
  - **新增统计**：`ai_deferred` / `ai_deferred_replied` / `ai_deferred_expired`
    （统计页显示中文标签）。
  - **测试**：新增 `tests/unit/test_ai_defer.py`（**45 项**）覆盖：
    AI 不可用/调用失败暂存、恢复后重放、超时丢弃、开关/禁用保持原行为、
    上限丢最旧、多机器人隔离、失败重试冷却、按先进先出交给 AI。
    全套通过（21 个 Python 文件 + 8 个 Node DOM）。

- 2026-12-26：**v2.1.3 —— 修「精确匹配回复保存提示没有变化」+ 主题保存后被改回**：
  - **问题一（dict 类型配置项保存不进去）**：设置页里改「精确匹配回复」/「模糊匹配回复」
    后点保存会提示「没有变化」。根因在 `core/config_schema.py` 的 `flatten()`：
    这两项是 **dict 类型**（`{"关键词": "回复"}`），`flatten` 会把它继续拆成
    `filters.exact_match_responses.你好` —— 不在 FIELDS 里，被 `apply_incoming`
    当未知键静默跳过，`changed` 为空 → 返回「没有变化」。
    改成：**FIELDS 里登记过的路径当叶子，不再往下拆**。
  - **问题二（主题切了又被保存改回去）**：顶栏「🌗 主题」按钮只改了页面属性和
    localStorage，**没有写回配置**；设置页里「主题」下拉框仍是旧值，点保存时整份配置
    提交，就把主题覆盖回旧值。另外页面启动时 `applyUiPrefs()` 用服务端配置覆盖了
    localStorage，导致顶栏切换本来就保留不下来。修法：`cycleTheme()` 把
    `ui.theme` 写回服务端（多次点击串行保存），并同步设置页缓存与下拉框；
    `settings.js` 保存后同步 localStorage 与 `U.BOOT.ui.theme`；`applyUiPrefs`
    用服务端配置并同步 localStorage。
  - **顺带发现并修的同类情况（设置页缓存过期）**：设置页加载过一次后不会重新拉配置，
    而插件管理页按机器人勾选插件写的是 `plugins.enabled_names` / `disabled_names`
    （设置页也显示这两项）。在插件页改完再回设置页一保存，会把插件页的改动覆盖回旧值。
    改成：进入设置页且没有未保存改动时（`!Settings.dirty`）重新加载配置。
  - **全面排查**：对 132 个配置项逐项构造新值提交 `apply_incoming`，
    **131 个可编辑字段（除单独处理的 `bots`）全部能检测到变化** ——
    确认只有那两个 dict 字段有「保存没反应」的问题。
  - **测试**：新增 `tests/unit/test_config_save_dict.py`（**18 项**）和
    `tests/dom_test_theme.js`（**16 项**）；全套通过
    （`test_auth.py` 的计时项偶发抖动一次 3.01 > 3，单跑 31/31 通过）。

- 2026-12-16：**v2.1.2 —— 修重连要白等退避（服务端要求重连时立即重连）**：
  - **问题一**：`core/gateway.py` 的 `_run_loop` 无论怎么断开都走同一段退避：
    `ws.run_forever()` 返回后一律 `time.sleep(backoff)`。
    平台发 **op 7（RECONNECT）** 只是 `ws.close()`，然后照样干等 5~30 秒 ——
    而 RECONNECT 的语义是"你现在就换条线路重连"，白等只会拉长断线窗口、丢消息。
    同样的问题也在 **op 9（会话无效，d=false）**：平台说"这个会话不能用了，
    赶紧重新 identify"，客户端却也等退避。
  - **问题二（"总等 30 秒"的主要来源）**：`backoff` 是 `_run_loop` 的**局部变量**，
    只在启动时初始化，之后只增不减（×1.5 / ×2，直到上限 30）。
    **连接成功也不复位** —— 断几次把 backoff 顶到 30 秒后，即使后来稳定连上几小时，
    下次断线仍然要等 30 秒。
  - **改法**（三处，都在 `core/gateway.py`）：
    ① 看到 op 7 → 置 `_server_requested_reconnect`，主循环跳过 sleep 立刻重连；
    ② 收到 **READY** → 置 `_backoff_reset_pending`，主循环把 backoff
       复位回 `reconnect_interval`（"连上过就该重新计数"）；
    ③ op 9（d=false）也置「立即重连」标志。
    **退避只留给真的连不上/异常断开**，计划内的重连不再陪着等。
  - **测试**：新增 `tests/unit/test_gateway_reconnect.py`（**18 项**）。
    关键断言是「下次建连接之前**没有** sleep」（不是"全程没 sleep"——
    循环会跑很多轮，后面的轮次本来就该退避，第一版测试就错在这里）。
    另覆盖：普通断开仍走退避、READY 后第一次退避回到 5.0、
    op 9 也立即重连、`stop()` 清标志。
  - 全套 21 个 Python 文件 + 7 个 Node DOM 全绿。

- 2026-12-10：**v2.1.1 —— 修「应用到所有机器人」按钮的作用范围**：
  - **问题**：每个设置分组右上角的按钮写着「📋 应用到所有机器人」，
    但点下去**把该机器人的全部设置都复制过去了**，不是只有这一组。
    所有分组按钮调的是同一个函数，函数里也没接分组参数。
    用户点了「AI 服务」的按钮，结果 `reply` / `filters` / `send` 等
    **所有分组**都被一起覆盖到其它机器人上 —— 按钮上写的和实际做的不是一回事。
  - **现在分成两种范围**（`copy_bot_settings_to_all(bot_id, only_paths=None)`）：
    · **分组按钮** → 只复制**这一类**里按机器人隔离的字段。
      文案也改成写明分类名：「📋 把『AI 服务』应用到所有机器人」。
    · **页面顶部新按钮**「📋 全部应用到所有机器人」→ 复制该机器人的**全部**设置。
      这才是原来那个按钮的行为，现在有了明确的位置和名字。
  - **关键实现**：分组复制是**按路径合并**（`existing.update(payload)`），
    **不是整个替换 `overrides`**。原来的写法 `item["overrides"] = overrides`
    一用就会把目标机器人**其它分组**的设置一起清掉。
  - **边界**：只取该分组里 `is_per_bot()` 为真的字段 —— `web`/`storage`/`logging`
    这些全局分组本来就不分机器人，复制过去没意义，它们的卡片也不显示按钮。
    源机器人在这一组没有自定义设置时，提示说清是「这一类」而不是笼统的「没有可复制的」。
  - **保存时机**：分组复制只把**这一组**的当前输入值提交保存，
    不把表单里其它分组还没保存的改动捎带写进去。
  - **怎么验证**：新增 `tests/unit/test_copy_scope.py`（**20 项**），
    核心断言是「分组复制后，目标机器人**其它分组**的设置必须原样还在」；
    DOM 测试新增 [4c] 节（4 项）验证按钮文案写明了分类名、全局分组没有按钮。

- 2026-12-10：**v2.1.0 —— 设置页改版：说明写清楚 + 按大类分组**：
  - **问题**：设置页 132 个配置项里，**15 项完全没有说明**（`filters.sensitive_enabled`、
    `send.max_retries`、`storage.trim_every_writes`、`logging.level` 等都只有标题），
    另有 **45 项只写了单位**（`ai.timeout_seconds` 的说明就是"秒"、
    `web.port` 的说明就是"默认 8666"）。第一次用的人基本靠猜。
    分组上则是 **19 个分组平铺**，滚动条拉半天也找不到想改的那项。
  - **说明改写：132 项全部重写**（平均 36 字）。原则是**说清"改了会发生什么"**，
    而不只是说单位。例如：
    · `web.port`：`默认 8666` → 补上"改动后要重启才生效、端口被占用会拒绝启动"
    · `ai.timeout_seconds`：`秒` → "超时按出错处理会走兜底回复；慢模型要调大"
    · `storage.trim_every_writes`（原本空白）→ "设 1 = 每条都检查（最准但最慢）"
  - **分类：19 个分组 → 5 大类**（新增 `SECTION_GROUPS`）：
    「先做这些」/「机器人的说话方式」/「功能与行为」/「扩展与自动化」/「运维与外观」。
    分类依据是**使用者的意图而不是代码结构** —— 比如「回复门卫」和「过滤与安全」
    都是"定规矩"，放在一起最好找。「先做这些」排第一（连机器人、开后台）。
  - **顺序必须重排**：`sections_payload()` 现在**按大类归拢**，不再照搬
    `SECTION_ORDER`。后者里 `receiver`/`security`/`context` 是散落的，
    照搬会让同一个大类标题在导航里出现 **4 次**、同一类被拆成几段
    （这个错误是测试发现的，见下）。
  - **发现并修好测试自身的两处缺陷**：`dom_test_settings_nav_render.js` 里
    `parseCards()` 和桩的 `querySelectorAll('.cfg-section')` 都把
    `data-section/title/icon/perbot` 的**属性顺序写死了**，加一个 `data-group`
    就整片匹配不上、卡片数变成 0 —— 测试跟着实现碎，反而看不出真问题。
    改成**按属性名逐个抓**。另新增 6 项大分类断言（标题不重复、数量对得上等）。
  - **顺带补了 4 道防线**：`check_frontend.py` 查「分组有没有漏登记大类」
    「有没有登记不存在的大类」「有没有一个分组重复登记」；
    `test_ai_gate.py` 新增 [I] 8 项（训练端与推理端拼接必须一致）和
    [J] 5 项（返回值必须是 Python 的 `bool` 而不是 numpy 的 —— 见下）。
  - **同时修掉门卫的两个真 bug**（`core/ai_gate.py`）：
    ① `_judge_local()` 返回 `np.float64 >= threshold` 即 **`np.bool_`**，
       而调用方写的是 `if verdict is False:` —— **`np.False_ is False` 是 False**，
       所以"不该回"的消息**根本拦不住**，门卫等于没开。在出口处统一 `bool()`。
       这个 bug 用 `==` 测不出来（`np.False_ == False` 是 True），只有真实模型能暴露。
    ② `_judge_local()` 里的 `[::-1]` 把上下文**倒序**拼，与 `train_gate.build_text()`
       的正序不一致。取 1 条时看不出来，调成 2 条以上就会静默判歪。
  - **怎么验证**：`test_ai_gate` 86 → **99**；DOM `nav_render` 15 → **21**；
    全套 20 个 Python 文件 + 7 个 Node DOM 全绿。另起真实服务
    （`run.py --no-bots`）从 `/api/admin/config` 拉数据核对，确认 5 大类连续、
    132 项说明都非空。

- 2026-12-03：**v2.0.1 —— 更正 v2.0.0 的主程序版本号（版本号定高了）**：
  - **问题**：v2.0.0 那次实际**只改了启动器**（`qqbot_cli/`），
    主程序代码（`core/`、`web/`、`run.py`、`plugins/`）**一行没动**。
    但当时把**主程序**的版本号从 1.7.1 抬到了 2.0.0 —— 等于对外宣称
    "主程序有破坏性改动"，而实际上主程序的 API、配置、行为完全没变。
    这违反了 SemVer 第 7 条：修订号用于"向下兼容的修正"，
    主版本号用于"不兼容的 API 修改"—— 主程序的公共 API 这次没变。
  - **为什么会错**：把"这次发布里启动器有破坏性改动"直接套到了
    "整个程序的主版本号"上。**两个包是两套号**：
    主程序看 `core/version.py`，启动器看 `qqbot_cli/__init__.py`。
  - **怎么改**：按 SemVer 规范第 3 条**"已发布的版本禁止改变内容"**
    和 FAQ**"万一不小心把不兼容改版当成了次版本号发行了"**——
    规范明确要求**发新版本更正**，而不是回退已发布的版本号。
    所以发 **2.0.1**（内容零改动：只有版本号本身），
    并在本文档里记下这次错误。
  - **不再靠人记**：新增 `tests/unit/test_version_scope.py`（**18 项**）——
    它按**实际改了哪些文件**判断该动哪个包的版本号：
    · `core/` `web/` `run.py` `plugins/` → 主程序
    · `qqbot_cli/` `pyproject.toml` → 启动器
    · `tests/` `docs/` `.github/` 文档 → 不算任何一边
    并会核对"最近一次提交只改了启动器时，主程序版本号是不是被误动了"。
    **下次再犯，这个测试会直接报红。**

- 2026-12-02：**v2.0.0 —— 启动器命令规则重做（破坏性改动）**：
  - **新规则只有一条**：`qqbot [启动器参数] run [给 run.py 的参数]`
    · `run` **前面**：启动器自己的参数（`--dir` / `--upgrade` / `--skip-pip-check`）；
    · `run` **后面**：**全部**原样给 run.py，启动器不解释。
  - **三处旧用法失效**（这就是升主版本号的原因）：
    ① **`qqbot` 不带子命令不再启动程序** —— 以前是"没装过走向导、装过了就启动"，
       埋了个坑：想看一眼帮助却把机器人起起来了。现在只会提示可以做什么。
    ② **`qqbot run -- --port 555` 直接报错** —— `--` 不再需要，写了会提示你去掉。
       不静默接受是因为：那个 `--` 会被原样传给 run.py，argparse 把它当位置参数
       分隔符，用户以为参数生效了、实际可能没生效。
    ③ **`--with-args` 交互询问被移除** —— 有了"参数直接跟在 run 后面"，
       交互询问反而是多余的一层。
  - **实现方式**：新增 `_split_at_run()`，**在 `run` 处把参数切成两段**。
    不用 `parse_known_args` 的原因：它只会把"启动器不认识的"捡出来，
    `--dir` 这种两边都可能出现的参数就会语义模糊。切一刀之后
    "run 右边的都是主程序的"这条规则**没有例外**，用户不用记特例。
    - 显式 `run` 时必须能定位安装目录（`--dir` 或上次记住的），
      **不会**在启动时弹"装到哪"的向导 —— 那是 `init` 的事。
  - **实测**：
    · `qqbot run --port 8888 --no-bots` → run.py 真的收到 `['--port','8888','--no-bots']`；
    · `qqbot` / `qqbot --upgrade` / `qqbot -v` 均**不启动程序**；
    · `qqbot run -- --port 555` 等三种旧写法（退出码 2）全部被拒。
  - **文档**：`PACKAGING.md` 的命令表整段重写（两份必须一致，测试 [J] 会查），
    并写清了"从 v2.0.0 起规则变了"。
  - **怎么验证**：`test_launcher` 106 → **101 项**（删掉过时的 [P]/[Q]/[Q2] 三节 20 项，
    新增 [S] 节 15 项）。全套 20 个 Python 测试文件 + 7 个 Node DOM 全部通过。

- 2026-12-02：**v1.7.1 —— 启动器改为按 commit 下载，抹平两条安装路径的信任差**：
  - **问题（第七轮审计 R-01，唯一的实质未修项）**：启动器按 **tag** 下载
    GitHub tarball，返回值里 `commit` **恒为空串**，`verify_sha256()`
    **定义了却没有任何调用点**。而应用内更新器从 v1.3.1 起就有一整套
    「refs 接口解析 tag→commit → 按 commit 下载 → 两者必须一致」的双源校验。
    **GitHub 的 tag 是可移动的** —— 被改指向别处时，CLI 会照装不误，更新器会拒绝。
    同一个项目两条安装路径的信任强度不该不一样。
  - **改法**：
    ① 新增 `fetch.resolve_tag_commit()`：调 refs 接口拿 commit，
       轻量 tag 与附注 tag 两种都处理（本项目发布用附注 tag，这条分支一定会走到）；
    ② `install_release()` 改成**按 commit** 拼 codeload 地址下载，
       **拿不到 commit 就直接失败**，不退回按 tag 下载 —— 不做"降级继续"；
    ③ `verify_sha256()` 不再是死代码：新增 `check_digest()`
       从 GitHub release asset 的 `digest` 字段取可信基准做比对，
       **不一致直接拒绝安装**；没有 digest 时返回 "skipped"（不算失败，
       因为按 commit 下载已经锁定了内容）；
    ④ 安装完成后打印 **commit 短 SHA**（`来源提交：75dc79c50534（v1.7.0）`）——
       tag 会移动、commit 不会，事后核对认短 SHA 更可靠。
  - **一个踩到的小坑**：`release_digest()` 最初复用了校验 git commit 的
    `^[0-9a-f]{40}$` 正则，但 sha256 是 **64 位**——40 位的值会被静默丢掉。
    已拆成两个正则（`_SHA_RE` 40 位 / `_SHA256_RE` 64 位），并加了回归测试
    「不把 40 位 commit 当 sha256」。
  - **实测**：
    · `resolve_tag_commit("v1.7.0")` → `75dc79c505342bda771e3ec4569153ba717a4c64`（正确）；
    · 按 commit 下载 747.6 KB，解压后包内 `core/version.py` 确实是 `1.7.0`；
    · **端到端跑了一遍真实安装**（下载+解压，不建 venv）：
      `commit` 不再是空串、`run.py`/`core/` 就位、版本正确；
    · `check_digest` 三种情况（跳过/匹配/不匹配拒绝）均验证。
  - **怎么验证**：`test_launcher` 91 → **106 项**（新增 [R] 节 15 项）。
    全套 20 个 Python 测试文件 + 7 个 Node DOM 全部通过。

- 2026-12-01：**v1.7.0 —— 修 3 个 P1 安全问题 + 启动器可以给主程序传参数**：
  - **① 门卫 LLM 请求在限速之前（AIGATE-001，P1）**：
    门卫是刻意放在普通回复限速**之前**的（被拦的消息不该触发"请稍等"），
    但代价是**普通限速管不住门卫** —— 群成员连发消息时每条都会问一次模型，
    费用和队列都会被刷。现在门卫自己另设一道闸：
    按「机器人+会话+发送者」每分钟上限、全程序每小时上限、每天硬预算。
    **超限时返回 None（按「该回」处理），绝不因为限速把消息吞掉** ——
    门卫是辅助功能，不能因为它挂了就不回话。
  - **② 门卫模型用 pickle 加载（AIGATE-002，P1）**：
    `pickle.load` 等于执行文件里的任意代码，而门卫模型的典型用法
    恰恰是"从网上下一个训好的" —— 那等于执行陌生人的程序。
    现在**只认 JSON**（`coef` 是一维浮点数组、`intercept` 是一个数，
    读完最多得到一串数字），旧 `.pkl` 会**明确拒绝**并提示怎么转换。
    已实测：造一个"加载就写文件"的恶意 pickle，被拒绝且**代码没被执行**。
    `tools/train_gate.py` 改为产出单个 `.json`，并新增 `--convert` 转换旧模型。
  - **③ 云同步临时文件跟随符号链接（CLOUDSYNC-TMP-001，P1）**：
    原来 `tmp = full + ".tmp"` 是可预测的名字，如果同步目录里预先摆了同名
    符号链接/硬链接，`open(tmp, "wb")` 会**跟着写到程序目录之外**，
    随后的 `os.replace` 又把链接挪成正式文件 —— 前面两道目录校验形同虚设。
    现在改成：**不可预测的文件名**（目标哈希 + 随机后缀）+ **排他创建**
    （`O_CREAT|O_EXCL`，另加 `O_NOFOLLOW`）+ 写入前后各复核一次是不是普通文件。
    已用硬链接实测复现旧写法的漏洞，并验证新写法不受影响。
  - **④ 令牌不再写进日志文件（NEW6-01）**：
    日志是最容易被"发给别人排障"的东西。现在**控制台**打完整地址（方便复制），
    **日志文件**里令牌是打码的；需要完整令牌时用 `python run.py --show-token`。
  - **⑤ 启动器 pip 版本检查改为拦截（DEP-PIP-001）**：
    以前 pip 太旧只提示一句就继续 —— 而"装依赖"恰恰是这个风险最集中的环节。
    现在不合格就**停下**，需要跳过时显式加 `--skip-pip-check`；
    **版本读不出来也算不合格**（无法判断安全时应当失败关闭）。
  - **⑥ 启动器可以给主程序传参数（新功能）**：
    - `qqbot run -- --port 555`：写在 `--` 后面，不交互，适合脚本
    - `qqbot --with-args` / `qqbot run --with-args`：启动前问你传什么，
      不带这个就直接启动、不会弹提示
    - 输入按 shell 规则切分（引号里的空格会被保留），Ctrl+C 返回空列表不卡死
    - 已经用 `--` 写了参数的，不再重复询问
    - 启动时会把最终参数打出来，能一眼确认"我写的参数真的进去了"
  - **⑦ 测试修复（NEW6-04）**：`test_token_page` 里硬编码的 `"1.3."` 版本断言改为
    读实际版本号；`dom_test_settings.js` 的假事件对象补齐 `insertAdjacentHTML`
    （产品代码没问题，是测试桩没跟上）；`test_launcher` 的 E3 节隔离环境变量
    （开发机真装过启动器时，测试会读到真实记录而不是临时目录）。
  - **怎么验证**：
    `test_ai_gate` 75 → **86**（新增限速/预算 11 项）、
    `test_launcher` 79 → **91**（参数透传 12 项 + `--with-args` 12 项）、
    `test_token_page` 23/24 → **28 全绿**、
    `dom_test_settings.js` 由崩溃 → **5/5**。
    全套：`test_offline` 584、`test_static_deps` 129、`test_versioning` 42、
    `test_uninstall` 43、`test_cli_hardening` 87、`test_readme_toc` 27、
    `test_admin_scope` 18、`test_csrf` 28、`test_auth` 31、
    `test_security_v135` 28、`check_frontend`、`run.py --check`、
    Node DOM 7 个文件全部通过。

- 2026-11-28：**v1.6.1 —— 门卫支持关闭思考过程（把 65 秒降到 0.2 秒）**：
  - **问题**：现在很多小模型（qwen3.5、deepseek-r1 等）默认会先写一大段"思考过程"
    再给答案。实测 `qwen3.5:0.8b` 判断一条群消息时，不关思考要生成
    **2371 个 token、耗时 65 秒** —— 而门卫的超时只有 10 秒，
    结果就是**每次判断都超时失败**，全部走「当成该回」，等于没开门卫。
  - **怎么解**：请求里加 `reasoning_effort: "none"`（OpenAI 规范字段）。
    实测同一句话只剩 **2 个 token、约 0.2~0.4 秒**，快了 30 倍。
  - **兼容处理**：
    ① 新增配置项 `ai_gate.disable_thinking`（默认开）；
    ② 有的服务商不认这个字段会直接返回 400 —— 这时**自动去掉字段重试一次**，
       不会因为加了这个功能把原本能用的服务弄坏；
    ③ 有些服务把答案塞在 `reasoning_content` 里（content 为空），
       现在两个字段都读。
  - **实测**（真实 Ollama + 门卫代码端到端）：7 条中文群聊消息，
    准确 6/7，平均 **759ms**（首次 3.7 秒是冷启动，之后稳定 180~470ms），
    **失败 0 次**。
  - **提示词对比实验**（顺带做的）：用同一批 18 条消息测了 4 种提示词写法
    （原版 / 关键词清单 / 举例 / 反问式），准确率分别是
    **72% / 67% / 72% / 50%** —— 说明 0.8B 的瓶颈在模型容量，
    不在提示词。已把「原版」定为默认（它在该回方向上误判最少）。
  - **怎么验证**：`test_ai_gate` 69 → **75 项**（新增 [G] 节 6 项：
    默认带 reasoning_effort / 关掉时不带 / 400 后自动重试 / 重试后拿到结果 /
    第二次请求没有该字段 / 从 reasoning_content 取答案）。
    全套：`test_offline` 584、`test_static_deps` 129、`test_ai_gate` 75、
    `test_versioning` 41、`test_launcher` 67、`test_uninstall` 43、
    `test_cli_hardening` 87、`test_readme_toc` 27、`test_admin_scope` 18、
    `check_frontend`、`run.py --check` 全部通过。

- 2026-11-28：**v1.6.0 —— 新增「回复门卫」+ 修首页 500 + 修机器人消息重复入库**：
  - **① 回复门卫（新功能，`core/ai_gate.py`）**：
    群聊里开着「接收所有消息」时，机器人会对「哈哈哈」「666」「对」这类消息
    也一本正经地接话，显得很傻。门卫先用一个小模型判断「这条值不值得回」，
    再决定往不往下走。
    - **三种模式**：`off`（默认，行为不变）/ `observe`（只记录不拦截，先观察）
      / `enforce`（真的拦）
    - **两种后端**：`llm`（对话模型，不用训练数据）/ `local`（本地训好的分类器）
    - **接入点**：放在**指令/关键词/插件之后、限速和 AI 之前** ——
      前面的处理不受影响，被拦时能省下一次 AI 调用
    - **@ 了机器人就不判断**：用户已经点名了，再问是多余的
    - **私聊不设门卫**：一对一聊天，对方说话就该回应
    - **判断失败默认「当该回」**：模型挂了机器人还能用，只是多回几句 ——
      比「模型一挂机器人就哑了」好得多
    - **网页统计**：状态页新增「回复门卫」一行，显示
      「只记录不拦截 · 37 次：12 该回 / 25 不回」；出错时单独提示
  - **② 首页 500（线上故障修复）**：`url_for('static', ...)` 报
    `BuildError: Could not build url for endpoint 'static'`，**整页打不开**。
    根因是 v1.4.x 做静态资源白名单时把 Flask 默认的 `static` 端点关掉了
    （`Flask(static_folder=None)`），自定义路由的端点名成了 `static_file`，
    而模板里 9 处仍写着 `url_for('static', ...)`。
    修法：给自定义路由加 `endpoint="static"`，**白名单逻辑一行没动**。
    **这个故障有价值的地方在于**：`test_offline` 不 GET `/`、
    `check_frontend` 只看 JS 引用的 id、`test_static_deps` 只验白名单函数 ——
    **页面根本打不开，所有测试却是绿的**。已补 [D] 节 7 项：
    `url_for('static')` 能解析、首页 200、9 个静态资源逐个 GET、
    白名单没被削弱。
  - **③ 机器人自己的消息被当成用户消息入库（bug A）**：
    平台会把机器人发出的消息也作为群消息事件推回来（`author.bot=true`），
    以前一律标 `direction="in"` 入库，于是**同一条回复在库里存两份**
    （一份 out、一份 in）。后果：聊天记录里机器人自己的话显示成"用户说的"、
    "收到消息数"虚高。
    修法：`gateway` 读 `author.bot` → `messaging._handle_incoming()`
    **在落库之前**拦掉 → `message_processor` 再拦一道。
    **注意拦截必须放在落库之前**：只放 `process()` 里是没用的，
    那时消息已经写进库了。
  - **④ 配置补全日志按分组归类**：以前只列前 10 个键，加一组配置就把后面的挤出去了。
    现在每个分组最多列 3 个键，一眼能看出补了哪几组。
  - **⑤ 训练工具（新增 `tools/`）**：
    `anonymize.py`（脱敏器：昵称→`USER_n`、路径→`<PATH>`、数字→`<NUM>`，
    先从整批数据学出人名再替换正文）+ `train_gate.py`
    （bge 冻结 + 逻辑回归，交叉验证 + 留出集评估）。
    默认基座 `bge-base-zh-v1.5`（768 维）。
  - **怎么验证**：`test_offline` 576 → **584 项**（新增 [47] 节 7 项）、
    `test_static_deps` 122 → **129 项**（新增 [D] 节）、
    新增 `test_ai_gate` **69 项**。全套通过。
    README 的统计数字同步更新（18 组/118 项 → **19 组/128 项**）。

- 2026-11-26：**文档全面审查：修掉 5 处漂移、重复和自相矛盾**：
  - **背景**：文档已经散到 10 个文件、3500 多行，做一次系统性核对。
    核对方式是逐项实测（跑测试取真实项数、按 `FIELDS` 的扁平键口径重算配置项、
    用 6 行滑窗比对跨文档重复段落），不靠肉眼。
  - **① 测试项数漂移（3 处）**：README 写 `test_offline` **575** 项，
    实际 **576**；`test_plugin_safety` 写 26、实际 **28**；
    `test_instance_lock` 写 12、实际 **10**。
    **根因**：`test_readme_toc` 会校验分组数/配置项数/接口数/页面数，
    唯独漏了测试项数，所以写错永远不报警。
    改法：数字全部改正，并在 `test_readme_toc` 里加 **[9] 节**——
    现跑 5 个单元测试（每个几百毫秒）取真实项数比对；
    `test_offline` 跑得慢，改为与 AGENTS.md 交叉比对。
    测试从 21 项扩到 **27 项**。
  - **② README §7 与 `plugins/README.md` 重复了示例代码**：
    同一份「最小插件写法」在两个文件里各有一份，改一处忘另一处就会打架。
    改法：`plugins/README.md` 作为插件文档的唯一权威来源，
    README §7 只保留路径表 + 链接 + 一句安全提醒。
  - **③ CHANGELOG 里 5 处「上一轮」**：这是没有信息量的时间参照
    （违反了本文件自己定的书写规范）。
    改成具体版本：「v1.4.4 那次 `COM¹` 的漏网」「v1.0.1 为了让受限环境记住安装目录」等。
  - **④ `AI_INDEX.md` 的测试章节严重过时**：只列了 4 个测试文件，实际有 30 个，
    而且 `test_cloud_secrets.py` 被列了**两次**（一处还漏了「不连网」的说明）。
    改法：这份不再维护完整清单，改为指向 `AGENTS.md` 的测试表（唯一来源），
    自己只保留入口和共用辅助函数。
  - **⑤ AGENTS.md 的「不要读超过 300 行」与自身冲突**：它自己 370+ 行。
    改法：阈值提到 500 行，并**明确写出本文件是唯一例外**（它就是要整篇读的），
    同时说明为什么它会慢速增长（历史已经拆到 CHANGELOG）。
  - **核实过没问题的**：README 的「18 个分组、118 个配置项」是对的
    （要用 `FIELDS` 的扁平键口径数，`DEFAULT_CONFIG` 的 dict 段只有 17 段、
    但 `bots` 是 `FIELDS` 里单独一组）；
    11 个页面、57 个接口；`PACKAGING.md` 面向用户 / `PUBLISHING.md` 面向维护者，职责不冲突；
    CHANGELOG 15 条都写清了「为什么改 + 怎么验证」。
  - **怎么验证**：`test_readme_toc` 27 项全过（新增的 6 项就是这次加的校验）；
    复审脚本确认 5 处修复全部生效（README/AGENTS 的 576 一致、README 里已无示例代码、
    「上一轮」剩 0 处、`test_cloud_secrets` 不再重复出现、「300 行」已改为 500 行 + 例外说明）。

- 2026-11-25：**启动器说明随包分发（`qqbot_cli/PACKAGING.md`）**：
  - **为什么**：`pipx install qqbot-cli` 装完后，`PACKAGING.md` 只在仓库根，
    不在 site-packages 里。用户想查"有哪些命令、怎么卸载、装到哪了"，
    要么回 GitHub，要么只能看 `qqbot --help` 里那几行。
  - **怎么做的**：把 `PACKAGING.md` **复制**一份到 `qqbot_cli/`。
    是复制不是移动 —— `pyproject.toml` 的 `readme = "PACKAGING.md"` 指的是仓库根那份
    （PyPI 页面的长描述靠它），`MANIFEST.in` 也 include 了它（sdist 要带上），
    这两处不能动。
  - **配套改动**：
    ① `[tool.setuptools.package-data]` 加上 `PACKAGING.md` ——
    不声明的话 setuptools **不会**把这个 `.md` 打进 wheel（实测确认过）；
    ② `qqbot --help` 的 epilog 末尾打出说明文件的实际路径，
    用户在终端就知道去哪儿读；
    ③ 测试里加了 [J] 节校验**两份文件内容完全一致** ——
    改了根那份忘了同步包里的，用户装完看到的还是旧说明。
  - **没影响的**：`.md` 不是 `.py`，不会被当成模块 import；
    wheel 顶层目录仍是 `qqbot_cli` + dist-info，发布工作流里那条
    「只打包启动器」的断言照常通过。
  - **怎么验证**：真实 `python -m build` 后开 wheel 确认
    `qqbot_cli/PACKAGING.md` 在里面、顶层目录没多；
    装进干净 venv 后文件落在 `site-packages/qqbot_cli/PACKAGING.md`，
    `qqbot --help` 末行打出了这个路径。
    `test_cli_hardening` 81 → **87 项**全部通过。

- 2026-11-25：**补上缺失的 PyYAML 依赖（CI 的干净环境发现的）**：
  - **问题**：项目一直用 `yaml` 解析插件的 `metadata.yaml`
    （`core/astrbot_shim/compat_utils.py` 的 `_load_yaml`），
    但 `requirements.txt` 里**从来没有 PyYAML**。
    开发机碰巧装着（可能是别的包带进来的），所以本地一直能跑。
    没有它时会退回一个极简的"只认 `key: value`"兜底解析 ——
    遇到 YAML 多行块（`description: |`）就把值读成字面量 `|`，
    插件的标题/描述/平台列表全都不对。
  - **怎么发现的**：发布工作流新加的 `test` job 在干净的 ubuntu runner 上
    跑 `test_offline.py`，报 1 项失败：
    `metadata.yaml 的 display_name / astrbot_version / 支持平台都能读到`。
    本地用干净 venv 复现同样的问题。
  - **改了什么**：`requirements.txt` 加 `PyYAML>=6.0`；
    启动器的 `paths.PROGRAM_REQUIRES` 同步加上（它装依赖时要用）；
    `runner.verify_dependencies()` 也检查它 ——
    缺了不会报错、只会静默解析错，所以必须显式查。
  - **怎么验证**：干净 venv 只装 `requirements.txt` 时复现失败；
    补上 PyYAML 后 `test_offline.py` **576 项全过**。
    这条也写进了 `AGENTS.md` 的「提交前必须做的验证 → 干净环境验证」。

- 2026-11-25：**按审计报告修完启动器的 9 项安全问题（qqbot-cli 1.0.1 → 1.0.2）**：
  - **报告来源**：第三方审查（基线 `ddf6763` → HEAD `98bb5f6`），9 项里
    2 项高危、5 项中危、2 项低危、1 项条件性严重。**报告的证据全部核实成立**。
  - **① CLI-ARCHIVE-001（高危）解压可越出安装目录**：
    `_safe_member()` **只检查整个路径开头是不是盘符**（`^[A-Za-z]:`），
    所以 `a/D:outside.txt` 能通过；而 Windows 的
    `ntpath.join('C:\\install', 'a', 'D:outside.txt')` **直接得到 `D:outside.txt`**
    —— 路径被重置到别的盘去了。这与 v1.4.4 那次 `COM¹` 的漏网是同一类错误（见本文「静态路由白名单补齐 Windows 上标数字设备名」）：
    **开头匹配挡不住中间组件**。
    改法：新增 `_bad_component()` **逐组件**校验（盘符 / 冒号ADS / 设备名含上标 /
    控制字符 / 尾随点空格 / `..`），并在 TAR 与 ZIP 落盘前再做一次
    `_within()` 真实路径包含性检查 + `_has_symlink_parent()` 拒绝链接父目录。
  - **② CLI-STATE-001（高危）不可信工作目录状态文件**：
    v1.0.1 为了让受限环境也能记住安装目录，加了 `cwd/.qqbot-cli.json` 兜底 ——
    **这正是漏洞**：攻击者往一个目录放伪造状态文件，用户从那儿跑 `qqbot`
    就会执行攻击者指定的程序。
    改法：**删掉 cwd 候选**；状态文件改为写到安装目录内部（肯定可写）；
    写入用原子替换 + 拒绝符号链接 + POSIX 0600；
    `is_installed()` 现在要求 **marker 里的 `install_dir` 与实际路径一致**
    （以前只看"文件存不存在"，抄一份 marker 就能冒充）；
    `launch()` 执行前再确认解释器和 `run.py` 都在安装目录内。
  - **③ CLI-REDIRECT-001（中危）重定向未复核**：`requests.get()` 默认自动跟随重定向，
    白名单只校验了第一个 URL。改成 `allow_redirects=False` + 逐跳 `_check_host()`，
    并且**只允许 HTTPS**、拒绝内网/回环/链路本地地址（`169.254.169.254` 这类云元数据端点）。
  - **④ CLI-EXPORT-001（中危）导出跟随符号链接**：`bundle.write()` 会读链接目标内容，
    备份里可能混进安装目录外的任意文件。现在用 `islink` 拒绝链接文件、链接目录不遍历、
    真实路径必须在安装目录内，跳过的项列给用户看。
  - **⑤ CLI-CONFIG-001（中危）config.json 权限**：以前按 umask 建成 0644，
    共享主机上别人能读到 AppSecret/API Key/令牌。POSIX 下改用
    `os.open(..., 0o600)` 一步创建（不留中间窗口），并补 `chmod` 修正已存在的文件。
  - **⑥ DEP-REQUESTS-001（中危）requests 下限**：4 处清单从 `>=2.28.0` 提到
    **`>=2.32.4`**（CVE-2024-47081 的修复版本）。**这一条在 v1.4.4 的报告里就提过，当时只改了 README 的说法、清单没跟上。**
  - **⑦ CLI-UNINSTALL-001（低危）卸载识别过宽**：以前「`run.py` / marker / `config.json`
    有一个就算」，`run.py` 这么常见的名字很容易误删别人的项目。现在要求
    **marker 存在 + 里面记录的路径与目标一致 + `run.py` 正常存在**，
    三条同时满足；错误提示会写出两个路径便于排查。
  - **⑧ CI-PUBLISH-001（低危）工作流加固**：7 个 `uses:` 全部固定到 **40 位 commit SHA**
    （可移动的 `@v4` 被替换时不会悄悄换成别的代码）；默认权限只给 `contents: read`，
    发布 job 才加 `id-token: write`；`persist-credentials: false`；
    **新增独立的 `test` job，构建前先跑测试**（报告指出"构建成功不等于测试通过"）。
  - **⑨ DEP-PIP-001（条件性严重）pip 版本**：新建 venv 用的是 `ensurepip` 自带的 pip，
    低于 26.2.2 的 pip 内置证书库仍信任已出事的证书。
    **刻意只提示、不自动升级** —— 升级本身要联网装包，在信任链有问题时
    "自动去装一个包"反而扩大风险面。安装时会打印 pip 版本并写进 marker
    （同时记录 Python 版本与依赖版本，方便审计）。
  - **顺手修的**：装好后向导被取消的状态下再跑 `qqbot`，现在走
    `_finish_config_only()` **只补配置不重新下载**；`launch()` 遇到跑不起来的解释器
    会给出友好错误（以前抛裸 `OSError`）。
  - **怎么验证**：新增 `tests/unit/test_cli_hardening.py`（**81 项**）逐条覆盖上述 9 项，
    含真实 tar/zip 包验证危险成员不落盘、伪造 marker/状态文件的三种情形、
    内网地址拒绝、SHA 固定检查等。`test_launcher.py` 60 → **67 项**
    （[E3] 断言改为"传 install_dir 能读回来"，因为受限环境下状态落在安装目录内部）。
    全套：`test_offline` 576、`test_uninstall` 43、`test_cli_hardening` 81、
    `test_launcher` 67，全部通过。
- 2026-11-25：**`qqbot-cli` 已发到 PyPI，并修掉实测发现的一个 bug（1.0.0 → 1.0.1）**：
  - **发布结果**：`pypi.org/project/qqbot-cli/1.0.0` 已上线（GitHub Actions 两次
    `workflow_dispatch` 都 success）。从 PyPI 真装一遍验证过：
    `pip install qqbot-cli` → `qqbot --version` 正常；
    用这个从 PyPI 装的启动器完整跑通「下载 v1.5.0 → 建 venv → 装依赖」。
  - **实测发现的 bug**：**向导被取消时不写 marker**。`do_install()` 的
    `except (EOFError, KeyboardInterrupt)` 分支直接 `return 0`，跳过了后面的
    `write_marker()`。后果是程序文件明明装好了，`is_installed()` 却判为没装 ——
    下次运行 `qqbot` 会**重新下载一遍并重装依赖**（白费几分钟）。
    在管道/CI 里跑更容易撞上（输入被关掉就是 EOF）。
  - **改了什么**：取消分支现在也写 marker，但带上 `"needs_config": True`；
    `main()` 的 auto 分支看到这个标记且没有 `config.json` 时，
    走「补配置」而不是 `do_run` —— 既不重复下载，也不会启动一个空配置的程序。
    提示语改成「运行 `qqbot init` 补完配置即可（不会重新下载）」。
  - **怎么验证**：`test_launcher.py` 新增 [E4] 6 项（取消前判未安装 / 取消后仍判已安装 /
    marker 带 needs_config / 缺 config 时要求补配置 / 有 config 后不再要求 /
    正常安装不带该标记），总项数 **60 → 66**。另外真机端到端验证过整个流程。
- 2026-11-25：**加好 PyPI 自动发布（GitHub Actions + Trusted Publishing），本地实测打包通过**：
  - **要解决什么**：启动器要能被 `pipx install qqbot-cli` 装上，就得发到 PyPI。
    手打 token 上传既要保管密钥、又容易漏。改用 PyPI 的 **Trusted Publishing（OIDC）**：
    GitHub 运行时给 job 签一张短期身份票据，PyPI 验过发一次性上传令牌 ——
    **仓库里不存任何 token**。
  - **新增文件**：`.github/workflows/publish-cli.yml`（构建 → `twine check` → 校验包内容 →
    发布）、`docs/PUBLISHING.md`（配 PyPI 的步骤与常见失败原因）、`MANIFEST.in`。
  - **触发方式**：Actions 页面手动 `Run workflow`（带 `dry_run` 开关可只构建不发），
    或推 `cli-v*` tag。**刻意与主程序的 `v*` 前缀区分开**，两套版本号互不影响。
  - **踩到的坑（都已修正）**：
    ① `[tool.setuptools.sdist]` **不是合法配置**（schema 里没有这个键），
    想限制 sdist 内容只能用 `MANIFEST.in`；
    ② 不限制的话 sdist 会把 `tests/` 打进去 —— 里面有 4800 行的 `test_offline.py`，
    且那些测试依赖主程序的 `core/`，在别人机器上跑不起来。加 `MANIFEST.in` 后
    **sdist 从 125.9 KB 降到 53.8 KB**；
    ③ `license = { text = "AGPL-3.0" }` 这种写法**已弃用**（官方公告 2027-02 后构建直接失败），
    改成 SPDX 表达式 `license = "AGPL-3.0-or-later"` + `license-files`，
    同时把 `setuptools>=61` 提到 `>=77`；
    ④ **仓库里的 `build/` 目录会遮蔽 pip 的 `build` 包** —— 在仓库根跑
    `python -m build` 会报 `No module named build.__main__`。本地构建要从仓库**外面**
    调用（`python -m build <项目路径>`）；GitHub Actions 是干净环境，不受影响。
  - **怎么验证**：本地实跑 `python -m build` 成功，`twine check` 两个产物都 `PASSED`；
    打开 wheel 确认顶层**只有 `qqbot_cli/` 与 dist-info**（主程序代码没进去）；
    把 wheel 装进干净 venv，`qqbot --version` / `qqbot --help` 正常输出。
  - **还差一步（在 PyPI 网页上，代码侧做不了）**：注册账号 → Account settings → Publishing
    → Add a new pending publisher，填 `qqbot-cli` / `L-web666` / `QQBotMerged` /
    `publish-cli.yml` / `pypi`。**这五项必须与工作流完全一致**。
    注意 pending publisher **不会预留名字**，所以配好后要尽快发一次。
- 2026-11-25：**新增 `qqbot-cli` 启动器（`qqbot` 命令），可以 `pipx install qqbot-cli` 装**：
  - **要解决什么**：本项目原来只能「克隆仓库 / 下载压缩包 → 手动装依赖 → 改 config.json」，
    对只想用的人门槛太高。参照 NoneBot 的 `nb-cli` 做法，加一个独立的启动器：
    ```bash
    pipx install qqbot-cli
    qqbot                # 首次：选目录 → 下载 → 建 venv → 装依赖 → 问几个必填项 → 启动
    ```
  - **核心取舍：启动器不打包主程序**。主程序仍然是从 GitHub Release 拉下来的
    **完整项目目录**，所以 `core/paths.py`、自动更新、插件机制全都原样工作 ——
    **主程序一行代码都不用改**（避免把 `core` 改名的 253 处 `from core` 连锁改动，
    也避免数据写进 site-packages 的问题）。
  - **新增文件**：`qqbot_cli/`（`cli.py` 入口、`fetch.py` 下载解压、`runner.py` 建环境、
    `wizard.py` 向导、`paths.py` 常量）、`pyproject.toml`、`PACKAGING.md`。
    启动器**只依赖 requests**，主程序的 flask/werkzeug 装在它自己建的 `.venv` 里。
  - **踩到的坑（都写成了测试）**：
    ① `_strip_root()` 判断 tarball 壳目录时不能只看「第一段」—— GitHub 顶层目录名是
    `L-web666-QQBotMerged-<sha>`（含 `-`），而且没有壳目录时 `core/` 会被误当成壳；
    ② `_safe_member()` 会去掉末尾的 `/`，导致目录条目认不出来、壳目录剥不掉，
    结果所有文件被埋进 `xxx-<sha>/` 子目录。两处都在 `test_launcher.py` 里留了用例；
    ③ 下载缓冲原来用 `tempfile.mkdtemp()`，在 `%TEMP%` 不可写的机器上直接失败 ——
    改为优先放在安装目录里的临时子目录。
  - **安装目录由用户自己选**：向导第一步就问（回车用 `~/QQBotMerged`），
    也支持 `--dir` 直接指定、相对路径、带引号的路径（资源管理器粘贴）；
    上级目录不存在会要求重问；目录里已有别的东西时**先提示、要求确认**再动，
    不闷头覆盖。装完会把进目录的 `cd` 命令打印出来。
  - **记住装在哪**：`qqbot` 不带参数时按「`--dir` > 上次记住的 > 默认目录」选目录。
    记录分好几处落盘（用户配置目录 / 主目录隐藏文件 / 当前工作目录），
    因为前两处在受限环境里可能不可写 —— 只记一处会导致用户的目录"下次就找不到了"。
    记住的目录被删掉时会自动回落。
  - **卸载与数据导出**：`qqbot uninstall` 先列出装了什么/占多大，再问
    「先导出 config.json + data/ 吗（默认要）」「确认删除吗（默认否）」。
    导出的 zip 里**只含配置与数据**，不含程序代码、`.venv`、`__pycache__`；
    导出目标不允许落在 `data/` 里面（边写边打包会把自己装进去）。
    `qqbot export` 可以只备份不卸载。
    **删除前有硬性安全检查**：目录里必须有 `run.py` / 安装记录 / `config.json` 之一，
    否则拒绝删；再挡一次根目录、盘符、用户主目录，防止手滑把整个盘删掉。
    删不掉的文件会被列出来（Windows 上文件被占用很常见）。
    卸载成功后清掉「记住装在哪」的记录。
  - **跨平台（Windows / Linux / macOS）**：平台判断集中在 `paths._platform()` 一处
    （可用环境变量 `QQBOT_CLI_FORCE_PLATFORM` 覆盖，便于测试），
    因此 `cd /d` vs `cd`、`Scripts/python.exe` vs `bin/python`、
    `activate.bat` vs `source` 都能自动切换。
    **注意**：`venv_python()` 用 `os.path.join`，路径分隔符跟随**真实运行系统** ——
    在 Windows 上模拟 Linux 时它仍是反斜杠，这是对的。
  - **安全边界**：主机白名单（同主程序）、压缩包大小/成员数/解压总量上限、
    拒绝绝对路径与 `..`、跳过链接与设备文件。向导生成的 `config.json` 只写用户填的项，
    其余由主程序 schema 自动补全（已验证 `reply.max_segment_length` 等会被补上）。
  - **怎么验证**：新增 `tests/unit/test_launcher.py`（**60 项**）：主机白名单、路径穿越、
    壳目录识别（7 种结构）、真实 tar.gz 解压后壳目录被剥掉、向导产出能被
    `load_config()` 正常加载、留空也能装完、marker 判定、路径展开，
    以及 [E1] 安装目录询问（回车/绝对/相对/带引号/上级不存在重问）、
    [E2] 目录非空要确认、[E3] 记住与回落。
    新增 `tests/unit/test_uninstall.py`（**43 项**）：导出内容正确（含消息库且逐字节一致、
    不含程序代码/缓存/.venv）、导出路径安全、陌生目录拒绝删除、
    卸载的三种路径（不导出/先导出/取消）、清理记录、三种平台的命令差异与模块导入。
    另外做过一次联网端到端：下载真实 v1.4.4 → 向导 → `run.py --check` 通过。
    全套回归 `test_offline` 576 项全绿。
- 2026-11-22：**静态路由白名单补齐 Windows 上标数字设备名（审计 SEC-STATIC-001，中危）**：
  - **问题**：`_WINDOWS_DEVICE_NAMES` 只含 ASCII 写法，而 Windows 还认
    **上标数字**形式：`COM¹`/`COM²`/`COM³`/`LPT¹`/`LPT²`/`LPT³`（U+00B9/B2/B3）。
    实测 `COM¹.js` 这类路径**能通过白名单**（`.js` 后缀匹配、主干不在集合里），
    随后进入 `send_from_directory()`。这是 v1.4.4 那版白名单实现的漏网。
  - **改了什么**：不再只靠"枚举设备名 + 字符串精确匹配"，而是加两层：
    ① `_normalize_device_stem()` 先把上标数字归一成普通数字再判设备名；
    ② **文件名只允许 ASCII 字母/数字/点/横线/下划线**（允许清单而非禁止清单）——
    这样 `COM¹`、全角 `ＣＯＮ`、`COM⁴`、零宽字符/不换行空格/组合重音等
    Unicode 变体全部进不来，不必逐个枚举。
  - **为什么改成允许清单**：设备名的 Unicode 变体是开放的（上标 ¹²³ 之外还有全角、
    组合字符、零宽符等），逐个往禁止清单里加永远会漏。静态资源本来只需要服务
    9 个前端文件，允许清单足够且不会误伤。
  - **怎么验证**：`test_static_deps.py` 从 59 项扩到 **122 项**：
    新增 [B2b] 上标数字设备名 36 项（3 种上标 × 4 个前缀 × 3 种后缀）、
    [B2c] 其它 Unicode 变体 6 项（全角/上标 4/零宽/不断行空格/组合重音/软连字符）、
    [B2d] 正常资源不误伤 13 项、[B6b] HTTP 面 8 项（带上标变体的真实请求也 404）。
    全套回归：`test_offline` 576 项、`check_frontend` 全绿。
- 2026-11-18：**修 Werkzeug 设备名路径风险（CVE-2026-102598）+ 静态路由白名单 + 管理员旧配置不再继承全局**：
  - **① 依赖约束**：`requirements.txt` 原来只声明 `flask>=2.0`，把 Werkzeug 当传递依赖，
    允许装到受影响的版本。本机实测装的是 **3.1.8**，正好落在受影响范围。
    Werkzeug <3.1.9 在 Windows NTFS 上，形如 `NUL:` 的空 ADS 标记设备名会让
    静态文件请求**挂起**（GHSA-g6x2-hccm-hh4m）。现在显式钉 `Werkzeug>=3.1.9`，
    并把本机升级到 3.1.9。因为 3.1.9 要求 Python ≥3.9，README 的最低 Python 从 3.8+ 改为 **3.9+**。
  - **② 静态路由白名单**：Flask 自动注册的 `/static/<path:filename>` 不做令牌校验
    （GET 属安全方法，CSRF 钩子直接放行），最终交给 Werkzeug 解析路径。
    改成自己实现的受限路由：先过 `_static_path_allowed()` 白名单
    （拒 Windows 设备名 / ADS / 控制字符 / 反斜杠 / `..` / 非白名单扩展名），
    再 `send_from_directory`。**不合法的请求根本不会碰到文件系统**。
    **踩到的坑**：只在构造后设 `app.config["static_folder"] = None` **撤不掉**
    Flask 在构造时注册的路由，会并存两条同名路由，而 Flask 走先注册的那条（不受限）——
    实测 `/static/js/util.js::$DATA` 仍返回 200。必须在 `Flask(...)` 构造时就不传 `static_folder`。
  - **③ 管理员旧配置不再继承全局**（审计 AUTH-SCOPE-001）：
    `security` 自 v1.4.1 起按机器人隔离，但升级前的旧配置里可能还留着全局
    `admin_openids`。`resolve_for_bot()` 从全局深拷贝再覆盖，于是**没单独配过的机器人
    会继承全局名单** —— 旧名单对所有机器人继续有效（跨机器人越权）。
    现在 `security` 段中**没被该机器人 overrides 覆盖的键，一律取默认值**
    （没有管理员 / 不启用告警），逼用户给每个机器人单独配；
    显式配 `[]` 表示"这个机器人没有管理员"，与未配置区分开。
    其它 per-bot 分组（ai/reply/...）仍照旧继承全局，没有误伤。
  - **怎么验证**：新增 `tests/unit/test_static_deps.py`（59 项）：依赖下限、
    README 的 Python 版本声明、白名单函数逐项（设备名/ADS/穿越/控制字符/扩展名）、
    **只有一条 static 路由且 endpoint 是受限版本**、正常资源无令牌可取、
    可疑路径带令牌也 404、以及管理员旧配置不继承 / 各机器人自己的配置仍生效 /
    非 security 段照旧继承。全套回归：`test_offline` 576 项、`check_frontend`、
    `run.py --check` 全绿（升级 Werkzeug 后复跑通过）。
- 2026-11-15：**统一 README 的三级标题编号，修正失效的目录锚点**：
  - 问题：第三章用 `### 1. 安装依赖`（像章号），第五/七/十章用 `### 5.1 xxx`，两套并存；
    `3.1 版本与自动更新` 还排在了 `4. 其他命令` 之后；编号有 `3.1、`（顿号）与 `5.1 `（空格）
    两种写法；目录里 `[版本与自动更新](#31版本与自动更新)` 是**坏锚点**
    （实际是 `#35-版本与自动更新`），点了跳不过去。
  - 改了什么：第三章四个步骤统一为 `3.1~3.4`，版本说明顺延 `3.5` 并归位；目录锚点同步；
    三处没标语言的代码块补 `text`；README 里过期的「117 个配置项」改为实际的 118。
  - 怎么验证：新增 `tests/unit/test_readme_toc.py`（21 项）—— 按 GitHub 锚点规则把标题转 slug
    后与目录逐一比对，并校验编号格式、章号连续、围栏成对、README 里的统计数字与代码一致。
- 2026-11-15：**修复管理员权限仍读全局配置导致的跨机器人越权（审计 SEC-AUTH-003，中危）**：
  - 问题：v1.5.0 把 `security` 加进 `PER_BOT_SECTIONS` 后，`message_processor.py` 里判定管理员的
    **两处**仍读全局（`_handle_command()` 与 `_is_admin()`）—— 各机器人单独配的名单不生效，
    且 **bot A 的管理员在 bot B 下照样有权限**。属于"配置作用域改了、读取路径没跟上"。
  - 改了什么：两处都改为 `runtime.bot_config(bot_id).list_of("security", "admin_openids")`；
    `_is_admin()` 增加 `bot_id` 参数，两个调用点都传入。
  - 怎么验证：新增 `tests/unit/test_admin_scope.py`（18 项），含**双机器人交叉验证**
    （bot1 的管理员在 bot2 下无权限，反之亦然）与真配置读写核对。
- 2026-11-14：**「权限与告警」整组改为按机器人隔离**：
  - 问题：openid 本身就是按机器人隔离的（同一个人在各机器人下 openid 不同），
    用一份全局配置表达不了；上一版"既按机器人隔离、又留一个全局『选哪个机器人发』"互相矛盾。
  - 改了什么：`security` 整组进 `PER_BOT_SECTIONS`；**去掉 `alert_bot_id`**，
    告警由出事的机器人自己发（凭据与 openid 天然配对）；`Alerter.notify()` 改为按 bot_id；
    冷却按 `bot_id|key` 分桶。配置项 119 → 118。
  - 怎么验证：`test_alerts.py` 重写为按机器人隔离（57 项），含真接口分别给两个机器人
    存不同 openid 后读回核对。
- 2026-11-14：**实现出错告警（此前只是个空配置项）**：
  - 问题：`security.alert_owner_openid` 一直只存在于配置定义里，**没有任何代码读它发消息** ——
    填了也不会收到任何东西。
  - 改了什么：新增 `core/alerts.py`（选定目标、单聊发送、按 key 冷却、失败留痕）与
    `core/alert_checks.py`（每 60 秒体检：机器人离线超 180 秒 / 插件加载失败 / 存储降级），
    运行时 `start()` 挂 `_start_alert_watcher()`。只报严重问题，普通警告不发。
  - 怎么验证：`test_alerts.py`（原 38 项，后重写为 57 项）。
- 2026-11-14：**插件管理页勾选改为写白名单；「添加一行」插到按钮之前**：
  - 问题：插件管理页保存时写的是黑名单（`disabled_names`），而设置页「本机器人启用的插件」
    读白名单（`enabled_names`）—— 勾了插件设置页却显示为空。
    另外新行用 `insertAdjacentHTML('beforeend')` 插到容器末尾，而按钮也在容器里，
    新行跑到了按钮**后面**。
  - 改了什么：改为写 `enabled_names`；4 个添加入口（一行/机器人/任务/指令）都改用
    `beforebegin`，按钮始终在最后。
  - 怎么验证：`test_plugin_scope.py`（19 项）。
- 2026-11-14：**版本号规则改为严格遵循语义化版本 2.0.0，并修正先行版本号解析**：
  - 问题：此前发版一律只加修订号，但 1.3.7/1.3.8 含功能新增，按第 7 条应升次版本号。
    另外 `normalize_version()` 用 `re.match(r"(\d+(?:\.\d+)*)")` **截掉了先行版本号**，
    `1.4.0-beta` 会被当成 `1.4.0`，发 beta 时装过正式版的用户收不到更新。
  - 改了什么：规则写进 `core/version.py` 与 README §10.1，并记录 1.3.7/1.3.8 的历史误标
    （第 3 条：已发布版本不得更改，从 1.4.0 起合规）；
    重写解析以保留先行版本号，按第 11.3/11.4 条实现完整优先层级，`+build` 按第 10 条丢弃。
  - 怎么验证：`test_versioning.py`（36 项），SemVer 官方优先级链逐项通过；
    `test_updater.py` 里 `normalize('1.2.7-beta')` 的期望从 `1.2.7` 改为 `1.2.7-beta`
    （原断言把 bug 固化成了预期）。
- 2026-11-14：**启动日志与体检排版整理**：
  - 改了什么：① 去掉四行的「后台访问地址」框，令牌并入「网页后台已就绪：…?token=…」一行；
    ② 配置安全体检改用纯文本标签 `[严重]/[风险]/[提示]` 并让续行缩进与正文起点严格相等
    （emoji 在终端占 2 列但 `len()` 算 1 字符，用它对齐必然错位）；
    ③ 更新安装不再打印 `====` 横线框，合并成一行；④ `install()` 拿到锁就立刻置为
    `downloading`（此前要等到下载阶段，前端轮询看到 idle 会把按钮重新点亮，
    导致"要点两次更新"）；⑤ 云同步单次完成日志降到 debug，退出前打一行总账。
  - 怎么验证：`test_security_audit.py` [A9]、`test_bot_names.py`、`test_bot_probe.py`。

---

---

**更早的变更记录（2026-10-06 ~ 2026-11-07，共 47 条）见归档：
`docs/PROGRESS-archive-2026-11-15.md`**
