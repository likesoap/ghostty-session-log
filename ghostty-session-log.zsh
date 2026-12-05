# Ghostty session recording (.raw.log) with a live clean copy (.clean.txt) (see README.md).
# Source from ~/.zshrc, before Oh My Zsh loads. Requires: Ghostty, python3.
# REVIEW: Blocks tagged REVIEW(...) were changed after the initial import.

_GSL_DIR="${0:A:h}"

# --- Auto-Start Ghostty Session Logger ---
if [[ -z "$UNDER_LOGGING" && $- == *i* && "$TERM_PROGRAM" == ghostty ]]; then
    LOG_DIR="$HOME/ghostty-logs"
    # REVIEW(permissions): logs are intentionally world-readable (755/644) so
    # they can be shared. Only the owner keeps write access.
    mkdir -p "$LOG_DIR"
    chmod 755 "$LOG_DIR" 2>/dev/null
    find "$LOG_DIR" -maxdepth 1 -type f \( -name 'ghostty_*' -o -name 'follower.err' \) \
        -exec chmod 644 {} \; 2>/dev/null
    export UNDER_LOGGING=1
    export CURRENT_GHOSTTY_LOG="$LOG_DIR/ghostty_$(date +%Y%m%d_%H%M%S)_$$.raw.log"
    find "$LOG_DIR" -name 'ghostty_*' -mtime +30 -delete 2>/dev/null
    print -P '%F{blue}[Ghostty Session Recording Started]%f'
    (umask 022; : > "$CURRENT_GHOSTTY_LOG")
    chmod 644 "$CURRENT_GHOSTTY_LOG" 2>/dev/null
    (umask 022; : >> "$LOG_DIR/follower.err")
    chmod 644 "$LOG_DIR/follower.err" 2>/dev/null
    if command -v python3 >/dev/null; then
        # follower renders the raw log into the .clean.txt file and exits when this shell's pid (script after exec) ends
        python3 "$_GSL_DIR/ghostty-log.py" follow "$CURRENT_GHOSTTY_LOG" $$ ${COLUMNS:-120} \
            >/dev/null 2>>"$LOG_DIR/follower.err" &!
    else
        print -u2 -P '%F{yellow}[Warning] python3 not found: no clean file, raw log only.%f'
    fi
    exec script -q -F "$CURRENT_GHOSTTY_LOG"
fi

# --- Fix Backspace (^?) in script PTY ---
[[ -n "$UNDER_LOGGING" ]] && stty erase '^?'

# --- Prompt marker: lets the follower leave alt-screen mode after a TUI crash ---
# REVIEW(alt-recovery): emit OSC 133;A before every prompt so the follower can
# end a full-screen block even when the TUI never sent ?1049l.
# A full-screen program killed with SIGKILL never sends ?1049l, so the renderer
# would drop the rest of the session. precmd runs before every prompt, which is
# exactly the signal we need. OSC 133;A is the standard "prompt start" marker.
if [[ -n "$UNDER_LOGGING" ]]; then
    autoload -Uz add-zsh-hook
    _gsl_prompt_marker() { print -n $'\e]133;A\a' }
    add-zsh-hook precmd _gsl_prompt_marker
fi

# --- Feedback Loop Prevention ---
function _safe_log_check() {
    local cmd="$1" arg live="${CURRENT_GHOSTTY_LOG%.raw.log}.clean.txt"; shift
    for arg in "$@"; do
        # :A resolves relative paths and symlinks; the directory test catches `grep -r dir`
        if [[ "${arg:A}" == "${CURRENT_GHOSTTY_LOG:A}" || "${arg:A}" == "${live:A}" ||
              ( "$cmd" == grep && -d "$arg" && "${CURRENT_GHOSTTY_LOG:A}" == "${arg:A}"/* ) ]]; then
            print -u2 -P '%F{red}[Blocked] Refusing to read the active log in this session (feedback loop).%f'
            return 1
        fi
    done
    command "$cmd" "$@"
}

if [[ -n "$CURRENT_GHOSTTY_LOG" ]]; then
    for _c in cat less more head tail grep bat vi vim nvim; do
        # Skip names the user aliased (e.g. cat='bat -P'): the alias target is guarded instead.
        (( $+aliases[$_c] )) || eval "function $_c() { _safe_log_check $_c \"\$@\"; }"
    done
    unset _c
fi

# --- Pick a recent log and page its clean copy ---
function ghostlog() { python3 "$_GSL_DIR/ghostty-log.py" ghostlog; }
