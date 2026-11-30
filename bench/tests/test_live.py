import json
import os
import shutil
import socket
import stat
import subprocess
import tarfile
import tempfile
import time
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

    def test_xserver_pid_is_found_through_a_tcp_display_naming_this_machine(self):
        pid = live.xserver_pid(self.display)
        self.assertIsNotNone(pid)
        self.assertEqual(live.xserver_pid("127.0.0.1" + self.display), pid)
        self.assertIsNone(live.xserver_pid("192.0.2.1" + self.display))     # another machine's server

    def test_xserver_pid_ignores_a_same_numbered_server_in_another_network_namespace(self):
        # A container's X server (e.g. a parallel test run) shows in /proc with the same display number.
        unshare = shutil.which("unshare")
        if not unshare or subprocess.run([unshare, "-rn", "true"], stderr=subprocess.DEVNULL).returncode:
            self.skipTest("no unprivileged network namespaces here")
        decoy = os.path.join(self.tmp, "Xvfb")
        shutil.copy(os.path.realpath(shutil.which("sh")), decoy)
        proc = subprocess.Popen([unshare, "-rn", decoy, "-c", "while :; do sleep 0.1; done", "Xvfb", self.display])
        try:
            deadline = time.monotonic() + 5
            while live._comm(proc.pid) != "Xvfb" and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(live._comm(proc.pid), "Xvfb")
            pid = live.xserver_pid(self.display)
            self.assertIsNotNone(pid)
            self.assertNotEqual(pid, proc.pid)
        finally:
            proc.kill()
            proc.wait()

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

    def test_tcp_display_whose_server_runs_here_is_t1(self):
        # DISPLAY=<this host>:1, set by a shell startup file for farm jobs, is still this machine's server.
        xfce = {"wm_name": "Xfwm4", "vendor": "The X.Org Foundation", "extensions": ["VNC-EXTENSION"]}
        self.assertEqual(live.scenario_label("hosta:1", xfce, "Xvnc", {"XDG_CURRENT_DESKTOP": "XFCE"}, local=True),
                         "T1 XFCE TigerVNC")

    def test_lsf_job_context_comes_from_its_variables(self):
        self.assertIsNone(live.lsf_context({}))
        env = {"LSB_JOBID": "42", "LSB_QUEUE": "short", "LSB_SUB_HOST": "deskhost", "LSB_INTERACTIVE": "Y"}
        self.assertEqual(live.lsf_context(env), {"queue": "short", "sub_host": "deskhost", "interactive": True})

    def test_an_lsf_job_is_t2(self):
        # The LSF variables are the plainest sign of a farm node, whatever DISPLAY looks like.
        info = {"wm_name": "Xfwm4", "extensions": ["VNC-EXTENSION"]}
        self.assertEqual(live.scenario_label(":1", info, None, {}, local=True, lsf=True), "T2 XFCE TigerVNC")

    def test_label_carries_the_terminal_its_vte_and_the_host(self):
        self.assertEqual(live.make_label("T1 XFCE TigerVNC", "xfce4-terminal 1.0.4 (Xfce 4.16)", "0.52.4", "hostx"),
                         "T1 XFCE TigerVNC term-1.0.4 vte-0.52.4 hostx")
        self.assertEqual(live.make_label("T2 MATE NoMachine", None, None, "hosty", note="after reboot"),
                         "T2 MATE NoMachine term-unknown vte-unknown hosty after reboot")

    def test_t2_label_comes_from_the_x_server_alone(self):
        # On the farm node the session variables (if any) are the node's, not the desktop's.
        info = {"wm_name": "GNOME Shell", "vendor": "The X.Org Foundation", "extensions": ["TIGERVNC"]}
        self.assertEqual(live.scenario_label("hosta:3", info, None, {"XDG_CURRENT_DESKTOP": "MATE"}),
                         "T2 GNOME TigerVNC")


class LibVersionsTest(unittest.TestCase):

    def _system_lib(self, pattern):
        import glob
        found = sorted(glob.glob("/usr/lib64/" + pattern) + glob.glob("/usr/lib/" + pattern)
                       + glob.glob("/usr/lib/x86_64-linux-gnu/" + pattern))
        if not found:
            self.skipTest("no %s here" % pattern)
        return os.path.realpath(found[0])

    def test_versions_come_from_the_libraries_themselves(self):
        # A file name can mislead (GTK's carries its interface age, not its micro version), and a
        # shared install may carry flat copies (libvte-2.91.so.0) with no version in the name at all.
        import ctypes
        vte, gtk = self._system_lib("libvte-2.91.so.0.*"), self._system_lib("libgtk-3.so.0.*")
        lib = ctypes.CDLL(gtk)
        true_gtk = "%d.%d.%d" % (lib.gtk_get_major_version(), lib.gtk_get_minor_version(),
                                 lib.gtk_get_micro_version())
        want = live.versions_from_maps("1-2 r-xp 0 0:0 0 %s\n1-2 r-xp 0 0:0 0 %s\n" % (vte, gtk))
        self.assertEqual(want["gtk"], true_gtk)
        self.assertRegex(want["vte"], r"^0\.\d+\.\d+$")
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(vte, os.path.join(d, "libvte-2.91.so.0"))
            shutil.copy(gtk, os.path.join(d, "libgtk-3.so.0"))
            maps = "1-2 r-xp 0 0:0 0 %s/libvte-2.91.so.0\n1-2 r-xp 0 0:0 0 %s/libgtk-3.so.0\n" % (d, d)
            self.assertEqual(live.versions_from_maps(maps, dict(os.environ)), want)

    def test_file_name_is_the_fallback_when_the_library_cannot_be_asked(self):
        self.assertEqual(live.versions_from_maps("1-2 r-xp 0 0:0 0 /gone/libvte-2.91.so.0.5200.4\n"),
                         {"vte": "0.52.4"})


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
                self.display, note="test", workloads=["shell-echo", "tmux-type-load", "bulk-ascii"],
                n_bytes=1 << 20, startup_samples=1, startup_env=self._startup_env(), out_dir=self.out_dir)
        park.assert_not_called()                                      # never moves the user's pointer
        self.assertEqual(json.loads(text), summary)
        with open(path) as f:
            self.assertEqual(f.read(), text)
        self.assertLess(len(text.encode("utf-8")), 3000, text)
        host = socket.gethostname()
        self.assertTrue(summary["label"].startswith("T1 "), summary["label"])       # labels are made here
        self.assertRegex(summary["label"], r" term-\d+\.\d+\.\d+ ")
        self.assertIn(" vte-%s %s test" % (summary["env"]["vte"], host), summary["label"])
        self.assertEqual(summary["host"], host)          # recorded as is: runs get scattered over hosts
        self.assertEqual(summary["display"], self.display)
        self.assertNotIn("lsf", summary)                 # not an LSF job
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
        self.assertRegex(summary["env"].get("tmux"), r"^tmux \S+$")    # tmux's own redraw rules vary by version

    def test_auto_types_nothing_unless_its_own_window_has_focus(self):
        thief = self.start_testwin(title="thief", delay_ms=0, rect="10x10")
        real_focus = xlat.focus
        with mock.patch.object(xlat, "focus", lambda display, window: real_focus(display, thief)), \
                mock.patch.object(live, "xserver_pid", return_value=None):   # as on the farm node
            summary, _, _ = live.live_auto(self.display, note="x", workloads=["shell-echo"], startup_samples=0,
                                           out_dir=self.out_dir)
        self.assertIn("focus", summary["w"]["shell-echo"]["err"])
        self.assertEqual(self.stop_testwin(thief)["keys"], 0)

    def test_auto_inside_an_lsf_job_is_t2(self):
        with mock.patch.dict(os.environ, {"LSB_JOBID": "7", "LSB_QUEUE": "q"}):
            summary, _, _ = live.live_auto(self.display, workloads=[], startup_samples=0, out_dir=self.out_dir)
        self.assertTrue(summary["label"].startswith("T2 "), summary["label"])
        self.assertEqual(summary["lsf"], {"queue": "q", "sub_host": None, "interactive": False})

    def test_auto_skips_workloads_whose_tool_is_missing(self):
        real = platform.tool
        with mock.patch.object(platform, "tool", lambda n: None if n == "nvim" else real(n)):
            summary, _, _ = live.live_auto(self.display, note="x", workloads=["nvim-type"], startup_samples=0,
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
                    "LSB_JOBID=42 LSB_QUEUE=q LSB_SUB_HOST=$(uname -n) LSB_INTERACTIVE=Y\n"
                    "export LSB_JOBID LSB_QUEUE LSB_SUB_HOST LSB_INTERACTIVE\n"
                    "exec \"$@\"\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        env = {"XTRP_BSUB": fake, "XTRP_BSUB_ARGS": "-q short -R 'select[mem>1]'",
               "XTRP_T2_DISPLAY": self.display, "XTRP_FARM_TERMINAL": platform.tool("xfce4-terminal"),
               "DBUS_SESSION_BUS_ADDRESS": "disabled:"}
        with mock.patch.dict(os.environ, env):
            summary, text, path = live.live_t2(self.display, note="test", workloads=["shell-echo"],
                                               startup_samples=0, out_dir=self.out_dir)
        with open(os.path.join(self.tmp, "bsub-args")) as f:
            args = f.read()
        self.assertTrue(args.startswith("-q short -R select[mem>1] -I env "), args)
        self.assertIn("DISPLAY=" + self.display, args)
        self.assertIn("--scenario", args)                 # the desktop's view of the scenario
        label = summary["label"]
        self.assertTrue(label.startswith("T2 "), label)
        self.assertTrue(label.endswith(" %s test" % socket.gethostname()), label)
        self.assertEqual(summary["host"], socket.gethostname())         # kept through the desktop-side scrub
        self.assertEqual(summary["display"], self.display)
        self.assertEqual(summary["lsf"], {"queue": "q", "sub_host": socket.gethostname(), "interactive": True})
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
