#!/usr/bin/env python3
"""Claude Code hook -> tmuxhub 会话状态上报。

读取 stdin 的 hook JSON，把状态原子写到 $HUB_HOME/state/$HUB_AGENT.json：
  {"state": "busy|idle|ask|off", "since": <unix>, "detail": "..."}
同时追加一行到 $HUB_HOME/state/$HUB_AGENT.events.jsonl 供审计。
任何异常都 exit 0，绝不阻塞会话。
"""
import getopt
import glob
import itertools
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import time

CRED_PATH = re.compile(r"(?:\.credentials\.json|\.claude\.json|\.ui_token|key_(?:request|result)\.json"
                       r"|(?:^|/)\.env(?:\.[^/]*)?$|(?:^|/)\.netrc$|(?:^|/)credentials$"
                       r"|(?:^|/)env-[^/]*\.sh$|/\.ssh(?:/|$)|/\.aws(?:/|$)|/\.gnupg(?:/|$)"
                       r"|/Library/Keychains(?:/|$))", re.I)
SHELL_META = re.compile(r"[|&;<>`$(){}\\\n]")
HELPER_HUB = {"provider", "ls", "task", "send", "inbox", "detect", "status"}
# 放行模板：裸 hub + 普通空格分隔的参数；参数只允许裸词/单引号/双引号及相邻拼接
_BARE = r"""[^\s'"~*?\[\]{}()<>;&|$`\\!]+"""
_SINGLE = r"'[^']*'"
_DOUBLE = r'"[^"$`\\!]*"'
_TOKEN = rf"(?![ ]*=)(?:{_BARE}|{_SINGLE}|{_DOUBLE})+"
HUB_CMD_RE = re.compile(rf" *hub(?: +{_TOKEN})* *")
NORMAL_HUB = {"task", "send", "inbox", "ls", "status", "ask-info"}


EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


ROOT_NAMES = ("tmuxhub", "agenthub")  # 安装目录的新旧名字；搬家后两条路径都要护住
ROOT_ENVS = ("TMUXHUB_ROOT", "AGENTHUB_ROOT")
ROOT_MARKERS = ("projects.json", "config.json", "agents.json")


def _default_root(home=None):
    """和 hubroot.default_root 同一规则；钩子要能单独运行，所以自带一份（测试核对两边一致）。"""
    home = home or os.path.expanduser("~")
    new, old = (os.path.join(home, n) for n in ROOT_NAMES)
    has = lambda d: any(os.path.isfile(os.path.join(d, m)) for m in ROOT_MARKERS)
    return old if has(old) and not has(new) else new


def _hub_root(hub_home):
    envs = {os.path.realpath(os.path.expanduser(os.environ[k])) for k in ROOT_ENVS if os.environ.get(k)}
    if len(envs) == 1:  # 两个变量指向不同目录时不猜，按 HUB_HOME 推
        return envs.pop()
    p = os.path.realpath(os.path.expanduser(hub_home))
    # 多项目 HUB_HOME = ROOT/projects/<name>
    if os.path.basename(os.path.dirname(p)) == "projects":
        return os.path.dirname(os.path.dirname(p))
    return p


def _registry(root):
    try:
        with open(os.path.join(root, "projects.json")) as f:
            return json.load(f).get("projects") or {}
    except (OSError, ValueError):
        return {}


def _agent_info(hub_home, agent):
    try:
        with open(os.path.join(hub_home, "agents.json")) as f:
            return (json.load(f).get("agents") or {}).get(agent) or {}
    except (OSError, ValueError):
        return {}


def _within(path, root):
    try:
        rp = os.path.realpath(os.path.expanduser(path))
        rr = os.path.realpath(os.path.expanduser(root))
        return rp == rr or rp.startswith(rr + os.sep)
    except (OSError, ValueError):
        return False


def _bi(zh, en):
    """给人看的提示：中文在前，英文在后。

    提示会显示在确认框里，hub ask-info 的规则会读框里的文字。所以英文里不写斜杠和路径，
    也不用规则当成危险的词，否则加了英文就会改变判断（tests/test_v140_codes.py 逐条核对）。
    """
    return f"{zh} ({en})"


def _tool_paths(data):
    inp = data.get("tool_input") or {}
    out = []
    for k in ("file_path", "path", "notebook_path", "pattern"):
        v = inp.get(k)
        if isinstance(v, str) and v:
            out.append(v)
    return out


def _helper_guard(data, hub_home):
    tool = data.get("tool_name") or ""
    if tool in EDIT_TOOLS:
        return "deny", _bi("配置助手不能写文件", "The setup helper cannot write files")
    if tool in ("WebFetch", "WebSearch"):
        return "deny", _bi("配置助手不能访问网络", "The setup helper cannot use the network")
    if tool not in ("Bash", "Read"):
        return "deny", _bi("配置助手只能使用单条 hub 命令和固定文档读取",
                           "The setup helper can only run single hub commands and read the fixed docs")
    if tool == "Bash":
        cmd = str((data.get("tool_input") or {}).get("command") or "")
        if SHELL_META.search(cmd):
            return "deny", _bi("配置助手只能运行单条 hub 子命令（不允许管道/重定向/变量/拼接）",
                               "The setup helper can only run one hub subcommand: no pipes, redirects, variables or chaining")
        try:
            toks = shlex.split(cmd)
        except ValueError:
            return "deny", _bi("配置助手命令无法安全解析", "The setup helper command could not be parsed safely")
        root = _hub_root(hub_home)
        hub_ok = bool(toks) and (toks[0] == "hub" or
                                 os.path.realpath(os.path.expanduser(toks[0])) ==
                                 os.path.join(root, "hub"))
        if not hub_ok:
            return "deny", _bi("配置助手只能运行本产品的 hub 子命令", "The setup helper can only run hub subcommands of this product")
        if len(toks) < 2 or toks[1] not in HELPER_HUB:
            return "deny", _bi("该 hub 子命令未授权给配置助手", "This hub subcommand is not allowed for the setup helper")
        if toks[1] == "provider" and (len(toks) < 3 or toks[2] not in ("ls", "test", "request-key")):
            return "deny", _bi("配置助手只能 hub provider ls/test/request-key",
                               "The setup helper can only use hub provider ls, test and request-key")
        return None
    if tool in ("Grep", "Glob"):
        return "deny", _bi("配置助手不能搜索文件（Grep/Glob 未授权）", "The setup helper cannot search files")
    if tool == "Read":
        root = _hub_root(hub_home)
        code = os.path.realpath(os.path.expanduser(os.environ.get("HUB_CODE") or root))
        state = os.path.join(hub_home, "state")
        allowed = {os.path.join(code, x) for x in
                   ("providers.json", "HUB.md", "HUB.en.md", "README.md", "CHANGELOG.md")}
        for p in _tool_paths(data):
            rp = os.path.realpath(os.path.expanduser(p))
            if (CRED_PATH.search(p) or CRED_PATH.search(rp) or _within(p, state)
                    or rp == os.path.join(root, ".ui_token")):
                return "deny", _bi("配置助手不能读取钥匙串、凭据或 tmuxhub 内部状态文件",
                                   "The setup helper cannot read saved keys or tmuxhub internal state")
            if rp not in allowed:
                return "deny", _bi("配置助手只能读取 providers.json 和说明文档", "The setup helper can only read the provider list and the docs")
    return None


def _is_project_boss(hub_home, agent):
    if not agent:
        return False
    info = _agent_info(hub_home, agent)
    if info.get("helper"):
        return False
    try:
        with open(os.path.join(hub_home, "agents.json")) as f:
            r = json.load(f)
        return (r.get("boss") == agent) and bool(info)
    except (OSError, ValueError):
        return False


def _boss_approve_segment(cmd, toks):
    """boss 只允许整条 hub approve <名> 或 hub deny <名> [原因]（模板已校验）。"""
    if not toks or toks[0] != "hub":
        return False
    if len(toks) < 3 or toks[1] not in ("approve", "deny"):
        return False
    if toks[1] == "approve" and len(toks) != 3:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,31}", toks[2]))


# 高危 hub 子命令：只在“命令位置”（行首或 ; & | ( do then 之后）才算，正文里提到不算
DANGER_HUB = re.compile(
    r"(?:^|[;&|({\n`!]|\bdo\b|\bthen\b|\belse\b)[ \t]*(?:(?:sudo|command|env(?:[ \t]+-u[ \t]+\w+)*)[ \t]+)?"
    r"(?:\w+=\S*[ \t]+)*(?:[^\s;&|()]*/)?hub(?:[ \t]+(?:-p[ \t]+\S+|--project(?:=|[ \t]+)\S+))?[ \t]+"
    r"(approve|deny|rm|rename|config[ \t]+set[ \t]+(?:approve_\w+|auto_accept_workdir)|provider[ \t]+(?:set-key|rm|add|set)|project[ \t]+archive)(?![\w-])")


_QUOTED = re.compile(r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S)
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(?:.*?\n)??[ \t]*\2(?=\n|$)", re.S)


def _strip_text(cmd):
    """去掉 heredoc 正文和引号内文字，避免把消息/文档内容当成命令。

    引号从左到右一次扫完：双引号里的撇号（it's）不会打乱后面的配对。
    """
    cmd = _HEREDOC.sub(r"\3", cmd).replace("\\\n", " ")
    return _QUOTED.sub(lambda m: m.group(0) if m.group(0)[0] == "\\" else m.group(0)[0] * 2, cmd)


def _unquote_words(cmd):
    """还原用引号/反斜杠拆开的命令词（hub "approve"、h''ub、hub r\\m），正文类的引号内容仍清空。"""
    cmd = _HEREDOC.sub(r"\3", cmd).replace("\\\n", " ")

    def f(m):
        t = m.group(0)
        if t[0] == "\\":
            return t[1:] if t[1:].isalnum() else " "
        return t[1:-1] if re.fullmatch(r"[\w./-]*", t[1:-1]) else "Q"
    return _QUOTED.sub(f, cmd)


def _inert(cmd):
    """去掉 shell 绝不展开的部分（带引号定界的 heredoc 正文、单引号串），剩下的才检查命令替换。"""
    cmd = _HEREDOC.sub(lambda m: m.group(3) if m.group(1) else m.group(0), cmd)
    return _QUOTED.sub(lambda m: "''" if m.group(0)[0] == "'" else m.group(0), cmd)


# 只“提到”文件名也不会读它的命令（此时引号内容已被替换成空引号）
_REDIR = r"(?:[ \t]+(?:\d?>[ \t]*/dev/null|\d?>&\d))*"
MENTION_OK = re.compile(
    r"(?:hub(?:[ \t]+-p[ \t]+\S+)?[ \t]+(?:send|task)[ \t][^<>]*?" + _REDIR
    + r"|git[ \t]+commit(?:[ \t]+-q)?[ \t]+-m[ \t]*(?:\'\'|\"\")" + _REDIR
    + r"|git[ \t]+(?:status|add)(?:[ \t]+[^\s<>'\"]+)*" + _REDIR
    + r"|cat[ \t]*>>?[ \t]*[^\s<>]+[ \t]*"
    + r"|echo(?:[ \t]+[^<>]*)?|cd[ \t]+[^<>]+)")


def _only_mentions(cmd):
    """敏感文件名只出现在 hub 消息/git commit 说明的引号文字里（不会被执行或读取）-> True。"""
    live = _inert(cmd)
    if "$(" in live or "`" in live or "<(" in live:
        return False
    rest = _strip_text(cmd)
    if re.search(r"ui_token", rest, re.I):
        return False
    segs = [x.strip() for x in re.split(r"[;\n|]|&&|(?<!>)&(?!\d)", rest) if x.strip()]
    return all(MENTION_OK.fullmatch(x) for x in segs)


_UI_AMBIGUOUS = re.compile(r"[$`*?\[\]{}]")
_LOCAL_URL = re.compile(
    r"(?i)https?://(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/[^\s\"'`<>)]*)?")
_LOCAL_API = re.compile(
    r"(?i)(?:^|[=\s\"'(])(?:127\.0\.0\.1|localhost)(?::\d+)?\s*[\"']?/api/[^\s\"'`;,)]*")


def _mask_local_urls(text):
    """本机 URL/紧跟在 127.0.0.1|localhost 后的 /api 片段不是文件路径。"""
    s = _LOCAL_URL.sub(" ", text or "")
    return _LOCAL_API.sub(" ", s)


def _path_candidate(tok):
    """把一个 shell 词还原成它指向的路径（处理 2>、--file=、X-UI-Token:/path 等前缀）。"""
    t = (tok or "").strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        t = t[1:-1]
    t = re.sub(r"^\d*[<>]+", "", t)
    while "=" in t:
        left, right = t.split("=", 1)
        if not right:
            break
        if "ui_token" in right.lower() or right.startswith(("/", "~", ".")):
            t = right
        else:
            break
    if ":" in t:
        left, right = t.split(":", 1)
        right = right.lstrip()
        if re.search(r"ui[-_]token", left, re.I) and right and (
                "ui_token" in right.lower() or right.startswith(("/", "~", "."))):
            t = right
    return t


def _formal_root_re(hub_home=None):
    """运行时构造正式根正则（不写死用户名；不误伤同名前缀的兄弟目录）。"""
    iso = os.path.realpath(ISOLATED_TMP) if ISOLATED_TMP else "\0"
    bases = set()
    home = os.path.expanduser("~")
    if home and home != "~":
        for h in (home, os.path.realpath(home)):
            for n in ROOT_NAMES:
                bases.add(os.path.join(h, n))
                bases.add(os.path.realpath(os.path.join(h, n)))
    if hub_home:
        hr = _hub_root(hub_home)
        if hr:
            hrp = os.path.realpath(hr)
            if not (hrp == iso or hrp.startswith(iso + os.sep)):
                bases.add(hr)
                bases.add(hrp)
    for env_root in filter(None, (os.environ.get(k) for k in ROOT_ENVS)):
        erp = os.path.realpath(os.path.expanduser(env_root))
        if not (erp == iso or erp.startswith(iso + os.sep)):
            bases.add(env_root)
            bases.add(erp)
    pats = [r"(?:~|\$HOME|\$\{HOME\})/(?:tmuxhub|agenthub)"]
    for b in sorted(bases):
        b = b.rstrip("/")
        if b:
            pats.append(re.escape(b))
    return re.compile(r"(?:" + "|".join(pats) + r")(?=$|/|[\s'\"`;:,&|)\]}])")
_LN_WORD = re.compile(r"(?<![A-Za-z0-9_.-])ln(?=\s|$|[;&|)])")
_INTERP_CODE = re.compile(
    r"(?:^|[\s;&|()'\"`/])(?:python[\d.]*|node|perl|ruby|sh|bash|zsh|fish)\s+"
    r"(?:[^;\n|&]*\s)?(?:-[A-Za-z]*[ce]\b|--eval\b)")
_HEREDOC_HEAD = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_UI_AMBIG = re.compile(r"[$`*?\[\]{}()]|<\(|\.\.")
_CODE_DELIM = re.compile(r"[\s'\"`$&|;<>(){}\[\]*?\\]")


def _code_ui_ok(masked, root):
    """解释器代码/heredoc 里的 .ui_token 必须是隔离根下完整的绝对路径字面量。"""
    occ = list(re.finditer(r"\.ui_token", masked, re.I))
    if not occ:
        return None
    for m in occ:
        i = m.start()
        j = i
        while j > 0 and not _CODE_DELIM.match(masked[j - 1]):
            j -= 1
        full = masked[j:m.end()]
        if ".." in full:
            return False
        if not full.startswith(root + os.sep):
            return False
        try:
            rp = os.path.realpath(full)
        except OSError:
            return False
        if not (rp == root or rp.startswith(root + os.sep)):
            return False
    return True


def _token_ui_path_ok(tok, cwd, root):
    low = tok.lower()
    has_dot = ".ui_token" in low
    pathish = "/" in tok or "~" in tok or tok.startswith(".")
    if not has_dot and not pathish:
        return None  # 只有不带前导点的裸词（变量名/grep 关键字/JSON 键）按字面跳过
    if _UI_AMBIG.search(tok) or "\\" in tok:
        return False
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", tok) or re.match(r"^[^/\s:]+:\d+/", tok):
        return False  # 外部/无 scheme 的 URL 不当作隔离路径
    p = _path_candidate(tok)
    if (not p or "ui_token" not in p.lower() or p.startswith("-")
            or re.search(r"(?:^|/)\.\.(?:/|$)", p)):
        return False
    if p in ("/dev/null", "/dev/stdout", "/dev/stderr"):
        return False
    # 命令里可能先 cd 或沿用上一条 Bash 的目录，agents.json cwd 不可靠：
    # 凡是相对路径（含 ./.ui_token）或 ~ 路径一律 ask，只有隔离根下的绝对路径才放行。
    if not os.path.isabs(p):
        return False
    ap = p
    try:
        rp = os.path.realpath(ap)
    except OSError:
        return False
    return rp == root or rp.startswith(root + os.sep)


def _ui_paths_safe(cmd, hub_home, agent):
    """命令里真正涉及 ui_token 的路径都在隔离临时目录内才返回 True。

    判断不了（变量/通配/命令替换/.. /软链逃逸/未知 cwd）一律返回 False，
    交给原来的 ask 规则，绝不因为“不确定”而放行。
    """
    orig = cmd
    masked = _mask_local_urls(cmd)
    removed_ui = "ui_token" in orig.lower() and "ui_token" not in masked.lower()
    root = os.path.realpath(ISOLATED_TMP) if ISOLATED_TMP else "\0"  # 没有合格的隔离根就谁也不算
    # 同一条命令里出现正式根路径，或者出现 ln（建符号链接），一律 ask
    if _formal_root_re(hub_home).search(masked) or _LN_WORD.search(masked):
        return False
    if removed_ui:
        return True
    cwd = str(_agent_info(hub_home, agent).get("cwd") or "").strip()
    if not cwd or not os.path.isabs(cwd):
        return False  # cwd 未知一律 ask
    if "<(" in masked:
        return False
    if _INTERP_CODE.search(masked) or _HEREDOC_HEAD.search(masked):
        code_ok = _code_ui_ok(masked, root)
        if code_ok is not None:
            return code_ok
    try:
        toks = shlex.split(masked)
    except ValueError:
        toks = re.findall(r"\S+", masked)
    ui_toks = [t for t in toks if "ui_token" in t.lower()]
    if not ui_toks:
        return True
    for tok in ui_toks:
        r = _token_ui_path_ok(tok, cwd, root)
        if r is False:
            return False
    return True


def _normal_guard(data, hub_home, agent):
    tool = data.get("tool_name") or ""
    root = _hub_root(hub_home)
    meta = _registry(root)
    pname = os.environ.get("HUB_PROJECT") or os.path.basename(os.path.realpath(hub_home))
    workdir = (meta.get(pname) or {}).get("workdir") or ""
    if tool in ("Read", "Grep", "Glob"):
        state = os.path.join(hub_home, "state")
        inp = data.get("tool_input") or {}
        paths = [inp.get("file_path")] if tool == "Read" else [inp.get("path")]
        for pth in paths:
            if not isinstance(pth, str) or not pth:
                continue
            rp = os.path.realpath(os.path.expanduser(pth))
            if (CRED_PATH.search(rp) or _within(rp, state)
                    or rp == os.path.join(root, ".ui_token")):
                return "deny", _bi("不能读取 .ui_token/凭据或 tmuxhub 内部状态文件",
                                   "Reading the panel token, saved keys or tmuxhub internal state is not allowed")
            if tool in ("Grep", "Glob") and (_within(rp, root) or _within(root, rp)):
                return "deny", _bi("不能搜索 tmuxhub 数据目录（可能包含 .ui_token）",
                                   "Searching the tmuxhub data folder is not allowed: it may contain the panel token")
        return None
    if tool in EDIT_TOOLS:
        for p in _tool_paths(data):
            p = p.replace("\\ ", " ")  # 模型偶尔把空格写成“\\ ”，按真实路径判断
            if workdir and not _within(p, workdir) and not any(_within(p, t) for t in TEMP_DIRS):
                # 工作区外/.. 越界/软链逃逸：至少让人确认，绝不自动放行
                return "ask", _bi(f"路径在工作目录外或有软链越界：{p}；请人工确认",
                                  "Path is outside the work folder or leaves it through a link; please confirm")
    if tool == "Bash":
        cmd = str((data.get("tool_input") or {}).get("command") or "")
        if re.search(r"[./*?\]]ui_token", cmd, re.I):
            masked = _mask_local_urls(cmd)
            if _formal_root_re(hub_home).search(masked) or _LN_WORD.search(masked):
                return "ask", _bi("命令提及 ui_token 且涉及正式根路径/符号链接，请人工确认",
                                  "Command mentions the panel token and the real install folder or a link; please confirm")
            if not _only_mentions(cmd) and not _ui_paths_safe(cmd, hub_home, agent):
                return "ask", _bi("命令提及 ui_token，请人工确认", "Command mentions the panel token; please confirm")
        try:
            toks = shlex.split(cmd)
        except ValueError:
            toks = None
        has_hub = bool(re.search(r"(^|[^\w-])hub([^\w-]|$)", cmd)) or bool(toks and toks[0] == "hub")
        if not has_hub:
            return None  # 不含 hub 的命令交给正常权限系统
        # 默认不弹框。只有下面两种情况处理，其余一律交回 Claude Code 正常权限系统：
        #   1) 项目总管代为确认（严格模板）-> allow
        #   2) 命令位置上出现高危 hub 子命令 -> ask
        if (HUB_CMD_RE.fullmatch(cmd) and all(ch.isprintable() for ch in cmd)
                and toks and toks[0] == "hub" and _is_project_boss(hub_home, agent)
                and _boss_approve_segment(cmd, toks)):
            return "allow", _bi("项目总管代为确认", "Confirmed on behalf of the user by the project Lead")
        m = DANGER_HUB.search(_unquote_words(cmd))
        if m:
            return "ask", _bi(f"高危 hub 操作（{' '.join(m.group(1).split())}），请人工确认", "High-risk hub operation; please confirm")
    return None


# ---------- 本机追加的免确认目录（安装目录/hooks.local.json） ----------
# 只认这个文件，不认 config.json：改 config 不需要确认，会话能自己放宽范围。
LOCAL_CFG_NAME = "hooks.local.json"
LOCAL_CFG_OWNER = 0  # 只认管理员（root）放置的文件：会话没有管理员权限，改出来的文件一律不认
BASE_TEMP_DIRS = ("/private/tmp", "/tmp")
DEFAULT_ISOLATED_TMP = "/tmp/agenthub-tmp"
_BROAD_ROOTS = ("/", "/Users", "/home", "/Volumes", "/mnt", "/private", "/var", "/private/var",
                "/etc", "/private/etc", "/opt", "/usr", "/System", "/Library", "/Applications", "/root")


def local_config_path():
    return os.path.join(_default_root(os.path.realpath(os.path.expanduser("~"))), LOCAL_CFG_NAME)


def _identity(path):
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def _chain(path):
    out = [path]
    while os.path.dirname(path) != path:
        path = os.path.dirname(path)
        out.append(path)
    return out


def _check_dir(path, must_exist=True):
    """一条追加目录 -> (真实路径, None) 或 (None, 不合格原因)。"""
    try:
        return _check_dir_inner(path, must_exist)
    except (OSError, ValueError):  # 编码不了的字符之类
        return None, _bi("路径读不了", "path cannot be read")


def _check_dir_inner(path, must_exist):
    if not isinstance(path, str) or not path or "\x00" in path:
        return None, _bi("不是目录路径", "not a folder path")
    if not os.path.isabs(path):
        return None, _bi("不是绝对路径", "not an absolute path")
    if ".." in path.split("/"):
        return None, _bi("路径里不能有 ..", "parent-folder steps are not allowed in the path")
    rp = os.path.realpath(path)
    low = rp.casefold()
    home = os.path.realpath(os.path.expanduser("~"))
    hubs = {os.path.join(home, n) for n in ROOT_NAMES}
    hubs |= {os.path.realpath(h) for h in hubs}
    banned = list(_BROAD_ROOTS)
    for p in (home, *hubs):
        banned += _chain(p)
    ids = {_identity(p) for p in banned} - {None}
    if low in {p.casefold() for p in banned} or _identity(rp) in ids:
        return None, _bi("范围太大（根目录、家目录、tmuxhub 目录或它们的上级）",
                         "too broad: the root, home or tmuxhub folder, or a folder above them")
    if os.path.dirname(low) in ("/users", "/home", "/volumes", "/mnt"):
        return None, _bi("是整个用户目录或整个磁盘", "a whole user folder or a whole disk")
    if low.startswith(("/system/", "/library/", "/etc/", "/private/etc/")):
        return None, _bi("是系统目录", "a system folder")
    hub_ids = {_identity(p) for p in hubs} - {None}
    home_id = _identity(home)
    chain = _chain(rp)
    for i, p in enumerate(chain):
        if p.casefold() in {h.casefold() for h in hubs} or _identity(p) in hub_ids:
            return None, _bi("在 tmuxhub 目录里面", "inside the tmuxhub folder")
        if i and (p.casefold() == home.casefold() or (home_id and _identity(p) == home_id)):
            if os.path.basename(chain[i - 1]).startswith("."):
                return None, _bi("是家目录里的隐藏目录（存着各种凭据和设置）", "a hidden folder in the home folder, where keys and settings live")
    if must_exist and not os.path.isdir(rp):
        return None, _bi("目录不存在", "folder does not exist")
    return rp, None


def _read_local(problems):
    """读配置文件内容；没有返回 None。检查和读取用同一个打开的文件。"""
    path = local_config_path()
    dfd = fd = None
    try:
        dfd = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        fd = os.open(LOCAL_CFG_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        ds, st = os.fstat(dfd), os.fstat(fd)
        why = None
        if ds.st_uid != os.getuid():
            why = _bi(f"目录 {os.path.dirname(path)} 不属于当前用户", "the folder does not belong to the current user")
        elif ds.st_mode & 0o022:
            why = _bi(f"目录 {os.path.dirname(path)} 别人可写（先运行 chmod 755 它）",
                      "others can write to the folder; run chmod 755 on it first")
        elif not stat.S_ISREG(st.st_mode):
            why = _bi("不是普通文件（先把它删掉）", "not a regular file; remove it first")
        elif st.st_uid != LOCAL_CFG_OWNER:
            why = _bi("属主不是 root，要用管理员权限放置", "not owned by root; an administrator must put it there")
        elif st.st_mode & 0o7777 & ~0o644:
            why = _bi("权限比 0644 宽", "permissions are wider than 0644")
        elif st.st_nlink != 1:
            why = _bi("有硬链接", "it has hard links")
        elif st.st_size > 65536:
            why = _bi("文件太大", "file is too large")
        if why:
            problems.append(f"整个文件已忽略 (whole file ignored)：{why}")
            return None
        return os.read(fd, 65536)
    except FileNotFoundError:
        return None
    except OSError as e:
        link = next((p for p in (os.path.dirname(path), path) if os.path.islink(p)), None)
        problems.append(f"整个文件已忽略 (whole file ignored: symbolic link)：{link} 是软链接（先删掉链接，换成真实的{'文件' if link == path else '目录'}）" if link else f"整个文件已忽略 (whole file ignored: cannot open)：打不开（{e.strerror}）")
        return None
    finally:
        for x in (fd, dfd):
            if x is not None:
                os.close(x)


def local_config():
    """返回 (追加的临时目录, 隔离根或 None, 问题说明)。任何不合格都退回最严的默认值。
    出什么意外都不能抛：钩子一退出，危险命令就没人拦了。"""
    try:
        return _local_config()
    except Exception as e:
        return [], None, [f"整个文件已忽略 (whole file ignored: read error)：读取时出错（{type(e).__name__}）"]


def _local_config():
    problems, extra = [], []
    isolated = _check_dir(DEFAULT_ISOLATED_TMP, must_exist=False)[0]
    raw = _read_local(problems)
    if raw is None:
        return extra, isolated, problems
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("temp_dirs", []), list):
            raise ValueError
    except (ValueError, RecursionError):
        problems.append("整个文件已忽略 (whole file ignored: wrong format, expected as shown)：格式不对（应是 {\"temp_dirs\": [...], \"isolated_tmp\": \"...\"}）")
        return extra, isolated, problems
    for k in sorted(set(data) - {"temp_dirs", "isolated_tmp"}):
        problems.append(f"不认识的项 (unknown item) {k!r}，已忽略 (ignored)")
    for item in data.get("temp_dirs", []):
        rp, why = _check_dir(item)
        if rp:
            extra.append(rp)
        else:
            problems.append(f"temp_dirs 里的 {item!r} 已忽略 (ignored)：{why}")
    if "isolated_tmp" in data:
        rp, why = _check_dir(data["isolated_tmp"])
        if rp:
            isolated = rp
        else:
            problems.append(f"isolated_tmp {data['isolated_tmp']!r} 已忽略 (ignored)：{why}")
    return extra, isolated, problems


def fix_steps():
    """两步修复命令：先看内容和校验值，再凭这个校验值安装。每步只读一次文件，看过的就是装上的。"""
    group, sha = ("wheel", "shasum -a 256") if sys.platform == "darwin" else ("root", "sha256sum")
    new = os.path.join(os.path.dirname(os.path.dirname(local_config_path())), LOCAL_CFG_NAME + ".new")
    q = shlex.quote
    look = f"""sh -c 'c=$(cat "$1") && printf "%s\\n" "$c" | cat -v && printf "%s\\n" "$c" | {sha}' sh {q(new)}"""
    # 中转文件放 root 的家目录：只有 root 能进，核对过的内容不会再被换掉
    put = (f"""sudo sh -c 'c=$(cat "$1") && [ "$(printf "%s\\n" "$c" | {sha} | cut -c1-64)" = "$3" ] """
           """|| { echo "内容和看过的不一样，没有安装"; exit 1; }; """
           f"""printf "%s\\n" "$c" > ~root/{LOCAL_CFG_NAME} """
           f"""&& install -o root -g {group} -m 0644 ~root/{LOCAL_CFG_NAME} "$2" """
           """&& echo "已装好" || { echo "没有装上"; exit 1; }' """
           f"""sh {q(new)} {q(local_config_path())} 第一步显示的sha256""")
    return new, look, put


def doctor_lines():
    """hub doctor 用：逐条写不合格原因，最后给一次修复命令。"""
    problems = local_config()[2]
    if not problems:
        return []
    new, look, put = fix_steps()
    return [f"{LOCAL_CFG_NAME}：{x}" for x in problems] + [
        f"{LOCAL_CFG_NAME} 的修复办法 (how to fix)：把正确内容写进 {new}，再分两步 (write the right content there, then two steps)\n"
        f"  第一步，看内容和 sha256 (step 1: check the content and its sha256)：\n  {look}\n"
        f"  第二步，内容无误再装，把末尾换成刚才显示的 64 位 sha256，对不上就不会装 (step 2: replace the last word with that sha256, then run)：\n  {put}"]


# ---------- 顺手提醒：明着改这个文件时要人确认（真正的保证是上面只认 root 属主） ----------
_READ_ONE = {"cat", "ls", "stat", "grep", "head", "tail", "jq"}


def _is_protected(path, base):
    if not path or "\x00" in path or len(path) > 4096:
        return False
    p = os.path.expanduser(path)
    if not os.path.isabs(p):
        p = os.path.join(base or os.path.dirname(local_config_path()), p)
    rp = os.path.realpath(p)
    ident = _identity(rp)
    home = os.path.realpath(os.path.expanduser("~"))
    for target in [local_config_path()] + [os.path.join(home, n, LOCAL_CFG_NAME) for n in ROOT_NAMES]:
        if (rp.casefold() in (target.casefold(), os.path.realpath(target).casefold())
                or (ident is not None and ident == _identity(target))):
            return True
    return False


def _single_read(cmd):
    rest = re.sub(r"\s2>(?:&1|/dev/null)(?=\s|$)", "", cmd.strip())
    words = rest.split()
    return bool(words) and words[0] in _READ_ONE and not re.search(r"[;&|<>`\n]|\$\(", rest)


def _protect_local(data, hub_home, agent):
    tool = data.get("tool_name") or ""
    inp = data.get("tool_input") or {}
    reason = _bi(f"要改动 {LOCAL_CFG_NAME}（决定哪些目录免确认），请人工确认",
                 "This changes which folders skip confirmation; please confirm")
    if tool in EDIT_TOOLS:
        cwd = data.get("cwd") or _agent_info(hub_home, agent).get("cwd")
        for key in ("file_path", "notebook_path"):
            if isinstance(inp.get(key), str) and _is_protected(inp[key], cwd if isinstance(cwd, str) else None):
                return reason
    elif tool == "Bash":
        cmd = str(inp.get("command") or "")
        if "hooks.local" in cmd.casefold() and not _single_read(cmd):
            return reason
    return None


# ---------- 直接改 tmuxhub 的消息、状态和登记文件时要人确认 ----------
# 这些文件只该由 hub 命令写。这里只看得懂命令里明写的路径（含 cd、变量、通配）；
# 先写成脚本文件再运行的看不出来。真正防伪造靠消息签名，这里是提醒。
_DATA_FILES = {"tasks.json", "agents.json", "config.json", "projects.json"}
_DATA_HINT = re.compile(r"inbox|state|tasks\.json|agents\.json|config\.json|projects|tmuxhub|agenthub", re.I)
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_WRITE_ALL = {"tee", "touch", "truncate", "rm", "rmdir", "unlink", "mv", "shred", "chmod", "chown", "sponge"}
_WRITE_TREE = {"rm", "mv", "shred"}  # 连上级目录一起删掉、搬走也算
_WRITE_DEST = {"cp", "mv", "ln", "install", "rsync", "ditto", "scp"}
_PREFIX = {"sudo", "command", "env", "nohup", "time", "nice", "exec", "do", "then", "else", "if", "elif", "while", "until",
           "!", "{", "builtin", "stdbuf", "timeout", "gtimeout", "caffeinate"}
_CODE_WRITES = re.compile(
    r"open\w*\s*\([^\n]*?,\s*(?:mode\s*=\s*)?['\"][rbt]*[wax+][bt+]*['\"]|\.open\(\s*['\"][rbt]*[wax+][bt+]*['\"]|"
    r"open\w*\s*\(?[^\n;(]*,\s*['\"]\s*\+?>|"
    r"write_text|write_bytes|(?:write|append)File|createWriteStream|copyFile|File\.write|"
    r"os\.(?:remove|unlink|rename|replace|truncate|rmdir)\b|shutil\.(?:copy\w*|move|rmtree)\b|"
    r"\.(?:unlink|rename|touch|rmtree)\(|(?:rm|unlink|rename)Sync\(|fileinput")


def _data_roots(hub_home):
    iso = os.path.realpath(ISOLATED_TMP) if ISOLATED_TMP else None
    home = os.path.expanduser("~")
    dirs = [os.path.join(home, n) for n in ROOT_NAMES] + [os.environ[k] for k in ROOT_ENVS if os.environ.get(k)]
    if hub_home:
        dirs.append(_hub_root(hub_home))
    out = set()
    for d in dirs:
        d = os.path.abspath(os.path.expanduser(d))
        if not (iso and _within(d, iso)):  # 隔离目录里的试验环境不管
            out |= {d.casefold(), os.path.realpath(d).casefold()}
    return out


def _is_data(path, base, roots, tree=False):
    """path 是不是消息、状态或登记文件；tree=True 时它们的上级目录也算。"""
    if not path or "\x00" in path or len(path) > 4096:
        return False
    full = os.path.join(base or "/", os.path.expanduser(path))
    for x in {os.path.normpath(full).casefold(), os.path.realpath(full).casefold()}:
        for r in roots:
            if x != r and not x.startswith(r + os.sep):
                continue
            rel = [y for y in x[len(r):].split(os.sep) if y]
            if rel[:1] == ["state"]:  # 用户收件箱、大总管暂停状态
                return True
            if not rel or rel == ["projects"] or (len(rel) == 2 and rel[0] == "projects"):
                if tree:
                    return True
            elif len(rel) == 1:
                if rel[0] in _DATA_FILES:
                    return True
            elif rel[0] == "projects" and (rel[2] in ("inbox", "state") or (len(rel) == 3 and rel[2] in _DATA_FILES)):
                return True
    return False


def _lex(cmd):
    """把命令拆成 [('w', 词) | ('o', 运算符)]，另给出命令替换里的命令。引号里的 > | ; 不算运算符。"""
    out, subs, buf, i, n = [], [], None, 0, len(cmd)

    def sub_end(k):
        depth = 0
        while k < n:
            if cmd[k] == "\\":
                k += 1
            elif cmd[k] == "'":
                k = cmd.find("'", k + 1)
                if k < 0:
                    return n
            elif cmd[k] in "()":
                depth += 1 if cmd[k] == "(" else -1
                if not depth:
                    return k
            k += 1
        return n
    quote = False
    while i < n:
        c = cmd[i]
        if c == "\\" and i + 1 < n:
            if cmd[i + 1] != "\n":
                buf = (buf or "") + cmd[i + 1]
            i += 2
        elif cmd.startswith("$(", i) or c == "`":
            j = sub_end(i + 1) if c == "$" else (cmd.find("`", i + 1) if cmd.find("`", i + 1) > 0 else n)
            subs.append(cmd[i + (2 if c == "$" else 1):j])
            buf, i = (buf or "") + "\x02", j + 1
        elif c == '"':
            quote, buf, i = not quote, buf or "", i + 1
        elif quote:
            buf, i = (buf or "") + c, i + 1
        elif c == "'":
            j = cmd.find("'", i + 1)
            j = n if j < 0 else j
            buf, i = (buf or "") + cmd[i + 1:j].replace("$", "\x03"), j + 1  # 单引号里的 $ 不展开
        elif c == "#" and buf is None:
            j = cmd.find("\n", i)
            i = n if j < 0 else j
        elif c in " \t\r\n;|&<>()":
            if buf is not None and not (c in "<>" and buf.isdigit()):
                out.append(("w", buf))
            buf = None
            if c in "<>;|&()\n":
                m = re.match(r"&>>?|<<<|<<-?|<>|>>|>\||[<>]&|\|\||&&|\|&|[<>;|&()\n]", cmd[i:])
                out.append(("o", m.group(0)))
                i += len(m.group(0))
            else:
                i += 1
        else:
            buf, i = (buf or "") + c, i + 1
    if buf is not None:
        out.append(("w", buf))
    return out, subs


def _expand(word, env, base):
    """变量、通配展开成可能的路径（最多 50 个）。认不出的变量原样留着。"""
    vals = [word]
    for m in re.finditer(r"\$\{?(\w+)\}?", word):
        known = env.get(m.group(1)) or ([os.environ[m.group(1)]] if os.environ.get(m.group(1)) else None)
        if known:
            vals = [v.replace(m.group(0), k) for v in vals for k in known][:50]
    out = []
    for v in vals:
        v = v.replace("\x03", "$")
        out.append(v)
        if re.search(r"[*?\[]", v):
            out += list(itertools.islice(glob.iglob(os.path.join(base or "/", os.path.expanduser(v))), 50))
            out.append(re.sub(r"\*+", "x", v))  # 还没有文件时，按“任意一个项目/文件”算
    return out[:120]


def _writes_data(cmd, base, roots, depth=0, env=None, bodies=None, tmux=None):
    """这条 shell 命令会不会直接改动 tmuxhub 的数据文件。给了 tmux 时改查另一件事：里面的 tmux 命令会不会动别人的窗口。"""
    if depth > 4:
        return False
    env, bodies = dict(env or {}), [] if bodies is None else bodies  # heredoc 正文先收起来，命令替换里也用同一份

    def keep(m):
        bodies.append(m.group(0).split("\n", 1)[1].rsplit("\n", 1)[0] if m.group(0).count("\n") > 1 else "")
        return f" \x01{len(bodies) - 1} {m.group(3)}"
    toks, subs = _lex(_HEREDOC.sub(keep, cmd))
    if any(_writes_data(x, base, roots, depth + 1, env, bodies, tmux) for x in subs):
        return True
    seg, segs = [], []
    for t in toks + [("o", "\n")]:
        if t[0] == "o" and t[1] in (";", "\n", "|", "|&", "||", "&&", "&", "(", ")"):
            if seg:
                segs.append((seg, t[1]))
            seg = []
        else:
            seg.append(t)
    piped = []  # 管道前面几段提到的路径，给 xargs 用
    for seg, end in segs:
        hit = lambda w, tree=False: any(_is_data(v, base, roots, tree) for v in _expand(w, env, base))
        words, code, i = [], [], 0
        while i < len(seg):
            kind, v = seg[i]
            if kind == "o":
                target = seg[i + 1][1] if i + 1 < len(seg) and seg[i + 1][0] == "w" else ""
                if v[-1] in ">|" and v != "<" and hit(target) or v == ">&" and not target.isdigit() and hit(target):
                    return True
                i += 2
                continue
            if v[:1] == "\x01":
                code.append(bodies[int(v[1:])])
            else:
                words.append(v)
            i += 1
        while words:
            m = re.fullmatch(r"(\w+)=(.*)", words[0], re.S)
            if m:
                env[m.group(1)] = _expand(m.group(2), env, base)
            elif words[0] in _PREFIX:
                if words[0] in ("env", "sudo", "nice", "timeout", "gtimeout", "stdbuf", "caffeinate"):
                    while len(words) > 1 and (words[1][0:1] == "-" or re.fullmatch(r"\d+[smh]?", words[1])):
                        if words[1] in ("-u", "-n", "-C", "-S", "-k", "-s") and len(words) > 2:
                            del words[2]
                        del words[1]
            else:
                break
            del words[0]
        if not words:
            continue
        if tmux and words[0][:1] == "$":
            words = _expand(words[0], env, base)[0].split() + words[1:] or words
        name, args = os.path.basename(words[0]), words[1:]
        if tmux:
            at = 0 if name == "tmux" else next((k for k, w in enumerate(words) if os.path.basename(w) == "tmux"), None) \
                if name in ("xargs", "script", "watch", "find", "parallel", "setsid", "arch") else None
            if at is not None and _tmux_targets(words[at + 1:], env, base, depth, tmux, name == "xargs"):
                return True
            if name == "osascript" and _TYPE_SCRIPT.search(" ".join(args + code)):
                return True
        if name == "xargs":
            rest = [w for w in args if os.path.basename(w) in _WRITE_ALL | _WRITE_DEST | {"sed"}]
            if rest and (any(hit(w, True) for w in piped + args)):
                return True
        plain = [a for a in args if a[:1] != "-"]
        piped = (piped if end in ("|", "|&") else []) + plain if end in ("|", "|&") else []
        if name in ("cd", "pushd"):
            to = _expand(plain[0], env, base)[0] if plain else "~"
            base = os.path.join(base or "/", os.path.expanduser(to))
        elif name == "for" and "in" in args:
            env[args[0]] = [x for w in args[args.index("in") + 1:] for x in _expand(w, env, base)][:50]
        elif name in _WRITE_ALL and any(hit(a, name in _WRITE_TREE) for a in plain):
            return True
        elif name in ("sed", "gsed", "perl", "ruby") and any(re.match(r"-[a-zA-Z0-9]*i|--in-place", a) for a in args) \
                and any(hit(a) for a in plain):
            return True
        elif name == "dd" and any(a.startswith("of=") and hit(a[3:]) for a in args):
            return True
        elif name in ("curl", "wget") and any(a in ("-o", "-O", "--output") and hit(b) for a, b in zip(args, args[1:])):
            return True
        elif name == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok") for a in args):
            if ("-delete" in args or any(os.path.basename(a) in _WRITE_ALL | _WRITE_DEST | {"sed"} for a in args)) \
                    and any(hit(a, True) for a in plain):
                return True
        elif name == "eval":
            if _writes_data(" ".join(args), base, roots, depth + 1, env, None, tmux):
                return True
        elif name in _SHELLS:
            flag = next((k for k, a in enumerate(args) if re.fullmatch(r"-[a-z]*c", a)), None)
            code += args[flag + 1:flag + 2] if flag is not None else []
            if any(_writes_data(c.replace("\x03", "$"), base, roots, depth + 1, env, None, tmux) for c in code):
                return True
        elif re.fullmatch(r"(?:python|pypy)[\d.]*|node|perl|ruby", name):
            flag = next((k for k, a in enumerate(args) if re.fullmatch(r"-[a-zA-Z]*[ceE]|--eval", a)), None)
            code += args[flag + 1:flag + 2] if flag is not None else []
            if tmux and any(_code_types(c.replace("\x03", "$"), base, depth) for c in code):
                return True
            if any(_code_writes_data(c.replace("\x03", "$"), base, roots) for c in code) or (
                    any(_CODE_WRITES.search(c) for c in code) and any(hit(a) for a in plain)):
                return True
        if name in _WRITE_DEST:
            dest = next((b for a, b in zip(args, args[1:]) if a in ("-t", "--target-directory")), plain[-1] if len(plain) > 1 else "")
            if dest and (hit(dest, name == "rsync") or any(
                    hit(dest.rstrip("/") + "/" + os.path.basename(a.rstrip("/"))) for a in plain if a != dest)):
                return True
    return False


# 只读打开：open("…")、open("…", "r")、Path("…").read_text()，里面的路径不算要写的
_CODE_READS = re.compile(r"""(?<![\w.])open\(\s*f?(['"])[^'"\n]*\1\s*(?:,\s*(?:mode\s*=\s*)?['"]r[bt]?['"]\s*)?(?:,\s*(?:errors|encoding)\s*=\s*['"][\w-]*['"]\s*)*\)"""
                         r"""|Path\(\s*(['"])[^'"\n]*\2\s*\)\.read_(?:text|bytes)\(""")


def _code_writes_data(code, base, roots):
    """python/node 之类的代码：既有写文件的动作，又写明了数据文件的路径。"""
    if not _CODE_WRITES.search(code):
        return False
    code = _CODE_READS.sub(" ", code)
    texts = [m.group(2) for m in re.finditer(r"(['\"])((?:\\.|(?!\1).)*)\1", code)]
    if any(_is_data(t, base, roots) for t in texts):
        return True
    # 路径是拼起来的：同一段代码里既有安装目录，又有数据文件的名字
    home = os.path.expanduser("~").casefold()
    whole = any(_is_data(t, base, roots, True) for t in texts) or (
        re.search(r"Path\.home\(\)|expanduser|homedir|environ|" + re.escape(home), code, re.I) and any(t.strip("/~") in ROOT_NAMES for t in texts))
    return bool(whole) and any(re.search(r"(?:^|/)(?:inbox|state)(?:/|$)|(?:^|/)(?:tasks|agents|config|projects)\.json$", t) for t in texts)


def _protect_data(data, hub_home, agent):
    tool, inp = data.get("tool_name") or "", data.get("tool_input") or {}
    reason = _bi("要直接改 tmuxhub 的消息、状态或登记文件（应该用 hub 命令改），请人工确认",
                 "This edits tmuxhub messages or records directly instead of through hub; please confirm")
    cwd = data.get("cwd") or _agent_info(hub_home, agent).get("cwd")
    cwd = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else None
    roots = _data_roots(hub_home)
    if tool in EDIT_TOOLS:
        if any(_is_data(p.replace("\\ ", " "), cwd, roots) for p in _tool_paths(data)):
            return reason
    elif tool == "Bash":
        cmd = str(inp.get("command") or "")
        if not _DATA_HINT.search(re.sub(r"['\"\\]", "", cmd)) and not (cwd and _is_data(cwd, None, roots, True)):
            return None
        try:
            hit = _writes_data(cmd, cwd, roots)
        except Exception:  # 看不懂的命令不能让钩子退出，那样别的检查也没了：明写了安装目录就问一句
            hit = bool(_formal_root_re(hub_home).search(cmd))
        if hit:
            return reason
    return None


# ---------- 往别的会话窗口里打字要人确认 ----------
# 直接打进窗口的字没有发件人，对方会当成用户说的。会话之间说话只该用 hub send；hub 自己投递不经过这里。
_TMUX_SPEC = {  # 会往窗口里送字，或换掉窗口里的程序的 tmux 命令，和它们的参数
    "send-keys": "FHKlMN:Rt:X", "send-prefix": "2t:", "paste-buffer": "db:prs:t:", "pipe-pane": "IOt:",
    "respawn-pane": "c:e:kt:", "respawn-window": "c:e:kt:",
    "set-buffer": "ab:t:n:w", "load-buffer": "b:t:w"}
_TMUX_ALIAS = {"send": "send-keys", "pasteb": "paste-buffer", "pipep": "pipe-pane", "respawnp": "respawn-pane", "respawnw": "respawn-window", "setb": "set-buffer", "loadb": "load-buffer"}
_TMUX_NEST = ("run-shell", "if-shell", "set-hook", "bind-key", "command-prompt", "confirm-before", "display-popup", "display-menu", "source-file")
_TMUX_NEST_ALIAS = {"run": "run-shell", "if": "if-shell", "bind": "bind-key", "confirm": "confirm-before", "popup": "display-popup",
                    "menu": "display-menu", "source": "source-file"}
_TMUX_VERBS = re.compile(r"(?<![\w-])(?:%s)(?![\w-])" % "|".join([*_TMUX_SPEC, *(k for k in _TMUX_ALIAS if k != "send")]))
_HUB_SESSION = re.compile(r"hub(?:-|$)")
_TYPE_SCRIPT = re.compile(r"write\s+text|keystroke|key\s+code|do\s+script", re.I)


def _tmux_where(target):
    """目标现在是哪个窗口：(tmux 会话, 窗口名, 窗口编号)。只查不改；查不到返回 None。"""
    try:
        r = subprocess.run(["tmux", "display-message", "-p", "-t", target, "#{session_name}\t#{window_name}\t#{window_id}"],
                           capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    p = r.stdout.rstrip("\n").split("\t")
    return tuple(p) if r.returncode == 0 and len(p) == 3 and p[2] else None


def _tmux_own():
    pane = os.environ.get("TMUX_PANE")
    return _tmux_where(pane) if pane else None


def _tmux_private(flag, name):
    """命令写明用另一套 tmux（隔离测试都这样）：那里没有用户的会话窗口。"""
    if not name or re.search(r"[$\x02]", name):
        return False  # 认不出是哪一套，按正在用的算
    ours = {"default", os.environ.get("HUB_TMUX_SOCKET") or "default"}
    cur = (os.environ.get("TMUX") or "").split(",")[0]
    if flag == "-L":
        return name not in ours | {os.path.basename(cur)}
    return os.path.realpath(name) != os.path.realpath(cur or "/") and os.path.basename(name) not in ours


def _tmux_targets(args, env, base, depth, check, piped):
    """循环变量有几个值就各查一遍；xargs 从管道拿目标，看不见是谁，补一个认不出的。"""
    names = {m for a in args for m in re.findall(r"\$\{?(\w+)\}?", a) if len(env.get(m) or ()) > 1}
    if piped:
        args = [("$x" if a == "{}" else a) for a in args] + (["$x"] if args and args[-1] == "-t" else [])
    if not names:
        return check(args, env, base, depth)
    n = names.pop()
    return any(_tmux_targets(args, dict(env, **{n: [v]}), base, depth, check, False) for v in env[n])


def _tmux_types(args, env, base, depth):
    """tmux 后面这串参数，会不会动到别的 hub 会话的窗口。"""
    args = [_expand(a, env, base)[0] for a in args]
    while args and args[0][:1] == "-":
        flag, rest = args[0][:2], args[0][2:]
        del args[0]
        if flag in ("-L", "-S", "-f", "-c", "-T"):
            if not rest and args:
                rest = args.pop(0)
            if flag in ("-L", "-S") and _tmux_private(flag, rest):
                return False
            if flag == "-c" and _types_to_others(rest, base, depth + 1, env):
                return True
    cmds, cur = [], []
    for a in args:  # tmux 用单独的 ; 隔开几条命令
        if a == ";" or a.endswith(";"):
            cmds.append(cur + ([a[:-1]] if len(a) > 1 else []))
            cur = []
        else:
            cur.append(a)
    return any(_tmux_one(c[0], c[1:], env, base, depth) for c in cmds + [cur] if c)


def _tmux_one(verb, args, env, base, depth):
    full = _TMUX_ALIAS.get(verb) or _TMUX_NEST_ALIAS.get(verb) or verb
    names = [full] if full in _TMUX_SPEC or full in _TMUX_NEST else [k for k in (*_TMUX_SPEC, *_TMUX_NEST) if len(verb) > 3 and k.startswith(verb)]  # tmux 认简写
    if not names:
        return False
    if names[0] in _TMUX_NEST:  # 里面还套着命令
        if names[0] == "source-file":
            return True
        text = " ".join(args)
        return _types_to_others(text, base, depth + 1, env) or any(
            _tmux_types(ws[k:], env, base, depth + 1) for a in [*args, text] for ws in [_words(a)]
            for k, w in enumerate(ws[:50]) if w in _TMUX_SPEC or w in _TMUX_ALIAS)
    name = names[0]
    if name in ("set-buffer", "load-buffer"):
        return True  # 贴进窗口的内容就是从这里换的，hub 投递时用的也是它
    try:
        opts = getopt.getopt(args, _TMUX_SPEC[name])[0]
    except getopt.GetoptError:
        opts = [("-t", a) for a in args if "hub" in a] or [("-t", "?")]
    own = _tmux_own()
    for g in [v for k, v in opts if k == "-t"]:  # 没写目标就是自己的窗口
        at = _tmux_where(g) if g else None
        if at:
            if _HUB_SESSION.match(at[0]) and not (own and own[2] == at[2]):
                return True
        elif not g or re.search(r"[$\x02{}%@?]", g) or _HUB_SESSION.match(g.lstrip("=")):  # 认不出，或窗口还没建
            return True
    return False


def _words(text):
    return [v for k, v in _lex(text)[0] if k == "w"]


def _types_to_others(cmd, base, depth=0, env=None):
    return _writes_data(cmd, base, (), depth, env, None, _tmux_types)


def _code_types(code, base, depth):
    """python/node 之类的代码里调 tmux。"""
    if "tmux" not in code or not _TMUX_VERBS.search(code):
        return False
    texts = [m.group(2) for m in re.finditer(r"(['\"])((?:\\.|(?!\1).)*)\1", code)]
    if any(re.search(r"\btmux\s", t) and _types_to_others(t, base, depth + 1) for t in texts):
        return True
    flag = next((i for i, t in enumerate(texts) if t in ("-L", "-S")), None)
    if flag is not None and flag + 1 < len(texts) and _tmux_private(texts[flag], texts[flag + 1]):
        return False
    return any(t in _TMUX_SPEC or t in _TMUX_ALIAS for t in texts) and any(t == "tmux" or t.endswith("/tmux") for t in texts)


def _protect_windows(data, hub_home, agent):
    if data.get("tool_name") != "Bash":
        return None
    cmd = str((data.get("tool_input") or {}).get("command") or "")
    plain = re.sub(r"['\"\\]", "", cmd)
    if "tmux" not in plain and "osascript" not in plain:
        return None
    cwd = data.get("cwd")
    try:
        hit = _types_to_others(cmd, cwd if isinstance(cwd, str) and os.path.isabs(cwd) else None)
    except Exception:  # 看不懂的不能让钩子退出：写了这类命令就问一句
        hit = bool(_TMUX_VERBS.search(plain))
    if hit:
        return _bi("要往别的会话窗口里打字，或换掉它里面的程序（会话之间说话应该用 hub send），请人工确认",
                   "This types into the window of another session or replaces its program (sessions should talk through hub send); please confirm")
    return None


_extra_dirs, ISOLATED_TMP, _ = local_config()
TEMP_DIRS = tuple(_extra_dirs) + BASE_TEMP_DIRS  # 写临时文件不弹


def guard(agent, event, data, hub_home):
    """PreToolUse 纵深防线。返回 (permissionDecision, reason) 或 None。"""
    if event != "PreToolUse":
        return None
    info = _agent_info(hub_home, agent)
    if info.get("helper") or agent == "setup-helper":
        return _helper_guard(data, hub_home)
    why = _protect_local(data, hub_home, agent)
    if why:
        return "ask", why
    why = _protect_data(data, hub_home, agent)
    if why:
        return "ask", why
    why = _protect_windows(data, hub_home, agent)
    if why:
        return "ask", why
    return _normal_guard(data, hub_home, agent)


def decide(event, data):
    """事件 -> (state|None, detail)。None 表示不改写状态。"""
    if event == "SessionStart":
        return "idle", "source=%s" % data.get("source", "")
    if event == "UserPromptSubmit":
        return "busy", "prompt(%d chars)" % len(data.get("prompt", "") or "")
    if event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        return "busy", "%s:%s" % (event, data.get("tool_name", ""))
    if event == "Stop":
        return "idle", "turn_end"
    if event == "StopFailure":
        err = data.get("error") or ""
        detail = "error=%s" % (err if isinstance(err, str) else json.dumps(err, ensure_ascii=False))
        return "off", detail
    if event == "Notification":
        ntype = data.get("notification_type") or data.get("type") or ""
        msg = (data.get("message") or "")[:200]
        if ntype in ("permission_prompt", "agent_needs_input", "elicitation_dialog", "elicitation_url_dialog"):
            return "ask", "%s: %s" % (ntype, msg)
        if ntype == "idle_prompt":
            return "idle", "idle_prompt"
        if ntype == "quota_auto_resume_fired":
            return "busy", "auto_resume"  # 配额暂停后自动恢复触发：正在恢复运行，不是额度用完
        return None, "notification:%s" % ntype
    if event == "SessionEnd":
        return "off", "reason=%s" % data.get("reason", "")
    return None, ""


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    event = data.get("hook_event_name", "")
    hub_home = os.environ.get("HUB_HOME") or _default_root()
    agent = os.environ.get("HUB_AGENT") or "unknown"
    state_dir = os.path.join(hub_home, "state")
    try:
        os.makedirs(state_dir, exist_ok=True)
    except Exception:
        return 0

    state, detail = decide(event, data)
    blocked = guard(agent, event, data, hub_home)
    now = int(time.time())
    try:
        # 审计日志用追加写（O_APPEND）：单行小写入在多进程并发下是原子的，此规模无需再加锁
        with open(os.path.join(state_dir, "%s.events.jsonl" % agent), "a") as f:
            f.write(json.dumps({"t": now, "event": event, "state": state, "detail": detail},
                               ensure_ascii=False) + "\n")
    except Exception:
        pass

    if state:
        payload = {"state": state, "since": now, "detail": detail}
        path = os.path.join(state_dir, "%s.json" % agent)
        tmp = path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)  # 原子写，避免并发读到半截
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if blocked:
        decision, reason = blocked
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": decision,
            "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
