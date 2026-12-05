#!/usr/bin/env python3
"""Turn a raw `script` terminal capture into clean text, live or in batch.

  ghostty-log.py follow LOG PID COLS   append clean lines to BASE.clean.txt until PID exits
  ghostty-log.py render LOG [COLS]     print clean text of a finished log to stdout
  ghostty-log.py ghostlog              pick a recent log from a numbered menu and page it

Known limits (the .raw.log always keeps everything):
  - full-screen programs (vim, less, top) are replaced by one marker line
  - window resizes during a session can misplace wrapped lines
  - the line being edited is written only after it is finished (or after 0.5s idle)
"""
import glob
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "vendor"))
import pyte  # noqa: E402
from wcwidth import wcwidth  # noqa: E402

LOG_DIR = os.path.expanduser("~/ghostty-logs")
MARK = "[fullscreen program: not recorded here, see raw log]"
MARK_END = "[fullscreen ended]"
ALT_RE = re.compile(rb"\x1b\[\?(?:47|1047|1049)([hl])")
PROMPT_RE = re.compile(rb"\x1b\]133;A(?:\x07|\x1b\\)")  # OSC 133;A from the zsh precmd hook
PARTIAL_RE = re.compile(rb"\x1b(?:\[(?:\?[0-9]{0,4})?)?$")  # escape cut off by a chunk boundary
HOLD_BACK = 3  # rows kept back while busy: zsh may redraw a wrapped command line upward


class Screen(pyte.Screen):
    """pyte screen that hands finished rows to `out` instead of keeping history."""

    def __init__(self, cols, rows, out):
        super().__init__(cols, rows)
        self.out = out
        self.done = 0  # rows [0, done) were already written
        self.started = False  # after a full clear, wait for the first non-empty row

    def reset(self):
        # pyte resets the screen on RIS (ESC c); save visible rows first, then
        # make our row watermark follow the cleared screen.
        if getattr(self, "out", None) is not None:
            self.flush(self.last_row() + 1)
        super().reset()
        self.done = 0
        self.started = False

    def text(self, y):
        row, chars, skip = self.buffer[y], [], False
        for x in range(self.columns):
            if skip:
                skip = False
                continue
            c = row[x].data
            skip = bool(c) and wcwidth(c[0]) == 2
            chars.append(c)
        return "".join(chars).rstrip()

    def flush(self, upto):
        y = self.done
        while y < upto:
            text = self.text(y)
            if not self.started and not text:
                # Skip the blank rows left by a full clear without advancing
                # `done`: the cursor may still move back up and write there.
                y += 1
                continue
            self.started = True
            self.out(text)
            y += 1
        if self.started:
            self.done = max(self.done, y)

    def last_row(self):
        return max((y for y in range(self.lines) if self.text(y)), default=-1)

    def index(self):
        top, bottom = self.margins or pyte.screens.Margins(0, self.lines - 1)
        if self.cursor.y == bottom and top == 0:  # top row is about to scroll away
            if self.done == 0:
                text = self.text(0)
                if self.started or text:
                    self.started = True
                    self.out(text)
            else:
                self.done -= 1
        super().index()

    def erase_in_display(self, how=0, *args, **kwargs):
        if how in (2, 3):  # full-screen erase: save what is on screen first
            self.flush(self.last_row() + 1)
        super().erase_in_display(how, *args, **kwargs)
        if how in (2, 3):
            self.done = 0
            self.started = False


class Renderer:
    def __init__(self, cols, write):
        self.screen = Screen(cols, 100, write)
        self.stream = pyte.ByteStream(self.screen)
        self.write, self.alt, self.carry = write, False, b""

    def feed(self, data):
        data = self.carry + data
        m = PARTIAL_RE.search(data)
        self.carry = b""
        if m:
            self.carry, data = data[m.start():], data[:m.start()]
        pos = 0
        for m in ALT_RE.finditer(data):
            self._chunk(data[pos:m.start()])
            enter = m.group(1) == b"h"
            if enter and not self.alt:
                self.screen.flush(self.screen.cursor.y)
                self.write(MARK)
            self.alt = enter
            pos = m.end()
        self._chunk(data[pos:])

    def _chunk(self, data):
        if not data:
            return
        if self.alt:
            m = PROMPT_RE.search(data)
            if not m:
                return  # still inside the full-screen program
            # A shell prompt means the program is gone even if it never sent
            # ?1049l (SIGKILL, crash, reset). Drop its tail and resume.
            self.alt = False
            self.write(MARK_END)
            data = data[m.end():]
            if not data:
                return
        self.stream.feed(data)

    def tick(self, idle):
        y = self.screen.cursor.y
        self.screen.flush(y if idle else y - HOLD_BACK)

    def close(self):
        if self.carry:
            self.stream.feed(self.carry)
        self.screen.flush(self.screen.last_row() + 1)


def base_of(path):  # also accepts old-style names without ".raw"
    return re.sub(r"(\.raw)?\.log$", "", path)


def active_paths():
    """Absolute paths of this session's raw and clean logs, if any."""
    cur = os.environ.get("CURRENT_GHOSTTY_LOG")
    if not cur:
        return set()
    cur = os.path.realpath(os.path.expanduser(cur))
    return {cur, os.path.realpath(base_of(cur) + ".clean.txt")}


def is_active(path):
    """True if `path` is the active session's raw or clean log."""
    if not path:
        return False
    return os.path.realpath(os.path.expanduser(path)) in active_paths()


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def follow(path, pid, cols):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)  # survive the terminal closing
    base = base_of(path)
    out = open(base + ".clean.txt", "a", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600))

    def write(line):
        out.write(line + "\n")
        out.flush()  # editors and tail -f see it immediately

    r = Renderer(cols, write)
    with open(path, "rb") as f:
        last = time.monotonic()
        while True:
            data = f.read(65536)
            if data:
                r.feed(data)
                r.tick(False)
                last = time.monotonic()
                continue
            if not alive(pid):
                r.feed(f.read())
                break
            if time.monotonic() - last > 0.5:
                r.tick(True)
            time.sleep(0.1)
    r.close()
    out.close()
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    with open(base + ".sha256", "w") as f:
        f.write("%s  %s\n" % (h.hexdigest(), os.path.basename(path)))


def render(path, cols, write):
    r = Renderer(cols, write)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            r.feed(block)
    r.close()


def open_external(path):
    if subprocess.call(["open", "-t", path]) != 0:
        print("Open this file manually: " + path)


def snapshot_current(path):
    """Render the active raw log to a temp file, never to its live clean file."""
    with tempfile.NamedTemporaryFile(
        prefix="ghostty-log-", suffix=".txt", mode="w", encoding="utf-8", delete=False
    ) as out:
        render(path, 200, lambda line: out.write(line + "\n"))
        return out.name


def ghostlog():
    active = active_paths()
    logs = sorted(glob.glob(os.path.join(LOG_DIR, "ghostty_*.log")), key=os.path.getmtime, reverse=True)
    logs = [p for p in logs if os.path.realpath(p) not in active][:15]
    if not logs:
        sys.exit("No logs found in " + LOG_DIR + " (the current session is excluded)")
    for i, p in enumerate(logs, 1):
        st = os.stat(p)
        print("%2d) %s  %8d B  %s" % (i, time.strftime("%F %T", time.localtime(st.st_mtime)), st.st_size, os.path.basename(p)))
    try:
        p = logs[int(input("Open #: ")) - 1]
    except (ValueError, IndexError, EOFError):
        sys.exit("Cancelled.")

    if is_active(p):
        # The menu filters it out; keep a second check at the pager boundary.
        # Paging the active log would feed the pager output back into itself.
        print("The current session's log cannot be paged here (feedback loop).")
        live = base_of(p) + ".clean.txt"
        open_external(live if os.path.exists(live) else snapshot_current(p))
        return

    live = base_of(p) + ".clean.txt"
    if not os.path.exists(live):  # older logs from before clean files
        with open(live, "w", encoding="utf-8", opener=lambda q, f: os.open(q, f, 0o600)) as out:
            render(p, 200, lambda line: out.write(line + "\n"))
    subprocess.call([os.environ.get("PAGER", "less"), live])


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "follow" and len(args) == 3:
        follow(args[0], int(args[1]), int(args[2]))
    elif cmd == "render" and args:
        if is_active(args[0]):
            sys.exit("Refusing to render the active session log (feedback loop).")
        render(args[0], int(args[1]) if len(args) > 1 else 200, print)
    elif cmd == "ghostlog":
        ghostlog()
    else:
        sys.exit(__doc__)
