"""各 CLI 的“额度用完”报错识别（hub 与 ui.py 共用）。

只认 CLI 自己打印的报错格式，不用泛化的“rate limit / 额度 / quota”等词，
避免把会话正文里讨论额度（比如任务本身就在聊额度）误判成“额度用完”。
"""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta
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
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

# agy（Antigravity / Gemini）额度用完时打印（实测 gem 窗口）：
#   ⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 2h9m8s.
#   Error ID: <uuid>
_AGY = re.compile(r"^\s*(?:(?:⚠|old)\s*)?Individual quota reached\b.*$", re.I | re.M)

# Claude Code 的额度/限流报错（ollama 云端模型走 Anthropic 接口，也是 Claude Code 外壳）。
# 措辞取自 Claude Code 自身用于识别额度错误的格式：
#   usage limit reached | credit balance is too low | requires usage credits
# 以及真实 UI 文案（5-hour/weekly/spend limit）和 API 错误类型（429 / rate_limit_error）。
_CLAUDE = re.compile(
    r"^\s*(?:⎿\s*)?(?:usage limit reached\b"
    r"|5-hour limit reached\b"
    r"|weekly limit reached\b"
    r"|spend limit reached\b"
    r"|credit balance is too low\b"
    r"|credit balance too low\b"
    r"|requires usage credits\b"
    # 真实 UI（2026-12 实测）：⎿  You've hit your weekly limit · resets Dec 17 at 12pm (America/Los_Angeles)
    r"|You(?:'|’)ve hit your [\w -]*limit\b"
    r"|(?:We|You)(?:'|’)ve\s+hit\s+your\s+(?:weekly|5-hour|usage)\s+limit\b"
    r"|API Error:.*(?:rate_limit_error|429|too many requests))",
    re.I | re.M,
)

# Codex CLI 真实报错（2026-12 实测）：
#   ■ You’ve hit your usage limit. Upgrade to Pro … or try again at 3:34 AM.
# 行首可能有 ■/• 等标记，撇号可能是弯引号 ’ 或直引号 '。
_CODEX = re.compile(
    r"^\s*(?:[■•●▪◦⏺▶►·*\-]\s*)?"
    r"(?:You(?:'|’)ve hit (?:your )?(?:usage|weekly|5-hour|rate) limit\b"
    r"|(?:usage|weekly|5-hour|rate) limit(?: reached| exceeded)?\b)",
    re.I | re.M,
)

PATTERNS = {"agy": _AGY, "claude": _CLAUDE, "ollama": _CLAUDE, "codex": _CODEX}

_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
_LOCAL_LOCKS = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


def valid_name(name):
    return isinstance(name, str) and bool(_NAME_RE.fullmatch(name)) and name not in (".", "..")


def _checked_name(name):
    if not valid_name(name):
        raise ValueError(_t("非法会话名: {!r}", name))
    return name


@contextlib.contextmanager
def _state_lock(state_dir):
    """同一 state 目录内串行化读改写（线程 RLock + 进程 flock）。"""
    d = Path(state_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    key = os.path.realpath(str(d))
    with _LOCAL_LOCKS_GUARD:
        tlock = _LOCAL_LOCKS.setdefault(key, threading.RLock())
    with tlock:
        f = None
        try:
            f = open(d / ".quota.lock", "a+")
            fcntl.flock(f, fcntl.LOCK_EX)
            yield
        finally:
            if f is not None:
                try:
                    fcntl.flock(f, fcntl.LOCK_UN)
                finally:
                    f.close()


def _atomic_write(p, d):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def model_family(model, rules=None):
    """Return a configured model family, or other for an unrecognized model."""
    model = str(model or "").casefold()
    for family, prefixes in (rules or {}).items():
        if any(model.startswith(str(p).casefold()) for p in prefixes):
            return family
    return "other" if rules else None


def valid_model_name(model):
    return bool(re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", str(model or "")))


def quota(kind, text):
    """kind=会话类型；text=屏幕尾部文本。命中该类型自己的额度报错格式时返回 True。"""
    rx = PATTERNS.get(kind)
    return bool(rx and text and rx.search(text))


_MENU_OPT = re.compile(r"^\s*(?P<cur>[❯>])?\s*(?P<num>\d+)\.\s*(?P<text>.*\S)\s*$")
_MENU_FOOT = re.compile(r"enter to confirm\s*[·•]\s*esc to cancel", re.I)


def rate_limit_menu(text):
    """识别屏幕最底部仍打开着的 Claude Code /rate-limit-options 菜单。

    只在第 2 项文案确认为 Wait here 时 valid；菜单必须是最底部活动块：
    “enter to confirm · esc to cancel” 在最后几行非空行内，且菜单之后没有空的
    输入提示符行。返回 {valid, cursor, option2, reason}；没有菜单返回 None。
    """
    lines = (text or "").splitlines()[-40:]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None
    # 页脚必须在最底部附近（真实样例后面最多只有分隔线/状态栏两行）
    foot = [i for i, l in enumerate(lines) if _MENU_FOOT.search(l)]
    if not foot:
        return None
    foot_idx = foot[-1]
    after = [l for l in lines[foot_idx + 1:] if l.strip()]
    if len(after) > 2:
        return None
    if any(re.fullmatch(r"\s*[❯>]\s*", l) for l in after):
        return None  # 菜单后面还露出空输入提示符：不是最底部活动块
    # 优先用菜单标题定位；样例文件/历史里可能还有注释提到命令，不能拿注释当菜单头
    headers = [i for i, l in enumerate(lines[:foot_idx + 1])
               if "what do you want to do" in l.lower()]
    if len(headers) > 1:  # 屏幕上有多个菜单块：不唯一，绝不按键
        return {"valid": False, "cursor": None, "option2": "", "reason": "multiple_menu"}
    if headers:
        start = headers[-1]
    else:
        cmds = [i for i, l in enumerate(lines[:foot_idx + 1])
                if "/rate-limit-options" in l.lower()]
        if not cmds:
            return None
        start = cmds[-1]
    block = lines[start:foot_idx + 1]
    opts, dup = {}, False
    for line in block:
        m = _MENU_OPT.match(line)
        if not m:
            continue
        try:
            num = int(m.group("num"))
        except ValueError:
            continue
        if not 1 <= num <= 6:
            continue
        if num in opts:
            dup = True
        opts[num] = {"cursor": bool(m.group("cur")), "text": m.group("text").strip()}
    if not opts:
        return None
    cursors = [n for n, o in opts.items() if o["cursor"]]
    cursor = cursors[0] if len(cursors) == 1 else None
    option2 = opts.get(2, {}).get("text", "")
    valid = (not dup and len(cursors) <= 1 and set(opts) == {1, 2, 3, 4}
             and bool(re.search(r"wait\s+here", option2, re.I))
             and bool(re.search(r"continue\s+automatically", option2, re.I)))
    reason = ""
    if dup:
        reason = "duplicate_option"
    elif set(opts) != {1, 2, 3, 4}:
        reason = "option_set"
    elif len(cursors) > 1:
        reason = "multiple_cursor"
    return {"valid": valid, "cursor": cursor, "option2": option2, "reason": reason}


def latest_error_text(kind, text):
    """屏幕历史里可能留着多次额度报错；从最后一次报错开始取，避免用旧的重置时间。"""
    rx = PATTERNS.get(kind)
    lines = (text or "").splitlines()
    idx = [i for i, line in enumerate(lines) if rx and rx.search(line)]
    return "\n".join(lines[idx[-1]:]) if idx else "\n".join(lines[-15:])


_PROMPT_LINE = re.compile(r"^\s*[❯›>](?:\s|$)")
_MESSAGE_LINE = re.compile(r"^\s*[❯›>•●⏺◦]\s*(?!/)\S")  # 斜杠命令（claude 自己会打 /rate-limit-options）不算新内容


def blocked_now(kind, text):
    """额度报错是不是输入框上方的最后一条内容。

    报错下面又有了新消息或新输出，说明那是旧报错：会话已经在继续，不能再当成额度用完。
    """
    rx = PATTERNS.get(kind)
    lines = (text or "").splitlines()
    errs = [i for i, line in enumerate(lines) if rx and rx.search(line)]
    if not errs:
        return False
    box = next((i for i in range(len(lines) - 1, errs[-1], -1) if _PROMPT_LINE.match(lines[i])), len(lines))
    return not any(_MESSAGE_LINE.match(line) for line in lines[errs[-1] + 1:box])


_RESET = re.compile(r"Resets?\s+in\s+((?:\d+\s*h)?\s*(?:\d+\s*m)?\s*(?:\d+\s*s)?)", re.I)
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_ABS_RESET = re.compile(
    r"resets\s+([A-Za-z]{3})\s+(\d{1,2})\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)"
    r"\s*\(([^)]+)\)", re.I)
# 当天重置时 Claude 不写日期：resets 11pm (Asia/Shanghai)
_DAY_RESET = re.compile(r"resets\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*\(([^)]+)\)", re.I)
_CODEX_RETRY = re.compile(r"try\s+again\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)


def codex_reset(text, now):
    """解析 codex 的 try again at 3:34 AM（按本地时间）。

    只有钟点没有日期：刚过去不久（CLOCK_RESET_GRACE_SEC 内，包含 10 分钟内）按刚到点算，
    不能当成第二天；跨午夜/上下午/真正第二天按最近一次合理时间算。
    """
    m = _CODEX_RETRY.search(text or "")
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = m.group(3).lower()
    if not (1 <= hour <= 12) or minute > 59:
        return None
    hour = hour % 12 + (12 if ampm == "pm" else 0)
    lt = time.localtime(now)
    try:
        dt = datetime(lt.tm_year, lt.tm_mon, lt.tm_mday, hour, minute)
        for days in (-1, 0, 1):
            ts = time.mktime((dt + timedelta(days=days)).timetuple())
            if ts > now - CLOCK_RESET_GRACE_SEC:
                return ts
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _day_reset(text, now):
    """没有日期的重置时间，取最近的下一次；刚过不久（含 10 分钟内）的算已到点，不推到明天。"""
    m = _DAY_RESET.search(text or "")
    if not m or ZoneInfo is None:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if not (1 <= hour <= 12) or minute > 59:
        return None
    try:
        tz = ZoneInfo(m.group(4).strip())
        today = datetime.fromtimestamp(now, tz)
        dt = datetime(today.year, today.month, today.day,
                      hour % 12 + (12 if m.group(3).lower() == "pm" else 0), minute, tzinfo=tz)
        for days in (-1, 0, 1):
            ts = (dt + timedelta(days=days)).timestamp()
            if ts > now - CLOCK_RESET_GRACE_SEC:
                return ts
    except Exception:
        pass
    return None


def absolute_reset(text, now):
    """解析 Claude 的绝对重置时间（含 IANA 时区），返回 unix ts；解析不了返回 None。"""
    m = _ABS_RESET.search(text or "")
    if not m:
        return _day_reset(text, now)
    if ZoneInfo is None:
        return None
    mon = _MONTHS.get(m.group(1).lower())
    if not mon:
        return None
    try:
        tz = ZoneInfo(m.group(6))
    except Exception:
        return None
    hour = int(m.group(3)) % 12 + (12 if m.group(5).lower() == "pm" else 0)
    minute = int(m.group(4) or 0)
    try:
        dt = datetime(int(datetime.fromtimestamp(now, tz).year), mon, int(m.group(2)),
                      hour, minute, tzinfo=tz)
        ts = dt.timestamp()
        if ts < now - 30 * 86400:
            dt = dt.replace(year=dt.year + 1)
            ts = dt.timestamp()
        return ts
    except (ValueError, OverflowError):
        return None


def reset_seconds(text):
    m = _RESET.search(text or "")
    if not m:
        return None
    parts = re.findall(r"(\d+)\s*([hms])", m.group(1), re.I)
    if not parts:
        return None
    total = 0
    for n, unit in parts:
        total += int(n) * {"h": 3600, "m": 60, "s": 1}[unit.lower()]
    return total


def _quota_path(state_dir, name):
    return Path(state_dir) / f"{_checked_name(name)}.quota.json"


def _prefs_path(state_dir, name):
    return Path(state_dir) / f"{_checked_name(name)}.prefs.json"


def _auto_start_path(state_dir, name):
    return Path(state_dir) / ("auto-start-" + _checked_name(name) + ".json")


def _status_path(state_dir, name):
    return Path(state_dir) / f"{_checked_name(name)}.status.json"


def _quota_load(state_dir, name):
    try:
        d = json.loads(_quota_path(state_dir, name).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _prefs_load(state_dir, name):
    try:
        d = json.loads(_prefs_path(state_dir, name).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _quota_save(state_dir, name, d):
    _atomic_write(_quota_path(state_dir, name), d)


def _prefs_save(state_dir, name, d):
    _atomic_write(_prefs_path(state_dir, name), d)


_LOGIN_OR_STARTUP = {
    "agy": re.compile(r"^\s*(?:Antigravity CLI|Sign in with Google|Eligibility token expired|"
                      r"https?://accounts\.google\.com/).*$", re.I | re.M),
    "claude": re.compile(r"^\s*(?:Please run /login|Invalid API key|Select login method)\b.*$", re.I | re.M),
    "ollama": re.compile(r"^\s*(?:Please run /login|Invalid API key|Select login method)\b.*$", re.I | re.M),
    "codex": re.compile(r"^\s*(?:Sign in with ChatGPT|Press Enter to continue(?: / log in)?)\b.*$", re.I | re.M),
}
_STARTUP_ROW = re.compile(r"^\s*(?:Starting|Loading|Initializing|Restarting|Connecting)\b", re.I)
_BUSY_FOOTER = re.compile(r"^\s*(?:⏵⏵|⏸)\s+.*\besc to interrupt\b", re.I)
_PROMPT_RULE = re.compile(r"^\s*[─━╌╍═-]{3,}\s*$")


def _normal_prompt_visible(kind, text):
    """Only trust a sufficiently populated, normal CLI screen when clearing a cycle."""
    lines = (text or "").splitlines()[-60:]
    if sum(bool(line.strip()) for line in lines) < 3:
        return False
    prompt_i = None
    for i in range(len(lines) - 1, -1, -1):
        if re.fullmatch(r"\s*[❯>›]\s*", lines[i].rstrip()):
            prompt_i = i
            break
    if prompt_i is None:
        return False
    before = lines[max(0, prompt_i - 5):prompt_i]
    after = lines[prompt_i + 1:prompt_i + 6]
    framed_prompt = any(_PROMPT_RULE.fullmatch(line) for line in before) and any(
        _PROMPT_RULE.fullmatch(line) for line in after)
    if sum(bool(line.strip()) for line in lines[:prompt_i]) < 2 and not framed_prompt:
        return False
    tail = "\n".join(lines)
    login = _LOGIN_OR_STARTUP.get(str(kind or "").lower())
    if login and login.search(tail):
        return False
    if any(_STARTUP_ROW.match(line) for line in lines):
        return False
    if any(_BUSY_FOOTER.match(line) for line in lines[prompt_i + 1:]):
        return False
    return True


def _above_empty_prompt(text):
    lines = (text or "").splitlines()[-40:]
    prompt = None
    for i in range(len(lines) - 1, -1, -1):
        if re.fullmatch(r"\s*[❯>›]\s*", lines[i].rstrip()):
            prompt = i
            break
    if prompt is None:
        return False
    err = None
    for i, line in enumerate(lines):
        if PATTERNS:
            for rx in PATTERNS.values():
                if rx.search(line):
                    err = i
                    break
        if err is not None:
            break
    return err is not None and err < prompt


RETRY_SEC = 1800  # 试投后报错还在：至少隔 30 分钟再试一次（试投的消息可能丢）
RESUME_GRACE_SEC = 90  # 到点后留 90 秒余量再自动续跑，避免服务端还没真正恢复
RESUME_RETRY_SEC = 300  # 续跑后同一恢复时间还在：隔 5 分钟再试
RESUME_MAX_ATTEMPTS = 3  # 同一额度周期自动续跑最多尝试 3 次（含首次），用完停下并通知用户
CLOCK_RESET_GRACE_SEC = 3600  # 只有钟点没有日期：刚过不久（含 10 分钟内）按刚到点算，不推到下一天
NO_RESET_WAIT = 600  # 报错里没有恢复时间：空闲提示符在报错下方满 10 分钟后试投


def _error_lines(kind, text):
    """只取报错本身的几行（报错/恢复时间/Error ID），不含会变的底栏，用来判断是不是同一条报错。"""
    rx = PATTERNS.get(kind)
    keep = [ln.strip() for ln in (text or "").splitlines()
            if (rx and rx.search(ln)) or _RESET.search(ln) or re.search(r"Error ID", ln)]
    return "\n".join(keep)


_CODEX_LEFT = re.compile(r"(?i)\b5\s*(?:h|hour)\s+limit:\s*(\d+(?:\.\d+)?)%\s+left\b")
_OLLAMA_MONEY = re.compile(r"\$\s*(\d+(?:\.\d+)?)\s*/\s*\$\s*(\d+(?:\.\d+)?)")


def _status_file_data(state_dir, name):
    try:
        d = json.loads(_status_path(state_dir, name).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _status_ts_and_windows(status):
    if not isinstance(status, dict):
        return None, []
    ts = status.get("_updated_ts", status.get("updated_ts"))
    windows = []
    rl = status.get("rate_limits")
    if isinstance(rl, dict):
        for key in ("five_hour", "seven_day"):
            v = rl.get(key)
            if isinstance(v, dict) and v.get("used_percentage") is not None:
                windows.append((key, v.get("used_percentage")))
    else:
        for key in ("five_hour", "seven_day"):
            v = status.get(key)
            if isinstance(v, dict) and v.get("used") is not None:
                windows.append((key, v.get("used")))
    return ts, windows


def _error_line_indices(kind, lines):
    pats = [PATTERNS.get(kind), _CLAUDE, _AGY]
    out = set()
    for i, line in enumerate(lines):
        if _CODEX_LEFT.search(line) or _OLLAMA_MONEY.search(line):
            continue
        if any(rx and rx.search(line) for rx in pats if rx):
            out.add(i)
        elif re.search(r"(?i)(?:usage|rate)\s*limit|quota|额度|too many requests", line):
            out.add(i)
    return sorted(out)


def fresh_quota_recovery(kind, text, d, state_dir, name, family=None, usage=None, status=None):
    """比旧报错更新的“有余量”证据：只清旧额度标记，不用于判定用完。"""
    if not isinstance(d, dict) or d.get("first_seen") is None:
        return None
    try:
        first = float(d.get("first_seen"))
    except (TypeError, ValueError):
        return None
    kind = str(kind or "").lower()
    lines = (text or "").splitlines()
    if kind == "agy":
        u = usage
        if not isinstance(u, dict) or not u.get("available"):
            return None
        try:
            ts = float(u.get("updated_ts"))
        except (TypeError, ValueError):
            return None
        if not ts > first:
            return None
        fam = str(family or "").strip().lower()
        if not fam:
            return None
        for b in u.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            grp = str(b.get("group") or b.get("name") or "").lower()
            if fam not in grp:
                continue
            win = re.sub(r"\s+", "", str(b.get("window") or "")).lower()
            if not (win.startswith("5h") or win.startswith("5小时")):
                continue
            try:
                rem = float(b.get("remaining"))
            except (TypeError, ValueError):
                continue
            if rem > 0:
                return {"source": "/usage", "provider": "agy", "ts": ts, "remaining": rem,
                        "group": str(b.get("group") or ""), "window": str(b.get("window") or "")}
        return None
    if kind == "codex":
        errs = _error_line_indices(kind, lines)
        if not errs:
            return None
        for i, line in enumerate(lines):
            m = _CODEX_LEFT.search(line)
            if not m:
                continue
            try:
                left = float(m.group(1))
            except (TypeError, ValueError):
                continue
            if left > 0 and any(e < i for e in errs):
                return {"source": _t("底栏"), "provider": "codex", "ts": None, "remaining": left}
        return None
    if kind == "claude":
        st = status if status is not None else _status_file_data(state_dir, name)
        ts, wins = _status_ts_and_windows(st)
        if ts is None or not wins:
            return None
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            return None
        if not ts > first:
            return None
        vals = []
        for _, u in wins:
            try:
                vals.append(float(u))
            except (TypeError, ValueError):
                pass
        if vals and all(v < 100 for v in vals):
            return {"source": "statusLine", "provider": "claude", "ts": ts, "used_max": max(vals)}
        return None
    if kind == "ollama":
        errs = _error_line_indices(kind, lines)
        if not errs:
            return None
        ev = []
        for i, line in enumerate(lines):
            m = _OLLAMA_MONEY.search(line)
            if not m:
                continue
            try:
                used, limit = float(m.group(1)), float(m.group(2))
            except (TypeError, ValueError):
                continue
            if limit > 0 and used < limit:
                ev.append((i, used, limit))
        if not ev:
            return None
        st = status if status is not None else _status_file_data(state_dir, name)
        ts = None
        if isinstance(st, dict):
            t = st.get("_updated_ts", st.get("updated_ts"))
            if t is not None:
                try:
                    ts = float(t)
                except (TypeError, ValueError):
                    ts = None
        if ts is None:
            for i, used, limit in ev:
                if any(e < i for e in errs):
                    return {"source": "statusline", "provider": "ollama", "ts": None,
                            "used": used, "limit": limit}
            return None
        if not ts > first:
            return None
        _, used, limit = ev[-1]
        return {"source": "statusline", "provider": "ollama", "ts": ts, "used": used, "limit": limit}
    return None


def quota_status(kind, text, state_dir, name, now=None, family=None, context=None,
                 usage=None, agy_usage=None, status=None):
    """带重置时间/首次见到的额度状态。返回 {quota, recovering, reset_at, first_seen}。

    Resets in 是冻住的旧文字：同一条报错（按报错行判断，底栏变化不算）只在首次见到时计时一次。
    到点先放行一次投递；投递后同一报错仍在，隔 RETRY_SEC 再放行（见 mark_quota_attempt）。
    """
    now = time.time() if now is None else now
    if usage is None:
        usage = agy_usage
    with _state_lock(state_dir):
        if not quota(kind, text):
            # Blank screens, startup/login pages and partial redraws are common
            # during tmux restarts. Retain the cycle until a populated normal
            # session input prompt is visible; migrate any legacy preference first.
            if _normal_prompt_visible(kind, text):
                d = _quota_load(state_dir, name)
                prefs = _prefs_load(state_dir, name)
                if d and "auto_resume" in d and "auto_resume" not in prefs:
                    _prefs_save(state_dir, name, {"auto_resume": bool(d.get("auto_resume"))})
                try:
                    _quota_path(state_dir, name).unlink()
                except OSError:
                    pass
            return {"quota": False, "recovering": False, "reset_at": None, "first_seen": None}
        d = _quota_load(state_dir, name)
        fp = hashlib.sha256(_error_lines(kind, text).encode("utf-8", "replace")).hexdigest()[:16]
        if d.get("fingerprint") == fp and d.get("usage_recovered"):
            return {"quota": False, "recovering": False, "maybe_recovered": True,
                    "usage_recovered": d.get("usage_recovered"), "reset_at": None,
                    "first_seen": d.get("first_seen"), "family": family, "context": context}
        if (d.get("fingerprint") == fp and context and d.get("context_ignored_for") == context):
            return {"quota": False, "recovering": False, "reset_at": None,
                    "first_seen": d.get("first_seen"), "context": context}
        if (d.get("fingerprint") == fp and context and d.get("context")
                and context != d.get("context")):
            if d.get("context_ignored_for") != context:
                d["context_ignored_for"] = context
                _quota_save(state_dir, name, d)
            return {"quota": False, "recovering": False, "reset_at": None,
                    "first_seen": d.get("first_seen"), "context": context}
        if (d.get("fingerprint") == fp and family
                and d.get("family_ignored_for") == family):
            return {"quota": False, "recovering": False, "reset_at": None,
                    "first_seen": d.get("first_seen"), "family": family}
        if (d.get("fingerprint") == fp and family and d.get("family")
                and family != d.get("family")):
            # A quota error belongs to the model family that produced it. Keep the
            # old cycle so switching back remains blocked, but ignore it for this family.
            if d.get("family_ignored_for") != family:
                d["family_ignored_for"] = family
                _quota_save(state_dir, name, d)
            return {"quota": False, "recovering": False, "reset_at": None,
                    "first_seen": d.get("first_seen"), "family": family}
        if d.get("fingerprint") == fp:
            rec = fresh_quota_recovery(kind, text, d, state_dir, name, family=family,
                                       usage=usage, status=status)
            if rec:
                if d.get("usage_recovered") != rec:
                    d["usage_recovered"] = rec
                    _quota_save(state_dir, name, d)
                return {"quota": False, "recovering": False, "maybe_recovered": True,
                        "usage_recovered": rec, "reset_at": None,
                        "first_seen": d.get("first_seen"), "family": family, "context": context}
        if d.get("fingerprint") != fp:
            sec = reset_seconds(text)
            absolute = absolute_reset(text, now)
            if absolute is None and str(kind or "").lower() == "codex":
                absolute = codex_reset(text, now)
            new_reset = absolute if absolute is not None else ((now + sec) if sec else None)
            auto_resume = auto_resume_enabled(state_dir, name)
            try:
                same_cycle = (d.get("reset_at") is not None and new_reset is not None
                              and abs(float(d.get("reset_at")) - float(new_reset)) <= 1.0)
            except (TypeError, ValueError):
                same_cycle = False
            if same_cycle:
                # 同一恢复时间的报错文本变了：保留续跑尝试次数/耗尽状态，不能当成新周期重置计数。
                d["fingerprint"] = fp
                d["reset_at"] = new_reset
                d["auto_resume"] = auto_resume
            else:
                d = {"fingerprint": fp, "first_seen": now, "reset_at": new_reset,
                     "attempted_at": None, "auto_resume": auto_resume, "family": family,
                     "context": context}
            rec = fresh_quota_recovery(kind, text, d, state_dir, name, family=family,
                                       usage=usage, status=status)
            if rec:
                d["usage_recovered"] = rec
                _quota_save(state_dir, name, d)
                return {"quota": False, "recovering": False, "maybe_recovered": True,
                        "usage_recovered": rec, "reset_at": None,
                        "first_seen": d.get("first_seen"), "family": family, "context": context}
            _quota_save(state_dir, name, d)
        reached = _reached(d, text, now)
        out = {"recovering": reached, "reset_at": d.get("reset_at"), "first_seen": d.get("first_seen")}
        changed = False
        if family:
            out["family"] = family
            if d.get("family") != family or "family_ignored_for" in d:
                d["family"] = family
                d.pop("family_ignored_for", None)
                changed = True
        if context:
            out["context"] = context
            if d.get("context") != context or "context_ignored_for" in d:
                d["context"] = context
                d.pop("context_ignored_for", None)
                changed = True
        if changed:
            _quota_save(state_dir, name, d)
        out["quota"] = not reached
        return out


def _reached(d, text, now):
    reset_at = d.get("reset_at")
    attempted = d.get("attempted_at")
    if reset_at and now < float(reset_at):
        return False  # 还没到恢复时间：有旧尝试记录也不能提前放行
    if attempted:
        if now - float(attempted) < RETRY_SEC:
            return False
        return bool(reset_at) or _above_empty_prompt(text)
    if reset_at:
        return now >= float(reset_at)
    return now - float(d.get("first_seen") or now) >= NO_RESET_WAIT and _above_empty_prompt(text)


def mark_quota_attempt(state_dir, name, now=None):
    """投递一次后记下时间：同一旧报错仍在时先重新拦截，隔 RETRY_SEC 再试。"""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if d:
            d["attempted_at"] = time.time() if now is None else now
            _quota_save(state_dir, name, d)


def set_quota_family(state_dir, name, family):
    """Attach a known current model family to a legacy quota cycle."""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d or not family:
            return False
        if not d.get("family"):
            d["family"] = family
            _quota_save(state_dir, name, d)
        return True


def set_quota_context(state_dir, name, context):
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d or not context:
            return False
        if not d.get("context"):
            d["context"] = context
            _quota_save(state_dir, name, d)
        return True


def quota_info(state_dir, name, now=None, family=None, context=None):
    d = _quota_load(state_dir, name)
    if not d:
        return {}
    if family and d.get("family") and family != d.get("family"):
        return {}
    if family and d.get("family_ignored_for") == family:
        return {}
    if context and d.get("context") and context != d.get("context"):
        return {}
    if context and d.get("context_ignored_for") == context:
        return {}
    if d.get("usage_recovered"):
        return {"recovering": False, "reset_at": None, "first_seen": d.get("first_seen"),
                "maybe_recovered": True, "usage_recovered": d.get("usage_recovered"),
                "resumed_at": d.get("resumed_at"),
                "auto_resume": auto_resume_enabled(state_dir, name)}
    now = time.time() if now is None else now
    reset_at = d.get("reset_at")
    recovering = bool(reset_at and now >= float(reset_at) and not d.get("attempted_at"))
    return {"recovering": recovering, "reset_at": reset_at,
            "first_seen": d.get("first_seen"), "resumed_at": d.get("resumed_at"),
            "resume_attempts": int(d.get("resume_attempts") or 0),
            "resume_last_at": d.get("resume_last_at"), "attempted_at": d.get("attempted_at"),
            "resume_exhausted": bool(d.get("resume_exhausted")),
            "resume_exhausted_at": d.get("resume_exhausted_at"),
            "auto_resume": auto_resume_enabled(state_dir, name), "resume_skipped": d.get("resume_skipped"),
            "resume_task_id": d.get("resume_task_id"),
            "resume_task_bound_at": d.get("resume_task_bound_at"),
            "resume_failed": d.get("resume_failed"),
            "menu_choice": d.get("menu_choice"), "menu_warned": d.get("menu_warned"),
            "menu_aborted_at": d.get("menu_aborted_at")}


def auto_resume_enabled(state_dir, name):
    """Read standalone preference, falling back to old quota-record formats."""
    prefs = _prefs_load(state_dir, name)
    if isinstance(prefs.get("auto_resume"), bool):
        return prefs["auto_resume"]
    d = _quota_load(state_dir, name)
    return bool(d.get("auto_resume", True))


def mark_resumed(state_dir, name, now=None):
    """记下这个额度周期已经自动续跑过；新报错（fingerprint 变）会自动清掉。"""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if d:
            d["resumed_at"] = time.time() if now is None else now
            d.pop("resume_failed", None)
            _quota_save(state_dir, name, d)


def mark_resume_sent(state_dir, name, now=None):
    """一次成功的自动续跑投递：同一额度周期累计次数与最后时间。"""
    now = time.time() if now is None else now
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d:
            return 0
        try:
            n = int(d.get("resume_attempts") or 0) + 1
        except (TypeError, ValueError):
            n = 1
        d["resume_attempts"] = n
        d["resume_last_at"] = now
        if not d.get("resumed_at"):
            d["resumed_at"] = now
        d.pop("resume_failed", None)
        _quota_save(state_dir, name, d)
        return n


def mark_resume_exhausted(state_dir, name, now=None):
    """同一恢复时间连续续跑达到上限：标记耗尽（只首次返回 True，供通知去重）。"""
    now = time.time() if now is None else now
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d or d.get("resume_exhausted"):
            return False
        d["resume_exhausted"] = True
        d["resume_exhausted_at"] = now
        _quota_save(state_dir, name, d)
        return True


def mark_resume_failed(state_dir, name, reason, now=None):
    """记录续跑投递失败，不标记 resumed，允许下一轮受控重试。"""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d:
            return False
        prev = d.get("resume_failed") or {}
        try:
            attempts = int(prev.get("attempts") or 0) + 1
        except (TypeError, ValueError):
            attempts = 1
        d["resume_failed"] = {"reason": str(reason or "deliver_failed")[:200],
                              "ts": time.time() if now is None else now,
                              "attempts": attempts}
        _quota_save(state_dir, name, d)
        return True


def set_auto_resume(state_dir, name, enabled):
    enabled = bool(enabled)
    with _state_lock(state_dir):
        prefs = _prefs_load(state_dir, name)
        if prefs.get("auto_resume") is not enabled:
            _prefs_save(state_dir, name, {"auto_resume": enabled})
        d = _quota_load(state_dir, name)
        if d:
            changed = False
            if d.get("auto_resume") is not enabled:
                d["auto_resume"] = enabled  # keep old readers compatible; prefs is authoritative
                changed = True
            if d.pop("resume_skipped", None) is not None:
                changed = True
            if changed:
                _quota_save(state_dir, name, d)
    return True


def mark_resume_skipped(state_dir, name, reason, now=None):
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if d:
            d["resume_skipped"] = {"reason": str(reason), "ts": time.time() if now is None else now}
            _quota_save(state_dir, name, d)


def clear_exited_resume_skip(state_dir, name, now=None):
    """Close an exited-session resume cycle when that session is started again."""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d or (d.get("resume_skipped") or {}).get("reason") != "exited":
            return False
        d.pop("resume_skipped", None)
        d["resumed_at"] = time.time() if now is None else now
        _quota_save(state_dir, name, d)
        return True


def auto_start_last(state_dir, name):
    p = _auto_start_path(state_dir, name)
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def mark_auto_start(state_dir, name, now=None, failed=False):
    with _state_lock(state_dir):
        p = _auto_start_path(state_dir, name)
        d = {"last_attempt": time.time() if now is None else now,
             "failed": bool(failed), "running_seen": False}
        _atomic_write(p, d)


def mark_auto_start_running(state_dir, name, now=None):
    with _state_lock(state_dir):
        d = auto_start_last(state_dir, name)
        if not d or d.get("failed"):
            return False
        if now is not None and abs(float(d.get("last_attempt") or 0) - float(now)) > 0.01:
            return False
        d["running_seen"] = True
        _atomic_write(_auto_start_path(state_dir, name), d)
        return True


def bind_resume_task(state_dir, name, task_id, now=None):
    """Bind a quota cycle to the task that was active when we first saw the quota."""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if not d or d.get("resume_task_bound_at"):
            return False
        d["resume_task_id"] = task_id
        d["resume_task_bound_at"] = time.time() if now is None else now
        _quota_save(state_dir, name, d)
        return True


def mark_menu_choice(state_dir, name, choice, now=None):
    """记下本额度周期的 /rate-limit-options 已处理（选中第2项或手动停用）。"""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if d:
            d["menu_choice"] = str(choice)
            d["menu_ts"] = time.time() if now is None else now
            _quota_save(state_dir, name, d)


def mark_menu_warned(state_dir, name, now=None):
    """菜单文案不符只提醒一次；不按键，周期内不再重复弹通知。"""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if d:
            d["menu_warned"] = time.time() if now is None else now
            _quota_save(state_dir, name, d)


def mark_menu_aborted(state_dir, name, now=None):
    """菜单处理失败/停止：本周期不再按菜单键，但仍可在菜单关掉后走定时兜底。"""
    with _state_lock(state_dir):
        d = _quota_load(state_dir, name)
        if d:
            d["menu_aborted_at"] = time.time() if now is None else now
            _quota_save(state_dir, name, d)
