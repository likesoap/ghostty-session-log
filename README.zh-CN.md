# Ghostty 会话记录器（macOS）

[English](README.md) | **简体中文** | [Español](README.es.md)

*译自英文 README，如有差异以英文版为准。*

记录每个交互式 Ghostty（zsh）会话。两个各司其职的部分：

| 部分 | 唯一职责 |
| --- | --- |
| `ghostty-session-log.zsh` | 把**原始**终端流（包含全部控制序列）写入 `~/ghostty-logs/ghostty_<time>_<pid>_<token>.raw.log`，并阻止当前会话读取自己的日志（raw 和文本）。 |
| `ghostty-log.py` | 所有会话共用一个后台守护进程（launchd 代理）：只读跟随每个 raw 日志，在它旁边实时写出不含控制序列的副本 `…_<token>.txt`。绝不修改 raw 日志。 |

每个会话的随机 token 出现在该会话所有文件名中；防护逻辑按它匹配。
历史会话使用其他 token，仍可正常读取。

防护是尽力而为，不是安全边界（脚本、子进程和复制操作都能绕过）。
允许 `open <file>`，因为它不会把内容打印进当前 PTY。

## 环境要求

macOS、Ghostty、zsh、`script(1)`、python3（`pyte` 和 `wcwidth` 已内置在 `vendor/`）。

## 安装 / 卸载

```sh
./install.sh              # 安装或更新：向 ~/.zshrc 添加一段配置（会先备份）并重启守护进程
./install.sh --uninstall  # 停止守护进程，移除配置段和 ~/ghostty-session-log；日志保留
```

然后打开一个新的 Ghostty 窗口。更新文件后（例如 `git pull` 之后）再次运行
`./install.sh`：它会复制文件并重启正在运行的守护进程，不需要单独重启。

## 守护进程

`install.sh` 写入 `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
并启动它；launchd 会让它持续运行，并在崩溃或登录后重新拉起。

- 每个 `*.raw.log` 都是一个任务。守护进程从文件开头开始渲染，并在会话运行期间
  持续跟随；因此在一秒内开关的会话，或守护进程停止期间结束的会话，会在下次扫描时
  立即渲染。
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

Ghostty 运行期间，守护进程会给每个 `*.raw.log` 加上仅追加标志
（`chflags uappnd`，`ls -lO` 显示为 `uappnd`）。录制仍可继续增长，但 `rm`、`mv`
（包括移到废纸篓）和截断（`: > file`）都会失败并提示 "Operation not permitted"。
读取不受影响。只有 raw 日志会被锁定；`.txt` 始终可以自由删除和编辑。

锁由守护进程持有，因此只在守护进程运行期间存在。
它按名称找到 Ghostty 进程并监听其退出，据此加锁或解锁：

| 情况 | raw 日志 |
| --- | --- |
| Ghostty 运行中，守护进程也在运行 | **全部锁定**，旧会话也一样 |
| 新会话开始 | 在第一次输出后锁定（见下文） |
| 关闭标签页或窗口 | 保持锁定；锁跟随应用，不跟随标签页 |
| **Ghostty 退出**（正常退出或崩溃） | **立即全部解锁** |
| 守护进程启动时 Ghostty 未运行 | 全部解锁（修复守护进程死亡时遗留的锁） |
| 守护进程启动时 Ghostty 正在运行 | 全部锁定 |
| 守护进程正常停止（`launchctl bootout`、卸载、注销） | 退出前全部解锁 |
| 守护进程被杀（`kill -9`）或崩溃 | 保持锁定，直到 launchd 重启它并重新按上面的规则处理 |
| 守护进程未安装或未运行 | 不锁定也不渲染 |
| `./install.sh --uninstall` | 全部解锁 |

正在运行的会话只在第一次输出后才锁定日志：`script` 打开文件时会截断它，
如果提前加锁，截断会失败，标签页将无法启动。

如果需要提前访问日志，运行 `chflags nouappnd ~/ghostty-logs/*.raw.log`，或退出
Ghostty。锁只防误操作；所有者随时可以解除。它不能阻止会话读取自己的日志，
那由 shell 防护负责。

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
  写剪贴板等）。防护只覆盖当前会话自己的日志；读取日志请用 `.txt`。
- 文件遵循你的默认 umask。在 macOS 常见的 `umask 022` 下，其他本地用户可以读取这些
  文件；如果必须保密，在 shell 中执行 `umask 077`，或执行
  `chmod 600 ~/ghostty-logs/*`。日志不会自动删除，其中可能包含你输入过的机密信息。
- 修改渲染器后，运行 `python3 test_ghostty_log.py`。
