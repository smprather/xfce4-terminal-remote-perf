"""ELF checks for what we ship to EL8: symbol-version floors, RUNPATH, and private libraries.

A build that loads on the build box can still fail on a stock RHEL 8.10 host: a GLIBCXX symbol
from gcc-toolset's newer libstdc++, a RUNPATH pointing nowhere, or a private library that is
really resolved from the build tree. These checks read `objdump -T` and `readelf -d`."""
import os
import re
import subprocess

# EL8: glibc 2.28, and the system libstdc++ of gcc 8.5.
EL8_FLOORS = {"GLIBC": (2, 28), "GLIBCXX": (3, 4, 25), "CXXABI": (1, 3, 11)}

_VERSION_RE = re.compile(r"\b(GLIBCXX|CXXABI|GLIBC)_(\d+(?:\.\d+)*)\b")
_DYNAMIC_RE = re.compile(r"\((NEEDED|RUNPATH|RPATH)\)\s+[^\[]*\[([^\]]*)\]")


def _name(family, version):
    return "%s_%s" % (family, ".".join(str(n) for n in version))


def max_versions(objdump_t_text):
    """{"GLIBC": (2, 28), ...}: the highest version of each family that `objdump -T` text needs."""
    out = {}
    for family, number in _VERSION_RE.findall(objdump_t_text):
        version = tuple(int(n) for n in number.split("."))
        if version > out.get(family, ()):
            out[family] = version
    return out


def version_problems(objdump_t_text, floors=None):
    """One problem per family whose highest needed version is above EL8's."""
    floors = floors or EL8_FLOORS
    return ["needs %s; EL8 has up to %s" % (_name(family, version), _name(family, floors[family]))
            for family, version in sorted(max_versions(objdump_t_text).items())
            if family in floors and version > floors[family]]


def _run(argv):
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                          check=True).stdout


def dynamic(path):
    """{"NEEDED": [...], "RUNPATH": str or None, "RPATH": str or None} from `readelf -d`."""
    out = {"NEEDED": [], "RUNPATH": None, "RPATH": None}
    for tag, value in _DYNAMIC_RE.findall(_run(["readelf", "-d", path])):
        if tag == "NEEDED":
            out["NEEDED"].append(value)
        else:
            out[tag] = value
    return out


def _search_dirs(path, runpath):
    origin = os.path.dirname(os.path.abspath(path))
    return [d.replace("${ORIGIN}", origin).replace("$ORIGIN", origin) for d in (runpath or "").split(":") if d]


def check(path, runpath=None, private_needed=()):
    """Problems with the ELF file at `path` (empty when fine): any symbol version above EL8's; a
    RUNPATH other than `runpath`, when given; any soname in `private_needed` that the file does not
    need or that is not found in its RUNPATH directories."""
    problems = version_problems(_run(["objdump", "-T", path]))
    dyn = dynamic(path)
    if runpath is not None and dyn["RUNPATH"] != runpath:
        problems.append("RUNPATH is %r, wanted %r" % (dyn["RUNPATH"], runpath))
    dirs = _search_dirs(path, dyn["RUNPATH"])
    for soname in private_needed:
        if soname not in dyn["NEEDED"]:
            problems.append("does not need %s" % soname)
        elif not any(os.path.exists(os.path.join(d, soname)) for d in dirs):
            problems.append("%s is not in its RUNPATH (%s)" % (soname, ":".join(dirs) or "none"))
    return problems
