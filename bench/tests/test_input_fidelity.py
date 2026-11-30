"""Input fidelity: what an application inside the terminal receives for keys, mouse and focus changes.

Guards the GTK 3.22 widget back-port of VTE 0.84 (Plan 2). The build named by $XTRP_TEST_BUILD
(default "baseline": EPEL8 xfce4-terminal 1.0.4 + VTE 0.52.4) must deliver exactly these bytes, which
are what the baseline delivers."""
import binascii
import json
import os
import sys
import time
import unittest

from tests.xenv import XvfbFixture
from xtrp import xlat
from xtrp.model import load_builds
from xtrp.terminal import Terminal

BENCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_under_test():
    name = os.environ.get("XTRP_TEST_BUILD", "baseline")
    build = load_builds()[name]
    if not os.access(build.exec_path, os.X_OK):
        raise unittest.SkipTest("build %r is not here (%s)" % (name, build.exec_path))
    return build


def events(status, key):
    try:
        with open(status) as f:
            return [e for e in (json.loads(line) for line in f if line.strip()) if key in e]
    except OSError:
        return []


class InputFidelityTest(XvfbFixture):

    def run_input(self, modes=()):
        """A terminal of the build under test running the input-echo payload, which reports every
        byte it reads. Returns (terminal, read_bytes)."""
        status = os.path.join(self.tmp, "input.jsonl")
        cmd = ["env", "PYTHONPATH=" + BENCH, sys.executable, "-m", "xtrp", "workload", "input-echo",
               "--status", status]
        if modes:
            cmd += ["--modes", ",".join(str(m) for m in modes)]
        term = Terminal(build_under_test(), self.display, "small", "dejavu", cmd, self.tmp).start()
        self.addCleanup(term.stop)
        deadline = time.monotonic() + 15
        while not events(status, "ready") and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(events(status, "ready"), "the input-echo payload never became ready")

        def read_bytes(settle_s=0.5):
            time.sleep(settle_s)
            return b"".join(binascii.unhexlify(e["bytes"]) for e in events(status, "bytes"))
        return term, read_bytes

    def cell_centre(self, term, col, row):
        """Window pixel offset of the centre of 1-based cell (col, row)."""
        g = xlat.geometry(self.display, term.window)
        cols, rows = term.cells()
        return int((col - 0.5) * g["width"] / cols), int((row - 0.5) * g["height"] / rows)

    def assert_in_order(self, data, parts):
        at = 0
        for part in parts:
            found = data.find(part, at)
            self.assertGreaterEqual(found, 0, "%r not found (in order) in %r" % (part, data))
            at = found + len(part)

    def test_keys_reach_the_application_as_the_baseline_sends_them(self):
        term, read_bytes = self.run_input()
        xlat.focus(self.display, term.window)
        keys = ["a", "shift+a", "ctrl+c", "alt+x", "Up", "F5", "BackSpace", "Delete", "Home", "Tab",
                "shift+Tab", "ctrl+Left"]
        self.assertEqual(xlat.type_keys(self.display, term.window, keys), len(keys))
        want = binascii.unhexlify("61" "41" "03" "1b78" "1b5b41" "1b5b31357e" "7f" "1b5b337e" "1b5b48" "09"
                                  "1b5b5a" "1b5b313b3544")
        self.assertEqual(read_bytes(), want)

    def test_typing_needs_focus(self):
        term, read_bytes = self.run_input()
        other = self.start_testwin(title="other", delay_ms=0, rect="10x10")
        xlat.focus(self.display, other)
        with self.assertRaises(xlat.NotFocusedError):
            xlat.type_keys(self.display, term.window, ["a"])
        self.assertEqual(read_bytes(), b"")

    def test_mouse_motion_clicks_and_wheel_are_reported(self):
        # Any-motion tracking (1003) with SGR coordinates (1006): what tmux's mouse mode and its
        # focus-follows-mouse depend on.
        term, read_bytes = self.run_input(modes=(1003, 1006))
        x, y = self.cell_centre(term, 10, 5)
        xlat.pointer(self.display, term.window, "move %d %d; click 1 %d %d; wheel up %d %d" % (x, y, x, y, x, y))
        self.assert_in_order(read_bytes(), [b"\x1b[<35;10;5M", b"\x1b[<0;10;5M", b"\x1b[<0;10;5m",
                                            b"\x1b[<64;10;5M"])

    def test_focus_changes_are_reported(self):
        term, read_bytes = self.run_input(modes=(1004,))
        other = self.start_testwin(title="other", delay_ms=0, rect="10x10")
        xlat.focus(self.display, term.window)
        time.sleep(0.3)
        xlat.focus(self.display, other)
        time.sleep(0.3)
        xlat.focus(self.display, term.window)
        self.assert_in_order(read_bytes(), [b"\x1b[O", b"\x1b[I"])


if __name__ == "__main__":
    unittest.main()
