#!/bin/sh
# tmuxhub 一条命令安装：检查依赖、取最新 tag、调用 install.sh，并准备 iTerm 配置。
# 只用用户权限；不 sudo、不改用户已有 iTerm 偏好、不 push。
set -eu

REPO_URL="${TMUXHUB_REPO_URL:-https://github.com/quarkcreate/tmuxhub.git}"
RAW_URL="${TMUXHUB_RAW_URL:-https://raw.githubusercontent.com/quarkcreate/tmuxhub/main/bootstrap.sh}"
# 安装目录规则和 hubroot.py 一致：TMUXHUB_ROOT，其次旧名字 AGENTHUB_ROOT；都没设时沿用已装好的老目录 ~/agenthub。
# “装过”看里面有没有安装数据：在家目录 git clone 也会多出一个 ~/tmuxhub，那只是源码。
is_install() { [ -f "$1/projects.json" ] || [ -f "$1/config.json" ] || [ -f "$1/agents.json" ]; }
default_root() {
  if is_install "$HOME/agenthub" && ! is_install "$HOME/tmuxhub"; then printf '%s' "$HOME/agenthub"
  else printf '%s' "$HOME/tmuxhub"; fi
}
real_dir() { (cd "$1" 2>/dev/null && pwd -P) || printf '%s' "$1"; }
# 语言和 hubi18n.py、hubconfig.py 一致：HUB_LANG，其次设置里选过的；老安装没有这一项，沿用中文；其余看系统语言。
pick_lang() {
  case "${HUB_LANG:-}" in zh|en) printf '%s' "$HUB_LANG"; return 0;; esac
  if [ -f "$ROOT/config.json" ] && grep -q '"lang"[[:space:]]*:' "$ROOT/config.json" 2>/dev/null; then
    _l=$(sed -n 's/.*"lang": *"\([a-z]*\)".*/\1/p' "$ROOT/config.json" 2>/dev/null | head -n 1)
    case "$_l" in zh|en) printf '%s' "$_l"; return 0;; esac
  elif is_install "$ROOT"; then printf 'zh'; return 0
  fi
  _l=""
  for _v in "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}"; do
    case "$_v" in ''|C|C.*|POSIX|POSIX.*) ;; *) _l="$_v"; break;; esac
  done
  if [ -z "$_l" ] && [ -x /usr/bin/defaults ]; then
    _l=$(/usr/bin/defaults read -g AppleLanguages 2>/dev/null | tr -d ' "(),' | grep -v '^$' | head -n 1 || true)
  fi
  case "$_l" in zh*|ZH*|Zh*) printf 'zh';; *) printf 'en';; esac
}
# 每句话带中英两份：m "中文" "英文"
m() { if [ "$L" = en ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
say() { if [ "$L" = en ] && [ $# -ge 2 ]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi; }
warn() { printf '%s%s\n' "$(m '提示：' 'Note: ')" "$(m "$1" "${2:-$1}")" >&2; }
die() { printf '%s%s\n' "$(m '错误：' 'Error: ')" "$(m "$1" "${2:-$1}")" >&2; exit 1; }
if [ -n "${TMUXHUB_ROOT:-}" ] && [ -n "${AGENTHUB_ROOT:-}" ] && [ "$(real_dir "$TMUXHUB_ROOT")" != "$(real_dir "$AGENTHUB_ROOT")" ]; then
  ROOT="$TMUXHUB_ROOT"; L=$(pick_lang)
  die "环境变量 TMUXHUB_ROOT（${TMUXHUB_ROOT}）和 AGENTHUB_ROOT（${AGENTHUB_ROOT}）指向不同目录，没有安装。请只留一个。" \
    "TMUXHUB_ROOT (${TMUXHUB_ROOT}) and AGENTHUB_ROOT (${AGENTHUB_ROOT}) point to different directories. Nothing was installed; keep only one of them."
fi
ROOT="${TMUXHUB_ROOT:-${AGENTHUB_ROOT:-$(default_root)}}"
L=$(pick_lang)
ITERM_APP="${TMUXHUB_ITERM_APP:-/Applications/iTerm.app}"
YES=0
NO_ITERM=0
SRC_OPT=""
REF=""
SRC=""
LOCAL=0
CREATED_SRC=0
DONE=0
TMP_ERR=""


OS_NAME=$(uname -s 2>/dev/null || echo Darwin)
IS_LINUX=0
case "$OS_NAME" in
  Linux*) IS_LINUX=1;;
esac

usage() {
  if [ "$IS_LINUX" = 1 ]; then
    if [ "$L" = en ]; then
      cat <<'U'
Usage: sh bootstrap.sh [options]
  --yes          do not ask; on Linux this only prints the apt/dnf commands and never runs sudo for you
  --no-iterm     do not install or set up iTerm2 (ignored on Linux)
  --src <dir>    source directory (default ~/tmuxhub-src; cloned if it does not exist)
  --ref <tag|commit>  use this tag or commit of 7 to 40 hexadecimal digits (default: the latest v* tag)
  -h, --help     show this help
U
    else
      cat <<'U'
用法: sh bootstrap.sh [选项]
  --yes          不询问；Linux 下只打印 apt/dnf 安装命令，不会替你 sudo
  --no-iterm     不安装/不配置 iTerm2（Linux 忽略）
  --src <目录>   源码目录（默认 ~/tmuxhub-src；不存在则 clone）
  --ref <标签|提交>  固定到指定 tag 或 7-40 位十六进制提交（默认最新 v* tag）
  -h, --help     显示帮助
U
    fi
  else
    if [ "$L" = en ]; then
      cat <<'U'
Usage: sh bootstrap.sh [options]
  --yes          do not ask; install missing dependencies (if Homebrew itself is missing, only its official command is printed)
  --no-iterm     do not install or set up iTerm2
  --src <dir>    source directory (default ~/tmuxhub-src; cloned if it does not exist)
  --ref <tag|commit>  use this tag or commit of 7 to 40 hexadecimal digits (default: the latest v* tag)
  -h, --help     show this help
U
    else
      cat <<'U'
用法: sh bootstrap.sh [选项]
  --yes          不询问，直接安装缺失依赖（Homebrew 本身缺失仍只打印官方命令）
  --no-iterm     不安装/不配置 iTerm2
  --src <目录>   源码目录（默认 ~/tmuxhub-src；不存在则 clone）
  --ref <标签|提交>  固定到指定 tag 或 7-40 位十六进制提交（默认最新 v* tag）
  -h, --help     显示帮助
U
    fi
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=1; shift;;
    --no-iterm) NO_ITERM=1; shift;;
    --src)
      [ $# -ge 2 ] || die "--src 后面要跟目录" \
        "--src needs a directory"
      SRC_OPT="$2"; shift 2;;
    --ref)
      [ $# -ge 2 ] || die "--ref 后面要跟标签或提交号" \
        "--ref needs a tag or commit"
      REF="$2"; shift 2;;
    -h|--help) usage; exit 0;;
    *) die "未知参数：$1（用 --help 查看）" \
      "Unknown option: $1 (see --help)";;
  esac
done

cleanup() {
  if [ "$CREATED_SRC" = 1 ] && [ "$DONE" = 0 ] && [ -n "$SRC" ] && [ -d "$SRC" ]; then
    rm -rf "$SRC"
  fi
  if [ -n "$TMP_ERR" ]; then rm -f "$TMP_ERR"; fi
  return 0
}
trap cleanup EXIT HUP INT TERM

# 如果脚本就在源码目录里（git clone 后运行），直接用；否则 clone 到 ~/tmuxhub-src。
SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd || pwd)
if [ -f "$SELF_DIR/install.sh" ]; then
  SRC="$SELF_DIR"
  LOCAL=1
fi

if [ "$IS_LINUX" = 1 ]; then
  # ---- Linux 依赖：只打印 apt/dnf 命令，绝不替用户 sudo ----
  need=""
  need_required=""
  for c in tmux python3 git; do
    if ! command -v "$c" >/dev/null 2>&1; then
      need="$need $c"
      need_required="$need_required $c"
    fi
  done
  if [ -n "$need" ]; then
    say "检查到还没装的组件：" \
      "These components are not installed yet:"
    for c in $need; do
      case "$c" in
        tmux) say "  - tmux（必装，需要 3.0 或更高）" \
          "  - tmux (required, 3.0 or later)";;
        python3) say "  - python3（必装，需要 3.10 或更高）" \
          "  - python3 (required, 3.10 or later)";;
        git) say "  - git（必装）" \
          "  - git (required)";;
      esac
    done
    if command -v apt-get >/dev/null 2>&1; then
      say "本脚本不会替你运行 sudo；请自己执行：" \
        "This script does not run sudo for you. Run this yourself:"
      say "  sudo apt-get update"
      say "  sudo apt-get install -y${need_required}"
    elif command -v apt >/dev/null 2>&1; then
      say "本脚本不会替你运行 sudo；请自己执行：" \
        "This script does not run sudo for you. Run this yourself:"
      say "  sudo apt update"
      say "  sudo apt install -y${need_required}"
    elif command -v dnf >/dev/null 2>&1; then
      say "本脚本不会替你运行 sudo；请自己执行：" \
        "This script does not run sudo for you. Run this yourself:"
      say "  sudo dnf install -y${need_required}"
    else
      say "没有找到 apt-get 或 dnf；请用系统包管理器安装：${need_required}" \
        "apt-get and dnf were not found. Use your system's package manager to install:${need_required}"
    fi
    say "装好后重新运行本脚本。" \
      "Then run this script again."
    exit 1
  fi
  NO_ITERM=1
else
# ---- Homebrew ----
if ! command -v brew >/dev/null 2>&1; then
  say "没有找到 Homebrew。请先自己运行下面这条官方安装命令（需要你输入密码，安装脚本不会替你执行）：" \
    "Homebrew was not found. First run its official install command below yourself (it asks for your password; this script does not run it for you):"
  say '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  say "装好后重新打开终端，再运行一次本脚本。" \
    "When it finishes, open a new terminal and run this script again."
  exit 1
fi

# ---- 依赖清单 ----
need=""
need_required=""
for c in tmux python3 git; do
  if ! command -v "$c" >/dev/null 2>&1; then
    need="$need $c"
    need_required="$need_required $c"
  fi
done
need_iterm=0
if [ "$IS_LINUX" = 0 ] && [ "$NO_ITERM" = 0 ] && [ ! -e "$ITERM_APP" ]; then
  need_iterm=1
  need="$need iTerm2"
fi

if [ -n "$need" ]; then
  say "检查到还没装的组件：" \
    "These components are not installed yet:"
  for c in $need; do
    case "$c" in
      tmux) say "  - tmux（必装，命令：brew install tmux）" \
        "  - tmux (required: brew install tmux)";;
      python3) say "  - python3（必装，命令：brew install python3）" \
        "  - python3 (required: brew install python3)";;
      git) say "  - git（必装，命令：brew install git，或 xcode-select --install）" \
        "  - git (required: brew install git, or xcode-select --install)";;
      iTerm2) say "  - iTerm2（可选，用标签页看会话：brew install --cask iterm2）" \
        "  - iTerm2 (optional, shows sessions in tabs: brew install --cask iterm2)";;
    esac
  done
  do_install=0
  if [ "$YES" = 1 ]; then
    do_install=1
  else
    m '是否现在用 Homebrew 安装？输入 y 安装，其它键跳过：' 'Install them with Homebrew now? Type y to install, anything else to skip: '
    ans=""
    if ! read ans; then ans=""; fi
    case "$ans" in y|Y|yes|YES) do_install=1;; esac
  fi
  if [ "$do_install" = 1 ]; then
    pkgs=""
    for c in tmux python3 git; do
      case " $need " in *" $c "*) pkgs="$pkgs $c";; esac
    done
    if [ -n "$pkgs" ]; then
      say "安装：brew install$pkgs" \
        "Installing: brew install$pkgs"
      if ! brew install $pkgs; then
        die "依赖安装失败。请手动运行：brew install${pkgs}；修好后可重复运行本脚本。" \
          "Could not install the dependencies. Run this yourself: brew install${pkgs}. Then run this script again."
      fi
    fi
    if [ "$need_iterm" = 1 ]; then
      say "安装：brew install --cask iterm2" \
        "Installing: brew install --cask iterm2"
      if ! brew install --cask iterm2; then
        warn "iTerm2 没装上（不影响 tmuxhub 基本使用）；可稍后运行 brew install --cask iterm2。" \
          "iTerm2 was not installed (tmuxhub still works without it). You can run brew install --cask iterm2 later."
      fi
    fi
  else
    if [ -n "$need_required" ]; then
      say "还缺必装组件。请先运行：brew install$need_required" \
        "Required components are still missing. First run: brew install$need_required"
      say "装好后重新运行本脚本。" \
        "Then run this script again."
      exit 1
    fi
    warn "跳过 iTerm2；之后可运行 brew install --cask iterm2，或加 --no-iterm 永久跳过。" \
      "Skipping iTerm2. You can run brew install --cask iterm2 later, or add --no-iterm to always skip it."
    NO_ITERM=1
  fi
fi
fi

# ---- 取源码并固定到最新 tag（已在源码目录里则直接用） ----
if [ -z "$SRC" ]; then
  SRC="$SRC_OPT"
  if [ -z "$SRC" ]; then  # 以前下载过的源码目录接着用
    SRC="$HOME/tmuxhub-src"
    if [ ! -e "$SRC" ] && [ -f "$HOME/agenthub-src/install.sh" ]; then SRC="$HOME/agenthub-src"; fi
  fi
  if [ -e "$SRC" ]; then
    [ -f "$SRC/install.sh" ] || die "目录已存在但不是 tmuxhub 源码：${SRC}。换个 --src 目录，或先移走它。" \
      "The directory exists but does not contain the tmuxhub source: ${SRC}. Use a different --src directory, or move it away first."
  else
    parent=$(dirname "$SRC")
    mkdir -p "$parent"
    TMP_ERR=$(mktemp "${TMPDIR:-/tmp}/tmuxhub-clone.XXXXXX")
    say "下载 tmuxhub 源码到：$SRC" \
      "Downloading the tmuxhub source to: $SRC"
    CREATED_SRC=1
    if ! GIT_TERMINAL_PROMPT=0 git clone --quiet "$REPO_URL" "$SRC" >/dev/null 2>"$TMP_ERR"; then
      errtext=$(cat "$TMP_ERR" 2>/dev/null || true)
      code="000"
      if command -v curl >/dev/null 2>&1; then
        code=$(curl -s -o /dev/null -w '%{http_code}' "$RAW_URL" 2>/dev/null || echo 000)
      fi
      say "下载失败（HTTP ${code}）。请检查网络和仓库地址，稍后重试。" \
        "Download failed (HTTP ${code}). Check your network and the repository address, then try again later."
      say "也可以在浏览器里下载源码包，解压后在目录里运行：sh bootstrap.sh" \
        "You can also download the source archive in a browser, unpack it, and run in that directory: sh bootstrap.sh"
      [ -n "$errtext" ] && say "git 说：$(printf '%s' "$errtext" | tail -n 3)" \
        "git said: $(printf '%s' "$errtext" | tail -n 3)"
      exit 1
    fi
    say "已下载源码。" \
      "Source downloaded."
  fi
  # 已存在的源码目录：选版本前先拉取最新 tag（否则只能看到上次 clone 时的旧版本）；失败只提示，继续用本地已有标签
  if [ "${CREATED_SRC:-0}" != 1 ] && [ -e "$SRC/.git" ]; then
    if ! GIT_TERMINAL_PROMPT=0 git -C "$SRC" fetch --tags --quiet 2>/dev/null; then
      warn "拉取最新版本标签失败（可能没联网或没登录 GitHub）；继续使用本地已有的版本标签。" \
        "Could not fetch the latest version tags (you may be offline or not signed in to GitHub). Using the version tags already here."
    fi
  fi
  if [ -n "$REF" ]; then
    # 只接受已存在的 tag 或 7-40 位十六进制提交；不做任何 shell 拼接
    is_hex=1
    case "$REF" in
      *[!0-9a-fA-F]*) is_hex=0;;
    esac
    n=${#REF}
    if git -C "$SRC" rev-parse --verify --quiet "refs/tags/$REF" >/dev/null 2>&1; then
      target="refs/tags/$REF"
      label=$(m "标签 $REF" "tag $REF")
    elif [ "$is_hex" = 1 ] && [ "$n" -ge 7 ] && [ "$n" -le 40 ]; then
      if ! git -C "$SRC" rev-parse --verify --quiet "${REF}^{commit}" >/dev/null 2>&1; then
        die "找不到提交 ${REF}。请检查提交号，或改用已存在的 tag。" \
          "Commit ${REF} was not found. Check it, or use an existing tag."
      fi
      target="$REF"
      label=$(m "提交 $REF" "commit $REF")
    else
      die "找不到标签 ${REF}。--ref 只接受已存在的标签，或 7-40 位十六进制提交号。" \
        "Tag ${REF} was not found. --ref accepts only an existing tag or a commit of 7 to 40 hexadecimal digits."
    fi
    if ! git -C "$SRC" checkout -q "$target"; then
      die "切换到 $label 失败。源码目录可能被手动改过；请重新 clone 到新目录再装。" \
        "Could not switch to $label. The source directory may have been changed by hand; clone it again into a new directory, then install."
    fi
    say "使用版本：$label" \
      "Using version: $label"
  else
    tag=$(git -C "$SRC" tag -l 'v*' --sort=-v:refname | head -n 1)
    [ -n "$tag" ] || die "源码里没有 v* 版本 tag，无法固定版本。请更新源码或改用正式 tag。" \
      "The source has no v* version tag, so a version cannot be selected. Update the source or use a release tag."
    if ! git -C "$SRC" checkout -q "tags/$tag"; then
      die "切换到版本 $tag 失败。源码目录可能是手动改过的；请重新 clone 到新目录再装。" \
        "Could not switch to version $tag. The source directory may have been changed by hand; clone it again into a new directory, then install."
    fi
    say "使用版本：$tag" \
      "Using version: $tag"
  fi
fi
if [ "$LOCAL" = 1 ] && [ -n "$REF" ]; then
  warn "当前已在源码目录里运行，--ref 会被忽略（不会改动你的工作区）；要固定版本请先 clone 到新目录再加 --ref。" \
    "Running from the source directory, so --ref is ignored (your working tree is not changed). To select a version, clone into a new directory first, then add --ref."
fi

[ -f "$SRC/install.sh" ] || die "源码目录里没有 install.sh：$SRC" \
  "There is no install.sh in the source directory: $SRC"
say "开始安装 tmuxhub（安装目录：${ROOT}）" \
  "Installing tmuxhub (install directory: ${ROOT})"
if ! TMUXHUB_ROOT="$ROOT" AGENTHUB_ROOT="$ROOT" TMUXHUB_BOOTSTRAP=1 sh "$SRC/install.sh"; then
  if [ "$IS_LINUX" = 1 ]; then
    die "安装没有完成（原因见上面）。上面提到的 hub 命令如果找不到，请用完整路径：$HOME/.local/bin/hub。请把上面的错误复制下来，发给帮你安装 tmuxhub 的人，或贴到项目 Issues；修复后可重复运行本脚本，不会重复安装已有文件。" \
      "The installation did not finish (see the reason above). If the hub command mentioned above is not found, use its full path: $HOME/.local/bin/hub. Copy the errors above and send them to whoever is helping you install tmuxhub, or post them in the project's Issues. Once fixed, you can safely run this script again."
  else
    die "安装脚本执行失败。请把上面的错误复制下来，发给帮你安装 tmuxhub 的人，或贴到项目 Issues；修复后可重复运行本脚本，不会重复安装已有文件。" \
      "The installer failed. Copy the errors above and send them to whoever is helping you install tmuxhub, or post them in the project's Issues. Once fixed, you can safely run this script again."
  fi
fi

# ---- 登录 shell PATH：新电脑默认没有 ~/.local/bin ----
PATH_READY=0
LOCAL_BIN="$HOME/.local/bin"
LOGIN_PATH=""
PROFILE_NAME=".zprofile"
if [ "$IS_LINUX" = 1 ]; then
  LOGIN_SHELL="${SHELL:-/bin/sh}"
  LOGIN_NAME="${LOGIN_SHELL##*/}"
  case "$LOGIN_NAME" in
    zsh) PROFILE_NAME=".zprofile";;
    bash) PROFILE_NAME=".bashrc";;
    *) PROFILE_NAME=".profile";;
  esac
  case "$LOGIN_NAME" in
    zsh)
      if command -v zsh >/dev/null 2>&1; then
        LOGIN_PATH=$(zsh -lc 'print -rn -- "$PATH"' 2>/dev/null || true)
      fi;;
    bash)
      if command -v bash >/dev/null 2>&1; then
        LOGIN_PATH=$(bash -lc 'printf "%s" "$PATH"' 2>/dev/null || true)
      fi;;
    sh)
      if command -v sh >/dev/null 2>&1; then
        LOGIN_PATH=$(sh -lc 'printf "%s" "$PATH"' 2>/dev/null || true)
      fi;;
    *)
      if [ -x "$LOGIN_SHELL" ]; then
        LOGIN_PATH=$("$LOGIN_SHELL" -lc 'printf "%s" "$PATH"' 2>/dev/null || true)
      fi;;
  esac
else
  if command -v zsh >/dev/null 2>&1; then
    LOGIN_PATH=$(zsh -lc 'print -rn -- "$PATH"' 2>/dev/null || true)
  fi
fi
[ -n "$LOGIN_PATH" ] || LOGIN_PATH="$PATH"
case ":$LOGIN_PATH:" in
  *":$LOCAL_BIN:"*) PATH_READY=1;;
esac
if [ "$PATH_READY" = 1 ]; then
  :
else
  zp="$HOME/$PROFILE_NAME"
  if [ -f "$zp" ] && grep -Eq '# (tmuxhub|agenthub)' "$zp" 2>/dev/null; then
    say "PATH 提示：~/${PROFILE_NAME} 已有配置；新开一个终端生效，或现在运行 $LOCAL_BIN/hub web。" \
      "PATH: ~/${PROFILE_NAME} is already set up. Open a new terminal for it to take effect, or run $LOCAL_BIN/hub web now."
  else
    if python3 - "$zp" <<'PY'
import os, sys
p = sys.argv[1]
line = 'export PATH="$HOME/.local/bin:$PATH"  # tmuxhub'
try:
    with open(p, "rb") as f:
        old = f.read()
except FileNotFoundError:
    old = b""
if b"# tmuxhub" in old or b"# agenthub" in old:
    print("exists")
    raise SystemExit(0)
fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
with os.fdopen(fd, "ab") as f:
    if old and not old.endswith(b"\n"):
        f.write(b"\n")
    f.write(line.encode("utf-8") + b"\n")
print("added")
PY
    then
      say "已把 ~/.local/bin 加进 ~/${PROFILE_NAME}（带 # tmuxhub 标记）；新开一个终端生效，" \
        "Added ~/.local/bin to ~/${PROFILE_NAME} (marked with # tmuxhub). Open a new terminal for it to take effect,"
      say "或现在直接运行 $LOCAL_BIN/hub web。" \
        "or run $LOCAL_BIN/hub web now."
    else
      warn "没能写入 ~/${PROFILE_NAME}（不影响已安装文件）。可手动把下面一行加进去：" \
        "Could not write to ~/${PROFILE_NAME} (the installed files are not affected). You can add this line yourself:"
      say '  export PATH="$HOME/.local/bin:$PATH"  # tmuxhub'
    fi
  fi
fi

# ---- iTerm2 动态配置：只写自己的一个文件，不改用户已有偏好 ----
iter_ready=0
if [ "$IS_LINUX" = 0 ] && [ "$NO_ITERM" = 0 ] && [ -e "$ITERM_APP" ]; then
  script="$ROOT/attach-tabs.command"
  shq() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
  {
    printf '#!/bin/sh\n'
    printf 'export TMUXHUB_ROOT=%s\n' "$(shq "$ROOT")"
    printf 'export AGENTHUB_ROOT=%s\n' "$(shq "$ROOT")"
    printf 'exec %s attach --tabs\n' "$(shq "$ROOT/hub")"
  } > "$script"
  chmod 755 "$script"
  prof_dir="$HOME/Library/Application Support/iTerm2/DynamicProfiles"
  mkdir -p "$prof_dir"
  prof="$prof_dir/tmuxhub.json"
  # 老安装的配置文件接着用同一个：两个文件里 Guid 相同，iTerm 会报重复
  if [ ! -e "$prof" ] && grep -q '"AgentHub' "$prof_dir/agenthub.json" 2>/dev/null; then prof="$prof_dir/agenthub.json"; fi
  if [ -e "$prof" ] && ! grep -Eq '"(tmuxhub|AgentHub) ' "$prof" 2>/dev/null; then
    warn "已存在非本产品的 ${prof}，跳过 iTerm 动态配置，未改动它。" \
      "${prof} exists and does not belong to tmuxhub, so the iTerm profile was skipped and the file was not changed."
  else
    profile_cmd="$(shq "$script")"
    if python3 - "$profile_cmd" "$prof" "$ROOT" "$(m "tmuxhub 标签页" "tmuxhub tabs")" <<'PY'
import json, sys
cmd, out, root, title = sys.argv[1:5]
data = {"Profiles": [{
    "Name": title,
    "Guid": "A6E1B0C2-3F4D-4E5A-9B6C-7D8E9F0A1B2C",
    "Custom Command": "Yes",
    "Command": cmd,
    "Working Directory": root,
    "Terminal Type": "xterm-256color",
}]}
with open(out, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY
    then
      iter_ready=1
      say "已准备 iTerm2 配置：$prof" \
        "iTerm2 profile ready: $prof"
    else
      warn "iTerm2 配置写入失败（不影响基本使用）。可稍后在面板里用“在 iTerm 打开”。" \
        "Could not write the iTerm2 profile (tmuxhub still works without it). You can use Open in iTerm in the panel later."
    fi
  fi
fi

# ---- 结尾中文提示 ----
port=$(cat "$ROOT/.ui_port" 2>/dev/null || echo 8765)
say ""
say "安装完成。下一步：" \
  "Installation finished. Next steps:"
if [ "$PATH_READY" = 1 ]; then
  say "  1) 打开面板：在终端运行 hub web（会带本机 token 打开 http://127.0.0.1:$port/）" \
    "  1) Open the panel: run hub web in a terminal (it opens http://127.0.0.1:$port/ with this computer's token)"
else
  say "  1) 新开一个终端后运行 hub web；或现在直接运行 $LOCAL_BIN/hub web（带 token 打开 http://127.0.0.1:$port/）" \
    "  1) Open a new terminal and run hub web, or run $LOCAL_BIN/hub web now (it opens http://127.0.0.1:$port/ with the token)"
fi
say "  2) 第一次打开会弹出“开始使用”向导：填项目名和工作目录，选好模型就能建" \
  "  2) The first time, the Get started guide opens: enter a project name and working directory, choose a model, and create it"
say "  3) 已登录的 Claude、本机 ollama 可以直接选；其他厂商先点「去快速接入」粘贴 API Key" \
  "  3) A signed-in Claude and local ollama can be selected right away; for other providers, click Go to Quick connect first and paste an API key"
if [ "$IS_LINUX" = 1 ]; then
  say "     （Key 只存系统密钥库，不进对话和日志）" \
    "     (keys are stored only in the system keyring, never in conversations or logs)"
  say "  4) 查看会话：在终端运行 tmux attach -t 会话名" \
    "  4) View a session: run tmux attach -t <session name> in a terminal"
else
  say "     （Key 只存 macOS 钥匙串，不进对话和日志）" \
    "     (keys are stored only in the macOS Keychain, never in conversations or logs)"
  if [ "$iter_ready" = 1 ]; then
    say "  4) iTerm：在 iTerm 的 Profiles 里选「tmuxhub 标签页」；第一次可能弹“自动化/控制 iTerm”授权，" \
      "  4) iTerm: choose tmuxhub tabs under Profiles in iTerm. The first time, macOS may ask for permission to control iTerm;"
    say "     请在系统设置里允许，脚本不会绕过。" \
      "     allow it in System Settings. This script does not bypass it."
  else
    say "  4) iTerm：未配置（没安装或用了 --no-iterm）；之后可 brew install --cask iterm2 再重跑本脚本。" \
      "  4) iTerm: not set up (not installed, or --no-iterm was used). You can run brew install --cask iterm2 later, then run this script again."
  fi
fi
say "  卸载：见 README「停用 / 卸载」；可重复运行本脚本，已装好的不会重复装。" \
  "  To uninstall, see the uninstall section in the README. It is safe to run this script again."
say ""
say "如果某一步失败，按上面的提示修复后重跑即可。" \
  "If a step failed, fix it as described above and run this script again."
DONE=1
