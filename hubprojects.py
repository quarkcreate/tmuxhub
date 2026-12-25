"""多项目：根目录、projects.json 注册表、项目目录/会话命名（hub 与 ui.py 共用）。

一个 HUB_HOME = 一个项目；项目目录 ROOT/projects/<名字>/，tmux 会话 hub-<名字>。
特殊项目 hq = 大总管所在。
"""
import importlib.util
import json
import os
import re
import sys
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
_t, _join = hubi18n.t, hubi18n.join


def _load_hubroot():
    # 按文件位置加载：测试和 hub 都是这样加载本模块的，不能指望 sys.path
    spec = importlib.util.spec_from_file_location("hubroot", Path(__file__).resolve().parent / "hubroot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hubroot = _load_hubroot()
ROOT = hubroot.find_root()
REGISTRY = ROOT / "projects.json"
NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
_RECOVERED = {"msg": "", "backup": "", "printed": False}


def valid_name(name):
    return bool(NAME_RE.fullmatch(name or "")) and name not in (".", "..")


def project_dir(name):
    return ROOT / "projects" / name


def taken_by(name, reg):
    """新项目名会不会落到已有项目的目录上：返回那个项目名，没有就是 None。
    Mac 的磁盘不分大小写，HQ 和 hq 是同一个目录；hq 没登记也算占用。"""
    for n in ["hq", *reg["projects"]]:
        if n == name:
            if n in reg["projects"]:
                return n
            continue
        if n.casefold() == name.casefold():
            return n
        try:
            if os.path.samefile(project_dir(n), project_dir(name)):
                return n
        except OSError:
            pass
    return None


def project_session(name):
    return f"hub-{name}"


def _write_registry(reg):
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2))
    os.replace(tmp, REGISTRY)


def _read_raw():
    """返回 (内容, 状态, 原因)；状态 ok / missing / bad。"""
    try:
        text = REGISTRY.read_text()
    except FileNotFoundError:
        return None, "missing", ""
    except OSError as ex:
        return None, "bad", _t("读不了（{}）", ex.strerror or ex)
    try:
        d = json.loads(text)
    except ValueError as ex:
        return None, "bad", _t("不是有效的 JSON（{}）", ex)
    if not isinstance(d, dict) or not isinstance(d.get("projects"), dict):
        return None, "bad", _t("内容不是项目列表（应为带 projects 的对象）")
    return d, "ok", ""


def _backup_broken():
    """原样另存坏文件（0600 新文件），返回备份路径。"""
    raw = REGISTRY.read_bytes()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    keep = REGISTRY.with_name(f"projects.json.bad-{stamp}")
    n = 1
    while keep.exists():
        keep = REGISTRY.with_name(f"projects.json.bad-{stamp}-{n}")
        n += 1
    fd = os.open(str(keep), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            fd = -1
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            keep.unlink()
        except OSError:
            pass
        raise
    return keep


def _recover_from_disk():
    """按 ROOT/projects/<项目> 目录重建列表；标题恢复不了用项目名，工作目录尽量从会话记录找。"""
    base = ROOT / "projects"
    rows, notes = {}, []
    dirs = []
    if base.is_dir():
        try:
            dirs = sorted([p for p in base.iterdir()
                           if p.is_dir() and not p.is_symlink() and valid_name(p.name)],
                          key=lambda p: p.name)
        except OSError:
            dirs = []
    try:
        root_rp = ROOT.resolve()
    except OSError:
        root_rp = ROOT
    for d in dirs:
        name = d.name
        entry_obj = entry(name, title=_t("大总管") if name == "hq" else name, status="active")
        try:
            entry_obj["created"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d.stat().st_mtime))
        except OSError:
            pass
        wd = ""
        try:
            ag = json.loads((d / "agents.json").read_text())
            agents = ag.get("agents") if isinstance(ag, dict) else {}
            for a in (agents or {}).values():
                c = str((a or {}).get("cwd") or "") if isinstance(a, dict) else ""
                if not c:
                    continue
                try:
                    rp = Path(os.path.expanduser(c)).resolve()
                except OSError:
                    continue
                # 落在 tmuxhub 数据目录里的 cwd（例如默认大总管的 ROOT）不是项目工作目录
                if rp == root_rp or root_rp in rp.parents:
                    continue
                if rp.is_dir() and rp != d.resolve():
                    wd = str(rp)
                    break
        except (OSError, ValueError):
            pass
        entry_obj["workdir"] = wd
        rows[name] = entry_obj
        notes.append((name, wd))
    return {"projects": rows}, notes


def _recover_message(reason, keep, rec, notes):
    names = list(rec["projects"].keys())
    lines = [_t("项目列表文件读不了：{}（{}）。", REGISTRY, reason)]
    if keep is not None:
        lines.append(_t("原文件已另存一份：{}（和 projects.json 在同一目录，原内容完整保留）。", keep.name))
    else:
        lines.append(_t("没能另存备份，所以没有覆盖原文件。"))
    if names:
        lines.append(_t("已按磁盘上的 projects 目录重建项目列表：") + _join("、", names) + _t("。"))
        lost = [n for n in names if n != "hq"]
        if lost:
            lines.append(_t("标题恢复不了，先用项目名显示：") + _join("、", lost) + _t("。"))
        ok_wd = [(n, wd) for n, wd in notes if wd]
        no_wd = [n for n, wd in notes if not wd and n != "hq"]
        if ok_wd:
            lines.append(_t("工作目录已从会话记录恢复：") + _join("、", (f"{n}={wd}" for n, wd in ok_wd)) + _t("。"))
        if no_wd:
            lines.append(_t("工作目录恢复不了：") + _join("、", no_wd) + _t("。已有会话不受影响，在这些项目里新建会话时请自己填文件夹。"))
        lines.append(_t("归档状态恢复不了，先都按启用处理。"))
    else:
        lines.append(_t("projects 目录里也没有找到项目，项目列表暂时为空。"))
    return _join("\n", lines)


def load():
    raw, status, reason = _read_raw()
    if status == "ok":
        return raw
    if status == "missing":
        return {"projects": {}}
    keep = None
    try:
        keep = _backup_broken()
    except OSError as ex:
        reason = _t("{}；备份失败：{}", reason, ex.strerror or ex)
    rec, notes = _recover_from_disk()
    if keep is not None:
        try:
            _write_registry(rec)  # 先备份，再写回按磁盘重建的列表
        except OSError:
            pass
    msg = _recover_message(reason, keep, rec, notes)
    _RECOVERED.update(msg=msg, backup=str(keep) if keep else "")
    if not _RECOVERED["printed"]:
        _RECOVERED["printed"] = True
        try:
            hubi18n.say(msg, file=sys.stderr)
        except OSError:
            pass
    return rec


def broken_copies():
    """坏掉后另存的项目列表。后台程序可能先一步修好，提示只进了日志，所以体检时也要说。"""
    try:
        return sorted(p.name for p in ROOT.glob("projects.json.bad-*"))
    except OSError:
        return []


def recovery_message():
    return _RECOVERED.get("msg") or ""


def save(reg):
    backup = None
    raw, status, reason = _read_raw()
    if status == "bad":
        # 直接保存时原文件也坏了：必须先另存备份，才能写新文件
        backup = _backup_broken()
        rec, notes = _recover_from_disk()
        msg = _recover_message(reason, backup, rec, notes)
        _RECOVERED.update(msg=msg, backup=str(backup))
        if not _RECOVERED["printed"]:
            _RECOVERED["printed"] = True
            try:
                hubi18n.say(msg, file=sys.stderr)
            except OSError:
                pass
    _write_registry(reg)
    return backup


def get(name):
    return load()["projects"].get(name)


def active():
    return {n: p for n, p in load()["projects"].items() if p.get("status", "active") == "active"}


def entry(name, title=None, goal="", status="active"):
    return {"name": name, "title": title or name, "goal": goal,
            "dir": str(project_dir(name)), "session": project_session(name),
            "created": None, "status": status}
