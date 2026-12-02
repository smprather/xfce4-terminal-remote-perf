"""Font zoom in the candidate build (the user's two asks, 2026-12-02):

- Ctrl+= zooms in, as Ctrl+Shift+= (Ctrl++) and Ctrl+keypad-+ do, with no Shift to hold.
- "Zoom font only" (FontZoomFontOnly in terminalrc; upstream draft MR !83, "Preference: Zoom the
  font only") keeps the window's size when the font size changes and changes its rows and columns
  instead. Off by default: stock 1.0.4 keeps rows and columns and resizes the window.

The candidate is an EL8 build (build/build-all.sh); elsewhere these skip. No window manager runs
on the test display, so the window's size is exactly what the terminal asks for."""
import os
import time
import unittest

from tests.xenv import XvfbFixture
from xtrp import platform, xlat
from xtrp.model import load_builds
from xtrp.terminal import Terminal

ZOOM_IN = ["ctrl+shift+equal"]       # what Ctrl++ is on a US keyboard
CTRL_EQUAL = ["ctrl+equal"]
ZOOM_OUT = ["ctrl+minus"]
ZOOM_RESET = ["ctrl+0"]


class ZoomTest(XvfbFixture):

    def start(self, settings=None):
        build = load_builds()["candidate"]
        if platform.platform_tag() != "el8" or not os.access(build.exec_path, os.X_OK):
            self.skipTest("the candidate is an EL8 build, built by build/build-all.sh")
        term = Terminal(build, self.display, "small", "dejavu", ["sleep", "60"], self.tmp,
                        settings=settings).start()
        self.addCleanup(term.stop)
        xlat.focus(self.display, term.window)
        return term

    def state(self, term):
        """(window width, window height, columns, rows) once all four have held still for 0.5 s."""
        def now():
            g = term.geometry()
            return (g["width"], g["height"]) + tuple(term.cells())
        last, since = now(), time.monotonic()
        deadline = since + 5.0
        while time.monotonic() < deadline and time.monotonic() - since < 0.5:
            time.sleep(0.05)
            s = now()
            if s != last:
                last, since = s, time.monotonic()
        return last

    def press(self, term, keys):
        """State after `keys`: waits up to 5 s for any change, then for it to settle."""
        before = self.state(term)
        self.assertEqual(xlat.type_keys(self.display, term.window, keys), len(keys))
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and self.state(term) == before:
            time.sleep(0.1)
        return self.state(term)

    def test_zoom_in_resizes_the_window_by_default(self):
        term = self.start()
        w, h, cols, rows = self.state(term)
        self.assertEqual((cols, rows), (120, 40))
        w2, h2, cols2, rows2 = self.press(term, ZOOM_IN)
        self.assertEqual((cols2, rows2), (120, 40))
        self.assertGreater(w2, w)
        self.assertGreater(h2, h)

    def test_ctrl_equal_zooms_in_as_ctrl_plus_does(self):
        term = self.start()
        start = self.state(term)
        by_equal = self.press(term, CTRL_EQUAL)
        self.assertNotEqual(by_equal, start)
        self.assertEqual(self.press(term, ZOOM_RESET), start)
        self.assertEqual(self.press(term, ZOOM_IN), by_equal)     # the same single step

    def test_zoom_font_only_keeps_the_window_size(self):
        term = self.start({"FontZoomFontOnly": "TRUE"})
        w, h, cols, rows = self.state(term)
        self.assertEqual((cols, rows), (120, 40))
        w2, h2, cols2, rows2 = self.press(term, ZOOM_IN)
        self.assertEqual((w2, h2), (w, h))
        self.assertTrue(120 / 1.44 < cols2 < 120, cols2)    # one 1.2x step, not two
        self.assertLess(rows2, rows)
        self.assertEqual(self.press(term, ZOOM_RESET), (w, h, 120, 40))
        w3, h3, cols3, rows3 = self.press(term, ZOOM_OUT)
        self.assertEqual((w3, h3), (w, h))
        self.assertGreater(cols3, 120)
        self.assertGreater(rows3, 40)


if __name__ == "__main__":
    unittest.main()
