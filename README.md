# Ghostty Session Logger (macOS)

**English** | [简体中文](README.zh-CN.md) | [Español](README.es.md)

## Purpose

Keep a complete record of every interactive Ghostty (zsh) session: a raw
capture of the terminal stream and a clean plain-text transcript, written live.
A session can never read its own log, so its log is never printed back into the
terminal that is being recorded (which would feed the log into itself and replay
its escape sequences).

## Tech stack

| Piece | Used for |
| --- | --- |
| zsh | The hook, sourced from `~/.zshrc`, that starts recording |
| `script(1)` | Records every byte of the terminal (PTY) stream |
| `sandbox-exec` (macOS Seatbelt) | Keeps the recorded session from reading its own logs |
| Python 3 + [pyte](https://github.com/selectel/pyte) + [wcwidth](https://github.com/jquast/wcwidth) | The daemon that renders raw logs to text; pyte and wcwidth are bundled in `vendor/` |
| launchd, kqueue | Keep the daemon running; wake it only when something happens |
| Extended attributes, `chflags uappnd` | Per-file state and width; append-only lock on raw logs |
| POSIX `sh` | `install.sh` |

Requires macOS, Ghostty, zsh and Python 3. The `python3` that comes with macOS
needs the Xcode Command Line Tools (`xcode-select --install`); without Python 3,
raw logs are still recorded but no `.txt` is written. Everything else ships with
macOS or with this repository.

## How it works

```
Ghostty
└─ zsh (runs the hook, not sandboxed)
   └─ exec sandbox-exec … script -q -F <raw log>   same pid, now sandboxed
      └─ zsh (the shell you type in)                inherits the sandbox
launchd
└─ ghostty-log.py daemon                           outside the sandbox: reads raw, writes .txt
```

1. A new Ghostty window starts zsh, which sources the hook. The hook creates
   `~/ghostty-logs/ghostty_<time>_<pid>.raw.log` and stores the window width on
   it as an extended attribute.
2. The hook replaces itself (`exec`) with `script` running under `sandbox-exec`.
   `script` records the whole terminal stream, control sequences included, into
   the raw log, and starts the shell you work in.
3. The daemon, a launchd agent outside the session, follows every raw log
   read-only, replays it through a terminal emulator (pyte) and writes the
   visible text to `ghostty_<time>_<pid>.txt` next to it while the session runs.

The sandbox profile is built per session and denies reading exactly two files,
by resolved absolute path (Seatbelt matches resolved paths; `/tmp` is
`/private/tmp`): this session's raw log and its `.txt`.

```scheme
(version 1)
(allow default)
(deny file-read-data (literal (param "gsl_raw")) (literal (param "gsl_txt")))
```

Every process started in the session inherits it, so `cat`, redirections,
absolute paths, subshells and interpreters all fail with "Operation not
permitted". Writing (`script` appends to the raw log) and metadata (`stat`,
xattrs) still work. The daemon and other windows are outside the sandbox, and
past sessions are not in the profile, so they stay readable.

If `sandbox-exec` is missing, the session starts without recording and prints a
warning, rather than recording unprotected. The same happens if the log folder
cannot be written (for example, it is on a drive that is not mounted).

Limits: the sandbox only covers the session's own process tree; it is not a full
security boundary. Helpers outside it (`open <file>`, launchd jobs, `osascript`)
can still read the log; they do not print into the PTY, so there is no feedback
loop. A hard link to the log made before the session started is not covered (the
rule matches paths, not inodes). Apple marks `sandbox-exec` as deprecated; if it
is removed, recording stops as described above.

## Files

Shipped in this repository:

| File | What it is |
| --- | --- |
| `ghostty-session-log.zsh` | The zsh hook: creates the raw log and starts the sandboxed `script` |
| `ghostty-log.py` | The renderer daemon (`ghostty-log.py daemon [--once] [LOG_DIR]`) |
| `install.sh` | Installs, updates and uninstalls |
| `test_ghostty_log.py` | Self-checks for the renderer, the `.txt` states and the sandbox profile |
| `vendor/` | Bundled pyte 0.8.2 and wcwidth 0.9.6, with their licenses |
| `README.md`, `README.zh-CN.md`, `README.es.md` | This documentation |

Generated on your machine (`<clone>` is wherever you cloned this repository; `<time>` is `YYYYmmdd_HHMMSS`; `~/ghostty-logs` is the default log folder, see [Log folder](#log-folder)):

| Path | Created by | Notes |
| --- | --- | --- |
| `<clone>/log-dir` | `install.sh` | The log folder; the hook reads it at every session start (ignored by git) |
| Block in `~/.zshrc` between `# >>> Ghostty session logging >>>` markers | `install.sh` | Sources the hook |
| `~/.zshrc.bak-ghostty-<time>-<pid>` | `install.sh` | Backup made before each `.zshrc` change |
| `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist` | `install.sh` | The launchd agent |
| `~/ghostty-logs/ghostty_<time>_<pid>.raw.log` | Hook + `script` | One per session; xattr `com.ghostty-session-log.cols`; append-only while Ghostty runs |
| `~/ghostty-logs/ghostty_<time>_<pid>.txt` | Daemon | Plain-text transcript; xattr `com.ghostty-session-log.done` |
| `~/ghostty-logs/daemon.err` | launchd | Daemon errors |

`./install.sh -a --uninstall` stops the daemon and removes the plist, the `.zshrc`
block and `log-dir`. It deletes no folder: the clone, the logs and the `.zshrc`
backups are kept. Logs from older versions have
an extra `_<token>` before the extension and are still rendered.

## Install / uninstall

Clone the repository anywhere and run the installer from the clone. Nothing is
copied: `~/.zshrc` and the launchd agent point at the clone, so keep it in place
while installed (after moving it, run `./install.sh -a` from the new place).

```sh
./install.sh -h                   # help: every option, with examples (also shown with no arguments)
./install.sh -a                   # install or update: adds a block to ~/.zshrc (backup is made) and restarts the daemon
./install.sh -a --log-dir DIR     # the same, and record new sessions to DIR instead of ~/ghostty-logs
./install.sh -a --uninstall       # stop the daemon, remove it and the block; program files and logs are kept
```

Nothing changes without `-a` (`--apply`): the same command without it is a dry
run that prints what it would do, including any warning.

Run `./install.sh -a` from a terminal that is not recorded, such as Terminal.app.
Every recorded Ghostty session is sandboxed, and launchd refuses to start or
stop the daemon from inside it, so the installer stops there without changing
anything.

Then open a new Ghostty window. Run `./install.sh -a` again after updating the
clone (for example after `git pull`): it restarts the running daemon on the new
files, so no separate restart is needed.

### Log folder

Logs go to `~/ghostty-logs` unless you choose another folder with `--log-dir`.
The choice is saved in `<clone>/log-dir` and kept by later updates;
the rest of this README writes `~/ghostty-logs` for whichever folder is in use.
The folder must not be inside the clone, nor in a place macOS protects from
background jobs: `~/Desktop`, `~/Documents`, `~/Downloads`, `~/Library` (except
`~/Library/Logs`, which is fine), iCloud Drive and drives under `/Volumes`. The
daemon has no access there, so raw logs would be recorded but no `.txt` written.
The installer refuses such a folder, also one saved by an earlier version, and
asks for another one.
Uninstalling forgets the choice, so a later install starts again from
`~/ghostty-logs`.

Changing the folder of an existing install takes effect for new Ghostty
sessions; sessions already open keep writing to the old folder. The installer
prints a warning, because the restarted daemon watches only the new folder: the
`.txt` of sessions still open in the old folder stops updating, and raw logs
there are unlocked. Existing logs are not moved.

## The daemon

`install.sh` writes `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
and starts it; launchd keeps it running and restarts it after a crash or login.

- The one daemon process handles every `*.raw.log` itself; there is no
  separate job per file. It renders each raw log from the start and follows it
  while its session runs, so sessions that open and close within a second, or
  while the daemon was stopped, are rendered as soon as it looks again.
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

Purpose: the raw log is the only full copy of a session, and once it is deleted
it cannot be recovered. The lock stops a live recording from being deleted,
moved or emptied by accident. The sandbox does not cover this, because it only
blocks reading. Only raw logs are locked; `.txt` files stay free to edit and
delete.

How: while Ghostty runs, the daemon sets the append-only flag
(`chflags uappnd`; `ls -lO` shows `uappnd`) on every `*.raw.log`. `script` can
keep appending, but `rm`, `mv` (also to the Trash) and truncating (`: > file`)
fail with "Operation not permitted". The daemon finds Ghostty by name and uses
kqueue to notice when it exits.

| Situation | Raw logs |
| --- | --- |
| Ghostty is running | All locked, old sessions too. A new session's log is locked after its first output, because `script` truncates the file when it opens it |
| Ghostty quits or crashes | All unlocked at once. To unlock sooner, run `chflags nouappnd ~/ghostty-logs/*.raw.log` |
| The daemon stops (normally, or by `./install.sh -a --uninstall`) | All unlocked before it exits. If it is killed, the locks stay until launchd restarts it |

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
  sequences (titles, clipboard writes). The sandbox only covers this session's own
  logs; use the `.txt` to read a log.
- Files use your default umask. With the usual macOS `umask 022` they are
  readable by other local users; run `umask 077` in the shell or
  `chmod 600 ~/ghostty-logs/*` if they must stay private. Logs are never deleted
  automatically, and may contain secrets you typed.
