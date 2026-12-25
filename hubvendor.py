"""厂商额度集中栏只读快照：只从已有 state/缓存数据计算，不发任何网络或 CLI 请求。

入口：
- vendor_state(...) -> "ok" | "warn" | "quota" | "unknown" | "offline"
- vendor_snapshot(state, now=None) -> {vendor: {state, tone, windows, as_of, source, sessions, ...}}
"""
import re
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
VENDOR_NAMES = {
    "claude": "Claude",
    "codex": "Codex / GPT",
    "agy": "agy / Gemini",
    "ollama": "Ollama",
    "deepseek": "DeepSeek",
    "kimi": "Kimi",
    "glm": "GLM",
    "qwen": "Qwen",
}
STATE_TEXT = {"ok": _t("可用"), "warn": _t("快用完"), "quota": _t("已用完"), "unknown": _t("查不到"), "offline": _t("没连上")}
TONE = {"ok": "ok", "warn": "warn", "quota": "danger", "unknown": "unknown", "offline": "unknown"}
STALE_SEC = 600


def _num(v):
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return None if n != n else n


def _window(name, used_pct=None, resets_at=None, family=None, family_label=None):
    out = {"name": str(name or _t("额度")), "used_pct": used_pct, "resets_at": resets_at}
    if family:
        out["family"] = family
        out["family_label"] = family_label or str(family)
    return out


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CODEX_LIMIT = re.compile(
    r"(?i)(?P<name>[A-Za-z0-9][A-Za-z0-9 _-]{0,15}?)\s+limit:\s*(?P<left>\d+(?:\.\d+)?)%\s+left"
    r"(?:\s*[·•|,;\-–]\s*resets\s+at\s+(?P<reset>[^\n]+?))?\s*$")


def parse_codex_footer(text):
    """解析 codex 屏幕底部自带额度行，例如：
    `5h limit: 6% left · resets at 10:30 PM` -> [{name:"5h", used_pct:94, resets_at:"10:30 PM"}]。
    只读文本，不发任何 /usage 或 /status 命令；读不到返回 []。
    """
    out = []
    index = {}
    for raw in _ANSI.sub("", str(text or "")).splitlines():
        m = _CODEX_LIMIT.search(raw)
        if not m:
            continue
        left = _num(m.group("left"))
        if left is None:
            continue
        used = max(0.0, min(100.0, 100.0 - left))
        reset = m.group("reset")
        w = _window(m.group("name").strip(), used, reset.strip() if reset else None)
        name = w["name"]
        if name in index:
            out[index[name]] = w
        else:
            index[name] = len(out)
            out.append(w)
    return out


def _offline_reason(reason):
    r = str(reason or "")
    if not r:
        return False
    if any(x in r for x in (_t("没有配置 key"), _t("没有配置"), _t("缺少"), _t("未登录"), _t("需要登录"), _t("连不上"),
                            _t("自定义地址"), _t("没检测到"), _t("未安装"))):
        return True
    return bool(re.search(r"not logged|no key|unauthor|not installed", r, re.I))


def vendor_state(vendor=None, windows=None, balance=None, quota=False, offline=False):
    """统一四态判定：可用/快用完(已用>80%)/已用完(>=100%或余额<=0)/没连上或查不到。

    80% 本身仍算可用；达到 100% 或剩余=0 算已用完；缺失值保持 None，绝不猜 0。
    """
    if isinstance(vendor, dict):
        windows = vendor.get("windows", windows)
        balance = vendor.get("balance", balance)
        quota = quota or bool(vendor.get("quota")) or vendor.get("st") == "quota"
        offline = offline or bool(vendor.get("offline"))
    elif isinstance(vendor, list):
        windows = vendor
    if offline:
        return "offline"
    if quota:
        return "quota"
    any_value = False
    warn = False
    for w in windows or []:
        if not isinstance(w, dict):
            continue
        u = _num(w.get("used_pct"))
        r = _num(w.get("remaining"))
        if r is not None:
            if r <= 0:
                return "quota"
            any_value = True
        if u is not None:
            any_value = True
            if u >= 100:
                return "quota"
            if u > 80:
                warn = True
        elif r is not None:
            any_value = True
    if warn:
        return "warn"
    if isinstance(balance, dict) and balance.get("available"):
        rem = _num(balance.get("remaining"))
        if rem is not None:
            if rem <= 0:
                return "quota"
            allow = _num(balance.get("allowance"))
            if allow and allow > 0 and (100.0 - rem * 100.0 / allow) > 80:
                return "warn"
            return "ok"
    if any_value:
        return "ok"
    return "unknown"


def _is_running(a):
    if "running" in a:
        return bool(a.get("running"))
    return a.get("st") not in ("off",)


def _ts(v):
    n = _num(v)
    if n is None:
        return 0.0
    return n / 1000.0 if n > 1e11 else n


def _latest(rows, get_obj, get_ts=None):
    """Pick the available object with newest timestamp (ties: later row)."""
    best = None
    best_ts = -1.0
    for a in rows:
        obj = get_obj(a)
        if not isinstance(obj, dict) or not obj.get("available"):
            continue
        ts = _ts((get_ts(a, obj) if get_ts else obj.get("updated_ts")))
        if best is None or ts >= best_ts:
            best, best_ts = (a, obj), ts
    return best


def _balance_view(b):
    if not isinstance(b, dict) or not b.get("available"):
        return None
    return {k: b.get(k) for k in ("remaining", "allowance", "currency", "resets_at", "source") if b.get(k) is not None} | {"available": True}


def _claude_windows(st):
    if not isinstance(st, dict) or not st.get("available"):
        return []
    out = []
    for key, name in (("five_hour", _t("5 小时")), ("seven_day", _t("7 天"))):
        row = st.get(key) or {}
        out.append(_window(name, _num(row.get("used")), row.get("resets_at")))
    return out


def _agy_windows(sub):
    if not isinstance(sub, dict) or not sub.get("available"):
        return []
    out = []
    for b in sub.get("buckets") or []:
        if not isinstance(b, dict):
            continue
        rem = _num(b.get("remaining"))
        used = None if rem is None else max(0.0, min(100.0, 100.0 - rem))
        group = str(b.get("group") or b.get("family") or "").strip()
        gl = group.casefold()
        if "gemini" in gl:
            fam, flab = "gemini", "Gemini"
        elif "claude" in gl:
            fam, flab = "claude", "Claude"
        else:
            fam, flab = (gl or None), (group or None)
        out.append(_window(b.get("window") or group or _t("额度"), used,
                           b.get("reset") or b.get("resets_at"), fam, flab))
    return out


def _glm_windows(bal):
    if not isinstance(bal, dict) or not bal.get("available"):
        return []
    out = []
    for b in bal.get("buckets") or []:
        if not isinstance(b, dict):
            continue
        rem = _num(b.get("remaining"))
        used = None if rem is None else max(0.0, min(100.0, 100.0 - rem))
        out.append(_window(b.get("window") or _t("额度"), used, b.get("reset") or b.get("resets_at")))
    return out


def _provider_of(a):
    return (a.get("provider") or {"claude": "claude", "ollama": "ollama", "agy": "agy", "codex": "codex"}.get(a.get("kind"), "")
            or a.get("kind") or "")


def vendor_snapshot(state, now=None):
    """从 /api/state 形状的数据构造厂商额度快照；纯读，不调用网络/CLI。"""
    now = time.time() if now is None else now
    if isinstance(state, dict):
        rows = state.get("agents")
        if isinstance(rows, dict):
            rows = [dict(v, name=k) for k, v in rows.items()]
        rows = rows or []
    elif isinstance(state, list):
        rows = state
    else:
        rows = []
    grouped = {}
    for a in rows:
        if not isinstance(a, dict):
            continue
        key = _provider_of(a)
        if not key:
            continue
        grouped.setdefault(key, []).append(a)
    out = {}
    for vendor, agents in grouped.items():
        sessions = [str(a.get("name") or "") for a in agents if a.get("name")]
        windows = []
        bal_view = None
        as_of = None
        source = ""
        reason = ""
        quota_flag = any(a.get("st") == "quota" for a in agents)
        resets_at = None
        for a in agents:
            if a.get("st") == "quota" and a.get("quota_reset_at"):
                r = a.get("quota_reset_at")
                if resets_at is None or _ts(r) > _ts(resets_at):
                    resets_at = r
        if vendor == "claude":
            avail = _latest(agents, lambda a: (a.get("usage") or {}).get("status"))
            if avail:
                a, st = avail
                windows = _claude_windows(st)
                as_of = st.get("updated_ts")
                source = _t("状态条")
            else:
                st = next(((a.get("usage") or {}).get("status") for a in agents
                           if isinstance((a.get("usage") or {}).get("status"), dict)), {}) or {}
                reason = st.get("reason") or _t("还没有 statusLine 数据（首次回复后才有）")
                source = _t("状态条")
        elif vendor == "agy":
            avail = _latest(agents, lambda a: (a.get("usage") or {}).get("subscription"))
            if avail:
                a, sub = avail
                windows = _agy_windows(sub)
                as_of = sub.get("updated_ts")
                source = _t("命令输出")
            else:
                sub = next(((a.get("usage") or {}).get("subscription") for a in agents
                            if isinstance((a.get("usage") or {}).get("subscription"), dict)), {}) or {}
                reason = sub.get("reason") or _t("还没查询（打开页面或点刷新）")
                source = _t("命令输出")
        elif vendor == "codex":
            source = _t("撞额度屏幕") if quota_flag else _t("无被动数据源")
            for a in agents:
                u = a.get("usage") or {}
                cand = u.get("codex") or u.get("codex_footer") or u.get("footer") or a.get("screen_tail")
                wins = []
                ts = None
                if isinstance(cand, dict):
                    if isinstance(cand.get("windows"), list):
                        wins = cand["windows"]
                        ts = cand.get("updated_ts")
                    elif cand.get("text"):
                        wins = parse_codex_footer(cand.get("text"))
                        ts = cand.get("updated_ts")
                elif isinstance(cand, list):
                    wins = cand
                elif isinstance(cand, str):
                    wins = parse_codex_footer(cand)
                if wins:
                    windows = wins
                    as_of = ts or a.get("updated_ts")
                    source = _t("底栏")
                    reason = ""
                    break
            if not windows and not quota_flag:
                reason = _t("查不到（撞额度时才知道）")
        elif vendor == "glm":
            avail = _latest(agents, lambda a: (a.get("usage") or {}).get("balance"))
            if avail:
                a, bal = avail
                windows = _glm_windows(bal)
                bal_view = _balance_view(bal)
                as_of = bal.get("updated_ts")
                source = _t("余额接口")
                if not windows and not bal_view:
                    reason = bal.get("reason") or _t("没有可识别的额度数据")
            else:
                bal = next(((a.get("usage") or {}).get("balance") for a in agents
                            if isinstance((a.get("usage") or {}).get("balance"), dict)), {}) or {}
                reason = bal.get("reason") or _t("查不到余额")
                source = _t("余额接口")
        else:
            avail = _latest(agents, lambda a: (a.get("usage") or {}).get("balance"))
            if avail:
                a, bal = avail
                bal_view = _balance_view(bal)
                as_of = bal.get("updated_ts")
                source = _t("余额接口")
                if not bal_view:
                    reason = bal.get("reason") or _t("查不到余额")
            else:
                bal = next(((a.get("usage") or {}).get("balance") for a in agents
                            if isinstance((a.get("usage") or {}).get("balance"), dict)), {}) or {}
                reason = bal.get("reason") or _t("查不到余额")
                source = _t("余额接口")
        offline = bool(not quota_flag and reason and _offline_reason(reason) and not windows and not bal_view)
        st = vendor_state(windows=windows, balance=bal_view, quota=quota_flag, offline=offline)
        if st == "quota" and not resets_at:
            resets_at = next((w.get("resets_at") for w in windows if w.get("resets_at")), None)
        stale = False
        if agents and all(not _is_running(a) for a in agents):
            stale = True
        if as_of and now is not None and _ts(as_of) and now - _ts(as_of) > STALE_SEC:
            stale = True
        item = {"state": st, "tone": TONE.get(st, "unknown"), "state_text": STATE_TEXT.get(st, st),
                "windows": windows, "as_of": as_of, "source": source, "sessions": sessions,
                "name": VENDOR_NAMES.get(vendor, vendor), "stale": stale}
        if bal_view:
            item["balance"] = bal_view
        if reason and st in ("unknown", "offline"):
            item["reason"] = reason
        if resets_at:
            item["resets_at"] = resets_at
        out[vendor] = item
    return out
