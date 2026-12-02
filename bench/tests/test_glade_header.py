"""The preferences dialog is compiled in from terminal-preferences-ui.h, which xfce4-terminal 1.0.4
regenerates from terminal-preferences.glade only in maintainer mode. build/glade-to-header stands in
for that step; the header in the tree must always be exactly what it makes of the .glade beside it."""
import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(REPO, "build", "glade-to-header")
TERMINAL = os.path.join(REPO, "xfce4-terminal-1.0.4", "terminal")


class GladeHeaderTest(unittest.TestCase):

    def test_the_preferences_header_is_generated_from_the_glade_beside_it(self):
        glade = os.path.join(TERMINAL, "terminal-preferences.glade")
        out = subprocess.run([sys.executable, TOOL, glade, "terminal_preferences_ui"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout
        with open(os.path.join(TERMINAL, "terminal-preferences-ui.h"), "rb") as f:
            want = f.read()
        if out != want:
            got_lines, want_lines = out.splitlines(), want.splitlines()
            first = next((i for i, (a, b) in enumerate(zip(got_lines, want_lines)) if a != b),
                         min(len(got_lines), len(want_lines)))
            self.fail("line %d differs (regenerate with build/glade-to-header):\n got: %r\nwant: %r"
                      % (first + 1, got_lines[first:first + 1], want_lines[first:first + 1]))


if __name__ == "__main__":
    unittest.main()
