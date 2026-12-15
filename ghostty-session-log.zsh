# Ghostty session logging (see README.md). Source from ~/.zshrc. Requires: Ghostty.
#
# Two jobs only:
#   1. record the raw terminal stream (all control sequences) to a per-session file
#   2. keep this session from reading its own logs (raw and rendered), enforced by sandbox-exec
# Rendering the raw log to text is done by the ghostty-log.py daemon (launchd agent, see install.sh),
# which only reads it.

# --- Record the raw log inside a sandbox that cannot read this session's logs ---
if [[ -z "$UNDER_LOGGING" && $- == *i* && "$TERM_PROGRAM" == ghostty ]]; then
    # The log folder chosen by install.sh --log-dir, saved next to this file; read at every session start.
    LOG_DIR="$HOME/ghostty-logs"
    _gsl_conf=${${(%):-%x}:A:h}/log-dir
    [[ -s "$_gsl_conf" ]] && LOG_DIR=$(<"$_gsl_conf")

    # Fail closed: recording without the sandbox would let the session read (and replay) its own log.
    CURRENT_GHOSTTY_LOG=
    if (( $+commands[sandbox-exec] )) && mkdir -p "$LOG_DIR" 2>/dev/null; then
        # `: >` truncates, so never reuse an existing name.
        while :; do
            CURRENT_GHOSTTY_LOG="$LOG_DIR/ghostty_$(date +%Y%m%d_%H%M%S)_$$.raw.log"
            [[ -e "$CURRENT_GHOSTTY_LOG" ]] || break
            sleep 1
        done
    fi
    # Check the file can be created: if script cannot open it, it exits and the window closes.
    if [[ -n "$CURRENT_GHOSTTY_LOG" ]] && : > "$CURRENT_GHOSTTY_LOG" 2>/dev/null; then
        export UNDER_LOGGING=1
        # Width for the renderer, kept as an attribute of the raw log (no extra file; it stays with the log).
        (( ${COLUMNS:-0} > 0 )) && zmodload zsh/attr 2>/dev/null && zsetattr "$CURRENT_GHOSTTY_LOG" com.ghostty-session-log.cols "$COLUMNS"

        # Seatbelt matches resolved paths (/tmp is /private/tmp); an unresolved path silently matches nothing.
        _gsl_raw=${CURRENT_GHOSTTY_LOG:A}
        _gsl_txt=${_gsl_raw%.raw.log}.txt
        exec sandbox-exec \
            -D gsl_raw="$_gsl_raw" -D gsl_txt="$_gsl_txt" \
            -p '(version 1)(allow default)(deny file-read-data (literal (param "gsl_raw")) (literal (param "gsl_txt")))' \
            script -q -F "$CURRENT_GHOSTTY_LOG"
    fi

    print -u2 "ghostty-session-log: recording disabled (no sandbox-exec, or cannot write to $LOG_DIR)."
fi

[[ -n "$UNDER_LOGGING" ]] && stty erase '^?'  # backspace inside script's PTY
