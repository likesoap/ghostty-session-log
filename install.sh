#!/bin/sh
# Install or remove Ghostty session logging for the current user (macOS only).
# Runs from wherever this repository is cloned: ~/.zshrc and the launchd agent point at this folder.
# Run ./install.sh -h for the options. Nothing changes without -a/--apply; running it again is safe.

set -eu

APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)  # this clone; the hook and the daemon run from here
LOG_DIR_FILE="$APP_DIR/log-dir"  # read by the zsh hook (next to it) at every session start
ZSHRC="$HOME/.zshrc"
MARK_BEGIN="# >>> Ghostty session logging >>>"
MARK_END="# <<< Ghostty session logging <<<"
HOOK_LINE="[[ -r '$APP_DIR/ghostty-session-log.zsh' ]] && source '$APP_DIR/ghostty-session-log.zsh'"
LABEL="com.ghostty-session-log.daemon"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
GUI="gui/$(id -u)"

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# A path as ~/... when it is under the home folder (for messages only).
show() { case "$1" in "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;; *) printf '%s' "$1" ;; esac; }
APP_SHOW=$(show "$APP_DIR")

# The folder in use now: the one saved next to the hook, else the running agent's (a moved clone or an
# older version), else the default.
OLD_LOG_DIR=
if [ -s "$LOG_DIR_FILE" ]; then
    OLD_LOG_DIR=$(cat "$LOG_DIR_FILE")
elif [ -f "$PLIST" ]; then
    OLD_LOG_DIR=$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:3' "$PLIST" 2>/dev/null) || OLD_LOG_DIR=
fi
[ -n "$OLD_LOG_DIR" ] || OLD_LOG_DIR="$HOME/ghostty-logs"
LOG_DIR=$OLD_LOG_DIR

usage() {
    cat <<EOF
Usage: ./install.sh -a [--log-dir DIR]     install or update
       ./install.sh -a --uninstall         uninstall
       ./install.sh [options without -a]   dry run: show what would happen
       ./install.sh -h                     this help (also printed with no arguments)

Ghostty session logging for the current user (macOS). Nothing is changed unless
-a/--apply is given.

Options:
  -a, --apply      Make the changes. Without it every command is a dry run: it checks
                   the arguments, prints the plan and any warning, and exits
                   without touching any file, the daemon or ~/.zshrc.

  --log-dir DIR    Record new sessions to DIR instead of ~/ghostty-logs. DIR is
                   created if missing; ~ and relative paths are allowed. The
                   choice is saved in $APP_SHOW/log-dir and kept by
                   later updates, so give it only to change the folder. A change
                   affects new Ghostty sessions only: open sessions keep writing
                   to the old folder, which the restarted daemon no longer
                   watches (their .txt stops updating, their raw logs are
                   unlocked). Existing logs are not moved. DIR must not contain
                   a newline or & < >, and must not be inside this folder or a
                   place macOS protects from background jobs (~/Desktop,
                   ~/Documents, ~/Downloads, ~/Library except ~/Library/Logs,
                   iCloud Drive, /Volumes): the daemon could not write .txt
                   files there. A refused folder is asked for again.

  --uninstall      Stop and remove the launchd agent, remove the ~/.zshrc block
                   (after a backup) and forget the saved log folder. Deletes no
                   folder: this folder and all logs are kept. Cannot be combined
                   with --log-dir.

  -h, --help       Print this help and exit. Takes precedence over other options.

Install or update (-a without --uninstall):
  - uses the files in this folder ($APP_SHOW) where they are; nothing is copied
  - adds a block to ~/.zshrc that sources the hook from this folder (a backup is
    made first; a block pointing at another folder is replaced)
  - writes the launchd agent $LABEL, which runs the daemon from this folder,
    and (re)starts it
  Then open a new Ghostty window. Keep this folder while installed: after moving
  it, run ./install.sh -a from the new place.

Examples:
  ./install.sh -a                             first install, or update after git pull
                                              (keeps the saved log folder)
  ./install.sh --log-dir ~/Documents/logs     preview a folder change; nothing is changed
  ./install.sh -a --log-dir ~/Documents/logs  record new sessions to ~/Documents/logs
  ./install.sh -a --log-dir ~/ghostty-logs    switch back to the default folder
  ./install.sh --uninstall                    preview the uninstall
  ./install.sh -a --uninstall                 uninstall; this folder and the logs stay

Current log folder: $(show "$OLD_LOG_DIR")
EOF
}

[ $# -gt 0 ] || { usage; exit 0; }
MODE=install
APPLY=
NEW_LOG_DIR=
for a in "$@"; do case "$a" in -h|--help) usage; exit 0 ;; esac; done
while [ $# -gt 0 ]; do
    case "$1" in
        -a|--apply) APPLY=1 ;;
        --uninstall) MODE=uninstall ;;
        --log-dir)
            [ $# -ge 2 ] || die "--log-dir needs a folder."
            NEW_LOG_DIR=$2
            shift
            ;;
        *)
            printf 'Unknown argument: %s (see ./install.sh --help)\n' "$1" >&2
            exit 2
            ;;
    esac
    shift
done
[ "$MODE" = install ] || [ -z "$NEW_LOG_DIR" ] || die "--log-dir cannot be used with --uninstall."

[ "$(uname -s)" = Darwin ] || die "This solution is macOS-only."
[ -n "${HOME:-}" ] || die "HOME is not set."
command -v zsh >/dev/null 2>&1 || die "zsh not found."
command -v script >/dev/null 2>&1 || die "script(1) not found."
case "$APP_DIR" in
    *"'"*|*'&'*|*'<'*|*'>'*|*'
'*) die "the path of this folder must not contain ' & < > or a newline (it goes into ~/.zshrc and the launchd plist): $APP_DIR" ;;
esac

# Turn a folder name into an absolute path with symlinks resolved, without creating anything.
resolve_log_dir() {
    d=$1
    case "$d" in "~") d=$HOME ;; "~/"*) d=$HOME/${d#"~/"} ;; esac
    case "$d" in
        "") die "the log folder is empty." ;;
        *'
'*|*'&'*|*'<'*|*'>'*) die "the log folder must not contain a newline or & < > (it goes into the launchd plist): $d" ;;
    esac
    case "$d" in /*) ;; *) d=$PWD/$d ;; esac
    while [ "$d" != / ] && [ "${d%/}" != "$d" ]; do d=${d%/}; done
    # Resolve the part that exists, so a symlink into a refused place is seen before anything is created.
    p=$d rest=
    while [ ! -d "$p" ]; do rest=/${p##*/}$rest; p=${p%/*}; [ -n "$p" ] || p=/; done
    p=$(CDPATH= cd -- "$p" && pwd -P) || die "cannot open $p"
    [ "$p" = / ] && p=
    printf '%s%s\n' "$p" "$rest"
}

HOME_REAL=$(CDPATH= cd -- "$HOME" && pwd -P)
# Why a log folder cannot be used, or nothing. The daemon is a background job without macOS privacy
# permissions (TCC), so it cannot read the protected places; recording would work but no .txt be written.
forbidden_dir() {
    case "$1/" in "$APP_DIR/"*) echo "it is inside the program folder $APP_DIR (a git checkout)"; return ;; esac
    for h in "$HOME" "$HOME_REAL"; do
        case "$1/" in
            "$h/Desktop/"*|"$h/Documents/"*|"$h/Downloads/"*)
                echo "macOS protects ~/Desktop, ~/Documents and ~/Downloads from background jobs, so the daemon could not write any .txt"; return ;;
            "$h/Library/Logs/"*) ;;
            "$h/Library/"*)
                echo "macOS protects most of ~/Library (app data, iCloud Drive, cloud storage) from background jobs, so the daemon could not write any .txt"; return ;;
        esac
    done
    case "$1/" in
        /Volumes/*) echo "drives under /Volumes (external, network) are protected from background jobs, so the daemon could not write any .txt" ;;
    esac
}

unlock_logs() {
    # The daemon unlocks on a clean stop; this covers a crash. Raw logs must never stay undeletable.
    find "$1" -maxdepth 1 -name '*.raw.log' -exec chflags nouappnd {} + 2>/dev/null || :
}

check_files() {
    for f in ghostty-session-log.zsh ghostty-log.py vendor/pyte/__init__.py vendor/wcwidth/__init__.py; do
        [ -f "$APP_DIR/$f" ] || die "missing $f in $APP_DIR"
    done
    zsh -n "$APP_DIR/ghostty-session-log.zsh" || die "ghostty-session-log.zsh failed the syntax check."
}

backup_zshrc() {
    [ -f "$ZSHRC" ] || return 0
    bak="$ZSHRC.bak-ghostty-$(date +%Y%m%d-%H%M%S)-$$"
    cp -p "$ZSHRC" "$bak"
    say "Backed up .zshrc -> $bak"
}

# ~/.zshrc without our block (any folder), nor the unmarked lines of very old versions.
strip_hook() {
    awk '
        /^# >>> Ghostty session logging >>>$/ { inblock = 1; next }
        /^# <<< Ghostty session logging <<<$/ { inblock = 0; next }
        inblock { next }
        index($0, "ghostty-session-log/ghostty-session-log.zsh") { next }
        /^# --- Ghostty session recording/ { next }
        { print }
    ' "$ZSHRC"
}

# Replace ~/.zshrc with the file $1 after a syntax check and a backup.
write_zshrc() {
    if ! zsh -n "$1" 2>/dev/null; then
        rm -f "$1"
        die "the new .zshrc failed the syntax check; nothing changed."
    fi
    backup_zshrc
    cat "$1" > "$ZSHRC"
    rm -f "$1"
}

add_hook() {
    if [ -f "$ZSHRC" ] && grep -qxF "$HOOK_LINE" "$ZSHRC"; then
        say ".zshrc already sources the hook from $APP_DIR; leaving it unchanged."
        return 0
    fi
    tmp=$(mktemp "${TMPDIR:-/tmp}/ghostty-zshrc.XXXXXX")
    {
        printf '%s\n' "$MARK_BEGIN" "$HOOK_LINE" "$MARK_END"
        if [ -f "$ZSHRC" ]; then strip_hook; fi
    } > "$tmp"
    write_zshrc "$tmp"
    say "Added the source block for $APP_DIR to $ZSHRC"
}

remove_hook() {
    [ -f "$ZSHRC" ] || { say "No $ZSHRC; nothing to remove."; return 0; }
    tmp=$(mktemp "${TMPDIR:-/tmp}/ghostty-zshrc.XXXXXX")
    strip_hook > "$tmp"
    if cmp -s "$tmp" "$ZSHRC"; then
        rm -f "$tmp"
        say "No Ghostty session logging block found in .zshrc."
        return 0
    fi
    write_zshrc "$tmp"
    say "Removed the source block from $ZSHRC"
}

check_python() {
    if ! command -v python3 >/dev/null 2>&1; then
        say "warning: python3 not found; sessions will write raw logs only."
        return 1
    fi
    if ! python3 - "$APP_DIR" <<'PY'
import sys
sys.path.insert(0, sys.argv[1] + "/vendor")
import pyte
import wcwidth
compile(open(sys.argv[1] + "/ghostty-log.py").read(), "ghostty-log.py", "exec")
PY
    then
        say "warning: python3 cannot import the bundled pyte/wcwidth, or the renderer does not compile."
        return 1
    fi
}

install_agent() {
    py=$(command -v python3) || { say "warning: python3 not found; no daemon installed, raw logs only."; return 0; }
    mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
    cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$py</string>
        <string>$APP_DIR/ghostty-log.py</string>
        <string>daemon</string>
        <string>$LOG_DIR</string>
    </array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>ThrottleInterval</key><integer>10</integer>
    <key>ProcessType</key><string>Background</string>
    <key>StandardOutPath</key><string>/dev/null</string>
    <key>StandardErrorPath</key><string>$LOG_DIR/daemon.err</string>
</dict>
</plist>
PLISTEOF
    plutil -lint "$PLIST" >/dev/null || die "generated $PLIST is invalid."

    # Per-session followers of the previous version would write .txt files too; the daemon replays from byte 0.
    pkill -f 'ghostty-log.py follow' 2>/dev/null || :
    launchctl bootout "$GUI/$LABEL" 2>/dev/null || :
    # bootout returns before the old daemon is gone (it unlocks the logs on SIGTERM); bootstrapping too early fails with EIO
    n=0; while launchctl print "$GUI/$LABEL" >/dev/null 2>&1 && [ "$n" -lt 100 ]; do sleep 0.1; n=$((n + 1)); done
    n=0; until launchctl bootstrap "$GUI" "$PLIST" 2>/dev/null; do
        n=$((n + 1)); [ "$n" -lt 5 ] || break; sleep 1
    done
    if launchctl print "$GUI/$LABEL" >/dev/null 2>&1; then
        # An update must not leave the old process running: restart the job on the current files.
        launchctl kickstart -k "$GUI/$LABEL" >/dev/null 2>&1 || :
        say "Started launchd agent $LABEL"
    else
        die "could not start the launchd agent $LABEL, so no .txt is written and no raw log is locked.
  The new settings are saved; fix the cause and run ./install.sh -a again, or render by hand with:
  $py $APP_DIR/ghostty-log.py daemon"
    fi
}

remove_agent() {
    launchctl bootout "$GUI/$LABEL" 2>/dev/null || :
    unlock_logs "$LOG_DIR"
    if [ -f "$PLIST" ]; then
        rm -f "$PLIST"
        say "Removed launchd agent $LABEL"
    fi
}

forget_log_dir() {
    # The program folder is never deleted (it is your git checkout); only the saved log folder is forgotten.
    rm -f "$LOG_DIR_FILE"
    say "Program files were kept in $APP_DIR (delete them yourself if no longer needed)."
    say "Logs were kept in $LOG_DIR (delete manually if no longer needed)."
}

# launchd refuses to load or unload jobs for sandboxed processes, and every recorded Ghostty session is
# sandboxed: the daemon would be left stopped (install) or running (uninstall). Detected by trying to sandbox again.
if command -v sandbox-exec >/dev/null 2>&1 && ! sandbox-exec -p '(version 1)(allow default)' /usr/bin/true 2>/dev/null; then
    [ -z "$APPLY" ] || die "this shell is a recorded Ghostty session (sandboxed), and launchd refuses to start or stop
  the daemon from here. Nothing changed: run ./install.sh -a from a terminal that is not recorded, e.g. Terminal.app."
    say "warning: this shell is a recorded Ghostty session (sandboxed); launchd refuses to start or stop the"
    say "  daemon from here. Run ./install.sh -a from a terminal that is not recorded, e.g. Terminal.app."
fi

if [ "$MODE" = install ]; then
    check_files
    command -v sandbox-exec >/dev/null 2>&1 ||
        say "warning: sandbox-exec not found; new sessions will NOT be recorded (the hook fails closed)."
    # The saved folder may be a refused one (chosen before this check existed): ask for another one too.
    if [ -z "$NEW_LOG_DIR" ] && [ -n "$(forbidden_dir "$OLD_LOG_DIR")" ]; then NEW_LOG_DIR=$OLD_LOG_DIR; fi
    # A refused folder is asked for again (on a terminal) before anything is created or changed.
    while [ -n "$NEW_LOG_DIR" ]; do
        if LOG_DIR=$(resolve_log_dir "$NEW_LOG_DIR"); then
            why=$(forbidden_dir "$LOG_DIR")
            [ -n "$why" ] || break
            printf 'Cannot use %s as the log folder: %s.\n' "$LOG_DIR" "$why" >&2
        fi
        [ -t 0 ] || die "choose another folder with --log-dir, e.g. ~/ghostty-logs; nothing changed."
        printf 'Enter another log folder, e.g. ~/ghostty-logs (empty to cancel): ' >&2
        IFS= read -r NEW_LOG_DIR || NEW_LOG_DIR=
        [ -n "$NEW_LOG_DIR" ] || die "cancelled; nothing changed."
    done
    MOVED=
    if [ "$LOG_DIR" != "$OLD_LOG_DIR" ] && { [ -f "$PLIST" ] || [ -s "$LOG_DIR_FILE" ]; }; then
        MOVED=1
        say "warning: the log folder changes from $OLD_LOG_DIR to $LOG_DIR."
        say "  - New Ghostty sessions record to the new folder; sessions already open keep writing to the old one."
        say "  - The daemon is restarted and watches only the new folder: the .txt of sessions still open"
        say "    in the old folder stops updating, and raw logs there are no longer locked."
        say "  - Existing logs are not moved."
    fi
fi

if [ -z "$APPLY" ]; then
    say "Dry run: nothing was changed. With -a (--apply) this would:"
    if [ "$MODE" = install ]; then
        say "  - run from the files in $APP_DIR (nothing is copied)"
        say "  - make sure ~/.zshrc sources the hook from that folder"
        say "  - write and (re)start the launchd agent $LABEL"
        if [ -d "$LOG_DIR" ]; then say "  - record new sessions to $LOG_DIR"
        else say "  - create $LOG_DIR and record new sessions there"; fi
    else
        say "  - stop and remove the launchd agent $LABEL"
        say "  - remove the source block from ~/.zshrc (after a backup) and forget the saved log folder"
        say "  - keep the program files in $APP_DIR and the logs in $LOG_DIR"
    fi
    say "Run the same command with -a to apply it, or ./install.sh -h for help."
    exit 0
fi

if [ "$MODE" = install ]; then
    umask 022
    mkdir -p "$LOG_DIR" || die "cannot create the log folder $LOG_DIR"
    printf '%s\n' "$LOG_DIR" > "$LOG_DIR_FILE"
    add_hook
    if check_python; then
        install_agent
    else
        say "warning: daemon not installed; sessions still record raw logs."
        say "  install python3 (or fix the files) and run ./install.sh -a again."
    fi
    if [ -n "$MOVED" ]; then unlock_logs "$OLD_LOG_DIR"; fi

    say ""
    say "Done. Open a new Ghostty window to start recording."
    say "  raw logs:   $LOG_DIR/*.raw.log"
    say "  text logs:  $LOG_DIR/*.txt   (written live by the daemon; errors in $LOG_DIR/daemon.err)"
    say "  uninstall:  $APP_DIR/install.sh -a --uninstall"
else
    remove_agent
    remove_hook
    forget_log_dir
    say ""
    say "Done. Open a new Ghostty window to stop recording new sessions."
    say "Existing windows keep recording until they are closed."
fi
