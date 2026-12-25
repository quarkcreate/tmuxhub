"""模型不可用检测（hub 与 ui.py 共用）。

只看**本次启动标记之后**的输出，避免把 resume 重放的历史里旧报错误判为当前错误。
启动时 launch_shell 会 echo 一行 `[hub] 启动标记 <名字>`；取屏幕里最后一次标记之后的文本。
只认明确的 API 模型错误（400/404 + model/invalid/unknown/not found 等），不匹配裸 400。
"""
import json
import os
import re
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
START_PREFIX = "[hub] 启动标记 "
START_PREFIX_EN = "[hub] start marker "  # 英文界面打印这个；认的时候两种都认，换语言前开的会话也不受影响

MODEL_ERR = re.compile(
    r"API Error:?\s*40[04][^\n]{0,220}(?:model|invalid|unknown|unsupported|not\s*found|does\s*not\s*exist)"
    r"|^(?:Error|error|ERROR)\b[^\n]{0,220}(?:invalid|unknown|unsupported|no such|does not exist)\s+model"
    r"|^(?:invalid|unknown|unsupported)\s+model(?:\s*:\s*\S{1,80})?\s*$"
    r"|^the\s+model\s+does\s+not\s+exist\s*$"
    r"|^model\s+(?:not\s+found|is\s+not\s+supported|does\s+not\s+exist)\s*$",
    re.I | re.M,
)


def start_marker(name):
    return f"{START_PREFIX_EN if hubi18n.out_lang() == 'en' else START_PREFIX}{name}"


def codex_models_cache(path=None):
    """只读 ~/.codex/models_cache.json，返回可选 slug 列表；读不到/无效返回 []。"""
    p = path or os.path.join(os.path.expanduser("~"), ".codex", "models_cache.json")
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    rows = data.get("models") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    out = []
    for m in rows:
        if isinstance(m, str):
            slug = m
        elif isinstance(m, dict):
            if str(m.get("visibility") or "").lower() in ("hide", "hidden"):
                continue
            if m.get("supported_in_api") is False:
                continue
            slug = m.get("slug") or m.get("id")
        else:
            continue
        if not isinstance(slug, str):
            continue
        slug = slug.strip()
        if slug and slug not in out:
            out.append(slug)
    return out


def detect(text, name):
    """返回错误片段（空字符串=未检测到）。只看最后一次启动标记之后。"""
    pos, marker = max(((text or "").rfind(p + name), p + name) for p in (START_PREFIX, START_PREFIX_EN))
    if pos < 0:
        return ""
    tail = text[pos + len(marker):]
    m = MODEL_ERR.search(tail)
    if not m:
        return ""
    start = m.start()
    snippet = tail[start:start + 200].strip().splitlines()[0]
    return snippet[:200]
