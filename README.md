# Ghostty Session Logger (macOS)

Automatic terminal session recording for **Ghostty + zsh**, with a live cleaned
copy and a best-effort guard against accidentally reading the active log in the
same session.

<!-- REVIEW(active-log, alt-recovery, width, token-zle): behavior below changed after the initial import. -->

## What it does

- Every interactive Ghostty window/tab starts a recording automatically.
- Two files are produced per session:
  - `*.raw.log` — the raw terminal byte stream (source of truth)
  - `*.clean.txt` — a live, readable rendering at the session's startup width
- `ghostlog` re-renders the raw log at the current terminal width, so the
  wrapping matches the window you are reading in.
- Each session filename contains a random token. A ZLE `accept-line` guard
  refuses interactive commands whose typed line mentions the token,
  `CURRENT_GHOSTTY_LOG`, or the log directory. Command-name wrappers add a second
  best-effort layer for post-expansion arguments.
- This is not a security boundary: scripts, subprocesses, variable indirection,
  and copies can bypass it.
- `ghostlog` shows a menu of recent logs and pages the selected raw log.

## Requirements

- macOS with Ghostty
- zsh (default on macOS)
- python3 (used for the clean copy; without it only raw logs are written)

`pyte` and `wcwidth` are bundled in `vendor/`. No `pip install` is needed.

## Install

```sh
cd /path/to/ghostty-logger
./install.sh
```

The installer:

1. Copies the runtime files to `~/ghostty-session-log/`
2. Backs up `~/.zshrc` to `~/.zshrc.bak-ghostty-<timestamp>-<pid>`
3. Adds the source block to the top of `~/.zshrc` (skipped if already present)
4. Checks that `zsh` syntax is valid and that `python3` can import the bundled
   libraries

Then open a new Ghostty window.

## Directories and files used

| Path | Purpose |
| --- | --- |
| `~/ghostty-session-log/` | Installed program (`ghostty-session-log.zsh`, `ghostty-log.py`, `vendor/`) |
| `~/ghostty-logs/` | Session logs (directory mode 755, files mode 644; world-readable) |
| `~/ghostty-logs/*.raw.log` | Raw terminal byte stream (filename includes a random session token) |
| `~/ghostty-logs/*.clean.txt` | Live rendered text at the session's startup width (best effort); `ghostlog` re-renders raw at the current width |
| `~/ghostty-logs/*.sha256` | Checksum written when a session ends |
| `~/ghostty-logs/follower.err` | Python helper errors, if any |
| `~/.zshrc` | One source block added at the top |
| `~/.zshrc.bak-ghostty-*` | Backups created by the installer |

<!-- REVIEW(width): .clean.txt is the live cache; ghostlog re-renders raw at the current width. -->
<!-- REVIEW(permissions): logs are intentionally world-readable (755/644) for sharing. -->
<!-- REVIEW(retention): automatic 30-day deletion was removed. -->

Logs are kept until you delete them; there is no automatic age-based cleanup.
Watch the size of `~/ghostty-logs` if you record long sessions.

Logs are **world-readable by design** so they can be shared. Only the owner keeps
write access. Do not record passwords or other secrets; if a log does contain
sensitive data, `chmod 600` it and consider deleting it.

## Usage

<!-- REVIEW(active-log, alt-recovery, width, token-zle): usage notes for the changed behavior. -->

- Recording starts by itself; just use the terminal.
- Run `ghostlog` to pick one of the 15 most recent logs. It renders the raw log
  at the current terminal width, so resizing the window before reading gives
  correctly wrapped text.
  The current session's log is hidden on purpose: paging it in the same session
  would feed the output back into the recording. To read it, use another
  terminal or `open -t <clean.txt>`.
- Full-screen programs (`vim`, `less`, `top`, `opencode`, …) are not rendered
  into `.clean.txt`; a marker line is written instead. Use the raw log for those.
- If a full-screen program dies without restoring the screen (SIGKILL, crash,
  `reset`), the next shell prompt ends the marker block. The zsh hook emits an
  `OSC 133;A` prompt marker for this; the clean copy resumes and the raw log is
  untouched.
- The active-log guard is best-effort. The ZLE `accept-line` check sees the
  whole typed line, including redirections; shell wrappers cover expanded
  arguments of common readers. `open` and `ghostlog` are exempt because they do
  not print the file into the PTY. It is not a security boundary: scripts,
  subprocesses, variable indirection, and copies can bypass it. `ghostlog` and
  `render` also refuse the active log.

## Uninstall

```sh
cd /path/to/ghostty-logger
./install.sh --uninstall
```

This removes the source block from `~/.zshrc`. It also removes
`~/ghostty-session-log/` unless the installer itself is running from that
directory; in that case it prints the command to remove the folder manually:

```sh
rm -rf ~/ghostty-session-log
```

Logs are **kept** by the uninstaller. Delete them manually if you no longer need
them:

```sh
rm -rf ~/ghostty-logs
```

Open a new Ghostty window after uninstalling. Existing windows keep recording
until they are closed.

## Manual uninstall

If the installer is no longer available:

1. Open `~/.zshrc` and remove the block that sources
   `~/ghostty-session-log/ghostty-session-log.zsh`.
2. Remove the program:
   ```sh
   rm -rf ~/ghostty-session-log
   ```
3. Optionally remove the logs:
   ```sh
   rm -rf ~/ghostty-logs
   ```
