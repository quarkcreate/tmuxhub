#!/usr/bin/env python3
"""hub 图形界面：本机网页 http://127.0.0.1:8765
只监听本机；所有操作都转给 hub 命令或 tmux，和终端里用的是同一批会话。"""
import fcntl, importlib.util, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, threading, time, unicodedata, urllib.request
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

CODEDIR = Path(__file__).resolve().parent


def _load_module(filename, name):
    # 从脚本所在目录加载，而不是 HUB_HOME（数据目录可能与代码目录分离）
    spec = importlib.util.spec_from_file_location(name, CODEDIR / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hubi18n = sys.modules.get("hubi18n") or _load_module("hubi18n.py", "hubi18n")  # 双语文字：判断只看中文，英文只跟着送到前端
sys.modules["hubi18n"] = hubi18n
_t, _join = hubi18n.t, hubi18n.join
hubquota = _load_module("hubquota.py", "hubquota")  # 各 CLI 的额度报错识别（与 hub 共用同一份）
hubstate = _load_module("hubstate.py", "hubstate")  # 会话状态识别（hooks 优先，屏幕兜底）
projects = _load_module("hubprojects.py", "hubprojects")  # 多项目注册表
hubconfig = _load_module("hubconfig.py", "hubconfig")  # 全局设置
hubmodel = _load_module("hubmodel.py", "hubmodel")  # 模型不可用检测
hubusage = _load_module("hubusage.py", "hubusage")  # 状态条/余额
hubvendor = _load_module("hubvendor.py", "hubvendor")  # 厂商额度集中栏（只读快照）
hubplat = _load_module("hubplat.py", "hubplat")  # 跨平台：密钥库/通知/打开/大小写/系统目录

MULTI = not bool(os.environ.get("HUB_HOME"))  # 设了 HUB_HOME = 旧单项目用法（测试/兼容）
if MULTI:
    _DEFAULT_PROJECT = os.environ.get("HUB_PROJECT") or "hq"
    _DEFAULT_HOME = projects.project_dir(_DEFAULT_PROJECT)
    _DEFAULT_SESSION = projects.project_session(_DEFAULT_PROJECT)
else:
    _DEFAULT_PROJECT = None
    _DEFAULT_HOME = Path(os.environ["HUB_HOME"])
    _DEFAULT_SESSION = os.environ.get("HUB_SESSION", "hub")
_DEFAULTS = {"HOME": _DEFAULT_HOME, "SESSION": _DEFAULT_SESSION, "PROJECT": _DEFAULT_PROJECT}
_CTX = threading.local()


def _ctx_get(name):
    if getattr(_CTX, "active", False):
        try:
            return getattr(_CTX, name)
        except AttributeError:
            pass
    # 兼容测试/旧调用直接设置 ui.HOME/ui.SESSION/ui.PROJECT
    if name in globals():
        return globals()[name]
    return _DEFAULTS[name]


def __getattr__(name):
    if name in _DEFAULTS:
        return _ctx_get(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _home():
    return _ctx_get("HOME")


def _session():
    return _ctx_get("SESSION")


def _project():
    return _ctx_get("PROJECT")


HUB = str(CODEDIR / "hub")  # 代码目录里的 hub（代码目录可能与 HUB_HOME 分离）
TMUX = ["tmux"] + (["-L", os.environ["HUB_TMUX_SOCKET"]] if os.environ.get("HUB_TMUX_SOCKET") else [])
ITERM_APP = (os.environ.get("TMUXHUB_ITERM_APP") or os.environ.get("AGENTHUB_ITERM_APP")) or "/Applications/iTerm.app"
_CLIENTS_CACHE = {"ts": 0.0, "sessions": None}
_CLIENTS_LOCK = threading.Lock()
_CLIENTS_TTL = 3.0
def _ui_port():
    """环境变量 > 安装目录/.ui_port（install 写入）> 8765。"""
    raw = os.environ.get("HUB_UI_PORT")
    if not raw:
        try:
            raw = (projects.ROOT / ".ui_port").read_text().strip()
        except OSError:
            raw = ""
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 8765


PORT = _ui_port()
UI_TIMING = os.environ.get("HUB_UI_TIMING") == "1"
_UI_TLS = threading.local()
_PENDING_LOCK = threading.RLock()
_PENDING_SCAN_LOCK = threading.Lock()
_KEY_CACHE_LOCK = threading.RLock()
_SLASH_LOCK = threading.RLock()
_ATTACH_LOCK = threading.RLock()
_MODELS_LOCK = threading.RLock()
_SESSION_LOCKS = {}
_SESSION_LOCKS_GUARD = threading.Lock()
_PROJECT_ACTION_LOCKS = {}
_PROJECT_ACTION_LOCKS_GUARD = threading.Lock()


def _begin_request_cache():
    """每次 HTTP 请求独立的短缓存：只在本次请求内复用刚抓到的屏幕/进程信息。"""
    _UI_TLS.screens = {}
    _UI_TLS.ps_cmds = {}
    _UI_TLS.pane_pids = {}
    _UI_TLS.pane_pids_all = False
    _UI_TLS.window_meta = {}


def _projects_lock():
    """项目登记表读改写跨进程锁：项目新建/归档原来靠全局 _PLOCK 串行，现在自己拿文件锁。"""
    root = projects.ROOT
    root.mkdir(parents=True, exist_ok=True)
    f = open(root / ".projects.lock", "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


@contextmanager
def _projects_locked():
    f = _projects_lock()
    try:
        yield
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


def _named_lock(table, guard, key):
    with guard:
        lk = table.get(key)
        if lk is None:
            lk = threading.RLock()
            table[key] = lk
        return lk


@contextmanager
def _session_locked(name):
    """同一个项目里同一个会话的允许/拒绝/按键排队，包住读屏幕到按完键。"""
    key = (str(_project() or ""), str(_home()), str(name or ""))
    with _named_lock(_SESSION_LOCKS, _SESSION_LOCKS_GUARD, key):
        yield


@contextmanager
def _project_action_locked(project=None):
    """按项目排队会开窗口/改登记表的动作；不同项目各用一把锁。不给 project 就是当前项目。"""
    key = (project, str(projects.project_dir(project))) if project else (str(_project() or ""), str(_home()))
    with _named_lock(_PROJECT_ACTION_LOCKS, _PROJECT_ACTION_LOCKS_GUARD, key):
        yield


def _timing_log(method, path, started):
    if not UI_TIMING:
        return
    ms = (time.perf_counter() - started) * 1000
    wait = float(getattr(_UI_TLS, "lock_wait", 0.0) or 0.0)
    # 只记接口名/耗时/锁等待，不记 query、路径参数或内容
    sys.stderr.write(f"[ui-timing] {method} {path.split('?', 1)[0]} {ms:.1f}ms lock {wait:.1f}ms\n")
    sys.stderr.flush()


@contextmanager
def use_project(name):
    """请求/线程内切到某个项目：只改本线程上下文，不阻塞其它项目请求。"""
    if not MULTI:
        yield
        return
    if name not in projects.load()["projects"]:
        raise KeyError(_t("没有项目 {}", name))
    saved = (bool(getattr(_CTX, "active", False)), getattr(_CTX, "HOME", None),
             getattr(_CTX, "SESSION", None), getattr(_CTX, "PROJECT", None))
    _CTX.active = True
    _CTX.PROJECT = name
    _CTX.HOME = projects.project_dir(name)
    _CTX.SESSION = projects.project_session(name)
    try:
        yield
    finally:
        if saved[0]:
            _CTX.active = True
            _CTX.HOME, _CTX.SESSION, _CTX.PROJECT = saved[1], saved[2], saved[3]
        else:
            _CTX.active = False
            for attr in ("HOME", "SESSION", "PROJECT"):
                try:
                    delattr(_CTX, attr)
                except AttributeError:
                    pass


def load_token():
    """本地面板 token：多项目放 ROOT/.ui_token，旧模式放 HUB_HOME/.ui_token（600）。"""
    base = projects.ROOT if MULTI else _home()
    base.mkdir(parents=True, exist_ok=True)
    return hubstate.panel_token(base, create=True)


TOKEN = None  # 延迟到真正启动服务时再生成/读取，import 本模块不写任何文件（隔离友好）
_TOKEN_LOCK = threading.Lock()


def token():
    global TOKEN
    if TOKEN is None:
        with _TOKEN_LOCK:
            if TOKEN is None:
                TOKEN = load_token()
    return TOKEN


def token_ok(given):
    return bool(given) and secrets.compare_digest(str(given), token())


NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")


def valid_name(name):
    return bool(NAME_RE.fullmatch(name or "")) and name not in (".", "..")


def hub_env(panel=False):
    e = dict(os.environ)
    # 面板是“人”在操作：清掉从启动环境继承的会话身份，hub 才能判定为人类确认
    e.pop("HUB_AGENT", None)
    e.pop("HUB_SESSION", None)
    e.pop("HUB_HELPER", None)
    e["HUB_HOME"] = str(_home())
    if panel:
        e["HUB_PANEL_ORIGIN"] = "1"  # 用户在面板上发起的；sh 同时把口令从标准输入交给 hub 核对
    if _project():
        e["HUB_PROJECT"] = _project()
    if e.get("HUB_LANG") in ("zh", "en"):
        e["HUB_OUT_LANG"] = e["HUB_LANG"]  # 写给会话的仍按指定的语言
    e["HUB_LANG"] = "both"  # hub 每句话给中英两份
    td = hubconfig.tmp_dir()
    if td:
        e["TMPDIR"] = td
        e["HUB_TMP"] = td
    return e


def sh_rc(*a, inp=None, timeout=30, panel=False):
    """面板起 hub 的唯一入口：输出是双份的，在这里拆开，外面拿到的永远是中文（另带英文）。"""
    if panel:
        inp = token() + "\n"  # 走标准输入，不进命令行参数和环境变量
    r = subprocess.run(a, capture_output=True, text=True, input=inp, timeout=timeout, env=hub_env(panel))
    return r.returncode, hubi18n.unpack(((r.stdout or "") + (r.stderr or "")).strip())


def sh(*a, inp=None, timeout=30, panel=False):
    return sh_rc(*a, inp=inp, timeout=timeout, panel=panel)[1]


if MULTI:
    # 首次启动确保 hq 项目/config 已生成（hub 的 main 会做 ensure_hq）
    try:
        sh(HUB, "status", "--all", "--json", timeout=30)
    except Exception:
        pass


def tmux(*a, inp=None):
    why = hubconfig.foreign_tmux("" if len(TMUX) == 1 else TMUX[-1])
    if why:
        return subprocess.CompletedProcess([*TMUX, *a], 1, "", why)
    return subprocess.run([*TMUX, *a], capture_output=True, text=True, input=inp)


def iterm_installed():
    try:
        return os.path.exists(ITERM_APP)
    except OSError:
        return False


def tmux_attached_sessions(max_age=None, now=None):
    """一次 tmux list-clients 列出所有已接入客户端的 session 名，几秒内复用同一结果。
    命令失败或结果不确定返回 None（调用方据此不显示提示）。"""
    ttl = _CLIENTS_TTL if max_age is None else float(max_age)
    now = time.time() if now is None else now
    with _CLIENTS_LOCK:
        ts = float(_CLIENTS_CACHE.get("ts") or 0)
        if ts and now - ts < ttl:
            cached = _CLIENTS_CACHE.get("sessions")
            return set(cached) if cached is not None else None
    sessions = None
    try:
        r = tmux("list-clients", "-F", "#{client_session}")
        if (r is not None and isinstance(getattr(r, "stdout", None), str)
                and getattr(r, "returncode", 1) == 0):
            sessions = {line.strip() for line in r.stdout.splitlines() if line.strip()}
    except Exception:
        sessions = None
    with _CLIENTS_LOCK:
        _CLIENTS_CACHE["ts"] = now
        _CLIENTS_CACHE["sessions"] = sessions
    return set(sessions) if sessions is not None else None


def _platform_text(mac_text, linux_text):
    """按系统选用给用户看的文字；判断 Mac 统一走 hubplat.is_mac。"""
    return mac_text if hubplat.is_mac() else linux_text


def iterm_hint_info(has_session):
    """项目页顶部提示：装了 iTerm、项目 tmux 会话在、能确定没有客户端接入时才显示；非 Mac 不显示。"""
    info = {"available": hubplat.is_mac() and iterm_installed(), "session": bool(has_session),
            "attached": None, "show": False}
    if not info["available"] or not info["session"]:
        return info
    attached = tmux_attached_sessions()
    if attached is None:
        return info
    sess = _session()
    info["attached"] = sess in attached
    info["show"] = not info["attached"]
    return info


def load(p, d):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return d


LABEL_MAX = 20
_CTRL_CATS = ("Cc", "Cf", "Cs")


def normalize_label(raw):
    """显示名：去首尾空白、≤20 字符、不含控制字符；空串表示清除。"""
    s = ("" if raw is None else str(raw)).strip()
    if len(s) > LABEL_MAX:
        return None, _t("显示名最多 20 个字符")
    if any(unicodedata.category(ch) in _CTRL_CATS for ch in s):
        return None, _t("显示名不能包含控制字符")
    return s, ""


def set_label(name, raw):
    """写 agents.json 的 label 字段（只动这一个项目文件），返回 (HTTP code, dict)。"""
    name = "" if name is None else str(name)
    value, err = normalize_label(raw)
    if err:
        return 400, {"ok": False, "error": err}
    p = _home() / "agents.json"
    _home().mkdir(parents=True, exist_ok=True)
    with open(_home() / ".lock", "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            reg = load(p, {"boss": None, "agents": {}})
            agents = reg.get("agents") or {}
            if name not in agents:
                return 404, {"ok": False, "error": _t("没有这个会话")}
            warn = ""
            if value:
                for on, oa in agents.items():
                    if on == name:
                        continue
                    olab = str((oa or {}).get("label") or "").strip()
                    if value == on or (olab and value == olab):
                        warn = _t("和 {} 重名", olab or on)
                        break
            a = agents[name]
            if value:
                a["label"] = value
            else:
                a.pop("label", None)
            tmp = p.with_suffix(".tmp")
            with open(tmp, "w") as f:
                json.dump(reg, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
            out = {"ok": True, "name": name, "label": value}
            if warn:
                out["warn"] = warn
            return 200, out
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def windows():
    cache = getattr(_UI_TLS, "pane_pids", None)
    if cache is not None:
        if not getattr(_UI_TLS, "pane_pids_all", False):
            pane_pids()
        return set(cache.get(_session(), {}).keys())
    r = tmux("list-windows", "-t", _session(), "-F", "#{window_name}")
    return set(r.stdout.split()) if r.returncode == 0 else set()


# CLI 退出后 launch 会 `exec ${SHELL:-/bin/sh}`：窗口还在，但里面只剩 shell。
# 不能用 `#{pane_current_command}` 判断（CLI 与 zsh -c 包装 shell 同进程组，两种状态都显示 zsh）。
# 可靠判据：包装进程 cmdline 含 -c，或它还有子进程；CLI 退出后它 exec 成交互 shell，两者皆无。


RAW_WINDOW_FMT = "#{window_name} #{window_id} #{window_width} #{pane_width} " + hubstate.RAW_WATCH_COUNT_FMT


def _window_meta_dict(wid, ww, pw, count):
    try:
        ww_i, pw_i = int(ww), int(pw)
        cnt_i = int(count) if count is not None else None
    except (TypeError, ValueError):
        return {"window_id": wid, "window_width": None, "pane_width": None,
                "count": None, "hook_ok": False}
    return {"window_id": wid, "window_width": ww_i, "pane_width": pw_i,
            "count": cnt_i, "hook_ok": cnt_i is not None}


def _parse_batch_window_line(line):
    """解析批量 list-windows 行：pid 会话:窗口 [窗口编号 宽 窗格宽 计数]；兼容旧的只有两项输出。"""
    pid, _, rest = line.strip().partition(" ")
    if not pid.isdigit() or not rest:
        return None
    tokens = rest.split()
    meta = None
    if len(tokens) >= 5:
        try:
            ww_i, pw_i, cnt_i = int(tokens[-3]), int(tokens[-2]), int(tokens[-1])
        except ValueError:
            pass
        else:
            full = " ".join(tokens[:-4])
            wid = tokens[-4]
            meta = _window_meta_dict(wid, ww_i, pw_i, cnt_i)
    elif len(tokens) >= 4 and tokens[-3].startswith("@") and tokens[-2].isdigit() and tokens[-1].isdigit():
        full = " ".join(tokens[:-3])
        meta = _window_meta_dict(tokens[-3], tokens[-2], tokens[-1], None)
    else:
        full = " ".join(tokens)
    return pid, full, meta


def _parse_single_window_lines(stdout, want=None):
    out = {}
    for line in str(stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0]
        if want is not None and name != want:
            continue
        if len(parts) >= 5:
            meta = _window_meta_dict(parts[1], parts[2], parts[3], parts[4])
        elif len(parts) >= 4:
            meta = _window_meta_dict(parts[1], parts[2], parts[3], None)
        else:
            meta = None
        out[name] = meta
    return out


def _raw_window_meta_for(name, fresh=True):
    """读一个窗口的元数据：fresh=True 立即重读（按键前复核用），否则用本次请求的批量读取。"""
    skey = _session()
    if not fresh:
        wm = getattr(_UI_TLS, "window_meta", None)
        if wm is not None and skey in wm:
            return wm[skey].get(name)
        pane_pids()
        wm = getattr(_UI_TLS, "window_meta", None)
        if wm is not None and skey in wm:
            return wm[skey].get(name)
    r = tmux("list-windows", "-t", skey, "-F", RAW_WINDOW_FMT)
    if getattr(r, "returncode", 1) != 0:
        return None
    return _parse_single_window_lines(getattr(r, "stdout", ""), name).get(name)


def pane_pids():
    cache = getattr(_UI_TLS, "pane_pids", None)
    skey = _session()
    if cache is not None:
        if getattr(_UI_TLS, "pane_pids_all", False):
            return dict(cache.get(skey, {}))
        r = tmux("list-windows", "-a", "-F",
                 "#{pane_pid} #{session_name}:#{window_name} #{window_id} #{window_width} #{pane_width} " + hubstate.RAW_WATCH_COUNT_FMT)
        if r.returncode == 0:
            wm = getattr(_UI_TLS, "window_meta", None)
            for line in r.stdout.splitlines():
                # 不用制表符：非 UTF-8 环境下 tmux 会把它换成下划线；会话名里不会有冒号
                parsed = _parse_batch_window_line(line)
                if not parsed:
                    continue
                pid, full, meta = parsed
                sess, colon, win = full.partition(":")
                if colon:
                    cache.setdefault(sess, {})[win] = int(pid)
                    if wm is not None:
                        wm.setdefault(sess, {})[win] = meta
            _UI_TLS.pane_pids_all = True
            return dict(cache.get(skey, {}))
    r = tmux("list-windows", "-t", skey, "-F",
             "#{window_name} #{pane_pid} #{window_id} #{window_width} #{pane_width} " + hubstate.RAW_WATCH_COUNT_FMT)
    out = {}
    meta_map = {}
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                out[parts[0]] = int(parts[1])
                if len(parts) >= 6:
                    meta_map[parts[0]] = _window_meta_dict(parts[2], parts[3], parts[4], parts[5])
                elif len(parts) >= 5:
                    meta_map[parts[0]] = _window_meta_dict(parts[2], parts[3], parts[4], None)
    if cache is not None:
        cache[skey] = dict(out)
        wm = getattr(_UI_TLS, "window_meta", None)
        if wm is not None:
            wm[skey] = meta_map
    else:
        # 没有请求缓存（例如脚本里直接调用）时，把刚读到的元数据留在当前线程供同一次调用查
        wm = getattr(_UI_TLS, "window_meta", None)
        if wm is not None:
            wm[skey] = meta_map
    return out


def _pane_cmdline_raw(pid):
    try:
        return subprocess.run(["ps", "-o", "command=", "-p", str(pid)],
                              capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def _batch_pane_cmdlines(pids):
    """同一请求内一次 ps 列出进程再挑出需要的 pid；失败回退逐个查。
    注意 macOS 的 ps 用逗号传多个 -p 会明显变慢，所以用 -axo 全表过滤。"""
    cache = getattr(_UI_TLS, "ps_cmds", None)
    if cache is None:
        return
    need = sorted({int(v) for v in (pids or {}).values()
                   if isinstance(v, int) and v not in cache})
    if not need:
        return
    r = None
    try:
        r = subprocess.run(["ps", "-ww", "-A", "-o", "pid=,command="], capture_output=True, text=True)
    except OSError:
        pass
    if r is not None and r.returncode == 0:
        want = set(need)
        found = {}
        for line in r.stdout.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) in want:
                found[int(parts[0])] = parts[1].strip()
        for pid in need:
            cache[pid] = found.get(pid, "")
    else:
        for pid in need:
            cache[pid] = _pane_cmdline_raw(pid)


def _pane_cmdline(pid):
    cache = getattr(_UI_TLS, "ps_cmds", None)
    if cache is not None and pid in cache:
        return cache[pid]
    cmd = _pane_cmdline_raw(pid)
    if cache is not None:
        cache[pid] = cmd
    return cmd


CLI_MARKERS = ("claude", "agy", "codex")


def _has_cli_child(pid):
    try:
        r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    except OSError:
        return False
    if r.returncode != 0:
        return False
    for c in r.stdout.split():
        cmd = _pane_cmdline(int(c)).lower()
        toks = [os.path.basename(t) for t in cmd.split()]
        if any(any(m in t for m in CLI_MARKERS) for t in toks):
            return True
    return False


def cli_running(name, pids=None):
    pids = pane_pids() if pids is None else pids
    pid = pids.get(name)
    if pid is None:
        return False
    _batch_pane_cmdlines(pids)
    return " -c " in f" {_pane_cmdline(pid)} " or _has_cli_child(pid)


def agent_exited(name):
    """窗口没了或只剩 shell（命令行工具已退出）。没法判断进程时返回 False。"""
    try:
        pids = pane_pids()
        if name not in pids:
            return True
        return not cli_running(name, pids)
    except Exception:
        return False


def queued_count(name):
    p = _home() / "inbox" / f"{name}.jsonl"
    if not p.exists():
        return 0
    n = 0
    for line in p.read_text().splitlines():
        try:
            if json.loads(line).get("status") in ("queued", "sending"):
                n += 1
        except ValueError:
            pass
    return n


# ---------- 排队消息只读/取消接口（给面板用；只读文件，不做抓屏/启动进程） ----------
def _inbox_read_ui(name):
    p = _home() / "inbox" / f"{name}.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(hubstate.in_box(e, name))
    return out


def _inbox_write_ui(name, entries):
    p = _home() / "inbox" / f"{name}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w") as out:
        for e in entries:
            out.write(json.dumps(e, ensure_ascii=False) + "\n")
        out.flush(); os.fsync(out.fileno())
    os.replace(tmp, p)


def _inbox_lock_ui():
    d = _home() / "inbox"
    d.mkdir(parents=True, exist_ok=True)
    f = open(d / ".lock", "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _plain_queue_reason(e):
    raw = str(e.get("last_error") or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if "占位符" in raw:
        return _t("输入框里有一条粘贴了但没发出的内容，暂时没有重发")
    if "确认框" in raw:
        return _t("屏幕上有一个确认框，暂时没有自动发送")
    if "用户的字" in raw or "输入框里有" in raw:
        return _t("输入框里有你没发完的字，暂时没有自动发送")
    if "不只有本条消息" in raw:
        return _t("输入框里还有别的内容，没敢自动发送")
    if "不是本条消息" in raw:
        return _t("输入框里的内容对不上，没敢自动发送")
    if "补按回车" in raw or "send-keys" in low:
        return _t("自动按回车没成功，稍后会自动再试")
    if "load-buffer" in low or "paste-buffer" in low or "粘贴失败" in raw:
        return _t("自动粘贴没成功，稍后会自动再试")
    s = re.sub(r"hubmsg-[A-Za-z0-9_-]+", "", raw)
    if e.get("id"):
        s = s.replace(str(e.get("id")), "")
    s = re.sub(r"#[0-9a-fA-F]{6,}", "", s)
    s = re.sub(r"(?i)\b(?:load-buffer|paste-buffer|send-keys|tmux|hub)\b", "", s)
    s = re.sub(r"\s+", " ", s).strip(" :：,，;；")
    if not s or re.search(r"(?i)load-buffer|paste-buffer|send-keys|tmux|hubmsg-", s):
        return _t("暂时没发出去，稍后会自动再试")
    return s


def _queue_status(e):
    st = str(e.get("status") or "")
    if st == "sending":
        return "sending", _t("正在发送")
    if st == "queued":
        if e.get("sent_ts"):
            return "sent_pending", _t("已发出，等待送达")
        return "queued", _t("排队中")
    return "", ""


def queued_payload(name):
    items = []
    no = 0
    for e in _inbox_read_ui(name):
        code, label = _queue_status(e)
        if not code:
            continue
        no += 1
        # 已粘贴但回车没按成（确认框等）也要说明原因；正常等确认的不带旧原因
        stuck = code == "sent_pending" and (e.get("input_pending") or e.get("enter_stuck"))
        if stuck:
            label = _t("已放进输入框，还没发出")
        reason = _plain_queue_reason(e) if (code == "queued" or stuck) else ""
        items.append({
            "id": str(e.get("id") or ""),
            "no": no,
            "from": _shown_from(e),
            "ts": str(e.get("ts") or ""),
            "text": str(e.get("text") or ""),
            "status": code,
            "status_label": label,
            "reason": reason,
        })
    return {"project": _project() or "", "name": name, "count": len(items), "items": items}


def inbox_cancel(name, mid):
    """取消一条还在排队的消息；复用 hub inbox 的同一把锁和原子写。"""
    mid = str(mid or "").strip()
    if not valid_name(name) or not known_agent(name):
        return False, _t("没有这个会话")
    if not mid:
        return False, _t("缺少消息编号")
    f = _inbox_lock_ui()
    try:
        es = _inbox_read_ui(name)
        targets = [e for e in es if str(e.get("id") or "") == mid]
        if not targets:
            pref = [e for e in es if str(e.get("id") or "").startswith(mid)]
            if len(pref) == 1:
                targets = pref
            elif len(pref) > 1:
                return False, _t("消息编号不唯一，请用完整编号")
        if not targets:
            return False, _t("没有这条排队消息")
        e = targets[0]
        st = str(e.get("status") or "")
        if st == "sending":
            return False, _t("消息正在发送，取消不了")
        if st == "delivered":
            return False, _t("消息已经送达，取消不了")
        if st == "cancelled":
            return False, _t("这条消息已经取消过了")
        if st == "failed":
            return False, _t("这条消息已经投递失败、不在排队里，取消不了")
        if st != "queued":
            return False, _t("这条消息不在排队里，取消不了")
        if e.get("sent_ts"):
            return False, _t("消息已经发出、正在等对方确认，取消不了")
        e["status"] = "cancelled"
        e["cancelled_ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _inbox_write_ui(name, es)
        return True, _t("已取消这条排队消息")
    finally:
        fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0); return True
    except (OSError, ValueError):
        return False


def _pid_is_deliverd(pid):
    cmd = _pane_cmdline(pid)
    return bool(cmd) and "deliverd" in cmd and HUB in cmd


def deliverd_running():
    if "_deliverd" in windows() and cli_running("_deliverd"):
        return True
    try:
        pid = int((_home() / "state" / "deliverd.pid").read_text().strip())
        if _pid_alive(pid) and _pid_is_deliverd(pid):
            return True
    except (OSError, ValueError):
        pass
    if MULTI:
        try:
            d = json.loads((projects.ROOT / ".deliverd.pid").read_text())
            if (_pid_alive(d.get("pid", 0)) and _pid_is_deliverd(d.get("pid", 0))
                    and d.get("socket", "") == os.environ.get("HUB_TMUX_SOCKET", "")):
                return True
        except (OSError, ValueError):
            pass
    return False


DIM = re.compile(r"\x1b\[(?:2|90|38;5;(?:8|24[0-9]|25[0-3]))m")


def suggestion(name):
    """Claude Code 输入框里灰色显示的“建议回复”。只有当 ❯ 后面全是灰/暗色文字时才算（用户自己敲的字是正常颜色）。"""
    r = tmux("capture-pane", "-p", "-e", "-t", f"{_session()}:{name}")
    lines = r.stdout.splitlines() if r.returncode == 0 else []
    rule = max((i for i, l in enumerate(lines) if "────" in l), default=-1)
    at = max((i for i, l in enumerate(lines[:max(rule, 0)]) if "❯" in l), default=-1)  # 输入框在最后一条横线上方
    if at < 0:
        return ""
    after = lines[at].split("❯", 1)[1]
    m = re.match(r"\s*((?:\x1b\[[0-9;]*m)*)(.*)", after)
    lead, body = m.group(1), m.group(2)
    text = re.sub(r"\x1b\[[0-9;]*m", "", body).strip()
    if not text or not DIM.search(lead + body[:12]):
        return ""
    # 确认框里的“❯ 1. Yes”序号也是灰色的，不是建议回复；填进输入框会让用户的回车变成发消息
    if re.match(r"\d+\.\s", text) or any(re.search(r"esc to cancel", l, re.I) for l in lines[-8:]):
        return ""
    return _join_wrapped(text, lead + body, lines[at + 1:rule], lines[rule].count("─"))


def _join_wrapped(text, first, rest, width):
    """窗口窄时灰字会折行，要接成整句：只取第一行的话，用户点头的就是半句。后面有不是灰的字就整条不要。
    tmux 一行没占满时每行重写颜色，占满时颜色延续到下一行，变回普通字一定带重置码，所以 dim 要跨行记着。"""
    dim, last = True, text
    for n, line in enumerate([first, *rest]):
        got = ""
        for part in re.split(r"(\x1b\[[0-9;]*m)", line):
            if part.startswith("\x1b"):
                dim = bool(DIM.fullmatch(part))
            elif n and part.strip():
                if not dim:
                    return ""
                got += part
        got = got.strip()
        if got:  # 英文在空格处折行，补回空格；中文直接接上
            # 一行放不下的长路径是硬断开的，不补：交界处连着的英文段比一行长，而且上一行是满的。拿不准就补，
            # 多个空格比把两个词粘成一个好
            word = re.search(r"[!-~]*$", text).group() + re.match(r"[!-~]*", got).group()
            used = 2 + sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in last)
            hard = len(word) > width - 4 and used >= width - 4
            text += (" " if text[-1] < "\u2e80" and got[0] < "\u2e80" and not hard else "") + got
            last = got
    return text


def screen(name, history=3000, fresh=False):
    cache = getattr(_UI_TLS, "screens", None)
    key = (_project(), name, history)
    if not fresh and cache is not None and key in cache:
        return cache[key]
    r = tmux("capture-pane", "-p", "-J", "-t", f"{_session()}:{name}", "-S", f"-{history}")
    text = hubstate.flat_breaks(r.stdout).rstrip() if r.returncode == 0 else ""
    if cache is not None:
        cache[key] = text
    return text


# ---------- 状态识别（看屏幕最后几行） ----------
OPT, options = hubstate.OPT, hubstate.options


def _screen_tail(text, lines=40):
    """从一次抓到的历史屏幕里取可见尾部（状态/登录/确认框最多看末尾 40 行）。"""
    return "\n".join((text or "").splitlines()[-lines:])


def status(name, alive, running=True, kind=None, family=None, context=None, usage=None, capture=None):
    # 优先 hooks 写的 state 文件，过期/非 Claude 会话回退屏幕正则（与 hub 共用 hubstate）
    st, label, _ = hubstate.detect(name, kind, alive, running,
                                   capture or (lambda h: screen(name, h)),
                                   lambda k, text: hubquota.quota_status(k, text, _home() / "state", name,
                                                                        family=family, context=context,
                                                                        usage=usage)["quota"],
                                   _home() / "state")
    return st, label


def quota_context_for_agent(a, prov, prov_id):
    pid = prov.get("id") or prov_id or a.get("provider") or a.get("kind") or ""
    return f"{pid}:{a.get('model') or ''}" if prov.get("quota_by_model") else str(pid)


# ---------- 模型列表（缓存 10 分钟） ----------
_models = {"t": 0, "v": {}}


def ollama_base():
    """ollama 地址以 providers.json 的 base_url 为准（默认 localhost:11434）。"""
    try:
        provs = json.loads((CODEDIR / "providers.json").read_text())
        b = (provs.get("ollama") or {}).get("base_url")
        if b:
            return b.rstrip("/")
    except (OSError, ValueError):
        pass
    return "http://localhost:11434"


def models():
    with _MODELS_LOCK:
        if time.time() - _models["t"] < 600 and _models["v"]:
            return _models["v"]
        try:
            claude_raw = (json.loads((CODEDIR / "providers.json").read_text()).get("claude") or {}).get("models") or []
        except Exception:
            claude_raw = []
        claude_ids = [(m.get("id") if isinstance(m, dict) else m) for m in claude_raw]
        v = {"claude": [x for x in claude_ids if x] or ["opus", "sonnet", "haiku"], "codex": [], "agy": [], "ollama": []}
        try:
            preset = list((json.loads((CODEDIR / "providers.json").read_text()).get("codex") or {}).get("models") or [])
        except Exception:
            preset = []
        v["codex"] = hubmodel.codex_models_cache() or preset
        try:
            out = sh("agy", "models", timeout=20)
            v["agy"] = [l.split("\t")[0] for l in out.splitlines() if "\t" in l]
        except Exception:
            pass
        try:
            with urllib.request.urlopen(ollama_base() + "/api/tags", timeout=3) as r:
                v["ollama"] += [m["name"] for m in json.load(r)["models"]]
        except Exception:
            pass
        try:
            with urllib.request.urlopen("https://ollama.com/api/tags", timeout=8) as r:
                for m in json.load(r)["models"]:
                    n = m["name"]
                    v["ollama"].append(n + "-cloud" if ":" in n else n + ":cloud")
        except Exception:
            pass
        _models.update(t=time.time(), v=v)
        return v


AGY_MODELS_TTL = 24 * 60 * 60


def parse_agy_models(output):
    """agy prints model id and display name separated by a tab; ignore progress lines."""
    rows, seen = [], set()
    for line in (output or "").splitlines():
        cols = line.strip().split("\t", 1)
        if len(cols) != 2:
            continue
        model_id, label = (x.strip() for x in cols)
        if not model_id or not label or model_id.casefold() in ("fetching", "loading"):
            continue
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", model_id) or model_id in seen:
            continue
        seen.add(model_id)
        rows.append({"id": model_id, "name": label})
    return rows


def _agy_models_output():
    r = subprocess.run(["agy", "models"], capture_output=True, text=True, timeout=20, env=hub_env())
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout or f"agy models exited {r.returncode}").strip()[:200])
    return r.stdout


def agy_models(force=False, now=None):
    """Load agy choices only on demand and retain the last successful list for 24h."""
    now = time.time() if now is None else now
    path = _home() / "state" / "agy-models.json"
    try:
        cached = json.loads(path.read_text())
        if (not force and isinstance(cached, dict) and isinstance(cached.get("models"), list)
                and now - float(cached.get("updated_ts") or 0) < AGY_MODELS_TTL):
            return {"ok": True, "models": cached["models"], "updated_ts": cached["updated_ts"], "cached": True}
    except (OSError, ValueError, TypeError):
        cached = {}
    try:
        rows = parse_agy_models(_agy_models_output())
    except Exception as e:
        rows = []
        error = str(e)[:200]
    else:
        error = ""
    if rows:
        data = {"models": rows, "updated_ts": now}
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix=".agy-models-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False))
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, path)
        finally:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass
        return {"ok": True, **data, "cached": False}
    if isinstance(cached, dict) and cached.get("models"):
        return {"ok": False, "models": cached["models"], "updated_ts": cached.get("updated_ts"),
                "cached": True, "stale": True, "error": error or _t("agy 没有返回模型")}
    return {"ok": False, "models": [], "updated_ts": None, "cached": False,
            "error": error or _t("agy 没有返回模型，可手动输入模型名")}


# ---------- 新手向导辅助 ----------
def _version(cmd):
    path = shutil.which(cmd)
    if not path:
        return {"found": False, "path": None, "version": ""}
    attempts = [[path, "-V"], [path, "--version"]] if (cmd == "tmux" and not hubplat.is_mac()) else [[path, "--version"]]
    ver = ""
    for args in attempts:
        try:
            p = subprocess.run(args, capture_output=True, text=True, timeout=5)
        except Exception:
            continue
        out = str(getattr(p, "stdout", "") or "").strip()
        if not out:
            continue
        line = out.splitlines()[0]
        if cmd == "tmux" and not re.search(r"\d+\.\d+", line):
            continue
        ver = line
        break
    return {"found": True, "path": path, "version": ver[:80]}


def _parse_version(text):
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def _linux_pkg_install(pkg):
    if shutil.which("dnf") and not shutil.which("apt-get") and not shutil.which("apt"):
        return f"sudo dnf install -y {pkg}"
    return f"sudo apt-get install -y {pkg}"


def check_env():
    mac = hubplat.is_mac()
    if mac:
        # Mac 保持原样：不判版本、不增加字段
        items = []
        for cid, name, cmd, install in [
            ("tmux", "tmux", "tmux", "brew install tmux"),
            ("claude", "Claude Code", "claude", "curl -fsSL https://claude.ai/install.sh | bash"),
            ("python3", "Python 3", "python3", "brew install python3"),
            ("git", "git", "git", "xcode-select --install"),
        ]:
            info = _version(cmd)
            info.update(id=cid, name=name, install=install, optional=(cid == "git"))
            items.append(info)
        iterm = os.path.exists("/Applications/iTerm.app")
        items.append({"id": "iterm", "name": _t("iTerm2（可选）"), "found": iterm,
                      "path": "/Applications/iTerm.app" if iterm else None, "version": "",
                      "install": "brew install --cask iterm2", "optional": True})
        return {"ok": all(i["found"] for i in items if not i["optional"]), "items": items}
    installs = {
        "tmux": _linux_pkg_install("tmux"),
        "claude": "curl -fsSL https://claude.ai/install.sh | bash",
        "python3": _linux_pkg_install("python3"),
        "git": _linux_pkg_install("git"),
    }
    mins = {"python3": ((3, 10), "3.10"), "tmux": ((3, 0), "3.0")}
    items = []
    for cid, name, cmd in [
        ("tmux", "tmux", "tmux"),
        ("claude", "Claude Code", "claude"),
        ("python3", "Python 3", "python3"),
        ("git", "git", "git"),
    ]:
        info = _version(cmd)
        info.update(id=cid, name=name, install=installs[cid], optional=(cid == "git"))
        if cid in mins:
            minimum, minimum_text = mins[cid]
            parsed = _parse_version(info.get("version", ""))
            info["min_version"] = minimum_text
            info["version_ok"] = parsed is None or parsed >= minimum
            info["too_old"] = parsed is not None and parsed < minimum
        else:
            info["version_ok"] = True
            info["too_old"] = False
        items.append(info)
    items.append({"id": "iterm", "name": _t("iTerm2（可选）"), "found": False,
                  "path": None, "version": "",
                  "install": _t("Linux 不支持 iTerm2，可直接用 tmux attach"), "optional": True,
                  "version_ok": True, "too_old": False})
    ok = all(i["found"] and i.get("version_ok", True)
             for i in items if not i["optional"])
    return {"ok": ok, "items": items}


def load_teams():
    try:
        return json.loads((CODEDIR / "templates" / "teams.json").read_text())
    except (OSError, ValueError):
        return []


def _agent_cwd(name):
    reg = load(_home() / "agents.json", {"agents": {}})
    a = reg["agents"].get(name) if name else None
    return Path(os.path.expanduser((a or {}).get("cwd") or "~")).resolve()


SYSTEM_DIRS = hubplat.system_dirs()
SENSITIVE_DIRS = {".ssh", ".gnupg", ".aws", ".kube"}
SENSITIVE_NAMES = {"credentials", "credentials.json", ".credentials.json", ".env", ".ui_token",
                   "id_rsa", "id_ed25519", "id_dsa", "token", "tokens", "key_request.json", "key_result.json"}


def _ci_path(p):
    return hubplat.ci_path(p)


def _same_ci(a, b):
    return hubplat.same_ci(a, b)


def _under_ci(p, base):
    return hubplat.under_ci(p, base)


def _in_system_dirs(p):
    return hubplat.in_system_dirs(p)


def _safe_cwd(p):
    try:
        p = Path(p).resolve()
    except OSError:
        return None
    if not p.is_dir() or _in_system_dirs(p):
        return None
    return p


def _resolve_link(path, name):
    """会话里点到的路径 → (绝对路径, 解析软链后的真实路径, 出错文字)。"""
    if not isinstance(path, str) or not path.strip():
        return None, None, _t("缺少路径")
    if "\0" in path or len(path) > 4096:
        return None, None, _t("路径无效")
    reg = load(_home() / "agents.json", {"agents": {}})
    a = reg["agents"].get(name or "")
    if not a:
        return None, None, _t("没有会话 {}", name)
    cwd = str(a.get("cwd") or "")
    if not cwd:
        return None, None, _t("这个会话没有登记工作目录，无法解析相对路径")
    p = Path(os.path.expanduser(path))
    if not p.is_absolute():
        p = Path(os.path.expanduser(cwd)) / p
    try:
        rp = p.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return p, None, _t("文件不存在或已移动")
    return p, rp, ""


def _path_allowed(rp):
    """显示和打开共用：只允许家目录/Volumes 下非敏感位置。"""
    check = rp if rp.is_dir() else rp.parent
    return not (_sensitive(rp) or _safe_cwd(check) is None
                or not (_under_ci(check, Path.home()) or _under_ci(check, Path("/Volumes")))
                or _under_ci(rp, _home() / "state")
                or (MULTI and _under_ci(rp, projects.ROOT / "state")))


def reveal_path(path, name):
    """在访达中显示一个已存在路径；只允许家目录/Volumes 下非敏感位置。"""
    _, rp, err = _resolve_link(path, name)
    if err:
        return err
    if not _path_allowed(rp):
        return _platform_text(_t("这个路径不允许在访达中显示"), _t("这个路径不允许在文件管理器中显示"))
    if not hubplat.reveal_path(rp):
        return _platform_text(_t("打开访达失败"), _t("打开文件管理器失败"))
    return _platform_text(_t("已在访达显示"), _t("已在文件管理器显示"))


# 能从面板“打开”的只有这些扩展名（名单之外一律不行）。不放：svg 和网页（能带脚本）、旧版和带宏的 Office、代码。
OPEN_EXTS = frozenset("""
pdf png jpg jpeg gif webp bmp tif tiff heic heif
mp3 m4a wav aac flac aif aiff ogg opus mp4 m4v mov avi mkv webm
txt md markdown csv tsv json log
docx xlsx pptx pages numbers
""".split())
_IWORK_EXTS = (".pages", ".numbers")  # Mac 上可能是一个文件夹（.key 显示的规则就不许，这里也不列）


def _other_project_state(rp):
    """任何项目的 state 目录都不打开（显示的规则只管当前项目的，不改它）。"""
    if not MULTI:
        return False
    base = projects.ROOT / "projects"
    if not _under_ci(rp, base):
        return False
    return "state" in [x.casefold() for x in rp.parts[len(base.resolve().parts):]]


def _openable(rp):
    """rp 是解析过软链的真实路径。能打开返回它此刻的特征（用来发现被换掉），否则返回 None。"""
    try:
        st = os.lstat(rp)
        ext = rp.suffix.lower()
        if ext[1:] not in OPEN_EXTS or not _path_allowed(rp) or _other_project_state(rp):
            return None
        if stat.S_ISDIR(st.st_mode):
            # 只认 iWork 的文件夹形式；带 Contents 的是程序包
            if not (hubplat.is_mac() and ext in _IWORK_EXTS and not (rp / "Contents").exists()
                    and not (rp / "Index.zip").is_symlink() and not (rp / "Index").is_symlink()
                    and ((rp / "Index.zip").is_file() or (rp / "Index").is_dir())):
                return None
        elif not stat.S_ISREG(st.st_mode) or st.st_mode & 0o111:
            return None
        if hubplat.redirects_open(rp):
            return None
        if any(ord(c) < 32 or ord(c) == 127 for c in str(rp)):  # 换行这类控制字符：各系统的打开程序处理不一
            return None
        if hubplat.is_wsl() and "," in str(rp):  # explorer.exe 把逗号当参数分隔
            return None
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns)


def judge_path(path, name):
    """查询和打开共用的唯一判断。"""
    p, rp, err = _resolve_link(path, name)
    out = {"error": err, "exists": rp is not None, "path": "", "real": rp, "reveal": False, "sig": None}
    if rp is None:
        if p is not None:  # 文件不在了：还能拷贝路径
            out["path"] = os.path.abspath(str(p))
        return out
    out["reveal"] = _path_allowed(rp)
    out["path"] = str(rp) if out["reveal"] else os.path.abspath(str(p))  # 不许显示的，不说软链指到哪
    out["sig"] = _openable(rp)
    return out


def path_info(path, name):
    """面板弹菜单前问：这个路径能显示哪几项。"""
    j = judge_path(path, name)
    return {"ok": not j["error"], "error": j["error"], "exists": j["exists"], "path": j["path"],
            "can_reveal": j["reveal"], "can_open": j["sig"] is not None}


def open_file(path, name):
    """用系统默认应用打开。不信面板的结论，这里重新判断；交给系统之前再判断一次，变了就不开。"""
    j = judge_path(path, name)
    if j["error"]:
        return j["error"]
    refused = _platform_text(_t("这个文件不能从面板打开，可以在访达中显示"), _t("这个文件不能从面板打开，可以在文件管理器中显示"))
    if j["sig"] is None:
        return refused
    again = judge_path(path, name)
    if again["sig"] != j["sig"] or again["real"] != j["real"]:
        return _t("文件刚刚变了，没有打开")
    if not hubplat.open_path(again["real"]):
        return _t("打开文件失败")
    return _t("已打开文件")


# ---------- 拖进来的文件找回真实路径（1.4.2） ----------
FIND_TIMEOUT = 2.0       # mdfind 和核对结果一共最多这么久
FIND_COOLDOWN = 600      # mdfind 超时一次，这么久内不再查
_FIND_LOCK = threading.Lock()  # 同一时间最多一个 mdfind
_FIND_PAUSE = {"until": 0.0}
FIND_MAX_TERM = 32       # 查询词最长这么多字
FIND_MAX_WIDE = 12       # 其中汉字这类非 ASCII 的最多这么多：多了 Spotlight 明显变慢
FIND_MAX_REPEAT = 3      # 同一个字最多连着交这么多个：一长串重复的字会把 Spotlight 卡住一阵
FIND_MIN_SCORE = 3       # 查询词至少这么多分（见 _search_term）
FIND_MAX_NAMED = 2000    # 同名的超过这个数就不核对了：核对不完，说不出“只有一个”
_DATA_VOLUME = "/System/Volumes/Data"  # 同一个文件在系统卷上的另一种写法


def _nfc(s):
    return unicodedata.normalize("NFC", s)


def _has_control(s):
    return any(unicodedata.category(c) == "Cc" for c in s)


def _term_score(chars):
    """这些字能把文件认出来几分：汉字 2，别的字母和数字 1，空格和符号不算。"""
    return sum(2 if unicodedata.name(c, "").startswith("CJK ") else 1
               for c in chars if unicodedata.category(c)[0] in "LN")


def _clip_term(run):
    """截到长度上限：总长和非 ASCII 的个数，先到哪个就在哪里断。"""
    wide = 0
    for n, c in enumerate(run[:FIND_MAX_TERM]):
        wide += c > "\x7f"
        if wide > FIND_MAX_WIDE:
            return run[:n]
    return run[:FIND_MAX_TERM]


def _search_term(name, is_dir=False):
    """文件名里交给 mdfind 的那一段；没有够用的就返回空串（不查）。只留字母、数字、空格和 _ - .：
    引号、星号、反斜杠、括号、等号、换行一个也不带过去。带声调、浊点这类能拆开写的字也不带（实测整个
    查过去两种写法都是 0 条），所以剩下的这段在 NFC、NFD 两种文件名里一模一样。“空格减号”处断开（怕被
    当成排除语法）。同一个字连着第 4 个起断开。
    限长（见 _clip_term）。完整文件名只在找回结果后逐字核对。

    哪一段：只给主文件名里的字打分（扩展名不算，只有扩展名的段是 0 分），取分最高的。不到 FIND_MIN_SCORE
    分的太泛，mdfind 会返回一大堆然后超时；但一段连着扩展名到末尾（1.txt）的，有 1 分就查。
    文件夹没有扩展名，整个名字都算主名。"""
    s = unicodedata.normalize("NFD", name)
    ext = None if is_dir else re.search(r"(?<=.)\.[A-Za-z0-9]{1,10}$", s, re.S)
    stem_end = ext.start() if ext else len(s)
    best, best_key, run = "", (), ""
    for i, c in enumerate(s):
        plain = ((c in " _-." or unicodedata.category(c)[0] in "LN")
                 and not "\u1100" <= c <= "\u11ff"  # 拆开的韩文字母
                 and not (i + 1 < len(s) and unicodedata.category(s[i + 1])[0] == "M")
                 and not (i >= FIND_MAX_REPEAT and s[i - FIND_MAX_REPEAT:i] == c * FIND_MAX_REPEAT))
        if c == "-" and run.endswith(" "):
            run = ""
        run = (run + c).lstrip(" -") if plain else ""
        term = _clip_term(run)
        start = i + 1 - len(run)
        score = _term_score(term[:max(0, stem_end - start)])
        whole = bool(ext) and i == len(s) - 1 and len(term) == len(run)  # 带着完整扩展名
        if score >= (1 if whole else FIND_MIN_SCORE) and (score, whole, len(term)) > (best_key or (0,)):
            best, best_key = term, (score, whole, len(term))
    return best


def _spotlight_once(term, deadline):
    """最多一个 mdfind：有在跑的就回 busy，超时过就停一阵。返回 (结果, 路径列表)。"""
    if not _FIND_LOCK.acquire(blocking=False):
        return "busy", []
    try:
        if time.monotonic() < _FIND_PAUSE["until"]:
            return "paused", []
        status, found = hubplat.spotlight_names(term, deadline - time.monotonic())
        if status == "timeout":
            _FIND_PAUSE["until"] = time.monotonic() + FIND_COOLDOWN
        return status, found
    finally:
        _FIND_LOCK.release()


def _find_result(reason, path=""):
    texts = {
        "found": _t("找到了原文件"),
        "bad_request": _t("查找参数不对"),
        "bad_name": _t("这个文件名没法查找"),
        "not_mac": _t("这个系统没有 Spotlight，找不到原文件"),
        "none": _t("没有找到原文件（没建索引的盘和目录查不到）。在访达里选中它按 Option+Command+C 拷贝路径，再粘贴"),
        "multiple": _t("有多个一样的文件，分不清是哪一个"),
        "paused": _t("Spotlight 暂时没有响应"),
        "busy": _t("正在查另一个文件，这个没有查"),
        "too_many": _t("同名文件太多，分不清是哪一个"),
        "timeout": _t("查找原文件超时"),
        "unavailable": _t("Spotlight 用不了，找不到原文件"),
        "not_allowed": _t("这个文件所在位置不允许返回路径"),
    }
    return {"ok": reason != "bad_request", "found": reason == "found", "reason": reason,
            "message": texts[reason], "path": path}


def _same_mtime(ns, mtime_ms):
    """浏览器给毫秒，磁盘更细：取整后允许差 1 毫秒。Safari 把毫秒截掉了，毫秒正好是 000 时比到秒。"""
    if mtime_ms % 1000 == 0:
        return ns // 1000000000 == mtime_ms // 1000
    return abs(ns // 1000000 - mtime_ms) <= 1


def find_dropped_file(name, size, mtime_ms, is_dir=False):
    """按文件名、大小、修改时间找唯一的那个文件；文件夹不比大小。只看文件信息，不读内容。"""
    try:
        size, mtime_ms = 0 if is_dir else int(size), int(float(mtime_ms))
    except (TypeError, ValueError, OverflowError):
        return _find_result("bad_request")
    if size < 0 or not isinstance(name, str):
        return _find_result("bad_request")
    if (not name or name in (".", "..") or "/" in name or len(name) > 255 or _has_control(name)
            or any(unicodedata.category(c) == "Cs" for c in name)):
        return _find_result("bad_name")
    if not hubplat.is_mac():
        return _find_result("not_mac")
    term = _search_term(name, is_dir)
    if not term:  # 名字里没有够用的一段：不查，也不算超时
        return _find_result("none")
    deadline = time.monotonic() + FIND_TIMEOUT
    status, found = _spotlight_once(term, deadline)
    if status != "ok":
        return _find_result(status)
    want = _nfc(name)
    named = {p for p in found if _nfc(os.path.basename(p)) == want}
    if len(named) > FIND_MAX_NAMED:
        return _find_result("too_many")
    hits = {}
    for p in named:
        if time.monotonic() > deadline:
            return _find_result("timeout")
        try:
            st = os.lstat(p)
        except (OSError, ValueError):
            continue
        # lstat：软链两种都不算
        if not (stat.S_ISDIR(st.st_mode) if is_dir else stat.S_ISREG(st.st_mode) and st.st_size == size):
            continue
        if not _same_mtime(st.st_mtime_ns, mtime_ms):
            continue
        if p.startswith(_DATA_VOLUME + "/"):
            short = p[len(_DATA_VOLUME):]
            try:
                if os.path.samestat(os.lstat(short), st):
                    p = short
            except OSError:
                pass
        hits[p] = st
    # 先定“只有一个”，再查能不能给：不能给的那个也要算数，否则会把另一个当成它
    if not hits:
        return _find_result("none")
    if len(hits) > 1:
        return _find_result("multiple")
    try:
        rp = Path(next(iter(hits))).resolve(strict=True)
        if not _path_allowed(rp) or _other_project_state(rp):
            return _find_result("not_allowed")
    except (OSError, RuntimeError, ValueError):
        return _find_result("none")
    if _has_control(str(rp)):  # 路径要插进终端输入框，换行会直接发出去
        return _find_result("not_allowed")
    return _find_result("found", str(rp))


def _sensitive(p):
    parts = {str(x).casefold() for x in p.parts}
    if parts & {x.casefold() for x in SENSITIVE_DIRS}:
        return True
    n = p.name.lower()
    try:
        if _same_ci(p, _home() / "state") or _under_ci(p, _home() / "state"):
            return True
    except (NameError, OSError):
        pass
    if n.startswith("env-") and n.endswith(".sh"):
        return True
    if ".claude" in parts and n in (".credentials.json", "credentials.json"):
        return True
    if "library" in parts and "keychains" in parts:
        return True
    return n in SENSITIVE_NAMES or n.startswith(".env") or n.endswith((".pem", ".key"))


def _task(task_id):
    for t in load(_home() / "tasks.json", {"items": []})["items"]:
        if str(t.get("id")) == str(task_id):
            return t
    return None


def read_file(path, agent=None, task_id=None):
    """只读查看文件；允许 HUB_HOME、负责人 cwd、该任务的 start_cwd/产出目录，拒绝敏感文件。"""
    if not (path or "").strip():
        return {"error": _t("缺少路径参数")}
    base = _safe_cwd(_agent_cwd(agent)) or _home().resolve()
    p = Path(os.path.expanduser(path))
    if not p.is_absolute():
        p = base / p
    try:
        p = p.resolve()
    except OSError:
        return {"error": _t("路径无效")}
    roots = [_home().resolve(), base]  # HUB_HOME + 负责人 cwd
    t = _task(task_id) if task_id else None
    if task_id and not t:
        return {"error": _t("没有任务 #{}", task_id)}
    if t and agent and t.get("owner") and t.get("owner") != agent:
        return {"error": _t("只能查看当前任务卡片对应任务的文件")}
    if t:
        for d in [t.get("start_cwd")] + list(t.get("output_dirs") or []):
            sd = _safe_cwd(d) if d else None
            if sd:
                roots.append(sd)
    if _sensitive(p):
        return {"error": _t("该文件属于敏感路径，面板不提供查看")}
    if not any(p == r or r in p.parents for r in roots):
        return {"error": _t("不允许查看该路径（只允许 HUB_HOME、负责人工作目录或该任务登记的产出目录）。"
                         "可在终端运行：cat {}",
                           p)}
    if not p.exists():
        return {"error": _t("文件不存在")}
    if p.is_dir():
        return {"error": _t("这是一个目录，请点具体文件")}
    try:
        data = p.read_bytes()
    except OSError as e:
        return {"error": _t("读取失败：{}", e)}
    return {"path": str(p), "text": data[:512 * 1024].decode("utf-8", "replace"),
            "truncated": len(data) > 512 * 1024}


def browse_dirs(path=None):
    """目录浏览器：只看文件夹名；范围限家目录与 /Volumes（token 门槛由 API 保证）。"""
    home = Path.home().resolve()
    roots = [home, Path("/Volumes")]
    root = projects.ROOT.resolve()
    try:
        p = Path(os.path.expanduser(path)).resolve() if path else home
    except OSError:
        return {"error": _t("路径无效")}
    if not any(_same_ci(p, r) or _under_ci(p, r) for r in roots):
        return {"error": _t("只能浏览家目录或 /Volumes 下的文件夹")}
    if _sensitive(p) or _same_ci(p, root) or _under_ci(p, root):
        return {"error": _t("该目录属于敏感路径或 tmuxhub 数据目录，不提供浏览")}
    if not p.is_dir():
        return {"error": _t("不是文件夹")}

    def ok(d):
        try:
            rp = d.resolve()
        except OSError:
            return False
        if not any(_same_ci(rp, r) or _under_ci(rp, r) for r in roots):
            return False
        return not _sensitive(rp) and not _same_ci(rp, root) and not _under_ci(rp, root)

    try:
        dirs = sorted([d.name for d in p.iterdir()
                       if d.is_dir() and not d.name.startswith(".") and ok(d)])[:500]
    except OSError as e:
        return {"error": _t("读取失败：{}", e)}
    parent = str(p.parent) if not any(_same_ci(p, r) for r in roots) else ""
    return {"path": str(p), "parent": parent, "dirs": dirs}


def task_diff(tid):
    out = sh(HUB, "task", "diff", str(tid), timeout=30).strip()
    try:
        return json.loads(out)
    except ValueError:
        return {"error": out or _t("无法计算 diff")}


_key_cache = {}


def provider_key(pid):
    now = time.time()
    with _KEY_CACHE_LOCK:
        ent = _key_cache.get(pid)
        if ent and now - ent[0] < 60:
            return ent[1]
    key = hubplat.secret_get(pid, "agenthub")
    with _KEY_CACHE_LOCK:
        _key_cache[pid] = (now, key)
    return key


def provider_config(pid):
    try:
        return json.loads((CODEDIR / "providers.json").read_text()).get(pid) or {}
    except (OSError, ValueError):
        return {}


def _images_support(kind, prov):
    """会话能否读本地图片路径：true / false / unknown。未知时前端允许发送并提示未验证。"""
    v = (prov or {}).get("images")
    if v in (True, False, "unknown"):
        return v
    try:
        cfg = json.loads((CODEDIR / "providers.json").read_text())
    except (OSError, ValueError):
        cfg = {}
    return (cfg.get("kind_images") or {}).get(kind, "unknown")


def claude_config_dir_for_agent(a):
    a = a or {}
    pid = a.get("provider") or {"claude": "claude", "ollama": "ollama", "agy": "agy", "codex": "codex"}.get(a.get("kind"), "")
    if pid and pid != "claude":
        prov = provider_config(pid)
        if (prov and prov.get("kind") == "claude-shell") or (not prov and a.get("kind") == "ollama"):
            safe = re.sub(r"[^A-Za-z0-9_.-]", "", str(pid))
            if safe:
                return Path.home() / f".claude-agenthub-{safe}"
    return Path.home() / ".claude"


def _find_transcript(sid, agent=None):
    if not sid:
        return None
    # 厂商独立目录里可能只是迁移时的旧副本，还没重启的会话仍往 ~/.claude 写：两边都有就用最近更新的
    own = claude_config_dir_for_agent(agent)
    best, best_mtime = None, -1
    for base in dict.fromkeys((own, Path.home() / ".claude")):
        for p in (base / "projects").glob(f"*/{sid}.jsonl"):
            try:
                mt = p.stat().st_mtime_ns
            except OSError:
                continue
            if mt > best_mtime:
                best, best_mtime = p, mt
    return best


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [it.get("text") or "" for it in content if isinstance(it, dict) and it.get("type") == "text"]
        return "\n".join(parts)
    return ""


SYSTEM_SENDERS = {"hub", "bootstrap", "系统", "看门狗", "投递器",
                  *(hubi18n.SENDERS_EN[k] for k in ("系统", "看门狗", "投递器"))}


def _shown_from(e, project=None):
    """收件箱记录里的发件人，和送进会话时一致：签名对得上才写“我”或会话名。"""
    p = project or _project()
    return hubstate.sender_shown(e, hubstate.from_panel(token(), p, e), hubstate.from_hub(token(), p, e))


class _Unsigned(str):
    """没签名的收件箱记录里写的发件人。"""


def _short_sender_map(name):
    """收件箱里的短码 -> 实际发件人；用于校正 [来自 X] 的文本前缀。"""
    out = {}
    p = _home() / "inbox" / f"{name}.jsonl"
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            e = hubstate.in_box(json.loads(line), name)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        eid, frm = str(e.get("id") or ""), _shown_from(e)
        if not e.get("sig"):  # 老记录，或有人写进来的：照原样取，只能用来把“我”改低
            frm = str(e.get("from") or "")
            frm = _Unsigned(frm if hubstate.SENDER_OK.fullmatch(frm) else hubstate.UNVERIFIED)
        if len(eid) >= 6 and frm:
            out[eid[:6]] = frm
    return out


def _kind_of_sender(sender, name):
    base = (sender or "").split("/")[-1]
    if base in ("我", hubi18n.SENDERS_EN["我"]):
        return "me"
    if sender == "hub" or base in SYSTEM_SENDERS or base.startswith("local-command"):
        return "system"
    return "other"


CONV_MAX = 5000            # 面板“加载更早的消息”最多往前取这么多条
_CONV_CHUNK = 4_000_000
_CONV_CACHE = {}           # 路径 -> 已解析的一段 {ino, lo, hi, sig, msgs}；msgs 按时间先后
_CONV_CACHE_MAX = 8
_CONV_LOCK = threading.Lock()


def _conv_parse(line):
    """transcript 一行 -> 有文字的对话消息；工具输出等返回 None。发件人在输出时再按收件箱校正。"""
    if b'"user"' not in line and b'"assistant"' not in line:
        return None
    try:
        obj = json.loads(line.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.get("type") not in ("user", "assistant"):
        return None
    message = obj.get("message")
    text = _text_of(message.get("content")) if isinstance(message, dict) else ""
    if not text.strip():
        return None
    typ = obj["type"]
    system = bool(obj.get("isMeta"))
    sender, codes = "", []
    if typ == "user":
        system = system or bool(re.search(r"<local-command", text, re.I)
                                or re.match(r"^(?:你在 hub 调度台中的名字是|Your name in the hub console is )", text.strip())
                                # 打断提示是系统消息，不能显示成“我”说的话
                                or re.match(r"^\[?Request interrupted\b", text.strip(), re.I))
        m = re.match(r"^\s*\[(?:来自|from) ([^\]]+)\]", text)
        if m:
            sender = m.group(1)
            codes = re.findall(r"#([0-9a-f]{6,12})\b", text, re.I)
    return {"role": typ, "system": system, "sender": sender, "codes": codes,
            "text": text[:4000], "ts": obj.get("timestamp")}


def _conv_parse_all(data):
    return [m for m in map(_conv_parse, data.split(b"\n")) if m]


def _conv_sig(f, hi):
    n = min(64, hi)
    f.seek(hi - n)
    return f.read(n)


def _conv_tail(path, want):
    """从文件末尾往前读，直到凑够 want 条消息或读到开头。返回 (消息, 前面是否可能还有)。

    transcript 只追加，且绝大部分是工具输出，不能只看末尾固定大小。解析过的部分留在缓存里，
    之后只读新增的内容；文件被换掉或改写时整段重来。"""
    with _CONV_LOCK, open(path, "rb") as f:
        st = os.fstat(f.fileno())
        c = _CONV_CACHE.pop(str(path), None)
        if c and (c["ino"] != st.st_ino or st.st_size < c["hi"] or _conv_sig(f, c["hi"]) != c["sig"]):
            c = None
        if c is None:
            # hi 停在最后一个换行之后；没写完的最后一行每次单独解析，不进缓存
            hi, pos, buf = 0, st.st_size, b""
            while pos > 0:
                k = min(_CONV_CHUNK, pos)
                pos -= k
                f.seek(pos)
                i = f.read(k).rfind(b"\n")
                if i >= 0:
                    hi = pos + i + 1
                    break
            c = {"ino": st.st_ino, "lo": hi, "hi": hi, "msgs": []}
        f.seek(c["hi"])
        new = f.read(st.st_size - c["hi"])
        i = new.rfind(b"\n") + 1
        c["msgs"].extend(_conv_parse_all(new[:i]))
        c["hi"] += i
        c["sig"] = _conv_sig(f, c["hi"])
        partial = _conv_parse_all(new[i:])
        # 往前补：每次读一块，块首不完整的行留给下一块
        older, count, pos, parts = [], len(c["msgs"]) + len(partial), c["lo"], []
        while pos > 0 and count < want:
            k = min(_CONV_CHUNK, pos)
            pos -= k
            f.seek(pos)
            parts.insert(0, f.read(k))
            if pos > 0:
                i = parts[0].find(b"\n") + 1
                if not i:
                    continue
                head, parts[0] = parts[0][:i], parts[0][i:]
            else:
                head = b""
            got = _conv_parse_all(b"".join(parts))
            older.insert(0, got)
            count += len(got)
            c["lo"] = pos + len(head)
            parts = [head] if head else []
        if older:
            c["msgs"] = [m for g in older for m in g] + c["msgs"]
        _CONV_CACHE[str(path)] = c
        while len(_CONV_CACHE) > _CONV_CACHE_MAX:
            _CONV_CACHE.pop(next(iter(_CONV_CACHE)))
        msgs = c["msgs"] + partial
        return msgs[-want:], c["lo"] > 0 or len(msgs) > want


def parse_limit(raw, default=40, cap=200):
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(cap, n))


def _agent_started(name, a, has_transcript=None):
    """保守判断会话是否曾经启动过：没标记、没 hook 状态、没 transcript 的才算从没启动。"""
    if not isinstance(a, dict):
        return False
    try:
        if a.get("launched_at"):
            return True
        if (_home() / "state" / f"{name}.launch.json").exists():
            return True
        if (_home() / "state" / f"{name}.json").exists():
            return True
    except OSError:
        pass
    if a.get("kind") not in ("claude", "ollama") and a.get("session_id"):
        return True
    if has_transcript is None:
        has_transcript = bool(_find_transcript(a.get("session_id"), a))
    return bool(has_transcript)


def conversation(name, limit=40):
    limit = parse_limit(limit, cap=CONV_MAX)
    reg = load(_home() / "agents.json", {"agents": {}})
    a = reg["agents"].get(name)
    if not a:
        return {"available": False, "reason": _t("没有会话 {}", name), "started": False}
    p = _find_transcript(a.get("session_id"), a)
    if not p:
        return {"available": False, "reason": _t("没有找到该会话的 transcript（agy/codex 或尚未产生记录）"),
                "started": _agent_started(name, a, has_transcript=False)}
    try:
        found, more = _conv_tail(p, limit + 1)   # 多取一条，用来判断前面还有没有
    except OSError as e:
        return {"available": False, "reason": _t("读取会话记录失败：{}", e), "started": True}
    more = (more or len(found) > limit) and limit < CONV_MAX
    shortmap = _short_sender_map(name)
    msgs = []
    for m in found[-limit:]:
        kind, sender = ("me" if m["role"] == "user" else "ai"), m["sender"]
        if m["system"]:
            kind = "system"
        if sender:
            codes = m["codes"]
            for code in reversed(codes):
                real = shortmap.get(code[:6])
                if real:
                    # 会话里的标记是 hub 送达时写的；收件箱文件会话改得了，只许改低：不许把别人升成“我”，也不许把没核实的升成会话
                    if sender in (hubstate.UNVERIFIED, hubi18n.SENDERS_EN[hubstate.UNVERIFIED]) or (
                            isinstance(real, _Unsigned) and _kind_of_sender(sender, name) != "me"):
                        pass
                    elif hubstate.is_user(sender) or not hubstate.is_user(real):
                        sender = real
                    break
            kind = _kind_of_sender(sender, name)
        msgs.append({"kind": kind, "role": m["role"], "from": sender, "text": m["text"], "ts": m["ts"]})
    return {"available": True, "messages": msgs, "more": more, "started": True}


def _screen_has_ask_ui(name):
    text = screen(name, 0)
    return bool(hubstate.has_active_dialog(text) or hubstate.question_dialog(text)
                or hubstate.unread_dialog(text))


def _ask_choice(text, name):
    """面板用：选项认得、但没认出框顶横线和标题的，不给“允许”按钮（上面可能还有没看到的命令）。
    codex、agy 的框没有顶线，命令里可以伪造，一律不给。"""
    choice = hubstate.dialog_choice(text)
    kind = ((load(_home() / "agents.json", {}).get("agents") or {}).get(name) or {}).get("kind")
    known = kind not in ("codex", "agy") and hubstate.dialog_top_known(text)
    return "unknown_top" if choice == "ok" and not known else choice


def ask_full_payload(name):
    """确认框看全：可见屏幕完整时直接用；看不到开头时从 tmux 滚动历史里取完整框（拿不到就说原因）。"""
    vis = screen(name, 0)
    txt = hubstate.dialog_text(vis)
    vis_choice = _ask_choice(vis, name)
    if vis_choice != "partial":
        ok = vis_choice in ("ok", "no_yes", "unknown_top")
        return {"ok": ok, "text": txt, "choice": vis_choice, "sig": hubstate.dialog_id(txt),
                "reason": "" if ok else _t("屏幕上没有可看全的确认框")}
    disp, raw = hubstate.dialog_history(vis, screen(name, 3000))
    if not disp or not raw:
        return {"ok": False, "text": "", "choice": "partial", "sig": hubstate.dialog_id(txt),
                "reason": _t("滚动历史里拿不到确认框的开头，看不了全（可能历史已超过上限）；请在终端放大窗口查看，或用 ⌨ 按键操作")}
    choice = _ask_choice(raw, name)
    if choice not in ("ok", "no_yes", "unknown_top"):
        return {"ok": False, "text": "", "choice": "partial", "sig": hubstate.dialog_id(txt),
                "reason": _t("从滚动历史取到的完整内容里认不出选项，请用 ⌨ 按键操作")}
    return {"ok": True, "text": disp, "choice": choice, "sig": hubstate.dialog_id(txt), "reason": ""}


RAW_HISTORY_LINES = 10000
RAW_MAX_LINES = 3000
RAW_DISPLAY_MIN = 300
RAW_NARROW_COLS = 40
RAW_ABOVE_TITLE = 20  # 标题上面也带几行：万一认到的是命令里写的假标题，用户能看出上面还有命令


def _raw_capture_fail(reason):
    return {"capture_ok": False, "text": "", "lines": 0, "earlier_missing": True,
            "sig": "", "can_allow": False, "reason": reason, "title_start": None,
            "from_title_lines": 0}


def _raw_history_stats(name):
    """读 tmux 当前 pane 的 (滚动历史行数, 上限, 是否全屏备用画面)；读不到返回 None（按拿不准处理）。"""
    try:
        r = tmux("display-message", "-p", "-t", f"{_session()}:{name}",
                 "#{history_size}\t#{history_limit}\t#{alternate_on}")
    except Exception:
        return None
    if getattr(r, "returncode", 1) != 0:
        return None
    parts = str(getattr(r, "stdout", "") or "").strip().split()
    if len(parts) != 3:
        return None
    try:
        size, limit, alt = (int(x) for x in parts)
    except (TypeError, ValueError):
        return None
    if size < 0 or limit <= 0:
        return None
    return size, limit, bool(alt)


def _raw_rows_narrow(lines):
    """按 40 列重新折行要占几行（中文算两格）。窗口窄的时候写满、丢了开头，再拉宽，折行合并，
    history_size 会变小，看起来像没满；按最窄的常见宽度估，宁可多拒绝。"""
    return sum(max(1, -(-(len(l) + sum(c > "\u2e7f" for c in l)) // RAW_NARROW_COLS)) for l in (x.rstrip() for x in lines))


def _raw_history_risk(name, lines):
    """历史是否可能已经丢过开头：返回 (是否, 原因, 历史行数)；拿不准就算丢过。tmux 满了会一次丢一批，留 20% 余量。"""
    stats = _raw_history_stats(name)
    if not stats:
        return True, _t("读不到终端滚动历史状态，拿不准有没有丢开头，不能在这里允许；请到终端查看"), 0
    size, limit, alt = stats
    if alt:
        # 真 codex 默认就是这样：历史里没有它的内容，框比屏幕高时开头会被裁掉，命令里又能写假标题，证明不了看全了
        return True, _t("这个会话用的是全屏画面，面板拿不到完整的滚动内容，确认不了开头有没有显示全，不能在这里允许；请到终端查看"), size
    if limit > RAW_HISTORY_LINES:
        return True, (_t("终端滚动历史上限（{} 行）超过 {} 行，"
                      "可能丢了确认框开头，不能在这里允许；请到终端查看",
                        limit, RAW_HISTORY_LINES)), size
    margin = max(1, limit // 5)
    if max(size, _raw_rows_narrow(lines)) >= limit - margin:
        return True, _t("终端滚动历史已经满过（可能丢了确认框开头），不能在这里允许；请到终端查看"), size
    return False, "", size


def _raw_window_risk(name, box_id, fresh=True):
    """规则：框显示期间窗口大小变过、窗格最窄不到 40 列、或说不清有没有变过，都不给允许。
    每次调用都重新读 tmux（fresh=True 时绕过本次请求缓存），并把观察到的最小宽度/变过状态记到状态文件。"""
    snap = _raw_window_meta_for(name, fresh=fresh)
    state = hubstate.raw_watch_observe(_home() / "state", name, snap, True, box_id)
    return hubstate.raw_watch_reason(state)


def _raw_screen_capture(name, kind=None, fresh_window=True):
    """原始屏幕：取全部滚动历史，按会话类型找最早标题，从标题显示到末尾；同时算显示内容的签名。"""
    # 只抓一次，历史和当前屏幕在同一份里：分两次抓再对比，长行跨过屏幕顶或有转圈动画时会永远对不上
    try:
        hist = screen(name, RAW_HISTORY_LINES, fresh=True)
    except Exception as ex:
        return _raw_capture_fail(_t("读取原始屏幕失败：{}", ex))
    if not isinstance(hist, str) or not hist.strip():
        return _raw_capture_fail(_t("读取原始屏幕失败：抓屏没有返回内容；请到终端查看"))
    hist_lines = hist.splitlines()
    title_start = hubstate.raw_dialog_start(hist, kind) if kind in ("codex", "agy") else None
    if title_start is not None:
        from_n = len(hist_lines) - title_start
        shown = hist_lines[-max(from_n + RAW_ABOVE_TITLE, RAW_DISPLAY_MIN):]
    else:
        from_n = 0
        shown = hist_lines[-RAW_DISPLAY_MIN:]
    text = "\n".join(shown)
    lost, lost_reason, history_size = _raw_history_risk(name, hist_lines)
    earlier_missing = bool(len(shown) < len(hist_lines) or not history_size or lost)
    size_reason = ""
    if kind in ("codex", "agy") and title_start is not None:
        box_id = hubstate.dialog_id(hubstate.dialog_text(text))
        size_reason = _raw_window_risk(name, box_id, fresh=fresh_window)
    reason = ""
    can_allow = False
    if kind not in ("codex", "agy"):
        reason = _t("只有 codex、agy 的确认框可以看完原始屏幕后允许；请到终端查看")
    elif title_start is None:
        reason = _t("找不到确认框的开头标题，拿不准命令是否完整，不能在这里允许；请到终端查看")
    elif from_n > RAW_MAX_LINES:
        reason = _t("从确认框标题到末尾超过 {} 行，太长了，不能在这里允许；请到终端查看", RAW_MAX_LINES)
    elif lost:
        reason = lost_reason
    elif size_reason:
        reason = size_reason
    elif _ask_choice(text, name) != "unknown_top":
        if hubstate.dialog_choice(text) == "no_yes":
            reason = _t("确认框里没有“只允许这一次”的选项，不能允许；请到终端查看")
        else:
            reason = _t("当前屏幕不是能看完原始屏幕后允许的确认框，不能允许；请到终端查看")
    elif hubstate.dialog_choice(text) != "ok":
        reason = _t("确认框的选项没看全或认不出来，不能在这里允许；请到终端查看")
    else:
        can_allow = True
    return {"capture_ok": True, "text": text, "lines": len(shown), "earlier_missing": earlier_missing,
            "sig": hubstate.raw_sig(text), "can_allow": can_allow, "reason": reason,
            "title_start": title_start, "from_title_lines": from_n}


def _ask_raw_sig_for(name, kind, choice):
    if kind not in ("codex", "agy") or choice not in ("unknown_top", "partial"):
        return ""
    try:
        data = _raw_screen_capture(name, kind, fresh_window=False)
        return data["sig"] if data.get("capture_ok") else ""
    except Exception:
        return ""


def raw_ask_payload(name):
    """codex/agy 的 unknown_top 确认框：返回整段原始屏幕 + 全屏签名 + 能否给“我看过了，允许”。"""
    agents = load(_home() / "agents.json", {"agents": {}}).get("agents") or {}
    a = agents.get(name)
    empty = {"ok": False, "text": "", "lines": 0, "earlier_missing": False,
             "sig": "", "can_allow": False, "reason": ""}
    if not a:
        return dict(empty, reason=_t("没有会话 {}", name))
    data = _raw_screen_capture(name, a.get("kind"))
    if not data.get("capture_ok"):
        return dict(empty, reason=data.get("reason") or _t("读取原始屏幕失败"))
    return dict(empty, ok=True, text=data["text"], lines=data["lines"],
                earlier_missing=data["earlier_missing"], sig=data["sig"],
                can_allow=bool(data["can_allow"]), reason=data["reason"])


_PENDING_CACHE = {"ts": 0.0, "items": [], "ver": 0}


def invalidate_pending_cache():
    # 只碰缓存字段的小锁，不等正在跑的扫描；扫描完发现版本变了就不回填。
    with _PENDING_LOCK:
        _PENDING_CACHE["ts"] = 0.0
        _PENDING_CACHE["ver"] = int(_PENDING_CACHE.get("ver") or 0) + 1


def pending_cached(ttl=2.0):
    """面板首页和侧栏共用同一份待确认结果，避免两边各自跑 ask-info。"""
    with _PENDING_LOCK:
        now = time.time()
        if now - float(_PENDING_CACHE.get("ts") or 0) < ttl:
            return _PENDING_CACHE.get("items") or []
        ver = int(_PENDING_CACHE.get("ver") or 0)
    with _PENDING_SCAN_LOCK:
        with _PENDING_LOCK:
            now = time.time()
            if now - float(_PENDING_CACHE.get("ts") or 0) < ttl:
                return _PENDING_CACHE.get("items") or []
            ver = int(_PENDING_CACHE.get("ver") or 0)
        items = pending_items()
        with _PENDING_LOCK:
            if int(_PENDING_CACHE.get("ver") or 0) == ver:
                _PENDING_CACHE["ts"] = time.time()
                _PENDING_CACHE["items"] = items
        return items


def pending_items():
    """所有项目的待确认项（以屏幕为准）；risk 复用 ask-info 规则判断。
    认不出选项的确认框（只有“回车确认”页脚、没有识别的选项）也要列出来，但不给允许只给拒绝。"""
    out = []
    names = list(projects.active().keys()) if MULTI else [None]
    cfg = hubconfig.load()
    auto_low = bool(cfg.get("auto_approve_low_risk", False))
    for pname in names:
        ctx = use_project(pname) if pname else nullcontext()
        with ctx:
            r = load(_home() / "agents.json", {"agents": {}})
            for n, a in r["agents"].items():
                text = screen(n, 0)
                has_dlg = hubstate.has_active_dialog(text)
                is_question = hubstate.question_dialog(text)
                unread = hubstate.unread_dialog(text)
                if not has_dlg and not is_question and not unread:
                    continue
                if agent_exited(n):
                    continue  # 进程已退出：残留的确认框不算待确认（有框才查进程，省得每个会话都查）
                seen = hubstate.dialog_text(text)  # 规则判断的和随后要批的必须是同一个框
                kind = a.get("kind")
                choice = _ask_choice(text, n)
                if choice == "question":
                    act, risk, reason = "question", "medium", hubstate.ASK_QUESTION_TIP
                    auto_low_skip = True
                elif not has_dlg:
                    # 认不出选项：保守标高风险，不给允许按钮；点进会话处理
                    act, risk, reason = "ask_user", "high", _t("屏幕上有确认框，但面板认不出它的选项")
                    auto_low_skip = True
                else:
                    try:
                        info = hubi18n.loads(sh(HUB, "ask-info", n, timeout=15))
                    except Exception:
                        continue
                    if info.get("action") == "none":
                        continue
                    act = info.get("action") or "ask_user"
                    risk = "high" if act == "deny" else ("medium" if act == "ask_user" else "low")
                    reason = info.get("reason") or ""
                    auto_low_skip = False
                if choice == "unknown_top" and kind in ("codex", "agy"):
                    if act != "deny":
                        act, risk, reason = "ask_user", "medium", reason or _t("没认出确认框的标题，请先看原始屏幕再决定")
                    auto_low_skip = True
                if auto_low and not auto_low_skip and risk == "low" and hubstate.approved(_panel_approve(n, seen=seen, trust=False)):
                    # 只批规则判低风险；每次记日志。没按成的留在待确认里给用户看
                    try:
                        lf = _home() / "log" / "messages.log"
                        lf.parent.mkdir(parents=True, exist_ok=True)
                        with open(lf, "a") as f:
                            f.write(_t("[{}] 面板自动代批 -> {}: 低风险"
                                    "（{}）\n",
                                      time.strftime('%Y-%m-%d %H:%M:%S'), n, reason[:120]))
                    except OSError:
                        pass
                    continue
                item = {"project": pname or "", "name": n, "ask_text": seen,
                        "ask_choice": choice, "ask_sig": hubstate.dialog_id(seen),
                        "ask_raw_sig": _ask_raw_sig_for(n, kind, choice),
                        "kind": kind or "",
                        "action": act, "reason": reason, "risk": risk}
                if a.get("label"):
                    item["label"] = a["label"]
                out.append(item)
    return out


# ---------- 数据接口 ----------
def backup_failure():
    """当前项目最近一次备份失败标记；由 _saver 在实际备份失败时写入。

    面板进程不用自己的写盘测试判断备份盘（launchd/隐私权限会误报）。
    """
    try:
        d = json.loads((_home() / "state" / "backup.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not d.get("since"):
        return None
    try:
        interval = max(1, int(hubconfig.load().get("backup_interval_min") or 5)) * 60
    except (TypeError, ValueError):
        interval = 300
    d["overdue"] = (time.time() - float(d.get("since") or 0)) >= 2 * interval
    return d


# ---------- 可暂停大总管 / 用户收件箱（与 hub 共用 state 路径与锁） ----------
def _ui_state_base():
    return projects.ROOT if MULTI else _home()


def _ui_user_inbox_lock():
    p = _ui_state_base() / "state" / ".user_inbox.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _ui_prune_user_inbox(items, keep_read=200):
    """保留全部未读；已读只留最近 keep_read 条。"""
    items = list(items or [])
    read_idx = [i for i, e in enumerate(items) if e.get("read")]
    if len(read_idx) <= keep_read:
        return items
    keep = set(read_idx[-keep_read:])
    keep.update(i for i, e in enumerate(items) if not e.get("read"))
    return [e for i, e in enumerate(items) if i in keep]


def _ui_user_inbox_items():
    p = _ui_state_base() / "state" / "user_inbox.json"
    d = load(p, {"items": []})
    if isinstance(d, list):
        return d
    if isinstance(d, dict) and isinstance(d.get("items"), list):
        return d["items"]
    return []


def _ui_user_inbox_save_locked(items):
    p = _ui_state_base() / "state" / "user_inbox.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    data = {"items": _ui_prune_user_inbox(items)}
    with open(tmp, "w") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.flush(); os.fsync(out.fileno())
    os.replace(tmp, p)
    return data["items"]


def _user_inbox_shown(x):
    """项目和会话名跟着核实过的发件人走：文件里另存的那两项会话也改得了，不能信。"""
    who = _shown_from(x, "hq")
    proj, slash, name = who.rpartition("/")
    if slash or who == hubstate.UNVERIFIED:
        return dict(x, **{"from": who, "project": proj, "session": name if slash else ""})
    return dict(x, **{"from": who})


def user_inbox_payload():
    f = _ui_user_inbox_lock()
    try:
        raw = _ui_user_inbox_items()
        items = _ui_prune_user_inbox(raw)
        if len(items) != len(raw):
            items = _ui_user_inbox_save_locked(raw)
    finally:
        fcntl.flock(f, fcntl.LOCK_UN); f.close()
    items = [_user_inbox_shown(x) for x in items]
    return {"items": items, "unread": sum(1 for x in items if not x.get("read"))}


def user_inbox_unread():
    try:
        return user_inbox_payload()["unread"]
    except Exception:
        return 0


def user_inbox_mark_read(eid=None, all_items=False):
    f = _ui_user_inbox_lock()
    try:
        p = _ui_state_base() / "state" / "user_inbox.json"
        items = _ui_user_inbox_items()
        hit = 0
        for e in items:
            if all_items or (eid and e.get("id") == eid):
                if not e.get("read"):
                    e["read"] = True
                    e["read_ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    hit += 1
        if hit:
            _ui_user_inbox_save_locked(items)
        return hit
    finally:
        fcntl.flock(f, fcntl.LOCK_UN); f.close()


def _chief_ui_info_current():
    r = load(_home() / "agents.json", {"boss": None, "agents": {}})
    boss = r.get("boss") or ""
    a = ((r.get("agents") or {}).get(boss) or {}) if boss else {}
    pids = pane_pids()
    running = bool(boss and boss in pids and cli_running(boss, pids))
    return {"project": "hq" if MULTI else (_project() or ""), "boss": boss,
            "label": a.get("label") or "", "paused": bool(a.get("stopped")),
            "running": running, "default_paused": bool(a.get("default_paused")),
            "manual_paused": bool(a.get("paused_by_user"))}


def chief_ui_info():
    if MULTI:
        try:
            with use_project("hq"):
                return _chief_ui_info_current()
        except KeyError:
            return {"project": "hq", "boss": "", "label": "", "paused": False,
                    "running": False, "default_paused": False, "manual_paused": False}
    return _chief_ui_info_current()


def chief_hint_ui(info=None):
    try:
        dismissed = bool(hubconfig.load().get("chief_hint_dismissed", False))
        if not MULTI:
            return {"show": False, "dismissed": dismissed}
        info = info or chief_ui_info()
        eligible = (info.get("paused") and info.get("default_paused")
                    and not info.get("manual_paused"))
        show = False
        if eligible and not dismissed:
            with_sessions = 0
            for pname in projects.active():
                if pname == "hq":
                    continue
                r = load(projects.project_dir(pname) / "agents.json", {"agents": {}})
                if (r.get("agents") or {}):
                    with_sessions += 1
            show = with_sessions >= 2
        return {"show": bool(show), "dismissed": dismissed}
    except Exception:
        return {"show": False, "dismissed": False}


def app_version():
    """面板显示的版本号：读代码目录里的 VERSION，读不到就给 dev。"""
    try:
        return (Path(__file__).resolve().parent / "VERSION").read_text().strip() or "dev"
    except OSError:
        return "dev"


def state(refresh_agy_usage=False, poll_agy_usage=False):
    reg = load(_home() / "agents.json", {"boss": None, "agents": {}})
    tasks = load(_home() / "tasks.json", {"items": []})["items"]
    labels = {n: a.get("label") for n, a in reg["agents"].items() if a.get("label")}
    if labels:
        for t in tasks:
            if t.get("owner") in labels:
                t["owner_label"] = labels[t["owner"]]
    pids = pane_pids()
    agents = []
    for n, a in reg["agents"].items():
        prov_id = a.get("provider") or {"claude": "claude", "ollama": "ollama", "agy": "agy", "codex": "codex"}.get(a["kind"], "")
        prov = provider_config(prov_id) if prov_id else {}
        family = (hubquota.model_family(a.get("model"), prov.get("model_families") or {})
                  if prov.get("quota_by_model") else None)
        context = quota_context_for_agent(a, prov, prov_id)
        running = n in pids and cli_running(n, pids)
        scr_vis = screen(n, 0) if running else ""
        scr500 = screen(n, 500) if running else ""
        agy_cached = hubusage.agy_cached(cwd=hubconfig.tmp_dir()) if prov_id == "agy" else None
        st, label = status(n, n in pids, running, a["kind"], family, context, agy_cached,
                           capture=lambda h, _v=scr_vis, _s=scr500: _v if not h or h <= 0 else _s)
        model_err = ""
        if (running
                and time.time() >= float(a.get("model_error_mute_until") or 0)):
            model_err = hubmodel.detect(scr500, n)
        bal = hubusage.query_balance(prov_id, provider_key(prov_id) if prov.get("needs_key") else None,
                                     prov.get("base_url")) if prov_id else {"available": False, "reason": _t("未知厂商")}
        usage = {"status": hubusage.status_usage(_home() / "state", n), "balance": bal}
        if prov_id == "agy":
            if poll_agy_usage and running and st not in ("off", "quota"):
                usage["subscription"] = hubusage.agy_usage(cwd=hubconfig.tmp_dir(), force=refresh_agy_usage)
            else:
                usage["subscription"] = agy_cached
        if prov_id == "codex" and running:
            wins = hubvendor.parse_codex_footer(scr_vis)
            if wins:
                usage["codex"] = {"windows": wins, "updated_ts": time.time()}
        qi = hubquota.quota_info(_home() / "state", n, family=family, context=context)
        if not qi and st == "quota":
            tail = hubquota.latest_error_text(a["kind"], scr500)
            hubquota.quota_status(a["kind"], tail, _home() / "state", n, family=family, context=context,
                                  usage=agy_cached)
            prov_id = a.get("provider") or {"claude": "claude", "ollama": "ollama", "agy": "agy", "codex": "codex"}.get(a["kind"], "")
            prov = provider_config(prov_id) if prov_id else {}
            family = (hubquota.model_family(a.get("model"), prov.get("model_families") or {})
                      if prov.get("quota_by_model") else None)
            qi = hubquota.quota_info(_home() / "state", n, family=family, context=context)
        if qi.get("maybe_recovered"):
            rec = qi.get("usage_recovered") or {}
            label = _t("额度可能已恢复（来自 {}）", rec.get('source') or _t('额度信息'))
            if st == "quota":
                st = "idle"
        if st != "ask" and running and hubstate.question_dialog(scr_vis):
            st, label = "ask", hubstate.LABELS["ask"]  # 问卷可能没触发 ask hook，屏幕认出来仍是等你回答
        ask_text = ask_choice = ask_sig = ask_raw_sig = ""
        if st == "ask":
            ask_screen = scr_vis if running else screen(n, 0)
            ask_text, ask_choice = hubstate.dialog_text(ask_screen), _ask_choice(ask_screen, n)
            ask_sig = hubstate.dialog_id(ask_text)
            ask_raw_sig = _ask_raw_sig_for(n, a.get("kind"), ask_choice)
        started = bool(running) or _agent_started(n, a)
        row = {"name": n, "kind": a["kind"], "provider": a.get("provider"),
               "model": a.get("model") or _t("默认"), "role": a.get("role", ""),
               "cwd": a.get("cwd"), "session": (a.get("session_id") or "")[:8], "st": st, "status_label": label,
               "started": started,
               "ask_text": ask_text, "ask_choice": ask_choice, "ask_sig": ask_sig, "ask_raw_sig": ask_raw_sig,
               "boss": n == reg["boss"],
               "pending": a.get("pending_provider"), "summary_resumed": bool(a.get("summary_resumed")),
               "helper": bool(a.get("helper")), "model_error": model_err, "queued": queued_count(n),
               "switch_unconfirmed": bool(a.get("switch_unconfirmed")),
               "switch_suspect": a.get("switch_suspect") or "",
               "stopped": bool(a.get("stopped")), "running": running,
               "quota_recovering": qi.get("recovering", False),
               "quota_reset_at": qi.get("reset_at"),
               "quota_maybe_recovered": bool(qi.get("maybe_recovered")),
               "quota_usage_recovered": qi.get("usage_recovered") if qi.get("maybe_recovered") else None,
               "quota_family": family,
               "quota_auto_resume": hubquota.auto_resume_enabled(_home() / "state", n),
               "quota_resume_skipped": qi.get("resume_skipped"),
               "provider": prov_id, "images": _images_support(a["kind"], prov), "usage": usage}
        if a.get("label"):
            row["label"] = a["label"]
        agents.append(row)
    # 消息日志是行级追加写，极小概率读到半行；用于展示可忽略（L7）
    logf = _home() / "log" / "messages.log"
    log = logf.read_text().splitlines()[-80:] if logf.exists() else []
    rec = {}
    try:
        rec = json.loads((_home() / "state" / "reconcile.json").read_text())
    except (OSError, ValueError):
        pass
    wd = {}
    try:
        wd = json.loads((_home() / "state" / "watchdog.json").read_text())
    except (OSError, ValueError):
        pass
    rec_ = wd.get("recover") or {}
    cfg = hubconfig.load()
    chief = chief_ui_info()
    return {"agents": agents, "tasks": tasks, "log": log, "running": bool(pids), "version": app_version(),
            "platform": hubplat.platform_kind(), "tmux_session": _session(),
            "iterm_hint": iterm_hint_info(bool(pids)),
            "vendors": hubvendor.vendor_snapshot({"agents": agents}),
            "deliverd": deliverd_running(), "project": _project(), "multi": MULTI,
            "storage_warning": hubconfig.panel_warning(),
            "usage_thresholds": cfg.get("usage_thresholds") or {"ok": 60, "warn": 20},
            "backup_ok": not bool(backup_failure()),
            "backup_dir": cfg.get("backup_dir") or "",
            "reconcile": rec,
            "chief": chief, "chief_hint": chief_hint_ui(chief),
            "user_unread": user_inbox_unread(),
            "watchdog": {"enabled": bool(hubconfig.load().get("watchdog", True)),
                         "stopped": bool(rec_.get("stopped")), "fails": int(rec_.get("fails") or 0)}}


def should_poll_agy_usage(query):
    return query.get("poll_agy_usage") == ["1"]


def _project_row_from_sidebar(p):
    """把侧栏项目行映射成原 /api/projects 的 project_summary 字段，保持字段等价。"""
    return {
        "name": p.get("name") or "",
        "title": p.get("title") or p.get("name") or "",
        "dir": p.get("dir") or "",
        "workdir": p.get("workdir") or "",
        "status": p.get("status", "active"),
        "boss": p.get("boss") or None,
        "boss_label": p.get("boss_label") or "",
        "boss_stopped": bool(p.get("boss_stopped")),
        "boss_running": bool(p.get("boss_running")),
        "boss_status": ("running" if p.get("boss_running")
                        else ("stopped" if p.get("boss_stopped") else "off")),
        "default_paused": bool(p.get("default_paused")),
        "manual_paused": bool(p.get("manual_paused")),
        "online": int(p.get("online_cli", 0) if "online_cli" in p else p.get("online", 0)),
        "agents": int(p.get("agents_count", len(p.get("agents") or []))),
        "tasks": p.get("tasks") or {},
        "quota": int(p.get("quota") or 0),
        "last": p.get("last") or "",
        "backup_fail": p.get("backup_fail"),
    }


def projects_payload(use_cache=False):
    """首页项目列表 + 备份标记；与 /api/sidebar 同源共享一次扫描，不再起 hub status 子进程。"""
    rows = []
    snap = sidebar_payload(use_cache=use_cache) if MULTI else None
    if snap is not None:
        by_name = {}
        if snap.get("hq"):
            by_name[snap["hq"].get("name")] = snap["hq"]
        for p in (snap.get("projects") or []):
            by_name[p.get("name")] = p
        rows = [_project_row_from_sidebar(by_name[nm]) for nm in projects.active() if nm in by_name]
    cfg = hubconfig.load()
    chief = (snap.get("chief") if snap is not None else None) or chief_ui_info()
    hint = (snap.get("chief_hint") if snap is not None else None) or chief_hint_ui(chief)
    unread = snap.get("user_unread") if snap is not None else user_inbox_unread()
    return {"multi": MULTI, "project": _project(), "projects": rows, "version": app_version(),
            "platform": hubplat.platform_kind(), "tmux_session": _session(),
            "backup_ok": not any(isinstance(p, dict) and p.get("backup_fail") for p in rows),
            "backup_dir": cfg.get("backup_dir") or "",
            "storage_warning": hubconfig.panel_warning(),
            "chief": chief, "chief_hint": hint,
            "user_unread": unread,
            "config": cfg}


KEY_WAIT_DEFAULT_UI = 180


def _key_wait_max_age():
    """对齐 hub.key_request_pending 的 HUB_KEYWAIT 默认/解析；非法值显式当无请求。"""
    try:
        return float(os.environ.get("HUB_KEYWAIT", KEY_WAIT_DEFAULT_UI))
    except (TypeError, ValueError):
        return None


def _key_request_pending_at(base, max_age, now=None):
    """直读一个项目的 state/key_request.json；只读文件，不启动子进程。

    与 hub.key_request_pending 同一有效期口径，并保留旧 /api/key_request 的 nonce 过滤：
    文件缺失/坏 JSON/根不是对象/ts 非数字/缺 nonce/超过 max_age 都当无请求。
    """
    try:
        req = json.loads((Path(base) / "state" / "key_request.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(req, dict) or not req.get("nonce"):
        return None
    try:
        ts = float(req.get("ts", 0))
    except (TypeError, ValueError):
        return None
    if (time.time() if now is None else now) - ts > max_age:
        return None
    return req


def key_request_pending_ui(project=None, max_age=None, now=None):
    """读取单个项目的待输入 key 请求；project 为空时读当前 HOME。"""
    age = _key_wait_max_age() if max_age is None else max_age
    if age is None:
        return None
    base = projects.project_dir(project) if (MULTI and project) else _home()
    return _key_request_pending_at(base, age, now)


def key_request_poll_ui():
    """对齐旧 /api/key_request：按 active 项目顺序返回第一个有待输入 key 的请求，跳过归档项目。"""
    max_age = _key_wait_max_age()
    if max_age is None:
        return {}
    now = time.time()
    if MULTI:
        entries = [(nm, projects.project_dir(nm)) for nm in projects.active()]
    else:
        entries = [(None, _home())]
    for _nm, base in entries:
        req = _key_request_pending_at(base, max_age, now)
        if req is not None:
            return req
    return {}


def _sidebar_project(pname, meta, pending, deliverd, with_agents=False):
    """一个项目的侧栏数据：会话状态给圆点用，当前项目才展开会话名。"""
    with use_project(pname) if MULTI else nullcontext():
        pdir = str(_home())
        reg = load(_home() / "agents.json", {"boss": None, "agents": {}})
        pids = pane_pids()
        agents = []
        online_cli = 0
        quota_sessions = []   # 额度用完的会话（含恢复时间），给侧栏项目行的小标签用
        boss = reg.get("boss") or ""
        boss_meta = (reg["agents"].get(boss) or {}) if boss else {}
        boss_running = False
        boss_status = ""
        boss_status_label = ""
        for n, a in reg["agents"].items():
            running = cli_running(n, pids)
            if running:
                online_cli += 1
            prov_id = a.get("provider") or {"claude": "claude", "ollama": "ollama", "agy": "agy", "codex": "codex"}.get(a["kind"], "")
            prov = provider_config(prov_id) if prov_id else {}
            family = (hubquota.model_family(a.get("model"), prov.get("model_families") or {})
                      if prov.get("quota_by_model") else None)
            context = quota_context_for_agent(a, prov, prov_id)
            agy_cached = hubusage.agy_cached(cwd=hubconfig.tmp_dir()) if prov_id == "agy" else None
            st, label = status(n, n in pids, running, a["kind"], family, context, agy_cached)
            if n == boss:
                boss_running = bool(running)
                boss_status = st
                boss_status_label = label
            row = {"name": n, "st": st, "status_label": label, "boss": n == reg.get("boss"),
                   "kind": a.get("kind") or "", "model": a.get("model") or _t("默认"),
                   "switch_suspect": a.get("switch_suspect") or "",
                   "switch_unconfirmed": bool(a.get("switch_unconfirmed"))}
            if a.get("label"):
                row["label"] = a["label"]
            qi = hubquota.quota_info(_home() / "state", n, family=family, context=context)
            if qi.get("maybe_recovered"):
                rec = qi.get("usage_recovered") or {}
                label = _t("额度可能已恢复（来自 {}）", rec.get('source') or _t('额度信息'))
                row["status_label"] = label
                if st == "quota":
                    row["st"] = st = "idle"
                row["quota_maybe_recovered"] = True
                row["quota_usage_recovered"] = qi.get("usage_recovered")
            row["quota_reset_at"] = qi.get("reset_at")
            row["quota_auto_resume"] = hubquota.auto_resume_enabled(_home() / "state", n)
            row["quota_resume_skipped"] = qi.get("resume_skipped")
            if st == "quota":
                qs = {"name": n, "reset_at": qi.get("reset_at")}
                if a.get("label"):
                    qs["label"] = a["label"]
                quota_sessions.append(qs)
            # 模型不可用只给当前项目展开的会话算，避免所有项目每 2.5 秒多抓一遍屏幕
            if (with_agents and n in pids and running
                    and time.time() >= float(a.get("model_error_mute_until") or 0)):
                row["model_error"] = hubmodel.detect(screen(n, 500), n)
            else:
                row["model_error"] = ""
            agents.append(row)
        tasks = load(_home() / "tasks.json", {"items": []})["items"]
        counts = {s: 0 for s in (_t("待办"), _t("已分配"), _t("进行中"), _t("受阻"), _t("待验收"), _t("完成"))}
        for t in tasks:
            st = t.get("status", "待办")
            counts[st] = counts.get(st, 0) + 1
        last = ""
        lf = _home() / "log" / "messages.log"
        if lf.exists():
            lines = lf.read_text().splitlines()
            if lines:
                last = lines[-1]
        bf = backup_failure()
        online = sum(1 for a in agents if a["st"] != "off")
        quota = sum(1 for a in agents if a["st"] == "quota")
    return {"name": pname, "title": meta.get("title") or pname,
            "dir": pdir, "workdir": meta.get("workdir") or "",
            "status": meta.get("status", "active"),
            "pending": int(pending or 0), "deliverd": bool(deliverd),
            "statuses": [a["st"] for a in agents],
            "agents": agents if with_agents else [],
            "names": [{"name": a["name"], "label": a.get("label") or ""} for a in agents],  # 首页新建会话查重、起英文名用
            "boss": boss, "boss_label": boss_meta.get("label") or "",
            "boss_stopped": bool(boss_meta.get("stopped")),
            "boss_running": boss_running, "boss_status": boss_status,
            "boss_status_label": boss_status_label,
            "default_paused": bool(boss_meta.get("default_paused")),
            "manual_paused": bool(boss_meta.get("paused_by_user")),
            "online": online, "online_cli": online_cli, "agents_count": len(agents),
            "quota": quota, "quota_sessions": quota_sessions, "tasks": counts, "last": last, "backup_fail": bf}


_SIDEBAR_SCAN_CACHE = {"items": {}, "ver": 0}
_SIDEBAR_SCAN_LOCK = threading.Lock()  # 只串行化扫描，不挡作废
_SIDEBAR_CACHE_LOCK = threading.Lock()  # 只保护缓存字典和版本号，瞬间释放


def invalidate_sidebar_cache():
    with _SIDEBAR_CACHE_LOCK:
        _SIDEBAR_SCAN_CACHE["ver"] = int(_SIDEBAR_SCAN_CACHE.get("ver") or 0) + 1
        _SIDEBAR_SCAN_CACHE["items"].clear()


def _sidebar_payload_fresh():
    """左侧项目栏一次取完：项目状态圆点数据、待确认数、当前项目会话、归档。"""
    names = list(projects.active().keys()) if MULTI else []
    pending = pending_cached(ttl=3.0)
    counts = {}
    for it in pending:
        counts[it.get("project") or ""] = counts.get(it.get("project") or "", 0) + 1
    deliverd = deliverd_running()
    current = _project() or ""
    hq_meta = (projects.get("hq") or {}) if MULTI else {}
    hq = (_sidebar_project("hq", hq_meta, counts.get("hq", 0), deliverd)
          if MULTI and "hq" in projects.load()["projects"] else None)
    rows = []
    for pname in names:
        if pname == "hq":
            continue
        rows.append(_sidebar_project(pname, projects.get(pname) or {}, counts.get(pname, 0),
                                     deliverd, with_agents=(pname == current)))
    archived = []
    if MULTI:
        for pname, meta in projects.load()["projects"].items():
            if pname == "hq" or meta.get("status", "active") != "archived":
                continue
            archived.append({"name": pname, "title": meta.get("title") or pname,
                             "workdir": meta.get("workdir") or "", "current": pname == current})
    chief = chief_ui_info()
    return {"multi": MULTI, "project": current, "deliverd": deliverd,
            "platform": hubplat.platform_kind(), "tmux_session": _session(),
            "hq": hq, "projects": rows, "archived": archived,
            "chief": chief, "chief_hint": chief_hint_ui(chief),
            "user_unread": user_inbox_unread()}


def sidebar_payload(use_cache=False):
    if not use_cache:
        return _sidebar_payload_fresh()
    key = (_project() or "", bool(MULTI))
    with _SIDEBAR_CACHE_LOCK:
        now = time.time()
        ver = int(_SIDEBAR_SCAN_CACHE.get("ver") or 0)
        ent = _SIDEBAR_SCAN_CACHE["items"].get(key)
        if ent is not None and ent[0] == ver and now - float(ent[1]) < 1.0:
            return ent[2]
    with _SIDEBAR_SCAN_LOCK:
        with _SIDEBAR_CACHE_LOCK:
            now = time.time()
            ver = int(_SIDEBAR_SCAN_CACHE.get("ver") or 0)
            ent = _SIDEBAR_SCAN_CACHE["items"].get(key)
            if ent is not None and ent[0] == ver and now - float(ent[1]) < 1.0:
                return ent[2]
        data = _sidebar_payload_fresh()
        with _SIDEBAR_CACHE_LOCK:
            if int(_SIDEBAR_SCAN_CACHE.get("ver") or 0) == ver:
                _SIDEBAR_SCAN_CACHE["items"][key] = (ver, time.time(), data)
        return data


_SLASH_CACHE = {"ts": 0.0, "key": None, "items": [], "verified": {}}
_SLASH_NAME = re.compile(r"[A-Za-z0-9:_.-]{1,64}")


def _slash_custom(name, cwd, agent=None):
    """只读自定义命令/技能文件名（不读文件内容）。"""
    out = []

    def add(cmd, tag):
        if cmd and _SLASH_NAME.fullmatch(cmd[1:]) and cmd not in {x["cmd"] for x in out}:
            out.append({"cmd": cmd, "desc": _t("Claude 技能") if tag == "技能" else _t("自定义斜杠命令"),
                        "danger": None, "tag": tag})

    cfgdir = claude_config_dir_for_agent(agent)
    for base in (cfgdir / "commands", Path(cwd) / ".claude" / "commands"):
        try:
            for p in sorted(base.rglob("*.md")):
                rel = p.relative_to(base).with_suffix("")
                add("/" + ":".join(rel.parts), _t("自定义"))
        except (OSError, ValueError):
            pass
    for base in (cfgdir / "skills", Path(cwd) / ".claude" / "skills"):
        try:
            for p in sorted(base.iterdir()):
                if p.is_dir():
                    add("/" + p.name, _t("技能"))
        except OSError:
            pass
    return out


def slash_commands(name):
    """按会话厂商合并内置命令、自定义命令与技能；结果缓存 30 秒。"""
    reg = load(_home() / "agents.json", {"boss": None, "agents": {}})
    a = reg["agents"].get(name or "") or {}
    kind = a.get("kind") or ""
    cwd = str(_agent_cwd(name)) if name else ""
    key = (str(_project() or ""), str(name or ""), kind, cwd)
    now = time.time()
    with _SLASH_LOCK:
        if _SLASH_CACHE["key"] == key and now - float(_SLASH_CACHE["ts"] or 0) < 30:
            return _SLASH_CACHE["items"], _SLASH_CACHE["verified"]
    try:
        cfg = json.loads((CODEDIR / "providers.json").read_text())
    except (OSError, ValueError):
        cfg = {}
    table = cfg.get("slash_commands") or {}
    skey = "claude-shell" if kind in ("claude", "ollama") else kind
    items = [dict(x) for x in (table.get(skey) or []) if isinstance(x, dict) and x.get("cmd")]
    seen = {x["cmd"] for x in items}
    if kind in ("claude", "ollama"):
        for x in _slash_custom(name, cwd, a):
            if x["cmd"] not in seen:
                items.append(x); seen.add(x["cmd"])
    items = items[:300]
    verified = cfg.get("verified") or {}
    with _SLASH_LOCK:
        _SLASH_CACHE.update({"ts": now, "key": key, "items": items, "verified": verified})
    return items, verified


# ---------- 面板图片附件（1.1.9） ----------
MAX_IMAGE_BYTES = 10 * 1024 * 1024
_ATTACH_FILE_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}\.(?:png|jpg|gif|webp)$")
_COPY_FILE_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}-f(?:\.[a-z0-9]{1,10})?$")  # 文件副本带 -f
_ATTACH_PROJECT_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
_ATTACH_CLEAN = {"ts": 0.0, "root": ""}


def _image_ext(data):
    """只按文件头魔数判断类型；不看扩展名与 Content-Type。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def attachments_root():
    return Path(hubconfig.tmp_dir()).resolve() / "attachments"


def _attachment_project():
    name = (_project() if MULTI else "") or "hq"
    if not _ATTACH_PROJECT_RE.fullmatch(name or "") or name in (".", ".."):
        return "hq"
    return name


def _ensure_attach_dir(path):
    """创建/校验附件目录：拒绝符号链接和非目录，并收紧为 0700。"""
    try:
        st = path.lstat()
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        st = path.lstat()
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ValueError(_t("附件目录不能是符号链接或非目录"))
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def save_attachment(data, root=None, project=None, now=None):
    """保存图片附件，返回绝对路径；文件名/目录名完全由服务端生成，拒绝 symlink 逃逸。"""
    ext = _image_ext(data)
    if not ext:
        raise ValueError(_t("只支持 png/jpg/gif/webp 图片"))
    return _write_attachment(data, "." + ext, root, project, now)


# 找不到原文件时退回复制（1.4.2）。浏览器不给执行权限，所以扩展名和文件头两样都看：
# 文件头认得出改了名或没扩展名的程序和脚本；扩展名认得出没有文件头、双击就运行的那些。
MAX_COPY_BYTES = 20 * 1024 * 1024
RUNNABLE_EXTS = frozenset("""
app command tool terminal sh bash zsh csh fish workflow action scpt scptd applescript pkg mpkg dmg
exe msi msp bat cmd com scr pif cpl ps1 vbs vbe wsf wsh hta lnk reg msc appimage deb rpm run bin
jar desktop webloc inetloc fileloc url so dylib dll mobileconfig shortcut jnlp prefpane
""".split())
_RUNNABLE_MAGIC = (
    b"#!", b"MZ", b"\x7fELF",
    b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",  # Mach-O
    b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf",  # Mach-O 通用二进制（Java class 同头，一并拒绝）
    b"xar!",                      # 安装包
    b"FasdUAS",                   # 编译过的 AppleScript
    b"L\x00\x00\x00\x01\x14\x02\x00",  # Windows 快捷方式
    b"book\x00\x00\x00\x00mark",  # 访达替身
)


# 看不见、但类别不是空白/控制/格式/组合符号的填充字符
_BLANK_FILLERS = "\u115f\u1160\u3164\uffa0\u2800"


def _trailing_junk(c):
    """扩展名后面看不出来的东西：点、空白、控制字符、零宽字符。"""
    return (c == "." or c.isspace() or c in _BLANK_FILLERS
            or unicodedata.category(c) in ("Cc", "Cf", "Mn", "Me", "Zs", "Zl", "Zp"))


def _copy_ext(name):
    """原文件名的扩展名（小写）；尾部的点和看不见的字符去掉再看。"""
    base = str(name or "")
    end = len(base)
    while end and _trailing_junk(base[end - 1]):
        end -= 1
    base = base[:end]
    return base.rsplit(".", 1)[1].lower() if "." in base else ""


def is_runnable(name, data):
    return _copy_ext(name) in RUNNABLE_EXTS or data.startswith(_RUNNABLE_MAGIC)


def save_copy(data, name, root=None, project=None, now=None):
    """保存拖进来的文件副本（600，不带执行位）。只从原名取扩展名，副本名由服务端生成。"""
    ext = _copy_ext(name)
    suffix = "-f" + ("." + ext if re.fullmatch(r"[a-z0-9]{1,10}", ext) else "")
    return _write_attachment(data, suffix, root, project, now)


def _write_attachment(data, suffix, root, project, now):
    base = Path(root) if root is not None else attachments_root()
    pname = project if project is not None else _attachment_project()
    if not _ATTACH_PROJECT_RE.fullmatch(pname or "") or pname in (".", ".."):
        pname = "hq"
    _ensure_attach_dir(base)
    base_real = base.resolve()
    proj = base / pname
    _ensure_attach_dir(proj)
    proj_real = proj.resolve()
    if proj_real.parent != base_real:
        raise ValueError(_t("附件目录越界"))
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    for _ in range(20):
        path = proj / f"{stamp}-{secrets.token_hex(4)}{suffix}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(str(path), flags, 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            rp = path.resolve()
            if rp.parent != proj_real or base_real not in rp.parents:
                raise ValueError(_t("附件路径越界"))
            os.chmod(rp, 0o600)
        except Exception:
            try:
                if path.resolve().parent == proj_real:
                    path.unlink()
            except OSError:
                pass
            raise
        return rp
    raise OSError(_t("生成附件文件名失败"))


def cleanup_attachments(root=None, max_age=7 * 86400, now=None):
    """只删除 attachments/<项目>/ 下符合自己命名格式且超过 max_age 的文件。"""
    base = Path(root) if root is not None else attachments_root()
    if not base.is_dir():
        return 0
    cutoff = (time.time() if now is None else now) - max_age
    removed = 0
    try:
        projects_dirs = list(base.iterdir())
    except OSError:
        return 0
    for d in projects_dirs:
        try:
            if d.is_symlink() or not d.is_dir() or not _ATTACH_PROJECT_RE.fullmatch(d.name):
                continue
            files = list(d.iterdir())
        except OSError:
            continue
        for f in files:
            try:
                if (f.is_symlink() or not f.is_file()
                        or not (_ATTACH_FILE_RE.fullmatch(f.name) or _COPY_FILE_RE.fullmatch(f.name))):
                    continue
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError:
                continue
    return removed


def maybe_cleanup_attachments(now=None, force=False):
    """面板启动/每日一次顺手清理；只清自己生成的附件。"""
    root = str(attachments_root())
    now = time.time() if now is None else now
    with _ATTACH_LOCK:
        if not force and _ATTACH_CLEAN["root"] == root and now - float(_ATTACH_CLEAN["ts"] or 0) < 86400:
            return 0
        _ATTACH_CLEAN.update({"ts": now, "root": root})
        try:
            return cleanup_attachments(root, now=now)
        except OSError:
            return 0


def pick_project(q=None, d=None):
    """请求的项目名：?project= / POST body.project / 当前项目 / hq；旧模式返回 None。"""
    if not MULTI:
        return None
    name = (q.get("project") or [None])[0] if q else None
    if not name and d:
        name = d.get("project")
    return name or _project() or "hq"


def send_raw(name, text):
    # 网页发送也走收件箱队列：目标忙/等确认时排队，空闲时由投递器送达
    return sh(HUB, "send", name, text, panel=True)


KEYS = {"enter": "Enter", "esc": "Escape", "up": "Up", "down": "Down",
        "left": "Left", "right": "Right", "ctrlc": "C-c", "tab": "BTab"}


def known_agent(name):
    return valid_name(name) and name in load(_home() / "agents.json", {"agents": {}})["agents"]


_panel_pure_yes = hubstate.pure_yes


def _approval_screen(name):
    """给 press_pure_yes 的抓屏：可见屏幕完整时就是当前屏幕；看不到开头时用滚动历史拼出的完整框（每次都重读）。"""
    vis = screen(name, 0, fresh=True)
    if hubstate.dialog_choice(vis) != "partial":
        return vis
    disp, raw = hubstate.dialog_history(vis, screen(name, 3000, fresh=True))
    return raw or vis


def _panel_approve(name, seen=None, trust=True):
    """同会话的允许/自动代批排队，包住从读屏幕到按完键。"""
    with _session_locked(name):
        return _panel_approve_locked(name, seen=seen, trust=trust)


def _panel_approve_locked(name, seen=None, trust=True):
    """面板“允许”：在 ui 进程内（token 已校验）选纯 Yes 并发键，绕过 CLI 旁路。
    看不到开头时必须用户先“点一下看全”并把看到的完整内容作为 seen 传来；回车前重读屏幕，
    还是同一个完整框才按。"""
    if agent_exited(name):
        return _t("会话 {} 已退出，屏幕上的确认框是残留，没有替你按。", name)
    vis = screen(name, 0, fresh=True)
    if hubstate.dialog_choice(vis) == "partial":
        disp, raw = hubstate.dialog_history(vis, screen(name, 3000, fresh=True))
        if not raw:
            return _t("确认框的内容太长，屏幕上看不到开头，滚动历史里也拿不到完整命令，没有替你按。请放大窗口看全，或请在 ⌨ 按键里用上下键加回车")
        if not seen:
            return _t("确认框的内容太长，屏幕上看不到开头，没有替你按。请先点“点一下看全”看清完整命令，或请在 ⌨ 按键里用上下键加回车")
        if hubstate.dialog_id(seen) != hubstate.dialog_id(disp):
            return _t("确认框刚才变了，没有替你按回车。请看清现在的内容再点；还不行就请在 ⌨ 按键里用上下键加回车")
    now = _approval_screen(name)
    if hubstate.question_dialog(now):
        return hubstate.ASK_QUESTION_TIP
    if _ask_choice(now, name) == "unknown_top":  # 普通路径永远不放行没认出标题/codex/agy 的框
        changed = seen and hubstate.dialog_choice(now) == "ok" and hubstate.dialog_id(seen) != hubstate.dialog_id(hubstate.dialog_text(now))
        if changed:
            return _t("确认框刚才变了，没有替你按回车。请看清现在的内容再点；还不行就请在 ⌨ 按键里用上下键加回车")
        return _t("没认出这个确认框的标题，上面可能还有没显示的命令，没有替你按。请到终端看完整内容，再在 ⌨ 按键里用上下键加回车")
    seen = seen or hubstate.dialog_text(now)  # 按键前还是刚才核对过标题的这个框才按
    got = hubstate.press_pure_yes(
        lambda: _approval_screen(name), lambda k: tmux("send-keys", "-t", f"{_session()}:{name}", k),
        seen=seen, trust=trust)
    if got == "ok":
        return hubstate.Msg(_t("已代为确认 {}", name), "approved")
    if got == "no_yes":
        return _t("确认框里没有“只允许这一次”的选项，没有替你按。请在 ⌨ 按键里用上下键加回车")
    if got == "partial":
        return _t("确认框的内容太长，屏幕上看不到开头，没有替你按。请放大窗口看全，或请在 ⌨ 按键里用上下键加回车")
    if got == "moved":
        return _t("确认框刚才变了，没有替你按回车。请看清现在的内容再点；还不行就请在 ⌨ 按键里用上下键加回车")
    if got == "question":
        return hubstate.ASK_QUESTION_TIP
    text = screen(name, 0, fresh=True)
    hook = hubstate.read_state_file(_home() / "state", name) or {}
    if hubstate.unread_dialog(text) or (
            hook.get("state") == "ask" and not hubstate.idle_evidence(text) and not hubstate.running_without_dialog(text)):
        return _t("屏幕上有确认框，但面板认不出它的选项。请在 ⌨ 按键里用上下键加回车")
    return _t("屏幕上已没有确认框，状态已刷新")


def _panel_approve_raw(name, sig):
    """codex/agy 的 unknown_top 确认框：用户看过原始屏幕后手动允许；同会话串行。"""
    with _session_locked(name):
        return _panel_approve_raw_locked(name, sig)


def _raw_check_current(name, kind, sig):
    """原始屏幕允许前/每次复核共用的一套判断：能允许、签名对得上才返回文本。"""
    data = _raw_screen_capture(name, kind)
    if not data.get("capture_ok"):
        return None, data.get("reason") or _t("读取原始屏幕失败，没有替你按")
    if not data.get("can_allow"):
        return None, data.get("reason") or _t("当前屏幕拿不准，不能在这里允许；请到终端查看")
    if data.get("sig") != sig:
        return None, _t("屏幕刚才变了，请重新看")
    return data, ""


def _panel_approve_raw_locked(name, sig):
    reg = load(_home() / "agents.json", {"agents": {}})
    a = (reg.get("agents") or {}).get(name)
    if not a:
        return _t("没有会话 {}", name)
    kind = a.get("kind")
    if kind not in ("codex", "agy"):
        return _t("只有 codex、agy 的确认框可以看完原始屏幕后手动允许，没有替你按")
    sig = str(sig or "").strip()
    if not sig:
        return _t("没带屏幕签名，请重新看原始屏幕后再允许")
    if agent_exited(name):
        return _t("会话 {} 已退出，屏幕上的确认框是残留，没有替你按。", name)
    data, err = _raw_check_current(name, kind, sig)
    if data is None:
        return err
    text = data["text"]
    last_reason = [""]

    def _raw_checked():
        # 每次复核（移动光标后、按回车前）都用同一套判断重取原始屏幕；不通过返回空文本
        now, why = _raw_check_current(name, kind, sig)
        if now is None:
            last_reason[0] = why
            return ""
        last_reason[0] = ""
        return now["text"]

    got = hubstate.press_pure_yes(
        _raw_checked, lambda k: tmux("send-keys", "-t", f"{_session()}:{name}", k),
        seen=hubstate.dialog_text(text))
    if got == "ok":
        return hubstate.Msg(_t("已代为确认 {}", name), "approved")
    if got == "no_yes":
        return _t("确认框里没有“只允许这一次”的选项，没有替你按。请在 ⌨ 按键里用上下键加回车")
    return last_reason[0] or _t("屏幕刚才变了，请重新看")


def _action_unlocked(d):
    invalidate_pending_cache()
    act, n = d.get("act"), d.get("name", "")
    agent_acts = {"send", "key", "approve", "deny", "boss", "stop", "role",
                  "ignore_switch", "model_switch", "quota-auto-resume"}
    if ((act in agent_acts or (act == "up" and n)) and not known_agent(n)):
        return _t("没有会话 {}（可能已改名/删除）", n)
    if act == "send":
        return send_raw(n, d["text"])
    if act == "key":
        with _session_locked(n):
            tmux("send-keys", "-t", f"{_session()}:{n}", KEYS[d["key"]])
        return {"esc": _t("已按 Esc"), "enter": _t("已按回车"), "up": _t("已按 ↑"), "down": _t("已按 ↓"),
                "left": _t("已按 ←"), "right": _t("已按 →"),
                "ctrlc": _t("已中断"), "tab": _t("已切换模式")}.get(d.get("key"), "已发送按键")
    if act == "approve_raw":
        return _panel_approve_raw(n, d.get("raw_sig"))
    if act == "approve":
        return _panel_approve(n, seen=str(d.get("seen") or ""))
    if act == "deny":
        with _session_locked(n):
            if agent_exited(n):
                return _t("会话 {} 已退出，屏幕上的确认框是残留，没有代为拒绝。", n)
            tmux("send-keys", "-t", f"{_session()}:{n}", "Escape")
        return hubstate.Msg(_t("已拒绝"), "denied")
    if act == "up":
        # 单个会话“恢复”是用户显式启用；全部恢复不带 --force，不会拉起手动停用会话
        return sh(HUB, "up", *([n, "--force"] if n else ["--manual"]), timeout=60, panel=True)
    if act == "ensure-deliverd":
        return sh(HUB, "ensure-deliverd", timeout=30)
    if act == "iterm":
        if not hubplat.is_mac():
            return f"tmux attach -t {_session()}"
        out = sh(HUB, "attach", "--tabs")
        with _CLIENTS_LOCK:
            _CLIENTS_CACHE["ts"] = 0.0
            _CLIENTS_CACHE["sessions"] = None
        return out
    if act == "boss":
        return sh(HUB, "boss", n, panel=True)
    if act == "stop":
        return sh(HUB, "stop", n, timeout=20, panel=True)
    if act == "quota-auto-resume":
        enabled = bool(d.get("enabled"))
        if not hubquota.set_auto_resume(_home() / "state", n, enabled):
            return _t("当前会话没有额度恢复记录")
        return _t("已开启到点自动继续") if enabled else _t("已关闭到点自动继续")
    if act == "add":
        if str(_project() or "") == "hq":
            return _t("出错：大总管项目不能新建普通会话；请先选择或新建一个项目")
        name = d.get("name", "")
        if not valid_name(name):
            return _t("出错：名字只能用字母、数字、下划线、点、横线，1–32 个字符")
        if known_agent(name):
            return _t("出错：已有同名会话 {}", name)
        label = None
        if d.get("label") is not None and str(d.get("label")).strip() != "":
            label, err = normalize_label(d.get("label"))
            if err:
                return _t("出错：{}", err)
        if d.get("provider"):
            args = [HUB, "add", name, "--provider", d["provider"]]
        else:
            args = [HUB, "add", name, d["kind"]]
        for k in ("model", "cwd", "role"):
            if d.get(k):
                args += [f"--{k}", d[k]]
        if d.get("boss"):
            args.append("--boss")
        if d.get("mkdir"):
            args.append("--mkdir")
        out = sh(*args)
        if "已登记" not in out:
            return _t("出错：") + (out.strip() or _t("创建会话失败"))
        if label is not None:
            code, payload = set_label(name, label)
            if code != 200:
                return _t("出错：") + (payload.get("error") or _t("设置显示名失败"))
        try:
            up_out = sh(HUB, "up", name, timeout=60)
        except Exception as e:
            up_out = _t("启动失败：{}", e)
        up_text = str(up_out or "").strip()
        # 会话名本身可能含 fail/error：先去掉完整的名字再判断，不动别的词
        probe = re.sub(rf"(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_.-])", "", up_text)
        if (not up_text) or re.search(
                r"启动失败|跳过启动|需要登录|需要重新登录|无法启动|未启动|没有启动|失败|error|fail|timeout",
                probe, re.I):
            reason = up_text or _t("没有返回启动结果")
            return out + _t("\n会话已创建，但没启动起来：") + reason
        return _t("已创建 {}，已启动", label or name)
    if act == "setkey":
        # key 通过 stdin 传给 hub，落在钥匙串；网页前端不保存
        out = sh(HUB, "provider", "set-key", d["id"], "--stdin", inp=str(d.get("key", "")) + "\n")
        with _KEY_CACHE_LOCK:
            _key_cache.pop(str(d.get("id")), None)
        hubusage.clear_balance_cache()
        return out
    if act == "ptest":
        return sh(HUB, "provider", "test", d["id"], timeout=40)
    if act == "login":
        return sh(HUB, "login", str(d.get("id", "")), timeout=20)
    if act == "role":
        return sh(HUB, "role", n, *([str(d.get("role", ""))] if d.get("role") else []))
    if act == "connect_helper":
        pid = str(d.get("provider", ""))
        if provider_config(pid).get("kind") not in ("claude-shell",):
            return _t("该厂商暂不支持安全配置助手（请选 Claude/DeepSeek/Kimi/GLM/Qwen 等 Claude 外壳）")
        role = (_t("配置助手：用大白话帮用户接入厂商/选模型；需要 key 时运行 "
                "hub provider request-key <id>，等面板安全输入，绝不索要或打印 key。"))
        # 助手落在干净空目录：不加载项目 .claude/settings，也读不到工作区文件
        hd = (projects.ROOT if MULTI else _home()) / "helper-cwd"
        try:
            hd.mkdir(parents=True, exist_ok=True)
            os.chmod(hd, 0o700)
        except OSError:
            pass
        out = sh(HUB, "add", "setup-helper", "--provider", pid, "--role", role,
                 "--cwd", str(hd), timeout=60)
        out += "\n" + sh(HUB, "role", "setup-helper", role, "--helper")
        out += "\n" + sh(HUB, "up", "setup-helper", timeout=120)
        return out
    if act == "key_submit":
        nonce = str(d.get("nonce", "")); key_in = str(d.get("key", "")) + "\n"
        if MULTI:
            for nm in projects.active():
                with use_project(nm):
                    out = sh(HUB, "provider", "key-pending", timeout=10)
                    try:
                        pending = json.loads(out)
                    except ValueError:
                        pending = {}
                    if nonce and pending.get("nonce") == nonce:
                        out = sh(HUB, "provider", "key-submit", nonce, "--stdin", inp=key_in, timeout=30)
                        with _KEY_CACHE_LOCK:
                            _key_cache.clear()
                        hubusage.clear_balance_cache()
                        return out
            return _t("请求已过期")
        out = sh(HUB, "provider", "key-submit", nonce, "--stdin", inp=key_in, timeout=30)
        with _KEY_CACHE_LOCK:
            _key_cache.clear()
        hubusage.clear_balance_cache()
        return out
    if act == "ignore_switch":
        return sh(HUB, "model", n, "--ignore", timeout=20)
    if act == "model_switch":
        args = [HUB, "model", n]
        if d.get("provider"):
            args += ["--provider", str(d["provider"])]
        if d.get("model"):
            args += ["--model", str(d["model"])]
        return sh(*args, timeout=60)
    if act == "task_add":
        out = sh(HUB, "task", "add", d["title"], *(["--to", d["to"]] if d.get("to") else []),
                 *(["--model", d["suggest_model"]] if d.get("suggest_model") else []), panel=True)
        out_dir = (d.get("output_dir") or "").strip()
        if out_dir:
            m = re.search(r"#(\d+)", out)
            if m:
                out += "\n" + sh(HUB, "task", "output", m.group(1), out_dir, panel=True)
        return out
    if act == "inbox_cancel":
        nm = str(d.get("name") or "")
        if not valid_name(nm) or not known_agent(nm):
            return _t("出错：没有会话 {}", nm)
        ok, msg = inbox_cancel(nm, str(d.get("id") or ""))
        return msg if ok else _t("出错：") + msg
    if act == "user_inbox_read":
        eid = d.get("id")
        all_items = bool(d.get("all"))
        if not eid and not all_items:
            return _t("缺少消息 id")
        hit = user_inbox_mark_read(str(eid) if eid else None, all_items=all_items)
        if all_items:
            return _t("已标记已读 {} 条", hit)
        if not hit:
            return _t("没有这条未读消息")
        return _t("已标记已读")
    if act == "chief_pause":
        return sh(HUB, "chief", "pause", timeout=60, panel=True)
    if act == "chief_resume":
        return sh(HUB, "chief", "resume", timeout=120, panel=True)
    if act == "chief_hint_dismiss":
        try:
            with hubconfig.locked():
                cfg = hubconfig.load()
                cfg["chief_hint_dismissed"] = True
                hubconfig.save(cfg)
        except OSError:
            return _t("出错：保存设置失败：无法写入全局配置目录（可能没有权限，或当前沙箱只读）；设置没有保存。")
        return _t("已暂不提示")
    if act == "task_output":
        return sh(HUB, "task", "output", str(d["id"]), str(d.get("dir", "")), panel=True)
    if act in ("assign", "done", "block", "note"):
        if act == "assign" and not known_agent(d.get("to")):
            return _t("没有会话 {}（可能已改名/删除）", d.get('to'))
        extra = [d["to"]] if act == "assign" else [d.get("text", "")]
        return sh(HUB, "task", act, str(d["id"]), *extra, panel=True)
    if act == "handoff":
        # 把 from 名下所有未完成任务转给 to（额度用完一键转交）
        src, tgt = d.get("from", ""), d.get("to", "")
        if not known_agent(src) or not known_agent(tgt):
            return _t("没有会话 {}（可能已改名/删除）", src if not known_agent(src) else tgt)
        tasks = load(_home() / "tasks.json", {"items": []})["items"]
        ids = [t["id"] for t in tasks if t.get("owner") == src and t.get("status") != "完成"]
        if not ids:
            return _t("{} 名下没有未完成任务", src)
        outs = [sh(HUB, "task", "handoff", str(i), tgt, panel=True) for i in ids]
        bad = [o for o in outs if "出错" in o or "用法" in o or "无法" in o]
        return _t("已把 {} 个任务转给 {}", len(ids), tgt) + ("\n" + _join("\n", bad) if bad else "")
    if act == "setup":
        # 首次向导：按每个成员的真实结果返回成功/失败（看退出码，不靠猜成功文字）
        def _run_setup(args, inp=None, timeout=30, panel=False):
            try:
                return sh_rc(*args, inp=inp, timeout=timeout, panel=panel)
            except Exception as e:
                return 1, str(e)

        def _clean_reason(text, key=""):
            s = text or ""
            if key:
                s = s.replace(str(key), "***")
            keep = []
            for ln in s.splitlines():
                t = ln.strip()
                if not t or t.startswith("hub ") or "hub attach --tabs" in t:
                    continue
                keep.append(t)
            return (keep[0] if keep else (s.strip()[:200] or _t("操作失败")))

        results, created, failed = [], [], []
        for m in d.get("members") or []:
            if not isinstance(m, dict) or m.get("skip"):
                continue
            name = str(m.get("name") or "").strip()
            pid = str(m.get("provider") or "").strip()
            if not name or not pid:
                reason = _t("缺少名字或厂商")
                results.append({"name": name, "ok": False, "created": False, "reason": reason})
                failed.append({"name": name or _t("（未命名）"), "reason": reason})
                continue
            if not valid_name(name):
                reason = _t("名字不合法：{}（只能用字母、数字、下划线、点、横线，1–32 个字符）", name)
                results.append({"name": name, "ok": False, "created": False, "reason": reason})
                failed.append({"name": name, "reason": reason})
                continue
            key = str(m.get("key") or "")
            if key.strip():
                krc, kout = _run_setup([HUB, "provider", "set-key", pid, "--stdin"], inp=key + "\n", timeout=30)
                kfail = (krc != 0 or "保存失败" in kout or "没有读到 key" in kout or "没有 provider" in kout)
                if kfail:
                    reason = _clean_reason(kout, key)
                    results.append({"name": name, "ok": False, "created": False, "reason": reason})
                    failed.append({"name": name, "reason": reason})
                    continue
            args = [HUB, "add", name, "--provider", pid]
            for k in ("model", "role"):
                if m.get(k):
                    args += [f"--{k}", str(m[k])]
            if m.get("boss"):
                args.append("--boss")
            rc, out = _run_setup(args, timeout=30, panel=True)
            if rc != 0:
                reason = _clean_reason(out, key)
                results.append({"name": name, "ok": False, "created": False, "reason": reason})
                failed.append({"name": name, "reason": reason})
                continue
            created.append(name)
            results.append({"name": name, "ok": True, "created": True, "reason": ""})
        # hub up 对单个会话启动失败也返回 0，要逐行看每个会话的结果
        not_started = []
        if created:
            _urc, uout = _run_setup([HUB, "up", *created], timeout=180)
            for name in created:
                said = [ln.strip()[len(name) + 1:].strip() for ln in uout.splitlines()
                        if ln.strip().startswith(name + ":")]
                if any(x in ("新建会话", "恢复会话", "已在运行") for x in said):
                    continue
                reason = said[0] if said else _clean_reason(uout)
                not_started.append({"name": name, "reason": re.sub(r"^启动失败——", "", reason)})
        if not created and not failed:
            reason = _t("没有可创建的会话（可能都勾了跳过）")
            return {"ok": False, "created": [], "failed": [{"name": "", "reason": reason}],
                    "results": [], "not_started": [], "started": False}
        return {"ok": not failed and not not_started, "created": created, "failed": failed,
                "results": results, "not_started": not_started,
                "started": bool(created) and not not_started}
    if act == "project_new":
        args = [HUB, "project", "new", str(d.get("name", ""))]
        for k, flag in (("title", "title"), ("goal", "goal"), ("team", "team"),
                        ("boss_provider", "boss-provider"), ("boss_model", "boss-model"),
                        ("workdir", "workdir")):
            if d.get(k):
                args += [f"--{flag}", str(d[k])]
        if d.get("team_members"):
            args += ["--members-json", json.dumps(d["team_members"], ensure_ascii=False)]
        if d.get("mkdir"):
            args.append("--mkdir")
        with _projects_locked():
            return sh(*args, timeout=60)
    if act == "open_workdir":
        wd = (projects.get(str(d.get("name", ""))) or {}).get("workdir") or ""
        if not wd:
            return _t("这个项目没有登记工作目录")
        pth = Path(os.path.expanduser(wd))
        try:
            pth = pth.resolve()
        except OSError:
            return _t("工作目录无效：{}", pth)
        if not pth.is_dir():
            return _t("工作目录不存在：{}", pth)
        if _safe_cwd(str(pth)) is None or _sensitive(pth):
            return _platform_text(_t("该目录是系统/敏感目录，不在 Finder 打开"),
                                  _t("该目录是系统/敏感目录，不在文件管理器中打开"))
        if not hubplat.open_path(pth):
            return _t("出错：打不开文件夹，请自己打开：{}", pth)
        return _platform_text(_t("已在 Finder 打开 {}", pth), _t("已在文件管理器打开 {}", pth))
    if act == "reveal_path":
        return reveal_path(d.get("path", ""), n)
    if act == "open_file":
        return open_file(d.get("path", ""), n)
    if act == "project_archive":
        target = str(d.get("name", ""))
        if not valid_name(target):
            return _t("出错：项目名不对")
        with _project_action_locked(target), _projects_locked():  # 等这个项目正在启动的会话先完成
            return sh(HUB, "project", "archive", target)
    if act == "config_set":
        return sh(HUB, "config", "set", str(d.get("key", "")), str(d.get("value", "")), panel=True)
    return _t("未知操作")


# 不走项目动作锁的 POST 动作：
# - send/key/approve/deny：发消息或同会话按键，走会话锁/不写项目文件；
# - project_archive：要锁的是被归档的那个项目，不是当前项目，在动作里自己拿锁；
# - inbox_cancel/user_inbox_read/chief_hint_dismiss/config_set/quota-auto-resume/project_new：
#   各自已有文件锁（inbox、user_inbox、config、quota、projects）；
# - open_workdir/reveal_path/open_file：只读打开，不写项目状态。
_PROJECT_ACTION_EXEMPT = {
    "send", "key", "approve", "deny",
    "inbox_cancel", "user_inbox_read", "chief_hint_dismiss", "config_set",
    "quota-auto-resume", "project_new", "project_archive",
    "open_workdir", "reveal_path", "open_file",
}


def action(d):
    act = d.get("act") if isinstance(d, dict) else None
    try:
        if act in _PROJECT_ACTION_EXEMPT:
            return _action_unlocked(d)
        with _project_action_locked():
            return _action_unlocked(d)
    finally:
        invalidate_pending_cache()  # 动作期间的轮询可能又把旧的确认框存了回去


def _dumps(obj):
    """给前端的 JSON：双语的项旁边多一份 键_en。前端判断只用原来的键（中文）。"""
    return json.dumps(hubi18n.pairs(obj), ensure_ascii=False)


def panel_page():
    """首页带上英文对照表和设置里的语言（都不是秘密；口令仍然不进页面）。"""
    en = json.dumps(hubi18n.catalog(), ensure_ascii=False).replace("<", "\\u003c")  # 对照表里的 < 不能截断脚本
    cfg = os.environ.get("HUB_LANG") or hubconfig.load().get("lang")  # 和命令行同一顺序
    page = (CODEDIR / "ui.html").read_text()
    return page.replace("/*EN*/{}/*EN*/", en, 1).replace('/*LANG*/""/*LANG*/', json.dumps(cfg if cfg in ("zh", "en") else ""), 1)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json", code=200):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(b)

    def reply_json(self, obj, code=200):
        self.reply(_dumps(obj), code=code)

    def local_only(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self.send_error(403); return False
        return True

    def do_GET(self):
        started = time.perf_counter()
        _begin_request_cache()
        _UI_TLS.lock_wait = 0.0
        try:
            return self._do_GET()
        finally:
            _timing_log("GET", self.path, started)
            _UI_TLS.screens = None
            _UI_TLS.ps_cmds = None
            _UI_TLS.pane_pids = None
            _UI_TLS.pane_pids_all = False
            _UI_TLS.window_meta = None

    def _do_GET(self):
        if not self.local_only():
            return
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/":
            # 首页不嵌 token；应由 `hub web` 带 #token=… 打开，前端存入 sessionStorage
            self.reply(panel_page(), "text/html")
            return
        if not token_ok(self.headers.get("X-UI-Token")):
            self.send_error(403); return
        if u.path == "/api/queued":
            try:
                proj = pick_project(q)
                ctx = use_project(proj) if proj else nullcontext()
                with ctx:
                    agents = load(_home() / "agents.json", {"boss": None, "agents": {}})
                    name = (q.get("name") or [""])[0] or agents.get("boss") or ""
                    if not valid_name(name) or name not in (agents.get("agents") or {}):
                        self.reply_json({"error": _t("没有会话 {}", name), "project": proj or "",
                                         "name": name, "count": 0, "items": []}, 404)
                        return
                    self.reply(_dumps(queued_payload(name)))
            except KeyError:
                self.reply_json({"error": _t("没有项目"), "count": 0, "items": []}, 404)
            return
        maybe_cleanup_attachments()
        proj = pick_project(q)
        try:
            ctx = use_project(proj) if proj else nullcontext()
            with ctx:
                if u.path == "/api/state":
                    self.reply(_dumps(state(
                        refresh_agy_usage=q.get("refresh_agy_usage") == ["1"],
                        poll_agy_usage=should_poll_agy_usage(q))))
                elif u.path == "/api/pending":
                    self.reply(_dumps({"items": pending_cached()}))
                elif u.path == "/api/screen":
                    nm = q["name"][0]
                    if q.get("only") == ["suggest"]:  # 总管页只要灰字，不抓整屏
                        self.reply(_dumps({"suggest": suggestion(nm)}))
                    else:
                        self.reply(_dumps({"text": screen(nm), "suggest": suggestion(nm)}))
                elif u.path == "/api/ask_full":
                    nm = (q.get("name") or [""])[0]
                    if not valid_name(nm) or not known_agent(nm):
                        self.reply_json({"ok": False, "text": "", "choice": "", "sig": "",
                                         "reason": _t("没有会话 {}", nm)}, 404)
                    else:
                        self.reply(_dumps(ask_full_payload(nm)))
                elif u.path == "/api/raw_ask":
                    nm = (q.get("name") or [""])[0]
                    if not valid_name(nm) or not known_agent(nm):
                        self.reply_json(dict(raw_ask_payload(nm), ok=False, reason=_t("没有会话 {}", nm)), 404)
                    else:
                        self.reply(_dumps(raw_ask_payload(nm)))
                elif u.path == "/api/models":
                    self.reply(_dumps(models()))
                elif u.path == "/api/agy-models":
                    self.reply(_dumps(agy_models(force=q.get("refresh") == ["1"])))
                elif u.path == "/api/providers":
                    out = sh(HUB, "provider", "ls", "--json", timeout=20).strip()
                    self.reply(out if out.startswith("[") else _dumps({"error": out or _t("无法读取 providers")}))
                elif u.path == "/api/env":
                    self.reply(_dumps(check_env()))
                elif u.path == "/api/teams":
                    self.reply(_dumps(load_teams()))
                elif u.path == "/api/conversation":
                    self.reply(_dumps(conversation((q.get("name") or [""])[0],
                                                    parse_limit((q.get("limit") or ["40"])[0], cap=CONV_MAX))))
                elif u.path == "/api/browse":
                    self.reply(_dumps(browse_dirs((q.get("path") or [None])[0])))
                elif u.path == "/api/quickconnect":
                    out = sh(HUB, "detect", timeout=20).strip()
                    self.reply(out if out.startswith("{") else _dumps({"items": [], "error": out}))
                elif u.path == "/api/key_request":
                    self.reply(_dumps(key_request_poll_ui()))
                elif u.path == "/api/user_inbox":
                    self.reply(_dumps(user_inbox_payload()))
                elif u.path == "/api/config":
                    cfg = hubconfig.load()
                    self.reply(_dumps({"config": cfg, "version": app_version(),
                                           "backup_ok": not bool(backup_failure()),
                                           "backup_dir": cfg.get("backup_dir") or "",
                                           "browsers": hubplat.installed_browsers(),
                                           "supported_browsers": list(hubplat.SUPPORTED_BROWSERS)}))
                elif u.path == "/api/projects":
                    self.reply(_dumps(projects_payload(use_cache=True)))
                elif u.path == "/api/sidebar":
                    self.reply(_dumps(sidebar_payload(use_cache=True)))
                elif u.path == "/api/slash":
                    nm = (q.get("name") or [""])[0]
                    items, verified = slash_commands(nm)
                    self.reply(_dumps({"items": items, "verified": verified}))
                elif u.path == "/api/task_diff":
                    self.reply(_dumps(task_diff((q.get("id") or [""])[0])))
                elif u.path == "/api/path_info":
                    self.reply(_dumps(path_info((q.get("path") or [""])[0], (q.get("name") or [""])[0])))
                elif u.path == "/api/find_file":
                    self.reply(_dumps(find_dropped_file((q.get("name") or [""])[0], (q.get("size") or [""])[0],
                                                        (q.get("mtime") or [""])[0],
                                                        (q.get("dir") or [""])[0] == "1")))
                elif u.path == "/api/file":
                    self.reply(_dumps(read_file((q.get("path") or [""])[0], (q.get("as") or [None])[0],
                                                    (q.get("task") or [None])[0])))
                else:
                    self.send_error(404)
        except KeyError:
            self.send_error(404)

    def do_POST(self):
        started = time.perf_counter()
        _begin_request_cache()
        _UI_TLS.lock_wait = 0.0
        try:
            return self._do_POST()
        finally:
            _timing_log("POST", self.path, started)
            _UI_TLS.screens = None
            _UI_TLS.ps_cmds = None
            _UI_TLS.pane_pids = None
            _UI_TLS.pane_pids_all = False
            _UI_TLS.window_meta = None

    def _do_POST(self):
        if not self.local_only():
            return
        u = urlparse(self.path)
        if u.path not in ("/api/act", "/api/upload", "/api/upload_file", "/api/label"):
            self.send_error(404); return
        if not token_ok(self.headers.get("X-UI-Token")):
            self.send_error(403); return
        origin = self.headers.get("Origin", "")
        # 必须是本站 Origin（缺失一律拒绝），防跨站/本机其它页面借浏览器发起
        if not origin or not re.match(r"https?://(127\.0\.0\.1|localhost)(:\d+)?$", origin):
            self.send_error(403); return
        if u.path == "/api/upload":
            return self._handle_upload(parse_qs(u.query))
        if u.path == "/api/upload_file":
            return self._handle_upload_file(parse_qs(u.query))
        try:
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}"
            d = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            self.send_error(400); return
        if u.path == "/api/label":
            try:
                if not isinstance(d, dict):
                    raise ValueError("body must be object")
                proj = pick_project(parse_qs(u.query), d)
                ctx = use_project(proj) if proj else nullcontext()
                with ctx:
                    code, payload = set_label(d.get("name", ""), d.get("label", ""))
            except ValueError:
                code, payload = 400, {"ok": False, "error": _t("请求格式不对")}
            except KeyError:
                code, payload = 404, {"ok": False, "error": _t("没有项目 {}", d.get('project'))}
            except Exception as e:
                code, payload = 500, {"ok": False, "error": _t("改名失败：{}", e)}
            invalidate_sidebar_cache()
            return self.reply_json(payload, code)
        ok = True
        try:
            proj = pick_project(None, d)
            ctx = use_project(proj) if proj else nullcontext()
            with ctx:
                msg = action(d)
            if isinstance(msg, dict) and "ok" in msg:
                ok = bool(msg.get("ok"))
            elif (isinstance(d, dict) and isinstance(msg, str)
                    and ((d.get("act") in ("add", "inbox_cancel") and msg.startswith("出错："))
                         or (d.get("act") in ("config_set", "chief_hint_dismiss")
                             and (msg.startswith("出错：") or "保存设置失败" in msg)))):
                ok = False
        except KeyError:
            msg = _t("没有项目 {}", d.get('project'))
            ok = False
        except Exception as e:
            msg = _t("出错：{}", e)
            ok = False
        invalidate_sidebar_cache()
        # code 是不随语言变的结果代号；没有代号的动作是空串，前端不能当成功
        self.reply(_dumps({"msg": msg, "ok": ok, "code": getattr(msg, "code", "")}))

    def _handle_upload_file(self, q):
        """找不到原文件时的副本上传：?name= 原文件名，正文是原始内容。可以是空文件。"""
        def refuse(code, msg, reason):
            self.close_connection = True
            return self.reply_json({"ok": False, "error": msg, "reason": reason}, code)

        try:
            length = int(self.headers.get("Content-Length", "") or "")
        except ValueError:
            length = -1
        if length < 0:
            return refuse(400, _t("空文件或缺少 Content-Length"), "bad_request")
        if length > MAX_COPY_BYTES:
            return refuse(413, _platform_text(
                _t("超过 20MB，没有复制。在访达里选中它按 Option+Command+C 拷贝路径，再粘贴"),
                _t("超过 20MB，没有复制。请拷贝它的路径再粘贴")), "too_big")
        name = (q.get("name") or [""])[0]
        proj = None
        try:
            proj = pick_project(q)
            ctx = use_project(proj) if proj else nullcontext()
            with ctx:
                data = bytearray()
                while len(data) < length:
                    chunk = self.rfile.read(min(65536, length - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                if len(data) != length:
                    return refuse(400, _t("上传内容不完整"), "bad_request")
                data = bytes(data)
                if is_runnable(name, data):
                    return refuse(415, _platform_text(
                        _t("可执行文件和脚本不复制。在访达里选中它按 Option+Command+C 拷贝路径，再粘贴"),
                        _t("可执行文件和脚本不复制。请拷贝它的路径再粘贴")), "runnable")
                maybe_cleanup_attachments()
                path = save_copy(data, name)
                self.reply_json({"ok": True, "path": str(path), "name": path.name, "size": len(data), "copy": True})
        except KeyError:
            refuse(404, _t("没有项目 {}", proj), "bad_request")
        except ValueError as e:
            refuse(400, str(e), "failed")
        except Exception as e:
            refuse(500, _t("上传失败：{}", e), "failed")

    def _handle_upload(self, q):
        """原始二进制 + 面板口令；流式计数，魔数定类型，服务端生成文件名。"""
        try:
            length = int(self.headers.get("Content-Length", "") or "")
        except ValueError:
            length = -1
        if length <= 0:
            return self.reply_json({"ok": False, "error": _t("空文件或缺少 Content-Length")}, 400)
        if length > MAX_IMAGE_BYTES:
            self.close_connection = True
            return self.reply_json({"ok": False, "error": _t("图片不能超过 10MB")}, 413)
        try:
            proj = pick_project(q)
            ctx = use_project(proj) if proj else nullcontext()
            with ctx:
                data = bytearray()
                while len(data) < length:
                    chunk = self.rfile.read(min(65536, length - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > MAX_IMAGE_BYTES:
                        self.close_connection = True
                        return self.reply_json({"ok": False, "error": _t("图片不能超过 10MB")}, 413)
                if len(data) != length:
                    return self.reply_json({"ok": False, "error": _t("上传内容不完整")}, 400)
                if not _image_ext(bytes(data)):
                    return self.reply_json({"ok": False, "error": _t("只支持 png/jpg/gif/webp 图片（SVG 不收）")}, 415)
                maybe_cleanup_attachments()
                path = save_attachment(bytes(data))
                self.reply_json({"ok": True, "path": str(path), "name": path.name, "size": len(data)})
        except KeyError:
            self.reply_json({"ok": False, "error": _t("没有项目 {}", proj)}, 404)
        except ValueError as e:
            self.reply_json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            self.reply_json({"ok": False, "error": _t("上传失败：{}", e)}, 500)


if __name__ == "__main__":
    token()  # 只有真正启动面板时才生成/读取 token
    maybe_cleanup_attachments()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(_t("hub 界面：http://127.0.0.1:{}", PORT), flush=True)
    srv.serve_forever()
