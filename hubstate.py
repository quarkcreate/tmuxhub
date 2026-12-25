"""会话状态识别（hub 与 ui.py 共用）。

优先读 Claude Code hooks 写的 state/<名字>.json（busy/idle/ask/off），
状态文件过期（busy 超过 BUSY_STALE 无更新）或非 Claude 会话时，退回屏幕正则。
额度用完优先看 hook 的 StopFailure(error=rate_limit)，否则用 hubquota 识别屏幕报错行。
"""
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path


def _load_i18n():
    """双语文字，全进程共用一份。"""
    import importlib.util
    import sys
    if "hubi18n" not in sys.modules:
        spec = importlib.util.spec_from_file_location("hubi18n", Path(__file__).resolve().parent / "hubi18n.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["hubi18n"] = mod
    return sys.modules["hubi18n"]


hubi18n = _load_i18n()
_t = hubi18n.t


# ---------- 消息到底是谁发的 ----------
# “我”只留给面板：面板核对过口令的请求才算用户本人。终端里发的记“终端”，不算用户授权。
USER, TERMINAL, TERMINAL_SHOWN, UNVERIFIED = "我", "终端", "用户（终端）", "来源未核实"

# 正常发件人只有这些写法。别的（“我”后面带空格、看不见的字符、换行、方括号）是有人直接改了收件箱文件
SENDER_OK = re.compile(r"(?:[A-Za-z0-9_.-]{1,64}/)?(?:[A-Za-z0-9_.-]{1,32}(?:（代发）)?|我|终端|系统|看门狗|投递器)")


def panel_sig(secret, project, e):
    """用面板口令给一条消息签名：会话改得了收件箱文件，但没有口令就签不出来。"""
    data = json.dumps([project or "", *(str(e.get(k) or "") for k in ("id", "from", "to", "ts", "text", "source"))], ensure_ascii=False)
    return hmac.new(secret.encode(), data.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:32]


def data_sig(secret, *parts):
    """给 hub 自己记的东西签名；第一项写用途，不同用途的签名不能互相顶替。"""
    return hmac.new(secret.encode(), json.dumps(parts, ensure_ascii=False).encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:32] if secret else ""


def hub_sig(secret, project, e):
    """hub 自己写进收件箱的消息（会话、系统、看门狗发的）的签名。开头不同，不能拿去冒充面板签名。"""
    data = json.dumps(["hub", project or "", *(str(e.get(k) or "") for k in ("id", "from", "to", "ts", "text"))], ensure_ascii=False)
    return hmac.new(secret.encode(), data.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:32]


def from_hub(secret, project, e):
    return bool(secret) and e.get("via") == "hub" and hmac.compare_digest(
        str(e.get("sig") or "").encode("utf-8", "replace"), hub_sig(secret, project, e).encode())


def panel_token(base, create=False):
    """本机口令：面板登录用，也用来给消息签名。create：没有就建（同时有两个在建时，以先建成的为准）。"""
    p = Path(base) / ".ui_token"
    for _ in range(20):
        try:
            t = p.read_text().strip()
            if t or not create:
                return t
        except FileNotFoundError:
            if not create:
                return ""
            try:
                fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            t = secrets.token_hex(16)
            with os.fdopen(fd, "w") as f:
                f.write(t + "\n")
            return t
        time.sleep(0.05)  # 别的进程刚建好文件、还没写进去
    t = secrets.token_hex(16)  # 一直是空的：坏文件，重写
    p.write_text(t + "\n")
    return t


def from_panel(secret, project, e):
    return bool(secret) and e.get("via") == "panel" and hmac.compare_digest(
        str(e.get("sig") or "").encode("utf-8", "replace"), panel_sig(secret, project, e).encode())


def in_box(e, name):
    """从 name 的收件箱读出来的一条：签名盖着收件人，收件人不是这个箱的主人就是从别处抄来的，不能算数。"""
    if isinstance(e, dict) and e.get("sig") and e.get("to") != name:
        return dict(e, via="copied")
    return e


def is_user(sender):
    return str(sender or "").rpartition("/")[2] == USER


def sender_shown(e, verified, signed):
    """给人和会话看的发件人。verified：面板签名对得上；signed：hub 签名对得上。
    没核实过的“我”不能显示成用户本人；自称面板、某个会话或系统发的却验不过签名，写明来源未核实。"""
    head, slash, base = str(e.get("from") or "").rpartition("/")
    if ("via" in e and e["via"] != "hub" and not verified) or not SENDER_OK.fullmatch(str(e.get("from") or "")):
        return UNVERIFIED
    if not verified and not signed and (e.get("sig") or base not in (USER, TERMINAL)):
        return UNVERIFIED
    if base == TERMINAL or (base == USER and not verified):
        base = TERMINAL_SHOWN
    return head + slash + base


CURSORS = ("❯", "›", ">")  # Claude/ollama 用 ❯，codex 用 ›，agy 用 >
OPT = re.compile(r"^\s*(❯|›|>)?\s*(\d+\.\s*)?(Yes|No|Allow|Deny|Don'?t\s+trust|Do not trust|Trust|允许|拒绝|信任|不信任)\b")
_SPINNERS = "·✢✳✶✻✽✺✹✸✷●○◐◓◑◒◴◵◶◷⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
BUSY_STATUS = re.compile(
    # Complete CLI status rows. Require elapsed-time/interrupt/token suffix so
    # prose merely mentioning “Working” or “Thinking” stays inert.
    r"(?:•\s+[A-Za-z][A-Za-z'-]*\s*\([^)]*(?:esc to interrupt|↓\s*[\d.,]+k?\s*tokens)[^)]*\)|"
    r"[" + _SPINNERS + r"]\s*[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’-]*(?:…|\.\.\.|⋯)"  # 转圈词可能带重音：Sautéing
    r"(?:\s*\([^)]*(?:esc to interrupt|↓\s*[\d.,]+k?\s*tokens|\d+\s*[hms])[^)]*\))?|"
    # 几个词的要带计时才认，免得把“· Run it…”这种正文当成在忙
    r"[" + _SPINNERS + r"]\s*[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’ -]{0,60}(?:…|\.\.\.|⋯)"
    r"\s*\([^)]*(?:esc to interrupt|↓\s*[\d.,]+k?\s*tokens|\d+\s*[hms])[^)]*\)|"
    r"…\s*\([^)]*(?:esc to interrupt|↓\s*[\d.,]+k?\s*tokens|\d+\s*[hms])[^)]*\))", re.I)
ASK_ACTIVE_HINT = re.compile(
    r"^\s*(?:Do you want\b|Do you trust\b|Would you like\b|(?:Press\s+)?Enter to (?:confirm|select)\b|"
    r"Confirm\b|Trust\b|Allow\b|Deny\b|Proceed\b|"
    r"是否(?:信任|继续|确认)|(?:信任|确定)(?:此|这个|该)?(?:工作)?文件夹|"
    r"确定(?:要|吗|？|\?)|继续(?:吗|？|\?)|请确认|"
    r"[^\"“‘>│⎿]{0,100}\?\s*\[(?:y/n|yes/no)\]\s*:?$)", re.I)
EXIT = re.compile(r"^\[hub\] \S+ 已退出", re.M)
BUSY_STALE = float(os.environ.get("HUB_STATE_BUSY_STALE", "600"))  # busy 状态文件多少秒没更新就视为过期
QUOTA_RETRY = 300  # 因额度停下、又不知道恢复时间：多少秒后看屏幕，空闲就恢复
QUOTA_RETRY_BLOCKED = 1800  # 同上，但额度报错还是屏幕上最后一条内容
RECHECK_SECONDS = float(os.environ.get("HUB_STATE_RECHECK_SECONDS", "10"))  # ask/busy 多久后复核屏幕

LABELS = {"busy": _t("忙"), "idle": _t("空闲"), "ask": _t("等你确认"), "quota": _t("额度用完"),
          "off": _t("已退出"), "needs_login": _t("需要登录")}
LOGIN_PATTERNS = {
    "agy": re.compile(
        r"^\s*(?:eligibility\s+token\s+expired\.\s*sign\s+in\s+to\s+continue\.?|"
        r"sign\s+in\s+with\s+google(?:\s+to\s+continue\b.*)?)\s*$|"
        r"^\s*https?://accounts\.google\.com/(?:o/oauth2|signin)\S*\s*$", re.I | re.M),
    "claude": re.compile(
        r"^\s*(?:invalid\s+api\s+key\s*[·:—-]\s*)?please\s+run\s+/login\b|"
        r"^\s*select\s+login\s+method\b", re.I | re.M),
    "codex": re.compile(
        r"^\s*sign\s+in\s+with\s+chatgpt\b|"
        r"^\s*press\s+enter\s+to\s+continue(?:\s*/\s*log\s+in)?\s*$", re.I | re.M),
}
LOGIN_PATTERNS["ollama"] = LOGIN_PATTERNS["claude"]
LOGIN_MENU_CURSOR = re.compile(r"^\s*(?:❯|›|>)\s*\d+\.\s*", re.M)
SESSION_PROMPT = re.compile(r"^\s*(?:❯|›|>)\s*(?!\d+\.)(.*)$")
PROMPT_RULE = re.compile(r"^\s*[─━]{3,}\s*$")
# 新版 claude 把会话名写在输入框上边线里：──────── boss ─
PROMPT_TOP_RULE = re.compile(r"^\s*[─━]{3,}(?:\s\S.{0,80}\s[─━]+)?\s*$")


_EDGE_TOP = re.compile(r"^[─━]{3,}(?:\s\S.{0,80}\s[─━]+)?\s*$")
_EDGE_END = re.compile(r"^[─━]{3,}\s*$")


def composer_span(lines):
    """claude 底部的输入框：返回 (❯ 那行, 下边线那行)，认不准返回 None。

    两条边线和 ❯ 都要顶格，正文续行都有缩进，下面只有状态行。确认框出现时输入框会收起，
    而且框里的 ❯ 后面是带编号的选项，所以不会把确认框认成输入框。
    """
    end = next((i for i in range(len(lines) - 1, -1, -1) if _EDGE_END.match(lines[i])), None)
    if end is None:
        return None
    below = [l for l in lines[end + 1:] if l.strip()]
    if len(below) > 12 or any(ASK_ACTIVE_HINT.search(l) or _NUM_OPT.match(l) or OPT.match(l) for l in below):
        return None
    top = next((i for i in range(end - 1, -1, -1) if _EDGE_TOP.match(lines[i])), None)
    if top is None:
        return None
    row = next((i for i in range(top + 1, end) if lines[i].strip()), None)
    if row is None or not re.match(r"^[❯›>](?:\s|$)", lines[row]) or LOGIN_MENU_CURSOR.match(lines[row]):
        return None
    if any(l.strip() and not l[:1].isspace() for l in lines[row + 1:end]):
        return None
    return row, end


def blank_composer(text):
    """把输入框里的字换成空行（保留 ❯）：里面是还没发出去的消息，不能当成确认框、额度或登录提示。"""
    lines = (text or "").splitlines()
    span = composer_span(lines)
    if not span:
        return text or ""
    row, end = span
    return "\n".join([*lines[:row], lines[row][:1], *[""] * (end - row - 1), *lines[end:]])


def has_session_input(text):
    """True only for a prompt row framed above and below by horizontal rules."""
    if composer_span((text or "").splitlines()):
        return True  # 消息长时下边线离 ❯ 很远
    lines = (text or "").splitlines()[-60:]
    for i, line in enumerate(lines):
        m = SESSION_PROMPT.match(line)
        if not m or LOGIN_MENU_CURSOR.match(line):
            continue
        before = any(PROMPT_TOP_RULE.match(x) for x in lines[max(0, i - 5):i])
        after = any(PROMPT_RULE.match(x) for x in lines[i + 1:i + 6])
        if before and after:
            return True
    return False


def needs_login(text, kind=None):
    """Recognize provider login screens, excluding framed session input prompts."""
    text = blank_composer(text)
    lines = (text or "").splitlines()[-40:]
    tail = "\n".join(lines)
    if not tail.strip() or has_busy_status(tail):
        return False
    pattern = LOGIN_PATTERNS.get(str(kind or "").lower())
    if not pattern:
        return False
    matches = []
    for line in lines:
        candidate = re.sub(r"^\s*(?:❯|›|>)\s*\d+\.\s*", "", line)
        if pattern.search(candidate):
            matches.append(candidate.strip())
    if not matches:
        return False
    # Explicit invalid credentials is a hard auth failure even when the CLI leaves its prompt visible.
    hard_claude_auth = (str(kind or "").lower() in ("claude", "ollama") and
                        re.search(r"^\s*invalid\s+api\s+key\s*[·:—-]\s*please\s+run\s+/login\b",
                                  tail, re.I | re.M))
    if has_session_input(tail) and not hard_claude_auth:
        return False
    # Quoted/captured prose does not count as a login screen.
    if any(re.match(r"^(?:>|│|⎿|[-*•])\s", line) for line in matches):
        return False
    return True


def read_state_file(state_dir, name):
    try:
        with open(os.path.join(str(state_dir), "%s.json" % name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------- codex/agy 原始屏幕允许：窗口大小记录 ----------
RAW_WATCH_MIN_WIDTH = 40
RAW_WATCH_HOOKS = ("window-resized[8766]", "window-layout-changed[8766]")  # 改窗口大小；分屏、拖窗格
# list-windows 里读计数用：窗口里只有一个窗格、两个钩子都还在才给出数字；分了屏（框可能被挡住）、
# 钩子被用户的设置整组替换、tmux 太旧，都给空，按“说不清”处理
RAW_WATCH_COUNT_FMT = ("#{?#{&&:#{==:#{window_panes},1},#{&&:#{m:*@hub_resizes*,#{%s}},#{m:*@hub_resizes*,#{%s}}}},"
                       "#{@hub_resizes},}" % RAW_WATCH_HOOKS)
RAW_WATCH_MIN_WIDTH_REASON = (
    _t("确认框显示期间窗格最窄只有 {width} 列，不到 40 列，内容可能被挤得看不全，"
    "不能在这里允许；请到终端里自己查看确认框后按 y 或回车"))
RAW_WATCH_CHANGED_REASON = (
    _t("确认框显示期间终端窗口大小变过（可能先变小又拉回来），不能在这里允许；"
    "请到终端里自己查看确认框后按 y 或回车"))
RAW_WATCH_UNKNOWN_REASON = (
    _t("说不清确认框出现前窗口大小有没有变过（缺少框出现前的记录、窗口重建或终端钩子没生效），"
    "不能在这里允许；请到终端里自己查看确认框后按 y 或回车"))


def raw_watch_path(state_dir, name):
    return os.path.join(str(state_dir), "%s.rawwatch.json" % name)


def _raw_watch_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _raw_watch_snap_valid(snap):
    if not isinstance(snap, dict):
        return False
    wid = snap.get("window_id")
    if not isinstance(wid, str) or not wid:
        return False
    for key in ("window_width", "pane_width", "count"):
        if not _raw_watch_int(snap.get(key)):
            return False
    if snap.get("window_width", 0) <= 0 or snap.get("pane_width", 0) <= 0 or snap.get("count", -1) < 0:
        return False
    return snap.get("hook_ok", True) is not False


def _raw_watch_base_valid(base):
    if not isinstance(base, dict):
        return False
    if not _raw_watch_snap_valid(base):
        return False
    return all(k in base for k in ("window_id", "window_width", "pane_width", "count"))


def _raw_watch_base(snap):
    return {"window_id": snap["window_id"], "window_width": snap["window_width"],
            "pane_width": snap["pane_width"], "count": snap["count"]}


def _raw_watch_load(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def raw_watch_observe(state_dir, name, snap, box_present, box_id=""):
    """记录/比对一个 codex/agy 会话的窗口大小。只返回新状态；没变化不写盘。
    box_present=False 时记下框出现前的基线；box_present=True 时和基线比，变过/拿不准一直保留到框消失。"""
    os.makedirs(str(state_dir), exist_ok=True)
    path = raw_watch_path(state_dir, name)
    lock_path = os.path.join(str(state_dir), ".rawwatch.lock")
    with open(lock_path, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            old = _raw_watch_load(path)
            valid = _raw_watch_snap_valid(snap)
            cur_pw = snap.get("pane_width") if isinstance(snap, dict) and _raw_watch_int(
                snap.get("pane_width")) and snap.get("pane_width") > 0 else None
            if not box_present:
                now = _raw_watch_base(snap) if valid else None
                # 连着两次没有框、大小也没变，才记成基线：窗口刚改完大小、画面还在重画时，会一下子认不出框
                if valid and now in (old.get("baseline"), old.get("last")):
                    new = {"v": 1, "box": False, "box_id": "", "baseline": now, "last": now,
                           "min_width": snap["pane_width"], "changed": False, "unknown": False}
                else:
                    new = {"v": 1, "box": False, "box_id": "", "baseline": None, "last": now,
                           "min_width": None, "changed": False, "unknown": True}
            else:
                old_box = bool(old.get("box"))
                raw_base = old.get("baseline")
                base = raw_base if _raw_watch_base_valid(raw_base) else None
                changed = bool(old.get("changed")) if old_box else False
                unknown = bool(old.get("unknown")) or base is None
                old_min = old.get("min_width") if old_box and _raw_watch_int(old.get("min_width")) else None
                base_pw = base.get("pane_width") if base is not None else None
                if old_box:
                    widths = [w for w in (old_min, cur_pw) if w is not None]
                else:
                    widths = [w for w in (base_pw, cur_pw) if w is not None]
                min_width = min(widths) if widths else None
                if not valid:
                    unknown = True
                if base is not None and valid:
                    if base.get("window_id") != snap.get("window_id"):
                        unknown = True
                    if (base.get("window_width") != snap.get("window_width")
                            or base.get("pane_width") != snap.get("pane_width")
                            or base.get("count") != snap.get("count")):
                        changed = True
                elif valid and base is None:
                    unknown = True
                new = {"v": 1, "box": True,
                       "box_id": str(box_id or (old.get("box_id") if old_box else "") or ""),
                       "baseline": base, "min_width": min_width,
                       "changed": bool(changed), "unknown": bool(unknown)}
            if old != new:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(new, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            return new
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def raw_watch_reason(state):
    """原始屏幕允许前的窗口大小规则：不能确定没问题就返回大白话原因。"""
    if not isinstance(state, dict):
        return RAW_WATCH_UNKNOWN_REASON
    width = state.get("min_width")
    if _raw_watch_int(width) and width < RAW_WATCH_MIN_WIDTH:
        return RAW_WATCH_MIN_WIDTH_REASON.format(width=width)
    if state.get("changed"):
        return RAW_WATCH_CHANGED_REASON
    if state.get("unknown") or not _raw_watch_base_valid(state.get("baseline")):
        return RAW_WATCH_UNKNOWN_REASON
    return ""


def options(lines):
    idx = [i for i, l in enumerate(lines) if OPT.match(l)]
    cur = next((k for k, i in enumerate(idx) if lines[i].lstrip().startswith(CURSORS)), None)
    return idx, cur


_NUM_OPT = re.compile(r"^(\s*(?:❯|›|>)?\s*)(\d+)[.)]\s+(\S.*)$")


def _indent(line):
    return len(line) - len(line.lstrip())


def menu(lines):
    """屏幕最下面那个带光标的选项菜单：[{"i": 首行号, "text": 整项文字, "cur": 是否光标所在}]。

    折行的选项拼成一整项（“以后不再问”常被折到下一行），中间认不出含义的选项也算一项，
    这样上下键的步数才对。编号不连续、对不齐就当没看懂，返回 []。
    """
    c = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].lstrip().startswith(CURSORS)
              and (_NUM_OPT.match(lines[i]) or OPT.match(lines[i]))), None)
    if c is None:
        return []
    m = _NUM_OPT.match(lines[c])
    if not m:  # 没有编号的菜单：只认紧挨着的已知选项
        lo = hi = c
        while lo > 0 and OPT.match(lines[lo - 1]):
            lo -= 1
        while hi + 1 < len(lines) and OPT.match(lines[hi + 1]):
            hi += 1
        return [{"i": i, "text": re.sub(r"^\s*(?:❯|›|>)?\s*", "", lines[i]).strip(), "cur": i == c}
                for i in range(lo, hi + 1)]
    col = len(m.group(1))

    def item(i, want):
        x = _NUM_OPT.match(lines[i])
        return x.group(3).strip() if x and int(x.group(2)) == want and len(x.group(1)) == col else None

    out, n, wrap, k = [{"i": c, "text": m.group(3).strip(), "cur": True}], int(m.group(2)), [], c - 1
    want = n - 1
    while want >= 1:
        if k < 0:
            return []
        t = item(k, want)
        if t is not None:
            out.insert(0, {"i": k, "text": " ".join([t, *wrap]), "cur": False})
            want, wrap = want - 1, []
        elif lines[k].strip():
            if _indent(lines[k]) <= col:
                return []
            wrap.insert(0, lines[k].strip())
        k -= 1
    want, blank = n + 1, False
    for k in range(c + 1, len(lines)):
        if not lines[k].strip():
            blank = True
            continue
        t = item(k, want)
        if t is not None:
            out.append({"i": k, "text": t, "cur": False})
            want, blank = want + 1, False
        elif not blank and _indent(lines[k]) > col:
            out[-1]["text"] += " " + lines[k].strip()
        else:
            break
    return out


def pure_yes(text, trust=True):
    """只接受“只批这一次”的选项；一直允许、以后不再问、整段对话放开等更宽的授权一律不算。

    “信任此文件夹”以后不再问，但它是单独的一种框、按钮上也写明是信任：由人点时可以选，
    自动代批（trust=False）不选。
    """
    t = re.sub(r"^\s*(?:❯|›|>)?\s*(?:\d+[.)]\s*)?", "", text or "").strip()
    t = re.sub(r"\s*\((?:[a-z]|esc|enter|tab)\)\s*$", "", t, flags=re.I)  # codex 末尾的快捷键提示
    if re.search(r"always|don.?t ask|\ball\b|auto|本次会话|一直|不再|始终|永远|所有|全部", t, re.I):
        return False
    if not trust and re.search(r"trust|信任", t, re.I):
        return False
    return bool(re.fullmatch(
        r"(Yes|Allow|Trust(?:\s+this\s+folder)?|Yes,?\s+I\s+trust\s+this\s+folder|允许|信任(?:此文件夹)?)"
        r"(\s*,?\s*(proceed|continue|this time|once|yes|allow(?: once| tool call| creation)?|accept this change))?"
        r"[\s.!。]*", t, re.I))


# 提问框（AskUserQuestion）的页脚前面还有 “↑/↓ to navigate · ”
MENU_FOOT = re.compile(r"^\s*(?:↑/↓ to navigate\s*·.*?|(?:Press\s+)?)enter to (?:confirm|select)\b", re.I)
ASK_QUESTION_TIP = _t("这是问卷，请在下面的对话框里直接选")
_ASK_QUESTION_HEAD = re.compile(r"^\s*Ask(?:\s*·)?\s+\S")
# 页脚随光标和宽度变：enter to select / submit / confirm，space to toggle（多选）；窄窗口会裁掉开头几段。
# 只认“几段‘某键 to 做什么’，最后一段是 esc to cancel，前面有回车或空格的操作”
_ASK_QUESTION_FOOT = re.compile(
    r"^\s*(?:\S+ to [\w ]+?\s*·\s*)*(?:enter to (?:select|submit|confirm)|space to toggle)\s*·\s*"
    r"(?:\S+ to [\w ]+?\s*·\s*)*esc to cancel\s*$", re.I)
_ASK_OPTION = re.compile(r"^\s*(?:❯\s*)?\d+\.\s+\S")
_ASK_CURSOR = re.compile(r"^\s*❯\s*\S")  # 选项，或没有编号的末行（Submit、Next）
_ASK_TOP_RULE = re.compile(r"^─{20,}\s*$")
_ASK_BOTTOM_RULE = re.compile(r"^─{20,}(?:\s+\S.*?\s+─)?\s*$")


def question_dialog(text):
    """Claude 的 AskUserQuestion 问卷框（只认底部完整的框；聊天里复制/引用原文不算）。

    结构必须是：顶格横线 + 以 Ask 开头的标签栏 + 题目/带光标的编号选项 + 问卷页脚
    （… · enter to select 或 submit、confirm，或 space to toggle · … · esc to cancel）+ 屏幕最后一条横线；
    顶线和底线都在顶格，且不在代码块/引用/工具输出行里。拿不准返回 False（按原来的确认框处理）。
    """
    lines = (text or "").splitlines()
    last = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip()), None)
    if last is None or last < 4:
        return False
    bottom = last
    if not _ASK_BOTTOM_RULE.match(lines[bottom]):
        return False
    # 页脚和底线之间只能是空行；窄窗口会把页脚折成几行，接回一行再认
    end = next((i for i in range(bottom - 1, max(-1, bottom - 8), -1) if lines[i].strip()), None)
    if end is None:
        return False
    foot = next((i for i in range(end, max(-1, end - 4), -1)
                 if _ASK_QUESTION_FOOT.match(" ".join(l.strip() for l in lines[i:end + 1]))), None)
    if foot is None:
        return False
    top = None
    for i in range(foot - 1, max(-1, foot - 60), -1):
        if _ASK_TOP_RULE.match(lines[i]):
            top = i
            break
    if top is None or top + 1 >= foot:
        return False
    header = next((i for i in range(top + 1, foot) if lines[i].strip()), None)
    if header is None or not _ASK_QUESTION_HEAD.match(lines[header]):
        return False
    if any(lines[k].strip() for k in range(top + 1, header)):
        return False  # 顶线下面紧跟标签栏
    seg = lines[header + 1:foot]
    # 多选题的光标可以停在没有编号的 Submit、Next 上
    first_opt = next((i for i, l in enumerate(seg) if _ASK_OPTION.match(l)), None)
    if first_opt is None or sum(1 for l in seg if _ASK_CURSOR.match(l)) != 1:
        return False
    if not any(l.strip() for l in seg[:first_opt]):
        return False  # 标签栏和选项之间要有题目
    active = {r for r, _ in _active_screen_rows("\n".join(lines))}
    if not ({top, header, foot, bottom} <= active):
        return False  # 代码块/引用/工具输出里照抄的原文不算
    return True


def unread_dialog(text):
    """屏幕底部明写着“回车确认”，却没读出选项：是确认框，只是面板看不懂。"""
    last = [(r, l) for r, l in _active_screen_rows((text or "").rstrip()) if l.strip()][-3:]
    foot = next((r for r, l in last if MENU_FOOT.search(l)), None)
    return (foot is not None and not _composer_below(text, foot) and not has_active_dialog(text)
            and not question_dialog(text))


def running_without_dialog(text):
    """屏幕上没有确认框，而且明摆着在干活：输入框在（真确认框出现时会收起），上面有转圈计时或下面写着可打断。

    确认框按掉以后，命令还在跑，PostToolUse 要等它跑完才来，钩子记的“等确认”会一直不清。
    """
    lines = (text or "").splitlines()
    return bool(composer_span(lines) and has_busy_status(text) and not has_active_dialog(text)
                and not question_dialog(text) and not unread_dialog(text))


def dialog_choice(text):
    """面板该怎么提示：question=问卷（只能按键选）；ok=有只批一次的选项；no_yes=没有；
    unreadable=认不出选项；partial=内容超出屏幕，看不到开头。"""
    if question_dialog(text):
        return "question"
    if not has_active_dialog(text):
        return "unreadable"
    items = menu((text or "").splitlines()[-40:])
    if not items:
        return "unreadable"
    if not any(pure_yes(x["text"]) for x in items):
        return "no_yes"
    return "ok" if dialog_region(text)[2] else "partial"


# 确认框的第一行。claude/ollama 的命令在框里至少缩进一格，只认顶格的横线，命令里写什么都伪造不了；
# “Bash command”这类标题会被命令内容伪造，不能当开头
_BOX_RULE = re.compile(r"^─{20,}")
_BOX_TITLE = re.compile(r"^ ?(?:Trust this folder|Quick safety check|Accessing workspace)\b", re.I)
_BOX_AGY = re.compile(r"^ ?Requesting permission\b", re.I)
_BOX_CODEX = re.compile(r"^ {0,2}Would you like to\b", re.I)
_CODEX_FOOT = re.compile(r"^\s*Press enter to confirm\b", re.I)
_BOX_KNOWN = re.compile(r"^ ?(?:Bash command|Create file|Edit file|Overwrite file|Write file|Read file|Edit notebook"
                        r"|Fetch|Tool use)\b", re.I)
_BOX_MORE = re.compile(r"^\s*[↑⌃]\s*\d+ more lines?\b", re.I)  # claude：框比屏幕高，上面还有
_MORE_N = re.compile(r"^\s*[↑⌃]\s*(\d+)\s+more lines?\b", re.I)
_BOX_ASK = re.compile(r"^\s*(?:Proceed\b|Do you want|Do you trust|Would you like to|Allow\b.*\?)", re.I)


def dialog_region(text):
    """确认框在屏幕上的范围 (首行, 末行后一行, 是否看得到开头)；没有确认框返回 None。

    看不到开头（命令太长，顶部滚出屏幕）时从屏幕第一行算起：宁可多给看，不能悄悄少给。
    """
    lines = (text or "").splitlines()
    items = menu(lines[-40:]) if has_active_dialog(text) else []
    if not items:
        return None
    off = max(0, len(lines) - 40)
    first, end = off + items[0]["i"], off + items[-1]["i"] + 1
    while end < len(lines) and lines[end].strip() and _indent(lines[end]) > 3:
        end += 1  # 最后一项折行的部分
    above = range(first)
    # 顶格横线框里伪造不了，优先用它；codex 的框没有顶线，靠页脚认出来再找标题。
    # 不能反过来先找标题：claude 的聊天和命令里也会有这句英文，会混进旧聊天，或把命令的前几行藏掉
    rule = next((i for i in reversed(above) if _BOX_RULE.match(lines[i])), None)
    codex = [i for i in above if _BOX_CODEX.match(lines[i])]
    start = rule
    if rule is None or any(_CODEX_FOOT.match(l) for l in lines[end:]):
        # codex 的命令和提问缩进一样，命令里可能也有这句话：取分隔线以后最上面的
        start = next((i for i in codex if rule is None or i > rule), rule)
    if start is None:
        trust = any(re.search(r"trust|信任", x["text"], re.I) for x in items)  # 信任框才认信任标题
        start = next((i for i in above if (_BOX_TITLE if trust else _BOX_AGY).match(lines[i])), None)
    if start is None:  # 整个屏幕就是从提问开始的
        top = next((i for i in range(len(lines)) if lines[i].strip()), 0)
        start = top if top < first and _BOX_ASK.match(lines[top]) else None
    if start is None or any(_BOX_MORE.match(l) for l in lines[end:]):
        return 0, end, False
    return start, end, True


# tmux 原样保留这几个字符，屏幕上还是一行，splitlines 却会切成几行：命令里塞一个就能伪造出顶线和标题
_FAKE_BREAKS = {ord(c): " " for c in "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"}


def flat_breaks(text):
    """抓屏出口统一调用：只有真正的换行才算换行。"""
    return (text or "").translate(_FAKE_BREAKS)


def dialog_joined(text):
    """把折行拼回一行，供规则再查一遍：危险词会被拆在两行。返回 (加空格拼, 直接拼, 相邻两行直接拼)。"""
    rows = [re.sub(r"\\$", "", re.sub(r"^[\s│]+", "", l).rstrip(" │")).rstrip() for l in (text or "").splitlines()]
    rows = [r for r in rows if r]
    return re.sub(r"\s+", " ", " ".join(rows)), "".join(rows), "\n".join(a + b for a, b in zip(rows, rows[1:]))


def dialog_top_known(text):
    """确认框的开头是不是核实过的：顶格横线下面紧跟认识的标题，或信任文件夹的框。

    自动代批只在这时才行。codex、agy 的框没有顶线，命令里写一句同样的英文就能冒充开头，一律交给人。
    """
    r = dialog_region(text)
    if not r or not r[2]:
        return False
    lines = text.splitlines()
    if any(_CODEX_FOOT.match(l) for l in lines[r[1]:]):
        return False  # codex 的命令可以顶格，横线和标题都能伪造
    if _BOX_TITLE.match(lines[r[0]]):
        return True
    if not _BOX_RULE.match(lines[r[0]]):
        return False
    title = next((l for l in lines[r[0] + 1:r[1]] if l.strip()), "")
    return bool(_BOX_KNOWN.match(title) or _BOX_TITLE.match(title))


def raw_dialog_start(text, kind):
    """在全部滚动历史里找最早的一行确认框标题；找不到返回 None。

    codex 只认 _BOX_CODEX，agy 认 _BOX_AGY 或信任框标题 _BOX_TITLE。
    特意不先用横线缩小范围：codex 的命令可以顶格写横线来伪造。
    """
    lines = (text or "").splitlines()
    if kind == "codex":
        return next((i for i, l in enumerate(lines) if _BOX_CODEX.match(l)), None)
    if kind == "agy":
        return next((i for i, l in enumerate(lines) if _BOX_AGY.match(l) or _BOX_TITLE.match(l)), None)
    return None


def dialog_history(visible, history):
    """屏幕上看不到开头的确认框，从 tmux 滚动历史里把完整内容抓出来。

    visible 是当前可见屏幕，history 是带滚动历史的抓屏（末尾必须正好是 visible）。
    只有能确认滚动历史里确实有当前这个框的完整开头才返回 (display_text, raw_region)：
    raw_region 含顶线、从框顶到选项末尾（不含“↑ N more lines”等页脚），给核对和按键用；
    display_text 和 dialog_text 同样的显示文本。拿不到 / 对不上返回 ("", "")，不硬拼。
    """
    vlines = (visible or "").splitlines()
    hlines = (history or "").splitlines()
    if not vlines or len(hlines) < len(vlines):
        return "", ""
    if [l.rstrip() for l in hlines[-len(vlines):]] != [l.rstrip() for l in vlines]:
        return "", ""  # 两次抓屏之间屏幕变了，不能混用
    rv = dialog_region(visible)
    if not rv or rv[2]:
        return "", ""  # 可见屏幕已经完整（或根本没有框）
    vitems = menu(vlines[-40:])
    if not vitems:
        return "", ""
    more = None
    for l in vlines[rv[1]:]:
        m = _MORE_N.match(l)
        if m:
            more = int(m.group(1))
            break
    # 在完整抓屏里重新找当前菜单和框顶
    hitems = menu(hlines[-40:]) if has_active_dialog(history) else []
    if not hitems:
        return "", ""
    off = max(0, len(hlines) - 40)
    end = off + hitems[-1]["i"] + 1
    while end < len(hlines) and hlines[end].strip() and _indent(hlines[end]) > 3:
        end += 1
    voff = len(hlines) - len(vlines)
    # claude 自己写着上面还有 N 行：框顶就在可见第一行往上 N 行，那一行必须正好是顶线。
    # 没写行数的（包括 codex、agy）无从核对开头缺没缺，一律不给看全
    start = voff - more if more is not None else -1
    if start < 0 or not _BOX_RULE.match(hlines[start]):
        return "", ""
    if start >= voff or voff >= end:
        return "", ""
    region = hlines[start:end]
    if _BOX_RULE.match(hlines[start]):
        # claude 的顶线框恰好有首尾两条 ╌ 分隔线；多出来说明把旧框一起拼进来了
        if sum(1 for l in region if re.match(r"^\s*╌{10,}", l)) != 2:
            return "", ""
    # 选项文字必须和可见屏幕里读到的一致（光标可能动过不算）
    raw = "\n".join(region)
    fv = menu(raw.splitlines()[-40:]) or []
    if [x["text"] for x in fv] != [x["text"] for x in vitems]:
        return "", ""
    disp = "\n".join(l for l in region if l.strip() and not _BOX_RULE.match(l))
    return disp, raw


_STATUS_BAR = re.compile(r"^\s*(?:⏵⏵|⏸)\s")  # claude 最下面的权限模式那一行


def dialog_text(text):
    """确认框的完整内容，不省略：显示、核对是不是同一个框、规则判断都用它。读不出时只给框那一块（最后一条顶格横线以下）。"""
    lines = (text or "").splitlines()
    r = dialog_region(text)
    if not r:
        if composer_span(lines):
            return ""  # 输入框还在，说明屏幕上没有确认框：输入框和状态栏不能当成框的内容
        rule = next((i for i in range(len(lines) - 1, -1, -1) if _BOX_RULE.match(lines[i])
                     and any(l.strip() for l in lines[i + 1:])), None)
        box = lines[rule + 1:] if rule is not None else lines[-10:]
        return "\n".join(l for l in box if l.strip() and not _STATUS_BAR.match(l)
                         and not BUSY_STATUS.fullmatch(l.strip()))[-600:]
    return "\n".join(l for l in lines[r[0]:r[1]] if l.strip() and not _BOX_RULE.match(l))


def dialog_id(text):
    """同一个确认框的标识：命令和选项都算，光标位置和计时动画不算。"""
    return "\n".join(re.sub(r"\s+", " ", re.sub(r"^\s*(?:❯|›|>)", "", l)).strip()
                     for l in str(text or "").splitlines() if l.strip() and not BUSY_STATUS.fullmatch(l))


_RAW_SPIN = re.compile(r"^(\s*)[•◦⠀-⣿" + _SPINNERS + r"](?=\s)")
_RAW_TIMER = re.compile(r"\((?:\d+h\s*)?(?:\d+m\s*)?\d+s(?=\)|\s*[•·]\s*esc to interrupt)")
_RAW_FOOTER = re.compile(r"\besc\s+(?:to\s+)?(?:cancel|dismiss)\s*$", re.I)


def raw_sig(text):
    """整段原始屏幕的签名：覆盖用户看到的全部内容，不只框里那一段。
    只忽略选项光标的位置、行首转圈符号、括号里的已用秒数，以及确认框页脚下面状态栏里的数字；
    这些行的其它文字照样算（不整行丢掉，免得有命令藏在长得像计时行的行里）。"""
    out = []
    lines = str(text or "").splitlines()
    foot = max((i for i, l in enumerate(lines) if _RAW_FOOTER.search(l)), default=len(lines))
    if any(_NUM_OPT.match(l) or OPT.match(l) for l in lines[foot + 1:]):
        foot = len(lines)  # 后面还有选项：那句不是真页脚，数字一个都不能忽略
    for i, l in enumerate(lines):
        l = _RAW_TIMER.sub("(#", _RAW_SPIN.sub(r"\1*", l))
        if i > foot:
            l = re.sub(r"\d+", "#", l)
        if _NUM_OPT.match(l) or OPT.match(l):
            s = re.sub(r"^\s*(?:❯|›|>)", "", l)  # 光标在不在这项上不算变化
            s = re.sub(r"^\s*", "", s)
        else:
            s = l
        out.append(s.rstrip())
    return hashlib.sha256("\n".join(out).encode("utf-8", "replace")).hexdigest()[:16]


class Msg(hubi18n.Text):
    """给人看的一句话，外加一个不随语言变的代号。程序只看代号判断成败，不看文字。

    拼接、截取以后代号会丢，丢了就当没成功（approved 只认代号）。
    """
    code = ""

    def __new__(cls, text, code=""):
        m = super().__new__(cls, str(text), hubi18n.english(text))
        m.code = code
        return m


def approved(msg):
    """这句话是不是“已经按下允许”。没有代号的一律不算。"""
    return getattr(msg, "code", "") == "approved"


def press_pure_yes(capture, send_key, wait=1.5, seen=None, trust=True):
    """把光标移到只批一次的选项再回车。回车前一定重读屏幕：还是同一个框（命令和选项都没变）、
    光标确实停在那一项才按。seen：用户点按钮时看到的内容，和现在的框对不上也不按。
    返回 ok/unreadable/no_yes/partial/moved。"""
    text = capture()
    choice = dialog_choice(text)
    if choice != "ok":
        return choice
    items = menu(text.splitlines()[-40:])
    texts, same = [x["text"] for x in items], dialog_id(dialog_text(text))
    if seen and dialog_id(seen) != same:
        return "moved"
    if not any(pure_yes(t, trust) for t in texts):
        return "no_yes"
    cur = next(k for k, x in enumerate(items) if x["cur"])
    tgt = next(k for k, t in enumerate(texts) if pure_yes(t, trust))
    for _ in range(abs(tgt - cur)):
        send_key("Down" if tgt > cur else "Up")
        time.sleep(0.15)
    end = time.time() + wait
    while True:
        text = capture()
        now = menu(text.splitlines()[-40:]) if has_active_dialog(text) else []
        if [x["text"] for x in now] == texts and now[tgt]["cur"] and dialog_id(dialog_text(text)) == same:
            break
        if time.time() >= end:
            return "moved"
        time.sleep(0.1)
    send_key("Enter")
    return "ok"


def _active_screen_lines(text, keep_menu=False):
    return (line for _, line in _active_screen_rows(text, keep_menu))


def _active_screen_rows(text, keep_menu=False):
    """Yield (row, line) of prompt/status lines outside Markdown/code/output quoting.

    keep_menu：“> 1. Yes”是 agy 的菜单光标，不当成引用文字丢掉。
    """
    text = blank_composer(text)  # 行号不变
    fenced = None
    output = re.compile(r"^\s*(?:[│┃├└]|⎿|[⏺●])\s?")
    rows = (text or "").splitlines()
    for row, line in list(enumerate(rows))[-40:]:
        s = line.lstrip()
        fence = re.match(r"(```+|~~~+)", s)
        if fence:
            marker = fence.group(1)[:3]
            if fenced is None:
                fenced = marker
            elif marker == fenced:
                fenced = None
            continue
        if keep_menu and not fenced and s.startswith(">") and OPT.match(line):
            yield row, line
            continue
        if fenced or output.match(line) or re.match(r"(?:>|│|⎿|\"|“|‘|')", s):
            continue
        yield row, line


def has_active_prompt_hint(text, pattern=ASK_ACTIVE_HINT):
    """Only standalone CLI prompt/status lines count; quoted transcript prose does not."""
    return any(pattern.search(line) for line in _active_screen_lines(text))


def _composer_below(text, row):
    """菜单下面还有输入框：真确认框出现时 CLI 会收起输入框，所以上面那段只是聊天内容或历史。
    看原始屏幕行：agy 的输入框以 > 开头，过滤引用时会被丢掉。"""
    return any(l.lstrip().startswith(CURSORS) for l in (text or "").splitlines()[row + 1:])


def active_dialog_lines(text, pattern=ASK_ACTIVE_HINT):
    """Return [hint, option-block...] only when a cursor option block is adjacent to its prompt hint.

    Fenced blocks, quoted transcript lines and tool-output lines are skipped first.
    A numbered option block without an immediately adjacent hint (before or after,
    ignoring blank lines) is not an active confirmation dialog.
    """
    rows = list(_active_screen_rows(text, keep_menu=True))
    lines = [l for _, l in rows]
    i = 0
    while i < len(lines):
        if not OPT.match(lines[i]):
            i += 1
            continue
        j = i + 1
        num = _NUM_OPT.match(lines[i])
        col, want = (len(num.group(1)), int(num.group(2)) + 1) if num else (0, 0)
        while j < len(lines):
            nx = _NUM_OPT.match(lines[j]) if num else None
            if nx and int(nx.group(2)) == want and len(nx.group(1)) == col:
                want += 1  # 编号接得上，不管写的是什么都是同一个菜单
            elif not (OPT.match(lines[j]) or not lines[j].strip()
                      or (num and lines[j - 1].strip() and _indent(lines[j]) > col)):  # 折行的选项
                break
            j += 1
        top = i
        if num:  # 前面几项可能认不出含义：顺着编号往上找到第 1 项
            k, need, first = i - 1, int(num.group(2)) - 1, i
            while need >= 1 and k >= 0:
                up = _NUM_OPT.match(lines[k])
                if up and int(up.group(2)) == need and len(up.group(1)) == col:
                    first, need = k, need - 1
                elif lines[k].strip() and _indent(lines[k]) <= col:
                    break
                k -= 1
            top = first if need == 0 else i
        block = [l for l in lines[top:j] if l.strip()]
        # Stop block before blank-separated later options? Keep contiguous non-option
        # lines only if they are options; trim trailing blanks.
        has_cursor = sum(l.lstrip().startswith(CURSORS) for l in block) == 1  # 每行都带 > 的是引用
        before = next((lines[k] for k in range(top - 1, -1, -1) if lines[k].strip()), "")
        after = next((lines[k] for k in range(j, len(lines)) if lines[k].strip()), "")
        hint = before if pattern.search(before) else (after if pattern.search(after) else "")
        if has_cursor and hint and not _composer_below(text, max(r for r, l in rows[top:j] if l.strip())):
            return [hint.strip(), *[l.strip() for l in block]]
        i = max(j, i + 1)
    return []


def has_active_dialog(text, pattern=ASK_ACTIVE_HINT):
    return bool(active_dialog_lines(text, pattern))


def has_busy_status(text):
    """Recognize CLI progress rows, not arbitrary mentions of Esc/Working in output."""
    lines = (text or "").splitlines()[-40:]
    if any(BUSY_STATUS.fullmatch(line) for line in _active_screen_lines(text)):
        return True
    return _bar_says_running(lines)


def _bar_says_running(lines):
    """输入框下面的状态栏写着“esc to interrupt”。手动确认模式的底栏以 ⏸ 开头，其余是 ⏵⏵。"""
    # Claude/Ollama status bars live below the empty prompt and divider. Only
    # accept interrupt text there when the row begins with the distinctive
    # mode/status marker; transcript prose elsewhere remains inert.
    prompt_i = None
    for i in range(len(lines) - 1, -1, -1):
        if SESSION_PROMPT.match(lines[i]) and not LOGIN_MENU_CURSOR.match(lines[i]):
            prompt_i = i
            break
    if prompt_i is None:
        return False
    bottom = lines[prompt_i + 1:][-8:]
    return any(re.match(r"^\s*(?:⏵⏵|⏸)\s+.*\besc to interrupt\b", line, re.I) for line in bottom)


def screen_status(text, kind, quota_fn):
    text = blank_composer(text)
    tail = text.splitlines()[-25:]
    joined = "\n".join(tail)
    if (has_active_dialog("\n".join(text.splitlines()[-40:])) or question_dialog(text)
            or unread_dialog(joined)):
        return "ask"
    if quota_fn and quota_fn(kind, "\n".join(tail[-15:])):
        return "quota"
    if has_busy_status(joined):
        return "busy"
    if EXIT.search(joined):
        return "off"
    return "idle"


STATUS_HINT = re.compile(
    r"\b5h\s*:|\b7d\s*:|\bctx\b|resets|work dir|focus[- ]events|tmux|"
    r"⏵|⏸|shift\+tab|auto mode|plan mode|manual mode|accept edits|bypass permissions|don't ask|/effort|\b\d+%|"
    r"\?\s*for shortcuts|\bctrl\+|^\s*(?:~|/)\S+.*\([^)]*\)\s*$", re.I | re.M)
NOTICE_HINT = re.compile(
    r"^\s*[✔✓]\s*Update installed\b|"
    r"^\s*new task\?\s*/clear to save\b|"
    r"^\s*/btw\b", re.I)


def _after_prompt_ok(line):
    s = (line or "").strip()
    if not s:
        return True
    if re.fullmatch(r"[─━╌╍═\-]{3,}", s):
        return True
    # 产品状态栏/模式提示（字段可缺）：5h/7d/ctx/resets/work dir/focus-events…
    if STATUS_HINT.search(s):
        return True
    # Claude Code can place transient update/task/side-note notices beside its prompt.
    if NOTICE_HINT.search(s):
        return True
    if re.match(r"^(?:Ollama|Claude|Opus|Sonnet|Haiku|Gemini|deepseek|kimi|glm|qwen)\b", s, re.I):
        return True
    return False


OPT_LINE = re.compile(r"^\s*(?:❯|›|>)?\s*\d+\.\s+\S")


def idle_evidence(text):
    """正面空闲证据：空 CLI 输入符后只允许状态行；向上检查最近有效内容。"""
    lines = (text or "").splitlines()[-40:]
    prompt_i = None
    for i in range(len(lines) - 1, -1, -1):
        m = SESSION_PROMPT.match(lines[i])
        if m and not m.group(1).strip():
            prompt_i = i
            break
    if prompt_i is None or not re.fullmatch(r"\s*(?:❯|›|>)\s*", lines[prompt_i].rstrip()):
        return False
    if _bar_says_running(lines):
        return False
    after_lines = lines[prompt_i + 1:]
    after = "\n".join(after_lines)
    if has_active_dialog(after) or question_dialog(after) or has_busy_status(after):
        return False
    if not all(_after_prompt_ok(l) for l in after_lines):
        return False
    effective = []
    for line in reversed(list(_active_screen_lines("\n".join(lines[:prompt_i])))):
        if len(effective) >= 5:
            break
        s = line.strip()
        if not s or re.fullmatch(r"[─━╌╍═\-]{3,}", s):
            continue
        effective.append(line)
    near = "\n".join(effective)
    if has_busy_status(near) or has_active_dialog(near) or question_dialog(near):
        return False
    if any(OPT_LINE.match(l) for l in effective):
        return False
    return True


def just_interrupted(text):
    """输入框上方最后一行内容是 claude 的 “⎿ Interrupted …”：确认框刚被拒绝或打断。"""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    box = next((i for i in range(len(lines) - 1, -1, -1) if SESSION_PROMPT.match(lines[i])), None)
    above = [l for l in lines[:box] if not PROMPT_TOP_RULE.match(l)] if box is not None else []
    return bool(above and re.match(r"^\s*⎿\s+Interrupted\b", above[-1]))


_QUOTA_MOD = None


def _hubquota():
    """按本文件所在目录加载，不靠 sys.path（和 hub、ui.py 加载模块的办法一致）。"""
    global _QUOTA_MOD
    if _QUOTA_MOD is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("hubquota", Path(__file__).resolve().parent / "hubquota.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _QUOTA_MOD = mod
    return _QUOTA_MOD


def _quota_stop_over(name, kind, text, state_dir, since, now):
    """因额度停下（since）的会话现在能不能收消息：屏幕必须是空闲输入框，而且到了该试的时候。"""
    if not idle_evidence(text):
        return False
    hubquota = _hubquota()
    try:
        reset_at = float(hubquota.quota_info(state_dir, name, now).get("reset_at") or 0)
    except (TypeError, ValueError):
        reset_at = 0
    if reset_at > since:  # 早于这次停下的是上一回的记录，不能用
        return now >= reset_at + hubquota.RESUME_GRACE_SEC
    # 不知道何时恢复：报错还是最后一条内容就多等一会，免得把消息送进仍被限额的会话
    return now - since >= (QUOTA_RETRY_BLOCKED if hubquota.blocked_now(kind, text) else QUOTA_RETRY)


def detect(name, kind, alive, running, capture, quota_fn, state_dir, now=None):
    """返回 (state, label, source)。state ∈ busy/idle/ask/quota/off。
    capture(history:int)->屏幕文本；running=窗口里 CLI 是否在跑。"""
    now = now or time.time()
    if not alive:
        return "off", _t("未运行"), "proc"
    if not running:
        return "off", _t("已退出"), "proc"
    data = read_state_file(state_dir, name) if kind in ("claude", "ollama") else None
    if data and data.get("state") in ("busy", "idle"):
        age = now - float(data.get("since") or 0)
        # Fresh hook states avoid an extra login-screen capture. Once the
        # recheck window expires, preserve the established screen recheck for
        # busy/ask (idle still uses the same short freshness window).
        if age <= RECHECK_SECONDS:
            return data["state"], LABELS[data["state"]], "hook"
    login_text = capture(0)
    if needs_login(login_text, kind):
        return "needs_login", LABELS["needs_login"], "screen"
    if kind in ("claude", "ollama"):
        if data and data.get("state"):
            st = data["state"]
            detail = str(data.get("detail") or "")
            low = detail.lower()
            # 只有 turn 因额度/限流失败（StopFailure -> off + error=rate_limit）才算额度用完；
            # quota_auto_resume_fired 是“恢复运行”的 busy 通知，不能误判为额度用完
            age = now - float(data.get("since") or 0)
            if st == "off" and ("rate_limit" in low or "quota" in low):
                # 停下后不会再有 hook 事件；额度恢复了还当“用完”，排队消息就永远送不出去
                if _quota_stop_over(name, kind, login_text, state_dir, now - age, now):
                    return "idle", LABELS["idle"], "hook+screen"
                return "quota", LABELS["quota"], "hook"
            if st == "ask" and running_without_dialog(login_text):
                return "busy", LABELS["busy"], "hook+screen"  # 框已经按掉，命令还在跑
            if st in ("busy", "ask") and age > RECHECK_SECONDS:
                text = login_text
                # A stale ask hook is cleared by an empty prompt unless active
                # confirmation language/menu remains in unquoted screen lines.
                # 点“拒绝”（Esc）后 claude 不触发 hook，但输入框上方会写 Interrupted：
                # 这时聊天里一句 “Would you like …” 不能让它一直停在等确认。
                ask_evidence = (has_active_prompt_hint(text) or question_dialog(text)) and not just_interrupted(text)
                if st == "ask" and not ask_evidence and idle_evidence(text):
                    return "idle", LABELS["idle"], "hook+screen"
                if st == "busy" and idle_evidence(text):
                    return "idle", LABELS["idle"], "hook+screen"
                if quota_fn and quota_fn(kind, "\n".join(blank_composer(text).splitlines()[-15:])):
                    return "quota", LABELS["quota"], "hook+screen"
                return st, LABELS[st], "screen"  # 有疑问保持原状态，宁可不投
            if st == "busy" and age > BUSY_STALE:
                pass  # 过期，屏幕兜底
            elif st in ("busy", "idle", "ask"):
                return st, LABELS[st], "hook"
            # st == "off" 或未知：屏幕兜底（可能已重启/挂掉）
    st = screen_status(login_text, kind, quota_fn)
    return st, LABELS.get(st, st), "screen"
