#!/bin/sh
# 一条命令跑全部测试。无网络依赖：测试里用假 security / 假 curl / 假 CLI。
# 安全：测试临时根按 HUB_TEST_BASE > /tmp/agenthub-tmp（Mac 上必须自己指定 HUB_TEST_BASE）；
# 跑完校验 ~/tmuxhub 和 ~/agenthub、真实备份目录（存在时）、默认 tmux 窗口列表未被测试改动。
set -e
cd "$(dirname "$0")"

BASE=$(python3 tests/tmpbase.py) || exit 1   # 选目录和拒绝危险目录只写在这一个文件里
mkdir -p "$BASE" || { echo "错误：测试临时根 $BASE 建不起来" >&2; exit 1; }
BASE=$(cd "$BASE" && pwd)
export HUB_TEST_BASE="$BASE"
export TMPDIR="$BASE"
# 在 hub 会话里手跑时不要把当前项目/会话身份带进测试，也绝不碰默认 tmux
unset HUB_PROJECT HUB_AGENT HUB_SESSION HUB_HELPER HUB_TMUX_SOCKET HUB_UI_PORT
RUN_ROOT=$(mktemp -d "$BASE/tmuxhub-run-root-XXXXXX")
RUN_HOME=$(mktemp -d "$BASE/tmuxhub-run-home-XXXXXX")
unset TMUXHUB_ROOT  # 测试只用一个变量指根目录；两个都设又不一样会被当成冲突
export AGENTHUB_ROOT="$RUN_ROOT"
export HUB_HOME="$RUN_HOME"
# 测试绝不写真实备份/临时目录
export HUB_BACKUP_DIR="$RUN_ROOT/backup"
export HUB_TMP_DIR="$RUN_ROOT/tmp"
# 测试绝不调用真实 osascript 弹系统通知（通知/续跑测试自己换成假命令并打开）
export HUB_NOTIFY=0
export HUB_LANG=zh  # 断言写的是中文；英文另有测试
export HUB_QUOTA_RESUME=0
mkdir -p "$HUB_BACKUP_DIR" "$HUB_TMP_DIR"
# 只清理本轮自建的临时目录；绝不按通配清理整个临时根
cleanup() { rm -rf "$RUN_ROOT" "$RUN_HOME"; }
trap cleanup EXIT

snapshot_dir() {
  python3 "$(dirname "$0")/tests/snapshot_dir.py" "$1" "${2:-}"
}
snapshot_repos() {
  python3 "$(dirname "$0")/tests/snapshot_dir.py" --repos "$1" "${2:-}"
}

default_tmux_windows() {
  tmux list-windows -a -F '#{session_name}:#{window_name}' 2>/dev/null || true
}

REAL_ROOT="$HOME/tmuxhub"; [ -f "$REAL_ROOT/projects.json" ] || REAL_ROOT="$HOME/agenthub"  # 正在用的安装
HOME_BEFORE=$(snapshot_dir "$HOME/tmuxhub"; snapshot_dir "$HOME/agenthub")
TMUX_OK=0
TMUX_BEFORE=""
if command -v tmux >/dev/null 2>&1; then
  TMUX_OK=1
  TMUX_BEFORE=$(default_tmux_windows)
else
  echo "提示：没有 tmux 命令，跳过默认 tmux 窗口前后核对" >&2
fi
BACKUP_DIR=$(python3 tests/tmpbase.py --real-backup)
BACKUP_OK=0
BACKUP_BEFORE=""
if [ -n "$BACKUP_DIR" ] && [ -d "$BACKUP_DIR" ]; then
  BACKUP_OK=1
  # 排除旧原型与已登记项目的定时备份仓库；其它仓库（含测试意外写入）仍严格比对
  BACKUP_EXCLUDES=$(python3 "$(dirname "$0")/tests/snapshot_dir.py" --backup-excludes "$REAL_ROOT")
  BACKUP_BEFORE=$(snapshot_repos "$BACKUP_DIR" "$BACKUP_EXCLUDES")
else
  echo "提示：没有配置真实备份目录（或目录不存在），跳过备份目录前后核对" >&2
fi
python3 -m unittest discover -s tests -v
if command -v node >/dev/null 2>&1; then
  echo "--- 前端纯函数单测（node） ---"
  node tests/web/test_pure.js
  node tests/web/test_i18n.js
fi
HOME_AFTER=$(snapshot_dir "$HOME/tmuxhub"; snapshot_dir "$HOME/agenthub")
TMUX_AFTER=""
if [ "$TMUX_OK" = 1 ]; then TMUX_AFTER=$(default_tmux_windows); fi
BACKUP_AFTER=""
if [ "$BACKUP_OK" = 1 ]; then BACKUP_AFTER=$(snapshot_repos "$BACKUP_DIR" "$BACKUP_EXCLUDES"); fi
rc=0
if [ "$HOME_BEFORE" != "$HOME_AFTER" ]; then
  # 安装目录是正在运行的真实数据目录；后台服务会正常写，不能当测试失败
  echo "提示：$REAL_ROOT 在测试期间有改动（正在用的数据，允许；测试自身仍强制隔离）" >&2
fi
if [ "$BACKUP_OK" = 1 ] && [ "$BACKUP_BEFORE" != "$BACKUP_AFTER" ]; then
  echo "错误：全量测试期间真实备份目录 $BACKUP_DIR 被创建或改动" >&2
  echo "before: $BACKUP_BEFORE" >&2
  echo "after : $BACKUP_AFTER" >&2
  rc=3
fi
if [ "$TMUX_OK" = 1 ] && [ "$TMUX_BEFORE" != "$TMUX_AFTER" ]; then
  echo "错误：全量测试期间默认 tmux 的窗口列表被改动（测试必须用独立 socket）" >&2
  echo "before: $TMUX_BEFORE" >&2
  echo "after : $TMUX_AFTER" >&2
  rc=3
fi
exit $rc
