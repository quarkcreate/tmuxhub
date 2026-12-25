#!/usr/bin/env python3
"""Claude Code statusLine 包装：把官方传入的 JSON 落盘，再调用用户原有 statusline。

状态写到 $HUB_HOME/state/$HUB_AGENT.status.json（原子写）。
用户原有命令从 ~/.claude/settings.json 的 statusLine.command 读取；不会修改用户配置。
任何异常都 exit 0 且尽量不干扰原生状态栏。
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    os.replace(tmp, path)


def user_statusline_command():
    try:
        cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
        cfg = json.loads((cfg_dir / "settings.json").read_text())
        sl = cfg.get("statusLine") or {}
        cmd = sl.get("command") if isinstance(sl, dict) else None
        # 只跳过指向本包装脚本自身的命令；用户自己的 statusline.py 必须照常执行
        if cmd and str(Path(__file__).resolve()) not in cmd:
            return cmd
    except (OSError, ValueError):
        pass
    return None


def _default_root():
    spec = importlib.util.spec_from_file_location("hubroot", Path(__file__).resolve().parent / "hubroot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.default_root()


def main():
    # 防递归：包装脚本调用用户原命令时带上此标记；若用户命令又指回包装脚本，直接退出
    if os.environ.get("AGENTHUB_IN_STATUSLINE") == "1":
        return 0
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    hub_home = Path(os.environ.get("HUB_HOME") or _default_root())
    agent = os.environ.get("HUB_AGENT") or "unknown"
    # 非法 JSON / 非对象：保留上一次有效状态，不覆盖
    if isinstance(data, dict):
        data["_updated_ts"] = time.time()
        try:
            atomic_write(hub_home / "state" / f"{agent}.status.json", data)
        except OSError:
            pass
    cmd = user_statusline_command()
    if cmd:
        try:
            env = dict(os.environ, AGENTHUB_IN_STATUSLINE="1")
            r = subprocess.run(cmd, shell=True, input=raw, capture_output=True, text=True,
                               timeout=5, env=env)
            sys.stdout.write(r.stdout)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
