# -*- coding: utf-8 -*-
"""Web 后台（Flask 单端口）

把原来两个程序的后台合成一个站点：
- 左侧统一导航（聊天窗口 / 状态 / 统计 / 设置 / 插件管理 / 日志 / 上下文 / 指令面板 / 群管理 / 关于）；
- 一套鉴权（`web.token`，留空则不校验）；
- 接口按用途分组：`/api/chat/*`（会话与发送）、`/api/admin/*`（运维与配置）、`/api/groups/*`（群管理）。

发送能力（合并版重点）：
- 文本；
- 图片：**链接**（公网 / 本地留存 / 本机地址自动下载再上传）或**本地上传**（multipart 或 base64）；
- 文件：本地上传，平台不支持文件消息时自动退化为发下载链接，并把原因回给页面。
"""

import hashlib
import hmac
import json
import logging
import mimetypes
import os
import queue
import threading
import time
import uuid
from html import escape as _html_escape
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from flask import (Flask, Blueprint, Response, g, jsonify, render_template, request,
                   send_file, send_from_directory, stream_with_context)

from core import config_schema as schema
from core import media_store as media_module
from core.ai_client import redact_text as _ai_redact_text
from core import audit_log
from core import paths
from core import updater as updater_module
from core import version as version_module
from core.cloud_sync import SYNC_PATHS
from core.storage import conversation_key, conv_key_for

logger = logging.getLogger(__name__)


# 静态资源白名单：只放行这些目录/扩展名组合。
# **为什么需要**：Flask 的默认静态路由不做令牌校验（GET 是"安全方法"），
# 而 Werkzeug 的 safe_join 在 Windows NTFS 上曾被报出设备名路径问题
# （GHSA-g6x2-hccm-hh4m / CVE-2026-102598，形如 `NUL:` 的空 ADS 标记设备名
# 可能让请求挂起）。即便升级到已修复版本，静态路由也不该接受任意文件名 ——
# 它只需要服务这几个前端资源。
_STATIC_ALLOWED_SUFFIXES = (".css", ".js", ".png", ".svg", ".ico", ".woff", ".woff2")
# Windows 保留设备名（不区分大小写，且带扩展名也生效：NUL.txt 同样是设备）
_WINDOWS_DEVICE_NAMES = {
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
}
# Windows 还认这些**上标数字**写法：`COM¹` / `COM²` / `COM³` / `LPT¹` 等
# （U+00B9 ¹、U+00B2 ²、U+00B3 ³）。它们不是 ASCII，用字符串精确匹配会漏掉，
# 所以下面先把这些字符归一成普通数字，再判设备名。
_SUPERSCRIPT_DIGITS = {"\u00b9": "1", "\u00b2": "2", "\u00b3": "3"}
# 文件名里**只允许**这些 ASCII 字符：字母、数字、点、横线、下划线。
# 用"允许清单"而不是"禁止清单"：设备名/上标/全角/组合字符等怪写法一律进不来，
# 不必逐个枚举（`COM¹`、`ＣＯＮ`、`NUL`+零宽字符 这类都是这么挡住的）。
_ALLOWED_NAME_CHARS = set(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789._-")


def _normalize_device_stem(text: str) -> str:
    """把文件名主干归一成用于判设备名的形式：上标数字转普通数字 + 转小写。"""
    out = []
    for ch in text:
        out.append(_SUPERSCRIPT_DIGITS.get(ch, ch))
    return "".join(out).lower()


def _is_windows_device_name(stem: str) -> bool:
    """判断某个文件名主干是不是 Windows 保留设备名（含上标数字写法）。"""
    return _normalize_device_stem(stem) in _WINDOWS_DEVICE_NAMES


def _static_path_allowed(filename: str) -> bool:
    """判断静态资源路径是否可以交给 Flask/Werkzeug 去读。

    拒绝：设备名（含 `COM¹` 这类上标写法）、ADS（`name:stream`）、控制字符、
    非 ASCII 字符、反斜杠、`..`、以及不在白名单里的扩展名。
    """
    raw = str(filename or "")
    if not raw or len(raw) > 200:
        return False
    # 反斜杠在 Windows 上是分隔符，Flask 只认正斜杠 → 一律拒绝，避免绕过
    if "\\" in raw:
        return False
    # 冒号：Windows 的 ADS 分隔符（`file.txt:hidden`）与设备名（`NUL:`）
    if ":" in raw:
        return False
    # 控制字符（含 NUL 字节）
    if any(ord(ch) < 32 for ch in raw):
        return False
    # 不允许跳出静态目录
    parts = raw.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    # 只允许 ASCII 字母/数字/点/横线/下划线：上标数字、全角字母、零宽字符等
    # 一律进不来（比逐个枚举设备名可靠）
    if any(ch not in _ALLOWED_NAME_CHARS for ch in raw.replace("/", "")):
        return False
    # 目录名也不能是设备名
    for part in parts[:-1]:
        if _is_windows_device_name(part.split(".")[0]):
            return False
    name = parts[-1]
    lowered = name.lower()
    # 文件名主干是设备名就拒绝（NUL、NUL.txt、con.js、COM¹.js 都算）
    if _is_windows_device_name(name.split(".")[0]):
        return False
    # 尾随空格/点：Windows 会静默去掉，可能造成"看起来不同其实是同一个文件"
    if name != name.rstrip(" ."):
        return False
    return lowered.endswith(_STATIC_ALLOWED_SUFFIXES)


def create_app(config_manager, logger_obj: logging.Logger = None) -> Flask:
    # **不要在这里传 static_folder**：Flask 在构造时就会注册 `/static/<path:filename>`
    # 路由（endpoint=static），之后再改 app.config["static_folder"] 也撤不掉它 ——
    # 那会导致两条同名路由并存，而 Flask 走的是先注册的那条（不带白名单检查）。
    # 静态资源统一由下面的 static_file() 提供（见 _static_path_allowed）。
    app = Flask(__name__, template_folder=paths.TEMPLATE_DIR, static_folder=None)
    # 上传上限：QQ 官方对图片/视频/语音/文件的硬限制都是 200MB，
    # 这里留一点余量给 multipart 包头（业务上限由 send.max_file_mb 再控一次）
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024
    app.config["JSON_AS_ASCII"] = False
    app.config["TEMPLATES_AUTO_RELOAD"] = True

    state: Dict[str, Any] = {"runtime": None, "started_at": time.time()}
    secret = {"token": config_manager.config.str_of("web", "token", default="")}

    # ================================================================== 工具
    def runtime():
        return state.get("runtime")

    def audit(action: str, target: str = "", result: str = "ok", detail=None):
        """记录一条审计日志（谁从哪里做了什么）。

        只记"改变状态或可能造成破坏"的操作；写日志失败不影响业务。
        来源 IP 的取法与令牌失败计数 (`_client_key`) 一致：**默认不信任
        `X-Forwarded-For`**（客户端可伪造），只有开了 `web.trust_proxy` 才采用。
        """
        try:
            trust_proxy = False
            try:
                trust_proxy = config_manager.config.bool_of(
                    "web", "trust_proxy", default=False)
            except Exception:
                trust_proxy = False
            audit_log.record(action, target=target, result=result, detail=detail,
                             client=audit_log.client_of(request, trust_proxy=trust_proxy))
        except Exception as exc:            # 审计绝不能让接口失败
            logger.debug("写审计日志失败：%s", exc)

    # ---- 令牌校验的失败计数（防暴力猜令牌）----
    # 记录"来源 IP → (连续失败次数, 首次失败时间)"。超过阈值就短时间内直接拒绝，
    # 让"本地/局域网里反复试令牌"这条路走不通；正常用户打错一两次不受影响。
    auth_failures: Dict[str, Dict[str, float]] = {}
    AUTH_MAX_FAILURES = 10          # 连续失败多少次开始封锁
    AUTH_WINDOW_SECONDS = 300       # 统计窗口（5 分钟）
    AUTH_BLOCK_SECONDS = 300        # 封锁时长（5 分钟）

    def _client_key() -> str:
        # 不信任 X-Forwarded-For（可由客户端伪造）；只有显式配置了代理才用
        forwarded = ""
        try:
            if config_manager.config.bool_of("web", "trust_proxy", default=False):
                forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        except Exception:
            forwarded = ""
        return forwarded or (request.remote_addr or "unknown")

    def _auth_blocked(key: str) -> bool:
        record = auth_failures.get(key)
        if not record:
            return False
        now = time.time()
        if now - record["first"] > AUTH_WINDOW_SECONDS:
            auth_failures.pop(key, None)       # 窗口过期，重新计数
            return False
        return record["count"] >= AUTH_MAX_FAILURES

    def _note_auth_failure(key: str):
        now = time.time()
        record = auth_failures.get(key)
        if not record or now - record["first"] > AUTH_WINDOW_SECONDS:
            auth_failures[key] = {"count": 1, "first": now}
        else:
            record["count"] += 1
        # 简单上限，防止来源 IP 无限增长
        if len(auth_failures) > 2000:
            for old in list(auth_failures.keys())[:1000]:
                auth_failures.pop(old, None)

    def _token_equal(provided: str, expected: str) -> bool:
        """常数时间比较：避免用 `==` 时通过响应耗时逐字节猜出令牌。

        `hmac.compare_digest` 对**长度不同**的输入仍会提前返回，所以先各自
        取 SHA-256 摘要（固定 32 字节）再比，长度差异也就被抹平了。
        注意不能直接 `compare_digest(str, str)`：非 ASCII 字符会抛 TypeError。
        """
        left = hashlib.sha256(str(provided or "").encode("utf-8")).digest()
        right = hashlib.sha256(str(expected or "").encode("utf-8")).digest()
        return hmac.compare_digest(left, right)

    def check_token() -> Optional[Response]:
        """校验访问令牌：配置了 token 就必须带对（?token= 或 X-Auth-Token）。"""
        expected = secret.get("token") or config_manager.config.str_of("web", "token", default="")
        if not expected:
            return None
        key = _client_key()
        if _auth_blocked(key):
            logger.warning("令牌尝试次数过多，暂时拒绝：%s", key)
            # 取证：因爆破被拒的请求也要留痕
            audit("security.auth_blocked", target=request.path, result="denied",
                  detail={"key": key, "method": request.method})
            return jsonify({"success": False, "auth_required": True,
                            "message": "令牌错误次数过多，请 %d 分钟后再试"
                                       % (AUTH_BLOCK_SECONDS // 60)}), 429
        provided = (request.args.get("token") or request.headers.get("X-Auth-Token") or "").strip()
        cookie_token = (request.cookies.get("qbm_token") or "").strip()
        if _token_equal(provided, expected):
            auth_failures.pop(key, None)       # 成功即清零
            if provided:
                # 让浏览器记住这次令牌（下次不带 ?token= 直接打开也能进；
                # 启动提示里说的"浏览器会记住这次的令牌"靠的就是它）。
                try:
                    g.remember_token = expected
                except Exception:
                    pass
            return None
        if not provided and cookie_token and _token_equal(cookie_token, expected):
            auth_failures.pop(key, None)
            return None
        # **只有「带了令牌但不对」才算一次猜令牌失败**：普通未登录访问（地址里
        # 没带 token、也没 cookie）不计入封锁次数 —— 否则刷新几次页面就会把自己
        # 锁 5 分钟，之后连正确令牌也被拒，很难自查。
        attempt = provided or cookie_token
        if attempt:
            _note_auth_failure(key)
        failures = (auth_failures.get(key) or {}).get("count", 0)
        logger.warning("令牌校验失败（来源 %s，累计 %d 次%s）", key, failures,
                       "" if attempt else "，未带令牌")
        # 取证：失败的鉴权尝试同样留痕（**不记录提供的令牌内容**）
        audit("security.auth_failed", target=request.path, result="denied",
              detail={"key": key, "count": failures, "method": request.method,
                      "had_token": bool(attempt)})
        return jsonify({"success": False, "message": "token 无效或缺失", "auth_required": True}), 401

    def guard():
        """返回 401 或 None，供每个接口调用。"""
        blocked = check_token()
        return blocked

    # ---- CSRF 防护（跨站请求伪造）----
    # 背景：默认配置是「只监听本机 + 不设令牌」，`check_token()` 此时直接放行。
    # 于是任意网页只要用**跨站简单请求**（`Content-Type: text/plain`，不触发预检）
    # POST 到 /api/admin/shutdown 或 /api/admin/update/install，就能让本机浏览器
    # 替它发请求 —— 已实测能真正关掉程序、并进入更新逻辑。
    #
    # 做法：对**所有会改变状态的方法**（POST/PUT/PATCH/DELETE）校验来源。
    #
    # 判定顺序（越靠前越可信）：
    #   1. `Sec-Fetch-Site: same-origin` 或 `none` —— 浏览器自动带、脚本改不了，直接放行。
    #      **`same-site` 不再无条件放行**：同一注册域下的其它站点（另一子域、
    #      共享域名的第三方页面）也是 same-site，它们的 XSS 能直接驱动这里的写接口。
    #      现在 same-site 必须再通过下面的 Origin 精确比对。
    #   2. `Origin` 与本站**完整同源**（scheme + host + port 全等）才放行。
    #   3. 两者都没有（curl / 脚本 / 旧浏览器）：放行 —— 这类请求无法携带浏览器
    #      凭据，不构成 CSRF 攻击面；真正的防护仍是令牌。
    _SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

    # 本机访问的等价写法（同一个端口下视为同源）
    _LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}
    _DEFAULT_PORTS = {"http": 80, "https": 443}

    def _split_origin(value: str):
        """把一个 origin / Host 拆成 (scheme, host, port) 三元组。

        `scheme` 为空表示"来源没给出协议"（如 `Host: 127.0.0.1:8666`），
        这种情况只做 host+port 比较；给出协议时必须三者全等。
        """
        text = str(value or "").strip()
        if not text:
            return None
        if "://" not in text:
            text = "//" + text
        try:
            parsed = urlparse(text)
        except ValueError:
            return None
        host = (parsed.hostname or "").strip().lower()
        if not host:
            return None
        scheme = (parsed.scheme or "").strip().lower()
        try:
            port = parsed.port
        except ValueError:
            return None
        if port is None and scheme in _DEFAULT_PORTS:
            port = _DEFAULT_PORTS[scheme]
        return (scheme, host, port)

    def _origin_candidates():
        """本站被视为可信的 origin 列表（来自本次请求 Host 与配置的对外地址）。"""
        candidates = []
        # 本次请求的 Host：浏览器同源时发的 Origin 会与它完全一致
        try:
            request_origin = "%s://%s" % (request.scheme, request.host or "")
            parsed = _split_origin(request_origin)
            if parsed:
                candidates.append(parsed)
        except Exception:
            pass
        # 反向代理：外部域名与内部 Host 不同，用配置里的对外地址
        try:
            public = config_manager.config.str_of("web", "public_base_url", default="")
            parsed = _split_origin(public)
            if parsed:
                candidates.append(parsed)
        except Exception:
            pass
        return candidates

    def _origin_allowed(origin: str) -> bool:
        """判断 Origin 头是否与本站**完整同源**（协议 + 主机 + 端口都要一致）。

        旧实现有两个缺陷（已在实测中确认）：
          · `candidates` 只存主机名，`origin_host in candidates` 在比较端口之前
            就已经返回 True —— 后面带端口的那段是**够不到的死代码**；
          · 即使执行到那段，循环体也只判断"候选里有没有本机名"，
            **从来没有拿端口做比较**，注释写的"端口也要一致"并不存在。
        现在改为直接比较 (scheme, host, port) 三元组，不再有"先命中主机名就放行"的近路。
        """
        parsed = _split_origin(origin)
        if not parsed:
            return False
        origin_scheme, origin_host, origin_port = parsed
        for candidate in _origin_candidates():
            cand_scheme, cand_host, cand_port = candidate
            # 协议：来源给了就必须相等（http 与 https 是不同源）
            if origin_scheme and cand_scheme and origin_scheme != cand_scheme:
                continue
            # 端口：必须相等（同主机不同端口不是同源）
            if origin_port != cand_port:
                continue
            # 主机：完全相等，或双方都是本机写法（127.0.0.1 / localhost / ::1 视为同一台机器）
            if origin_host == cand_host:
                return True
            if origin_host in _LOCAL_NAMES and cand_host in _LOCAL_NAMES:
                return True
        return False


    def check_csrf() -> Optional[Response]:
        """校验写操作是否来自本站。返回 403 表示拒绝，None 表示放行。"""
        if request.method in _SAFE_METHODS:
            return None
        origin = (request.headers.get("Origin") or "").strip()
        # 浏览器自动带的 Sec-Fetch-Site：脚本无法伪造，最可靠
        site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()

        # 1) 只有 same-origin / none 可以**单独**作为放行依据。
        if site in ("same-origin", "none"):
            return None
        # 2) cross-site 直接拒绝。
        if site == "cross-site":
            return _deny_csrf("拒绝跨站写请求", origin, site)
        # 3) same-site **不能单独放行**：同一注册域下的其它站点（另一子域、
        #    共享域名的第三方页面）也是 same-site，它们的 XSS 可以直接驱动这里的写接口。
        #    必须再通过 Origin 的完整同源比对。
        #    其余情况（没有该头 = 旧浏览器/代理）同样走 Origin 比对。
        if origin:
            if _origin_allowed(origin):
                return None
            return _deny_csrf("拒绝来源不符的写请求", origin, site)
        if site == "same-site":
            # 声称 same-site 却给不出 Origin：无法验证，拒绝
            return _deny_csrf("拒绝无法验证来源的写请求", origin, site)
        # 4) 两者都没有：非浏览器客户端（curl/脚本），CSRF 不适用，放行
        return None

    def _deny_csrf(reason: str, origin: str, site: str) -> Response:
        """统一的 CSRF 拒绝：记日志 + 审计留痕 + 返回 403。"""
        logger.warning("%s：%s %s（Origin=%s, Sec-Fetch-Site=%s）", reason,
                       request.method, request.path, origin or "-", site or "-")
        audit("security.csrf_blocked", target=request.path, result="denied",
              detail={"origin": origin, "sec_fetch_site": site,
                      "method": request.method, "reason": reason})
        return jsonify({"success": False, "cross_site_blocked": True,
                        "message": "已拒绝跨站请求（CSRF 防护）："
                                   "请从本程序的后台页面操作"}), 403


    def _upload_limit_bytes(rt) -> int:
        """单次上传允许读入内存的上限（业务上限，比 HTTP 层的 256MiB 小得多）。"""
        try:
            image_mb = float(rt.config.float_of("send", "max_image_mb", default=6) or 6)
            file_mb = float(rt.config.float_of("send", "max_file_mb", default=8) or 8)
        except Exception:
            image_mb, file_mb = 6.0, 8.0
        # 留 1MB 余量给 multipart 头与 base64 膨胀
        return int(max(image_mb, file_mb, 1.0) * 1024 * 1024) + 1024 * 1024

    def _read_upload_capped(upload, limit: int, chunk: int = 256 * 1024):
        """分块读取上传内容，超过 limit 立刻返回 None（不要先整块读进内存）。"""
        if limit <= 0:
            return upload.read()
        buffer = bytearray()
        while True:
            block = upload.stream.read(chunk)
            if not block:
                break
            buffer.extend(block)
            if len(buffer) > limit:
                return None
        return bytes(buffer)

    def current_bot_id() -> str:
        """当前选中的机器人：显式传 bot 优先，否则用后台选中的那个。

        这样"聊天窗口 / 设置 / 群管理"永远只针对一个机器人，
        不会出现"程序不知道用哪个机器人请求资源"的歧义。
        """
        explicit = (request.values.get("bot") or "").strip()
        if explicit:
            return explicit
        if request.is_json:
            body = request.get_json(silent=True) or {}
            if isinstance(body, dict) and str(body.get("bot_id") or "").strip():
                return str(body["bot_id"]).strip()
        return config_manager.active_bot_id()

    def known_bot(bot_id: str) -> bool:
        """该 id 是不是配置里登记过的机器人（用来识别"页面上的机器人已经过期"）。"""
        candidate = str(bot_id or "").strip()
        if not candidate:
            return False
        rt = runtime()
        if rt is not None and candidate in rt.bots:
            return True
        for item in (config_manager.config.get("bots") or []):
            if isinstance(item, dict) and str(item.get("id") or "").strip() == candidate:
                return True
        return False

    def parse_conv_key(key: str):
        """把 `bot:group:xxx` / `group:xxx` 拆成 (bot_id, type, openid)。"""
        parts = (key or "").split(":")
        if len(parts) >= 3 and parts[1] in ("group", "private", "channel"):
            return parts[0], parts[1], ":".join(parts[2:])
        if len(parts) >= 2 and parts[0] in ("group", "private", "channel"):
            return "", parts[0], ":".join(parts[1:])
        return "", "", ""

    @app.errorhandler(413)
    def too_large(_exc):
        # 文案必须跟着真实上限走：以前写死 64MB，而 MAX_CONTENT_LENGTH 是 256MiB，
        # 用户看到提示会以为上传没到限（审计 SEC-14）。
        limit = int(app.config.get("MAX_CONTENT_LENGTH") or 0)
        size_text = f"{limit // 1048576}MB" if limit else "服务端上限"
        return jsonify({"success": False, "message": f"上传内容过大（服务端上限 {size_text}）"}), 413

    @app.errorhandler(404)
    def not_found(_exc):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "message": "接口不存在"}), 404
        # SPA 的任意前端路由都回落到首页；同样要先过令牌，否则这里就成了绕过入口
        blocked = check_token()
        if blocked:
            return _denied_page(), 401
        return render_template("index.html", boot=boot_payload()), 404

    @app.before_request
    def csrf_guard():
        """全局 CSRF 拦截：写操作先过来源校验，再到各接口自己的令牌检查。

        放在 before_request 而不是逐个接口里加，是为了**不遗漏**：
        新增端点时自动获得防护，不依赖有人记得调用。
        """
        return check_csrf()

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        # 点了什么链接就把令牌带去了哪：这是最常见的"令牌外泄"路径之一，
        # 配合 CSP 一起把能外发请求的口子收紧（审计 SEC-13）。
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "img-src 'self' data: blob: https:; "
            "media-src 'self' data: blob: https:; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; "
            "connect-src 'self'; "            "font-src 'self' data:; "
            "frame-ancestors 'none'; "
            "base-uri 'none'; "
            "form-action 'self'")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    @app.after_request
    def remember_token_cookie(response):
        """带对令牌访问过一次后，让浏览器记住它（下次不带 ?token= 也能进）。

        用 HttpOnly Cookie：JS 读不到、只随同源请求自动带上；SameSite=Lax
        防跨站带 cookie；状态变更接口另有 CSRF 同源校验。
        只在「本次请求主动提供了正确令牌」时设置，不会对普通访问乱发。
        """
        try:
            token = g.pop("remember_token", "")
        except Exception:
            token = ""
        if token:
            response.set_cookie(
                "qbm_token", token, max_age=30 * 24 * 3600,
                httponly=True, samesite="Lax",
                secure=bool(request.is_secure), path="/")
        return response

    # ================================================================== 自动更新
    updater_slot: Dict[str, Any] = {}

    def _updater() -> "updater_module.Updater":
        """整个 app 共用一个更新器（进度状态机在里面，不能每次新建）。"""
        instance = updater_slot.get("instance")
        if instance is None:
            minutes = config_manager.config.int_of(
                "update", "check_interval_minutes", default=30)
            updater_module.CACHE_MINUTES = max(1, int(minutes or 30))
            instance = updater_module.Updater(logger_obj=logger)
            updater_slot["instance"] = instance
        return instance

    def _update_enabled() -> bool:
        return bool(config_manager.config.bool_of("update", "enabled", default=True))

    def boot_payload() -> Dict[str, Any]:
        """注入页面的启动数据（主题、动画、轮询间隔等）。"""
        cfg = config_manager.config
        return {
            "ui": {
                "theme": cfg.str_of("ui", "theme", default="auto"),
                "animation": cfg.str_of("ui", "animation", default="full"),
                "compact": cfg.bool_of("ui", "compact_mode", default=False),
                "bubbles": cfg.bool_of("ui", "message_bubbles", default=True),
                "avatars": cfg.bool_of("ui", "show_avatar", default=True),
                "lightbox": cfg.bool_of("ui", "image_lightbox", default=True),
                "poll_interval_ms": cfg.int_of("ui", "poll_interval_ms", default=2000),
            },
            "limits": {
                "max_image_mb": cfg.float_of("send", "max_image_mb", default=6),
                "max_file_mb": cfg.float_of("send", "max_file_mb", default=8),
                "message_max_length": cfg.int_of("send", "message_max_length", default=4000),
                "page_size": cfg.int_of("web", "page_size", default=200),
            },
            "auth_required": bool(secret.get("token")),
            # 版本号：页面顶栏/关于页/运行状态页都从这里取，避免各处写死
            "version": version_module.__version__,
            "version_display": "v" + version_module.__version__,
            "repo": version_module.REPO_SLUG,
            "repo_url": version_module.REPO_URL,
            # 更新：这里**不联网**，只把缓存里的检查结果带给页面（首屏不能卡在网络）
            "update": {
                "enabled": cfg.bool_of("update", "enabled", default=True),
                "check_on_start": cfg.bool_of("update", "check_on_start", default=True),
                "auto_install": cfg.bool_of("update", "auto_install", default=False),
                "pending_restart": bool(_updater().pending_restart()),
                "last_install": _updater().last_install(),
            },
        }

    # ================================================================== 页面
    def _denied_page(reason: str = "") -> str:
        """未通过令牌校验时返回的极简页面（不含任何后台逻辑与数据）。

        `reason` 用来告诉用户**这次为什么没通过**：没带令牌 / 带了但不匹配 /
        输错次数过多被临时锁定 —— 以前三种情况都只显示同一句话，很难自查。
        """
        note = ""
        if reason:
            note = ('<p class="reason" style="color:#f0b4b4">' +
                    _html_escape(str(reason)) + '</p>')
        return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>需要访问令牌</title>
<style>
  body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
       background:#0f1115;color:#e6e8ee}
  .box{max-width:560px;padding:32px 28px;border:1px solid #2a2f3a;border-radius:14px;
       background:#161a21}
  h1{margin:0 0 12px;font-size:20px}
  p{margin:8px 0;line-height:1.7;color:#b7bdc9}
  code{background:#0b0e13;padding:2px 6px;border-radius:5px;color:#8ab4f8;
       word-break:break-all}
  .tip{margin-top:18px;padding-top:14px;border-top:1px solid #2a2f3a;font-size:13px;color:#8b93a3}
</style></head><body>
<div class="box">
  <h1>🔒 需要访问令牌</h1>
  __NOTE__
  <p>这个后台需要令牌才能打开。请在地址后面加上 <code>?token=你的令牌</code>。</p>
  <p>程序的<b>控制台窗口</b>在每次启动时都会打印带令牌的完整地址，直接复制到浏览器即可。</p>
  <div class="tip">令牌在 <code>config.json</code> 的 <code>web.token</code>，
    也可以在「设置 → 网页后台」里修改。<br>
    注意：令牌要完整复制（不能有省略号或空格）；含特殊字符时请做 URL 编码。<br>
    短时间内输错太多次会被临时锁定约 5 分钟，之后正确令牌也会暂时被拒。</div>
</div>
</body></html>""".replace("__NOTE__", note)

    @app.route("/")
    def index():
        """首页：**没有令牌就不加载页面**，直接返回一个"需要令牌"的极简提示页。

        以前的做法是先正常渲染整个后台，再让页面里的脚本发现 401 后弹提示 ——
        那样没令牌的人能先拿到完整的页面结构与前端代码，体验上也是"先给看再报错"。
        现在改为服务端直接判断：令牌不对就只返回一页提示，绝不下发后台页面。
        """
        blocked = check_token()
        if blocked:
            # check_token() 返回的是 (Response, status) 元组（401 / 429 都是），
            # 不能直接当 Response 用；以前这里统一写成 401，把「输错太多次被锁定」
            # 也显示成普通的「需要访问令牌」，用户根本看不出为什么正确令牌也没用。
            if isinstance(blocked, tuple):
                blocked_resp = blocked[0]
                status = int(blocked[1]) if len(blocked) > 1 else 401
            else:
                blocked_resp = blocked
                status = int(getattr(blocked, "status_code", 401) or 401)
            try:
                data = blocked_resp.get_json(silent=True) or {}
            except Exception:
                data = {}
            provided = (request.args.get("token") or "").strip()
            if status == 429:
                reason = data.get("message") or "令牌错误次数过多，请稍后再试"
            elif provided:
                reason = ("地址里带了令牌，但校验没通过 —— 请确认复制完整"
                          "（没有省略号/空格），特殊字符需要 URL 编码")
            else:
                reason = "当前地址里没有带 token 参数"
            # 状态码照实返回：被临时锁定是 429，其它是 401（页面里已有可读说明）
            return _denied_page(reason), status
        return render_template("index.html", boot=boot_payload())

    @app.route("/health")
    def health():
        """健康检查（供监控/自检使用，同样受令牌保护）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        bots = []
        if rt is not None:
            bots = [{"id": bot.id, "name": bot.name, "online": bot.gateway.ready,
                     "state": bot.gateway.status_text()} for bot in rt.bots.values()]
        return jsonify({
            "status": "ok",
            "uptime_seconds": int(time.time() - state["started_at"]),
            "bots": bots,
            "online": sum(1 for bot in bots if bot["online"]),
            "messages": (rt.store.count() if rt is not None else 0),
            "media_saved": (
                (rt.store.media_stats().get("done") or {}).get("count", 0) if rt is not None else 0),
            "ai_usable": bool(rt is not None and rt.ai_status().get("usable")),
        })

    # ---------------- 静态资源（受限） ----------------
    # **endpoint 必须叫 `static`**：模板里写的是 `url_for('static', filename=...)`，
    # 而 `Flask(static_folder=None)` 之后 Flask 不再注册 `static` 端点。
    # 不显式指定的话，这个路由的端点名会是函数名 `static_file`，
    # `url_for('static')` 就会抛 BuildError —— 整个首页渲染失败、返回 500
    # （页面直接打不开，但所有接口测试都是绿的，很难发现）。
    @app.route("/static/<path:filename>", endpoint="static")
    def static_file(filename: str):
        """前端资源（CSS/JS/图标）。

        **为什么不直接用 Flask 自动注册的静态路由**：
        Flask 的默认静态路由不经过令牌校验（GET 属于"安全方法"，CSRF 钩子直接放行），
        而它最终交给 Werkzeug 做路径解析。Werkzeug <3.1.9 在 Windows NTFS 上
        存在设备名路径问题（GHSA-g6x2-hccm-hh4m / CVE-2026-102598）：
        形如 `NUL:` 的空 ADS 标记设备名会让请求挂起，拖垮服务可用性。

        这里做两件事：
          1. 路径先过 `_static_path_allowed()` 白名单（拒设备名 / ADS / 控制字符 /
             反斜杠 / `..` / 非白名单扩展名），**不合法的请求根本不会碰到文件系统**；
          2. 直接用 `send_from_directory` 并限定在 `paths.STATIC_DIR` 内。
        即便装上已修复的 Werkzeug，这层白名单也把攻击面收窄到"只能取这几个前端文件"。
        """
        if not _static_path_allowed(filename):
            logger.debug("拒绝可疑的静态资源路径：%r", filename)
            return jsonify({"success": False, "message": "资源不存在"}), 404
        try:
            return send_from_directory(paths.STATIC_DIR, filename)
        except Exception:
            # 不存在 / 是目录 / 读不了，一律 404（不泄漏细节）
            return jsonify({"success": False, "message": "资源不存在"}), 404

    # ---------------- 静态媒体 ----------------
    @app.route("/media/<path:filename>")
    def media_file(filename: str):
        """返回本地留存的媒体文件（QQ 链接会过期，本地副本不受影响）。

        安全要点（原审计 SEC-02 / SEC-04 / NEW-05）：
        - **必须过令牌校验**：媒体目录里是聊天里的图片和文件，属隐私数据；
          以前这里没有 check_token()，且文件名常常就是原文件名（可预测）。
          注意前端用 `<img src="/media/...">` 直接引用，带不了自定义请求头，
          所以这里允许 `?token=`（页面本身也是这么拿令牌的）。
        - **SVG 一律强制下载**：SVG 能被浏览器当 HTML 解析执行脚本，
          同源下就是 XSS（后台能发消息、改配置）。SVG 不是聊天里常见的图片格式，
          强制 as_attachment 对正常使用无影响。
        """
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        base = paths.MEDIA_DIR
        if rt is not None:
            base = rt.media.media_dir
        safe = media_module.safe_name(filename)
        full = os.path.join(base, safe)
        if not os.path.isfile(full):
            return jsonify({"success": False, "message": "文件不存在"}), 404
        mime, _ = mimetypes.guess_type(full)
        ext = os.path.splitext(safe)[1].lower()
        is_svg = ext == ".svg" or (mime or "").lower() == "image/svg+xml"
        if is_svg:
            # 不内联：避免同源脚本执行。统一按二进制下载出去。
            return send_file(full, mimetype="application/octet-stream",
                             download_name=safe, as_attachment=True, conditional=True)
        return send_file(full, mimetype=mime or "application/octet-stream",
                         download_name=safe, conditional=True)

    @app.route("/api/chat/image")
    def image_proxy():
        """图片代理：解决 QQ 图片的防盗链/过期问题（只允许媒体域名）。"""
        blocked = check_token()
        if blocked:
            return blocked
        url = (request.args.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return jsonify({"success": False, "message": "url 必须是 http/https 地址"}), 400
        host = (urlparse(url).hostname or "").lower()
        if not any(host == suffix or host.endswith("." + suffix)
                   for suffix in media_module.ALLOWED_HOST_SUFFIX):
            return jsonify({"success": False,
                            "message": "仅支持腾讯系媒体域名（*.qq.com / *.qpic.cn 等）"}), 400
        rt = runtime()
        try:
            blob, content_type = (rt.media.fetch(url) if rt else (b"", ""))
        except Exception as exc:
            return jsonify({"success": False, "message": f"图片拉取失败：{exc}"}), 502
        if not blob:
            return jsonify({"success": False, "message": "图片拉取失败"}), 502
        mime = (content_type or "").split(";")[0].strip() or "image/png"
        response = Response(blob, mimetype=mime)
        response.headers["Cache-Control"] = "public, max-age=1800"
        return response

    # ================================================================== 实时推送
    @app.route("/api/chat/stream")
    def chat_stream():
        """SSE 实时推送（新消息、状态变化）。前端断线时回退到轮询。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        client_queue: "queue.Queue" = queue.Queue(maxsize=200)

        def on_event(event: Dict[str, Any]):
            try:
                client_queue.put_nowait(event)
            except queue.Full:
                pass

        @stream_with_context
        def generate():
            if rt is not None:
                rt.subscribe(on_event)
            try:
                yield "retry: 3000\n\n"
                while True:
                    try:
                        event = client_queue.get(timeout=20)
                        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    except queue.Empty:
                        yield ": ping\n\n"
            finally:
                if rt is not None:
                    rt.unsubscribe(on_event)

        return Response(generate(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ================================================================== 聊天接口
    @app.route("/api/chat/conversations")
    def chat_conversations():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        bot_id = current_bot_id()
        conversations = rt.public_conversations(bot_id)
        unread = rt.store.unread(bot_id)
        for item in conversations:
            item["unread"] = unread.get(item["key"], 0)
        return jsonify({
            "success": True,
            "conversations": conversations,
            "bots": [bot.status() for bot in rt.bots.values()],
            "unread_total": sum(unread.values()),
            "storage": "sqlite" if rt.store.__class__.__name__ == "SQLiteStore" else "memory",
        })

    @app.route("/api/chat/messages")
    def chat_messages():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        key = (request.args.get("key") or "").strip()
        if not key:
            return jsonify({"success": False, "message": "需要 key 参数"}), 400
        limit = request.args.get("limit", type=int) or config_manager.config.int_of(
            "web", "page_size", default=200)
        before_id = request.args.get("before", type=int)
        messages = rt.store.get_conversation(key, limit=limit, before_id=before_id)
        conv = rt.store.conversation(key)
        # 群聊里"能不能撤回别人发的消息"取决于机器人是不是管理员，
        # 这里把身份一并给前端（有缓存；未知时后台补查一次），按钮文案据此提示
        group_role = ""
        if (conv or {}).get("type") == "group":
            group_openid = (conv or {}).get("group_openid") or ""
            group_role = rt.warm_group_role((conv or {}).get("bot_id") or "", group_openid)
        return jsonify({
            "success": True,
            "key": key,
            "count": len(messages),
            "messages": rt.public_messages(messages),
            "has_more": bool(before_id and messages),
            "group_role": group_role,
            "can_recall_members": group_role in ("owner", "admin"),
            "conversation": {
                "key": key, "name": (conv or {}).get("username") or "",
                "message_count": (conv or {}).get("message_count") or 0,
                "type": (conv or {}).get("type") or "",
            },
        })

    @app.route("/api/chat/send", methods=["POST"])
    def chat_send():
        """统一发送接口：文本 / 图片链接 / 图片上传 / 文件上传。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503

        form = request.form if request.form else {}
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            payload = {}

        def field(name: str, default: str = "") -> str:
            value = form.get(name)
            if value is None:
                value = payload.get(name)
            return default if value is None else str(value)

        target_type = (field("targetType") or field("target_type") or "").strip()
        openid = field("openid").strip()
        content = field("content")
        reply_msg_id = (field("msg_id") or "").strip()
        image_url = (field("image_url") or "").strip()
        bot_id = (field("bot_id") or field("bot")).strip()
        # 发送格式（Markdown / 纯文本）：留空 = 按该机器人的配置走（见 .recon/md-plan.md 1.4）。
        # 只有纯文本分支会用到它，图片/文件分支一律不带格式。
        send_format = (field("format") or "").strip().lower()
        if send_format not in ("", "text", "markdown"):
            return jsonify({"success": False, "message": "format 只能是 text 或 markdown"}), 400

        if target_type in ("group", "群聊"):
            target_type = "group"
        elif target_type in ("private", "c2c", "私聊"):
            target_type = "private"
        else:
            return jsonify({"success": False, "message": "targetType 必须是 group 或 private"}), 400
        if not openid or len(openid) > 128 or any(ch.isspace() for ch in openid):
            return jsonify({"success": False, "message": "openid 无效"}), 400

        # ---------------- 取上传内容（multipart 优先，其次 base64/DataURL） ----------------
        upload = request.files.get("file") or request.files.get("image")
        blob: Optional[bytes] = None
        file_name = ""
        if upload is not None and upload.filename:
            file_name = media_module.safe_name(upload.filename)
            # 审计 SEC-08：`MAX_CONTENT_LENGTH` 是 HTTP 层上限（256MiB），
            # 这里再按业务上限（send.max_file_mb / max_image_mb）限制**读入内存的量**，
            # 超限直接拒绝，而不是先整个读进来再判断。
            blob = _read_upload_capped(upload, _upload_limit_bytes(rt))
            if blob is None:
                return jsonify({"success": False,
                                "message": f"文件过大：超过上限 "
                                           f"{_upload_limit_bytes(rt) // 1048576}MB"}), 413
        else:
            data_b64 = field("file_data") or field("image_data")
            if data_b64:
                try:
                    blob, _mime, ext = rt.media.decode_data_url(data_b64)
                except ValueError as exc:
                    return jsonify({"success": False, "message": str(exc)}), 400
                file_name = media_module.safe_name(field("file_name") or field("image_name")
                                                   or f"upload{ext}")
        if blob is not None and not file_name:
            file_name = f"upload_{uuid.uuid4().hex[:8]}"

        if not content and not image_url and blob is None:
            return jsonify({"success": False, "message": "消息内容不能为空"}), 400
        limit = config_manager.config.int_of("send", "message_max_length", default=4000)
        if len(content) > limit:
            return jsonify({"success": False, "message": f"文本过长（最多 {limit} 字）"}), 400

        is_image = bool(blob is not None and (
            file_name.lower().endswith(tuple(media_module.IMAGE_EXT))
            or (field("as_image") in ("1", "true", "yes"))))
        # 只按扩展名判断是不够的：把 .exe 改名成 .png 也会被当图片发出去，
        # 到了 QQ 那边多半以"文件类型不符"失败。这里再看一眼文件头（魔数）。
        image_note = ""
        forced_image = field("as_image") in ("1", "true", "yes")
        if blob is not None and is_image:
            mime, ext = media_module.sniff_image_type(blob)
            if not mime:
                if forced_image:
                    return jsonify({"success": False,
                                    "message": "这个文件的内容不是图片（缺少图片文件头），"
                                               "即使扩展名是图片也无法作为图片发送；"
                                               "请去掉「按图片发送」或改用文件发送"}), 400
                is_image = False
                image_note = "扩展名像图片但内容不是图片，已按普通文件发送"
                logger.warning("上传内容与扩展名不符（%s），按文件处理", file_name)
            else:
                file_name = os.path.splitext(file_name)[0] + (ext or "")
        # 本地留存的文件，发送时如果带图片后缀也按图片走
        try:
            if blob is not None and is_image:
                result = rt.send_image(target_type, openid, blob=blob, file_name=file_name,
                                       content=content, bot_id=bot_id, reply_msg_id=reply_msg_id)
                return jsonify({"success": True, "mode": "image", "data": result.get("info") or {},
                                "image_url": result.get("image_url") or "",
                                "note": "；".join(
                                    item for item in (image_note, result.get("note") or "")
                                    if item)})
            if blob is not None:
                result = rt.send_file(target_type, openid, blob, file_name, content=content,
                                      bot_id=bot_id, reply_msg_id=reply_msg_id)
                return jsonify({"success": True, "mode": result.get("mode") or "file",
                                "data": result.get("info") or {},
                                "file_url": result.get("file_url") or "",
                                "link": result.get("link") or "",
                                "note": "；".join(
                                    item for item in (image_note, result.get("note") or "")
                                    if item)})
            if image_url:
                result = rt.send_image(target_type, openid, image_url=image_url, content=content,
                                       bot_id=bot_id, reply_msg_id=reply_msg_id)
                return jsonify({"success": True, "mode": "image_link",
                                "data": result.get("info") or {},
                                "image_url": result.get("image_url") or "",
                                "note": result.get("note") or ""})
            info = rt.send_text(target_type, openid, content, bot_id=bot_id,
                                reply_msg_id=reply_msg_id, fmt=send_format)
            return jsonify({"success": True, "mode": "text", "data": info,
                            "format": str(info.get("format") or send_format or "text"),
                            # 正文里有 @/指令标签时后端会自动改用 markdown（见 Runtime.send_text）
                            "auto_format": bool(info.get("auto_format")),
                            "note": info.get("_note") or ""})
        except ValueError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400
        except Exception as exc:
            logger.error("发送失败: target=%s openid=%s 错误=%s", target_type, openid, exc)
            message = f"发送失败：{exc}"
            if "上传URL错误" in str(exc) or "40093010" in str(exc):
                message += "（QQ 无法下载该图片链接，可改用本地上传发送）"
            return jsonify({"success": False, "message": message}), 502

    @app.route("/api/chat/clear", methods=["POST"])
    def chat_clear():
        """清空聊天记录：必须带 key（按会话清空）或 all=true（清空全部）。

        前端会做“二次点击确认”，服务端这里也再次校验参数，避免误调用清空全部。
        """
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        payload = request.get_json(silent=True) or {}
        key = str(payload.get("key") or request.args.get("key") or "").strip()
        clear_all = bool(payload.get("all")) and not key
        if not key and not clear_all:
            return jsonify({"success": False,
                            "message": "需要指定要清空的会话（key），或显式传 all=true 清空全部"}), 400
        # 清空只作用于"当前机器人"：不传 bot_id 时不再清所有机器人的记录/上下文
        bot_id = str(payload.get("bot_id") or "").strip() or current_bot_id()
        removed = rt.clear_messages(key if not clear_all else "", bot_id=bot_id)
        label = key if key else f"当前机器人（{bot_id or '未知'}）的全部会话"
        return jsonify({"success": True, "cleared": label, "removed": removed, "bot_id": bot_id,
                        "message": f"已清空 {label} 的聊天记录（{removed} 条）；"
                                   "其它机器人的记录未受影响"})

    @app.route("/api/chat/read", methods=["POST"])
    def chat_read():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        payload = request.get_json(silent=True) or {}
        rt.store.mark_read(str(payload.get("key") or "").strip())
        return jsonify({"success": True})

    @app.route("/api/chat/raw")
    def chat_raw():
        """查看某条消息的原始事件（排查表情包/引用结构用）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        key = (request.args.get("key") or "").strip()
        msg_id = (request.args.get("msg_id") or "").strip()
        if rt is None or not key or not msg_id:
            return jsonify({"success": False, "message": "需要 key 与 msg_id"}), 400
        raw = rt.store.get_raw_event(key, msg_id)
        if not raw:
            return jsonify({"success": False, "message": "没有该消息的原始数据"}), 404
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        return jsonify({"success": True, "raw": raw, "parsed": parsed})

    @app.route("/api/chat/group_name", methods=["POST"])
    def chat_group_name():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        payload = request.get_json(silent=True) or {}
        openid = str(payload.get("openid") or "").strip()
        if not openid:
            return jsonify({"success": False, "message": "缺少 openid"}), 400
        result = rt.group_manager.refresh_group_name(
            openid, str(payload.get("bot_id") or "").strip() or current_bot_id())
        status = 200 if result.get("success") else 502
        return jsonify(result), status

    @app.route("/api/chat/media")
    def chat_media():
        """媒体留存列表（网页「媒体」面板与调试用）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        items = rt.store.list_media(
            limit=request.args.get("limit", type=int) or 100,
            conv_key=(request.args.get("key") or "").strip(),
            state=(request.args.get("state") or "").strip())
        for item in items:
            item["local_url"] = rt.media.local_url(item.get("local_name") or "")
            try:
                full = os.path.join(rt.media.media_dir, item.get("local_name") or "")
                item["exists"] = os.path.isfile(full)
            except Exception:
                item["exists"] = False
        return jsonify({"success": True, "media": items, "stats": rt.store.media_stats()})

    @app.route("/api/chat/alias", methods=["GET", "POST"])
    def chat_alias():
        """手动给 openid 起名（QQ 私聊事件经常不返回昵称，这是唯一的可靠办法）。

        GET  ：返回全部别名 {openid: 名字}
        POST ：{openid, name} 设置名字；name 为空表示删除别名
        """
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        if request.method == "GET":
            return jsonify({"success": True, "aliases": rt.store.aliases()})
        payload = request.get_json(silent=True) or {}
        openid = str(payload.get("openid") or "").strip()
        if not openid:
            return jsonify({"success": False, "message": "缺少 openid"}), 400
        name = str(payload.get("name") or "").strip()
        rt.store.set_alias(openid, name)
        rt.broadcast({"type": "conversations_changed"})
        return jsonify({"success": True,
                        "message": (f"已命名为「{name}」" if name else "已清除自定义名称")})

    @app.route("/api/chat/participants")
    def chat_participants():
        """列出所有出现过的用户（用于在设置/聊天页批量命名）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        aliases = rt.store.aliases()
        seen: Dict[str, Dict[str, Any]] = {}
        for conv in rt.store.conversations(limit=2000):
            if conv.get("type") == "group":
                continue
            openid = conv.get("openid") or ""
            if not openid:
                continue
            entry = seen.setdefault(openid, {
                "openid": openid,
                "alias": aliases.get(openid, ""),
                "detected_name": rt.lookup_name(openid),
                "message_count": 0,
                "last_time": "",
                "bots": [],
            })
            entry["message_count"] += int(conv.get("message_count") or 0)
            if (conv.get("last_time") or "") > entry["last_time"]:
                entry["last_time"] = conv.get("last_time") or ""
            bot_id = conv.get("bot_id") or ""
            if bot_id and bot_id not in entry["bots"]:
                entry["bots"].append(bot_id)
            entry["display"] = entry["alias"] or entry["detected_name"] or rt.short_label(openid)
        people = sorted(seen.values(), key=lambda item: -item["message_count"])
        return jsonify({"success": True, "participants": people,
                        "hint": "QQ 私聊事件通常不返回昵称，可在这里给用户起个名字，"
                                "起名后会显示在聊天窗口与会话列表里"})

    # ================================================================== 群 @ 候选名单
    @app.route("/api/chat/mentions")
    def chat_mentions():
        """群聊 @ 候选名单：群成员缓存 + 最近在群里说过话的人。

        官方「@某人」只支持**群聊 / 文字子频道**，且必须用成员 openid 拼
        `<qqbot-at-user id="openid" />` 嵌进正文；官方群成员接口要求机器人是群管理员，
        拉不到时用「最近发言者」兜底，保证普通群里也能 @ 到人。
        """
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        group_openid = (request.args.get("group") or request.args.get("group_openid") or "").strip()
        if not group_openid:
            return jsonify({"success": False, "message": "缺少 group（群 openid）"}), 400
        bot_id = current_bot_id()
        refresh = request.args.get("refresh") in ("1", "true", "yes")
        names = rt.store.user_names()
        aliases = rt.store.aliases()
        found: Dict[str, Dict[str, Any]] = {}

        def add(openid: str, name: str = "", role: str = "", source: str = ""):
            value = str(openid or "").strip()
            if not value:
                return
            entry = found.setdefault(value, {"openid": value, "name": "", "role": "",
                                             "sources": []})
            if not entry["name"]:
                resolved = ((name or "").strip() or aliases.get(value) or names.get(value)
                            or rt.lookup_name(value) or "")
                if resolved:
                    entry["name"] = str(resolved)[:60]
            if role and not entry["role"]:
                entry["role"] = str(role)
            if source and source not in entry["sources"]:
                entry["sources"].append(source)

        member_error = ""
        try:
            data = rt.group_manager.members(group_openid, bot_id, refresh=refresh)
            member_error = str(data.get("api_error") or "")
            for item in data.get("members") or []:
                if isinstance(item, dict):
                    add(item.get("member_openid") or item.get("openid"),
                        item.get("username") or item.get("nickname") or "",
                        item.get("role") or "", "member")
        except Exception as exc:                       # 拉成员失败不该让 @ 功能整体不可用
            member_error = str(exc)
            logger.debug("读取群成员失败：%s", exc)
        try:
            conv_key = conv_key_for(bot_id, "group", group_openid, "")
            for row in rt.store.recent_senders(conv_key, limit=200):
                add(row.get("openid"), row.get("username") or "", "", "recent")
        except Exception as exc:
            logger.debug("读取最近发言者失败：%s", exc)

        def sort_key(item: Dict[str, Any]):
            role = str(item.get("role") or "").lower()
            rank = 0 if role in ("owner", "admin", "administrator") else 1
            return (rank, item.get("name") or item.get("openid") or "")

        people = []
        for item in sorted(found.values(), key=sort_key):
            people.append({"openid": item["openid"],
                           "name": item["name"] or rt.short_label(item["openid"]),
                           "role": item["role"],
                           "sources": item["sources"]})
        return jsonify({
            "success": True,
            "group_openid": group_openid,
            "bot_id": bot_id,
            "members": people,
            "count": len(people),
            "member_api_error": member_error,
            "hint": "选中后会在输入框插入官方的 @ 标签（只有群聊支持 @ 某人）；"
                    "成员接口需要机器人是群管理员，拉不到时会用「最近在群里说过话的人」兜底",
        })

    # ================================================================== 运维接口

    @app.route("/api/admin/status")
    def admin_status():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        # 带上当前选中的机器人：「内置 AI」那一格要按这个机器人的有效配置报，
        # 否则切换机器人后它永远不变（用户看到的"切了机器人也不改"）。
        status = rt.status(current_bot_id())
        status["success"] = True
        status["queue_detail"] = rt.processor.queue_detail()
        status["logs"] = _log_tail(60)
        status["version"] = _version()
        status["web_url"] = rt.web_url
        status["bind"] = {"host": rt.bind_host, "port": rt.bind_port}
        return jsonify(status)

    def _log_tail(lines: int = 60) -> str:
        """最近若干行日志（跟着 /api/admin/status 一起返回网页）。

        **必须脱敏**（审计 SEC-11 / NEW-06）：AI 错误正文会被写进日志，
        服务商回显请求内容时日志里就可能有密钥；这个字段和 `ai.last_error`
        是同一个响应里的两条外泄路径。
        """
        holder = state.get("log_manager")
        if holder is None:
            return ""
        try:
            data = holder.read_tail(limit=lines)
            raw = "\n".join(data.get("lines") or [])
            return _redact(raw)
        except Exception:
            return ""

    def _redact(text: str) -> str:
        """把日志文本里的密钥/令牌抹掉（尽量覆盖配置中已知的密钥值）。"""
        secrets = []
        try:
            rt = runtime()
            cfg = config_manager.config
            secrets.append(cfg.str_of("ai", "api_key", default=""))
            secrets.append(cfg.str_of("web", "token", default=""))
            secrets.append(cfg.str_of("cloud_sync", "api_token", default=""))
            for bot in (cfg.get("bots") or []):
                if isinstance(bot, dict):
                    secrets.append(str(bot.get("app_secret") or ""))
            if rt is not None:
                for bot_id in list(getattr(rt, "bots", {}) or {}):
                    try:
                        secrets.append(rt.bot_config(bot_id).str_of("ai", "api_key", default=""))
                    except Exception:
                        pass
        except Exception:
            pass
        return _ai_redact_text(text, *[s for s in secrets if s])

    @app.route("/api/admin/stats")
    def admin_stats():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        summary = rt.stats.summary()
        summary["success"] = True
        summary["storage"] = rt.store.stats_summary()
        return jsonify(summary)

    @app.route("/api/admin/config", methods=["GET", "POST"])
    def admin_config():
        if request.method == "GET":
            blocked = check_token()
            if blocked:
                return blocked
            payload = config_manager.payload()
            payload["success"] = True
            rt = runtime()
            if rt is not None:
                payload["runtime_web"] = {
                    "url": rt.web_url,
                    "host": rt.bind_host,
                    "port": rt.bind_port,
                    "note": "这是程序**实际**在用的地址；改「监听端口/地址」需要重启程序才生效",
                }
            return jsonify(payload)

        blocked = check_token()
        if blocked:
            return blocked
        body = request.get_json(silent=True) or {}
        incoming = body.get("config") if isinstance(body.get("config"), dict) else body
        if not isinstance(incoming, dict):
            return jsonify({"success": False, "message": "请求体需要是配置对象或 {config: {...}}"}), 400
        # 设置页作用于"当前选中的机器人"：按机器人的分组写进它的覆盖。
        # 注意：`bot_id="   "` 是 truthy，所以必须先 strip 再判空——否则纯空白会被当成
        # 一个"有效 id"传下去，apply_incoming 里 `if bot_id` 判假，per-bot 段
        # （panels / ai / reply / filters / features / send / scheduler）就会被静默
        # 写进**全局**配置，等于一次性改了所有机器人。
        requested_bot = str(body.get("bot_id") or "").strip()
        # 没带 id（或只带了空白）→ 回退到后台当前选中的机器人；
        # active_bot_id() 自己会跳过已被删除的 id。
        target_bot = requested_bot or str(config_manager.active_bot_id() or "").strip()
        has_per_bot = any(schema.is_per_bot(path) for path in schema.flatten(incoming))
        if target_bot and not known_bot(target_bot):
            # 页面缓存的机器人已经不存在：宁可报错让用户刷新，也不静默把保存丢进全局
            return jsonify({"success": False,
                            "message": f"未知机器人 {target_bot}："
                                       "请刷新页面后在左上角重新选择机器人"}), 400
        if not requested_bot and has_per_bot and (config_manager.config.get("bots") or []):
            # 请求里没有可用的机器人 id（缺失，或只给了空白/纯空格的 bot_id），却带着
            # per-bot 段：此时**不能**按"当前选中"猜——页面过期时会静默改错机器人，
            # 而 apply_incoming(incoming, "") 更会把 per-bot 段写进全局、串到所有机器人。
            return jsonify({"success": False,
                            "message": "这个请求包含「每个机器人自己的设置」，但没带机器人 id："
                                       "请刷新页面后在左上角选择机器人再保存"}), 400
        # 配置里一个机器人都没有时 target_bot 必然为空，per-bot 段照旧写全局（兜底，不拦）
        try:
            applied, need_restart, changed = config_manager.apply_incoming(incoming, target_bot)
        except Exception as exc:
            audit("config.update", target=target_bot or "global", result="failed",
                  detail={"error": str(exc)})
            return jsonify({"success": False, "message": str(exc)}), 400
        # 审计：只记"改了哪些配置项"，**不记具体值**（里面可能有令牌/密钥）
        if changed:
            audit("config.update", target=target_bot or "global",
                  detail={"changed": list(changed)[:40],
                          "need_restart": list(need_restart)[:20]})
        rt = runtime()
        hot = []
        if rt is not None and changed:
            try:
                hot = rt.on_config_changed(source="网页设置")
            except Exception as exc:
                logger.error("配置热更新失败: %s", exc)
        secret["token"] = config_manager.config.str_of("web", "token", default="")

        # 保存了机器人账号 → 用凭据去平台把「显示名称」同步下来。
        # 名称以开放平台为准，不信任页面传来的值；失败不影响保存结果。
        if any(str(item) == "bots" for item in changed):
            try:
                from core import bot_names
                new_names = bot_names.refresh_names(
                    config_manager, config=config_manager.config,
                    logger_obj=logger, force=True)
                for bot_id, name in (new_names or {}).items():
                    audit("config.bot_name", target=bot_id, detail={"name": name})
            except Exception as exc:
                logger.debug("保存后同步机器人名称失败：%s", exc)

        # 指令面板是注册在 QQ 服务器上的，改完必须重新注册，否则"保存了但不生效"
        panels_result = None
        panels_note = ""
        if rt is not None and any(str(item).split("（")[0].startswith("panels")
                                  for item in changed):
            try:
                panels_result = rt.register_command_panels()
                ok_count = sum(1 for item in panels_result.values()
                               if isinstance(item, dict) and not item.get("skipped")
                               and not item.get("error"))
                skipped = [item.get("skipped") for item in panels_result.values()
                           if isinstance(item, dict) and item.get("skipped")]
                if ok_count:
                    panels_note = f"指令面板已按新配置重新注册（{ok_count} 个机器人）。"
                elif skipped:
                    panels_note = "指令面板未注册：" + "；".join(str(text) for text in skipped) + "。"
            except Exception as exc:
                logger.error("重新注册指令面板失败: %s", exc)
                panels_result = {"error": str(exc)}
                panels_note = f"指令面板重新注册失败：{exc}"

        # 改了端口/地址：进程不会自动换端口，必须把"现在该访问哪个地址"讲清楚
        restart_notice = ""
        if rt is not None and any(
                item in ("web.port", "web.host") for item in changed):
            want = (f"{config_manager.config.str_of('web', 'host', default='127.0.0.1')}:"
                    f"{config_manager.config.int_of('web', 'port', default=8666)}")
            restart_notice = (
                f"⚠️ 你改了网页监听地址（{want}），但它需要重启程序才生效。"
                f"当前程序仍监听在 {rt.bind_host}:{rt.bind_port}，请继续用 {rt.web_url} 访问；"
                f"重启后请改用新地址。"
                if rt.bind_port else
                f"⚠️ 网页监听地址已改为 {want}，需要重启程序才生效。")

        payload = config_manager.payload()
        if rt is not None:
            payload["runtime_web"] = {
                "url": rt.web_url, "host": rt.bind_host, "port": rt.bind_port,
                "note": "这是程序实际在用的地址；改端口/地址需要重启才生效",
            }
        payload.update({
            "success": True,
            "changed": changed,
            "hot_applied": hot,
            "need_restart": need_restart,
            "restart_notice": restart_notice,
            "panels": panels_result,
            "message": ("已保存。" if changed else "没有变化。")
                       + (f"已热更新 {len(hot)} 项；" if hot else "")
                       + (panels_note if panels_note else "")
                       + (f"需重启生效：{'、'.join(need_restart)}。" if need_restart else ""),
        })
        if restart_notice:
            logger.warning("%s", restart_notice)
        return jsonify(payload)

    @app.route("/api/admin/plugins")
    def admin_plugins():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        manager = rt.plugin_manager
        # 自愈：万一插件目录不是绝对路径（老实例/手工构造），这里按程序根目录纠正
        if manager.plugin_dir and not os.path.isabs(manager.plugin_dir):
            manager.plugin_dir = os.path.join(paths.BASE_DIR, manager.plugin_dir)
        # 按机器人隔离：返回"当前选中的机器人"能用的插件（供页面打勾）
        bot_id = current_bot_id()
        plugins = manager.list_plugins()
        allowed = manager.allowed_names(bot_id)          # None = 不限制（全部可用）
        bot_allowed = {}
        for info in plugins:
            name = str(info.get("name") or "")
            bot_allowed[name] = True if allowed is None else (name in allowed)
        bot_entry = next((item for item in (config_manager.config.get("bots") or [])
                          if isinstance(item, dict) and str(item.get("id")) == bot_id), None)
        return jsonify({
            "success": True,
            "enabled": config_manager.config.bool_of("plugins", "enabled", default=True),
            "plugins": plugins,
            "dir": manager.plugin_dir,
            "data_dir": manager.data_dir,
            "diagnostics": manager.diagnostics(),
            "bot_id": bot_id,
            "bot_name": str((bot_entry or {}).get("name") or bot_id),
            "bots": [{"id": str(item.get("id") or ""), "name": str(item.get("name") or ""),
                      "enabled": bool(item.get("enabled"))}
                     for item in (config_manager.config.get("bots") or [])
                     if isinstance(item, dict)],
            "bot_allowed": bot_allowed,
            "bot_policy": manager.bot_policy(bot_id),
        })

    @app.route("/api/admin/plugins/bot", methods=["POST"])
    def admin_plugins_bot():
        """按机器人设置"启用哪些插件"（每个机器人可以跑不同的插件）。

        请求：`{"bot_id": "...", "allowed": ["插件名", ...]}`。
        服务端把它写成该机器人的**白名单**（`plugins.enabled_names`）——
        与插件管理页的勾选状态一一对应，设置页的「本机器人启用的插件」能直接看到。
        勾满全部插件 = 两个名单都清空（该机器人不限制）。插件名必须是当前已加载的插件。
        """
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        bot_id = str(body.get("bot_id") or "").strip()
        if not bot_id:
            return jsonify({"success": False,
                            "message": "没带机器人 id：请刷新页面后在左上角重新选择机器人"}), 400
        if not known_bot(bot_id):
            return jsonify({"success": False, "message": f"未知机器人 {bot_id}：请刷新页面后重试"}), 400
        raw = body.get("allowed")
        if not isinstance(raw, list):
            return jsonify({"success": False,
                            "message": "allowed 需要是插件名数组（例如 [\"astrbot_plugin_dice\"]）"}), 400
        manager = rt.plugin_manager
        known = [str(name) for name in manager.names()]
        allowed: List[str] = []
        for item in raw:
            name = str(item or "").strip()
            if name and name not in allowed:
                allowed.append(name)
        unknown = [name for name in allowed if name not in known]
        if unknown:
            return jsonify({"success": False,
                            "message": f"未知插件：{'、'.join(unknown)}（请先点「重载」重新扫描）"}), 400
        if set(allowed) >= set(known):
            enabled_names: List[str] = []
            disabled_names: List[str] = []
        else:
            # **写白名单（enabled_names）而不是黑名单**：
            # 设置页的「本机器人启用的插件」读的就是 enabled_names，
            # 以前这里统一写黑名单，导致插件管理页勾了插件、设置页却显示为空。
            # 白名单与黑名单在语义上是等价的（前者"只允许这些"、后者"除了这些都允许"），
            # 但白名单与用户在页面上看到的勾选状态一致，也更不容易被误读。
            enabled_names = [name for name in known if name in allowed]
            disabled_names = []
        config_manager.set_for_bot(bot_id, "plugins.enabled_names", enabled_names)
        config_manager.set_for_bot(bot_id, "plugins.disabled_names", disabled_names)
        config_manager.save()
        try:
            rt.on_config_changed(source="插件按机器人设置")
        except Exception as exc:
            logger.warning("插件按机器人设置后热更新失败：%s", exc)
        allowed_now = manager.allowed_names(bot_id)
        summary = "全部插件" if allowed_now is None else f"{len(allowed_now)}/{len(known)} 个插件"
        logger.info("机器人 %s 的插件范围已更新：%s", bot_id, summary)
        return jsonify({"success": True, "bot_id": bot_id, "bot_allowed": {
            str(info.get("name") or ""): (True if allowed_now is None
                                          else str(info.get("name") or "") in allowed_now)
            for info in manager.list_plugins()},
            "bot_policy": manager.bot_policy(bot_id),
            "message": f"机器人 {bot_id} 现在使用{summary}"})

    @app.route("/api/admin/plugins/apply", methods=["POST"])
    def admin_plugins_apply():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        changes = body.get("changes") or {}
        if not isinstance(changes, dict):
            return jsonify({"success": False, "message": "changes 需要是 {插件名: 是否停用}"}), 400
        known = set(rt.plugin_manager.names())
        unknown = [name for name in changes if name not in known]
        if unknown:
            return jsonify({"success": False, "message": f"未知插件：{'、'.join(unknown)}"}), 400
        for name, disabled in changes.items():
            rt.plugin_manager.set_disabled(name, bool(disabled))
        count = rt.plugin_manager.apply_changes()
        return jsonify({"success": True, "count": count,
                        "plugins": rt.plugin_manager.list_plugins(),
                        "diagnostics": rt.plugin_manager.diagnostics(),
                        "message": f"已应用 {len(changes)} 项修改，当前 {count} 个插件"})

    @app.route("/api/admin/plugins/reload", methods=["POST"])
    def admin_plugins_reload():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        plugins = rt.plugin_manager.reload()
        return jsonify({"success": True, "count": len(plugins),
                        "plugins": rt.plugin_manager.list_plugins(),
                        "diagnostics": rt.plugin_manager.diagnostics(),
                        "message": f"已重新扫描插件目录，当前 {len(plugins)} 个插件"})

    @app.route("/api/admin/plugins/force_load", methods=["POST"])
    def admin_plugins_force_load():
        """即使配置里关掉了插件系统，也强制扫描加载一次（排障用）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        plugins = rt.plugin_manager.load_plugins(force=True)
        return jsonify({"success": True, "count": len(plugins),
                        "plugins": rt.plugin_manager.list_plugins(),
                        "diagnostics": rt.plugin_manager.diagnostics(),
                        "message": f"已强制加载，共 {len(plugins)} 个插件"})

    @app.route("/api/admin/logs")
    def admin_logs():
        blocked = check_token()
        if blocked:
            return blocked
        holder = state.get("log_manager")
        if holder is None:
            return jsonify({"success": False, "message": "日志不可用"}), 503
        data = holder.read_tail(
            name=(request.args.get("file") or "").strip(),
            limit=request.args.get("lines", type=int) or 300,
            level=(request.args.get("level") or "").strip(),
            keyword=(request.args.get("keyword") or "").strip())
        data["success"] = True
        return jsonify(data)

    @app.route("/api/admin/logs/list")
    def admin_logs_list():
        blocked = check_token()
        if blocked:
            return blocked
        holder = state.get("log_manager")
        if holder is None:
            return jsonify({"success": False, "message": "日志不可用"}), 503
        return jsonify({"success": True, "files": holder.list_files(),
                        "current": os.path.basename(holder.current_file or "")})

    @app.route("/api/admin/logs/download")
    def admin_logs_download():
        blocked = check_token()
        if blocked:
            return blocked
        holder = state.get("log_manager")
        if holder is None:
            return jsonify({"success": False, "message": "日志不可用"}), 503
        name = media_module.safe_name(request.args.get("name") or "")
        # 审计 SEC-12：以前 `read_file()` 把整个日志读进内存再整体返回。
        # 现在只取路径、交给 Flask 流式发送（send_file 带 conditional/流式），
        # 大日志不会一次性占满内存。
        path = holder._resolve(name) if hasattr(holder, "_resolve") else None
        if not path or not os.path.isfile(path):
            return jsonify({"success": False, "message": "日志文件不存在"}), 404
        return send_file(path, mimetype="text/plain; charset=utf-8",
                         as_attachment=True, download_name=name, conditional=True)

    @app.route("/api/admin/context")
    def admin_context():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        # 上下文按机器人隔离：只列当前机器人的文件，避免看着别人的文件点删除。
        # 这里用**服务端记录的当前机器人**（左侧切换器会同步到服务端），
        # 而不是请求里带来的值——请求体/查询串可能是页面切换前的旧值。
        bot_id = config_manager.active_bot_id()
        bot = rt.bots.get(bot_id)
        summary = rt.context_manager.summary(bot_id=bot_id)
        summary["success"] = True
        summary["bot_id"] = bot_id
        summary["bot_name"] = (bot.name if bot else bot_id)
        summary["max_history"] = rt.context_manager.MAX_HISTORY
        summary["all_bots"] = rt.context_manager.summary()
        return jsonify(summary)

    @app.route("/api/admin/context/delete", methods=["POST"])
    def admin_context_delete():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        scope = str(body.get("scope") or "")
        # ⚠️ 授权只看**服务端记录的当前机器人**：
        # 请求体里的 bot_id 是页面缓存的值，切换机器人后页面还没刷新时它就是过期的，
        # 拿它做权限判断会放行"删掉不属于当前机器人的文件"（用户实际踩到过）。
        active_bot = config_manager.active_bot_id()
        if not active_bot:
            return jsonify({"success": False, "message": "没有选中的机器人"}), 400
        requested = str(body.get("bot_id") or "").strip()
        if requested and requested != active_bot:
            return jsonify({"success": False, "bot_id": active_bot,
                            "message": f"页面上的机器人（{requested}）已经不是当前选中的机器人"
                                       f"（当前是 {active_bot}），已拒绝操作；请先刷新页面"}), 409
        if body.get("all"):
            removed = rt.context_manager.clear(bot_id=active_bot)
            return jsonify({"success": True, "removed": removed, "bot_id": active_bot,
                            "message": f"已清空当前机器人（{active_bot}）的 {removed} 个上下文文件；"
                                       "其它机器人的上下文未受影响"})
        name = str(body.get("name") or "")
        # 只允许删除属于**当前机器人**的文件（文件名以 <bot_id>__ 开头）
        owner = name.split("__", 1)[0] if "__" in name else ""
        if owner != active_bot:
            return jsonify({"success": False, "bot_id": active_bot, "owner": owner,
                            "message": "这个上下文文件不属于当前机器人，已拒绝删除"
                                       "（请先切换到对应机器人再操作）"}), 403
        ok = rt.context_manager.delete_file(scope, name, bot_id=active_bot)
        return jsonify({"success": ok, "message": "已删除" if ok else "删除失败或文件不存在"})

    @app.route("/api/admin/media", methods=["GET", "DELETE"])
    def admin_media():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        if request.method == "GET":
            items = rt.store.list_media(limit=request.args.get("limit", type=int) or 200)
            for item in items:
                item["local_url"] = rt.media.local_url(item.get("local_name") or "")
            return jsonify({"success": True, "media": items, "stats": rt.store.media_stats(),
                            "dir": rt.media.media_dir,
                            "save_enabled": rt.media.enabled})
        days = request.args.get("days", type=int) or 0
        removed = rt.media.cleanup(days)
        return jsonify({"success": True, "removed": removed,
                        "message": f"已清理 {removed} 个过期媒体文件"})

    @app.route("/api/admin/panels")
    def admin_panels():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        # ⚠️ 必须用**服务端当前选中的机器人**取客户端：
        # 以前这里是 rt.get_client()（不传 bot_id），拿到的是"第一个在线/可用的机器人"，
        # 于是切到 bot2 后看到的仍是 bot1 的面板（用户报告的核心问题）；
        # 而且绝不允许在没有 bot_id 的情况下回退到 rt.get_client()。
        active_bot = config_manager.active_bot_id()
        requested = (request.args.get("bot") or request.args.get("bot_id") or "").strip()
        if requested and requested != active_bot and known_bot(requested):
            # 页面缓存的机器人已经不是服务端选中的那个 → 和 /api/admin/context/delete 一样拒掉
            return jsonify({"success": False, "bot_id": active_bot,
                            "message": f"页面显示的是机器人 {requested}，服务端当前是 "
                                       f"{active_bot}，请刷新页面后重试"}), 409
        bot_id = current_bot_id()
        if not bot_id:
            return jsonify({"success": False, "message": "没有选中的机器人"}), 400
        client = rt.get_client(bot_id)
        if client is None:
            return jsonify({"success": False,
                            "message": f"机器人 {bot_id} 没有可用的连接（未启用或未填凭据）"}), 400
        panel_ids = rt._load_panel_ids()
        registered = {scope: panel_ids.get(f"{bot_id}:{scope}", "")
                      for scope in ("c2c", "group")}
        panels, diag = [], {}
        for scope in ("c2c", "group"):
            try:
                items, raw = client.list_command_panels(scope, with_raw=True)
                for item in items or []:
                    if not isinstance(item, dict):
                        continue
                    item = dict(item)
                    item["bot_id"] = bot_id
                    item_scope = str(item.get("scope") or item.get("panel_scope") or "")
                    item_panel_id = str(item.get("panel_id") or "")
                    compare = ((item_scope,) if item_scope in ("c2c", "group")
                               else ("c2c", "group"))
                    item["registered"] = bool(item_panel_id) and any(
                        item_panel_id == registered.get(name) for name in compare)
                    panels.append(item)
                diag[scope] = raw[:500] if not items else ""
            except Exception as exc:
                diag[scope] = f"{exc}"
        bot = rt.bots.get(bot_id)
        return jsonify({"success": True, "bot_id": bot_id,
                        "bot_name": (bot.name if bot else bot_id),
                        "panels": panels, "registered": registered, "diag": diag})

    @app.route("/api/admin/panels/delete", methods=["POST"])
    def admin_panels_delete():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}         # 数组/字符串等非 dict 的 JSON 一律当空体，别让 .get 抛 500
        panel_id = str(body.get("panel_id") or "").strip()
        if not panel_id:
            return jsonify({"success": False, "message": "缺少 panel_id"}), 400
        # 机器人来源：body.bot_id → ?bot=/?bot_id= → 服务端当前选中的那个
        active_bot = config_manager.active_bot_id()
        requested = str(body.get("bot_id") or "").strip() or \
            (request.args.get("bot") or request.args.get("bot_id") or "").strip()
        if requested and requested != active_bot and known_bot(requested):
            return jsonify({"success": False, "bot_id": active_bot,
                            "message": f"页面显示的是机器人 {requested}，服务端当前是 "
                                       f"{active_bot}，请刷新页面后重试"}), 409
        bot_id = requested or active_bot
        if not bot_id:
            return jsonify({"success": False, "message": "没有选中的机器人"}), 400
        client = rt.get_client(bot_id)
        if client is None:
            return jsonify({"success": False,
                            "message": f"机器人 {bot_id} 没有可用的连接（未启用或未填凭据）"}), 400
        # 归属校验：**线上列表为准**——面板列表项本身没有 bot 字段，但"用本机器人的 client
        # 查出来的列表"就是权威的所有权证明；缓存只作兜底（刚注册/权限暂时查不到时用）。
        # 校验不通过时绝不调用平台的删除接口。
        owned_scope = ""
        for scope in ("c2c", "group"):
            try:
                items = client.list_command_panels(scope) or []
            except Exception as exc:
                rt.log.debug("[%s] 校验面板归属时查询 %s 列表失败：%s", bot_id, scope, exc)
                continue
            for item in items:
                if isinstance(item, dict) and str(item.get("panel_id") or "") == panel_id:
                    owned_scope = scope
                    break
            if owned_scope:
                break
        if not owned_scope:
            panel_ids = rt._load_panel_ids()
            for scope in ("c2c", "group"):
                if panel_ids.get(f"{bot_id}:{scope}") == panel_id:
                    owned_scope = scope
                    break
        if not owned_scope:
            return jsonify({"success": False, "bot_id": bot_id,
                            "message": f"这个面板不属于机器人 {bot_id}，或已被删除"
                                       "（页面可能没刷新），已拒绝删除"}), 403
        try:
            ok = client.delete_command_panel(panel_id)
        except Exception as exc:
            return jsonify({"success": False, "message": f"删除失败：{exc}"}), 502
        if ok:
            # 删掉本机器人对应 scope 的缓存键，避免下次注册又去更新一个已不存在的面板。
            # 与注册流程共用同一把锁，防止两边"整份读-改-写"互相覆盖。
            with rt._panel_ids_lock:
                panel_ids = rt._load_panel_ids()
                if panel_ids.get(f"{bot_id}:{owned_scope}") == panel_id:
                    panel_ids.pop(f"{bot_id}:{owned_scope}", None)
                    rt._save_panel_ids(panel_ids)
        return jsonify({"success": bool(ok), "message": "已删除面板" if ok else "删除失败",
                        "bot_id": bot_id,
                        "removed": {"scope": owned_scope, "panel_id": panel_id}})

    @app.route("/api/admin/panels/reload", methods=["POST"])
    def admin_panels_reload():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        try:
            result = rt.register_command_panels()
        except Exception as exc:
            return jsonify({"success": False, "message": f"注册失败：{exc}"}), 502
        bot_id = current_bot_id()
        bot = rt.bots.get(bot_id)
        bot_name = bot.name if bot else bot_id
        return jsonify({"success": True, "bot_id": bot_id, "bot_name": bot_name,
                        "message": f"已按当前配置重新注册指令面板（当前机器人：{bot_name}；"
                                   f"共 {len(rt.bots)} 个机器人）", "detail": result})

    @app.route("/api/admin/receiver/<bot_id>/<action>", methods=["POST"])
    def admin_receiver(bot_id: str, action: str):
        """手动重连 / 断开某个机器人的网关（排障用）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        bot = (rt.bots.get(bot_id) if rt else None)
        if bot is None:
            return jsonify({"success": False, "message": f"机器人 {bot_id} 不存在"}), 400
        if action in ("restart", "start") and getattr(rt, "bots_disabled", False):
            return jsonify({"success": False,
                            "message": "当前是以「--no-bots」调试模式启动的，不会连接 QQ。"
                                       "请关闭程序后用 python run.py（不带 --no-bots）重新启动。"}), 409
        if action == "restart":
            bot.gateway.restart()
            return jsonify({"success": True, "message": f"{bot.name} 已触发重连"})
        if action == "stop":
            bot.gateway.stop()
            return jsonify({"success": True, "message": f"{bot.name} 已断开"})
        if action == "start":
            bot.gateway.start()
            return jsonify({"success": True, "message": f"{bot.name} 已启动连接"})
        return jsonify({"success": False, "message": "action 需要是 restart/stop/start"}), 400

    @app.route("/api/admin/maintenance", methods=["POST"])
    def admin_maintenance():
        """维护操作：清理媒体 / 裁剪数据库 / 清空全部消息。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        action = str(body.get("action") or "")
        if action == "cleanup_media":
            days = int(body.get("days") or 0)
            removed = rt.media.cleanup(days)
            audit("maintenance.cleanup_media", detail={"days": days, "removed": removed})
            return jsonify({"success": True, "message": f"已清理 {removed} 个媒体文件"})
        if action == "trim_db":
            rt.store.trim()
            audit("maintenance.trim_db")
            return jsonify({"success": True, "message": "已按保留策略裁剪消息库"})
        if action == "expire_mutings":
            count = rt.store.expire_mutings()
            audit("maintenance.expire_mutings", detail={"count": count})
            return jsonify({"success": True, "message": f"已归档 {count} 条到期禁言"})
        if action == "fix_group_names":
            # 手动修正：清理"群名被写成最后发言者昵称"的历史数据（默认不会自动做）
            result = rt.group_manager.repair_suspect_names()
            audit("maintenance.fix_group_names",
                  result="ok" if result.get("success") else "failed",
                  detail={"summary": str(result.get("message") or "")[:120]})
            return jsonify(result), (200 if result.get("success") else 502)
        if action == "group_name_suspects":
            return jsonify({"success": True,
                            "count": rt.store.group_name_suspects()})
        return jsonify({"success": False, "message": "未知的维护操作"}), 400

    # ================================================================== 自动更新
    @app.route("/api/admin/update/status")
    def admin_update_status():
        """当前版本 + 更新进度（前端轮询这个接口画进度条）。"""
        blocked = check_token()
        if blocked:
            return blocked
        info = _updater().status()
        info["enabled"] = _update_enabled()
        return jsonify({"success": True, **info})

    @app.route("/api/admin/update/check")
    def admin_update_check():
        """检查 GitHub 上有没有新版本（`?force=1` 跳过缓存）。"""
        blocked = check_token()
        if blocked:
            return blocked
        if not _update_enabled():
            return jsonify({"success": False,
                            "message": "自动更新已在设置里关闭（update.enabled）"}), 403
        force = str(request.args.get("force") or "").lower() in ("1", "true", "yes")
        result = _updater().check(force=force)
        result["enabled"] = True
        # 网络问题不算"接口失败"，但要让前端能明确区分
        return jsonify({"success": not result.get("error"), **result})

    @app.route("/api/admin/update/install", methods=["POST"])
    def admin_update_install():
        """下载并安装更新（后台线程执行，前端轮询 status 看进度）。

        安全约束（见 core/updater.py 顶部说明）：更新源固定为本项目仓库、
        只允许 HTTPS、安装前自动备份、失败自动回滚、绝不覆盖 data/ 与 config.json。
        """
        blocked = check_token()
        if blocked:
            return blocked
        if not _update_enabled():
            return jsonify({"success": False,
                            "message": "自动更新已在设置里关闭（update.enabled）"}), 403
        engine = _updater()
        if engine.state.snapshot().get("busy"):
            audit("update.install", target="busy", result="denied",
                  detail={"reason": "已有更新在进行中"})
            return jsonify({"success": False, "message": "已经有一个更新在进行中"}), 409

        body = request.get_json(silent=True) or {}
        tag = str(body.get("tag") or "").strip()
        if not tag:
            # 没指定版本就现查一次，用最新版本
            latest = engine.check(force=True)
            if latest.get("error"):
                audit("update.install", target="", result="failed",
                      detail={"reason": "检查更新失败", "error": str(latest["error"])[:120]})
                return jsonify({"success": False,
                                "message": "检查更新失败：%s" % latest["error"]}), 502
            if not latest.get("has_update"):
                # 取证：被拒绝的更新尝试也要留痕（无鉴权时这里最容易被远程触发）
                audit("update.install", target=str(latest.get("latest") or ""),
                      result="denied",
                      detail={"reason": "已是最新版本",
                              "current": engine.current_version})
                return jsonify({"success": False, "message": "当前已是最新版本",
                                "current": engine.current_version}), 409
            tag = str(latest.get("tag") or latest.get("latest") or "")
        if not tag:
            return jsonify({"success": False, "message": "拿不到可安装的版本号"}), 400

        # 审计：安装更新会覆盖程序文件，必须留痕（记谁发起的、目标版本）
        audit("update.install", target=tag,
              detail={"from_version": engine.current_version})

        def _worker():
            try:
                engine.install(tag=tag)
            except Exception as exc:      # install 内部已处理可预期错误，这里兜底
                logger.error("安装更新时出现未预期错误：%s", exc, exc_info=True)
                engine.state.set("failed", "%s: %s" % (type(exc).__name__, exc))

        thread = threading.Thread(target=_worker, name="update-install", daemon=True)
        thread.start()
        return jsonify({"success": True, "message": "已开始下载并安装 %s，请稍候…" % tag,
                        "tag": tag})

    # ================================================================== 群管理
    @app.route("/api/groups")
    def groups_list():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        # 只列出**当前选中的机器人**看到过的群，避免两个机器人的群混在一起
        bot_id = current_bot_id()
        bot = rt.bots.get(bot_id)
        manager = rt.group_manager
        # 页面打开时在后台补刷一次群名（没名字/太旧的），前端轮询会自然看到新名字
        manager.trigger_name_refresh(bot_id)
        return jsonify({
            "success": True,
            "bot_id": bot_id,
            "bot_name": (bot.name if bot else bot_id),
            "groups": manager.groups(bot_id),
            "mute_mode": manager.mute_mode(),
            "name_ttl": 30 * 60,
        })
    @app.route("/api/groups/detail")
    def groups_detail():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        group_openid = (request.args.get("group_openid") or "").strip()
        bot_id = current_bot_id()
        if not group_openid:
            return jsonify({"success": False, "message": "缺少 group_openid"}), 400
        refresh = request.args.get("refresh") in ("1", "true", "yes")
        data = rt.group_manager.members(group_openid, bot_id, refresh=refresh)
        bot = rt.bots.get(bot_id)
        data.update({
            "success": True,
            "group_openid": group_openid,
            "bot_id": bot_id,
            "bot_name": (bot.name if bot else bot_id),
            "bot_ids": rt.group_manager.group_bot_ids(group_openid),
            "name": rt.group_manager.group_names().get(group_openid, ""),
            "settings": rt.group_manager.get_settings(group_openid),
            "mutings": rt.group_manager.mutings(group_openid, bot_id),
            "name_updated": rt.group_manager.name_updated_at(group_openid),
            "name_updated_text": (time.strftime(
                "%Y-%m-%d %H:%M:%S",
                time.localtime(rt.group_manager.name_updated_at(group_openid)))
                if rt.group_manager.name_updated_at(group_openid) else ""),
        })
        return jsonify(data)

    @app.route("/api/groups/refresh", methods=["POST"])
    def groups_refresh():
        """刷新群名 / 群成员（分开控制，避免一次打太多接口）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        group_openid = str(body.get("group_openid") or "").strip()
        # 没显式传 bot_id 时用当前选中的机器人，避免禁言记录变成"不属于任何机器人"
        bot_id = str(body.get("bot_id") or "").strip() or current_bot_id()
        what = str(body.get("what") or "members")
        # 批量刷新群名（"刷新全部群名"按钮）：一次刷一批，剩下的下一批继续
        if what == "names":
            limit = body.get("limit")
            try:
                limit = max(1, min(20, int(limit))) if limit not in (None, "") else 6
            except (TypeError, ValueError):
                limit = 6
            result = rt.group_manager.refresh_names(
                "", force=bool(body.get("force")), limit=limit, pace=0.6)
            return jsonify(result), 200
        if not group_openid:
            return jsonify({"success": False, "message": "缺少 group_openid"}), 400
        if what == "name":
            result = rt.group_manager.refresh_group_name(group_openid, bot_id)
        else:
            result = rt.group_manager.refresh_members(group_openid, bot_id)
        return jsonify(result), (200 if result.get("success") else 502)

    @app.route("/api/groups/mute", methods=["POST"])
    def groups_mute():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        group_openid = str(body.get("group_openid") or "").strip()
        member_openid = str(body.get("member_openid") or "").strip()
        if not group_openid or not member_openid:
            return jsonify({"success": False, "message": "缺少 group_openid 或 member_openid"}), 400
        minutes = body.get("minutes")
        try:
            minutes = int(minutes) if minutes not in (None, "") else 10
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "minutes 需要是整数（分钟），30 天以内"}), 400
        # 禁言方式由「群管理」页在选择时传入：local / api / both
        mode = str(body.get("mode") or "").strip().lower()
        # 记录归属到当前机器人，两个机器人的禁言名单互不干扰
        bot_id = str(body.get("bot_id") or "").strip() or current_bot_id()
        result = rt.group_manager.mute(group_openid, member_openid, minutes,
                                       reason=str(body.get("reason") or ""),
                                       bot_id=bot_id,
                                       username=str(body.get("username") or ""),
                                       mode=mode)
        return jsonify(result), (200 if result.get("success") else 502)

    @app.route("/api/groups/unmute", methods=["POST"])
    def groups_unmute():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        group_openid = str(body.get("group_openid") or "").strip()
        member_openid = str(body.get("member_openid") or "").strip()
        if not group_openid or not member_openid:
            return jsonify({"success": False, "message": "缺少 group_openid 或 member_openid"}), 400
        result = rt.group_manager.unmute(group_openid, member_openid,
                                         str(body.get("bot_id") or "").strip() or current_bot_id(),
                                         mode=str(body.get("mode") or ""))
        return jsonify(result), (200 if result.get("success") else 502)

    @app.route("/api/groups/mutings")
    def groups_mutings():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        group_openid = (request.args.get("group_openid") or "").strip()
        # 本地禁言按机器人分开（两个机器人各禁各的）
        bot_id = current_bot_id()
        platform = (rt.group_manager.platform_mute_state(
            group_openid, bot_id, refresh=request.args.get("refresh") in ("1", "true", "yes"))
            if group_openid else {"ok": False, "error": "缺少 group_openid", "members": []})
        return jsonify({"success": True,
                        "bot_id": bot_id,
                        "mutings": rt.group_manager.mutings(group_openid, bot_id),
                        "platform_mutings": platform.get("members") or [],
                        "global_mute": {
                            "ok": bool(platform.get("ok")),
                            "mode": platform.get("mode") or "unknown",
                            "text": platform.get("text") or "",
                            "rules": (platform.get("schedule_rules") or [])
                                     + (platform.get("recurring_rules") or []),
                            "error": platform.get("error") or "",
                        }})

    @app.route("/api/groups/settings", methods=["POST"])
    def groups_settings():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        group_openid = str(body.get("group_openid") or "").strip()
        if not group_openid:
            return jsonify({"success": False, "message": "缺少 group_openid"}), 400
        if body.get("reset"):
            rt.group_manager.clear_settings(group_openid)
            return jsonify({"success": True, "message": "已恢复为全局设置",
                            "settings": rt.group_manager.get_settings(group_openid)})
        result = rt.group_manager.set_settings(group_openid, body.get("settings") or {})
        result["message"] = "群配置已保存"
        return jsonify(result)

    @app.route("/api/groups/recall", methods=["POST"])
    def groups_recall():
        """撤回消息（仅限机器人自己发出的）。群里走官方接口，私聊只标记本地记录。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        body = request.get_json(silent=True) or {}
        message_id = body.get("message_id")
        msg_id = str(body.get("msg_id") or "").strip()
        if not message_id and not msg_id:
            return jsonify({"success": False, "message": "缺少 message_id 或 msg_id"}), 400
        try:
            message_id = int(message_id) if message_id not in (None, "") else 0
        except (TypeError, ValueError):
            message_id = 0
        result = rt.recall_message(message_id=message_id, msg_id=msg_id,
                                   bot_id=str(body.get("bot_id") or ""),
                                   as_admin=bool(body.get("as_admin")))
        return jsonify(result), (200 if result.get("success") else 502)

    @app.route("/api/admin/audit")
    def admin_audit():
        """最近的审计记录（谁在什么时候做了什么敏感操作）。"""
        blocked = check_token()
        if blocked:
            return blocked
        try:
            limit = int(request.args.get("limit") or 200)
        except (TypeError, ValueError):
            limit = 200
        entries = audit_log.read_tail(limit)
        return jsonify({"success": True, "path": audit_log.audit_path(),
                        "count": len(entries), "entries": entries})

    # ================================================================== 关闭程序
    @app.route("/api/admin/shutdown", methods=["GET", "POST"])
    def admin_shutdown():
        """关闭整个程序（网页按钮）。

        GET 返回是否已请求关闭（前端用它确认状态）；
        POST 触发关闭：先停机器人、停同步，再结束进程。
        """
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        if request.method == "GET":
            return jsonify({"success": True, "shutdown": rt.is_shutdown_requested()})
        body = request.get_json(silent=True) or {}
        reason = str(body.get("reason") or "网页按钮")
        # 审计：关闭是破坏性操作，必须留痕
        audit("program.shutdown", target="runtime", detail={"reason": reason})
        rt.request_shutdown(reason)
        return jsonify({"success": True,
                        "message": "已请求关闭程序，正在停止机器人与网页服务…"})

    @app.route("/api/admin/bots")
    def admin_bots():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None:
            return jsonify({"success": False, "message": "服务尚未就绪"}), 503
        return jsonify({"success": True, "bots": [bot.status() for bot in rt.bots.values()]})

    # ================================================================== 机器人选择（全局）
    @app.route("/api/bots")
    def bots_list():
        """左侧导航栏顶部的机器人选择器用：列出所有机器人 + 当前选中的那个。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        active = config_manager.active_bot_id()
        configured = []
        for item in (config_manager.config.get("bots") or []):
            if not isinstance(item, dict):
                continue
            bot_id = str(item.get("id") or "")
            live = rt.bots.get(bot_id) if rt is not None else None
            configured.append({
                "id": bot_id,
                "name": str(item.get("name") or bot_id),
                "enabled": bool(item.get("enabled")),
                "has_credentials": bool(item.get("app_id") and item.get("app_secret")),
                "online": bool(live and live.gateway.ready),
                "state": live.gateway.status_text() if live else "未连接",
                "configured": bool(live and live.client.configured),
                "overrides": bool(item.get("overrides")),
            })
        return jsonify({"success": True, "active": active, "bots": configured})

    @app.route("/api/bots/active", methods=["POST"])
    def bots_set_active():
        """切换当前选中的机器人。之后所有设置与聊天操作都以它为准。"""
        blocked = check_token()
        if blocked:
            return blocked
        body = request.get_json(silent=True) or {}
        bot_id = str(body.get("bot_id") or request.values.get("bot") or "").strip()
        if not bot_id:
            return jsonify({"success": False, "message": "缺少 bot_id"}), 400
        chosen = config_manager.set_active_bot(bot_id)
        if not chosen:
            return jsonify({"success": False, "message": f"机器人 {bot_id} 不存在"}), 400
        rt = runtime()
        if rt is not None:
            rt.broadcast({"type": "active_bot_changed", "bot_id": chosen})
        return jsonify({"success": True, "active": chosen,
                        "message": f"已切换到机器人 {chosen}（设置页与聊天窗口都以它为准）"})

    @app.route("/api/admin/config/copy_to_all", methods=["POST"])
    def admin_config_copy_to_all():
        """把当前机器人的设置复制到其它机器人。

        **两种范围**（由前端决定，误用会覆盖别人的配置，所以必须显式区分）：
          · 带 `section`：只复制**这一个分组**里属于该机器人的字段
            （分组右上角的「应用到其它机器人」就是它，不碰其它分组）；
          · 不带 `section`：复制该机器人的**全部**自定义设置
            （页面顶部的「全部应用」）。

        **目标机器人**：
          · 带 `targets: ["bot2", ...]`：只复制到这些机器人（页面弹窗里勾选的）；
          · 不带 `targets`：保留旧行为「所有其它机器人」（兼容旧调用/脚本）。
        """
        blocked = check_token()
        if blocked:
            return blocked
        body = request.get_json(silent=True) or {}
        bot_id = str(body.get("bot_id") or config_manager.active_bot_id()).strip()
        if not bot_id:
            return jsonify({"success": False, "message": "没有可用的机器人"}), 400

        targets = None
        if body.get("targets") is not None:
            raw_targets = body.get("targets")
            if not isinstance(raw_targets, list):
                return jsonify({"success": False,
                                "message": "targets 必须是机器人 id 的数组"}), 400
            targets = []
            for item in raw_targets:
                target_id = str(item or "").strip()
                if target_id and target_id not in targets:
                    targets.append(target_id)
            if not targets:
                return jsonify({"success": False,
                                "message": "请至少选择一个要应用到的机器人"}), 400
            if str(bot_id) in targets:
                return jsonify({"success": False,
                                "message": "来源机器人不能作为复制目标"}), 400
            known_ids = {
                str(item.get("id")) for item in (config_manager.config.get("bots") or [])
                if isinstance(item, dict)
            }
            unknown = [item for item in targets if item not in known_ids]
            if unknown:
                return jsonify({"success": False,
                                "message": "这些机器人不存在：" + "、".join(unknown)}), 400

        section = str(body.get("section") or "").strip()
        only_paths = None
        if section:
            # 只取这个分组里**按机器人隔离**的字段：全局字段本来就不分机器人，
            # 复制过去没有任何意义（而且会把目标机器人的全局值也写上）
            from core import config_schema as schema
            if section not in schema.SECTION_FIELDS:
                return jsonify({"success": False,
                                "message": f"没有这个配置分组：{section}"}), 400
            only_paths = [path for path in schema.SECTION_FIELDS[section]
                          if schema.is_per_bot(path)]

        result = config_manager.copy_bot_settings_to_all(
            bot_id, only_paths=only_paths, targets=targets)
        rt = runtime()
        if rt is not None and result.get("copied"):
            try:
                rt.on_config_changed(source="一键应用到其它机器人")
            except Exception as exc:
                logger.warning("复制后热更新失败：%s", exc)
        return jsonify({"success": True, "section": section,
                        "targets": targets if targets is not None else [], **result})

    @app.route("/api/admin/config/reset_bot", methods=["POST"])
    def admin_config_reset_bot():
        """清空当前机器人的自定义设置，让它回到全局默认。"""
        blocked = check_token()
        if blocked:
            return blocked
        body = request.get_json(silent=True) or {}
        bot_id = str(body.get("bot_id") or config_manager.active_bot_id()).strip()
        if not bot_id:
            return jsonify({"success": False, "message": "没有可用的机器人"}), 400
        changed = config_manager.clear_bot_overrides(bot_id)
        rt = runtime()
        if rt is not None:
            try:
                rt.on_config_changed(source="重置机器人设置")
            except Exception as exc:
                logger.debug("重置后热更新失败：%s", exc)
        return jsonify({"success": True,
                        "message": "已清空该机器人的自定义设置，已回到全局默认" if changed
                                   else "该机器人本来就没有自定义设置"})

    @app.route("/api/admin/ping")
    def admin_ping():
        blocked = check_token()
        if blocked:
            return blocked
        return jsonify({"success": True, "time": time.strftime("%Y-%m-%d %H:%M:%S")})

    # ================================================================== 云同步
    @app.route("/api/admin/cloud")
    def admin_cloud():
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None or rt.cloud_sync is None:
            return jsonify({"success": True, "enabled": False,
                            "message": "云同步模块未就绪"})
        sync = rt.cloud_sync
        info = sync.pause_info()
        info.update({
            "success": True,
            "enabled": sync.enabled,
            "configured": bool(sync.backend() and sync.backend().configured()),
            "totals": dict(sync.totals),
            "sync_paths": list(SYNC_PATHS),
        })
        return jsonify(info)

    @app.route("/api/admin/cloud/<action>", methods=["POST"])
    def admin_cloud_action(action: str):
        """云同步操作：test（测连接）/ sync（立即同步）/ resume（解除暂停）。"""
        blocked = check_token()
        if blocked:
            return blocked
        rt = runtime()
        if rt is None or rt.cloud_sync is None:
            return jsonify({"success": False, "message": "云同步模块未就绪"}), 400
        sync = rt.cloud_sync
        if action == "test":
            result = sync.test_connection()
            return jsonify(result), (200 if result.get("ok") else 400)
        if action == "sync":
            result = sync.sync_once(force=True)
            return jsonify(result), (200 if result.get("ok") else 502)
        if action == "resume":
            return jsonify(sync.resume("网页手动解除"))
        return jsonify({"success": False, "message": "action 需要是 test/sync/resume"}), 400

    def _version() -> str:
        """程序版本（唯一来源：`core/version.py` 的 `__version__`）。"""
        return version_module.__version__

    # 把运行时与日志管理器注入（由 run.py 调用）
    def attach(rt, log_manager=None):
        state["runtime"] = rt
        state["log_manager"] = log_manager
        state["logger"] = logger_obj

    app.attach_state = attach          # type: ignore[attr-defined]
    app.state = state                  # type: ignore[attr-defined]
    return app
