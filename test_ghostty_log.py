#!/usr/bin/env python3
"""Self-checks for the renderer, the .txt state machine and the session sandbox (macOS):

    python3 test_ghostty_log.py
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
spec = importlib.util.spec_from_file_location("ghostty_log", os.path.join(HERE, "ghostty-log.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def test_name_without_token():
    assert g.pid_of("ghostty_20261215_120000_12345.raw.log") == 12345
    assert g.pid_of("ghostty_20261215_120000_12345_deadbeef.raw.log") == 12345, "old tokenized names"
    assert g.base_of("/d/ghostty_20261215_120000_12345.raw.log") == "/d/ghostty_20261215_120000_12345"


def test_sandbox_blocks_own_logs():
    # Runs the profile from ghostty-session-log.zsh, so the test follows the hook.
    if not shutil.which("sandbox-exec"):
        print("skip test_sandbox_blocks_own_logs: no sandbox-exec")
        return
    with open(os.path.join(HERE, "ghostty-session-log.zsh")) as f:
        profile = re.search(r"-p '([^']*)'", f.read()).group(1)
    with tempfile.TemporaryDirectory() as d:  # under /var -> /private/var: checks the hook resolves paths
        raw = os.path.join(d, "ghostty_20261215_120000_1.raw.log")
        txt = os.path.join(d, "ghostty_20261215_120000_1.txt")
        old = os.path.join(d, "ghostty_20261215_110000_1_deadbeef.txt")
        for p in (raw, txt, old):
            with open(p, "w") as f:
                f.write("SECRET\n")
        # Same canonicalization as the hook (${path:A}).
        args = ["sandbox-exec", "-D", "gsl_raw=" + os.path.realpath(raw),
                "-D", "gsl_txt=" + os.path.realpath(txt), "-p", profile]

        def run(script):
            return subprocess.run(args + ["/bin/zsh", "-fc", script, "_", raw, txt, old, sys.executable],
                                  capture_output=True, text=True)

        if "sandbox_apply" in run("true").stderr:
            print("skip test_sandbox_blocks_own_logs: already in a sandbox (a recorded session)")
            return
        blocked = [
            'cat "$1"', 'VAR=$1; cat $VAR', 'VAR=$2; cat $VAR', 'cat < "$1"', '/bin/cat "$1"',
            'command cat "$1"', "sh -c 'cat \"$1\"' _ \"$1\"", 'dd if="$1" bs=1',
            '"$4" -c "import sys; print(open(sys.argv[1]).read())" "$1"', 'cat "$2"', 'cat "$1" | cat',
        ]
        for script in blocked:
            r = run(script)
            assert "SECRET" not in r.stdout, (script, r.stdout)
            assert "not permitted" in r.stderr, (script, r.stderr)
        for script in ('cat "$3"', 'printf x >> "$1"', '[[ -e "$1" ]] && stat -f %z "$1" >/dev/null'):
            r = run(script)
            assert r.returncode == 0, (script, r.stderr)
        assert "SECRET" in run('cat "$3"').stdout, "older sessions stay readable"
        with open(raw) as f:  # outside the sandbox (the daemon's view)
            assert f.read() == "SECRET\nx"


def render(chunks, cols=20, tick=False):
    out = []
    r = g.Renderer(cols, out.append)
    for chunk in chunks:
        r.feed(chunk)
        if tick:
            r.tick(False)  # the daemon holds back rows near the cursor
    r.close()
    return out


def test_scroll_region():
    # A scrolling region that does not start at the top row used to lose the rows that moved into it.
    for top, bottom in ((4, 8), (4, 6)):
        out = []
        r = g.Renderer(20, out.append)
        r.feed(("\x1b[%d;1H\x1b[%d;%dr\x1b[%d;1H" % (top, top, bottom, bottom)).encode())
        for ch in "ABCDEF":
            r.feed(ch.encode() + b"\r\n")
            r.tick(False)
        r.close()
        assert out == list("ABCDEF"), (top, bottom, out)


def test_wrapped_row_is_one_line():
    assert render([b"abcdefghijklm\r\nnext\r\n"], cols=10) == ["abcdefghijklm", "next"]


def test_clear_and_reset():
    assert render([b"one\r\n\x1b[2J\x1b[Htwo\r\n"]) == ["one", "two"]
    assert render([b"one\r\n\x1bc\x1b[Htwo\r\n"]) == ["one", "two"]


def test_alt_screen_marker():
    assert render([b"before\r\n\x1b[?1049hX\x1b[?1049lafter\r\n"]) == ["before", g.MARK, "after"]
    # the same sequence split between two reads
    assert render([b"\x1b[?10", b"49hdraw stuff", b"\x1b[?1049l", b"back"]) == [g.MARK, "back"]


def test_split_escape():
    assert render([b"abc\x1b[", b"0mdef\r\n"]) == ["abcdef"]


def test_complete_states():
    with tempfile.TemporaryDirectory() as d:
        raw = os.path.join(d, "ghostty_20260101_000000_999999_deadbeef.raw.log")
        txt = g.base_of(raw) + ".txt"
        with open(raw, "wb") as f:
            f.write(b"x")

        assert not g.complete(raw), "no .txt yet"
        open(txt, "w").close()
        assert not g.complete(raw), "empty .txt was not finished"
        g.set_tag(txt, g.RENDERING)
        assert not g.complete(raw), "mid-render"
        g.set_tag(txt, g.stamp(raw))
        assert g.complete(raw), "rendered and stamped"
        os.remove(txt)
        assert not g.complete(raw), "a deleted .txt is rendered again"

        with open(txt, "w") as f:
            f.write("mine")
        os.utime(txt, ns=(1, 1))
        assert g.complete(raw), "untagged .txt is the user's"


def test_prune_skip():
    with tempfile.TemporaryDirectory() as d:
        kept = "ghostty_20260101_000000_999999_deadbeef.raw.log"
        gone = "ghostty_20260101_000001_999999_deadbeef.raw.log"
        open(os.path.join(d, kept), "w").close()
        open(os.path.join(d, gone), "w").close()
        open(g.base_of(os.path.join(d, kept)) + ".txt", "w").close()
        skip = {kept, gone, "vanished.raw.log"}
        assert g.prune_skip(skip, set(os.listdir(d)), d) == {kept}


def test_read_cols():
    with tempfile.TemporaryDirectory() as d:
        raw = os.path.join(d, "ghostty_20260101_000000_999999_deadbeef.raw.log")
        open(raw, "w").close()
        assert g.read_cols(raw) == g.DEFAULT_COLS
        g.set_tag(raw, "237", g.COLS_ATTR)
        assert g.read_cols(raw) == 237
        g.set_tag(raw, "nonsense", g.COLS_ATTR)
        assert g.read_cols(raw) == g.DEFAULT_COLS
        g.set_tag(raw, "5", g.COLS_ATTR)
        assert g.read_cols(raw) == 20


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print("ok", test.__name__)
    print("%d tests passed" % len(tests))
