#!/usr/bin/env python3
# REVIEW(no-viewer): the ghostlog/render viewer was removed; this module now
# only maintains the live .clean.txt while a session is being recorded.
"""Turn a raw `script` terminal capture into clean text.

  ghostty-log.py follow LOG PID COLS   append clean lines to BASE.clean.txt until PID exits

Known limits (the .raw.log always keeps everything):
  - full-screen programs (vim, less, top) are replaced by one marker line
  - the live .clean.txt uses the session's startup width
  - the line being edited is written only after it is finished (or after 0.5s idle)
"""

# REVIEW: Changes made after the initial import are tagged `REVIEW(...)`.
# Grep for `REVIEW(` to find every touched block.
import hashlib
import os
import re
import signal
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "vendor"))
import pyte  # noqa: E402
from wcwidth import wcwidth  # noqa: E402

MARK = "[fullscreen program: not recorded here, see raw log]"
MARK_END = "[fullscreen ended]"  # REVIEW(alt-recovery)
ALT_RE = re.compile(rb"\x1b\[\?(?:47|1047|1049)([hl])")
# REVIEW(alt-recovery): OSC 133;A is emitted by the zsh precmd hook.
PROMPT_RE = re.compile(rb"\x1b\]133;A(?:\x07|\x1b\\)")
PARTIAL_RE = re.compile(rb"\x1b(?:\[(?:\?[0-9]{0,4})?)?$")  # escape cut off by a chunk boundary
HOLD_BACK = 3  # rows kept back while busy: zsh may redraw a wrapped command line upward


class Screen(pyte.Screen):
    """pyte screen that hands finished rows to `out` instead of keeping history."""

    def __init__(self, cols, rows, out):
        super().__init__(cols, rows)
        self.out = out
        self.done = 0  # rows [0, done) were already written
        self.started = False  # REVIEW(clear): wait for the first non-empty row

    def reset(self):
        # REVIEW(clear): keep the row watermark in sync with RIS resets.
        # pyte resets the screen on RIS (ESC c); save visible rows first, then
        # make our row watermark follow the cleared screen.
        if getattr(self, "out", None) is not None:
            self.flush(self.last_row() + 1)
        super().reset()
        self.done = 0
        self.started = False

    def set_margins(self, *args, private=False, **kwargs):
        # `CSI ? Pm r` (restore private modes) is dispatched here with private=True
        # and pyte's own set_margins rejects it; it has no effect on the text we keep.
        if not private:
            super().set_margins(*args, **kwargs)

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
        # REVIEW(clear): skip clear-screen blanks without advancing `done`.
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
        # REVIEW(clear): respect `started` while scrolling a cleared screen.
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
        # REVIEW(clear): reset the row watermark after a full-screen erase.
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

    def feed_safe(self, data):
        # An unknown sequence must not kill the follower: note it in the clean file and go on.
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
        # REVIEW(alt-recovery): leave alt-screen mode when a prompt marker arrives.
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
    # REVIEW(permissions): clean copy is world-readable (644) for sharing.
    out = open(base + ".clean.txt", "a", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o644))

    def write(line):
        out.write(line + "\n")
        out.flush()  # editors and tail -f see it immediately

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
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    # REVIEW(permissions): checksum is world-readable (644) for sharing.
    with open(base + ".sha256", "w", opener=lambda p, f: os.open(p, f, 0o644)) as f:
        f.write("%s  %s\n" % (h.hexdigest(), os.path.basename(path)))


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "follow" and len(args) == 3:
        follow(args[0], int(args[1]), int(args[2]))
    else:
        sys.exit(__doc__)
