# 更新记录 / Changelog

## 1.4.3（2026-12-26）
- **Safari 里拖文件，也能找到原文件了**：Safari 给的修改时间只到秒，以前总对不上，只好用副本。
- **拖文件夹会填上它的路径**：在 Mac 上按名字和修改时间找；找不到或有几个一样的，就告诉你原因。文件夹仍然不复制。
- **没加进来的看得清楚了**：用红字写明是哪个、为什么、怎么办；用了副本的仍是灰字。
- **会话给出的建议回复，切换项目后照常填进输入框**：以前切过一次项目，框里可能一直留着旧的那句。建议较长、在窗口里折行时，现在填的是整句，以前只有第一行。
- **大总管页也显示建议回复**：浅色显示在框里。用鼠标点一下框再按回车，或者用鼠标点“发送”，才会发出去；直接打字就不用它。
- **大总管自己的会话页不再自动填建议**：从面板发给大总管的话算你本人的授权，不能一按回车就发出去。

**English**

- **Dragging files in Safari now finds the original file**: Safari gives modification times in whole seconds, so they never matched and a copy was used instead.
- **Dragging a folder fills in its path**: on a Mac it is looked up by name and modification time. If it is not found, or several look the same, you are told why. Folders are still never copied.
- **Items that were not added are easy to see**: red text says which one, why, and what to do. Notes about copies stay gray.
- **A session's suggested reply is filled in again after you switch projects**: before, an old suggestion could stay in the box after switching once. A long suggestion that wraps in the window is now filled in whole, not just its first line.
- **The Chief page shows suggested replies too**, in light text inside the box. It is sent only if you click the box and press Enter, or click Send with the mouse. Start typing to ignore it.
- **Suggestions are no longer filled in on the Chief's own session page**: what you send to the Chief from the panel counts as your authorization, so pressing Enter must not send one by accident.

## 1.4.2（2026-12-25）
- **从访达拖文件进输入框，会填上它的路径**：以前只收图片。现在普通文件、文件夹、一次多个都可以，会话和大总管的输入框都行；路径里有空格等特殊字符时会自动加引号。
- **尽量用原文件，不复制**：浏览器给了路径就直接用；没给的话，在 Mac 上按文件名、大小、修改时间找原文件，不读内容，最多找 2 秒。
- **找不到，或者有好几个一样的，才复制一份**，并告诉你这是副本，7 天后清理。超过 20 MB 的和可执行文件不复制，会提示你怎么拷贝路径再粘贴。
- **文件夹只填路径，不复制**：拿不到路径时会提示你拷贝路径再粘贴。
- 拖进来的图片也优先用原文件，缩略图照旧显示；粘贴截图和以前一样。

**English**

- **Dragging files from Finder into the input box now fills in their paths**: before, only images were accepted. Ordinary files, folders and several items at once all work, for sessions and for the Chief. Paths with spaces or other special characters are quoted for you.
- **The original file is used when possible, without copying**: if the browser provides the path, it is used directly. If not, on a Mac the original is looked up by name, size and modification time for up to 2 seconds; its contents are not read.
- **A copy is made only when the original cannot be found or several files match**. You are told that it is a copy, and it is removed after 7 days. Files over 20 MB and programs are not copied; you are shown how to copy the path and paste it instead.
- **Folders are never copied**, only their path is filled in. If the path is not available, you are asked to copy and paste it.
- Dragged images also use the original file when possible and still show a thumbnail. Pasting screenshots works as before.

## 1.4.1（2026-12-25）
- **点会话里的文件路径，弹出小菜单**：打开文件、在访达中显示、拷贝路径（Linux 和 Windows 上是“在文件管理器中显示”）。以前点一下就直接在访达显示。
- **“打开文件”只对普通文档开放**：PDF、图片、音视频、文本、表格、Word、Excel、PowerPoint、Pages、Numbers。脚本、程序、网页、旧版和带宏的 Office 文件，以及指向它们的替身，只能显示和拷贝路径。
- **额度恢复后，排队的消息会送出去**：会话因额度停下后，状态可能一直停在“额度用完”，消息送不到。现在过了恢复时间、屏幕空闲，就会恢复并送出；不知道恢复时间的，隔几分钟看一次。

**English**

- **Clicking a file path in a conversation opens a small menu**: Open file, Show in Finder, Copy path (Show in file manager on Linux and Windows). Before, a click went straight to Finder.
- **Open file is only for ordinary documents**: PDF, images, audio, video, text, tables, Word, Excel, PowerPoint, Pages and Numbers. Scripts, programs, web pages, old or macro-enabled Office files, and links that point to them can only be shown or have their path copied.
- **Queued messages go out once usage recovers**: after a session stopped at its usage limit, it could stay marked as out of usage and never receive messages. It now returns to idle and gets them once the reset time has passed and its screen is idle. If the reset time is unknown, the screen is checked every few minutes.

## 1.4.0（2026-12-25）
- **面板、命令行和安装脚本有英文了**：面板第一次跟着浏览器的语言，可以在设置里换；命令行用 `hub config set lang en` / `zh` / `auto`。
- **老安装升级后仍是中文**，想换自己改；新安装按系统语言选。
- **英文版说明书 `HUB.en.md`**：新建的英文会话读它，安全规矩和中文版逐条相同。
- **发给会话的消息按安装语言写**：用户本人显示为 `the user`，沙箱里转来的消息标 `(relayed)`，和中文的“（代发）”是同一条规矩：不算授权。
- 识别屏幕、确认框和安全规则没有因为语言改变。
- **堵上冒充别的会话的口子**：消息只有真从那个会话里发出，才写它的名字；核对不上的一律写“来源未核实”，不算任何人的授权。升级前排着队的消息和“给你的消息”里的旧消息没有新签名，也会这样显示；还没送达的重要消息请再发一次。
- **升级后要让投递器用上新版**：注册了后台服务的，安装脚本会自动重启它；自己运行 `hub deliverd --all` 的，请停掉再重新运行，否则消息仍按旧版送，不核对发件人。
- **往别的会话窗口里打字要你确认**：会话用 `tmux send-keys` 这类命令直接往别人的窗口里打字，对方会当成是你说的，现在会先问你。hub 自己送消息不受影响。
- **能查一条消息的发件人核实过没有**：`hub inbox --id <编号>`。会话收到合并、推送、部署这类授权时，要先这样核对；公开仓库、删仓库这类收不回的，只认你在面板里亲自确认。

**English**

- **The panel, commands and installer are now available in English**: the panel follows your browser's language the first time and can be changed in Settings; for commands, use `hub config set lang en`, `zh` or `auto`.
- **Upgraded installs stay in Chinese** until you change this. New installs follow the system language.
- **An English guide, `HUB.en.md`**: new sessions in English read it. Its safety rules match the Chinese guide one by one.
- **Messages sent to sessions use the install language**: you appear as `the user`, and messages passed on from inside a sandbox are marked `(relayed)`. The rule is the same as for the Chinese mark: they are never authorization.
- Screen recognition, permission prompts and safety rules do not depend on the language.
- **One session can no longer pose as another**: a message carries a session's name only if it was really sent from that session. Anything that cannot be checked is marked `unverified source` and is nobody's authorization. Messages queued before the upgrade, and older items in “Messages for you”, have no new signature and are marked this way too; resend any important one that was not delivered yet.
- **Make sure the Courier runs the new version after upgrading**: if it is registered as a background service, the installer restarts it. If you run `hub deliverd --all` yourself, stop it and run it again; otherwise messages are still delivered the old way, without checking the sender.
- **Typing into another session's window now needs your confirmation**: text typed directly with commands such as `tmux send-keys` looks to the other session as if you wrote it. Messages delivered by hub itself are not affected.
- **You can check whether a message's sender was verified**: `hub inbox --id <number>`. Sessions must do this before acting on authorization to merge, push or deploy. Actions that cannot be undone, such as publishing or deleting a repository, need your own confirmation in the panel.

## 1.3.1（2026-12-25）
- **堵上冒充用户的口子**：以前会话清掉自己的名字再发消息，对方看到的就是“用户发的”。现在只有在面板里发的才标成用户本人，每条都带签名；会话直接改收件箱文件，也不会显示成用户本人，不能再借此让别的会话执行斜杠命令。
- **从终端发的消息标成“用户（终端）”**，不算用户授权。要让会话做合并、推送、删除这类事，请在面板里同意。
- 会话发消息按它真正所在的窗口记名，改环境变量冒用别人的名字没有用。
- **恢复大总管只能在面板里点**，终端和会话都不行；暂停大总管哪里都能做。
- **修好新建项目可能盖掉旧项目**：Mac 上不分大小写，以前新建或迁移项目时用只差大小写的名字，会写进已有项目的目录。现在会拒绝并请你换个名字；项目名写成路径（如 `hq/`）也会报错。
- **修好两个存不上的安全开关**：设置里的“工作目录内改文件自动放行”和“总管自动代批低风险确认项”，以前取消勾选会提示已保存，其实没关掉。升级后请运行 `hub doctor` 或打开设置，看这两项现在的实际值，不对就重新保存；自动放行改完后，已开着的会话重开才生效。这两项和“代为确认”的总开关、规则，现在只能在面板的设置里改，终端和会话都不能改。
- 在面板上指派、转交任务或改任务状态，对方收到的通知改以“系统”名义发：任务标题可能是会话写的，不能算用户说的话。
- 升级前的历史记录照旧显示；升级时还排着队的消息，送达时会标成“用户（终端）”，重要的请在面板里再发一次。

## 1.3.0（2026-12-24）
- **名字统一叫 tmuxhub**，命令还是 `hub`。新安装放在 `~/tmuxhub`，后台服务叫 `local.tmuxhub*`（Linux 是 `tmuxhub*.service`），环境变量用 `TMUXHUB_ROOT`。
- **老安装不受影响**：装在 `~/agenthub` 的升级后继续用原处，旧变量 `AGENTHUB_ROOT` 也照样认。两个变量指向不同目录时会报错，不会猜。
- **新命令 `hub migrate-home`**：把老安装换成新名字。先备份，正在跑的会话不用重开，旧路径照样能用；任何一步失败都自动退回，中途断电后再运行一次也会先退回。先用 `--dry-run` 看步骤。
- **修好面板假报“卡在确认框”**：确认框在终端按掉以后，命令还在跑，面板会显示忙碌，不再说认不出选项；认不出选项的真确认框仍会提醒，而且只显示框里的内容。手动确认模式下命令还在跑时，也不再误显示空闲。
- **修好长消息送不进 agy（Gemini）**：消息太长时 agy 只显示后半段，投递器核对不上，消息就一直留在框里。
- **修好消息留在输入框里没发出去**：会话因接口出错停下时，排队的消息会退回输入框，现在空闲后自动补一次回车。只认出错那一刻冒出来、又和排队消息对得上的内容，其余一律不动。

## 1.2.3（2026-12-24）
- **可以指定用哪个浏览器打开面板**：`hub web --browser Safari` 只管这一次；`hub config set browser Safari` 设成默认，填 `default` 恢复系统默认；面板设置里也能选。支持 Safari、Chrome、Edge、Firefox、Opera、Arc。
- 名字不认识或本机没装时，会说明并列出可用的，不会悄悄换成别的浏览器，也不会显示带口令的网址。
- `hub web` 后面写了不认识的参数，现在会提示，以前是忽略。

## 1.2.2（2026-12-24）
- **可以装在 Linux 和 Windows 的 WSL2 里了**：`bootstrap.sh` 检查依赖，只打印要你自己运行的 apt/dnf 命令，不替你提权。有 systemd 时注册成用户服务，能开机自启；没有时用普通后台进程，并写明不能开机自启。
- 服务没起来就如实说没装成；从一种后台方式换到另一种时，先停旧的，不会同时跑两套。
- WSL 里 `hub web` 自动打开 Windows 的浏览器，打开文件夹用 Windows 的资源管理器。
- 系统密钥库没建好或没解锁时，用中文说明原因和办法。WSL 默认没有密钥库，请用已登录的 Claude 或本机 ollama。
- Mac 上打不开浏览器时如实提示，报错里不再显示带口令的网址。
- **首页同一个确认框只出现一次**，不再同时冒出卡片、横幅两处。
- **认得 Claude 的问卷**：写明“这是问卷，请在下面的对话框里直接选”，给出 ↑ ↓ ← → 回车 Esc 六个按键，不算卡住。
- 很窄的屏幕（480 以下）先显示会话，不显示任务板。
- **本机免确认目录改由 `~/agenthub/hooks.local.json` 指定**：只认用管理员权限放置的文件，助手自己改不了；写得不合格会被忽略，`hub doctor` 会说明原因和修复命令。
- 已知限制：WSL 的 Ubuntu 窗口全部关掉后，Windows 会停掉整个 Ubuntu，面板也会停；留一个窗口最小化即可。

## 1.2.0（2026-12-24）
- **为 Linux 打底**：Key 存系统密钥库（secret-tool），系统通知、打开网页和文件夹改用 Linux 自己的命令。
- 界面按系统换说法：Linux 上不再出现“访达、钥匙串、iTerm”，顶栏按钮改成“复制终端命令”。
- **打不开浏览器时，`hub web` 不再显示带口令的网址**，只告诉你口令在哪个文件里。
- **代批规则更严**：命令里出现 secret-tool 或系统密钥库目录，一律拒绝代批。
- **安全收紧（codex、agy 的确认框）**：确认框显示期间窗口大小变过、分过屏、窄过 40 列，或说不清有没有变过，面板都不给“允许”，请到终端操作。Claude 的确认框不受影响。

## 1.1.22
- **安全收紧**：codex 和 agy 的确认框，看不到开头就一律不给允许。codex 默认用全屏画面，目前在面板上只能看和拒绝，允许要到终端按。
- 会话显示名重复时当场提示。
- 首页待确认的命令框滚动后不再跳回顶部。
- 新建项目并启动团队后，如实说启动了没有。

## 1.1.21
- **面板不再卡**：一个慢操作不会拖住整个面板。
- **额度到点自动续跑更准**：到点后多等一会儿再继续；没恢复就隔 5 分钟再试，最多 3 次。
- **新建更省事**：新建会话默认用项目的工作目录；新建项目只需填项目名、工作目录和厂商。
- 没发出去的字和图片跟着各自的会话。
- 快速点两次“允许”只按一次；会话退出后，残留的确认框不再列为待确认。
- 矮屏和窄屏上，发送框和“允许”“拒绝”始终看得见。
- 项目列表或设置文件读不出来时先另存一份，不会悄悄丢数据。
- 删除会话时，没送出的消息会存档。
- codex、agy 的确认框可以“看原始屏幕”后手动允许。
- 项目页在 iTerm 窗口没打开时给出提示。

## 1.1.20.2
- **安全修复**：确认框里的命令不会再被漏掉上半截；认不出确认框开头的，一律交给人处理。
- 修复长消息停在输入框里没发出去。

## 1.1.20.1
- 修复消息一直排队、会话却显示空闲。
- 修复会话记录看不全，新增“加载更早的消息”。

## 1.1.20
- 确认框太长时可以“点一下看全”，看到完整命令后才能允许。
- 认不出选项的确认框也会列进首页“待确认”。
- 向导不再把启动失败说成已启动。
- 删除会话时，没送达的消息会存档。

## 1.1.19
- 排队的消息看得见、能取消。
- 大总管可以暂停；全新安装默认不开。
- 新手向导更简单。
- 修复 codex 会话做完任务总管收不到通知、确认框在面板上用不了。
- 修复给会话改名后收不到排队消息。

## 1.1.18
- 界面更清爽，弹窗更简单，空白处给出引导。
- 报错显示在原处，不会丢失已填内容。

## 1.1.17
- 新建会话可以直接写中文名。
- 模型改为下拉菜单。
- 给一个会话换模型不再影响别的会话。升级后运行一次 `hub migrate`。
- 消息投递更可靠；修复一批安全和稳定性问题。

## 1.1.16
- codex 模型清单优先读本地缓存。
- 深色模式和长名称显示修正。

## 1.1.15
- 收紧涉及面板口令文件的确认规则。
- 确认框识别更准，不再把对话里引用的提示当成确认框。
- 排队中的消息可以撤回。

## 1.1.14 – 1.1.12
- 界面清爽度优化，左侧栏可按状态筛选。
- 顶栏新增各厂商额度汇总。

## 1.1.11
- 新建会话支持 OpenAI Codex CLI。

## 1.1.10 – 1.1.9
- 会话可以起显示名。
- 面板可以粘贴、拖入图片发给会话。

## 1.1.8
- 额度用完期间不再自动重启会话；可按会话控制到点续跑。
- 识别需要登录的会话并暂停投递。
- 状态判断更准。

## 1.1.7 – 1.1.5
- 输入框支持斜杠命令补全。
- 会话里的文件路径可以点开。
- 刷新时保留你选中的文字，切换项目更快。
- 减少 agy 额度查询次数。

## 1.1.4 – 1.1.1
- 自定义安装目录的数据默认留在目录内部。
- 单列导航和常驻项目栏。
- 新增一条命令安装脚本。

## 1.1.0
- 系统通知：需要确认、任务完成、额度用完。
- 额度到点自动续跑。

## 1.0.3 – 1.0.1
- 额度判断、备份提示、确认框和键盘操作的一批修复。
- 默认只对高危操作弹确认。

## 1.0.0
- 首个版本：网页面板加命令行，让多个模型会话在 tmux 里组队干活；支持 Claude、ollama、DeepSeek、Kimi、GLM、Qwen、agy。
- 已知限制：确认规则是纵深防护，不是系统隔离。
