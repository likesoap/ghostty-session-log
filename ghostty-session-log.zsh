# Ghostty session logging (see README.md). Source from ~/.zshrc. Requires: Ghostty.
#
# Two jobs only:
#   1. record the raw terminal stream (all control sequences) to a tokenized file
#   2. stop this session from reading its own logs (raw and rendered)
# Rendering the raw log to text is done by the ghostty-log.py daemon (launchd agent, see install.sh),
# which only reads it.

# --- 1. Record: raw log + session token ---
if [[ -z "$UNDER_LOGGING" && $- == *i* && "$TERM_PROGRAM" == ghostty ]]; then
    LOG_DIR="$HOME/ghostty-logs"
    mkdir -p "$LOG_DIR"
    export UNDER_LOGGING=1
    # The token is in every file name of this session; the guard below matches on it.
    CURRENT_GHOSTTY_TOKEN=$(uuidgen 2>/dev/null | tr -d '-' | cut -c1-8 | tr 'A-F' 'a-f')
    [[ -n "$CURRENT_GHOSTTY_TOKEN" ]] || CURRENT_GHOSTTY_TOKEN="$(printf '%08x' "$RANDOM")"
    export CURRENT_GHOSTTY_TOKEN
    export CURRENT_GHOSTTY_LOG="$LOG_DIR/ghostty_$(date +%Y%m%d_%H%M%S)_$$_${CURRENT_GHOSTTY_TOKEN}.raw.log"
    : > "$CURRENT_GHOSTTY_LOG"
    # Width for the renderer, kept as an attribute of the raw log (no extra file; it stays with the log).
    (( ${COLUMNS:-0} > 0 )) && zmodload zsh/attr 2>/dev/null && zsetattr "$CURRENT_GHOSTTY_LOG" com.ghostty-session-log.cols "$COLUMNS"
    exec script -q -F "$CURRENT_GHOSTTY_LOG"
fi

[[ -n "$UNDER_LOGGING" ]] && stty erase '^?'  # backspace inside script's PTY

# --- 2. Guard: this session must not read its own logs ---
if [[ -n "$UNDER_LOGGING" && -o interactive ]]; then
    autoload -Uz add-zsh-hook

    # Layer 1 (typed line): block any line that mentions the token or the log variables.
    _gsl_accept_line() {
        local buf=${(L)BUFFER} token=${(L)CURRENT_GHOSTTY_TOKEN}
        # `open` does not print the file into this PTY, so it is allowed.
        if [[ $buf != open && $buf != open[[:space:]]* &&
              ( $buf == *"$token"* || $buf == *current_ghostty_token* || $buf == *current_ghostty_log* ) ]]; then
            zle -M "Blocked: references the active session log (feedback loop)"
            return
        fi
        if [[ -n "$_GSL_ACCEPT_LINE_SAVED" ]]; then zle _gsl_prev_accept_line; else zle .accept-line; fi
    }
    # Bind on the first precmd: plugins loaded later may replace accept-line; chain to theirs.
    _gsl_bind_accept_line() {
        [[ -n "$_GSL_ACCEPT_BOUND" ]] && return
        zle -A accept-line _gsl_prev_accept_line 2>/dev/null && _GSL_ACCEPT_LINE_SAVED=1
        zle -N accept-line _gsl_accept_line 2>/dev/null && _GSL_ACCEPT_BOUND=1
    }
    add-zsh-hook precmd _gsl_bind_accept_line

    # Layer 2 (expanded args): block readers whose argument resolves to a path with the token.
    _gsl_guard() {
        local cmd="$1" arg; shift
        for arg in "$@"; do
            if [[ ${(L)arg:A} == *${(L)CURRENT_GHOSTTY_TOKEN}* ]]; then
                print -u2 -P '%F{red}[Blocked] Refusing to read the active log in this session (feedback loop).%f'
                return 1
            fi
        done
        command "$cmd" "$@"
    }
    for _c in cat less more head tail grep rg sed awk bat vi vim nvim; do
        # Skip names the user aliased or already defined: their target is not guarded.
        (( $+aliases[$_c] || $+functions[$_c] )) || eval "function $_c() { _gsl_guard $_c \"\$@\"; }"
    done
    unset _c
fi
