"""测试临时根只在这里决定：util.py、run_tests.sh、browser/_test_env.js 都用它。直接运行会打印路径。

HUB_TEST_BASE > /tmp/agenthub-tmp（只给不是 Mac 的机器；Mac 上必须自己指定 HUB_TEST_BASE）。
测试会删这个目录里面的东西，所以太大的目录（/、家目录、它们的上级、装着真实备份的目录、仓库自己）一律拒绝。
"""
import json
import os
import pwd
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OTHER_BASE = Path("/tmp/agenthub-tmp")


def _account_home():
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()  # 不看 $HOME：有的测试会把它换成临时目录


def real_backup():
    """正在用的备份目录：HUB_REAL_BACKUP_DIR，否则读 ~/tmuxhub 或 ~/agenthub 里 config.json 的 backup_dir；没有返回 None。"""
    value = os.environ.get("HUB_REAL_BACKUP_DIR")
    if not value:
        for name in ("tmuxhub", "agenthub"):
            try:
                value = json.loads((_account_home() / name / "config.json").read_text(encoding="utf-8")).get("backup_dir")
            except (OSError, ValueError, AttributeError):
                continue
            if value:
                break
    return Path(value).expanduser().resolve() if value else None


def check(base):
    p = Path(base).expanduser().resolve()
    home = _account_home()
    system = {Path(x).resolve() for x in ("/tmp", "/var/tmp", "/var/folders")}  # Mac 上 /tmp 其实是 /private/tmp
    if len(p.parts) < 3 or p in system or p == REPO or REPO in p.parents:
        raise SystemExit(f"测试临时根不能用这个目录：{p}")
    for keep in [x for x in (home, home / "tmuxhub", home / "agenthub", real_backup()) if x]:
        if p == keep or p in keep.parents or (keep != home and keep in p.parents):
            raise SystemExit(f"测试临时根不能用这个目录（里面有真实数据）：{p}")
    return p


def choose(env=None, mac=None, other_base=None):
    env = os.environ.get("HUB_TEST_BASE") if env is None else env
    mac = sys.platform == "darwin" if mac is None else mac
    if str(env or "").strip():
        return check(str(env).strip())
    if mac:
        raise SystemExit("请先用环境变量 HUB_TEST_BASE 指定测试临时目录"
                         "（例如 export HUB_TEST_BASE=/tmp/agenthub-tmp；Mac 上不自动选）")
    return check(other_base or OTHER_BASE)


if __name__ == "__main__":
    print(real_backup() or "" if "--real-backup" in sys.argv else choose())
