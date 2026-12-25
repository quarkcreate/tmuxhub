"""安装目录在哪：hub、面板、设置、状态栏都用这一处规则（hooks.py 要能单独运行，自带一份相同的）。

1. TMUXHUB_ROOT，其次旧名字 AGENTHUB_ROOT；两个都设了又指向不同地方就报错，不猜。
2. 都没设：~/tmuxhub 装过就用它，否则 ~/agenthub 装过就用它，都没有则用 ~/tmuxhub。
“装过”看里面有没有安装数据：在家目录 git clone 也会多出一个 ~/tmuxhub，那只是源码。
"""
import os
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
NEW_NAME = "tmuxhub"
OLD_NAME = "agenthub"
ENV_NEW = "TMUXHUB_ROOT"
ENV_OLD = "AGENTHUB_ROOT"
MARKERS = ("projects.json", "config.json", "agents.json")


def is_install(path):
    return any(os.path.isfile(os.path.join(str(path), m)) for m in MARKERS)


def default_root(home=None):
    home = str(home or os.path.expanduser("~"))
    new, old = os.path.join(home, NEW_NAME), os.path.join(home, OLD_NAME)
    if not is_install(new) and is_install(old):
        return Path(old)
    return Path(new)


def _same(a, b):
    return os.path.realpath(os.path.expanduser(a)) == os.path.realpath(os.path.expanduser(b))


def find_root(env=None):
    env = os.environ if env is None else env
    new, old = env.get(ENV_NEW), env.get(ENV_OLD)
    if new and old and not _same(new, old):
        raise SystemExit(_t("环境变量 {}（{}）和 {}（{}）指向不同目录，"
                         "不知道该用哪个，没有执行。请只留一个，或把两个设成一样",
                           ENV_NEW, new, ENV_OLD, old))
    return Path(new or old or default_root())


def env_pairs(root):
    """启动会话和后台进程时两个名字都给：旧脚本认旧名字，新代码认新名字。"""
    return {ENV_NEW: str(root), ENV_OLD: str(root)}
