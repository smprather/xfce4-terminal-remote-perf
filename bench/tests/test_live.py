import json
import os
import shutil
import stat
import tarfile
import tempfile
import unittest
from unittest import mock

from tests.xenv import XvfbFixture, group_members, need_tool, wait_gone
from xtrp import display, live, platform, runner, xlat
from xtrp.live import live_latency, live_startup, live_watch


class LiveTest(XvfbFixture):

    def test_live_refuses_unfocused_window(self):
        target = self.start_testwin(title="target", delay_ms=0, rect="10x10")
        other = self.start_testwin(title="elsewhere", delay_ms=0, rect="10x10")
        xlat.focus(self.display, other)
        with self.assertRaises(xlat.NotFocusedError):
            live_latency(self.display, window=target, samples=6)
        self.assertEqual(self.stop_testwin(target)["keys"], 0)
        self.assertEqual(self.stop_testwin(other)["keys"], 0)

    def test_live_latency_on_focused_window_leaves_no_net_input(self):
        target = self.start_testwin(title="target", delay_ms=5, rect="10x10")
        xlat.focus(self.display, target)
        res = live_latency(self.display, window=target, samples=7)    # odd: rounded up to stay balanced
        self.assertEqual(res["latency_ms"]["n"], 8)
        self.assertEqual(len(res["raw"]), 8)
        self.assertEqual(self.stop_testwin(target)["keys"], 8)       # 4 x 'a' + 4 x BackSpace

    def test_live_latency_reports_keys_that_painted_twice(self):
        # On a real desktop a blinking cursor can repaint before the echo; the result must say so.
        once = self.start_testwin(title="once", delay_ms=5, rect="10x10")
        xlat.focus(self.display, once)
        self.assertEqual(live_latency(self.display, window=once, samples=4)["multi_paint"], 0)
        twice = self.start_testwin(title="twice", delay_ms=5, rect="10x10", second_paint_ms=30)
        xlat.focus(self.display, twice)
        self.assertEqual(live_latency(self.display, window=twice, samples=4)["multi_paint"], 4)

    def test_live_startup_times_new_windows_and_leaves_nothing(self):
        # The spec's live startup: launch a terminal on the real display, time its first mapped
        # window, close it again.
        for tool in ("dbus-run-session", "xfce4-terminal"):
            need_tool(tool)
        spawned = []
        real = display.spawn

        def spy(*args, **kw):
            proc = real(*args, **kw)
            spawned.append(proc)
            return proc
        env = platform.child_env(self.display, self.tmp)          # tests never use the host session
        with mock.patch.object(display, "spawn", spy):
            res = live_startup(self.display, samples=2, env=env,
                               launcher=["dbus-run-session", "--", "xfce4-terminal"])
        self.assertEqual(len(res["raw"]), 2)
        self.assertTrue(all(0 < v < 30000 for v in res["raw"]), res)
        self.assertEqual(res["startup_ms"]["n"], 2)
        self.assertEqual(len(spawned), 2)
        for proc in spawned:
            self.assertEqual(wait_gone(lambda: group_members(proc.pid)), [])

    def test_live_watch_counts_damage_and_server_cpu(self):
        win = self.start_testwin(title="busy", delay_ms=0, rect="10x10", damage_forever=True)
        res = live_watch(self.display, win, 0.5)
        self.assertGreater(res["damage_events"], 3)
        self.assertEqual(res["damage_area_px"], 100 * res["damage_events"])
        self.assertIsNotNone(res["xserver_cpu_s"])                   # our Xvfb is visible locally



class ScenarioLabelTest(unittest.TestCase):

    def test_t1_label_comes_from_the_session_and_the_local_server(self):
        gnome = {"wm_name": "GNOME Shell", "vendor": "The X.Org Foundation", "extensions": ["VNC-EXTENSION"]}
        self.assertEqual(live.scenario_label(":1", gnome, "Xvnc", {"XDG_CURRENT_DESKTOP": "GNOME-Classic:GNOME"}),
                         "T1 GNOME-Classic TigerVNC")
        mate = {"wm_name": "Metacity (Marco)", "vendor": "NoMachine", "extensions": []}
        self.assertEqual(live.scenario_label(":1001", mate, "nxagent", {"XDG_CURRENT_DESKTOP": "MATE"}),
                         "T1 MATE NoMachine")
        self.assertEqual(live.scenario_label(":5", {"wm_name": "Marco", "extensions": []}, "etxvnc", {}),
                         "T1 MATE ETX")

    def test_xfce_session_is_labelled_xfce(self):
        xfce = {"wm_name": "Xfwm4", "vendor": "The X.Org Foundation", "extensions": ["VNC-EXTENSION"]}
        self.assertEqual(live.scenario_label(":1", xfce, "Xvnc", {"XDG_CURRENT_DESKTOP": "XFCE"}),
                         "T1 XFCE TigerVNC")
        self.assertEqual(live.scenario_label("hosta:1", xfce, None, {}), "T2 XFCE TigerVNC")

    def test_t2_label_comes_from_the_x_server_alone(self):
        # On the farm node the session variables (if any) are the node's, not the desktop's.
        info = {"wm_name": "GNOME Shell", "vendor": "The X.Org Foundation", "extensions": ["TIGERVNC"]}
        self.assertEqual(live.scenario_label("hosta:3", info, None, {"XDG_CURRENT_DESKTOP": "MATE"}),
                         "T2 GNOME TigerVNC")


class LiveBuildTest(unittest.TestCase):

    def test_terminal_comes_from_xtrp_terminal_else_path(self):
        with mock.patch.dict(os.environ, {"XTRP_TERMINAL": "/opt/elsewhere/xfce4-terminal"}):
            self.assertEqual(live.live_build().exec_path, "/opt/elsewhere/xfce4-terminal")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XTRP_TERMINAL", None)
            self.assertEqual(live.live_build().exec_path, platform.tool("xfce4-terminal") or "xfce4-terminal")

    def test_terminal_gets_the_users_xauthority_and_library_paths(self):
        # The terminal runs with a private HOME, so it cannot find ~/.Xauthority itself; a terminal
        # from a separate software tree also needs its library and data paths.
        with tempfile.NamedTemporaryFile() as f, mock.patch.dict(
                os.environ, {"XAUTHORITY": f.name, "LD_LIBRARY_PATH": "/opt/t/lib", "XDG_DATA_DIRS": "/opt/t/share"}):
            env = live.live_build().env
        self.assertEqual(env["XAUTHORITY"], f.name)
        self.assertEqual(env["LD_LIBRARY_PATH"], "/opt/t/lib")
        self.assertEqual(env["XDG_DATA_DIRS"], "/opt/t/share")


class LiveAutoTest(XvfbFixture):
    """`xtrp live auto`: every workload in its own new terminal window, focus-guarded, one small paste."""

    def setUp(self):
        need_tool("xfce4-terminal")
        super(LiveAutoTest, self).setUp()
        self.out_dir = os.path.join(self.tmp, "out")

    def _startup_env(self):
        env = platform.child_env(self.display, self.tmp)          # tests never use the host session
        env["DBUS_SESSION_BUS_ADDRESS"] = "disabled:"
        return env

    def test_auto_runs_each_workload_and_writes_one_small_paste(self):
        need_tool("tmux")
        with mock.patch.object(runner, "_park_pointer") as park:
            summary, text, path = live.live_auto(
                self.display, label="T1 test", workloads=["shell-echo", "tmux-type-load", "bulk-ascii"],
                n_bytes=1 << 20, startup_samples=1, startup_env=self._startup_env(), out_dir=self.out_dir)
        park.assert_not_called()                                      # never moves the user's pointer
        self.assertEqual(json.loads(text), summary)
        with open(path) as f:
            self.assertEqual(f.read(), text)
        self.assertLess(len(text.encode("utf-8")), 3000, text)
        self.assertEqual(summary["label"], "T1 test")
        w = summary["w"]
        for name in ("shell-echo", "tmux-type-load"):
            self.assertNotIn("err", w[name], w[name])
            self.assertEqual(w[name]["n"], 40)
            self.assertGreater(w[name]["lat"][0], 0)
        self.assertGreater(w["bulk-ascii"]["mbs"], 0)
        self.assertIn("xcpu", w["bulk-ascii"])                        # the fixture's Xvfb is local
        self.assertGreater(summary["startup_ms"][0], 0)
        self.assertEqual(summary["env"]["transport"], "unix")
        self.assertRegex(summary["env"]["vte"], r"^0\.\d+\.\d+$")       # read from the running terminal
        self.assertIn("xfce4-terminal", summary["env"]["term"])

    def test_auto_types_nothing_unless_its_own_window_has_focus(self):
        thief = self.start_testwin(title="thief", delay_ms=0, rect="10x10")
        real_focus = xlat.focus
        with mock.patch.object(xlat, "focus", lambda display, window: real_focus(display, thief)), \
                mock.patch.object(live, "xserver_pid", return_value=None):   # as on the farm node
            summary, _, _ = live.live_auto(self.display, label="x", workloads=["shell-echo"], startup_samples=0,
                                           out_dir=self.out_dir)
        self.assertIn("focus", summary["w"]["shell-echo"]["err"])
        self.assertEqual(self.stop_testwin(thief)["keys"], 0)

    def test_auto_skips_workloads_whose_tool_is_missing(self):
        real = platform.tool
        with mock.patch.object(platform, "tool", lambda n: None if n == "nvim" else real(n)):
            summary, _, _ = live.live_auto(self.display, label="x", workloads=["nvim-type"], startup_samples=0,
                                           out_dir=self.out_dir)
        self.assertEqual(summary["skipped"], ["nvim-type"])
        self.assertEqual(summary["w"], {})

    def test_t2_submits_the_farm_side_and_keeps_only_its_paste(self):
        # A stand-in for bsub: drops its options, prints scheduler chatter (with a host name that
        # must not reach the paste), then runs the command.
        fake = os.path.join(self.tmp, "fake-bsub")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\n"
                    "echo \"$*\" > \"$(dirname \"$0\")/bsub-args\"\n"
                    "while [ \"$1\" != env ]; do shift; done\n"
                    "echo 'Job <42> is submitted to queue <q>.'\n"
                    "echo '<<Starting on farmnode7>>' >&2\n"
                    "exec \"$@\"\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        env = {"XTRP_BSUB": fake, "XTRP_BSUB_ARGS": "-q short -R 'select[mem>1]'",
               "XTRP_T2_DISPLAY": self.display, "XTRP_FARM_TERMINAL": platform.tool("xfce4-terminal"),
               "DBUS_SESSION_BUS_ADDRESS": "disabled:"}
        with mock.patch.dict(os.environ, env):
            summary, text, path = live.live_t2(self.display, label="T2 test", workloads=["shell-echo"],
                                               startup_samples=0, out_dir=self.out_dir)
        with open(os.path.join(self.tmp, "bsub-args")) as f:
            args = f.read()
        self.assertTrue(args.startswith("-q short -R select[mem>1] -I env "), args)
        self.assertIn("DISPLAY=" + self.display, args)
        self.assertEqual(summary["label"], "T2 test")
        self.assertNotIn("err", summary["w"]["shell-echo"])
        self.assertNotIn("farmnode7", text)
        self.assertNotIn("Job <42>", text)
        with open(path) as f:
            self.assertEqual(json.loads(f.read()), summary)

    def test_extract_paste_skips_scheduler_chatter(self):
        doc = {"xtrp": 1, "label": "T2 x", "w": {}}
        out = "Job <7> is submitted.\n<<Waiting for dispatch ...>>\n" + live.render(doc) + "\n"
        self.assertEqual(live.extract_paste(out), doc)
        self.assertIsNone(live.extract_paste("Job <7> is submitted.\nno paste here\n"))



class PackTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="xtrp-results-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(lambda: os.path.exists(self.dir + ".tar.gz") and os.remove(self.dir + ".tar.gz"))

    def test_pack_puts_every_saved_result_in_one_archive_without_owner_names(self):
        for name in ("20261130-1-T1-MATE-TigerVNC.json", "20261130-2-T2-MATE-TigerVNC.json"):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write('{"xtrp":1}\n')
        os.makedirs(os.path.join(self.dir, "farm-side"))       # the node's own copy of a T2 result
        with open(os.path.join(self.dir, "farm-side", "dup.json"), "w") as f:
            f.write('{"xtrp":1}\n')
        with open(os.path.join(self.dir, "notes.txt"), "w") as f:
            f.write("not a result\n")
        path, n, size = live.pack_results(self.dir)
        self.assertEqual(path, self.dir + ".tar.gz")
        self.assertEqual((n, size), (2, os.path.getsize(path)))
        with tarfile.open(path) as tar:
            members = tar.getmembers()
        self.assertEqual(sorted(m.name for m in members),
                         ["xtrp-results/20261130-1-T1-MATE-TigerVNC.json",
                          "xtrp-results/20261130-2-T2-MATE-TigerVNC.json"])
        for m in members:
            self.assertEqual((m.uname, m.gname, m.uid, m.gid), ("", "", 0, 0))

    def test_pack_with_no_results_makes_no_archive(self):
        self.assertEqual(live.pack_results(self.dir), (None, 0, 0))
        self.assertFalse(os.path.exists(self.dir + ".tar.gz"))


if __name__ == "__main__":
    unittest.main()
