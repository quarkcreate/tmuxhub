"""会话状态条数据：statusLine JSON + 各厂商余额查询（可注入假接口）。

原则：查不到就返回 available=False + reason + console_url，绝不猜值或显示 0。
key 只在官方域名请求头里出现；自定义 base_url 不发送 key。余额结果缓存 60s。
"""
import hashlib
import json
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse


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
CACHE = {}
AGY_CACHE = {}
AGY_FORCE_AT = {}
_CACHE_LOCK = threading.RLock()
CONSOLE = {
    "deepseek": "https://platform.deepseek.com/usage",
    "kimi": "https://platform.moonshot.cn/console/account",
    "glm": "https://open.bigmodel.cn/usercenter/resourcepack",
    "ollama": "https://ollama.com/settings/keys",
    "qwen": "https://bailian.console.aliyun.com/",
}
OFFICIAL = {
    "deepseek": {"api.deepseek.com"},
    "kimi": {"api.moonshot.cn", "api.moonshot.ai"},
    "glm": {"open.bigmodel.cn", "api.z.ai"},
    "ollama": {"localhost", "127.0.0.1"},
}


def status_usage(state_dir, name):
    """读 statusline 包装落盘的官方 JSON。"""
    p = Path(state_dir) / f"{name}.status.json"
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return {"available": False, "reason": _t("还没有 statusLine 数据（首次回复后才有）")}
    model = d.get("model") or {}
    rl = d.get("rate_limits") or {}
    out = {"available": True, "updated_ts": d.get("_updated_ts"), "model": model.get("display_name") or "",
           "cwd": (d.get("workspace") or {}).get("current_dir") or d.get("cwd") or "",
           "context_used": (d.get("context_window") or {}).get("used_percentage"),
           "cost_usd": (d.get("cost") or {}).get("total_cost_usd")}
    for k in ("five_hour", "seven_day"):
        v = rl.get(k) or {}
        out[k] = {"used": v.get("used_percentage"), "resets_at": v.get("resets_at")}
    return out


def _official(provider, base_url):
    if not base_url:
        return True
    host = (urlparse(base_url).hostname or "").lower()
    return host in OFFICIAL.get(provider, set())


def _get(url, headers, timeout=5):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def parse_glm_limits(limits):
    """GLM Coding Plan 的 limits -> 统一 buckets（剩余百分比 + 窗口 + 重置时间）。

    API 的 percentage 是“已用百分比”，不是剩余；缺 percentage 时只有拿得到
    usage/currentValue/remaining 才换算，否则该项写查不到（None），绝不猜 0。
    """
    buckets = []
    for it in limits or []:
        if not isinstance(it, dict):
            continue
        typ = str(it.get("type") or "")
        if typ and typ != "TOKENS_LIMIT":
            continue
        remaining = None
        pct = it.get("percentage")
        if pct is not None:
            try:
                remaining = max(0.0, min(100.0, 100.0 - float(pct)))
            except (TypeError, ValueError):
                remaining = None
        elif it.get("remaining_percentage") is not None:
            try:
                remaining = max(0.0, min(100.0, float(it["remaining_percentage"])))
            except (TypeError, ValueError):
                remaining = None
        elif it.get("remaining") is not None and it.get("usage"):
            try:
                remaining = max(0.0, min(100.0, float(it["remaining"]) * 100.0 / float(it["usage"])))
            except (TypeError, ValueError, ZeroDivisionError):
                remaining = None
        unit, num = str(it.get("unit")), str(it.get("number"))
        if unit == "3" and num == "5":
            window = _t("5 小时")
        elif unit == "6" and num in ("1", "7"):
            window = _t("7 天")
        else:
            window = str(it.get("name") or typ or _t("额度"))
        buckets.append({"group": "", "window": window, "remaining": remaining,
                        "reset": it.get("nextResetTime") or it.get("reset_time") or it.get("resets_at")})
    if not buckets:
        raise ValueError(_t("没有可识别的 tokens 额度"))
    return buckets


def _key_fp(key):
    """缓存键只放 key 指纹，内存里也不直接拿明文 key 当字典键。"""
    return hashlib.sha256(str(key).encode()).hexdigest()[:16] if key else ""


def clear_balance_cache():
    with _CACHE_LOCK:
        CACHE.clear()


def query_balance(provider, key, base_url=None, http_get=None):
    now = time.time()
    ck = (provider, base_url or "", _key_fp(key))
    with _CACHE_LOCK:
        ent = CACHE.get(ck)
        if ent and now - ent[0] < 60:
            return ent[1]
    get = http_get or _get
    res = {"available": False, "provider": provider}
    try:
        if provider == "ollama":
            base = (base_url or "http://localhost:11434").rstrip("/")
            if not _official("ollama", base):
                raise ValueError(_t("自定义地址，跳过余额查询"))
            bal = get(base + "/api/balance", {})
            inc = bal.get("included") or {}
            remain = inc.get("balance_usd")
            if remain is None:
                raise ValueError(_t("返回里没有余额字段"))
            res.update(available=True, remaining=float(remain), allowance=inc.get("allowance_usd"),
                       currency="USD", resets_at=(inc.get("period") or {}).get("until"),
                       source="ollama /api/balance")
        elif provider == "deepseek":
            if not key:
                raise ValueError(_t("没有配置 key"))
            if not _official("deepseek", base_url):
                raise ValueError(_t("自定义接口地址，不发送密钥查询"))
            d = get("https://api.deepseek.com/user/balance",
                    {"Authorization": "Bearer " + key, "Accept": "application/json"})
            infos = d.get("balance_infos") or []
            if not infos:
                raise ValueError(_t("没有 balance_infos 字段"))
            b = infos[0]
            if not isinstance(b, dict) or b.get("total_balance") is None:
                raise ValueError(_t("没有 total_balance 字段"))
            res.update(available=True, remaining=float(b["total_balance"]),
                       currency=b.get("currency", ""), source="deepseek /user/balance")
        elif provider == "kimi":
            if not key:
                raise ValueError(_t("没有配置 key"))
            host = (base_url or "https://api.moonshot.cn")
            if not _official("kimi", host):
                raise ValueError(_t("自定义接口地址，不发送密钥查询"))
            dom = "https://api.moonshot.ai" if "moonshot.ai" in host else "https://api.moonshot.cn"
            d = get(dom + "/v1/users/me/balance", {"Authorization": "Bearer " + key})
            data = d.get("data") or d
            remain = data.get("available_balance", data.get("balance"))
            if remain is None:
                raise ValueError(_t("没有余额字段"))
            res.update(available=True, remaining=float(remain), currency="CNY",
                       source="kimi /v1/users/me/balance")
        elif provider == "glm":
            if not key:
                raise ValueError(_t("没有配置 key"))
            if not _official("glm", base_url):
                raise ValueError(_t("自定义接口地址，不发送密钥查询"))
            d = get("https://open.bigmodel.cn/api/monitor/usage/quota/limit",
                    {"Authorization": "Bearer " + key})
            data = d.get("data") or d
            limits = data.get("limits") if isinstance(data, dict) else None
            if not limits:
                raise ValueError(_t("返回里没有可识别的额度字段（社区接口会变）"))
            res.update(available=True, buckets=parse_glm_limits(limits), subscription=True,
                       source="glm quota/limit")
        else:
            raise ValueError(_t("该厂商没有查询余额的接口"))
    except Exception as e:  # 失败不猜，给原因和控制台
        res["reason"] = str(e)[:200]
        res["console_url"] = CONSOLE.get(provider, "")
    with _CACHE_LOCK:
        CACHE[ck] = (now, res)
    return res


def parse_agy_usage(payload):
    data = (payload.get("command") or {}).get("data") or payload.get("data") or {}
    groups = data.get("groups") or []
    buckets = []
    for g in groups:
        gname = g.get("name") or g.get("group") or g.get("id") or ""
        for b in g.get("buckets") or []:
            rf = b.get("remaining_fraction")
            try:
                rem = float(rf) * 100 if rf is not None else None
            except (TypeError, ValueError):
                rem = None
            buckets.append({"group": gname, "window": b.get("window") or b.get("name") or "",
                            "remaining": rem, "reset": b.get("reset_time") or b.get("resets_at")})
    if not buckets:
        raise ValueError(_t("没有可识别的额度字段（可能 agy 版本不支持）"))
    return buckets


def agy_cached(cwd=None):
    with _CACHE_LOCK:
        cached = AGY_CACHE.get(("agy", cwd or ""))
    if cached:
        return cached[1]
    return {"available": False, "reason": _t("还没查询（打开页面或点刷新）")}


def agy_usage(run=None, cwd=None, force=False):
    """agy 订阅额度：`agy -p /usage --output-format json`。输出含账号信息，只解析不记录。"""
    now = time.time(); key = ("agy", cwd or "")
    with _CACHE_LOCK:
        if force and now - AGY_FORCE_AT.get(key, 0) < 60:
            cached = AGY_CACHE.get(key)
            return cached[1] if cached else {"available": False, "reason": _t("还没查询（打开页面或点刷新）")}
        ent = AGY_CACHE.get(key)
        if not force and ent and now - ent[0] < 600:
            return ent[1]
        if force:
            AGY_FORCE_AT[key] = now
    runner = run or subprocess.run
    try:
        r = runner(["agy", "-p", "/usage", "--output-format", "json"],
                   capture_output=True, text=True, timeout=20, cwd=cwd)
        if getattr(r, "returncode", 0) != 0:
            raise ValueError(_t("agy 退出码非 0"))
        buckets = parse_agy_usage(json.loads(r.stdout))
        res = {"available": True, "buckets": buckets, "updated_ts": now}
    except Exception as e:
        res = {"available": False, "reason": str(e)[:200]}
    with _CACHE_LOCK:
        previous = AGY_CACHE.get(key)
        if not res["available"] and previous and previous[1].get("available"):
            res = dict(previous[1], stale=True, error=res["reason"])
        AGY_CACHE[key] = (now, res)
    return res


def color_by_remaining(remaining_pct, ok=60, warn=20):
    """剩余比例分档：>ok 绿；warn..ok 黄；<warn 红；None 未知。"""
    if remaining_pct is None:
        return "unknown"
    if remaining_pct > ok:
        return "ok"
    if remaining_pct >= warn:
        return "warn"
    return "danger"
