"""全局设置 <安装目录>/config.json（所有项目共用）。

字段：tmp_dir（会话临时目录）、backup_dir（备份裸仓库目录）、backup_interval_min（备份间隔分钟）、
browser（打开面板用的浏览器名，空或 default 表示系统默认）。
首次运行：当前账号真实的安装目录用系统临时目录、备份默认关闭（要备份请设置 backup_dir）；
隔离/自定义安装目录、改过的 HOME、指到别处的 HUB_HOME 默认落在 <ROOT>/tmp 与 <ROOT>/backup，避免污染真实备份。
"""
import fcntl
import importlib.util
import json
import os
import pwd
import tempfile
import threading
import time
from contextlib import contextmanager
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
_t, _join = hubi18n.t, hubi18n.join


def _load_hubroot():
    # 按文件位置加载：测试和 hub 都是这样加载本模块的，不能指望 sys.path
    spec = importlib.util.spec_from_file_location("hubroot", Path(__file__).resolve().parent / "hubroot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hubroot = _load_hubroot()
ROOT = hubroot.find_root()
CONFIG = ROOT / "config.json"
_CACHE_TTL = 60.0
_WRITE_CACHE = {}
_TMP_CACHE = {}
_PANEL_CACHE = {}
_LOCAL_LOCK = threading.RLock()
_CACHE_LOCK = threading.RLock()
_LOCK_DEPTH = threading.local()


def lock_path():
    return ROOT / ".config.lock"


@contextmanager
def locked():
    """全局 config.json 的读改写锁：同进程线程 RLock + 跨进程 flock（hub 与面板共用同一把锁）。

    锁里只允许读/写 config.json 与清内存缓存；不得启动子进程、tmux 或抓屏。
    同线程嵌套由 _LOCK_DEPTH 计数，不会对同一个 flock 再开一次 fd 造成自锁。
    """
    with _LOCAL_LOCK:
        depth = int(getattr(_LOCK_DEPTH, "n", 0) or 0)
        f = None
        if depth == 0:
            ROOT.mkdir(parents=True, exist_ok=True)
            f = open(lock_path(), "a+")
            fcntl.flock(f, fcntl.LOCK_EX)
        _LOCK_DEPTH.n = depth + 1
        try:
            yield
        finally:
            _LOCK_DEPTH.n = depth
            if depth == 0 and f is not None:
                try:
                    fcntl.flock(f, fcntl.LOCK_UN)
                finally:
                    f.close()


def _cache_clear():
    with _CACHE_LOCK:
        _WRITE_CACHE.clear()
        _TMP_CACHE.clear()
        _PANEL_CACHE.clear()


def _real(path):
    return os.path.realpath(os.path.expanduser(str(path)))


def _account_home():
    """系统账号登记的主目录；不看环境变量 HOME，隔离测试常常改 HOME。"""
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        return ""


def _isolated_base():
    """不是用户真实的安装目录时，返回默认数据该落的目录；是真实安装返回 None。"""
    root = _real(ROOT)
    account = _account_home()
    if not account or root != _real(hubroot.default_root(account)):
        return Path(root)
    hub_home = os.environ.get("HUB_HOME")
    if hub_home:
        hh = _real(hub_home)
        if hh != root and not hh.startswith(root + os.sep):
            return Path(hh)
    return None


def foreign_tmux(socket=""):
    """测试或隔离环境要动默认 tmux 里正在用的会话时，返回拒绝的原因；可以动就返回空。

    默认 socket 上是用户真实安装的会话。别处的安装只有在账号下没有真实安装时才能用它。"""
    if socket or _isolated_base() is None:
        return ""
    real = hubroot.default_root(_account_home() or "/nonexistent")
    if not (real / "projects.json").exists():
        return ""
    return (_t("已拒绝：这份环境（{}）不是正在用的 {}，不能操作默认 tmux 里的会话。"
            "请先设置 HUB_TMUX_SOCKET，用单独的 tmux；如果那份旧安装不用了，把它的目录改名或移走",
              _isolated_base(), real))


def defaults():
    install_root = _real(hubroot.default_root())
    root = _real(ROOT)
    iso = _isolated_base()
    if iso is None:
        d = {"tmp_dir": tempfile.gettempdir() or "/tmp", "backup_dir": ""}
    else:
        # 隔离/自定义根：所有默认数据都留在隔离目录内，绝不碰真实备份
        d = {"tmp_dir": str(iso / "tmp"), "backup_dir": str(iso / "backup")}
    d.update({
        "backup_interval_min": 5,
        "watchdog": True,
        "watchdog_interval_min": 10,
        "watchdog_task_stale_min": 30,
        "watchdog_recover_boss": root == install_root,
        "report_silence_min": 60,
        "notify": True,
        "notify_muted_projects": [],
        "quota_auto_resume": True,
        "chief_hint_dismissed": False,
        "agy_inline_model_switch": False,
        "approve_on_behalf": True,
        "auto_accept_workdir": True,
        "lang": "",  # 空 = 命令行跟随系统、面板跟随浏览器；zh / en
        "browser": "",
        "auto_approve_low_risk": False,
        "usage_thresholds": {"ok": 60, "warn": 20},
        "approve_rules": {
            "allow_prefixes": [],
            "deny_prefixes": [],
            # 凭据相关命令一律拒绝：即使重定向到临时目录也不能判 allow
            "deny_patterns": ["rm -rf", "\\bsudo\\b", "curl[^|]*\\|", "\\bgit push\\b",
                              "\\bsecurity\\b", "find-generic-password", "dump-keychain",
                              "\\bsecret-tool\\b", "\\bkeyrings?\\b",
                              "ANTHROPIC_AUTH_TOKEN"],
        },
    })
    # 测试/隔离环境可用环境变量覆盖默认值；
    # 已在 config.json 里显式写的值仍然优先（load 在其后合并）。
    if "HUB_BACKUP_DIR" in os.environ:
        d["backup_dir"] = os.environ.get("HUB_BACKUP_DIR") or ""
    if "HUB_TMP_DIR" in os.environ:
        d["tmp_dir"] = os.environ.get("HUB_TMP_DIR") or ""
    return d


def _missing_lang(raw):
    """设置里没有语言这一项时：1.4.0 以前装的都是中文，升级后保持中文，要换在设置里改。
    设置文件写坏了就不猜，跟随系统。"""
    if raw is None and CONFIG.exists():
        return ""
    return "zh" if isinstance(raw, dict) or (ROOT / "projects.json").exists() else ""


def load():
    d = defaults()
    raw = _read_raw()
    d.update(raw or {})
    if "lang" not in (raw or {}):
        d["lang"] = _missing_lang(raw)
    return d


def _write(cfg):
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    os.replace(tmp, CONFIG)
    _cache_clear()


def save(cfg):
    """写配置。原文件写坏了先留 0600 备份；返回备份路径（没留备份返回 None）。"""
    kept = None
    with locked():
        if CONFIG.exists() and _read_raw() is None:  # 原文件写坏了：留一份，用户还能找回里面的设置
            stamp = time.strftime("%Y%m%d-%H%M%S")
            keep = CONFIG.with_name(f"config.json.bad-{stamp}")
            n = 1
            while keep.exists():
                keep = CONFIG.with_name(f"config.json.bad-{stamp}-{n}")
                n += 1
            raw = CONFIG.read_bytes()
            fd = os.open(str(keep), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            kept = keep
        _write(cfg)
    return kept


def _read_raw():
    try:
        d = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _bad_reason():
    """CONFIG 存在但读不了时返回原因；文件正常或不存在返回空串。"""
    if not CONFIG.exists():
        return ""
    try:
        raw = json.loads(CONFIG.read_text())
    except OSError as ex:
        return _t("读不了（{}）", ex.strerror or ex)
    except (ValueError, UnicodeError) as ex:
        return _t("不是有效的 JSON（{}）", ex)
    if not isinstance(raw, dict):
        return _t("内容不是 JSON 对象（设置应是一组“名称: 值”）")
    return ""


def bad_file_info():
    reason = _bad_reason()
    return {"path": str(CONFIG), "reason": reason} if reason else None


def config_warning():
    """设置文件写坏时给用户的大白话说明：现在用默认设置，以及怎么恢复。"""
    info = bad_file_info()
    if not info:
        return ""
    return (_t("设置文件读不了：{}（{}）。现在用的是默认设置。"
            "恢复办法：把文件内容修回正确的 JSON 后重新保存；或者运行 hub config set <设置项> <值>"
            "（或在面板设置里保存），保存前会把坏文件备份为 config.json.bad-时间，原来的设置可从备份里找回。",
              info['path'], info['reason']))


def _complete(raw):
    """配置里默认键都在就算齐全；缺键才需要补写。"""
    return isinstance(raw, dict) and all(k in raw for k in defaults())


def ensure():
    """先无锁读：配置齐全直接返回，不碰锁也不写文件；确实要写才加锁并锁内重读。

    文件在但读不了或写坏了：绝不能用默认值盖掉，那会丢掉用户的设置，还会放宽权限。
    """
    raw = _read_raw()
    if _complete(raw) or (raw is None and CONFIG.exists()):
        return load()
    try:
        with locked():
            raw = _read_raw()
            if not _complete(raw) and not (raw is None and CONFIG.exists()):
                cfg = defaults()
                if isinstance(raw, dict):
                    cfg.update(raw)
                if "lang" not in (raw or {}):  # 全新安装：记下系统语言，命令行、面板和会话从此一致
                    cfg["lang"] = _missing_lang(raw) or hubi18n.system_lang()
                _write(cfg)
    except OSError:
        # 只读全局目录/沙箱：读命令和任务命令继续用 load 的默认值，不崩。
        pass
    return load()


def writable_dir(path):
    """目录存在且真的能写（不只 os.access；launchd 对外接盘会 PermissionError）。"""
    key = str(path)
    now = time.monotonic()
    with _CACHE_LOCK:
        ent = _WRITE_CACHE.get(key)
    if ent and now - ent[0] < _CACHE_TTL:
        return ent[1]
    try:
        p = Path(path)
        ok = False
        if p.is_dir():
            with tempfile.NamedTemporaryFile(dir=str(p), prefix=".hub-write-", delete=True):
                pass
            ok = True
    except (OSError, PermissionError):
        ok = False
    with _CACHE_LOCK:
        _WRITE_CACHE[key] = (now, ok)
    return ok


def tmp_dir():
    """可用于会话的临时目录：不存在/不可写（比如外接盘权限）就退回系统临时目录。"""
    raw = load().get("tmp_dir") or ""
    now = time.monotonic()
    with _CACHE_LOCK:
        ent = _TMP_CACHE.get(raw)
    if ent and now - ent[0] < _CACHE_TTL:
        return ent[1]
    d = Path(raw)
    try:
        res = str(d) if d and writable_dir(d) else (tempfile.gettempdir() or "/tmp")
    except OSError:
        res = tempfile.gettempdir() or "/tmp"
    with _CACHE_LOCK:
        _TMP_CACHE[raw] = (now, res)
    return res


def backup_root():
    """备份根目录（可能没插盘或不可写）。返回 (路径|None, 是否可用)。"""
    b = load().get("backup_dir") or ""
    if not b:
        return None, False
    p = Path(b)
    try:
        return p, writable_dir(p)
    except OSError:
        return p, False


def panel_warning():
    """面板进程自己写不了会话临时目录时的一句话提示。

    备份状态不在这里判断：备份由 tmux 里的 _saver 实际执行，面板进程可能因 macOS
    隐私限制写不了外接盘，误报会吓到用户。备份只看项目 state/backup.json 的失败标记。
    """
    raw = load().get("tmp_dir") or ""
    if not raw:
        return ""
    now = time.monotonic()
    with _CACHE_LOCK:
        ent = _PANEL_CACHE.get(raw)
    if ent and now - ent[0] < _CACHE_TTL:
        return ent[1]
    try:
        warn = "" if writable_dir(Path(raw)) else _t("从面板新开的会话临时文件放本机")
    except OSError:
        warn = _t("从面板新开的会话临时文件放本机")
    with _CACHE_LOCK:
        _PANEL_CACHE[raw] = (now, warn)
    return warn


def storage_warning():
    """面板/doctor 用的大白话提示：配置的外接盘目录存在但后台写不了。"""
    cfg = load()
    bad = []
    for key in ("tmp_dir", "backup_dir"):
        raw = cfg.get(key) or ""
        if not raw:
            continue
        p = Path(raw)
        try:
            if p.is_dir() and not writable_dir(p):
                bad.append(str(p))
        except OSError:
            bad.append(str(p))
    if not bad:
        return ""
    return (_t("后台服务读不了外接盘（") + _join("、", bad) +
            _t("）。请到 系统设置→隐私与安全→完全磁盘访问 给 python/终端授权，或把目录换到本机。"))
