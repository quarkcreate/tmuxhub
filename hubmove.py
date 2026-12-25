"""hub migrate-home：把老安装 ~/agenthub 搬成 ~/tmuxhub，旧路径留一个链接。

要点：
- 换目录用系统的“原子交换”：一步到位，旧路径没有断档，正在跑的会话的钩子不会突然找不到文件。
- tmux 会话不重开；只停、起面板和投递器。
- 每一步动手前先把“怎么退”写进进度文件；失败、关终端就倒着退回，被强杀或断电后再运行一次会先退回。
- 数据只搬不复制，退回时不会丢这期间写的东西。
"""
import ctypes
import fcntl
import json
import os
import plistlib
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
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
BASES = ("", "-ui", "-deliverd")
# 备份里不放口令和临时 Key 文件：它们跟着目录走，没必要多留一份
SECRETS = re.compile(r"\.ui_token|key_(?:request|result)\.json|env-.*\.sh")
OLD, NEW = "agenthub", "tmuxhub"


class MoveError(Exception):
    pass


def swap(a, b):
    """原子对换两个路径；系统或文件系统不支持就报错，不用“先挪走再放回”代替。"""
    libc = ctypes.CDLL(None, use_errno=True)
    a, b = os.fsencode(str(a)), os.fsencode(str(b))
    try:
        if sys.platform == "darwin":
            rc = libc.renamex_np(a, b, ctypes.c_uint(2))  # RENAME_SWAP
        else:
            rc = libc.renameat2(-100, a, -100, b, ctypes.c_uint(2))  # AT_FDCWD, RENAME_EXCHANGE
    except AttributeError:
        raise MoveError(_t("这个系统没有“原子交换目录”的功能，不能安全地搬"))
    if rc != 0:
        raise MoveError(_t("对换目录失败：{}", os.strerror(ctypes.get_errno())))


def claude_dirname(path):
    """Claude 按工作目录的真实路径给聊天记录目录起名：非字母数字都换成横线。"""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def _atomic_write(path, data, mode=None):
    path = Path(path)
    tmp = path.with_name(path.name + f".move-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode if mode is not None else 0o644)
    os.replace(tmp, path)
    try:  # 断电也不能丢：目录里的新名字也要落盘
        fd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


class Move:
    def __init__(self, hubroot, tmux, account_home, out=print):
        self.hubroot, self.tmux, self._print = hubroot, tmux, out
        self.home = Path(os.path.expanduser("~"))
        self.old, self.new = self.home / OLD, self.home / NEW
        self.linux = sys.platform != "darwin"
        self.journal = self.home / ".tmuxhub-move.json"  # 在 = 上次没搬完
        self.undo, self.svcs, self.enabled, self.before = [], [], [], {}
        self.backup = None
        # 服务按名字认，和 HOME 无关：测试环境绝不能碰账号里真正的服务。演练可用 HUB_SERVICE_CTL 换成假的。
        self.ctl = os.environ.get("HUB_SERVICE_CTL") or ""
        self.own_account = bool(account_home) and (
            os.path.realpath(account_home) == os.path.realpath(self.home))
        if self.linux:
            base = os.environ.get("XDG_CONFIG_HOME") if self.own_account else None
            self.svc_dir = Path(base or self.home / ".config") / "systemd" / "user"
        else:
            self.svc_dir = self.home / "Library" / "LaunchAgents"
        self.path_re = re.compile(r"(" + re.escape(str(self.home)) + r"|(?<![\w/])(?:~|\$HOME|\$\{HOME\}))/agenthub(?![A-Za-z0-9_.-])")

    # ---------- 小工具 ----------
    def fix(self, text):
        return self.path_re.sub(lambda m: f"{m.group(1)}/{NEW}", text)

    def out(self, text):
        """打印和记日志都不许影响搬家：终端可能已经关了。"""
        try:
            self._print(text)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
        if self.backup:
            try:
                with open(self.backup / "move.log", "a") as f:
                    f.write(f"{time.strftime('%H:%M:%S')} {text}\n")
            except OSError:
                pass

    def note(self, *op):
        """动手之前先登记怎么退，落盘以后才许动。"""
        self.undo.append(list(op))
        self.save()

    def save(self):
        _atomic_write(self.journal, json.dumps(
            {"undo": self.undo, "backup": str(self.backup or ""), "before": self.before}, ensure_ascii=False).encode(), 0o600)

    def svc_file(self, prefix, base):
        return self.svc_dir / (f"{prefix}{base}.service" if self.linux else f"local.{prefix}{base}.plist")

    def old_services(self):
        return [b for b in BASES if self.svc_file(OLD, b).is_file()]

    def can_control(self):
        return bool(self.ctl) or self.own_account

    def _run(self, *cmd):
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60)

    def svc_stop(self, prefix, base):
        f = self.svc_file(prefix, base)
        if self.linux:
            name = f.name
            if self._run(self.ctl or "systemctl", "--user", "is-active", name).returncode == 0:
                r = self._run(self.ctl or "systemctl", "--user", "stop", name)
                if r.returncode:
                    raise MoveError(_t("停不掉服务 {}：{}", name, (r.stderr or r.stdout).strip()[:200]))
        elif f.is_file():
            self._run(self.ctl or "launchctl", "unload", str(f))  # 没加载时也返回非零，靠后面的进程检查把关

    def svc_enabled(self, prefix, base):
        """用户自己关掉开机自启的，搬完也不替用户打开。"""
        return not self.linux or not self.can_control() or self._run(
            self.ctl or "systemctl", "--user", "is-enabled", self.svc_file(prefix, base).name).returncode == 0

    def svc_enable(self, prefix, base, on=True):
        """Linux 要登记开机自启；Mac 只看服务文件在不在。"""
        if self.linux and self.can_control():
            self._run(self.ctl or "systemctl", "--user", "daemon-reload")
            r = self._run(self.ctl or "systemctl", "--user", "enable" if on else "disable", self.svc_file(prefix, base).name)
            if on and r.returncode:
                raise MoveError(_t("登记自启失败：{}", (r.stderr or r.stdout).strip()[:200]))

    def svc_start(self, prefix, base):
        f = self.svc_file(prefix, base)
        if self.linux:
            r = self._run(self.ctl or "systemctl", "--user", "restart", f.name)
        else:
            r = self._run(self.ctl or "launchctl", "load", str(f))
        if r.returncode:
            raise MoveError(_t("启动服务 {} 失败：{}", f.name, (r.stderr or r.stdout).strip()[:200]))

    def panes(self):
        r = self.tmux("list-panes", "-a", "-F", "#{session_name}:#{window_id}:#{pane_pid}")
        return set((r.stdout or "").split()) if r.returncode == 0 else set()

    def port(self):
        try:
            return int((self.old / ".ui_port").read_text().strip())
        except (OSError, ValueError):
            return 0

    def panel_up(self):
        if not self.port():
            return False
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://127.0.0.1:{self.port()}/", timeout=3) as r:
                return r.status == 200
        except (OSError, urllib.error.URLError):
            return False

    def deliverd_pid(self):
        try:
            pid = int(json.loads((self.old / ".deliverd.pid").read_text()).get("pid") or 0)
            os.kill(pid, 0)
        except (OSError, ValueError, AttributeError):
            return 0
        cmd = self._run("ps", "-p", str(pid), "-ww", "-o", "command=").stdout
        return pid if "deliverd" in cmd else 0

    def wait(self, what, ok, sec=20):
        end = time.time() + sec
        while time.time() < end:
            if ok():
                return
            time.sleep(0.3)
        raise MoveError(_t("等了 {} 秒，{}", sec, what))

    def locked_file(self):
        """名单文件的归属和内容特征：搬前搬后必须一样。"""
        try:
            st = os.stat(self.old / "hooks.local.json")
            return [st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode), st.st_nlink, st.st_ino, st.st_size]
        except OSError:
            return None

    def claude_homes(self):
        return [d for d in [self.home / ".claude", *sorted(self.home.glob(".claude-agenthub-*"))] if d.is_dir()]

    def transcript_links(self):
        """工作目录在安装目录里的会话：搬后真实路径变了，要让 Claude 还能找到原来的聊天记录。"""
        found = set()
        for f in self.old.glob("projects/*/agents.json"):
            try:
                agents = json.loads(f.read_text()).get("agents") or {}
            except (OSError, ValueError, AttributeError):
                continue
            for a in agents.values():
                c = os.path.realpath(os.path.expanduser(str((a or {}).get("cwd") or "/")))
                old = os.path.realpath(self.old)
                if c == old or c.startswith(old + os.sep):
                    found.add((os.path.relpath(c, old), str((a or {}).get("session_id") or "")))
        out = []
        for rel, sid in sorted(found):
            home = os.path.realpath(self.home)
            a = claude_dirname(os.path.normpath(os.path.join(home, OLD, rel)))
            b = claude_dirname(os.path.normpath(os.path.join(home, NEW, rel)))
            for d in self.claude_homes():
                src, dst = d / "projects" / a, d / "projects" / b
                if not src.is_dir():
                    continue
                if not os.path.lexists(dst):
                    out.append((dst, a))
                elif dst.is_dir() and not dst.is_symlink() and sid and (src / f"{sid}.jsonl").is_file() \
                        and not os.path.lexists(dst / f"{sid}.jsonl"):  # 新名字的记录目录已经有了：只补这一份对话
                    out.append((dst / f"{sid}.jsonl", f"../{a}/{sid}.jsonl"))
        return list(dict.fromkeys(out))

    def text_files(self):
        """里面写着旧路径、需要改写的文件（没写就不动）。"""
        files = [d / "settings.json" for d in self.claude_homes()]
        prof = self.home / "Library/Application Support/iTerm2/DynamicProfiles/agenthub.json"
        if not self.linux:
            files.append(prof)
        out = []
        for f in files:
            try:
                if f.is_file() and self.path_re.search(f.read_text()):
                    out.append(f)
            except (OSError, UnicodeDecodeError):
                raise MoveError(_t("读不了 {}，没有开始搬", f))
        return out

    # ---------- 检查 ----------
    def check(self, root):
        o, n = self.old, self.new
        if o.is_symlink() and self.hubroot.is_install(n):
            raise MoveError(_t("已经搬过了：安装目录是 {}，{} 是指过去的链接。不用再搬", n, o))
        if not self.hubroot.is_install(o):
            raise MoveError(_t("没有找到老安装 {}，不需要搬", o))
        if o.is_symlink():
            raise MoveError(_t("{} 本身是一个链接，不敢替你搬；请手动处理", o))
        if os.path.realpath(root) != os.path.realpath(o):
            raise MoveError(_t("当前用的安装目录是 {}，不是 {}；请清掉 TMUXHUB_ROOT / AGENTHUB_ROOT 再试", root, o))
        if os.path.lexists(n):
            raise MoveError(_t("{} 已经存在（可能是下载的源码）。请先改名，例如 mv '{}' '{}-src'，再运行一次", n, n, n))
        if os.path.ismount(o):
            raise MoveError(_t("{} 是单独挂载的磁盘，不能搬", o))
        for b in BASES:
            if self.svc_file(NEW, b).exists():
                raise MoveError(_t("新名字的服务文件已经存在：{}，请先核对", self.svc_file(NEW, b)))
        for b in self.old_services():
            r = self.svc_root(self.svc_file(OLD, b))
            if os.path.realpath(r or "/") != os.path.realpath(o):
                raise MoveError(_t("服务 {} 属于别的安装（{}），没有开始搬", self.svc_file(OLD, b).name, r or _t('读不出')))
        size = 0
        for d, _, fs in os.walk(o):
            for f in fs:
                try:
                    size += os.lstat(os.path.join(d, f)).st_size
                except FileNotFoundError:  # 会话在跑，临时文件随时会消失
                    pass
        if shutil.disk_usage(self.home).free < size * 2 + (100 << 20):
            raise MoveError(_t("剩余空间不够做备份"))
        # 真试一次原子交换，不支持就在动手前停下
        p = self.home / f".tmuxhub-probe-{os.getpid()}"
        p.mkdir(mode=0o700)
        try:
            (p / "a").mkdir()
            os.symlink("a", p / "b")
            swap(p / "a", p / "b")
        finally:
            for x in ("a", "b"):
                q = p / x
                if q.is_symlink():
                    q.unlink()
                elif q.is_dir():
                    q.rmdir()
            p.rmdir()

    def svc_root(self, f):
        if self.linux:
            for line in f.read_text().splitlines():
                if line.startswith("Environment="):
                    for part in shlex.split(line[len("Environment="):]):
                        k, _, v = part.partition("=")
                        if k in ("TMUXHUB_ROOT", "AGENTHUB_ROOT"):
                            return v.replace("%%", "%")
            return ""
        with open(f, "rb") as fh:
            env = plistlib.load(fh).get("EnvironmentVariables") or {}
        return env.get("TMUXHUB_ROOT") or env.get("AGENTHUB_ROOT") or ""

    def new_service(self, base):
        """由现有服务文件改出新的：端口、PATH 等本机设置原样保留。"""
        f = self.svc_file(OLD, base)
        if self.linux:
            s = self.fix(f.read_text())
            s = re.sub(r"\bagenthub((?:-ui|-deliverd)?\.service)", r"tmuxhub\1", s).replace("AgentHub", "tmuxhub")
            if "TMUXHUB_ROOT=" not in s:
                s = re.sub(r'^(Environment="?)AGENTHUB_ROOT=(.*)$', r"\1TMUXHUB_ROOT=\2\n\g<0>", s, count=1, flags=re.M)
            return s.encode()
        with open(f, "rb") as fh:
            d = plistlib.load(fh)

        def walk(v):
            if isinstance(v, str):
                return self.fix(v)
            if isinstance(v, list):
                return [walk(x) for x in v]
            return {k: walk(x) for k, x in v.items()} if isinstance(v, dict) else v
        d = walk(d)
        d["Label"] = f"local.{NEW}{base}"
        d.setdefault("EnvironmentVariables", {})["TMUXHUB_ROOT"] = str(self.new)
        return plistlib.dumps(d, sort_keys=False)

    # ---------- 步骤 ----------
    def steps(self):
        svcs = self.old_services()
        ctl = self.can_control()
        self.svcs = svcs
        out = [(_t("备份整个 {}、服务文件和要改的设置到 {}/tmuxhub-backup-<时间>（只有本人能看，不含口令）", self.old, self.home),
                self.do_backup)]
        if svcs and ctl:
            out.append((_t("停掉面板和投递器（tmux 会话不动）"), self.do_stop))
        out.append((_t("把 {} 一步对换成 {}，旧路径变成指过去的链接", self.old, self.new), self.do_swap))
        if svcs:
            out.append((_t("后台服务换成新名字：{}", _join('、', (self.svc_file(NEW, b).name for b in svcs))), self.do_services))
        link = self.home / ".local/bin/hub"
        if link.is_symlink() and self.path_re.search(os.readlink(link)):
            out.append((_t("{} 指向新目录", link), self.do_link))
        files = self.text_files()
        out.append((_t("改写里面的旧路径：{}", _join('、', (str(f) for f in files))) if files
                    else _t("Claude 设置和 iTerm 配置里没有旧路径，不用改"), self.do_texts))
        tl = self.transcript_links()
        if tl:
            out.append((_t("给 {} 个聊天记录目录加链接，工作目录在安装目录里的会话才能接着聊", len(tl)), self.do_transcripts))
        if svcs and ctl:
            out.append((_t("用新名字启动面板和投递器"), self.do_start))
        out.append((_t("核对：安装数据、名单文件、会话窗口、面板和投递器都和搬之前一致"), self.do_verify))
        return out

    def do_backup(self):
        b = self.home / time.strftime("tmuxhub-backup-%Y%m%d-%H%M%S")
        b.mkdir(mode=0o700)
        self.backup = b

        def skip(d, names):  # 套接字和管道复制不了，也不是数据
            out = []
            for n in names:
                try:
                    kind = stat.S_IFMT(os.lstat(os.path.join(d, n)).st_mode)
                except FileNotFoundError:
                    kind = None
                if kind not in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK) or SECRETS.fullmatch(n):
                    out.append(n)
            return out

        def copy(s, d):
            try:
                return shutil.copy2(s, d)
            except FileNotFoundError:  # 会话在跑，状态文件的临时文件随时会消失
                return d
        shutil.copytree(self.old, b / OLD, symlinks=True, ignore=skip, copy_function=copy)
        self.save()
        self.out(_t("  备份在 {}", b))

    def keep(self, f):
        """把要改的文件原样存进备份目录，并登记“退回时放回去”。"""
        f = Path(os.path.realpath(f))  # 设置文件可能是用户自己做的链接，改它指向的那个
        saved = self.backup / f"file-{len(self.undo)}-{f.name}"
        _atomic_write(saved, f.read_bytes(), 0o600)
        self.note("restore", str(f), str(saved), stat.S_IMODE(f.stat().st_mode))
        return f

    def do_stop(self):
        for x in self.live():
            self.note("start", OLD, x)
        for x in self.live():
            self.svc_stop(OLD, x)
        if self.before["panel"] and "-ui" in self.live():
            self.wait(_t("面板还没停下。如果面板是你自己用 hub ui 开的，请先关掉它再搬"), lambda: not self.panel_up())
        if self.before["deliverd"] and "-deliverd" in self.live():
            self.wait(_t("投递器还没停下"), lambda: not self.deliverd_pid())

    def live(self):
        """搬之前真在跑的服务。用户自己停掉的不替用户开。"""
        have = self.old_services() if not self.svcs else self.svcs
        return [b for b, on in (("-ui", self.before["panel"]), ("-deliverd", self.before["deliverd"])) if on and b in have]

    def do_swap(self):
        self.note("unlink", str(self.new))
        os.symlink(NEW, self.new)  # 先放一个链接，对换后它就落在旧路径上，指向新目录
        self.note("swap")
        swap(self.old, self.new)

    def do_services(self):
        for b in self.svcs:
            f, g = self.svc_file(OLD, b), self.svc_file(NEW, b)
            mode, data = stat.S_IMODE(f.stat().st_mode), self.new_service(b)
            if self.svc_enabled(OLD, b):
                self.enabled.append(b)
                self.note("enable", OLD, b)
            self.keep(f)
            self.note("remove", NEW, b)
            _atomic_write(g, data, mode)
            self.svc_enable(OLD, b, False)
            f.unlink()

    def do_link(self):
        link = self.home / ".local/bin/hub"
        was = os.readlink(link)
        self.note("relink", str(link), was)
        self.relink(link, self.fix(was))

    def relink(self, link, target):
        link = Path(link)
        tmp = link.with_name(f".hub-move-{os.getpid()}")
        os.symlink(target, tmp)
        os.replace(tmp, link)

    def do_texts(self):
        files = self.text_files()
        script = self.new / "attach-tabs.command"
        if script.is_file() and self.path_re.search(script.read_text()):
            files.append(script)
        for f in files:
            real = self.keep(f)
            _atomic_write(real, self.fix(real.read_text()).encode(), stat.S_IMODE(real.stat().st_mode))

    def do_transcripts(self):
        for link, target in self.transcript_links():
            self.note("unlink", str(link))
            os.symlink(target, link)

    def do_start(self):
        for x in self.enabled:
            self.svc_enable(NEW, x)
        for x in self.live():
            self.note("stop", NEW, x)
            self.svc_start(NEW, x)
        if "-ui" in self.live():
            self.wait(_t("面板没有起来"), self.panel_up)
        if "-deliverd" in self.live():
            self.wait(_t("投递器没有起来"), self.deliverd_pid)

    def undo_one(self, op):
        """退一步。都可以重复做：断电时可能登记了还没动手，也可能退到一半又断。"""
        kind, a = op[0], op[1:]
        if kind == "start":
            self.svc_stop(*a)
            self.svc_start(*a)
        elif kind == "stop":
            self.svc_stop(*a)
        elif kind == "enable":
            self.svc_enable(*a)
        elif kind == "remove":
            self.svc_enable(*a, False)
            self.svc_file(*a).unlink(missing_ok=True)
        elif kind == "restore":
            _atomic_write(a[0], Path(a[1]).read_bytes(), a[2])
        elif kind == "relink":
            self.relink(*a)
        elif kind == "unlink":
            if os.path.islink(a[0]):
                os.unlink(a[0])
        elif kind == "swap":
            if self.old.is_symlink() and self.new.is_dir() and not self.new.is_symlink():
                swap(self.old, self.new)
        else:
            raise MoveError(_t("不认识的记录 {}", kind))

    def snapshot(self):
        return {"panes": sorted(self.panes()), "locked": self.locked_file(), "ino": os.stat(self.old).st_ino,
                "projects": sorted(p.name for p in (self.old / "projects").glob("*")),
                "panel": self.panel_up(), "deliverd": bool(self.deliverd_pid())}

    def compare(self, moved, panes=True):
        now, was = self.snapshot(), self.before
        bad = []
        lost = set(was["panes"]) - set(now["panes"])
        if panes and lost:
            bad.append(_t("少了 {} 个会话窗口", len(lost)))
        for k, what in (("locked", _t("名单文件的归属变了")), ("ino", _t("安装目录不是原来那个")), ("projects", _t("项目对不上"))):
            if was[k] != now[k]:
                bad.append(what)
        for k, what in (("panel", _t("面板打不开")), ("deliverd", _t("投递器没在跑"))):
            if was[k] and not now[k]:
                bad.append(what)
        if self.old.is_symlink() != moved or self.new.is_symlink():
            bad.append(_t("目录位置不对"))
        return bad

    def do_verify(self):
        bad = self.compare(True)
        v = self._run(sys.executable, str(self.new / "hub"), "version")
        if v.returncode:
            bad.append(_t("新目录里的 hub 运行不了"))
        if bad:
            raise MoveError(_join("；", bad))

    # ---------- 入口 ----------
    def rollback(self, panes=True):
        failed = []
        for op in reversed(list(self.undo)):
            try:
                self.undo_one(op)
            except Exception as e:  # 一步退不了也要继续退其余的
                failed.append([op, str(e)])
        if not failed:
            try:
                self.wait(_t("还没恢复"), lambda: not self.compare(False, panes), 20)
            except MoveError:
                failed = [[[_t("核对")], x] for x in self.compare(False, panes)]
        bad = [op for op, _ in failed if op[0] != "核对"]
        if bad:
            self.undo = list(reversed(bad))  # 留着进度文件，再运行一次接着退
            self.save()
        else:
            self.journal.unlink(missing_ok=True)
        return [_t("{}：{}", ' '.join(map(str, op)), e) for op, e in failed]

    def report(self, failed):
        if failed:
            again = _t("，处理后再运行一次 hub migrate-home 会接着退") if self.journal.exists() else _t("，运行 hub doctor 看看")
            self.out(_t("退回时有没恢复的地方，请不要删备份{}：", again))
            for x in failed:
                self.out(f"  - {x}")
        else:
            self.out(_t("已完整退回，还在用原来的安装。"))
        if self.backup:
            self.out(_t("备份保留在 {}", self.backup))

    def recover(self):
        """上次被强杀或断电，停在半路：按进度文件退回原样。"""
        try:
            d = json.loads(self.journal.read_text())
            self.undo, self.before = list(d["undo"]), dict(d["before"])
            self.backup = Path(d["backup"]) if d.get("backup") else None
        except (OSError, ValueError, KeyError, TypeError):
            raise MoveError(_t("进度文件 {} 读不出来，请不要删它，先找人看一下", self.journal))
        if not self.can_control() and any(op[0] in ("start", "stop") for op in self.undo):
            raise MoveError(_t("HOME 不是当前账号的主目录，不敢动后台服务；请用上次搬家时的环境再运行"))
        self.svcs = []
        failed = self.rollback(panes=False)  # 可能已经重启过电脑，会话窗口不再比
        self.report(failed)
        return 1 if failed else 0

    def lock(self):
        f = open(self.home / ".tmuxhub-move.lock", "a+")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise MoveError(_t("另一个 hub migrate-home 正在运行"))
        return f

    def run(self, root, dry=False):
        if self.journal.exists():
            if dry:
                self.out(_t("上次搬家停在了半路。运行 hub migrate-home 会先退回原样；这次只是预演，什么都没改。"))
                return 1
            with self.lock():
                self.out(_t("上次搬家停在了半路，先退回原样……"))
                code = self.recover()
            if not code:
                self.out(_t("要重新搬的话，请再运行一次 hub migrate-home"))
            return code
        self.check(root)
        steps = self.steps()
        self.out(_t("要做的步骤：") if dry else _t("开始搬家："))
        if dry:
            for i, (what, _) in enumerate(steps, 1):
                self.out(f"  {i}. " + what)
            if self.old_services() and not self.can_control():
                self.out(_t("  注意：HOME 不是当前账号的主目录，不会停、起后台服务"))
            self.out(_t("以上只是预演，什么都没改。真正执行：hub migrate-home"))
            return 0
        lock = self.lock()

        def stop(sig, _):
            raise MoveError(_t("被中断（信号 {}）", sig))
        olds = {s: signal.signal(s, stop) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        try:
            self.before = self.snapshot()
            self.save()
            for i, (what, fn) in enumerate(steps, 1):
                self.out(f"[{i}/{len(steps)}] " + what)
                fn()
            self.journal.unlink()
        except Exception as e:
            for s in olds:
                signal.signal(s, signal.SIG_IGN)  # 退回途中不再理会中断
            failed = self.rollback()  # 先退回再说话：终端可能已经关了
            self.out(_t("没有搬成：{}", e))
            self.report(failed)
            return 1
        finally:
            for s, h in olds.items():
                signal.signal(s, h)
            lock.close()
        self.out(_t("搬好了：安装目录是 {}，旧路径 {} 照样能用。备份在 {}，确认没问题后可自己删除。", self.new, self.old, self.backup))
        if self.before["panel"] and not (self.old_services() or self.svc_file(NEW, "-ui").is_file()):
            self.out(_t("面板不是由后台服务启动的，这次没有重启它；请自己重开一次 hub ui。"))
        return 0
