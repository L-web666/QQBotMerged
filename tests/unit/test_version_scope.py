# -*- coding: utf-8 -*-
"""版本号该不该动 —— 按「实际改了哪些文件」自动检查。

**为什么要有这个测试**：
本项目有**两个独立的包**，各有自己的版本号：

| 包 | 版本号来源 | 发布到 |
|---|---|---|
| 主程序 | `core/version.py` | GitHub Release（tag `v*`） |
| 启动器 | `qqbot_cli/__init__.py` | PyPI（tag `cli-v*`） |

两者互不影响 —— 只改了启动器，主程序的版本号就**不该动**。
**真的出过一次错**：只改了启动器，却把主程序从 1.7.1 抬到了 2.0.0，
把一个"主程序没有任何兼容性变化"的发布标成了破坏性改动。

这个测试拿 git 历史来核对：上一次「动了某个包」的提交里，
那个包的版本号是否与改动性质相符；以及**最近一次提交**里，
如果只改了某个包，另一个包的版本号是不是被误动了。

运行：`python tests/unit/test_version_scope.py`
"""
import os
import re
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(BASE))
sys.path.insert(0, PROJECT)

PASSED = []
FAILED = []


def check(name, passed, detail=""):
    if passed:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}  {detail}")


def git(*args) -> str:
    result = subprocess.run(["git"] + list(args), cwd=PROJECT,
                            capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    return result.stdout if result.returncode == 0 else ""


# ---------------------------------------------------------------- 归属表
# 哪些路径属于「主程序」、哪些属于「启动器」。
# 不在任何一边的（文档/CI/构建脚本）视为"两边都不算"。
PROGRAM_PATHS = ("core/", "web/", "plugins/", "run.py", "requirements.txt")
LAUNCHER_PATHS = ("qqbot_cli/", "pyproject.toml")
# 两边都会用到、但改了**不单独构成**某个包版本号变更的
NEUTRAL_PATHS = ("tests/", "docs/", ".github/", "AGENTS.md", "README.md",
                 "PACKAGING.md", "MANIFEST.in", "LICENSE", "tools/",
                 ".gitignore", ".gitattributes", "build_exe", "start.")


def classify(path: str) -> str:
    """把一个文件路径归到 'program' / 'launcher' / 'neutral'。"""
    p = path.strip().replace("\\", "/")
    if not p:
        return "neutral"
    # 版本号文件本身是一类特殊：它改了就说明"这个包发了新版"
    if p == "core/version.py":
        return "program-version"
    if p == "qqbot_cli/__init__.py":
        return "launcher-version"
    for prefix in PROGRAM_PATHS:
        if p == prefix or p.startswith(prefix):
            return "program"
    for prefix in LAUNCHER_PATHS:
        if p == prefix or p.startswith(prefix):
            return "launcher"
    for prefix in NEUTRAL_PATHS:
        if p == prefix or p.startswith(prefix):
            return "neutral"
    return "neutral"


def read_version(path: str) -> str:
    text = open(os.path.join(PROJECT, path), encoding="utf-8").read()
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else ""


def parse(version: str):
    parts = (version or "").split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def main() -> int:
    print("=" * 70)
    print("  版本号作用域（改了哪个包，就只动哪个包的版本号）")
    print("=" * 70)

    # ---- 1. 两个版本号都是合法的 SemVer
    print("\n[1] 两个版本号各自独立且合法")
    program_ver = read_version("core/version.py")
    launcher_ver = read_version("qqbot_cli/__init__.py")
    check("主程序版本号合法（X.Y.Z）", parse(program_ver) is not None, program_ver)
    check("启动器版本号合法（X.Y.Z）", parse(launcher_ver) is not None, launcher_ver)
    print(f"      主程序 {program_ver} / 启动器 {launcher_ver}")

    # ---- 2. 两边是两套号，不要求相等
    print("\n[2] 两套版本号互不相等也没关系")
    check("两个版本号分别取自各自文件",
          program_ver != "" and launcher_ver != "", "")

    # ---- 3. 路径归属表覆盖了关键目录
    print("\n[3] 路径归属判断")
    CASES = [
        ("core/version.py", "program-version"),
        ("core/ai_gate.py", "program"),
        ("web/server.py", "program"),
        ("run.py", "program"),
        ("plugins/astrbot_demo/main.py", "program"),
        ("qqbot_cli/__init__.py", "launcher-version"),
        ("qqbot_cli/cli.py", "launcher"),
        ("qqbot_cli/fetch.py", "launcher"),
        ("pyproject.toml", "launcher"),
        ("tests/unit/test_launcher.py", "neutral"),
        ("docs/CHANGELOG.md", "neutral"),
        ("AGENTS.md", "neutral"),
        ("PACKAGING.md", "neutral"),
        (".github/workflows/publish-cli.yml", "neutral"),
    ]
    for path, expect in CASES:
        got = classify(path)
        check("%-38s → %s" % (path, expect), got == expect, got)

    # ---- 4. 最近一次提交：只改启动器时，主程序版本号不该动
    print("\n[4] 最近一次提交改动的范围")
    changed = [line.strip() for line in
               git("show", "--name-only", "--format=", "HEAD").splitlines()
               if line.strip()]
    if not changed:
        check("能读到最近一次提交的文件列表", False, "git 不可用或无提交")
    else:
        kinds = set(classify(p) for p in changed)
        print(f"      改了 {len(changed)} 个文件，类别：{sorted(kinds)}")

        touched_program = bool(kinds & {"program", "program-version"})
        touched_launcher = bool(kinds & {"launcher", "launcher-version"})

        if touched_launcher and not touched_program:
            # 只改启动器 → 主程序版本号必须没变
            prev = git("show", "HEAD~1:core/version.py")
            prev_ver = ""
            m = re.search(r'__version__\s*=\s*"([^"]+)"', prev)
            if m:
                prev_ver = m.group(1)
            if prev_ver:
                check("只改了启动器 → 主程序版本号没被误动",
                      prev_ver == program_ver,
                      f"上次 {prev_ver} → 现在 {program_ver}（不该变）")
            else:
                check("能读到上一次的主程序版本号", False, "HEAD~1 读不到")
        else:
            print("      （本次提交涉及主程序或混合改动，跳过这一条）")

    # ---- 5. 历史核对：v2.0.0 那次是"只改启动器却抬了主程序版本号"
    print("\n[5] 记录在案的错例（v2.0.0）")
    files_200 = [line.strip() for line in
                 git("show", "--name-only", "--format=", "v2.0.0").splitlines()
                 if line.strip()]
    if files_200:
        program_code = [p for p in files_200
                        if classify(p) == "program"]   # 不含 version.py
        check("v2.0.0 没有改主程序代码（所以主程序版本号是定高了）",
              program_code == [], str(program_code[:3]))
    else:
        print("      （本地没有 v2.0.0 标签，跳过）")

    print("\n" + "=" * 70)
    print(f"  通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for name, detail in FAILED:
        print(f"   [FAIL] {name}  {detail}")
    print("=" * 70)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
