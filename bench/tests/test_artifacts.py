import os
import shutil
import subprocess
import tempfile
import unittest

from xtrp import artifacts

# `objdump -T` lines as binutils prints them (the real output separates some columns with tabs).
EXCERPT = """
/x/libvte-2.91.so.0:     file format elf64-x86-64

DYNAMIC SYMBOL TABLE:
0000000000000000      DF *UND*  0000000000000000 (GLIBC_2.17) clock_gettime
0000000000000000      DF *UND*  0000000000000000  GLIBC_2.28  fcntl64
0000000000000000      DF *UND*  0000000000000000 (GLIBCXX_3.4.21) _ZNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEE9_M_createERmm
0000000000000000      DF *UND*  0000000000000000 (GLIBCXX_3.4.25) _ZNSt9to_charsEPcS_e
0000000000000000      DF *UND*  0000000000000000 (CXXABI_1.3.11) __cxa_init_primary_exception
0000000000000000  w   D  *UND*  0000000000000000 (GLIBC_PRIVATE) _dl_find_object
"""


class VersionFloorTest(unittest.TestCase):

    def test_max_versions_reads_objdump_output(self):
        self.assertEqual(artifacts.max_versions(EXCERPT),
                         {"GLIBC": (2, 28), "GLIBCXX": (3, 4, 25), "CXXABI": (1, 3, 11)})

    def test_a_newer_glibcxx_is_a_problem(self):
        self.assertEqual(artifacts.version_problems(EXCERPT), [])
        newer = EXCERPT + "0000000000000000      DF *UND*  0000000000000000 (GLIBCXX_3.4.30) _ZSt21__glibcxx_assert_failPKciS0_S0_\n"
        problems = artifacts.version_problems(newer)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("GLIBCXX_3.4.30", problems[0])


class ElfLinkTest(unittest.TestCase):

    def setUp(self):
        self.cc = shutil.which("cc") or shutil.which("gcc")
        if not self.cc or not shutil.which("readelf") or not shutil.which("objdump"):
            self.skipTest("needs cc, readelf and objdump")
        self.tmp = tempfile.mkdtemp(prefix="xtrp-art-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _cc(self, *args):
        subprocess.run([self.cc] + list(args), check=True, cwd=self.tmp)

    def _main_needing_libfoo(self):
        """main.so needs libfoo.so.0, found through RUNPATH=$ORIGIN/lib (as xfce4-terminal finds its
        private libvte)."""
        os.mkdir(os.path.join(self.tmp, "lib"))
        with open(os.path.join(self.tmp, "foo.c"), "w") as f:
            f.write("int foo(void) { return 1; }\n")
        with open(os.path.join(self.tmp, "main.c"), "w") as f:
            f.write("int foo(void);\nint bar(void) { return foo(); }\n")
        self._cc("-shared", "-fPIC", "-Wl,-soname,libfoo.so.0", "-o", "lib/libfoo.so.0", "foo.c")
        self._cc("-shared", "-fPIC", "-o", "main.so", "main.c", "lib/libfoo.so.0", "-Wl,--no-as-needed",
                 "-Wl,-rpath,$ORIGIN/lib", "-Wl,--enable-new-dtags")
        return os.path.join(self.tmp, "main.so")

    def test_cli_exits_1_on_any_problem(self):
        main = self._main_needing_libfoo()
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(artifacts.__file__))))
        argv = ["python3", "-m", "xtrp", "artifacts", main, "--runpath", "$ORIGIN/lib"]
        ok = subprocess.run(argv + ["--private", "libfoo.so.0"], env=env, stdout=subprocess.PIPE)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        bad = subprocess.run(argv + ["--private", "libmissing.so.0"], env=env, stdout=subprocess.PIPE,
                             universal_newlines=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("libmissing.so.0", bad.stdout)

    def test_runpath_and_private_library_are_checked(self):
        main = self._main_needing_libfoo()
        self.assertEqual(artifacts.check(main, runpath="$ORIGIN/lib", private_needed=("libfoo.so.0",)), [])
        self.assertEqual(len(artifacts.check(main, runpath="$ORIGIN/../lib64/xfce4-terminal")), 1)
        self.assertEqual(len(artifacts.check(main, private_needed=("libmissing.so.0",))), 1)
        os.remove(os.path.join(self.tmp, "lib", "libfoo.so.0"))
        problems = artifacts.check(main, private_needed=("libfoo.so.0",))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("libfoo.so.0", problems[0])


if __name__ == "__main__":
    unittest.main()
