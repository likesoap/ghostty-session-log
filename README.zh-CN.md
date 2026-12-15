# Ghostty 会话记录器（macOS）

[English](README.md) | **简体中文** | [Español](README.es.md)

*译自英文 README，如有差异以英文版为准。*

## 用途

完整记录每个交互式 Ghostty（zsh）会话：一份终端流的原始捕获，以及一份实时写出的
干净纯文本记录。会话永远无法读取自己的日志，因此日志不会被打印回正在录制的终端
（否则日志会被写回自身，并重放其中的转义序列）。

## 技术栈

| 组件 | 用途 |
| --- | --- |
| zsh | 从 `~/.zshrc` 加载的 hook，负责启动录制 |
| `script(1)` | 记录终端（PTY）流的每一个字节 |
| `sandbox-exec`（macOS Seatbelt） | 阻止被录制的会话读取自己的日志 |
| Python 3 + [pyte](https://github.com/selectel/pyte) + [wcwidth](https://github.com/jquast/wcwidth) | 把 raw 日志渲染成文本的守护进程；pyte 和 wcwidth 已内置在 `vendor/` |
| launchd、kqueue | 保持守护进程运行；只在有事件时唤醒它 |
| 扩展属性、`chflags uappnd` | 每个文件的状态和宽度；raw 日志的仅追加锁 |
| POSIX `sh` | `install.sh` |

需要 macOS、Ghostty、zsh 和 Python 3。macOS 自带的 `python3` 需要先安装 Xcode
命令行工具（`xcode-select --install`）；没有 Python 3 时仍会记录 raw 日志，但不会
生成 `.txt`。其余组件都随 macOS 或本仓库提供。

## 工作原理

```
Ghostty
└─ zsh（运行 hook，未沙盒化）
   └─ exec sandbox-exec … script -q -F <raw 日志>   同一个 pid，此后在沙盒内
      └─ zsh（你输入命令的 shell）                   继承沙盒
launchd
└─ ghostty-log.py 守护进程                          在沙盒外：读 raw，写 .txt
```

1. 新的 Ghostty 窗口启动 zsh，zsh 加载 hook。hook 创建
   `~/ghostty-logs/ghostty_<time>_<pid>.raw.log`，并把窗口宽度作为扩展属性存在
   该文件上。
2. hook 用 `exec` 把自己替换为在 `sandbox-exec` 下运行的 `script`。`script` 把
   整个终端流（含控制序列）记录到 raw 日志，并启动你实际使用的 shell。
3. 守护进程是会话之外的 launchd 代理：它只读跟随每个 raw 日志，通过终端模拟器
   （pyte）重放，并在会话运行期间把可见文本写到旁边的 `ghostty_<time>_<pid>.txt`。

沙盒规则按会话生成，按解析后的绝对路径只禁止读取两个文件（Seatbelt 按解析后的
路径匹配；`/tmp` 实际是 `/private/tmp`）：本会话的 raw 日志和它的 `.txt`。

```scheme
(version 1)
(allow default)
(deny file-read-data (literal (param "gsl_raw")) (literal (param "gsl_txt")))
```

会话中启动的每个进程都继承该规则，因此 `cat`、重定向、绝对路径、子 shell 和各种
解释器读取时都会报 "Operation not permitted"。写入（`script` 向 raw 日志追加）和
元数据（`stat`、xattr）不受影响。守护进程和其他窗口在沙盒之外，历史会话也不在规则
中，因此仍可正常读取。

如果没有 `sandbox-exec`，会话照常启动但不记录，并打印一条警告，而不是在无防护的
情况下记录。日志目录无法写入时（例如位于未挂载的磁盘上）也是如此。

限制：沙盒只约束本会话的进程树，不是完整的安全边界。沙盒外的辅助程序
（`open <file>`、launchd 任务、`osascript`）仍能读取日志；它们不会向 PTY 输出，
因此不会形成反馈循环。会话启动前已存在的指向日志的硬链接不受约束（规则匹配路径
而非 inode）。Apple 已将 `sandbox-exec` 标记为弃用；如果它被移除，记录会按上文
所述停止。

## 文件

本仓库提供的文件：

| 文件 | 说明 |
| --- | --- |
| `ghostty-session-log.zsh` | zsh hook：创建 raw 日志并启动沙盒化的 `script` |
| `ghostty-log.py` | 渲染守护进程（`ghostty-log.py daemon [--once] [LOG_DIR]`） |
| `install.sh` | 安装、更新和卸载 |
| `test_ghostty_log.py` | 渲染器、`.txt` 状态和沙盒规则的自检 |
| `vendor/` | 内置的 pyte 0.8.2 和 wcwidth 0.9.6，附带各自的许可证 |
| `README.md`、`README.zh-CN.md`、`README.es.md` | 本文档 |

在你的机器上生成的文件（`<clone>` 是你克隆本仓库的任意位置；`<time>` 为 `YYYYmmdd_HHMMSS`；`~/ghostty-logs` 是默认日志目录，见[日志目录](#日志目录)）：

| 路径 | 由谁创建 | 说明 |
| --- | --- | --- |
| `<clone>/log-dir` | `install.sh` | 日志目录；hook 在每个会话启动时读取（git 已忽略） |
| `~/.zshrc` 中 `# >>> Ghostty session logging >>>` 标记之间的配置段 | `install.sh` | 加载 hook |
| `~/.zshrc.bak-ghostty-<time>-<pid>` | `install.sh` | 每次修改 `.zshrc` 前的备份 |
| `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist` | `install.sh` | launchd 代理 |
| `~/ghostty-logs/ghostty_<time>_<pid>.raw.log` | hook + `script` | 每个会话一个；扩展属性 `com.ghostty-session-log.cols`；Ghostty 运行期间仅可追加 |
| `~/ghostty-logs/ghostty_<time>_<pid>.txt` | 守护进程 | 纯文本记录；扩展属性 `com.ghostty-session-log.done` |
| `~/ghostty-logs/daemon.err` | launchd | 守护进程错误输出 |

`./install.sh -a --uninstall` 会停止守护进程，删除 plist、`.zshrc` 配置段和 `log-dir`，但不删除
任何目录：克隆目录、日志和 `.zshrc` 备份都会保留。
旧版本的日志在扩展名前多一个 `_<token>`，仍会被正常渲染。

## 安装 / 卸载

可以把仓库克隆到任意位置，然后在克隆目录中运行安装脚本。不会复制任何文件：`~/.zshrc`
和 launchd 代理都直接指向克隆目录，所以安装期间请不要移动它（移动后在新位置再运行一次
`./install.sh -a`）。

```sh
./install.sh -h                   # 帮助：所有选项及示例（不带参数时也会显示）
./install.sh -a                   # 安装或更新：向 ~/.zshrc 添加一段配置（会先备份）并重启守护进程
./install.sh -a --log-dir DIR     # 同上，并把新会话记录到 DIR 而不是 ~/ghostty-logs
./install.sh -a --uninstall       # 停止并移除守护进程，移除配置段；程序文件和日志保留
```

不加 `-a`（`--apply`）不会做任何修改：同样的命令去掉 `-a` 就是演练，只打印将要执行
的操作和相关警告。

请在不被录制的终端（例如 Terminal.app）中运行 `./install.sh -a`。每个被录制的
Ghostty 会话都在沙盒中，launchd 拒绝从沙盒内启动或停止守护进程，因此安装脚本会在
那里停下，不做任何修改。

然后打开一个新的 Ghostty 窗口。更新克隆后（例如 `git pull` 之后）再次运行
`./install.sh -a`：它会用新文件重启正在运行的守护进程，不需要单独重启。

### 日志目录

日志默认写入 `~/ghostty-logs`，可以用 `--log-dir` 另选目录。所选目录保存在
`<clone>/log-dir`，之后的更新会沿用；本文其余部分用 `~/ghostty-logs`
指代当前使用的目录。该目录不能位于克隆目录之内，也不能位于 macOS 禁止后台任务访问的
位置：`~/Desktop`、`~/Documents`、`~/Downloads`、`~/Library`（`~/Library/Logs` 除外，
它可以用）、iCloud Drive 以及 `/Volumes` 下的磁盘。守护进程无权访问这些位置，raw 日志
仍会记录，但不会生成 `.txt`。安装脚本会拒绝这类目录（包括旧版本保存的目录），并要求
重新输入。卸载会
清除这个选择，之后重新安装时从 `~/ghostty-logs` 开始。

对已有安装更改目录后，新的 Ghostty 会话才会使用新目录；已经打开的会话继续写入旧
目录。安装脚本会打印警告，因为重启后的守护进程只监视新目录：旧目录中仍在运行的会话
的 `.txt` 不再更新，那里的 raw 日志也会解锁。已有日志不会被移动。

## 守护进程

`install.sh` 写入 `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
并启动它；launchd 会让它持续运行，并在崩溃或登录后重新拉起。

- 只有一个守护进程，所有 `*.raw.log` 都由它在同一个进程内处理，而不是每个文件
  各起一个任务。它从文件开头渲染每个 raw 日志，并在对应会话运行期间持续跟随；
  因此在一秒内开关的会话，或守护进程停止期间结束的会话，会在下次扫描时立即渲染。
- 守护进程在 kqueue 中休眠：只有会话写入、会话进程退出或 `~/ghostty-logs` 中出现
  新文件时才唤醒，所以空闲会话不消耗 CPU。
- 每个 `.txt` 用扩展属性保存状态（`xattr -l file` 可看到
  `com.ghostty-session-log.done`）：写入期间是 `rendering`，会话结束后变成
  raw 日志的大小和修改时间。
- 标记为 done 的 `.txt` 不会被重写，因此你可以放心编辑。没有标记的 `.txt` 也会被
  忽略：编辑器以“替换文件”方式保存时会丢掉标记，所以无标记的 `.txt` 视为你编辑过
  的文件。仍标记为 `rendering` 的 `.txt`（守护进程渲染到一半停止）会从头重新渲染。
  删除 `.txt` 即可重新生成：已结束的会话会在下次扫描时完整重建，正在运行的会话则
  从删除之后的内容重新开始（见下文）。
- 终端宽度保存在 raw 日志自身的扩展属性 `com.ghostty-session-log.cols` 中（由
  shell 通过 zsh 的 `zsetattr` 写入；可用 `xattr -l file` 查看）。没有单独的文件，
  移动日志时宽度会一起带走（用 `cp -p` 或 Finder 复制时也会）。没有该属性的日志
  按 200 列渲染。旧版本留下的 `.cols` 文件会在守护进程启动时迁移到对应的 raw 日志
  并删除；没有对应 raw 日志的 `.cols` 会被删除。

### raw 日志的锁定

初衷：raw 日志是会话唯一的完整副本，一旦被删就无法恢复。加锁是为了防止正在录制的
日志被误删、误移或被清空。沙盒只拦读取，管不到这些操作。只锁 raw 日志；`.txt`
始终可以自由编辑和删除。

技术：Ghostty 运行期间，守护进程给每个 `*.raw.log` 设置仅追加标志
（`chflags uappnd`，`ls -lO` 显示为 `uappnd`）。`script` 仍可继续追加，但 `rm`、
`mv`（包括移到废纸篓）和截断（`: > file`）都会报 "Operation not permitted"。守护
进程按名称找到 Ghostty 进程，并通过 kqueue 得知它何时退出。

| 场景 | raw 日志 |
| --- | --- |
| Ghostty 运行中 | 全部锁定，旧会话也一样。新会话的日志在第一次输出后才锁定，因为 `script` 打开文件时会截断它 |
| Ghostty 退出或崩溃 | 立即全部解锁。想提前解锁，运行 `chflags nouappnd ~/ghostty-logs/*.raw.log` |
| 守护进程停止（正常停止，或 `./install.sh -a --uninstall`） | 退出前全部解锁。如果它被杀掉，锁会保留到 launchd 把它重新拉起 |

### 重新开始一个 `.txt`

删除（`rm`）或移走（`mv x.txt archive/`）仍在运行的会话的 `.txt`，守护进程会在新的
`.txt` 中继续，只包含此后写入的内容。如果守护进程本身重启，它会重新渲染整个会话。
被移走的文件会失去标记，守护进程不会再碰它。

已结束会话的 `.txt` 被删除或移走后，会在下次扫描（60 秒）时完整重新渲染。如果编辑器
以“替换文件”的方式保存正在写入的 `.txt`，新文件视为你的文件，守护进程会继续把该会话
剩余内容写入旧的、已不可见的副本。

```sh
launchctl print gui/$(id -u)/com.ghostty-session-log.daemon   # 状态
launchctl kickstart -k gui/$(id -u)/com.ghostty-session-log.daemon   # 重启
```

## 注意事项

- 全屏程序（`vim`、`less`、`top` 等）在文本中只留一行标记；请查看 raw 日志。如果
  这类程序被杀死且没有恢复屏幕，该会话之后的内容不会出现在 `.txt` 中。
- `.txt` 使用会话启动时的宽度（调整窗口大小不会传到 `script` 里的 shell）。终端自动
  换行的行会写成一行，由你的编辑器重新折行；程序自己输出的换行会保留。输出停止约
  0.5 秒后写入 `.txt`（最后几行会先保留，以防 shell 重绘）；你正在输入的那一行会在
  按下回车后出现。
- 守护进程的错误写入 `~/ghostty-logs/daemon.err`。
- 不要在正在使用的终端里 `cat` raw 日志：它会重放录制下来的转义序列（修改标题、
  写剪贴板等）。沙盒只覆盖当前会话自己的日志；读取日志请用 `.txt`。
- 文件遵循你的默认 umask。在 macOS 常见的 `umask 022` 下，其他本地用户可以读取这些
  文件；如果必须保密，在 shell 中执行 `umask 077`，或执行
  `chmod 600 ~/ghostty-logs/*`。日志不会自动删除，其中可能包含你输入过的机密信息。
