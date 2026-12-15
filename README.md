# Ghostty Session Logger (macOS)

**English** | [简体中文](README.zh-CN.md) | [Español](README.es.md)

Records every interactive Ghostty (zsh) session. Two single-purpose parts:

| Part | Only job |
| --- | --- |
| `ghostty-session-log.zsh` | Write the **raw** terminal stream (all control sequences) to `~/ghostty-logs/ghostty_<time>_<pid>_<token>.raw.log`, and stop the current session from reading its own logs (raw and text). |
| `ghostty-log.py` | One background daemon (launchd agent) for all sessions: follows each raw log read-only and writes a control-sequence-free copy `…_<token>.txt` next to it, live while the session runs. Never modifies the raw log. |

The random token is in every file name of a session; the guard matches on it.
Past sessions have other tokens and stay readable.

The guard is best-effort, not a security boundary (scripts, subprocesses and
copies bypass it). `open <file>` is allowed because it does not print into the PTY.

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
  Delete a `.txt` to have it rendered again: a finished session comes back in
  full on the next scan, a live one starts over (see below).
- The terminal width is stored on the raw log itself, as the extended attribute
  `com.ghostty-session-log.cols` (set by the shell with zsh's `zsetattr`; see it
  with `xattr -l file`). There is no separate file, and it travels with the log
  when you move it (or copy it with `cp -p` or Finder). Logs without it are
  rendered at 200 columns.
  `.cols` files from older versions are moved onto their raw log and removed
  when the daemon starts; a `.cols` without a raw log is deleted.

### Locked raw logs

While Ghostty is running, the daemon marks every `*.raw.log` append-only
(`chflags uappnd`, shown as `uappnd` by `ls -lO`). The recording keeps growing, but
`rm`, `mv` (also moving to the Trash) and truncating (`: > file`) fail with
"Operation not permitted". Reading is not affected. Only raw logs are locked; the
`.txt` files stay freely deletable and editable.

The lock belongs to the daemon, so it only exists while the daemon is running.
It watches the Ghostty process (found by name) and sets or clears the locks:

| Situation | Raw logs |
| --- | --- |
| Ghostty is running and the daemon is running | **Locked**: all of them, old sessions too |
| A new session starts | Locked after its first output (see below) |
| A tab or window is closed | Stays locked; the lock follows the app, not the tab |
| **Ghostty exits** (quit or crash) | **All unlocked** at once |
| The daemon starts while Ghostty is not running | All unlocked (this repairs locks left by a daemon that died) |
| The daemon starts while Ghostty is running | All locked |
| The daemon is stopped normally (`launchctl bootout`, uninstall, logout) | All unlocked before it exits |
| The daemon is killed (`kill -9`) or crashes | Locks stay until launchd restarts it and the rules above apply again |
| The daemon is not installed or not running | Nothing is locked or rendered |
| `./install.sh --uninstall` | All unlocked |

A live session's log is locked only once its first output has arrived:
`script` truncates the file when it opens it, and the flag would make that fail
and the tab would not start.

To get at a log early, run `chflags nouappnd ~/ghostty-logs/*.raw.log`, or quit
Ghostty. The lock only guards against accidents; the owner can always remove it.
It does not stop a session from reading its own log, which is what the shell
guard is for.

### Starting a `.txt` over

Delete (`rm`) or move away (`mv x.txt archive/`) the `.txt` of a session that is
still running and the daemon continues in a fresh `.txt` that holds only what is
written afterwards. If the daemon itself restarts, it renders the whole session
again. A moved-away file loses its tag, so the daemon never touches it again.

A finished session whose `.txt` is deleted or moved away is rendered again in
full on the next scan (60 s). If an editor saves a live `.txt` by replacing the
file, the new file is treated as yours and the daemon keeps writing the rest of
that session into the old, no-longer-visible copy.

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
  sequences (titles, clipboard writes). The guard only covers this session's own
  log; use the `.txt` to read a log.
- Files use your default umask. With the usual macOS `umask 022` they are
  readable by other local users; run `umask 077` in the shell or
  `chmod 600 ~/ghostty-logs/*` if they must stay private. Logs are never deleted
  automatically, and may contain secrets you typed.
- After changing the renderer, run `python3 test_ghostty_log.py`.
