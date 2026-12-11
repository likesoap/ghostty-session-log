# Ghostty Session Logger (macOS)

Records every interactive Ghostty (zsh) session. Two single-purpose modules:

| Module | Only job |
| --- | --- |
| `ghostty-session-log.zsh` | Write the **raw** terminal stream (all control sequences) to `~/ghostty-logs/ghostty_<time>_<pid>_<token>.raw.log`, and stop the current session from reading its own logs (raw and text). |
| `ghostty-log.py` | Follow the raw log read-only and write a control-sequence-free copy `…_<token>.txt` next to it. Never modifies the raw log. |

The random token is in every file name of a session; the guard matches on it.
Past sessions have other tokens and stay readable.

The guard is best-effort, not a security boundary (scripts, subprocesses and
copies bypass it). `open <file>` is allowed because it does not print into the PTY.

## Requirements

macOS, Ghostty, zsh, python3 (`pyte` and `wcwidth` are bundled in `vendor/`).

## Install / uninstall

```sh
./install.sh              # install, adds a block to ~/.zshrc (backup is made)
./install.sh --uninstall  # remove the block and ~/ghostty-session-log; logs are kept
```

Then open a new Ghostty window.

## Notes

- Full-screen programs (`vim`, `less`, `top`, …) appear in the `.txt` as one
  marker line; use the raw log for them. If such a program is killed without
  restoring the screen, the rest of that session is missing from the `.txt`.
- The `.txt` uses the session's startup width; the line being edited appears
  once finished or after 0.5 s idle.
- Follower errors go to `~/ghostty-logs/follower.err`.
- Files use your default umask. Logs are never deleted automatically, and may
  contain secrets you typed.
