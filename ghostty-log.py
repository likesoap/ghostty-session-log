#!/usr/bin/env python3
"""Read-only renderer: turn raw `script` captures into plain text.

  ghostty-log.py follow RAW_LOG PID COLS   append text to RAW_LOG's sibling .txt until PID exits
  ghostty-log.py daemon [--once] [LOG_DIR] render every session in LOG_DIR with one process

The daemon treats each *.raw.log as a job: it replays the log from byte 0 into BASE.txt
and keeps following while the session's pid lives. A session is finished when its pid is gone
and BASE.txt is at least as new as the raw log (the daemon touches it on completion), so
sessions that start and end between two scans, and sessions that ended while the daemon was
down, are rendered the next time it looks. Width comes from BASE.cols (one number), else 200.

Only reads the raw log; never modifies it. Known limits:
  - full-screen programs (vim, less, top) become one marker line; see the raw log
  - the text is rendered at the session's startup width; lines the terminal auto-wrapped are written
    as one line (the editor wraps them), but breaks a program inserted itself stay
  - the line being edited is written only after it is finished (or after 0.5s idle)
"""

import os
import re
import signal
import subprocess
import sys
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "vendor"))
import pyte  # noqa: E402
from wcwidth import wcwidth  # noqa: E402

MARK = "[fullscreen program: not recorded here, see raw log]"
ALT_RE = re.compile(rb"\x1b\[\?(?:47|1047|1049)([hl])")
PARTIAL_RE = re.compile(rb"\x1b(?:\[(?:\?[0-9]{0,4})?)?$")  # escape cut off by a chunk boundary
HOLD_BACK = 3  # rows kept back while busy: zsh may redraw a wrapped command line upward


class Screen(pyte.Screen):
    """pyte screen that hands finished rows to `out` instead of keeping history.

    Rows the terminal auto-wrapped (text longer than the width, no newline sent) are remembered in
    `wrapped` and written as ONE line, so the text editor can wrap them to its own width. Stale marks
    only cost a hard line break, wrong marks would glue unrelated lines, so every operation that
    rewrites a row clears its mark.
    """

    def __init__(self, cols, rows, out):
        super().__init__(cols, rows)
        self.out = out
        self.done = 0  # rows [0, done) were already written
        self.started = False  # wait for the first non-empty row

    def reset(self):
        # keep the row watermark in sync with RIS resets.
        # pyte resets the screen on RIS (ESC c); save visible rows first, then
        # make our row watermark follow the cleared screen.
        if getattr(self, "out", None) is not None:
            self.flush(self.last_row() + 1, force=True)
        super().reset()
        self.done = 0
        self.started = False
        self.wrapped = set()  # rows whose text continues on the next row

    def set_margins(self, *args, private=False, **kwargs):
        # `CSI ? Pm r` (restore private modes) is dispatched here with private=True
        # and pyte's own set_margins rejects it; it has no effect on the text we keep.
        if not private:
            super().set_margins(*args, **kwargs)

    def draw(self, data):
        if self.cursor.x + 2 * len(data) < self.columns:  # cannot reach the right edge
            return super().draw(data)
        for ch in data:
            if self.cursor.x == self.columns and pyte.modes.DECAWM in self.mode:
                self.wrapped.add(self.cursor.y)  # this char starts the auto-wrapped continuation row
            super().draw(ch)

    def text(self, y, strip=True):
        row, chars, skip = self.buffer[y], [], False
        for x in range(self.columns):
            if skip:
                skip = False
                continue
            c = row[x].data
            skip = bool(c) and wcwidth(c[0]) == 2
            chars.append(c)
        text = "".join(chars)
        return text.rstrip() if strip else text

    def chain_end(self, y):
        while y in self.wrapped and y < self.lines - 1:
            y += 1
        return y

    def chain_text(self, y, e):  # rows y..e as one line; wrapped rows keep their trailing spaces
        return "".join(self.text(k, False) for k in range(y, e)) + self.text(e)

    def flush(self, upto, force=False):
        # A wrapped chain is written only once its last row is above `upto` (or when forced):
        # zsh may still be redrawing the rows near the cursor.
        # skip clear-screen blanks without advancing `done`.
        y = self.done
        while y < upto:
            e = self.chain_end(y)
            if e >= upto and not force:
                break
            text = self.chain_text(y, e)
            if not self.started and not text:
                # Skip the blank rows left by a full clear without advancing
                # `done`: the cursor may still move back up and write there.
                y = e + 1
                continue
            self.started = True
            self.out(text)
            y = e + 1
        if self.started:
            self.done = max(self.done, y)

    def last_row(self):
        return max((y for y in range(self.lines) if self.text(y)), default=-1)

    def index(self):
        # respect `started` while scrolling a cleared screen.
        top, bottom = self.margins or pyte.screens.Margins(0, self.lines - 1)
        scrolls = self.cursor.y == bottom
        if scrolls and top == 0:  # top row is about to scroll away
            if self.done == 0:
                e = self.chain_end(0)
                if e >= bottom:  # one logical line fills the whole screen: give up joining
                    e = 0
                text = self.chain_text(0, e)
                if self.started or text:
                    self.started = True
                    self.out(text)
                    self.done = e  # rows 1..e were part of that line and move up with the scroll
            else:
                self.done -= 1
        super().index()
        if scrolls:
            self.wrapped = {y - 1 if top < y <= bottom else y for y in self.wrapped if y != top}

    def reverse_index(self):
        top, bottom = self.margins or pyte.screens.Margins(0, self.lines - 1)
        scrolls = self.cursor.y == top
        super().reverse_index()
        if scrolls:
            self.wrapped = {y + 1 if top <= y < bottom else y for y in self.wrapped if y != bottom}

    def _unwrap(self, first, last):
        self.wrapped -= set(range(first, last + 1))

    def erase_in_line(self, how=0, private=False):
        self._unwrap(self.cursor.y, self.cursor.y)
        super().erase_in_line(how, private)

    def insert_characters(self, count=None):
        self._unwrap(self.cursor.y, self.cursor.y)
        super().insert_characters(count)

    def delete_characters(self, count=None):
        self._unwrap(self.cursor.y, self.cursor.y)
        super().delete_characters(count)

    def erase_characters(self, count=None):
        self._unwrap(self.cursor.y, self.cursor.y)
        super().erase_characters(count)

    def insert_lines(self, count=None):
        self._unwrap(self.cursor.y, self.lines)  # rows below move; drop their marks
        super().insert_lines(count)

    def delete_lines(self, count=None):
        self._unwrap(self.cursor.y, self.lines)
        super().delete_lines(count)

    def erase_in_display(self, how=0, *args, **kwargs):
        # reset the row watermark after a full-screen erase.
        if how in (2, 3):  # full-screen erase: save what is on screen first
            self.flush(self.last_row() + 1, force=True)
        super().erase_in_display(how, *args, **kwargs)
        if how == 0:
            self._unwrap(self.cursor.y, self.lines)
        elif how == 1:
            self._unwrap(0, self.cursor.y)
        else:
            self.wrapped = set()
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

    def feed_safe(self, data):
        # An unknown sequence must not kill the follower: note it in the text file and go on.
        try:
            self.feed(data)
        except Exception as e:
            # pyte's parser is a generator that is dead after an exception, so start a fresh one.
            self.stream = pyte.ByteStream(self.screen)
            self.carry = b""
            self.write("[renderer error: %s: %s]" % (type(e).__name__, e))

    def _chunk(self, data):
        if not data:
            return
        if self.alt:
            return
        self.stream.feed(data)

    def tick(self, idle):
        y = self.screen.cursor.y
        self.screen.flush(y if idle else y - HOLD_BACK)

    def close(self):
        if self.carry:
            self.stream.feed(self.carry)
        self.screen.flush(self.screen.last_row() + 1, force=True)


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
    out = open(re.sub(r"\.raw\.log$", "", path) + ".txt", "a", encoding="utf-8")

    def write(line):
        out.write(line + "\n")
        out.flush()  # tail -f sees it immediately

    r = Renderer(cols, write)
    with open(path, "rb") as f:
        last = time.monotonic()
        while True:
            data = f.read(65536)
            if data:
                r.feed_safe(data)
                r.tick(False)
                last = time.monotonic()
                continue
            if not alive(pid):
                r.feed_safe(f.read())
                break
            if time.monotonic() - last > 0.5:
                r.tick(True)
            time.sleep(0.1)
    r.close()
    out.close()


POLL = 0.1          # seconds to sleep when no session had new data
SCAN = 0.5          # seconds between directory scans
CHUNK = 65536       # bytes read per session per turn, so one busy session cannot starve the rest
IDLE_DONE = 600     # pid alive but log silent this long: check that the pid is still `script` (pid reuse)
DEFAULT_COLS = 200  # used when BASE.cols is missing
NAME_RE = re.compile(r"^ghostty_\d{8}_\d{6}_(\d+)(?:_[0-9a-f]{8})?\.raw\.log$")


def base_of(path):
    return re.sub(r"\.raw\.log$", "", path)


def pid_of(path):
    m = NAME_RE.match(os.path.basename(path))
    return int(m.group(1)) if m else 0


def read_cols(path):
    try:
        with open(base_of(path) + ".cols") as f:
            return min(max(int(f.read().strip()), 20), 1000)
    except (OSError, ValueError):
        return DEFAULT_COLS


def is_script(pid):
    out = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True).stdout
    return os.path.basename(out.strip()) == "script"


def complete(path):
    """Session is over and its text was fully rendered (see module docstring)."""
    pid = pid_of(path)
    if pid and alive(pid):
        return False
    try:
        return os.stat(base_of(path) + ".txt").st_mtime >= os.stat(path).st_mtime
    except OSError:
        return False


class Session:
    """One raw log rendered into BASE.txt. Always starts at byte 0, so a restart just redoes it."""

    def __init__(self, path):
        self.pid, self.txt = pid_of(path), base_of(path) + ".txt"
        self.f = open(path, "rb")
        self.out = open(self.txt, "w", encoding="utf-8")
        self.r = Renderer(read_cols(path), lambda line: self.out.write(line + "\n"))
        self.last, self.recheck, self.is_script = time.monotonic(), 0.0, True

    def running(self, now):
        if not (self.pid and alive(self.pid)):
            return False
        if now - self.last < IDLE_DONE:  # also covers the moment before the shell exec()s script
            return True
        if now >= self.recheck:  # ps is slow: ask at most once a minute
            self.is_script, self.recheck = is_script(self.pid), now + 60
        return self.is_script

    def step(self):
        """Render one chunk. Returns (finished, got_data)."""
        data, now = self.f.read(CHUNK), time.monotonic()
        if data:
            self.r.feed_safe(data)
            self.r.tick(False)
            self.out.flush()  # tail -f / editors see it per chunk
            self.last = now
            return False, True
        if self.running(now):
            if now - self.last > 0.5:
                self.r.tick(True)
                self.out.flush()
            return False, False
        self.r.feed_safe(self.f.read())  # the pid is gone: take what was written since the last read
        self.r.close()
        self.close()
        os.utime(self.txt)  # mark complete: text is now newer than the raw log
        return True, False

    def close(self):
        self.f.close()
        self.out.close()


def daemon(log_dir, once=False):
    sessions, skip, next_scan = {}, set(), 0.0
    while True:
        now = time.monotonic()
        if now >= next_scan:
            next_scan = now + SCAN
            for name in os.listdir(log_dir):
                if not name.endswith(".raw.log") or name in sessions or name in skip:
                    continue
                path = os.path.join(log_dir, name)
                try:
                    if complete(path):
                        skip.add(name)
                    else:
                        sessions[name] = Session(path)
                except OSError:
                    traceback.print_exc()
                    skip.add(name)
        busy = False
        for name, s in list(sessions.items()):
            try:
                finished, got = s.step()
            except Exception:  # one bad session must not stop the others; it is retried on restart
                traceback.print_exc()
                s.close()
                finished, got = True, False
            busy = busy or got
            if finished:
                del sessions[name]
                skip.add(name)
        if once and not sessions:
            return
        if not busy:
            time.sleep(POLL)


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "follow" and len(args) == 3:
        follow(args[0], int(args[1]), int(args[2]))
    elif cmd == "daemon" and len(args) <= 2 and all(a == "--once" or not a.startswith("-") for a in args):
        daemon(os.path.expanduser(next((a for a in args if a != "--once"), "~/ghostty-logs")), "--once" in args)
    else:
        sys.exit(__doc__)
