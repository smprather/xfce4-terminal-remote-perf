"""Live measurements on a user's real desktop (`xtrp live ...`).

live_latency types only `a` and BackSpace, in equal numbers, and only while
the target window has keyboard focus: xlat checks focus before every key and
refuses (NotFocusedError) otherwise, so nothing ever lands in another window.

live_auto is the whole live run in one command: diag, terminal startup, then
every bench workload, each in a new terminal window it opens itself (running a
test program, never the user's shell), under the same focus guard. Its result
is one small paste (a few KB of JSON) that a person can copy back by hand.
live_t2 submits live_auto to a farm node with bsub, its terminal displaying on
the desktop it was started from.
"""

import collections
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time

from xtrp import diag, platform, runner
from xtrp import workloads as workloads_mod
from xtrp import display as _display
from xtrp import xlat
from xtrp.metrics import DamageWatch, proc_cpu_s, summarize
from xtrp.model import Build, RunKey

# Typing first (the user's own case, tmux, right after the shell), then output.
AUTO_WORKLOADS = ("shell-echo", "tmux-type-load", "tmux-type", "tmux-pane-switch", "nvim-type",
                  "bulk-ascii", "sgr-color", "unicode", "box-drawing", "compile-log", "fullscreen-redraw",
                  "nvim-scroll", "tmux-bulk-split")
# A terminal from a separate software tree may need these; passed through to it when set.
_PASS_ENV = ("XAUTHORITY", "LD_LIBRARY_PATH", "XDG_DATA_DIRS", "GSETTINGS_SCHEMA_DIR", "GIO_MODULE_DIR",
             "GDK_PIXBUF_MODULE_FILE", "GTK_PATH", "GTK_EXE_PREFIX", "GTK_DATA_PREFIX", "FONTCONFIG_FILE",
             "FONTCONFIG_PATH")
_EXTS = ("MIT-SHM", "RENDER", "Composite", "DAMAGE", "XTEST", "GLX", "DRI3", "Present", "VNC-EXTENSION",
         "TIGERVNC")
_LIB_RE = (("vte", 0, re.compile(r"libvte-2\.91\.so\.0\.(\d+)\.(\d+)")),
           ("gtk", 3, re.compile(r"libgtk-3\.so\.0\.(\d+)\.(\d+)")))
_LIB_PATH_RE = {"vte": re.compile(r"(/\S*libvte-2\.91\.so\S*)"), "gtk": re.compile(r"(/\S*libgtk-3\.so\S*)")}
_VERSION_PROBE = ("import ctypes, sys\n"
                  "lib = ctypes.CDLL(sys.argv[1])\n"
                  "print('.'.join(str(getattr(lib, '%s_get_%s_version' % (sys.argv[2], p))())"
                  " for p in ('major', 'minor', 'micro')))\n")
LIVE_SIZE, LIVE_FONT = "large", "dejavu"
DEFAULT_OUT_DIR = os.path.join(os.path.expanduser("~"), "xtrp-results")
_PASTE_START = '{"xtrp":'

_SERVER_COMMS = ("Xvnc", "Xorg", "Xvfb", "nxagent")


def live_latency(display, window=None, pick=False, samples=40):
    """Keypress-to-damage latency on `window` (default: this terminal, $WINDOWID); requires focus."""
    if pick:
        window = xlat.run_json(["pick"], display, 120.0)[0]["window"]
    if window is None:
        if not os.environ.get("WINDOWID"):
            raise RuntimeError("no --window/--pick and $WINDOWID is not set")
        window = int(os.environ["WINDOWID"])
    samples += samples % 2              # equal numbers of 'a' and BackSpace: no net input
    detail = xlat.latency(display, window, samples, require_focus=True, detail=True)
    raw = [d["ms"] for d in detail]
    # Keys followed by a separate later paint (e.g. a blinking cursor shown again before the echo):
    # their first damage may not be the echo, so their latency may be understated.
    multi = sum(1 for d in detail if d["paints"] > 1)
    return {"window": window, "latency_ms": summarize(raw), "raw": raw, "multi_paint": multi}


def live_startup(display, samples=5, env=None, launcher=("xfce4-terminal",)):
    """Launch a terminal on `display` `samples` times and time each until its window is mapped, then
    close it again. Nothing is typed into it. `env` defaults to the caller's own environment, so the
    terminal starts the way it does for the user (their settings, their session bus)."""
    env = dict(os.environ if env is None else env)
    env["DISPLAY"] = display
    raw = []
    for i in range(samples):
        title = "xtrp-startup-%d-%d" % (os.getpid(), i)
        argv = list(launcher) + ["--disable-server", "--title", title, "-x", "sleep", "60"]
        t0 = time.monotonic()
        proc = _display.spawn(argv, env, os.devnull)
        try:
            _, t_win = xlat.wait_window(display, title, timeout_ms=30000)
            raw.append((t_win - t0) * 1000.0)
        finally:
            _display.stop_group(proc)
        time.sleep(0.3)
    return {"startup_ms": summarize(raw), "raw": raw}


def _cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return f.read().decode("utf-8", "replace").split("\0")
    except OSError:
        return []


def xserver_pid(display):
    """pid of the local X server for `display` (Xvnc, Xorg, Xvfb, nxagent, etx*), or None. A TCP
    display naming this machine (DISPLAY=<this host>:1) is looked up too."""
    if not diag.display_is_local(display):
        return None
    number = display.rsplit(":", 1)[1].split(".")[0]
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % name) as f:
                comm = f.read().strip()
        except OSError:
            continue
        if comm in _SERVER_COMMS or comm.startswith("etx"):
            if ":" + number in _cmdline(int(name)):
                found.append(int(name))
    if len(found) > 1:      # e.g. a container's server with the same number: keep the ones on our network
        found = [pid for pid in found if _same_net_ns(pid)]
    return found[0] if len(found) == 1 else None


def _same_net_ns(pid):
    try:
        return os.readlink("/proc/%d/ns/net" % pid) == os.readlink("/proc/self/ns/net")
    except OSError:
        return False


def live_watch(display, window, seconds):
    """Damage on `window` (and the X server's CPU, when it is local) while the user drives it."""
    pid = xserver_pid(display)
    cpu0 = proc_cpu_s(pid) if pid else None
    dw = DamageWatch(display, window).start()
    try:
        time.sleep(seconds)
    finally:
        st = dw.stop()
    return {"damage_events": st["events"], "damage_area_px": st["area_px"],
            "xserver_cpu_s": (proc_cpu_s(pid) - cpu0) if pid else None}


# --------------------------------------------------------------------------- live auto / t2


def _comm(pid):
    try:
        with open("/proc/%d/comm" % pid) as f:
            return f.read().strip()
    except (OSError, TypeError):
        return None


def scenario_label(display, info, server_comm=None, session=None, local=False, lsf=False):
    """"T1|T2 <desktop> <remote tool>" from what is visible. T2 inside an `lsf` job, or when $DISPLAY
    is TCP and its server is not `local` (running on this machine); then only the X server itself is
    consulted (the session variables would be the node's)."""
    info = info or {}
    t2 = lsf or (diag.display_transport(display) == "tcp" and not local)
    wm = (info.get("wm_name") or "").lower()
    cur = "" if t2 else " ".join((session or {}).get(k) or "" for k in ("XDG_CURRENT_DESKTOP",
                                                                         "DESKTOP_SESSION")).lower()
    if "mate" in cur or "marco" in wm or "metacity" in wm:
        desktop = "MATE"
    elif "classic" in cur:
        desktop = "GNOME-Classic"
    elif "xfce" in cur or "xfwm" in wm:
        desktop = "XFCE"
    elif "gnome" in cur or "gnome" in wm or "mutter" in wm:
        desktop = "GNOME"
    else:
        desktop = (info.get("wm_name") or "no-WM").replace(" ", "-")
    comm = server_comm or ""
    vendor = (info.get("vendor") or "").lower()
    exts = set(info.get("extensions") or ())
    if comm.startswith("etx"):
        tool = "ETX"
    elif comm.startswith("nx"):
        tool = "NoMachine"
    elif comm == "Xvnc":
        tool = "TigerVNC"
    elif "nomachine" in vendor:
        tool = "NoMachine"
    elif "opentext" in vendor or "exceed" in vendor:
        tool = "ETX"
    elif exts & {"VNC-EXTENSION", "TIGERVNC"}:
        tool = "TigerVNC"
    else:
        tool = comm or "X"
    return "%s %s %s" % ("T2" if t2 else "T1", desktop, tool)


def detect_label(display):
    pid = xserver_pid(display)
    return scenario_label(display, xlat.info(display), _comm(pid), os.environ, local=pid is not None,
                          lsf=lsf_context(os.environ) is not None)


def lsf_context(environ):
    """The LSF job this runs in, from its variables ({"queue", "sub_host", "interactive"}), or None."""
    if not environ.get("LSB_JOBID"):
        return None
    return collections.OrderedDict([("queue", environ.get("LSB_QUEUE")), ("sub_host", environ.get("LSB_SUB_HOST")),
                                    ("interactive", environ.get("LSB_INTERACTIVE") == "Y")])


def make_label(scenario, term, vte, host, note=None):
    """The label every result carries: "<scenario> term-<version> vte-<version> <host>[ <note>]"."""
    m = re.search(r"\d+\.\d+(?:\.\d+)?", term or "")
    parts = [scenario, "term-" + (m.group(0) if m else "unknown"), "vte-" + (vte or "unknown"), host]
    return " ".join(parts + ([note] if note else []))


def live_build():
    """The terminal under test: $XTRP_TERMINAL, else xfce4-terminal from PATH. It runs with a private
    HOME, so it is handed the user's XAUTHORITY and any library/data paths it may need."""
    exe = os.environ.get("XTRP_TERMINAL") or platform.tool("xfce4-terminal") or "xfce4-terminal"
    env = {k: os.environ[k] for k in _PASS_ENV if os.environ.get(k)}
    if "XAUTHORITY" not in env:
        default = os.path.join(os.path.expanduser("~"), ".Xauthority")
        if os.path.exists(default):
            env["XAUTHORITY"] = default
    return Build("live", exe, env)


def _term_version(build, display):
    env = dict(platform.plain_env())
    env.update(build.env)
    env.update(DISPLAY=display, DBUS_SESSION_BUS_ADDRESS="disabled:")
    try:
        r = subprocess.run([build.exec_path, "--version"], env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, universal_newlines=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = r.stdout.strip().splitlines()
    return lines[0] if lines else None


def _ask_lib_version(path, prefix, environ):
    """"<major>.<minor>.<micro>" from <prefix>_get_*_version() in the library file at `path`, loaded
    in a separate python with the terminal's own environment (its library paths), else None."""
    try:
        r = subprocess.run([sys.executable, "-I", "-c", _VERSION_PROBE, path, prefix], env=environ,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True,
                           timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    v = r.stdout.strip()
    return v if r.returncode == 0 and re.match(r"^\d+\.\d+\.\d+$", v) else None


def versions_from_maps(maps, environ=None):
    """{"vte": "0.52.4", "gtk": "3.22.30"} from a /proc/<pid>/maps text, asked of the mapped libraries
    themselves: a file name can mislead (GTK's carries its interface age, not its micro version) or
    say nothing (a shared install's flat copy, libvte-2.91.so.0). From the file name only when the
    library cannot be asked."""
    env = environ if environ is not None else dict(os.environ)
    out = {}
    for name, major, rx in _LIB_RE:
        m = _LIB_PATH_RE[name].search(maps)
        v = m and _ask_lib_version(m.group(1), name, env)
        if not v:
            m = rx.search(maps)
            v = m and "%d.%d.%s" % (major, int(m.group(1)) // 100, m.group(2))
        if v:
            out[name] = v
    return out


def lib_versions(pid):
    """{"vte": "0.52.4", "gtk": "3.22.30"} as mapped by the running terminal `pid`."""
    try:
        with open("/proc/%d/maps" % pid) as f:
            maps = f.read()
    except OSError:
        return {}
    try:
        with open("/proc/%d/environ" % pid, "rb") as f:
            pairs = [kv.split(b"=", 1) for kv in f.read().split(b"\0") if b"=" in kv]
        environ = {k.decode("utf-8", "replace"): v.decode("utf-8", "replace") for k, v in pairs}
    except OSError:
        environ = None
    return versions_from_maps(maps, environ)


def tool_versions():
    """{"tmux": "tmux 3.3a", "nvim": "NVIM v0.9.5"}: the first line each prints, or None."""
    out = {}
    probes = {"tmux": workloads_mod.tmux_argv("xtrp-version", "-V"),
              "nvim": [platform.tool("nvim") or "nvim", "--version"]}
    for name, argv in sorted(probes.items()):
        try:
            r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               universal_newlines=True, timeout=10)
            lines = r.stdout.strip().splitlines() if r.returncode == 0 else []
        except (OSError, subprocess.TimeoutExpired):
            lines = []
        out[name] = lines[0] if lines else None
    return out


def _r(v, nd):
    if v is None:
        return None
    return int(round(v)) if nd == 0 else round(v, nd)


def env_summary(d):
    """The few diag fields worth a paste."""
    x = d.get("xlat_info") or {}
    e = collections.OrderedDict()
    if "error" in x:
        e["x_error"] = str(x["error"])[:200]
    e["vendor"] = x.get("vendor")
    e["release"] = x.get("release")
    e["wm"] = x.get("wm_name")
    e["cm"] = x.get("cm_owner")
    if x.get("width"):
        e["screen"] = "%dx%dx%d" % (x["width"], x["height"], x.get("depth", 0))
    e["rtt_us"] = _r(x.get("rtt_us_median"), 0)
    e["transport"] = d.get("display_transport")
    exts = set(x.get("extensions") or ())
    e["ext"] = " ".join(n for n in _EXTS if n in exts)
    e["n_ext"] = len(exts)
    e["pkgs"] = [v for v in (d.get("packages") or {}).values() if v]
    e["fonts"] = [v for v in (d.get("fonts") or {}).values() if v]
    aa = collections.OrderedDict()
    for label, vals in (d.get("font_rendering") or {}).items():
        got = [v for v in vals.values() if v]
        if got:
            aa[label] = " ".join(got)
    e["aa"] = aa
    if d.get("xft"):
        e["xft"] = d["xft"]
    e["desktop"] = (d.get("session") or {}).get("XDG_CURRENT_DESKTOP")
    cpu = d.get("cpu") or {}
    e["cpu"] = [cpu.get("nproc"), cpu.get("model")]
    return e


def summarize_records(recs):
    """One workload's records as a short dict: lat [median, p10, p90] ms over all keys, n keys, mp keys
    that painted twice, mbs MB/s, t total s, fr frames, st startup ms, tcpu/xcpu s, dmg [events, Mpx],
    dt a drain timeout, err the first error. Scalars are medians across iterations."""
    s = collections.OrderedDict()
    ok = [r["metrics"] for r in recs if not r["flags"]["errors"]]
    if ok:
        if any("latency_ms" in m for m in ok):
            lats = [v for m in ok for v in m.get("latency_ms", ())]
            st = summarize(lats)
            s["lat"] = [_r(st["median"], 1), _r(st["p10"], 1), _r(st["p90"], 1)]
            s["n"] = st["n"]
            missed = sum(1 for v in lats if v is None)
            if missed:
                s["miss"] = missed
            if any("latency_multi_paint" in m for m in ok):
                s["mp"] = sum(m.get("latency_multi_paint", 0) for m in ok)
        for key, short, nd in (("throughput_mb_s", "mbs", 1), ("total_s", "t", 2), ("frames", "fr", 0),
                               ("startup_ms", "st", 0), ("term_cpu_s", "tcpu", 3), ("xserver_cpu_s", "xcpu", 3)):
            vals = [m[key] for m in ok if m.get(key) is not None]
            if vals:
                s[short] = _r(summarize(vals)["median"], nd)
        if any("damage_events" in m for m in ok):
            s["dmg"] = [_r(summarize([m["damage_events"] for m in ok])["median"], 0),
                        _r(summarize([m["damage_area_px"] for m in ok])["median"] / 1e6, 2)]
    if any(r["flags"].get("drain_timeout") for r in recs):
        s["dt"] = 1
    errors = [e for r in recs for e in r["flags"]["errors"]]
    if errors:
        s["err"] = errors[0][:300]
    return s


def _brief(s):
    if "err" in s:
        return "error: " + s["err"][:150]
    if "lat" in s:
        return "%s ms keypress to screen (median)" % s["lat"][0]
    if "mbs" in s:
        return "%s MB/s" % s["mbs"]
    if "t" in s:
        return "%s s" % s["t"]
    return "done"


def render(summary):
    """The paste: compact JSON, one workload per line. ASCII only, so it survives any clipboard."""
    sep = (",", ":")
    parts = []
    for k, v in summary.items():
        if k == "w" and v:
            rows = ",\n".join("%s:%s" % (json.dumps(n), json.dumps(w, separators=sep)) for n, w in v.items())
            parts.append('"w":{\n%s}' % rows)
        else:
            parts.append("%s:%s" % (json.dumps(k), json.dumps(v, separators=sep)))
    return "{" + ",\n".join(parts) + "}\n"


def extract_paste(output):
    """The first paste in `output` (e.g. bsub's, after its scheduler messages) as a dict, or None."""
    i = output.find(_PASTE_START)
    while i != -1:
        try:
            return json.JSONDecoder().raw_decode(output, i)[0]
        except ValueError:
            i = output.find(_PASTE_START, i + 1)
    return None


def _save(summary, out_dir):
    text = render(summary)
    out_dir = out_dir or DEFAULT_OUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", summary.get("label") or "").strip("-") or "run"
    path = os.path.join(out_dir, "%s-%s.json" % (time.strftime("%Y%m%d-%H%M%S"), slug))
    with open(path, "w") as f:
        f.write(text)
    return text, path


def pack_results(out_dir=None):
    """Every saved result (out_dir/*.json, not the farm node's own copies) in one archive next to
    out_dir, e.g. ~/xtrp-results.tar.gz, for sending back as a single file. No owner names inside.
    Returns (archive path, number of results, archive bytes), or (None, 0, 0) if there are none."""
    import tarfile
    out_dir = os.path.abspath(out_dir or DEFAULT_OUT_DIR)
    try:
        names = sorted(n for n in os.listdir(out_dir)
                       if n.endswith(".json") and os.path.isfile(os.path.join(out_dir, n)))
    except OSError:
        names = []
    if not names:
        return None, 0, 0

    def anonymous(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = 0o644
        return info

    path = out_dir + ".tar.gz"
    tmp = path + ".tmp"
    with tarfile.open(tmp, "w:gz") as tar:
        for n in names:
            tar.add(os.path.join(out_dir, n), arcname="xtrp-results/" + n, filter=anonymous)
    os.rename(tmp, path)
    return path, len(names), os.path.getsize(path)


class _LiveServer(object):
    """What runner.run_one needs of an X server: its display and (when local) its pid."""

    def __init__(self, display):
        self.display = display
        self.pid = xserver_pid(display)


def live_auto(display, scenario=None, note=None, workloads=AUTO_WORKLOADS, iterations=1, n_bytes=None,
              startup_samples=5, startup_env=None, out_dir=None, progress=None):
    """Diag, terminal startup, then every workload in a new maximised terminal window, focus-guarded.
    Returns (summary dict, paste text, path the paste was saved to). Ctrl-C keeps what was measured.
    The label is made here (make_label); `scenario` overrides the detected one, `note` is appended."""
    say = progress or (lambda msg: None)
    info = xlat.info(display)
    xs = _LiveServer(display)
    build = live_build()
    scenario = scenario or detect_label(display)
    host = socket.gethostname()
    lsf = lsf_context(os.environ)
    # host, display and the LSF job are kept as they are (the scrubber would hide them): runs get
    # scattered over hosts and displays, and this is how they are told apart.
    summary = collections.OrderedDict([("xtrp", 1), ("label", scenario), ("host", host), ("display", display)]
                                      + ([("lsf", lsf)] if lsf else [])
                                      + [("when", time.strftime("%Y-%m-%d %H:%M"))])
    env = env_summary(diag.collect(display))
    env["term"] = _term_version(build, display)
    env["term_exe"] = build.exec_path
    env.update(tool_versions())
    summary["env"] = env
    if startup_samples:
        say("startup: opening and closing a terminal window %d times" % startup_samples)
        st = live_startup(display, samples=startup_samples, env=startup_env, launcher=[build.exec_path])
        summary["startup_ms"] = [_r(st["startup_ms"][k], 0) for k in ("median", "p10", "p90")]
    skipped = [w for w in workloads if workloads_mod.missing_tool(w)]
    todo = [w for w in workloads if w not in skipped]
    summary["skipped"] = skipped
    rc = runner._Context(len(todo) * iterations)
    libs = {}

    def observe(term):
        if not libs:
            libs.update(lib_versions(term.pid) or {"vte": None})

    recs = collections.OrderedDict((w, []) for w in todo)
    try:
        n = 0
        for it in range(iterations):
            for w in todo:
                n += 1
                key = RunKey(build.name, "live", info.get("wm_name"), None, None, LIVE_SIZE, LIVE_FONT,
                             "default", w)
                rec = runner.run_one(key, it, n_bytes, {build.name: build}, xs, info, None, None, rc,
                                     live=True, observe=observe)
                recs[w].append(rec)
                g = rec.get("geometry")
                if g and "geo" not in summary:
                    summary["geo"] = list(g["window_px"]) + list(g["cells"] or [])
                say("[%d/%d] %s: %s" % (n, rc.total, w, _brief(summarize_records([rec]))))
    except KeyboardInterrupt:
        summary["interrupted"] = True
        say("interrupted: keeping what was measured")
    env["vte"], env["gtk"] = libs.get("vte"), libs.get("gtk")
    summary["w"] = collections.OrderedDict((w, summarize_records(r)) for w, r in recs.items() if r)
    context = {"label": make_label(scenario, env["term"], env["vte"], host, note), "host": host,
               "display": display}
    if lsf:
        context["lsf"] = lsf
    summary = diag.scrub(summary, keys=False)
    summary.update(context)
    text, path = _save(summary, out_dir)
    return summary, text, path


def live_t2(display, scenario=None, note=None, workloads=None, iterations=1, n_bytes=None, startup_samples=5,
            out_dir=None, progress=None):
    """T2 from the desktop: bsub `live auto` onto a farm node, its terminal displaying here.

    $XTRP_BSUB_ARGS: the user's bsub options (-I is added unless an -I* option is there);
    $XTRP_FARM_TERMINAL: the terminal to run on the node; $XTRP_T2_DISPLAY: the DISPLAY the node
    uses (default <this host>:<display number>); $XTRP_BSUB: the submit command (default bsub).
    The node must see this bundle (and out_dir) at the same paths, as on a shared home."""
    say = progress or (lambda msg: None)
    if scenario is None:
        scenario = "T2" + detect_label(display)[2:]     # the desktop session's view; the node adds its own
    out_dir = os.path.abspath(out_dir or DEFAULT_OUT_DIR)
    node_display = os.environ.get("XTRP_T2_DISPLAY") or "%s:%s" % (socket.gethostname(),
                                                                   display.rsplit(":", 1)[-1])
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the bundle (or bench/)
    assigns = ["DISPLAY=" + node_display]
    if os.environ.get("XTRP_FARM_TERMINAL"):
        assigns.append("XTRP_TERMINAL=" + os.environ["XTRP_FARM_TERMINAL"])
    run = os.path.join(root, "run")
    if os.path.exists(run):
        cmd = [run]
    else:
        assigns.append("PYTHONPATH=" + root)
        cmd = [sys.executable, "-m", "xtrp"]
    cmd += ["live", "auto", "--now", "--scenario", scenario, "--out-dir", os.path.join(out_dir, "farm-side"),
            "--startup-samples", str(startup_samples), "--iterations", str(iterations)]
    if note:
        cmd += ["--label", note]
    if n_bytes:
        cmd += ["--bytes", str(n_bytes)]
    for w in workloads or ():
        cmd += ["--workload", w]
    bsub_args = shlex.split(os.environ.get("XTRP_BSUB_ARGS", ""))
    if not any(a.startswith("-I") for a in bsub_args):
        bsub_args.append("-I")
    argv = [os.environ.get("XTRP_BSUB") or "bsub"] + bsub_args + ["env"] + assigns + cmd
    say("submitting the farm side with bsub (its progress follows)")
    r = subprocess.run(argv, stdout=subprocess.PIPE, universal_newlines=True)
    paste = extract_paste(r.stdout)
    if paste is None:
        sys.stderr.write(r.stdout)
        raise RuntimeError("the farm side returned no results (bsub exit status %d); its output is above"
                           % r.returncode)
    context = {k: paste[k] for k in ("label", "host", "display", "lsf") if k in paste}  # the node's, as recorded
    summary = diag.scrub(paste, keys=False)
    summary.update(context)
    text, path = _save(summary, out_dir)
    return summary, text, path
