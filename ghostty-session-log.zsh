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
    # REVIEW(token-zle): a random token in the filename is a cheap fingerprint
    # for the ZLE guard below; it is not a secret and not a permission control.
    CURRENT_GHOSTTY_TOKEN=$(uuidgen 2>/dev/null | tr -d '-')
    [[ -n "$CURRENT_GHOSTTY_TOKEN" ]] || CURRENT_GHOSTTY_TOKEN="$(date +%s)${RANDOM}${RANDOM}"
    export CURRENT_GHOSTTY_TOKEN
    export CURRENT_GHOSTTY_LOG="$LOG_DIR/ghostty_$(date +%Y%m%d_%H%M%S)_$$_${CURRENT_GHOSTTY_TOKEN}.raw.log"
    # REVIEW(retention): no automatic age-based deletion. Logs are kept until
    # the user removes them; watch ~/ghostty-logs for disk growth.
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

# --- ZLE guard: inspect the whole typed line before it is executed ---
# REVIEW(token-zle): `accept-line` sees the raw input line, including pipes and
# redirections, so it catches `sed`, `rg`, `python -c`, `cat < file`, `command`,
# absolute paths, etc. — far more than the command-name wrappers below. It only
# covers interactive ZLE input; scripts and subprocesses still bypass it.
if [[ -n "$UNDER_LOGGING" && -o interactive ]]; then
    _gsl_accept_line() {
        local buf=${(L)BUFFER}  # macOS filesystems are often case-insensitive
        local token=${(L)CURRENT_GHOSTTY_TOKEN}
        local log_dir=${CURRENT_GHOSTTY_LOG:A:h}
        log_dir=${(L)log_dir}

        # `open -t` is the recommended external viewer; it does not print the
        # file into this PTY, so allow it. `ghostlog` is the built-in menu.
        if [[ $buf == open || $buf == open[[:space:]]* ||
              $buf == ghostlog || $buf == ghostlog[[:space:]]* ]]; then
            _gsl_accept_line_finish
            return
        fi

        if [[ ( -n "$token" && $buf == *"$token"* ) ||
              $buf == *"current_ghostty_token"* ||
              $buf == *"current_ghostty_log"* ||
              ( -n "$log_dir" && $buf == *"$log_dir"* ) ||
              $buf == *'ghostty-logs'* ]]; then
            zle -M "Blocked: references the active session log (feedback loop)"
            return
        fi
        _gsl_accept_line_finish
    }
    _gsl_accept_line_finish() {
        if [[ -n "$_GSL_ACCEPT_LINE_SAVED" ]]; then
            zle _gsl_prev_accept_line
        else
            zle .accept-line
        fi
    }
    # Defer binding to the first precmd: OMZ/autosuggestions and other plugins
    # load after this file and may replace accept-line. By the time precmd runs,
    # all of .zshrc has been sourced; we copy whatever accept-line is current
    # and chain to it from the guard.
    _gsl_bind_accept_line() {
        [[ -n "$_GSL_ACCEPT_BOUND" ]] && return
        if zle -A accept-line _gsl_prev_accept_line 2>/dev/null; then
            _GSL_ACCEPT_LINE_SAVED=1
        fi
        if zle -N accept-line _gsl_accept_line 2>/dev/null; then
            _GSL_ACCEPT_BOUND=1
        fi
    }
    add-zsh-hook precmd _gsl_bind_accept_line
fi

# --- Feedback Loop Prevention (second layer; the ZLE guard above sees raw lines) ---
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
