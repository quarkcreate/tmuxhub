"""测试辅助：强制临时区隔离 + 受控环境加载 hub 模块。

安全约束：
- 测试临时根：HUB_TEST_BASE 优先；未设时用 /tmp/agenthub-tmp（只给不是 Mac 的机器）。
  规则都在 tmpbase.py。
- TMPDIR 必须指向测试临时根之下，否则直接报错退出；
- AGENTHUB_ROOT / HUB_HOME 默认强制落到该临时区，绝不回落 ~/agenthub；
- 删除目录一律走 safe_rmtree：只能是测试临时根里面的东西，且不能是临时根本身，
  也不能是临时根之外（包括系统临时目录）。
"""
import atexit
import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import tmpbase

IS_DARWIN = sys.platform == "darwin"
os.environ.setdefault("HUB_LANG", "zh")  # 断言写的是中文；英文另有测试

# 每条测试跑完核对：全进程共用的函数、当前目录必须恢复原样，没恢复就算失败；环境变量由这里统一恢复。
# 漏恢复时单独跑看不出来，run_tests.sh 串行跑才会连累后面的测试（v1.1.21 出过一次），所以在这里直接点名。
_SHARED = [(m, n) for m, names in (
    (subprocess, ("run", "Popen", "check_output", "check_call", "call")),
    (time, ("sleep", "time", "monotonic", "strftime", "localtime")),
    (shutil, ("which", "rmtree", "copy2", "copytree", "move")),
    (os, ("replace", "rename", "remove", "unlink", "kill", "system", "execvp", "open", "fsync", "access")),
) for n in names]


def _shared_state():
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = "（目录已被删）"
    return [getattr(m, n) for m, n in _SHARED], dict(os.environ), cwd


def _checked_run(self, result=None):
    funcs, env, cwd = _shared_state()
    out = _plain_run(self, result)
    now_funcs, now_env, now_cwd = _shared_state()
    left = [f"{m.__name__}.{n}" for (m, n), a, b in zip(_SHARED, funcs, now_funcs) if a is not b]
    if now_env != env:
        os.environ.clear()
        os.environ.update(env)
    if now_cwd != cwd:
        left.append("当前目录")
    if left:
        for (m, n), f in zip(_SHARED, funcs):
            setattr(m, n, f)
        if now_cwd != cwd:
            os.chdir(cwd)
        res = result if result is not None else out
        if res is not None:
            err = AssertionError("测试改了全进程共用的东西没恢复：" + "、".join(left))
            res.addFailure(self, (AssertionError, err, None))
    return out


if not getattr(unittest.TestCase.run, "_hub_checked", False):
    _plain_run = unittest.TestCase.run
    _checked_run._hub_checked = True
    unittest.TestCase.run = _checked_run

ROOT = Path(__file__).resolve().parents[1]
SAFE_BASE = tmpbase.choose()
try:
    SAFE_BASE.mkdir(parents=True, exist_ok=True)
except OSError as ex:
    raise SystemExit(f"测试临时根目录建不起来：{SAFE_BASE}（{ex}）")
os.environ["HUB_TEST_BASE"] = str(SAFE_BASE)  # 子进程（包括浏览器测试）用同一个来源
_counter = [0]


def chrome_path():
    """真浏览器测试的 Chrome：CHROME_BIN 优先，其次按系统找默认位置。"""
    env = str(os.environ.get("CHROME_BIN") or "").strip()
    if env:
        return Path(env).expanduser()
    candidates = []
    if IS_DARWIN:
        candidates += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        candidates += ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                       "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"]
    for c in candidates:
        p = Path(c)
        if p.exists():
            return p
    return Path(candidates[0]) if candidates else Path("google-chrome")


def fake_notify(bindir):
    """假的系统通知（Mac 的 osascript、Linux 的 notify-send），都记到 $HUB_NOTIFY_LOG。"""
    body = "for a in \"$@\"; do printf '%s\\n' \"$a\" >> \"$HUB_NOTIFY_LOG\"; done\n"
    for name, head in (("osascript", ""), ("notify-send", "echo 'display notification' >> \"$HUB_NOTIFY_LOG\"\n")):
        exe = Path(bindir) / name
        exe.write_text("#!/bin/sh\n" + head + body)
        exe.chmod(0o755)


def fake_secret_tool(bindir):
    """假的 Linux 密码库命令；用和假 security 一样的 FAKE_* 环境变量记录。"""
    exe = Path(bindir) / "secret-tool"
    exe.write_text("""#!/bin/sh
case "$1" in
  lookup) printf '%s' "${FAKE_KEY:-}"; exit 0;;
  store) printf '%s' "$*" > "${FAKE_SEC_ARGV:-/dev/null}"; cat > "${FAKE_SEC_STDIN:-/dev/null}"; exit 0;;
esac
exit 1
""")
    exe.chmod(0o755)


def _require_tmp():
    t = os.environ.get("TMPDIR") or str(SAFE_BASE)
    try:
        rp = Path(t).resolve()
    except OSError:
        rp = None
    if not rp or not (rp == SAFE_BASE or rp.is_relative_to(SAFE_BASE)):
        raise SystemExit(f"测试 TMPDIR 必须在测试临时根 {SAFE_BASE} 之下（当前 {t}）")
    os.environ["TMPDIR"] = str(rp)  # 未设时也强制落到测试临时根，tempfile.mkdtemp 不会去系统临时目录
    return rp


TMPBASE = _require_tmp()
SESSION = Path(tempfile.mkdtemp(prefix="agenthub-tests-", dir=str(TMPBASE)))
# 强制安全默认值：任何未显式设置的项目/数据目录都落在临时区
os.environ.pop("TMUXHUB_ROOT", None)  # 测试只用一个变量指根目录；两个都设又不一样会被当成冲突
os.environ["AGENTHUB_ROOT"] = str(SESSION / "root")
os.environ["HUB_HOME"] = str(SESSION / "home")
# 真实备份目录绝不参与测试
os.environ["HUB_BACKUP_DIR"] = str(SESSION / "backup")
os.environ["HUB_TMP_DIR"] = str(SESSION / "tmp")


# 测试里漏写 -L 的 tmux 也落到单独目录，碰不到正在用的默认 tmux（路径要短，socket 路径有长度上限）
TMUX_DIR = Path(tempfile.mkdtemp(prefix="tx-", dir=str(SAFE_BASE)))
os.environ["TMUX_TMPDIR"] = str(TMUX_DIR)
os.environ.pop("TMUX", None)
os.environ.pop("XDG_RUNTIME_DIR", None)  # 临时环境文件都落在测试目录里，不写到用户真实的运行时目录


def safe_rmtree(path):
    """只允许删除测试临时根之下的目录；拒绝临时根本身和临时根之外的一切路径。"""
    rp = Path(path).resolve()
    if rp == SAFE_BASE:
        raise RuntimeError(f"拒绝删除安全根目录本身：{rp}")
    if not rp.is_relative_to(SAFE_BASE):
        raise RuntimeError(f"拒绝删除临时区之外的目录：{rp}")
    for _ in range(3):
        if not (rp.exists() or rp.is_symlink()):
            return
        shutil.rmtree(rp, ignore_errors=True)
        time.sleep(0.05)


atexit.register(lambda: safe_rmtree(SESSION))


def _drop_tmux_dir():
    """先关掉这次测试自己起的 tmux，再删目录；只认本目录里的 socket。"""
    for s in TMUX_DIR.glob("tmux-*/*"):
        subprocess.run(["tmux", "-S", str(s), "kill-server"], capture_output=True)
    safe_rmtree(TMUX_DIR)


atexit.register(_drop_tmux_dir)


def load_module(path, env_extra=None):
    """在给定环境变量下加载一个模块；每次用唯一模块名，互不干扰。"""
    _counter[0] += 1
    name = f"_testmod_{_counter[0]}"
    saved = {}
    if env_extra:
        for k, v in env_extra.items():
            saved[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
    try:
        loader = importlib.machinery.SourceFileLoader(name, str(path))
        spec = importlib.util.spec_from_loader(name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod
    finally:
        if env_extra:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def isolated_env(**extra):
    """生成一套隔离环境：临时 HUB_HOME + 独立 tmux socket/session。"""
    tmp = tempfile.mkdtemp(prefix="agenthub-test-")
    _counter[0] += 1  # 每套环境一个 tmux：共用的话，前一个刚关、后一个就启动，会撞上正在退出的服务
    sess = f"t{os.getpid()}-{_counter[0]}"
    env = {"HUB_HOME": tmp, "HUB_PROJECT": "", "HUB_SESSION": sess, "HUB_TMUX_SOCKET": sess,
           "HUB_AGENT": "tester", "HUB_HELPER": "", "AGENTHUB_ROOT": tmp,
           "HUB_WATCHDOG": "0", "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0"}
    env.update(extra)
    return Path(tmp), env


def panel_secret(home):
    """测试里当一回面板：放好假口令。之后 inbox_append(..., extra=FROM_PANEL) 会签名，才算用户本人。"""
    (Path(home) / (".ui" + "_token")).write_text("0" * 32 + "\n")


FROM_PANEL = {"source": "panel", "via": "panel"}


def load_hub(env):
    return load_module(ROOT / "hub", env)


def isolated_root(**extra):
    """多项目模式的隔离环境：临时 ROOT + 独立 tmux socket（绝不落到默认 socket）。"""
    root = Path(tempfile.mkdtemp(prefix="agenthub-root-"))
    _counter[0] += 1
    sock = f"t{os.getpid()}-{_counter[0]}-root"
    env = {"AGENTHUB_ROOT": str(root), "HUB_PROJECT": None, "HUB_HOME": None,
           "HUB_SESSION": None, "HUB_TMUX_SOCKET": sock, "HUB_AGENT": "tester",
           "HUB_DELIVERD_AUTO": "0", "HUB_WATCHDOG": "0", "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0"}
    env.update(extra)
    return root, env
