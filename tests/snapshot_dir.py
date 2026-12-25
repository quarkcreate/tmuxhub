#!/usr/bin/env python3
"""目录快照（run_tests.sh 用）：文件相对路径/大小/mtime；可排除多个相对路径前缀。"""
import json
import os
import sys


def backup_excludes(hub_root):
    """生产备份守卫豁免：legacy-proto.git、agenthub.git 和已登记项目 <名>.git。"""
    root = os.path.expanduser(hub_root)
    out = ["legacy-proto.git", "agenthub.git"]
    try:
        with open(os.path.join(root, "projects.json")) as f:
            names = (json.load(f).get("projects") or {}).keys()
        out += [str(n) + ".git" for n in names if n]
    except (OSError, ValueError):
        pass
    return out


def snapshot(path, exclude=(), only_repos=False):
    p = os.path.expanduser(path)
    if not os.path.exists(p):
        return "ABSENT"
    if isinstance(exclude, str):
        exclude = [exclude] if exclude else []
    excludes = [e for e in exclude if e]
    rows = []
    for root, dirs, files in os.walk(p):
        for f in files:
            fp = os.path.join(root, f)
            rel = os.path.relpath(fp, p)
            if only_repos and rel.split(os.sep, 1)[0].rsplit(".", 1)[-1] != "git":
                continue
            if any(rel == e or rel.startswith(e + os.sep) for e in excludes):
                continue
            try:
                st = os.stat(fp)
                rows.append([rel, st.st_size, int(st.st_mtime)])
            except OSError:
                rows.append([rel, -1, -1])
    return json.dumps({"exists": True, "files": sorted(rows)}, ensure_ascii=False)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--backup-excludes":
        print("\n".join(backup_excludes(sys.argv[2])))
    else:
        args = sys.argv[1:]
        only_repos = bool(args and args[0] == "--repos")
        if only_repos:
            args = args[1:]
        excludes = []
        for arg in args[1:]:
            excludes.extend(x for x in arg.splitlines() if x)
        print(snapshot(args[0], excludes, only_repos))
