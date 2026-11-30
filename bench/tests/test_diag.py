import json
import os
import socket
import unittest
from unittest import mock

from tests.xenv import XvfbFixture
from xtrp.diag import collect, display_is_local, display_transport, scrub


class ScrubTest(unittest.TestCase):

    def test_scrub_removes_planted_site_identifiers(self):
        planted = {"vendor": "Xvnc on build7.eng.example.corp", "display": "build7.eng.example.corp:3",
                   "path": "/vols/tools/x/bin/bash", "home": "/home/alice/x", "ip": "10.1.2.3", "v6": "fe80::1",
                   "note": "job PROJ:261:AE:debug"}
        out = json.dumps(scrub(planted, extra_terms=["PROJ:261:AE:debug"]))
        for s in ("example.corp", "build7", "/vols/", "alice", "10.1.2.3", "fe80::1", "PROJ:261"):
            self.assertNotIn(s, out)

    def test_scrub_removes_local_hostname_and_user(self):
        host = socket.gethostname()
        with mock.patch.dict(os.environ, {"USER": "zelda"}):
            out = json.dumps(scrub({"a": "%s:0 by zelda" % host, host: ["zelda"]}))
        self.assertNotIn(host, out)
        self.assertNotIn("zelda", out)
        self.assertIn("<host>", out)
        self.assertIn("<user>", out)

    def test_scrub_removes_the_display_host_even_when_it_contains_the_user_name(self):
        # On a farm node $DISPLAY names the desktop host, not this one. A desktop host named after its
        # user must come out whole as <host>, not as "<site prefix>-<user>".
        with mock.patch.dict(os.environ, {"USER": "zelda", "LOGNAME": "zelda", "DISPLAY": "abcvl-zelda:3"}):
            out = scrub({"err": "cannot open display abcvl-zelda:3.0"})
        self.assertEqual(out, {"err": "cannot open display <host>:3.0"})

    def test_scrub_keeps_versions_times_and_vendor_names(self):
        keep = ["vte291-0.52.4-2.el8.x86_64", "18:14:53", "The X.Org Foundation", "3.32.2", "GNOME-Classic:GNOME",
                "CaskaydiaCove Nerd Font Mono", "rgba"]
        self.assertEqual(scrub(keep), keep)

    def test_scrub_can_leave_our_own_keys_alone(self):
        # The live paste's keys are our names ("xtrp", "lat", workload names); a user called xtrp
        # (as in the bench containers) must not turn {"xtrp": 1} into {"<user>": 1}.
        with mock.patch.dict(os.environ, {"USER": "xtrp"}):
            out = scrub({"xtrp": 1, "label": "run by xtrp"}, keys=False)
        self.assertEqual(out, {"xtrp": 1, "label": "run by <user>"})

    def test_scrub_does_not_mutate_input(self):
        planted = {"ip": ["10.9.8.7"]}
        scrub(planted)
        self.assertEqual(planted, {"ip": ["10.9.8.7"]})

    def test_helper_commands_cannot_start_a_session_bus(self):
        # gsettings with no bus address would autolaunch a dbus-daemon on the user's real desktop
        from xtrp import diag
        out = diag._run(["sh", "-c", "echo \"$DBUS_SESSION_BUS_ADDRESS\""], ":0")
        self.assertEqual(out, "disabled:")

    def test_display_transport(self):
        for display, want in ((":0", "unix"), (":0.0", "unix"), ("unix:3", "unix"), ("A:2", "tcp"),
                              ("build7.eng.example.corp:3", "tcp"), ("localhost:10.0", "tcp"), ("", None)):
            self.assertEqual(display_transport(display), want, display)

    def test_display_is_local_when_it_names_this_machine(self):
        # A shell startup file may set DISPLAY=<this host>:1 so farm jobs can use it; that is TCP,
        # but to this machine's own address.
        self.assertIsNone(display_is_local(""))
        for display in (":1", "unix:1", "localhost:10", "127.0.0.1:1", socket.gethostname() + ":1"):
            self.assertTrue(display_is_local(display), display)
        self.assertFalse(display_is_local("192.0.2.1:1"))      # TEST-NET-1: never this machine


class CollectTest(XvfbFixture):

    def test_collect_is_scrubbed_and_has_sections(self):
        with mock.patch.dict(os.environ, {"DISPLAY": self.display}):
            d = collect()
        for section in ("xlat_info", "display_transport", "fonts", "font_rendering", "xft", "packages",
                        "session", "cpu"):
            self.assertIn(section, d)
        self.assertEqual(d["display_transport"], "unix")
        self.assertIn("DAMAGE", d["xlat_info"]["extensions"])
        self.assertIn("monospace", d["fonts"])
        # fc-match takes family names: "DejaVu Sans Mono 12" would silently fall back to another font
        self.assertIn('"DejaVu Sans Mono"', d["fonts"]["DejaVu Sans Mono"])
        self.assertIn('"CaskaydiaCove Nerd Font Mono"', d["fonts"]["CaskaydiaCove Nerd Font Mono"])
        self.assertEqual(sorted(d["font_rendering"]), ["gnome", "gnome-xsettings", "mate"])
        self.assertIn("vte291", d["packages"])
        self.assertGreater(d["cpu"]["nproc"], 0)
        self.assertNotIn(socket.gethostname(), json.dumps(d))


if __name__ == "__main__":
    unittest.main()
