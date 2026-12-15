# Ghostty session logging (see README.md). Source from ~/.zshrc. Requires: Ghostty.
#
# Two jobs only:
#   1. record the raw terminal stream (all control sequences) to a raw log
#   2. keep that raw log append-only while this session runs
# Rendering the raw log to text is done by the ghostty-log.py daemon (launchd agent, see
# install.sh), which only reads it.

# Remove uappnd left on raw logs by sessions that are no longer running. The lock is
# owned by each recording shell; the daemon does not touch it.
_gsl_unlock_dead_raw() {
    local f name rest pid comm
    for f in "$1"/*.raw.log(N); do
        name=${f:t}
        [[ $name == ghostty_*.raw.log ]] || continue
        rest=${name%.raw.log}
        rest=${rest#ghostty_}
        rest=${rest#????????_}       # YYYYMMDD_
        rest=${rest#??????_}         # HHMMSS_
        pid=${rest%%_*}
        [[ $pid == <1-> ]] || continue
        if kill -0 "$pid" 2>/dev/null; then
            comm=$(ps -p "$pid" -o comm= 2>/dev/null)
            [[ ${comm:t} == script ]] && continue
        fi
        chflags nouappnd "$f" 2>/dev/null
    done
}

# --- 1. Record: raw log ---
if [[ -z "$UNDER_LOGGING" && $- == *i* && "$TERM_PROGRAM" == ghostty ]]; then
    LOG_DIR="$HOME/ghostty-logs"
    mkdir -p "$LOG_DIR"
    export UNDER_LOGGING=1
    export CURRENT_GHOSTTY_LOG="$LOG_DIR/ghostty_$(date +%Y%m%d_%H%M%S)_$$.raw.log"
    export CURRENT_GHOSTTY_SCRIPT_PID=$$
    _gsl_unlock_dead_raw "$LOG_DIR"
    : > "$CURRENT_GHOSTTY_LOG"
    # Width for the renderer, kept as an attribute of the raw log (no extra file; it stays with the log).
    (( ${COLUMNS:-0} > 0 )) && zmodload zsh/attr 2>/dev/null && zsetattr "$CURRENT_GHOSTTY_LOG" com.ghostty-session-log.cols "$COLUMNS"
    exec script -q -F "$CURRENT_GHOSTTY_LOG"
fi

[[ -n "$UNDER_LOGGING" ]] && stty erase '^?'  # backspace inside script's PTY

# --- 2. Lock: this session's raw log is append-only while this shell runs ---
if [[ -n "$UNDER_LOGGING" && -o interactive && $ZSH_SUBSHELL == 0 &&
      -n "$CURRENT_GHOSTTY_SCRIPT_PID" && $PPID == $CURRENT_GHOSTTY_SCRIPT_PID ]]; then
    if chflags uappnd "$CURRENT_GHOSTTY_LOG" 2>/dev/null; then
        _gsl_unlock_own() { chflags nouappnd "$CURRENT_GHOSTTY_LOG" 2>/dev/null; }
        autoload -Uz add-zsh-hook
        add-zsh-hook zshexit _gsl_unlock_own
    else
        print -u2 -r -- "[gsl] could not lock raw log: $CURRENT_GHOSTTY_LOG"
    fi
fi
