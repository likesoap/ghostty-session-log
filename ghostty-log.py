#!/usr/bin/env python3
"""Read-only renderer: turn raw `script` captures into plain text.

  ghostty-log.py daemon [--once] [LOG_DIR]   render every session in LOG_DIR with one process

One process (a launchd agent, see install.sh) serves all sessions and sleeps in kqueue between events. Each *.raw.log gets a
Session in that process (no job per file): it is
replayed from byte 0 into BASE.txt and followed while the session's pid lives. The xattr
com.ghostty-session-log.done on BASE.txt holds its state:
  - "rendering": being written, or the daemon died mid-render: rendered again from byte 0
  - "<raw size> <raw mtime_ns>" matching the raw log: done, never touched again (editing is safe)
  - no tag on a non-empty .txt: an editor replaced it (atomic saves drop xattrs): yours, left alone
Sessions that start and end between two scans, or while the daemon was down, are rendered the
next time it looks. The width is the xattr com.ghostty-session-log.cols on the raw log (set by the shell), else 200.

While the terminal app (Ghostty) runs, every raw log is append-only (chflags uappnd): the recording can
grow but rm, mv and truncating are refused. When the app exits the daemon unlocks them all again, and a
daemon that starts without the app running clears stale locks. The daemon must be running for this.
Delete or move a session's .txt while it is rendering and the daemon continues into a fresh .txt with
only what comes after (if the daemon itself restarts it renders the whole session again).

Only reads the raw log; never modifies it. Known limits:
  - full-screen programs (vim, less, top) become one marker line; see the raw log
  - the text is rendered at the session's startup width; lines the terminal auto-wrapped are written
    as one line (the editor wraps them), but breaks a program inserted itself stay
  - the line being edited is written only after it is finished (or after 0.5s idle)
"""

import ctypes
import ctypes.util
import os
import re
import select
import signal
import stat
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
        if scrolls and top > 0:
            # scrolling region: row `top` scrolls away, so it must be written now; rows above stay.
            if self.done <= top:
                self.flush(top + 1, force=True)
            if self.done > top:
                self.done -= 1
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
        # An unknown sequence must not kill the daemon: note it in the text file and go on.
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
        self.feed_safe(b"")  # a trailing partial escape must not fail the session's last tag
        self.screen.flush(self.screen.last_row() + 1, force=True)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


RESCAN = 60         # safety directory rescan; new files normally arrive as a kqueue event
IDLE_FLUSH = 0.5    # silence after output before the line being edited is written too
CHUNK = 65536       # bytes read per session per turn, so one busy session cannot starve the rest
IDLE_DONE = 600     # pid alive but log silent this long: check that the pid is still `script` (pid reuse)
DEFAULT_COLS = 200  # used when the raw log has no width attribute
APP = os.environ.get("GSL_APP", "ghostty")  # name of the terminal app's process (tests use a stand-in)
# The optional _<8 hex> suffix is the session token of older versions; new names end at the pid.
NAME_RE = re.compile(r"^ghostty_\d{8}_\d{6}_(\d+)(?:_[0-9a-f]{8})?\.raw\.log$")


def base_of(path):
    return re.sub(r"\.raw\.log$", "", path)


def pid_of(path):
    m = NAME_RE.match(os.path.basename(path))
    return int(m.group(1)) if m else 0


def read_cols(path):
    try:
        return min(max(int(get_tag(path, COLS_ATTR)), 20), 1000)
    except (TypeError, ValueError):  # no attribute (None) or garbage
        return DEFAULT_COLS


def migrate_cols(log_dir):
    """Older versions kept the width in BASE.cols. Move it onto the raw log and drop orphans."""
    for name in os.listdir(log_dir):
        if not name.endswith(".cols"):
            continue
        cols, raw = os.path.join(log_dir, name), os.path.join(log_dir, name[:-5] + ".raw.log")
        try:
            if os.path.exists(raw) and get_tag(raw, COLS_ATTR) is None:
                with open(cols) as f:
                    set_tag(raw, str(int(f.read().strip())), COLS_ATTR)  # an append-only log still takes attributes
            os.remove(cols)
        except (OSError, ValueError):
            traceback.print_exc()  # keep the file: it is still the only copy of the width


def is_script(pid):
    out = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True).stdout
    return os.path.basename(out.strip()) == "script"


# macOS xattr calls (Python's os.*xattr functions are Linux-only).
DONE_ATTR = b"com.ghostty-session-log.done"  # on the .txt: rendering state
COLS_ATTR = b"com.ghostty-session-log.cols"  # on the raw log: terminal width at recording time
_libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
_libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
_libc.getxattr.restype = ctypes.c_ssize_t
_libc.setxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
_libc.setxattr.restype = ctypes.c_int
_libc.fsetxattr.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
_libc.fsetxattr.restype = ctypes.c_int
_libc.fremovexattr.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
_libc.fremovexattr.restype = ctypes.c_int
RENDERING = "rendering"


def get_tag(path, attr=DONE_ATTR):
    buf = ctypes.create_string_buffer(128)
    n = _libc.getxattr(os.fsencode(path), attr, buf, len(buf), 0, 0)
    return buf.raw[:n].decode() if n >= 0 else None  # None: no tag (ENOATTR) or no file


def set_tag(target, value, attr=DONE_ATTR):
    """Tag a path, or an open fd (the file we are writing, even if someone renamed it meanwhile)."""
    data = value.encode()
    if isinstance(target, int):
        rc = _libc.fsetxattr(target, attr, data, len(data), 0, 0)
    else:
        rc = _libc.setxattr(os.fsencode(target), attr, data, len(data), 0, 0)
    if rc != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), str(target))


def clear_tag(fd):
    _libc.fremovexattr(fd, DONE_ATTR, 0)


def stamp(path):
    st = os.stat(path)
    return "%d %d" % (st.st_size, st.st_mtime_ns)


def complete(path):
    """True when the session needs no rendering (see module docstring)."""
    txt = base_of(path) + ".txt"
    if os.path.exists(base_of(path) + ".live.txt"):
        return False  # left by the previous version while it rendered: ours, redo
    if not os.path.exists(txt):
        return False
    tag = get_tag(txt)
    if tag is not None:
        return tag == stamp(path)  # "rendering", or the raw log grew after it was done: render again
    st = os.stat(txt)
    if st.st_size == 0:
        return False  # created but not tagged yet when the daemon stopped
    pid = pid_of(path)
    if st.st_mtime_ns == os.stat(path).st_mtime_ns and not (pid and alive(pid)):
        set_tag(txt, stamp(path))  # marked complete by an older version (mtime copy): adopt it
    return True  # untagged .txt was edited by the user: keep it


def prune_skip(skip, names, log_dir):
    """Keep a finished session skipped only while its .txt exists: deleting it renders the raw log again."""
    return {n for n in skip if n in names
            and os.path.exists(base_of(os.path.join(log_dir, n)) + ".txt")}


def set_lock(path, on):
    """Append-only flag: the recording can still grow, but rm, mv and truncating are refused."""
    try:
        flags = os.stat(path).st_flags
        want = flags | stat.UF_APPEND if on else flags & ~stat.UF_APPEND
        if want != flags:
            os.chflags(path, want)
    except FileNotFoundError:  # the file vanished
        pass
    except OSError:  # a failed lock is a privacy regression, not something to hide
        traceback.print_exc()


def lockable(path):
    """A live session's log is locked only after `script` wrote to it: its open() truncates, which the flag refuses."""
    pid = pid_of(path)
    try:
        return os.path.getsize(path) > 0 or not (pid and alive(pid))
    except OSError:
        return False


class App:
    """The terminal app. While it runs the raw logs are locked; when it exits they are all unlocked."""

    def __init__(self, kq, log_dir):
        self.kq, self.dir, self.pids = kq, log_dir, set()

    def look(self):
        """Find running app processes (one ps call) and watch them. True if the app was not known to run before."""
        was_up = bool(self.pids)
        out = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True).stdout
        for line in out.splitlines():
            pid, _, comm = line.strip().partition(" ")
            if pid.isdigit() and os.path.basename(comm.strip()) == APP and int(pid) not in self.pids:
                try:
                    self.kq.control([select.kevent(int(pid), select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                                   select.KQ_NOTE_EXIT)], 0)
                    self.pids.add(int(pid))
                except OSError:  # gone already
                    pass
        return bool(self.pids) and not was_up

    def lock_all(self, on):
        try:
            names = os.listdir(self.dir)
        except OSError:
            return
        for name in names:
            if name.endswith(".raw.log"):
                path = os.path.join(self.dir, name)
                set_lock(path, on and lockable(path))


class Session:
    """One raw log rendered into BASE.txt, tagged "rendering" until done. Always starts at byte 0."""

    def __init__(self, path, kq):
        self.path, self.pid, self.kq, self.locked = path, pid_of(path), kq, False
        self.txt = base_of(path) + ".txt"
        self.f = open(path, "rb")
        # Watch before the first read: a write that lands after our last read is still reported.
        kq.control([select.kevent(self.f.fileno(), select.KQ_FILTER_VNODE, select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                  select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND)], 0)
        self.exited = not self.pid
        if self.pid:
            try:
                kq.control([select.kevent(self.pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                          select.KQ_NOTE_EXIT)], 0)
            except OSError:  # ESRCH: the session already ended
                self.exited = True
        self._open_txt()
        try:
            os.remove(base_of(path) + ".live.txt")  # left by the previous version
        except FileNotFoundError:
            pass
        self._r = None  # built on first use: the shell sets the width attribute just after it creates the empty log
        self.last, self.pending = time.monotonic(), False
        self.recheck, self.trusted = 0.0, False

    @property
    def r(self):
        if self._r is None:
            self._r = Renderer(read_cols(self.path), lambda line: self.out.write(line + "\n"))
        return self._r

    def _open_txt(self, exclusive=False):
        # Tag before truncating, so a .txt that is ours is never untagged (untagged = the user's).
        fd = os.open(self.txt, os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else 0), 0o644)
        try:
            set_tag(fd, RENDERING)
            os.ftruncate(fd, 0)
            # DELETE/RENAME tell us when the user removes or archives the .txt (see text_gone)
            self.kq.control([select.kevent(fd, select.KQ_FILTER_VNODE, select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                           select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME)], 0)
        except OSError:
            os.close(fd)
            raise
        self.out = os.fdopen(fd, "w", encoding="utf-8")

    def text_gone(self):
        """The .txt was deleted or moved away: carry on in a fresh file holding only what comes next.
        If the path exists again an editor replaced it: that is the user's file, and ours is left as an orphan."""
        if os.path.exists(self.txt):
            return
        old = self.out
        try:
            self._open_txt(exclusive=True)
        except OSError:
            return
        old.flush()
        clear_tag(old.fileno())  # a moved-away copy is no longer ours: untagged = hands off
        old.close()

    def running(self, now):
        if self.exited or not alive(self.pid):
            return False
        if self.trusted or now - self.last < IDLE_DONE:  # also covers the moment before the shell exec()s script
            return True
        # Silent this long: the pid may belong to another process now (the session ended while we were down).
        # Once it is seen as `script`, the NOTE_EXIT watch is on the right process and reports its end.
        if now >= self.recheck:
            self.trusted, self.recheck = is_script(self.pid), now + 60
        return self.trusted

    def deadline(self):
        """When this session needs a step even if no event arrives."""
        if self.pending:
            return self.last + IDLE_FLUSH
        if self.trusted:
            return float("inf")
        return max(self.last + IDLE_DONE, self.recheck)

    def step(self):
        """Render one chunk. Returns (finished, got_data)."""
        data, now = self.f.read(CHUNK), time.monotonic()
        if data:
            self.r.feed_safe(data)
            self.r.tick(False)
            self.out.flush()  # tail -f / editors see it per chunk
            self.last, self.pending = now, True
            return False, True
        if self.running(now):
            if self.pending and now - self.last >= IDLE_FLUSH:
                self.r.tick(True)
                self.out.flush()
                self.pending = False
            return False, False
        self.r.feed_safe(self.f.read())  # the pid is gone: take what was written since the last read
        self.r.close()
        self.out.flush()
        # Both via fds: an editor that replaced the .txt stays untagged; a deleted raw log still has a stamp.
        set_tag(self.out.fileno(), stamp(self.f.fileno()))
        self.close()
        return True, False

    def close(self):
        self.f.close()  # closing the fd also removes its kqueue watch
        self.out.close()


class DirWatch:
    """kqueue watch on the log directory: files created, removed or renamed in it."""

    def __init__(self, kq, path):
        self.kq, self.path, self.fd = kq, path, None

    def open(self):
        self.close()
        try:
            os.makedirs(self.path, exist_ok=True)
            self.fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_EVTONLY", 0x8000))
            self.kq.control([select.kevent(self.fd, select.KQ_FILTER_VNODE, select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                           select.KQ_NOTE_WRITE | select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME)], 0)
        except OSError:  # retried on the next rescan
            traceback.print_exc()
            self.close()

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def daemon(log_dir, once=False):
    """Sleep in kqueue until a session writes, a session's process exits or a file appears in log_dir."""
    kq = select.kqueue()
    watch = DirWatch(kq, log_dir)
    app = App(kq, log_dir)
    os.makedirs(log_dir, exist_ok=True)
    migrate_cols(log_dir)
    app.look()
    app.lock_all(bool(app.pids))  # also clears locks left by a daemon that died while the app was gone
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    sessions, skip, rescan_at = {}, set(), 0.0
    try:
        daemon_loop(kq, watch, app, log_dir, sessions, skip, rescan_at, once)
    finally:
        app.lock_all(False)  # a daemon that stops properly leaves nothing locked


def daemon_loop(kq, watch, app, log_dir, sessions, skip, rescan_at, once):
    while True:
        now = time.monotonic()
        if now >= rescan_at:
            rescan_at = now + RESCAN
            if watch.fd is None:
                watch.open()
            try:
                names = set(os.listdir(log_dir))
            except OSError:  # directory removed under us: retry on the next scan
                names = set()
            # Deleting a finished session's .txt must render it again, so drop skip entries whose .txt is gone.
            skip = prune_skip(skip, names, log_dir)
            fresh = [n for n in names if n.endswith(".raw.log") and n not in sessions and n not in skip]
            if not app.pids and app.look():
                app.lock_all(True)  # the app is running again (also after a restart without a new session)
            for name in fresh:
                path = os.path.join(log_dir, name)
                if app.pids and lockable(path):
                    set_lock(path, True)
                try:
                    if complete(path):
                        skip.add(name)
                    else:
                        sessions[name] = Session(path, kq)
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
            if got and app.pids and not s.locked:
                s.locked = True
                set_lock(s.path, True)  # `script` has written, so it holds the file open now
            if finished:
                del sessions[name]
                skip.add(name)
        if once and not sessions:
            return
        # Data was read: loop again at once, a chunk may have been left. Otherwise block until the next event.
        wake = min([rescan_at] + [s.deadline() for s in sessions.values()])
        timeout = 0 if busy else max(0.0, wake - time.monotonic())
        for ev in kq.control(None, 64, timeout):
            if ev.filter == select.KQ_FILTER_VNODE and ev.ident == watch.fd:
                rescan_at = 0.0
                if ev.fflags & (select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME):
                    watch.close()  # reopened (and recreated) by the rescan
            elif ev.filter == select.KQ_FILTER_PROC and ev.ident in app.pids:
                app.pids.discard(ev.ident)
                if not app.pids and not app.look():  # the app is gone (look() finds a second instance, if any)
                    app.lock_all(False)
                    for s in sessions.values():
                        s.locked = False
            elif ev.filter == select.KQ_FILTER_PROC:
                for s in sessions.values():
                    if s.pid == ev.ident:
                        s.exited = True
            elif ev.filter == select.KQ_FILTER_VNODE and ev.fflags & (select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME):
                for s in sessions.values():
                    if s.out.fileno() == ev.ident:
                        try:
                            s.text_gone()
                        except Exception:
                            traceback.print_exc()


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "daemon" and len(args) <= 2 and all(a == "--once" or not a.startswith("-") for a in args):
        daemon(os.path.expanduser(next((a for a in args if a != "--once"), "~/ghostty-logs")), "--once" in args)
    else:
        sys.exit(__doc__)
