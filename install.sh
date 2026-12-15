#!/bin/sh
# Install or remove Ghostty session logging for the current user (macOS only).
#
#   ./install.sh                  install or update (zsh hook + launchd agent) and restart the daemon
#   ./install.sh --log-dir DIR    same, and record new sessions to DIR (default ~/ghostty-logs; kept on updates)
#   ./install.sh --uninstall      stop the agent and remove it and the .zshrc hook; program files and logs are kept
#
# Running the installer again is safe.

set -eu

SRC_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
TARGET_DIR="$HOME/ghostty-session-log"
LOG_DIR_FILE="$TARGET_DIR/log-dir"  # read by the zsh hook at every session start
ZSHRC="$HOME/.zshrc"
MARK_BEGIN="# >>> Ghostty session logging >>>"
MARK_END="# <<< Ghostty session logging <<<"
HOOK_PATH="ghostty-session-log/ghostty-session-log.zsh"
LABEL="com.ghostty-session-log.daemon"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
GUI="gui/$(id -u)"

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

MODE=install
NEW_LOG_DIR=
while [ $# -gt 0 ]; do
    case "$1" in
        --uninstall) MODE=uninstall ;;
        --log-dir)
            [ $# -ge 2 ] || die "--log-dir needs a folder."
            NEW_LOG_DIR=$2
            shift
            ;;
        --log-dir=*) NEW_LOG_DIR=${1#--log-dir=} ;;
        -h|--help)
            printf 'Usage: %s [--log-dir DIR] | --uninstall\n' "$0"
            exit 0
            ;;
        *)
            printf 'Unknown argument: %s\n' "$1" >&2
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

# The folder in use now: the one saved by an earlier install, else the default.
OLD_LOG_DIR="$HOME/ghostty-logs"
if [ -s "$LOG_DIR_FILE" ]; then OLD_LOG_DIR=$(cat "$LOG_DIR_FILE"); fi
LOG_DIR=$OLD_LOG_DIR

# Turn --log-dir into an absolute, resolved path, creating the folder.
resolve_log_dir() {
    d=$1
    case "$d" in "~") d=$HOME ;; "~/"*) d=$HOME/${d#"~/"} ;; esac
    case "$d" in
        "") die "--log-dir is empty." ;;
        *'
'*|*'&'*|*'<'*|*'>'*) die "--log-dir must not contain a newline or & < > (it goes into the launchd plist): $d" ;;
    esac
    mkdir -p "$d" || die "cannot create the log folder $d"
    d=$(CDPATH= cd -- "$d" && pwd -P) || die "cannot open the log folder $1"
    # Keep logs out of the program folder (and out of its git checkout, when installed from one).
    home=$(CDPATH= cd -- "$HOME" && pwd -P)
    case "$d/" in
        "$home/ghostty-session-log/"*|"$TARGET_DIR/"*) die "the log folder must not be inside the program folder $TARGET_DIR." ;;
    esac
    printf '%s\n' "$d"
}

unlock_logs() {
    # The daemon unlocks on a clean stop; this covers a crash. Raw logs must never stay undeletable.
    find "$1" -maxdepth 1 -name '*.raw.log' -exec chflags nouappnd {} + 2>/dev/null || :
}

backup_zshrc() {
    [ -f "$ZSHRC" ] || return 0
    bak="$ZSHRC.bak-ghostty-$(date +%Y%m%d-%H%M%S)-$$"
    cp -p "$ZSHRC" "$bak"
    say "Backed up .zshrc -> $bak"
}

install_files() {
    [ -f "$SRC_DIR/ghostty-session-log.zsh" ] || die "missing ghostty-session-log.zsh in $SRC_DIR"
    [ -f "$SRC_DIR/ghostty-log.py" ] || die "missing ghostty-log.py in $SRC_DIR"
    [ -d "$SRC_DIR/vendor/pyte" ] || die "missing vendor/pyte in $SRC_DIR"

    umask 022
    mkdir -p "$TARGET_DIR"

    for f in ghostty-session-log.zsh ghostty-log.py test_ghostty_log.py README.md README.zh-CN.md README.es.md install.sh; do
        [ -f "$SRC_DIR/$f" ] || continue
        [ "$SRC_DIR/$f" = "$TARGET_DIR/$f" ] && continue
        cp -p "$SRC_DIR/$f" "$TARGET_DIR/$f"
    done

    if [ "$SRC_DIR/vendor" != "$TARGET_DIR/vendor" ]; then
        rm -rf "$TARGET_DIR/vendor"
        cp -R "$SRC_DIR/vendor" "$TARGET_DIR/vendor"
    fi

    chmod +x "$TARGET_DIR/install.sh" 2>/dev/null || :
    printf '%s\n' "$LOG_DIR" > "$LOG_DIR_FILE"
    say "Installed files in $TARGET_DIR"
}

add_hook() {
    if [ -f "$ZSHRC" ] && grep -qF "$HOOK_PATH" "$ZSHRC"; then
        say ".zshrc already sources the script; leaving it unchanged."
        return 0
    fi

    backup_zshrc
    tmp=$(mktemp "${TMPDIR:-/tmp}/ghostty-zshrc.XXXXXX")
    {
        printf '%s\n' "$MARK_BEGIN"
        printf '%s\n' '[[ -r "$HOME/ghostty-session-log/ghostty-session-log.zsh" ]] \'
        printf '%s\n' '    && source "$HOME/ghostty-session-log/ghostty-session-log.zsh"'
        printf '%s\n' "$MARK_END"
        if [ -f "$ZSHRC" ]; then cat "$ZSHRC"; fi
    } > "$tmp"

    if ! zsh -n "$tmp" 2>/dev/null; then
        rm -f "$tmp"
        die "generated .zshrc failed the syntax check; nothing changed."
    fi

    cat "$tmp" > "$ZSHRC"
    rm -f "$tmp"
    say "Added the source block to $ZSHRC"
}

remove_hook() {
    [ -f "$ZSHRC" ] || { say "No $ZSHRC; nothing to remove."; return 0; }

    if ! grep -qF "$HOOK_PATH" "$ZSHRC" && ! grep -qF "$MARK_BEGIN" "$ZSHRC"; then
        say "No Ghostty session logging block found in .zshrc."
        return 0
    fi

    backup_zshrc
    tmp=$(mktemp "${TMPDIR:-/tmp}/ghostty-zshrc.XXXXXX")
    awk '
        /^# >>> Ghostty session logging >>>$/ { inblock = 1; next }
        /^# <<< Ghostty session logging <<<$/ { inblock = 0; next }
        inblock { next }
        index($0, "ghostty-session-log/ghostty-session-log.zsh") { next }
        /^# --- Ghostty session recording/ { next }
        { print }
    ' "$ZSHRC" > "$tmp"

    if ! zsh -n "$tmp" 2>/dev/null; then
        rm -f "$tmp"
        die "rewritten .zshrc failed the syntax check; nothing changed."
    fi

    cat "$tmp" > "$ZSHRC"
    rm -f "$tmp"
    say "Removed the source block from $ZSHRC"
}

check_python() {
    if ! command -v python3 >/dev/null 2>&1; then
        say "warning: python3 not found; sessions will write raw logs only."
        return 1
    fi
    if ! python3 - "$TARGET_DIR" <<'PY'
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
        <string>$TARGET_DIR/ghostty-log.py</string>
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
        # An update must not leave the old process running: restart the job on the files just installed.
        launchctl kickstart -k "$GUI/$LABEL" >/dev/null 2>&1 || :
        say "Started launchd agent $LABEL"
    else
        say "warning: could not start the agent. Sessions still record raw logs; render them with:"
        say "  $py $TARGET_DIR/ghostty-log.py daemon"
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
    # The program folder is never deleted (it may be your git checkout); only the saved log folder is forgotten.
    rm -f "$LOG_DIR_FILE"
    say "Program files were kept in $TARGET_DIR (delete them yourself if no longer needed)."
    say "Logs were kept in $LOG_DIR (delete manually if no longer needed)."
}

if [ "$MODE" = install ]; then
    command -v sandbox-exec >/dev/null 2>&1 ||
        say "warning: sandbox-exec not found; new sessions will NOT be recorded (the hook fails closed)."
    if [ -n "$NEW_LOG_DIR" ]; then
        LOG_DIR=$(resolve_log_dir "$NEW_LOG_DIR")
    fi
    MOVED=
    if [ "$LOG_DIR" != "$OLD_LOG_DIR" ] && { [ -f "$PLIST" ] || [ -s "$LOG_DIR_FILE" ]; }; then
        MOVED=1
        say "warning: the log folder changes from $OLD_LOG_DIR to $LOG_DIR."
        say "  - New Ghostty sessions record to the new folder; sessions already open keep writing to the old one."
        say "  - The daemon is restarted and watches only the new folder: the .txt of sessions still open"
        say "    in the old folder stops updating, and raw logs there are no longer locked."
        say "  - Existing logs are not moved."
    fi
    install_files
    zsh -n "$TARGET_DIR/ghostty-session-log.zsh" || die "installed script failed the syntax check."
    add_hook
    if check_python; then
        install_agent
    else
        say "warning: daemon not installed; sessions still record raw logs."
        say "  install python3 (or fix the installed files) and run ./install.sh again."
    fi
    if [ -n "$MOVED" ]; then unlock_logs "$OLD_LOG_DIR"; fi

    say ""
    say "Done. Open a new Ghostty window to start recording."
    say "  raw logs:   $LOG_DIR/*.raw.log"
    say "  text logs:  $LOG_DIR/*.txt   (written live by the daemon; errors in $LOG_DIR/daemon.err)"
    say "  uninstall:  $TARGET_DIR/install.sh --uninstall"
else
    remove_agent
    remove_hook
    forget_log_dir
    say ""
    say "Done. Open a new Ghostty window to stop recording new sessions."
    say "Existing windows keep recording until they are closed."
fi
