# Ghostty Session Logger (macOS)

**English** | [简体中文](README.zh-CN.md) | [Español](README.es.md)

Records every interactive Ghostty (zsh) session. Two single-purpose parts:

| Part | Only job |
| --- | --- |
| `ghostty-session-log.zsh` | Write the **raw** terminal stream (all control sequences) to `~/ghostty-logs/ghostty_<time>_<pid>.raw.log`, and keep that raw log append-only while the session runs. |
| `ghostty-log.py` | One background daemon (launchd agent) for all sessions: follows each raw log read-only and writes a control-sequence-free copy `…_<pid>.txt` next to it, live while the session runs. Never modifies the raw log. |

There is no feedback-loop guard: a session can read its own raw or text log. Do not
`cat` a raw log in a live terminal; it replays escape sequences and is recorded
again. Use the `.txt` for reading.

## Requirements

macOS, Ghostty, zsh, `script(1)`, python3 (`pyte` and `wcwidth` are bundled in `vendor/`).

## Install / uninstall

```sh
./install.sh              # install or update: adds a block to ~/.zshrc (backup is made) and restarts the daemon
./install.sh --uninstall  # stop the daemon, remove the block and ~/ghostty-session-log; logs are kept
```

Then open a new Ghostty window. Run `./install.sh` again after updating the
files (for example after `git pull`): it copies them and restarts the running
daemon, so no separate restart is needed.

## The daemon

`install.sh` writes `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
and starts it; launchd keeps it running and restarts it after a crash or login.

- Every `*.raw.log` is a job. It is rendered from the start and followed while
  its session runs, so sessions that open and close within a second, or while
  the daemon was stopped, are rendered as soon as it looks again.
- The daemon sleeps in kqueue: it wakes only when a session writes, a session's
  process exits or a file appears in `~/ghostty-logs`, so idle sessions cost no CPU.
- Each `.txt` carries its state in an extended attribute (`xattr -l file`
  shows `com.ghostty-session-log.done`): `rendering` while it is written, then
  the raw log's size and modification time once the session has ended.
- A `.txt` marked done is never rewritten, so you can edit it. An untagged
  `.txt` is also left alone: editors that save by replacing the file drop the
  tag, so an untagged `.txt` means you edited it. A `.txt` still marked
  `rendering` (daemon stopped mid-render) is rendered again from the start.
  Delete a `.txt` to have it rendered again from byte 0: a live session is
  rebuilt immediately, a finished one on the next scan (see below).
- The terminal width is stored on the raw log itself, as the extended attribute
  `com.ghostty-session-log.cols` (set by the shell with zsh's `zsetattr`; see it
  with `xattr -l file`). There is no separate file, and it travels with the log
  when you move it (or copy it with `cp -p` or Finder). Logs without it are
  rendered at 200 columns. Old standalone `.cols` files are no longer created or
  migrated; width comes from this attribute.

### Append-only raw logs

While a session is recording, its own zsh shell marks the raw log append-only
(`chflags uappnd`, shown as `uappnd` by `ls -lO`). The recording keeps growing, but
`rm`, `mv` (also moving to the Trash) and truncating (`: > file`) fail with
"Operation not permitted". Reading is not affected. Only raw logs are locked; the
`.txt` files stay freely deletable and editable.

The lock belongs to the recording shell, not to the daemon. It is set by the inner
zsh when the shell starts (after `script` has opened the raw log, so the
truncate-on-open is not affected) and cleared by a `zshexit` hook when the shell
exits normally. The daemon does not track Ghostty or manage raw locks.

| Situation | Raw logs |
| --- | --- |
| Session running | **Locked** (once its shell has started) |
| Shell exits normally | **Unlocked** by the shell |
| Shell is killed / terminal closes without a clean exit | Lock may remain |
| A new session starts | Locks left by dead pids are cleared; live sessions keep theirs |
| Old sessions | Not locked |
| `./install.sh` update or `--uninstall` | Clears raw locks; open new Ghostty windows for the new hook |

A lock left by a dead session is cleared by the next new session after checking
that the pid is no longer a `script` process. There is a small window between
`script` opening the raw log and the shell's `.zshrc` setting the flag.

To get at a live log early, run `chflags nouappnd ~/ghostty-logs/*.raw.log`. The
lock only guards against accidents; the owner can always remove it. There is no
feedback-loop guard; see the warning above.

### Starting a `.txt` over

Delete (`rm`) or move away (`mv x.txt archive/`) a session's `.txt` and the daemon
renders that raw log from byte 0 into a fresh `.txt`: immediately for a live
session, on the next scan (60 s) for a finished one. A moved-away copy is left
alone. If the daemon itself restarts, live sessions are rendered again from byte 0.

If an editor saves a live `.txt` by replacing the file, the new file is treated as
yours and the daemon keeps writing the rest of that session into the old,
no-longer-visible copy.

```sh
launchctl print gui/$(id -u)/com.ghostty-session-log.daemon   # status
launchctl kickstart -k gui/$(id -u)/com.ghostty-session-log.daemon   # restart
```

## Notes

- Full-screen programs (`vim`, `less`, `top`, …) appear in the text as one
  marker line; use the raw log for them. If such a program is killed without
  restoring the screen, the rest of that session is missing from the `.txt`.
- The `.txt` uses the session's startup width (resizing a window does not reach
  the shell inside `script`). Lines the terminal wrapped are written as one line,
  so your editor wraps them; line breaks a program printed itself stay. Output
  reaches the `.txt` about 0.5 s after it stops (the last rows are held back in
  case the shell redraws them); the line you are still typing appears once you
  press Enter.
- Daemon errors go to `~/ghostty-logs/daemon.err`.
- Do not `cat` a raw log in a live terminal: it replays the recorded escape
  sequences (titles, clipboard writes) and the output is recorded again. There is
  no guard; use the `.txt` to read a log.
- Files use your default umask. With the usual macOS `umask 022` they are
  readable by other local users; run `umask 077` in the shell or
  `chmod 600 ~/ghostty-logs/*` if they must stay private. Logs are never deleted
  automatically, and may contain secrets you typed.
- After changing the renderer, run `python3 test_ghostty_log.py`.
