import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from tests.xenv import XvfbFixture
from xtrp import diag, platform

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLE = os.path.join(REPO, "dist", "xtrp-live.tar.gz")
LAUNCHER = os.path.join(REPO, "dist", "xtrp-live")
CANDIDATE = os.path.join(REPO, "dist", "xtrp-candidate.tar.gz")


class BundleTest(XvfbFixture):
    """The live bundle is built on el8 (one xlat for EL8 and EL9); el9 and the host reuse it."""

    def setUp(self):
        if platform.platform_tag() == "el8":
            subprocess.run([os.path.join(REPO, "bench", "make-live-bundle")], check=True,
                           stdout=subprocess.DEVNULL, timeout=300)
        elif not os.path.exists(BUNDLE):
            raise unittest.SkipTest("build the bundle on el8 first (bench/container bench/make-live-bundle)")
        super(BundleTest, self).setUp()

    def test_bundle_runs_diag(self):
        dest = tempfile.mkdtemp(prefix="xtrp-bundle-")
        self.addCleanup(shutil.rmtree, dest, True)
        with tarfile.open(BUNDLE) as tar:
            names = tar.getnames()
            tar.extractall(dest)
        root = os.path.join(dest, "xtrp-live")
        for want in ("xtrp-live/run", "xtrp-live/bin/xlat", "xtrp-live/xtrp/diag.py", "xtrp-live/conf/tmux.conf"):
            self.assertIn(want, names)
        env = dict(platform.plain_env(), DISPLAY=self.display, HOME=self.tmp)
        r = subprocess.run([os.path.join(root, "run"), "diag"], env=env, cwd=dest,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-1000:])
        d = json.loads(r.stdout.decode())
        self.assertIn("DAMAGE", d["xlat_info"]["extensions"])

    def test_launcher_unpacks_the_bundle_and_runs_auto(self):
        # What a VM does after `git pull`: one command, nothing unpacked by hand. Its stdout is the paste.
        if not platform.tool("xfce4-terminal"):
            raise unittest.SkipTest("no xfce4-terminal")
        cache = os.path.join(self.tmp, "cache")
        env = dict(platform.plain_env(), DISPLAY=self.display, HOME=self.tmp, XDG_CACHE_HOME=cache,
                   DBUS_SESSION_BUS_ADDRESS="disabled:")
        r = subprocess.run([LAUNCHER, "--label", "bundle", "--workload", "shell-echo", "--workload", "bulk-ascii",
                            "--bytes", "1048576", "--startup-samples", "1", "--now",
                            "--out-dir", os.path.join(self.tmp, "out")],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-2000:])
        d = json.loads(r.stdout.decode())
        self.assertTrue(d["label"].startswith("T1 ") and d["label"].endswith(" bundle"), d["label"])
        self.assertNotIn("err", d["w"]["shell-echo"], d)
        self.assertGreater(d["w"]["bulk-ascii"]["mbs"], 0)
        self.assertTrue(os.listdir(os.path.join(cache, "xtrp-live")))
        out = os.path.join(self.tmp, "out")
        self.assertTrue(os.path.exists(out + ".tar.gz"))             # refreshed after every run
        os.remove(out + ".tar.gz")
        r = subprocess.run([LAUNCHER, "pack", "--out-dir", out], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-1000:])
        with tarfile.open(out + ".tar.gz") as tar:
            self.assertEqual(len(tar.getnames()), 1)
        # Files that came through Windows (scp from a laptop) may lose the executable bit.
        r = subprocess.run(["sh", LAUNCHER, "pack", "--out-dir", out], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-1000:])

    def test_launcher_runs_the_candidate_from_its_cache(self):
        # `--candidate` runs Plan 2's build (dist/xtrp-candidate.tar.gz) instead of the installed
        # terminal, unpacked into the user's cache: so it must work from wherever it lands.
        if not os.path.exists(CANDIDATE):
            raise unittest.SkipTest("no dist/xtrp-candidate.tar.gz (build/make-candidate-bundle)")
        cache = os.path.join(self.tmp, "cache")
        env = dict(platform.plain_env(), DISPLAY=self.display, HOME=self.tmp, XDG_CACHE_HOME=cache,
                   DBUS_SESSION_BUS_ADDRESS="disabled:")
        r = subprocess.run([LAUNCHER, "--candidate", "--workload", "shell-echo", "--startup-samples", "1", "--now",
                            "--out-dir", os.path.join(self.tmp, "out")],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-2000:])
        d = json.loads(r.stdout.decode())
        self.assertEqual(d["env"]["vte"], "0.84.2")
        cached = diag.scrub(os.path.join(cache, "xtrp-candidate") + os.sep)   # as the result records it
        self.assertTrue(d["env"]["term_exe"].startswith(cached), (d["env"]["term_exe"], cached))
        self.assertIn(" vte-0.84.2 ", d["label"])
        self.assertNotIn("err", d["w"]["shell-echo"], d)


if __name__ == "__main__":
    unittest.main()
