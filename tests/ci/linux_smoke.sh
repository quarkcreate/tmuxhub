#!/bin/sh
# Ubuntu 冒烟测试：只在 GitHub Actions 的 Linux 机器上跑。
# 它会用当前账号的真 HOME 安装、注册服务、开 tmux 会话、最后卸载，绝不能在开发机上运行。
# 保护条件必须放在最前面：不满足就直接退出，什么都不做。
if [ "$(uname -s 2>/dev/null)" != "Linux" ] || [ "${GITHUB_ACTIONS:-}" != "true" ]; then
  echo "linux_smoke.sh 只在 GitHub Actions 的 Linux 上运行；这里什么都没做，直接退出。" >&2
  exit 2
fi
set +x
set -u

# ---- 外层：整段输出留一份，跑完核对里面没有面板口令 ----
if [ -z "${SMOKE_WORK:-}" ]; then
  SMOKE_WORK=$(mktemp -d "${RUNNER_TEMP:-/tmp}/tmuxhub-smoke.XXXXXX") || exit 1
  export SMOKE_WORK
  { sh "$0"; echo $? > "$SMOKE_WORK/rc"; } 2>&1 | tee "$SMOKE_WORK/output.log"
  rc=$(cat "$SMOKE_WORK/rc" 2>/dev/null || echo 1)
  n=0
  # grep -f 从口令文件读要找的内容：口令不进命令行参数，也不打印
  for tf in "$HOME/tmuxhub/.ui_token" "$SMOKE_WORK"/home*/tmuxhub/.ui_token; do
    [ -s "$tf" ] || continue
    n=$((n + 1))
    if grep -qF -f "$tf" "$SMOKE_WORK/output.log"; then
      echo "失败 [四] 整段输出里出现了面板口令"; rc=1
    fi
  done
  if [ "$n" -gt 0 ] && [ "$rc" = 0 ]; then echo "通过 [四] 整段输出里没有面板口令（核对了 $n 个口令）"; fi
  exit "$rc"
fi

SRC=$(cd "$(dirname "$0")/../.." && pwd)
VERSION=$(cat "$SRC/VERSION")
ROOT="$HOME/tmuxhub"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNITS="tmuxhub.service tmuxhub-ui.service tmuxhub-deliverd.service"
RESULTS="$SMOKE_WORK/results"
: > "$RESULTS"
START=$(date +%s)
unset HUB_PROJECT HUB_AGENT HUB_SESSION HUB_HELPER HUB_HOME HUB_UI_PORT HUB_TMUX_SOCKET HUB_NO_AUTOUP \
      TMUXHUB_ROOT TMUXHUB_TEST_REAL_HOME TMUXHUB_BOOTSTRAP
export LANG=C.UTF-8

export HUB_LANG=zh  # 下面按中文输出核对；英文安装由 test_v140_install 真跑

# ---- 结果记录 ----
pass() { echo "通过 [$1] $2"; echo "pass [$1] $2" >> "$RESULTS"; }
fail() { echo "失败 [$1] $2"; echo "fail [$1] $2" >> "$RESULTS"; }
skip() { echo "没跑 [$1] $2"; echo "skip [$1] $2" >> "$RESULTS"; }
note() { echo "  记录：$*"; }
# 打印任何文件/日志前都先去掉口令（32 位十六进制串和 #token=）
scrub() { sed -E -e 's/[0-9a-fA-F]{32,}/<已隐去>/g' -e 's/(#token=)[^ "]*/\1<已隐去>/g'; }
show() { [ -f "$1" ] && { echo "  ---- $1（最后 ${2:-30} 行）"; tail -n "${2:-30}" "$1" | scrub | sed 's/^/  | /'; }; }
dump_logs() {
  for f in "$ROOT"/log/*.log; do show "$f" 30; done
  if command -v journalctl >/dev/null 2>&1; then
    for u in $UNITS; do
      echo "  ---- journalctl --user -u $u"
      journalctl --user -u "$u" -n 20 --no-pager 2>&1 | scrub | sed 's/^/  | /'
    done
  fi
  command -v tmux >/dev/null 2>&1 && tmux list-windows -a -F '#{session_name}:#{window_name}' 2>&1 | sed 's/^/  | tmux /'
}
# wait_for <秒> <命令...>：每半秒试一次，成功返回 0
wait_for() {
  _n=$(($1 * 2)); shift
  while [ "$_n" -gt 0 ]; do
    "$@" >/dev/null 2>&1 && return 0
    sleep 0.5; _n=$((_n - 1))
  done
  return 1
}
count_procs() { pgrep -f -- "$1" 2>/dev/null | wc -l | tr -d ' '; }
# 按命令行结尾匹配：项目 tmux 里的 _deliverd 是“deliverd --all --once”循环，不算服务进程，单独数
ui_count() { count_procs "$ROOT/ui.py\$"; }
dl_count() { count_procs "$ROOT/hub deliverd --all\$"; }
loop_count() { count_procs "hub[\"']? deliverd --all --once"; }
one_each() { [ "$(ui_count)" = 1 ] && [ "$(dl_count)" = 1 ]; }
unit_active() { [ "$(systemctl --user is-active "$1" 2>/dev/null)" = active ]; }
all_active() { for u in $UNITS; do unit_active "$u" || return 1; done; }

# ---- 假命令 ----
FAKE="$SMOKE_WORK/bin"
SHIM="$SMOKE_WORK/shim"
mkdir -p "$FAKE" "$SHIM"
cp "$SRC/tests/ci/fake/claude" "$FAKE/claude" && chmod +x "$FAKE/claude"
# 临时 HOME 的几步用假 systemctl：记下有没有被调用来启用/启动服务，也保证碰不到真的用户服务
cat > "$SHIM/systemctl" <<EOF
#!/bin/sh
echo "\$*" >> "$SMOKE_WORK/systemctl.calls"
exit 0
EOF
chmod +x "$SHIM/systemctl"
# 在某个临时 HOME 里运行命令
in_home() {
  _h="$1"; shift
  env -u XDG_CONFIG_HOME -u XDG_RUNTIME_DIR HOME="$_h" SHELL=/bin/bash PATH="$SHIM:$FAKE:$PATH" "$@"
}
registered_calls() { grep -E '(^| )(enable|start|restart|daemon-reload)( |$)' "$SMOKE_WORK/systemctl.calls" 2>/dev/null; }

real_units_before=$(ls "$UNIT_DIR" 2>/dev/null | grep -c '^tmuxhub' || true)

# ================ 一、临时 HOME，--no-register ================
H1="$SMOKE_WORK/home1"; mkdir -p "$H1"
: > "$SMOKE_WORK/systemctl.calls"
if in_home "$H1" sh "$SRC/install.sh" --no-register > "$SMOKE_WORK/install1.log" 2>&1; then
  pass 一 "install.sh --no-register 退出码 0"
else
  fail 一 "install.sh --no-register 失败"; show "$SMOKE_WORK/install1.log" 40
fi
R1="$H1/tmuxhub"
missing=""
for f in hub hubprojects.py hubconfig.py hubmodel.py hubquota.py hubstate.py hubplat.py hooks.py statusline.py hubusage.py \
         hubvendor.py ui.py ui.html providers.json HUB.md VERSION CHANGELOG.md README.md run_tests.sh install.sh bootstrap.sh \
         templates/teams.json templates/tmuxhub.service.template templates/tmuxhub-ui.service.template \
         templates/tmuxhub-deliverd.service.template .ui_port; do
  [ -f "$R1/$f" ] || missing="$missing $f"
done
[ -x "$R1/hub" ] || missing="$missing hub(不可执行)"
if [ -z "$missing" ]; then pass 一 "安装目录文件齐全"; else fail 一 "缺文件：$missing"; fi
got=$(in_home "$H1" "$R1/hub" version 2>&1)
if [ "$got" = "tmuxhub $VERSION" ]; then pass 一 "hub version = $got"; else fail 一 "hub version 是“$got”，应为“tmuxhub $VERSION”"; fi
if [ -z "$(registered_calls)" ] && [ "$(count_procs "$R1/")" = 0 ] && [ ! -d "$R1/run" ]; then
  pass 一 "没有注册服务：没调用 systemctl 启用/启动，没有后台进程，没有 run/*.pid"
else
  fail 一 "有注册或后台进程"; registered_calls; pgrep -af -- "$R1/" | scrub
fi
now_units=$(ls "$UNIT_DIR" 2>/dev/null | grep -c '^tmuxhub' || true)
if [ "$now_units" = "$real_units_before" ]; then pass 一 "真实的 $UNIT_DIR 没有多出 unit 文件"
else fail 一 "真实的 $UNIT_DIR 里多出了 tmuxhub unit"; fi

# ================ 二、临时 HOME，不加 --no-register ================
H2="$SMOKE_WORK/home2"; mkdir -p "$H2"
: > "$SMOKE_WORK/systemctl.calls"
if in_home "$H2" sh "$SRC/install.sh" > "$SMOKE_WORK/install2.log" 2>&1; then
  pass 二 "install.sh 退出码 0"
else
  fail 二 "install.sh 失败"; show "$SMOKE_WORK/install2.log" 40
fi
if grep -q "没有注册后台服务" "$SMOKE_WORK/install2.log" && ! grep -qE "已注册|已用 nohup" "$SMOKE_WORK/install2.log"; then
  pass 二 "明说没有注册，也没有说已注册/已启动"
else
  fail 二 "提示不对"; show "$SMOKE_WORK/install2.log" 40
fi
sleep 1
# 临时 HOME 自己的目录里会写好 unit 文件但不注册（和 Mac 一样），真实目录不能多出来
now_units=$(ls "$UNIT_DIR" 2>/dev/null | grep -c '^tmuxhub' || true)
if [ -z "$(registered_calls)" ] && [ "$(count_procs "$H2/tmuxhub/")" = 0 ] && [ "$now_units" = "$real_units_before" ]; then
  pass 二 "没有注册、真实目录没有多出 unit 文件、没有起后台程序"
else
  fail 二 "注册了、起了后台程序或在真实目录写了 unit"; registered_calls; pgrep -af -- "$H2/tmuxhub/" | scrub
fi

# ================ 三、真 HOME 安装并注册 ================
MODE=""
BUS_ERR=$(systemctl --user show-environment 2>&1 >/dev/null); bus_rc=$?
if [ "$bus_rc" = 0 ]; then
  MODE=systemd; note "用户总线可用，按 systemd --user 判断"
else
  MODE=nohup; note "用户总线不可用（退出码 $bus_rc），原文：$(printf '%s' "$BUS_ERR" | head -n 3 | scrub)"
  note "XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-<没有设>}"
fi
INSTALLED=0
if [ -e "$ROOT" ]; then
  fail 三 "$ROOT 装之前就已经存在（前面的步骤碰了真 HOME？）"
elif mkdir -p "$HOME/tmuxhub-src" && git -C "$SRC" archive --format=tar.gz -o "$SMOKE_WORK/pkg.tar.gz" HEAD \
  && tar xzf "$SMOKE_WORK/pkg.tar.gz" -C "$HOME/tmuxhub-src" \
  && PATH="$FAKE:$PATH" sh "$HOME/tmuxhub-src/bootstrap.sh" > "$SMOKE_WORK/install3.log" 2>&1; then
  # 和试装清单走同一条路：安装包解压到 ~/tmuxhub-src，再运行 bootstrap.sh
  INSTALLED=1; pass 三 "解压安装包、运行 bootstrap.sh，退出码 0"
  grep -q "安装完成。下一步：" "$SMOKE_WORK/install3.log" && pass 三 "结尾有下一步说明" || fail 三 "结尾没有下一步说明"
  if "$HOME/.local/bin/hub" doctor > "$SMOKE_WORK/doctor.log" 2>&1; then note "hub doctor 退出码 0"; else note "hub doctor 退出码非 0"; fi
  show "$SMOKE_WORK/install3.log" 40; show "$SMOKE_WORK/doctor.log" 20
else
  fail 三 "真 HOME 安装失败"; show "$SMOKE_WORK/install3.log" 40
fi
if [ "$INSTALLED" = 1 ]; then
  if [ "$MODE" = systemd ]; then
    if wait_for 20 all_active; then pass 三 "三个服务都是 active"
    else
      fail 三 "服务状态不对"; for u in $UNITS; do note "$u: $(systemctl --user is-active "$u" 2>&1)"; done
      show "$SMOKE_WORK/install3.log" 40; dump_logs
    fi
    grep -q "已注册 systemd --user" "$SMOKE_WORK/install3.log" && pass 三 "安装输出写了已注册 systemd" \
      || fail 三 "安装输出没有写已注册 systemd"
  else
    if grep -q "已用 nohup 启动后台服务" "$SMOKE_WORK/install3.log" && ! grep -q "已注册" "$SMOKE_WORK/install3.log"; then
      pass 三 "走了 nohup，没有说已注册"
    else
      fail 三 "应走 nohup 且不能说已注册"; show "$SMOKE_WORK/install3.log" 40
    fi
    if wait_for 15 one_each; then pass 三 "面板和投递器进程各 1 个"
    else fail 三 "进程数不对：ui=$(ui_count) deliverd=$(dl_count)"; dump_logs; fi
  fi
fi

# 开机服务专用的两个变量不能留在 tmux 里，不然以后在会话里 hub up 补不起投递器
if [ "$INSTALLED" = 1 ]; then
  if genv=$(tmux show-environment -g 2>/dev/null); then
    if printf '%s\n' "$genv" | grep -q '^HUB_NO_'; then fail 三 "开机服务的变量漏进了 tmux 环境"
    else pass 三 "开机服务的变量没有漏进 tmux 环境"; fi
  else
    skip 三 "安装后还没有 tmux 服务，变量有没有漏进去没测到"
  fi
fi

# ================ 四、面板 ================
PORT=""; TOKEN=""
# 口令只放在变量里；用 printf（shell 内建）经 stdin 交给 curl，不进进程参数
api() {  # api <有无口令 yes/no> <路径> [curl 参数...]
  _auth="$1"; _path="$2"; shift 2
  if [ "$_auth" = yes ]; then
    printf 'header = "X-UI-Token: %s"\n' "$TOKEN" \
      | curl -s -m 30 -o "$SMOKE_WORK/http.body" -w '%{http_code}' -K - "$@" "http://127.0.0.1:$PORT$_path"
  else
    curl -s -m 10 -o "$SMOKE_WORK/http.body" -w '%{http_code}' "$@" "http://127.0.0.1:$PORT$_path"
  fi
}
panel_up() { [ "$(api no /)" = 200 ]; }
PANEL=0
if [ "$INSTALLED" = 1 ]; then
  PORT=$(tr -dc '0-9' < "$ROOT/.ui_port")
  if wait_for 20 panel_up; then pass 四 "首页 200（端口 $PORT）"; PANEL=1
  else fail 四 "首页打不开（端口 $PORT，最后状态 $(api no /)）"; dump_logs; fi
  if [ "$PANEL" = 1 ]; then
    TOKEN=$(cat "$ROOT/.ui_token" 2>/dev/null)
    [ -n "$TOKEN" ] || fail 四 "没有生成口令文件"
    c=$(api no /api/sidebar); [ "$c" = 403 ] && pass 四 "不带口令访问 /api/sidebar 返回 403" || fail 四 "不带口令返回 $c"
    c=$(api yes /api/sidebar); [ "$c" = 200 ] && pass 四 "带口令返回 200" || fail 四 "带口令返回 $c"
  fi
else
  skip 四 "第三步没有装上"
fi

# ================ 五、假 claude 会话收发一条消息 ================
SESSION_OK=0
boss_running() { tmux capture-pane -p -t hub-smoke:boss 2>/dev/null | grep -q '? for shortcuts'; }
inbox_status() {
  python3 - "$ROOT/projects/smoke/inbox/boss.jsonl" "$1" <<'PY'
import json, sys
try:
    rows = [json.loads(x) for x in open(sys.argv[1], encoding="utf-8") if x.strip()]
except OSError:
    rows = []
print(next((r.get("status", "") for r in rows if sys.argv[2] in str(r.get("text", ""))), "没有这条"))
PY
}
is_delivered() { [ "$(inbox_status "$1")" = delivered ]; }
if [ "$PANEL" = 1 ]; then
  WORKDIR="$HOME/tmuxhub-smoke-work"; mkdir -p "$WORKDIR"
  if "$ROOT/hub" project new smoke --workdir "$WORKDIR" > "$SMOKE_WORK/project.log" 2>&1; then
    # 安装时的 hub up 可能已经拉起过 tmux 服务器；关掉，让它由面板进程重新拉起，
    # 第六步重启面板才测得到“会话不跟着面板一起没”（只在用完即弃的 CI 机器上这么做）
    tmux kill-server >/dev/null 2>&1 || true
    c=$(api yes /api/act -H "Origin: http://127.0.0.1:$PORT" -H 'Content-Type: application/json' \
          --data '{"act":"up","project":"smoke"}')
    if [ "$c" = 200 ] && wait_for 30 boss_running; then
      pass 五 "经面板启动了会话，假 claude 在跑"; SESSION_OK=1
    else
      fail 五 "会话没起来（/api/act 返回 $c）"; scrub < "$SMOKE_WORK/http.body" | head -n 20; dump_logs
      tmux capture-pane -p -t hub-smoke:boss 2>&1 | tail -n 20 | scrub
    fi
  else
    fail 五 "hub project new 失败"; show "$SMOKE_WORK/project.log" 30
  fi
  if [ "$SESSION_OK" = 1 ]; then
    MSG="SMOKE-$$-$(date +%s)"
    "$ROOT/hub" -p smoke send boss "冒烟测试消息 $MSG" > "$SMOKE_WORK/send.log" 2>&1 || show "$SMOKE_WORK/send.log" 10
    if wait_for 40 grep -q "$MSG" "$FAKE/received.log"; then pass 五 "假 claude 收到了消息"
    else fail 五 "假 claude 没收到消息"; dump_logs; fi
    if wait_for 40 is_delivered "$MSG"; then pass 五 "收件箱里状态是 delivered"
    else
      fail 五 "收件箱状态是“$(inbox_status "$MSG")”"
      tmux capture-pane -p -t hub-smoke:boss 2>&1 | tail -n 20 | scrub; dump_logs
    fi
    n=$(grep -c "$MSG" "$FAKE/received.log" 2>/dev/null || true)
    [ "$n" = 1 ] && pass 五 "只投了 1 次" || fail 五 "投了 $n 次"
  fi
else
  skip 五 "面板没起来"
fi

# ================ 六、重启面板，会话还在 ================
names() { tmux list-windows -a -F '#{session_name}:#{window_name}' 2>/dev/null | sort; }
agent_pids() { tmux list-windows -a -F '#{session_name}:#{window_name} #{pane_pid}' 2>/dev/null | grep -v ':_' | sort; }
# missing_from <之前> <之后>：打印“之后”里没有的行
missing_from() { printf '%s\n' "$1" | while IFS= read -r line; do printf '%s\n' "$2" | grep -qxF -- "$line" || printf '%s; ' "$line"; done; }
if [ "$SESSION_OK" = 1 ]; then
  before=$(names); before_pids=$(agent_pids)
  old_ui=$(pgrep -f -- "$ROOT/ui.py" | head -n 1)
  if [ "$MODE" = systemd ]; then
    note "用 systemctl --user restart tmuxhub-ui.service"
    systemctl --user restart tmuxhub-ui.service || fail 六 "restart 命令失败"
  else
    note "走的是 nohup，用重装一次来重启面板"
    PATH="$FAKE:$PATH" sh "$SRC/install.sh" --skip-open > "$SMOKE_WORK/install6.log" 2>&1 \
      || { fail 六 "重装失败"; show "$SMOKE_WORK/install6.log" 30; }
  fi
  if wait_for 20 panel_up; then pass 六 "重启后首页 200"; else fail 六 "重启后面板没起来"; dump_logs; fi
  new_ui=$(pgrep -f -- "$ROOT/ui.py" | head -n 1)
  [ -n "$new_ui" ] && [ "$new_ui" != "$old_ui" ] && pass 六 "面板进程确实换了" || fail 六 "面板进程没有换（$old_ui → $new_ui）"
  sleep 2
  lost=$(missing_from "$before" "$(names)")
  changed=$(missing_from "$before_pids" "$(agent_pids)")
  if [ -n "$before_pids" ] && [ -z "$lost" ] && [ -z "$changed" ]; then pass 六 "tmux 窗口一个没少，会话进程号没变"
  else fail 六 "窗口少了：${lost:-无}；进程换了或没了：${changed:-无}"; names; fi
else
  skip 六 "没有起来的会话"
fi

# ================ 七、再装一次 ================
if [ "$INSTALLED" = 1 ]; then
  if PATH="$FAKE:$PATH" sh "$SRC/install.sh" --skip-open > "$SMOKE_WORK/install7.log" 2>&1; then
    pass 七 "再装一次退出码 0"
  else
    fail 七 "再装一次失败"; show "$SMOKE_WORK/install7.log" 30
  fi
  sleep 3
  if wait_for 15 one_each; then pass 七 "面板和投递器各只有 1 个进程"
  else fail 七 "出现两套或缺了：ui=$(ui_count) deliverd=$(dl_count)"; pgrep -af -- "$ROOT/" | scrub; fi
  if [ "$(loop_count)" = 0 ]; then pass 七 "没有同时多出项目内的 _deliverd 循环（只有一套投递器）"
  else fail 七 "服务投递器之外还有 $(loop_count) 个 _deliverd 循环，两套投递器同时在跑"; pgrep -af -- "deliverd" | scrub | cut -c1-200; fi
  dup=$(tmux list-windows -a -F '#{session_name}:#{window_name}' 2>/dev/null | sort | uniq -d)
  [ -z "$dup" ] && pass 七 "tmux 里没有重名的后台窗口" || fail 七 "重复窗口：$dup"
  if [ "$MODE" = systemd ]; then
    wait_for 15 all_active && pass 七 "三个服务仍是 active" || fail 七 "再装后服务状态不对"
  fi
else
  skip 七 "第三步没有装上（后台程序部分）"
fi
# PATH 标记是 bootstrap.sh 写的。用临时 HOME 连跑两次（临时 HOME 不会注册服务）
H7="$SMOKE_WORK/home7"; mkdir -p "$H7"
ok=1
for i in 1 2; do
  in_home "$H7" sh "$SRC/bootstrap.sh" --no-iterm > "$SMOKE_WORK/boot$i.log" 2>&1 || { ok=0; show "$SMOKE_WORK/boot$i.log" 30; }
done
marks=$(cat "$H7/.bashrc" "$H7/.profile" "$H7/.zprofile" 2>/dev/null | grep -c '# tmuxhub' || true)
if [ "$ok" != 1 ]; then fail 七 "bootstrap.sh 运行失败"
elif [ "$marks" = 1 ]; then pass 七 "bootstrap.sh 跑两次，PATH 标记只有 1 行"
elif [ "$marks" = 0 ]; then skip 七 "登录 PATH 里本来就有 ~/.local/bin，bootstrap 没写标记，重复写没测到"
else fail 七 "PATH 标记写了 $marks 行"; fi

# ================ 八、密钥库 ================
if command -v secret-tool >/dev/null 2>&1 && command -v gnome-keyring-daemon >/dev/null 2>&1 \
   && command -v dbus-run-session >/dev/null 2>&1 && [ -f "$R1/hubplat.py" ]; then
  REAL_ST=$(command -v secret-tool)
  STSHIM="$SMOKE_WORK/stshim"; mkdir -p "$STSHIM"
  # 记下 secret-tool 收到的参数，用来核对假 Key 没走命令行
  cat > "$STSHIM/secret-tool" <<EOF
#!/bin/sh
printf '%s\n' "\$*" >> "$SMOKE_WORK/secret-tool.argv"
exec "$REAL_ST" "\$@"
EOF
  chmod +x "$STSHIM/secret-tool"
  cat > "$SMOKE_WORK/secret.py" <<'PY'
import os, sys, time
sys.path.insert(0, os.environ["SMOKE_ROOT"])
import hubplat
hubplat.SECRET_STORE_TIMEOUT = 15  # 默认 60 秒，测试缩短
key = os.environ["SMOKE_KEY"]      # 从环境变量拿，不进命令行
t = time.time()
ok, msg = hubplat.secret_set("smoke-vendor", key)
got = hubplat.secret_get("smoke-vendor")
secs = time.time() - t
assert key not in msg
print("SET_OK" if ok else "SET_FAIL", "MATCH" if got == key else ("NONE" if got is None else "DIFF"), int(secs))
print("MSG " + msg.replace("\n", " "))
PY
  SMOKE_KEY="sk-fake-$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
  export SMOKE_KEY SMOKE_ROOT="$R1"
  run_secret() {  # run_secret <临时 HOME> <unlock|locked>
    mkdir -p "$1/run"; chmod 700 "$1/run"
    env -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u DISPLAY -u WAYLAND_DISPLAY HOME="$1" XDG_RUNTIME_DIR="$1/run" \
      PATH="$STSHIM:$PATH" timeout 60 dbus-run-session -- sh -c '
        if [ "$1" = unlock ]; then
          printf %s smoke-test-password | gnome-keyring-daemon --unlock --components=secrets >/dev/null 2>&1 || echo UNLOCK_FAILED
        fi
        python3 "$2"' sh "$2" "$SMOKE_WORK/secret.py" > "$SMOKE_WORK/secret.out" 2>&1
  }
  run_secret "$SMOKE_WORK/home8a" unlock; rc=$?; out=$(cat "$SMOKE_WORK/secret.out")
  if printf '%s\n' "$out" | grep -q '^SET_OK MATCH'; then pass 八 "解锁后 secret_set 存进、secret_get 取出一致"
  else fail 八 "解锁后读写不对（退出码 $rc）"; printf '%s\n' "$out" | sed -E 's/sk-fake-[0-9a-f]+/<假Key>/g' | tail -n 20; fi
  t0=$(date +%s)
  run_secret "$SMOKE_WORK/home8b" locked; rc=$?; out=$(cat "$SMOKE_WORK/secret.out")
  took=$(($(date +%s) - t0))
  msg=$(printf '%s\n' "$out" | sed -n 's/^MSG //p')
  if [ "$rc" = 124 ]; then fail 八 "没解锁时卡住超过 60 秒"
  elif printf '%s\n' "$out" | grep -q '^SET_FAIL' && printf '%s' "$msg" | grep -q "密钥库"; then
    pass 八 "没解锁时 ${took} 秒返回，提示：$msg"
  elif printf '%s\n' "$out" | grep -q '^SET_OK'; then
    skip 八 "这台机器上没解锁也能存，造不出“没解锁”的状态"
  else
    fail 八 "没解锁时提示看不懂或出错（退出码 $rc）"; printf '%s\n' "$out" | sed -E 's/sk-fake-[0-9a-f]+/<假Key>/g' | tail -n 20
  fi
  if [ ! -s "$SMOKE_WORK/secret-tool.argv" ]; then fail 八 "secret-tool 一次都没被调用"
  elif grep -qF -- "sk-fake-" "$SMOKE_WORK/secret-tool.argv"; then fail 八 "假 Key 出现在 secret-tool 的命令行参数里"
  else pass 八 "假 Key 没有出现在命令行参数里"; fi
  unset SMOKE_KEY SMOKE_ROOT
else
  skip 八 "缺 secret-tool / gnome-keyring-daemon / dbus-run-session，或第一步没装上"
fi

# ================ 九、按 README 卸载 ================
if [ "$INSTALLED" = 1 ]; then
  if [ "$MODE" = systemd ]; then
    systemctl --user disable --now $UNITS > "$SMOKE_WORK/uninstall.log" 2>&1 || { note "disable 返回非 0"; show "$SMOKE_WORK/uninstall.log" 20; }
    for u in $UNITS; do rm -f "$HOME/.config/systemd/user/$u"; done
    systemctl --user daemon-reload
  else
    for n in tmuxhub-ui tmuxhub-deliverd tmuxhub-up; do
      pf="$ROOT/run/$n.pid"; [ -f "$pf" ] || continue
      pid=$(tr -dc '0-9' < "$pf")
      [ -n "$pid" ] && ps -ww -o command= -p "$pid" 2>/dev/null | grep -qF -- "$ROOT/" && kill "$pid"
    done
  fi
  svc_gone() { [ "$(ui_count)" = 0 ] && [ "$(dl_count)" = 0 ]; }
  if wait_for 15 svc_gone; then pass 九 "面板和投递器进程都停了"
  else fail 九 "停服务后还有：ui=$(ui_count) deliverd=$(dl_count)"; pgrep -af -- "$ROOT/" | scrub; fi
  left=$(pgrep -af -- "$ROOT/" 2>/dev/null | scrub | cut -c1-160)
  [ -n "$left" ] && { note "只做 README 的 Linux 段后还活着的进程（README 在别处让人手动关 hub- 会话）："; printf '%s\n' "$left" | head -n 8; }
  # README“停用 / 卸载”里：关掉 hub-* 会话、删 hub 软链
  for s in $(tmux list-sessions -F '#{session_name}' 2>/dev/null | grep '^hub-'); do tmux kill-session -t "$s"; done
  [ "$(readlink "$HOME/.local/bin/hub" 2>/dev/null)" = "$ROOT/hub" ] && rm -f "$HOME/.local/bin/hub"
  no_left() { ! pgrep -f -- "$ROOT/" >/dev/null 2>&1; }
  if wait_for 15 no_left; then pass 九 "关掉会话后没有残留进程"
  else fail 九 "还有残留进程"; pgrep -af -- "$ROOT/" | scrub | cut -c1-200; fi
else
  skip 九 "第三步没有装上"
fi

# ================ 汇总 ================
echo
echo "================ 汇总（用时 $(($(date +%s) - START)) 秒，后台方式：${MODE:-未知}） ================"
np=$(grep -c '^pass' "$RESULTS" || true); nf=$(grep -c '^fail' "$RESULTS" || true); ns=$(grep -c '^skip' "$RESULTS" || true)
echo "通过 $np，失败 $nf，没跑 $ns"
grep -E '^(fail|skip)' "$RESULTS" | sed -e 's/^fail/失败/' -e 's/^skip/没跑/'
[ "$nf" = 0 ]
