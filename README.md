# Ghostty Session Logger (macOS)

Records every interactive Ghostty (zsh) session. Two single-purpose modules:

| Module | Only job |
| --- | --- |
| `ghostty-session-log.zsh` | Write the **raw** terminal stream (all control sequences) to `~/ghostty-logs/ghostty_<time>_<pid>_<token>.raw.log`, and stop the current session from reading its own logs (raw and text). |
| `ghostty-log.py` | One background daemon (launchd agent) for all sessions: follows each raw log read-only and writes a control-sequence-free copy next to it: `…_<token>.live.txt` while the session runs, renamed to `…_<token>.txt` when it ends. Never modifies the raw log. |

The random token is in every file name of a session; the guard matches on it.
Past sessions have other tokens and stay readable.

The guard is best-effort, not a security boundary (scripts, subprocesses and
copies bypass it). `open <file>` is allowed because it does not print into the PTY.

## Requirements

macOS, Ghostty, zsh, python3 (`pyte` and `wcwidth` are bundled in `vendor/`).

## Install / uninstall

```sh
./install.sh              # install: adds a block to ~/.zshrc (backup is made) and starts the daemon
./install.sh --uninstall  # stop the daemon, remove the block and ~/ghostty-session-log; logs are kept
```

Then open a new Ghostty window.

## The daemon

`install.sh` writes `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
and starts it; launchd keeps it running and restarts it after a crash or login.

- Every `*.raw.log` is a job. It is rendered from the start and followed while
  its session runs, so sessions that open and close within a second, or while
  the daemon was stopped, are rendered as soon as it looks again.
- The daemon sleeps in kqueue: it wakes only when a session writes, a session's
  process exits or a file appears in `~/ghostty-logs`, so idle sessions cost no CPU.
- While a session runs (or while the daemon catches up), its text is in
  `….live.txt`. When it is done, the file is renamed to `….txt` and tagged with
  an extended attribute (`xattr -l file` shows `com.ghostty-session-log.done`)
  holding the raw log's size and modification time.
- A tagged `.txt` is never rewritten, so you can edit it. An untagged `.txt` is
  also left alone: editors that save by replacing the file drop the tag, so an
  untagged `.txt` means you edited it. A leftover `.live.txt` (daemon stopped
  mid-render) is rendered again from the start.
- The session's width is in `…_<token>.cols`; logs without it use 200 columns.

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
- Files use your default umask. Logs are never deleted automatically, and may
  contain secrets you typed.
