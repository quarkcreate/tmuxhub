[English](README.md) | 简体中文

# tmuxhub

在自己的电脑上，让几个 AI 编程助手组队干活：一个网页面板加一个命令行 `hub`。

你把事情告诉**总管**，总管拆成任务派给**执行者**，做完验收后告诉你。每个助手都跑在一个 [tmux](https://github.com/tmux/tmux) 窗口里（tmux 是让终端程序在后台一直运行的工具），你随时可以进去看它在做什么。

## 有什么好处

1. **新手友好**：一条命令安装，中英文界面，在网页上点几下就能建项目、加助手。
2. **界面简单**：一个网页面板看全部会话，谁在干活、谁在等你确认、额度还剩多少，一眼看清；Claude 的确认框可以直接在面板上点。
3. **多会话调度**：你把事情交给总管，总管拆任务派给几个助手，做完验收再告诉你；Claude Code、Codex、ollama、DeepSeek、Kimi 等可以混着用。
4. **内存占用小**：不是桌面应用，底座是 tmux 加一个小网页。实测面板和投递器两个后台程序合计约 90 MB，tmux 带 12 个会话约 100 MB（各家命令行工具自己占的内存另算）。
5. **关了也不丢**：会话跑在 tmux 里，关掉浏览器或终端照样在跑；重启电脑后能接着干。
6. **只在你电脑上**：不用注册 tmuxhub 账号，不经过我们的服务器，直接连你自己选的模型厂商；API Key 存在系统钥匙串或密钥库里。
7. **开源免费**，MIT 许可。

## 开始之前

你需要至少一个能用的模型来源：Claude Code（官方登录）、ollama，DeepSeek、Kimi、智谱 GLM、通义 Qwen 的 API Key，或者 agy、Codex 这两个命令行工具。最简单的是先装好并登录 [Claude Code](https://docs.claude.com/en/docs/claude-code/overview)，或者在本机跑起 [ollama](https://ollama.com)。

| 系统 | 需要什么 |
|---|---|
| Mac（macOS 13 以上） | [Homebrew](https://brew.sh)；`tmux`、`python3`、`git`（安装脚本会帮你装）；iTerm2 可选 |
| Linux | `tmux` 3.0 以上、`python3` 3.10 以上、`git`、`curl`；想把 API Key 存起来还需要系统密钥库和 `secret-tool` |
| Windows | Windows 11，或 2021 年以后更新过的 Windows 10。只支持 WSL2（Windows 里的 Linux），不支持直接在 Windows 上运行 |

## 安装

三种系统用的是同一条命令：

```bash
/bin/sh -c "$(curl -fsSL https://raw.githubusercontent.com/quarkcreate/tmuxhub/main/bootstrap.sh)"
```

不想直接运行网上的脚本，可以先下载、看一遍再运行：

```bash
curl -fsSL -o bootstrap.sh https://raw.githubusercontent.com/quarkcreate/tmuxhub/main/bootstrap.sh
less bootstrap.sh
sh bootstrap.sh
```

它会把源码下载到 `~/tmuxhub-src`（固定到最新的版本标签），装到 `~/tmuxhub`，并把 `hub` 命令链接到 `~/.local/bin`。装完新开一个终端，运行 `hub web` 打开面板。

常用选项：`--yes`（不询问）、`--no-iterm`（Mac 上不装 iTerm2）、`--src <目录>`、`--ref <标签或提交号>`。

想自己下载源码再装，请放在 `~/tmuxhub-src`，不要放在 `~/tmuxhub`（那是安装目录），然后进去运行 `sh bootstrap.sh`。

### Mac

1. 打开“终端”。如果没装 Homebrew，脚本会打印官方安装命令，请你自己运行后再来一次。
2. 运行上面的安装命令。缺少的组件会先列出来，问过你再装。
3. 安装脚本注册 3 个 launchd 后台服务（面板、投递器、开机拉起会话），然后打开面板。

系统可能弹窗要求授权控制 iTerm，需要你自己点允许。

### Linux

1. 运行上面的安装命令。缺组件时脚本**只打印** `apt` 或 `dnf` 命令，不会替你运行 `sudo`；照着装好再运行一次。
2. 有 `systemd --user` 时注册成用户服务，可以开机自启。想在退出登录后会话继续运行，需要自己执行一次 `loginctl enable-linger <用户名>`（脚本只提示，不代做）。
3. 没有 systemd 时用普通后台进程，**不能开机自启**，重启后要自己运行 `hub ui` 和 `hub deliverd --all`。

API Key 存系统密钥库（`secret-tool`）。没有图形桌面的机器通常没有密钥库，这时请用已登录的 Claude Code 或本机 ollama。

### Windows（WSL2）

1. 右键“开始”按钮 →“终端（管理员）”，运行 `wsl --install -d Ubuntu`。提示要重启就重启。之后在 Ubuntu 窗口里起一个英文小写用户名和密码（输密码时屏幕上什么都不显示，是正常的）。
2. **后面的命令都在 Ubuntu 窗口里输入**，不是 Windows 终端。在黑色窗口里点鼠标右键是粘贴。
3. 运行 `systemctl --user is-system-running`，看到 `running` 或 `degraded` 都算正常。
4. 装依赖：
   ```bash
   sudo apt-get update
   sudo apt-get install -y tmux python3 git curl
   tmux -V            # 要 3.0 或更高
   python3 --version  # 要 3.10 或更高
   ```
5. 在 Ubuntu 里装 Claude Code 并登录（Windows 里装过也要在这里再装一次）：
   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```
   **关掉 Ubuntu 窗口，从开始菜单重新打开**，运行 `which claude`（应以 `/home/` 开头，以 `/mnt/c/` 开头就不对），再运行 `claude` 按提示登录，然后输入 `/exit` 退出。
6. 运行上面的安装命令。应该看到 `已注册 systemd --user（面板 + 投递器/看门狗）`，最后是 `安装完成。下一步：`。如果提示“请自己运行：loginctl enable-linger …”，照抄运行一次。
7. 关掉 Ubuntu 窗口重新打开，运行 `hub web`，Windows 的浏览器会打开面板。

注意：

- **Ubuntu 窗口请留一个开着，最小化就行。** 全部关掉后，Windows 过一会儿会停掉整个 Ubuntu，面板和会话也跟着停。重启电脑后打开 Ubuntu，等半分钟再运行 `hub web`。
- WSL 默认没有系统密钥库，存不了 API Key，请用已登录的 Claude Code 或本机 ollama。
- `hub doctor` 提示“没有 notify-send”（发不出系统通知）是正常的，不影响使用。

## 第一次使用

1. 运行 `hub web`。它带着本机口令打开面板；直接访问网址会被要求从 `hub web` 进。
2. 第一次会弹出“开始使用（首次向导）”：填项目名和**工作目录**（助手只在这个目录里干活），选总管用的厂商和模型，点一下就建好。已登录的 Claude、本机 ollama 可以直接选；用其他厂商要先点「去快速接入」粘贴 API Key。
3. 在项目里给总管发消息，说你要做什么。
4. 助手需要你同意某个操作时，面板会显示“等你确认”。**看清命令再点允许。**

以后再建项目：首页点「＋ 新建项目」，填好点「创建项目」；团队模板、自动创建目录这些在「更多选项」里。要接入更多厂商：右上角「更多」→「快速接入」。

## 语言

面板第一次打开时跟着浏览器的语言，之后记住，可以在「设置」里换。命令行用安装时记下的语言：

```bash
hub config set lang en      # 英文
hub config set lang zh      # 中文
hub config set lang auto    # 命令行跟着系统，面板跟着浏览器
```

从 1.4.0 以前的版本升级上来的，会一直用中文，直到你自己改。

## 几个概念

- **项目**：一个目标加一个工作目录，对应一个 tmux 会话 `hub-<项目名>`。
- **总管**：每个项目一个，拆任务、派活、验收。
- **执行者**：项目里干活的其他助手。
- **大总管**：可选，替你盯所有项目。默认关闭，需要时在首页开启。
- **投递器**：后台送信程序，把消息在对方空闲时送进去。
- **看门狗**：有活卡住或等验收时，提醒总管。

## 常用命令

```bash
hub web                          # 打开面板
hub ui                           # 在前台启动面板服务
hub ls                           # 本项目有哪些会话、是否在线
hub status --all                 # 所有项目的状态
hub up [名字]                    # 启动或恢复会话
hub attach                       # 进 tmux 看会话（Ctrl-b w 切换窗口）
hub send <名字> "内容"           # 给会话发消息
hub task ls                      # 任务板
hub project new <名> --workdir <目录> [--mkdir] [--up]
hub provider ls                  # 模型厂商状态
hub doctor                       # 检查环境问题
hub version
```

`hub -p <项目> ...` 可以临时指定项目。完整列表见 `hub --help`。

### 指定用哪个浏览器打开面板

```bash
hub web --browser Safari         # 只这一次用 Safari
hub config set browser Safari    # 以后都用 Safari
hub config set browser default   # 恢复系统默认浏览器
```

可选 `Safari`、`Chrome`、`Edge`、`Firefox`、`Opera`、`Arc`。名字不认识或本机没装时会说明并列出可用的，不会悄悄换成别的。面板「设置」里也能选。如果用指定的浏览器打开后提示口令失效，请改回系统默认浏览器再运行 `hub web`。

## 数据放在哪

| 内容 | 位置 |
|---|---|
| 全部数据 | `~/tmuxhub`（可用环境变量 `TMUXHUB_ROOT` 改） |
| 各项目的任务、消息、日志 | `~/tmuxhub/projects/<项目名>/` |
| API Key | Mac 钥匙串 / Linux 系统密钥库；不写进日志和配置文件 |
| 面板口令 | `~/tmuxhub/.ui_token`，不要发给别人 |

临时目录默认用系统临时目录；**备份默认关闭**。

助手往 `/tmp` 里写临时文件不会弹确认。想再加别的目录，用 `~/tmuxhub/hooks.local.json` 指定。**这个文件只认管理员权限放置的**（属主 root、权限 0644），这样助手没法自己放宽范围。把下面的目录换成你的，整条运行：

```bash
sudo sh -c 'echo "{\"temp_dirs\": [\"/你的/临时目录\"]}" > ~root/hooks.local.json &&
  install -o root -g wheel -m 0644 ~root/hooks.local.json "$1"' sh ~/tmuxhub/hooks.local.json   # Linux 把 wheel 换成 root
```

只认绝对路径，根目录、家目录这类范围太大的会被忽略；`hub doctor` 会说明原因和修复命令。

## 从旧名字 agenthub 换过来

这个工具以前叫 agenthub。装在 `~/agenthub` 的老安装照常升级、照常用（本文里的 `~/tmuxhub` 对你来说就是 `~/agenthub`），不换也没关系。想换成新名字：

```bash
hub migrate-home --dry-run    # 只列出每一步，什么都不改
hub migrate-home              # 真正搬
```

会先备份，再把整个目录换成新名字，后台服务也换成新名字；正在跑的会话不用重开，旧路径留一个链接，照样能用。

任何一步失败都会自动退回原样。搬到一半断电或被强行关掉也不要紧：再运行一次 `hub migrate-home`，会先退回原样。备份在 `~/tmuxhub-backup-<时间>`，里面有你的数据（不含口令），确认没问题后自己删除。

钥匙串服务名 `agenthub`、厂商目录 `~/.claude-agenthub-*` 这些内部名字沿用旧名，不影响使用。

## 安全须知

- 面板只监听本机 `127.0.0.1`，所有接口都校验口令。不要把端口转发到公网。
- 助手能在你的电脑上运行命令。“代为确认”只是辅助，删除、推送、提权这类操作请自己看清再同意。
- 项目工作目录内的文件编辑默认自动放行（设置里可关）。
- 确认规则是纵深防护，**不是系统级隔离**：同一个系统用户下能运行脚本的助手，仍可能读到本机文件。不放心的话请用单独的系统账户或虚拟机。
- 余额查询只向厂商官方域名发送 Key。

## 排错

- **打不开面板**：运行 `hub doctor`；端口记在 `~/tmuxhub/.ui_port`，默认 8765。
- **消息一直“已排队”**：先看对方是不是没启动。面板顶部如果出现「消息送不出去，点这里恢复」，点一下。对方在忙时，消息会等它空闲再送。
- **新目录弹“是否信任”**：这是 Claude Code 的安全提示，在面板上点「信任此文件夹」。
- **Mac 外接盘读不了**：系统设置 → 隐私与安全 → 完全磁盘访问，给终端和 python 授权，或把目录换到本机。
- 日志在 `~/tmuxhub/log/`。

## 停用和卸载

先停后台服务。Mac：

```bash
for n in local.tmuxhub local.tmuxhub-ui local.tmuxhub-deliverd \
         local.agenthub local.agenthub-ui local.agenthub-deliverd; do   # 后三个是老安装的名字
  launchctl unload ~/Library/LaunchAgents/$n.plist 2>/dev/null || true
  rm -f ~/Library/LaunchAgents/$n.plist
done
```

Linux（`systemd --user` 安装）停用：

```bash
for n in tmuxhub tmuxhub-ui tmuxhub-deliverd agenthub agenthub-ui agenthub-deliverd; do   # 后三个是老安装的名字
  systemctl --user disable --now $n.service 2>/dev/null || true
  rm -f ~/.config/systemd/user/$n.service
done
systemctl --user daemon-reload
```

没有 systemd 时：看 `~/tmuxhub/run/*.pid` 里的进程号，确认命令行指向本安装后再 `kill`。

然后：

```bash
tmux list-sessions | grep '^hub-'        # 逐个 tmux kill-session -t hub-<项目>
readlink ~/.local/bin/hub                # 确认指向 ~/tmuxhub/hub 后删除
rm -f ~/.local/bin/hub
```

安装时如果往 `~/.zprofile`、`~/.bashrc` 或 `~/.profile` 加过带 `# tmuxhub`（老版本是 `# agenthub`）标记的一行，删掉它。数据目录 `~/tmuxhub` 确认不需要后再自行删除。API Key 可以在系统的钥匙串或密钥库里按服务名 `agenthub` 删除。

## 参与开发

```bash
export HUB_TEST_BASE=/tmp/agenthub-tmp   # Mac 上必须指定；测试只在这个目录里写和删
sh run_tests.sh
```

测试用假的密钥库、网络请求和命令行工具，不需要联网。浏览器验收需要 Chrome 和 node，没有则跳过。

## 许可证

[MIT](LICENSE)
