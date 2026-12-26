"""跨平台小模块：系统密钥库、系统通知、打开文件/网址、大小写比较、系统目录、Linux 临时 env 目录。

Mac 上的命令参数保持原样；Linux 用 secret-tool / notify-send / xdg-open；
WSL 里用 wslview / rundll32.exe 打开网址，wslpath + explorer.exe 打开文件夹和显示文件。
"""
import hashlib
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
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
SECRET_TIMEOUT = 10
OPEN_WAIT = 3  # Linux 打开网址/文件夹：等几秒看有没有报错
SECRET_STORE_TIMEOUT = 60  # 存的时候系统可能弹窗要解锁，给人留时间
WSL_OSRELEASE = "/proc/sys/kernel/osrelease"
WSL_WINDOWS_DIR = "/mnt/c/Windows/System32"
WSL_OPEN_TIMEOUT = 15
_WSL_CACHE = None
TITLE = "tmuxhub"
_MNT_DRIVE = re.compile(r"^/mnt/[A-Za-z](?:/|$)")
_SYSTEM_DIRS_MAC = {"/", "/etc", "/System", "/usr", "/bin", "/sbin", "/var", "/private",
                    "/Applications", "/Library"}
_SYSTEM_DIRS_LINUX = _SYSTEM_DIRS_MAC | {"/proc", "/sys", "/dev", "/boot", "/root", "/lib"}


def is_mac():
    return sys.platform == "darwin"


def platform_kind():
    """给面板/文案用的平台名：mac 或 linux（判断 Mac 只在 is_mac 这一处）。"""
    return "mac" if is_mac() else "linux"


def _read_osrelease():
    try:
        return Path(WSL_OSRELEASE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def is_wsl():
    """是否在 WSL 里：看 /proc/sys/kernel/osrelease 有没有 microsoft；读不到当不是，结果只读一次并记住。"""
    global _WSL_CACHE
    if _WSL_CACHE is None:
        _WSL_CACHE = "microsoft" in _read_osrelease().lower()
    return bool(_WSL_CACHE)


# ---------- 系统密钥库 ----------
def _secret_tool_missing_msg():
    return (_t("没有安装 secret-tool；请先安装 libsecret 工具（Ubuntu: sudo apt install libsecret-tools，"
            "Fedora: sudo dnf install libsecret）"))


def _secret_tool_locked_msg():
    return (_t("系统密钥库还没有建好或没有解锁（没有图形桌面的 Linux、WSL 默认就是这样），这次没有保存 Key。"
            "请先登录桌面并解锁密钥库再试；没有桌面的机器请用已登录的 Claude 或本机 ollama"))


def secret_get(account, service="agenthub"):
    """从系统密钥库读 key；没有/失败返回 None。"""
    if is_mac():
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", str(service),
                                "-a", str(account), "-w"],
                               capture_output=True, text=True)  # 不设超时：系统可能正弹窗等人点“允许”
        except OSError:
            return None
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    exe = shutil.which("secret-tool")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "lookup", "service", str(service), "account", str(account)],
                           capture_output=True, text=True, timeout=SECRET_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def secret_set(account, key, service="agenthub"):
    """把 key 存进系统密钥库；从 stdin 给，argv 里绝不出现 key。返回 (ok, msg)。"""
    if is_mac():
        cmd = (f"add-generic-password -U -s {shlex.quote(str(service))} "
               f"-a {shlex.quote(str(account))} -w {shlex.quote(str(key))}\n")
        try:
            r = subprocess.run(["security", "-i"], input=cmd, capture_output=True, text=True)
        except OSError as e:
            return False, str(e)
        return r.returncode == 0, (r.stderr or r.stdout).strip()
    exe = shutil.which("secret-tool")
    if not exe:
        return False, _secret_tool_missing_msg()
    args = [exe, "store", "--label=tmuxhub API key", "service", str(service), "account", str(account)]
    try:
        r = subprocess.run(args, input=str(key), capture_output=True, text=True, timeout=SECRET_STORE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, _t("保存到系统密钥库超时，请稍后再试")
    except OSError as e:
        return False, _t("无法打开系统密钥库：{}", e.strerror or e)
    if r.returncode == 0:
        return True, ""
    detail = (r.stderr or r.stdout or "").strip()
    low = detail.lower()
    if any(x in low for x in ("locked", "unlock", "cannot autolaunch", "d-bus", "dbus", "prompt",
                              "org/freedesktop/secrets", "org.freedesktop.secrets")):
        return False, _secret_tool_locked_msg()
    return False, _t("保存失败：{}", detail[:200] or _t('secret-tool 返回失败'))


# ---------- 系统通知 ----------
def notify_available():
    return bool(shutil.which("osascript" if is_mac() else "notify-send"))


def notify_send(text):
    """发系统通知；没有命令/失败静默返回 False（Mac 仍用 osascript）。"""
    if is_mac():
        exe = shutil.which("osascript")
        if not exe:
            return False
        body = str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        script = f'display notification "{body}" with title "{TITLE}"'
        try:
            subprocess.run([exe, "-e", script], capture_output=True, text=True, timeout=10)
            return True
        except (OSError, subprocess.TimeoutExpired):
            return False
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        subprocess.run([exe, TITLE, str(text).replace("\n", " ")], capture_output=True, text=True, timeout=10)
        return True
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------- 打开文件 / 网址 ----------
def _wsl_exe_candidates(name):
    """WSL 里找 Windows/互操作命令：先 PATH，再 System32（rundll32.exe）和它的上级 Windows 目录（explorer.exe）。"""
    out = []
    seen = set()
    found = shutil.which(name)
    if found:
        out.append(found)
        seen.add(os.path.normcase(os.path.abspath(found)))
    for folder in (WSL_WINDOWS_DIR, os.path.dirname(WSL_WINDOWS_DIR)):
        fallback = os.path.join(folder, name)
        try:
            ok = os.path.isfile(fallback) and os.access(fallback, os.X_OK)
        except OSError:
            ok = False
        key = os.path.normcase(os.path.abspath(fallback))
        if ok and key not in seen:
            out.append(fallback)
            seen.add(key)
    return out


def _wsl_run_quiet(args, timeout=None):
    """运行 WSL 打开程序：输出全部丢弃（网址里可能带口令），失败/超时返回 None。"""
    try:
        return subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=WSL_OPEN_TIMEOUT if timeout is None else timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _wsl_open_url(url):
    """WSL 打开网址：先用 wslview；没有或失败再用 rundll32.exe url.dll,FileProtocolHandler。
    两个命令都先找 PATH，再找 Windows 的 System32；都失败返回 False，绝不输出网址。"""
    attempts = (("wslview", []), ("rundll32.exe", ["url.dll,FileProtocolHandler"]))
    for name, extra in attempts:
        for exe in _wsl_exe_candidates(name):
            r = _wsl_run_quiet([exe, *extra, str(url)])
            if r is not None and r.returncode == 0:
                return True
    return False


def _wsl_winpath(path):
    """用 wslpath -w 把 Linux 路径转成 Windows 路径；没有/失败返回 None。"""
    for exe in _wsl_exe_candidates("wslpath"):
        try:
            r = subprocess.run([exe, "-w", str(path)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               text=True, timeout=WSL_OPEN_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0:
            lines = [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]
            if lines:
                return lines[0]
    return None


def _wsl_explorer(path, select=False):
    """WSL 打开文件夹/显示文件：wslpath -w 转 Windows 路径后交给 explorer.exe。
    explorer.exe 成功时也常返回 1，所以返回 0 或 1 都算成功；没有命令/转换失败才返回 False。"""
    win = _wsl_winpath(path)
    if not win:
        return False
    candidates = _wsl_exe_candidates("explorer.exe")
    if not candidates:
        return False
    # 分成两个参数：合成一个时，路径带空格会让整串被加引号，explorer 认不出 /select
    target = ["/select,", win] if select else [win]
    for exe in candidates:
        r = _wsl_run_quiet([exe, *target])
        if r is not None and r.returncode in (0, 1):
            return True
    return False


def _linux_open(target):
    """打开成功才返回 True。没有图形界面时不试：xdg-open 可能在终端里拉起文字浏览器，把带口令的网址显示出来。"""
    cmd = os.environ.get("HUB_OPEN_CMD")
    if not cmd and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        cmd = shutil.which("xdg-open")
    if not cmd:
        return False
    try:
        p = subprocess.Popen([cmd, str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        return p.wait(timeout=OPEN_WAIT) == 0
    except subprocess.TimeoutExpired:
        return True  # 还在跑：第一次打开时它会一直陪着浏览器，不能杀掉
    except OSError:
        return False


def _run_open(args, timeout=15):
    """输出全部丢掉：open 失败时会把完整网址（带口令）写进报错。退出码不是 0 就是没打开。"""
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------- 指定浏览器打开面板 ----------
SUPPORTED_BROWSERS = ("Safari", "Chrome", "Edge", "Firefox", "Opera", "Arc")
MAC_BROWSER_APPS = {
    "Safari": "Safari",
    "Chrome": "Google Chrome",
    "Edge": "Microsoft Edge",
    "Firefox": "Firefox",
    "Opera": "Opera",
    "Arc": "Arc",
}
MAC_APP_DIRS = ("/Applications", "/System/Applications", "/System/Cryptexes/App/System/Applications")
LINUX_BROWSER_EXES = {
    "Safari": (),
    "Chrome": ("google-chrome", "google-chrome-stable"),  # 不算 Chromium：选了 Chrome 就不能悄悄换别的
    "Edge": ("microsoft-edge", "microsoft-edge-stable", "msedge"),
    "Firefox": ("firefox", "firefox-esr"),
    "Opera": ("opera", "opera-stable"),
    "Arc": (),  # 没有 Linux 版；叫 arc 的是别的程序，不能把带口令的网址交给它
}
WSL_BROWSER_EXES = {
    "Safari": (),
    "Chrome": ("chrome.exe",),
    "Edge": ("msedge.exe", "microsoft-edge.exe"),
    "Firefox": ("firefox.exe",),
    "Opera": ("opera.exe",),
    "Arc": (),  # 只认下面的固定安装位置：PATH 里叫 arc.exe 的可能是别的程序
}
WSL_BROWSER_PATHS = {
    "Safari": (),
    "Chrome": ("Program Files/Google/Chrome/Application/chrome.exe",
               "Program Files (x86)/Google/Chrome/Application/chrome.exe"),
    "Edge": ("Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
             "Program Files/Microsoft/Edge/Application/msedge.exe"),
    "Firefox": ("Program Files/Mozilla Firefox/firefox.exe",
                "Program Files (x86)/Mozilla Firefox/firefox.exe"),
    "Opera": ("Program Files/Opera/opera.exe", "Program Files (x86)/Opera/opera.exe"),
    "Arc": ("Program Files/Arc/Arc.exe", "Program Files (x86)/Arc/Arc.exe"),
}
WSL_BROWSER_USER_PATHS = {
    "Chrome": ("AppData/Local/Google/Chrome/Application/chrome.exe",),
    "Edge": ("AppData/Local/Microsoft/Edge/Application/msedge.exe",),
    "Firefox": ("AppData/Local/Mozilla Firefox/firefox.exe",),
    "Opera": ("AppData/Local/Programs/Opera/opera.exe",),
    "Arc": ("AppData/Local/Programs/Arc/Arc.exe",),
}


def normalize_browser(name):
    """固定名单内的规范浏览器名；空或 default 返回 ""；不认识返回 None。"""
    if name is None:
        return ""
    s = str(name).strip()
    if not s or s.lower() == "default":
        return ""
    for b in SUPPORTED_BROWSERS:
        if s.lower() == b.lower():
            return b
    return None


def _mac_browser_installed(name):
    app = MAC_BROWSER_APPS.get(name)
    if not app:
        return False
    dirs = list(MAC_APP_DIRS)
    home_apps = str(Path.home() / "Applications")
    if home_apps not in dirs:
        dirs.append(home_apps)
    for d in dirs:
        try:
            if (Path(d) / (app + ".app")).is_dir():
                return True
        except OSError:
            pass
    return False


def _linux_browser_exe(name):
    for exe in LINUX_BROWSER_EXES.get(name, ()):
        path = shutil.which(exe)
        if path:
            return path
    return None


def _wsl_windows_roots():
    win = os.path.normpath(WSL_WINDOWS_DIR)
    roots = []
    for p in (os.path.dirname(win), os.path.dirname(os.path.dirname(win)), "/mnt/c"):
        if p and p not in ("/", ".") and p not in roots:
            roots.append(p)
    return roots


def _wsl_browser_exe(name):
    for exe_name in WSL_BROWSER_EXES.get(name, ()):
        for exe in _wsl_exe_candidates(exe_name):
            return exe
    roots = _wsl_windows_roots()
    users = []
    for key in ("USERPROFILE", "USERNAME", "USER", "LOGNAME"):
        u = os.environ.get(key)
        if u and u not in users:
            users.append(u)
    cands = []
    for root in roots:
        for rel in WSL_BROWSER_PATHS.get(name, ()):
            cands.append(os.path.join(root, rel))
        for u in users:
            for rel in WSL_BROWSER_USER_PATHS.get(name, ()):
                cands.append(os.path.join(root, "Users", u, rel))
    for p in cands:
        try:
            if os.path.isfile(p):
                return p
        except OSError:
            pass
    return None


def browser_installed(name):
    canonical = normalize_browser(name)
    if not canonical:
        return False
    if is_mac():
        return _mac_browser_installed(canonical)
    if is_wsl():
        return _wsl_browser_exe(canonical) is not None
    return _linux_browser_exe(canonical) is not None


def installed_browsers():
    return [b for b in SUPPORTED_BROWSERS if browser_installed(b)]


def _linux_open_browser(exe, url):
    """指定 Linux 浏览器：输出全部丢掉；退出码不是 0 就是没打开。"""
    try:
        p = subprocess.Popen([exe, str(url)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            return p.wait(timeout=OPEN_WAIT) == 0
        except subprocess.TimeoutExpired:
            return True  # 还在跑：浏览器进程常驻，不能杀掉
    except OSError:
        return False


def _wsl_open_browser(exe, url):
    """WSL 指定 Windows 浏览器：和 _linux_open_browser 一样放后台，等几秒；
    浏览器本来没开着时进程不会退出，超时算打开成功，绝不杀掉。输出全部丢掉。"""
    try:
        p = subprocess.Popen([exe, str(url)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            return p.wait(timeout=OPEN_WAIT) == 0
        except subprocess.TimeoutExpired:
            return True
    except OSError:
        return False


def _open_with_browser(canonical, url):
    if is_mac():
        # 走 LaunchServices 的 open -a；历史 macOS 曾把 # 编码成 %23 或丢掉片段，见 README 说明
        return _run_open(["open", "-a", MAC_BROWSER_APPS[canonical], str(url)])
    if is_wsl():
        exe = _wsl_browser_exe(canonical)
        if not exe:
            return False
        return _wsl_open_browser(exe, str(url))
    exe = _linux_browser_exe(canonical)
    if not exe:
        return False
    return _linux_open_browser(exe, str(url))


def open_url(url, browser=None):
    """打不开返回 False。绝不打印：面板网址带口令，由调用方决定怎么说。

    browser 为空/None/default 时保持原来的系统默认行为；指定浏览器只从固定名单里选。
    """
    if browser is not None and str(browser).strip() and str(browser).strip().lower() != "default":
        canonical = normalize_browser(browser)
        if not canonical or not browser_installed(canonical):
            return False
        return _open_with_browser(canonical, url)
    if is_mac():
        return _run_open(["open", str(url)])
    if is_wsl():
        return _wsl_open_url(url)
    return _linux_open(url)


def redirects_open(path):
    """Mac 上扩展名说明不了 open 会做什么的两种文件：单独指定了打开方式的（扩展属性），和访达替身。
    查不出来按“是”处理。别的系统返回 False。"""
    if not is_mac():
        return False
    try:
        import ctypes
        get = ctypes.CDLL(None, use_errno=True).getxattr
        get.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
        get.restype = ctypes.c_ssize_t
        ctypes.set_errno(0)
        n = get(os.fsencode(str(path)), b"com.apple.LaunchServices.OpenWith", None, 0, 0, 1)  # 1：不跟软链
        if n >= 0 or ctypes.get_errno() != 93:  # 93 = ENOATTR 没有这个属性；C 函数出错不会抛异常，要自己看 errno
            return True
        if os.path.isdir(path):
            return False
        fd = os.open(str(path), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            head = os.read(fd, 16)
        finally:
            os.close(fd)
    except (OSError, AttributeError, ValueError):
        return True
    return head.startswith(b"book\0\0\0\0mark")


def open_path(path):
    if is_mac():
        return _run_open(["open", "--", str(path)])
    if is_wsl():
        return _wsl_explorer(path)
    return _linux_open(path)


MDFIND = "/usr/bin/mdfind"  # 写死系统自带的，不按 PATH 找


def _run_bounded(args, timeout):
    """跑一个只读的查询程序。返回 (结果, 标准输出)，结果是 ok / timeout / unavailable。
    超时就杀掉并收尸；杀了还不退（卡在内核里）也不陪着等，交给后台线程收。"""
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return "unavailable", b""
    try:
        out = p.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        p.kill()
        try:
            p.communicate(timeout=0.5)
        except subprocess.TimeoutExpired:
            p.stdout.close()
            threading.Thread(target=p.wait, daemon=True).start()
        return "timeout", b""
    except BaseException:
        p.kill()
        p.wait()
        raise
    return ("ok", out) if p.returncode == 0 else ("unavailable", b"")


def spotlight_names(term, timeout):
    """Spotlight 按文件名找（只是初筛，调用方自己核对）。返回 (结果, 路径列表)。
    term 由调用方清洗过：mdfind -name 会把一些符号当语法。"""
    if not term or term.startswith("-") or "\0" in term:
        return "unavailable", []
    status, out = _run_bounded([MDFIND, "-0", "-name", term], max(0.1, timeout))
    return status, [os.fsdecode(x) for x in out.split(b"\0") if x]


def reveal_path(path):
    if is_mac():
        cmd = os.environ.get("HUB_OPEN_CMD") or "open"
        return _run_open([cmd, "-R", "--", str(path)])
    if is_wsl():
        return _wsl_explorer(path, select=True)
    target = Path(path)
    try:
        open_dir = target if target.is_dir() else target.parent
    except OSError:
        open_dir = target.parent
    return _linux_open(open_dir)


# ---------- 大小写比较 / 系统目录 ----------
def ci_path(p):
    s = os.path.normcase(str(Path(p).resolve()))
    if is_mac() or _MNT_DRIVE.match(s):
        return s.casefold()
    return s


def same_ci(a, b):
    return ci_path(a) == ci_path(b)


def under_ci(p, base):
    pp, bb = ci_path(p), ci_path(base)
    return pp == bb or pp.startswith(bb.rstrip("/") + "/")


def system_dirs():
    return set(_SYSTEM_DIRS_MAC if is_mac() else _SYSTEM_DIRS_LINUX)


def __getattr__(name):
    if name == "SYSTEM_DIRS":
        return system_dirs()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def in_system_dirs(p):
    if same_ci(p, Path("/")):
        return True
    for d in system_dirs():
        if d != "/" and under_ci(p, Path(d)):
            return True
    return same_ci(p, Path.home())


# ---------- 启动会话用的临时 env 文件目录 ----------
def env_file_dir(identity, create=False):
    """Linux 优先 XDG_RUNTIME_DIR/<本安装子目录>（0700）；不可用时返回 None 让调用方退回 HOME/state。"""
    if is_mac():
        return None
    raw = os.environ.get("XDG_RUNTIME_DIR")
    if not raw:
        return None
    try:
        base = Path(raw)
        st = base.stat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return None
        name = "agenthub-" + hashlib.sha1(str(identity).encode("utf-8", "replace")).hexdigest()[:12]
        d = base / name
        try:
            st2 = d.lstat()
        except FileNotFoundError:
            if not create:
                return d
            try:
                os.mkdir(d, 0o700)
            except FileExistsError:
                pass
            st2 = d.lstat()
        if stat.S_ISLNK(st2.st_mode) or not stat.S_ISDIR(st2.st_mode) or st2.st_uid != os.getuid():
            return None
        if stat.S_IMODE(st2.st_mode) != 0o700:
            try:
                os.chmod(d, 0o700)
            except OSError:
                return None
        return d
    except OSError:
        return None
