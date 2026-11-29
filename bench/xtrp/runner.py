"""Matrix runner: presets, one measured run per (RunKey, iteration), schema-1 records.

One X server + WM (+ RFB client, + X11 proxy) is set up per group of runs
sharing (display_kind, wm, vnc_encoding, rtt_ms) and reused; every run gets a
fresh terminal. Workload-phase metrics (damage, CPU, VNC and X11 traffic) are
counted only after startup has settled; throughput payloads wait on a go file
until then. startup_ms and startup_x11_replies cover the launch. Cleanup is an ExitStack per group and per run, and SIGTERM is
turned into KeyboardInterrupt, so every resource stops on any exit path.
"""

import collections
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from xtrp import platform, workloads, xlat
from xtrp.display import WM_NAMES, WindowManager, XServer
from xtrp.metrics import DamageWatch, proc_cpu_s
from xtrp.model import SCHEMA, RunKey, load_builds, write_record
from xtrp.rfb import RfbClient
from xtrp.terminal import Terminal
from xtrp.x11proxy import X11Proxy

MIB = 1 << 20
ALL_WORKLOADS = list(workloads.WORKLOADS)
LATENCY_SAMPLES = 40
E2E_SAMPLES = 20
KEY_INTERVAL_MS = 120
KEYSYMS = (0x61, 0xff08)            # a, BackSpace
LOAD_WARMUP_S = 0.5                 # background output runs this long before latency probes start
QUIET_MS = 300
SETTLE_CAP_S = 10.0
DRAIN_CAP_S = 10.0

PRESETS = collections.OrderedDict((
    ("smoke", [dict(displays=["xvfb"], wms=["none"], sizes=["small"], fonts=["dejavu"],
                    workloads=["shell-echo", "bulk-ascii"], iterations=1, n_bytes=5 * MIB)]),
    ("quick", [dict(displays=["xvnc"], vnc_encodings=["tight"], wms=["mutter"], sizes=["large"],
                    fonts=["caskaydia"], workloads=ALL_WORKLOADS, iterations=3)]),
    ("full", [dict(displays=["xvfb", "xvnc", "xvnc+x11remote"], rtts=[0.25], vnc_encodings=["tight", "zrle"],
                   wms=list(WM_NAMES), sizes=["large"], fonts=["caskaydia"], workloads=ALL_WORKLOADS,
                   iterations=7),
              dict(displays=["xvnc"], vnc_encodings=["tight"], wms=["mutter"], sizes=["small", "large"],
                   fonts=["caskaydia", "dejavu"], workloads=ALL_WORKLOADS, iterations=5)]),
    ("rtt-sweep", [dict(displays=["xvnc+x11remote"], vnc_encodings=["tight"], rtts=[0, 0.25, 2, 20],
                        wms=["mutter"], sizes=["large"], fonts=["caskaydia"],
                        workloads=["shell-echo", "nvim-type", "nvim-scroll", "bulk-ascii"], iterations=5)]),
))


def expand(preset, builds, iterations=None, wms=None):
    """[(RunKey, iteration, n_bytes)] for a preset name or a list of preset blocks.

    Within a block runs are iteration-major; inside an iteration every workload
    configuration runs once per build, back to back, and the build order flips
    on odd iterations (A B, B A, ...), so drift within a session cannot favour
    one build; with more than one build the iteration count is rounded up to
    even so each build goes first equally often. A key already produced by an
    earlier block is not repeated.
    """
    blocks = PRESETS[preset] if isinstance(preset, str) else preset
    if wms:
        blocks = [dict(b, wms=list(wms)) for b in blocks]
    seen, runs = set(), []
    for block in blocks:
        configs = []
        for disp in block["displays"]:
            encodings = [None] if disp == "xvfb" else block.get("vnc_encodings", ["tight"])
            rtts = block.get("rtts", [0.25]) if disp == "xvnc+x11remote" else [None]
            for enc in encodings:
                for rtt in rtts:
                    for wm in block["wms"]:
                        for size in block["sizes"]:
                            for font in block["fonts"]:
                                for wl in block["workloads"]:
                                    configs.append((disp, wm, rtt, enc, size, font, wl))
        block_keys = set()
        n_iter = iterations or block["iterations"]
        if len(builds) > 1 and n_iter % 2:
            n_iter += 1          # balanced A-B / B-A order needs an even count
        for it in range(n_iter):
            order = list(builds) if it % 2 == 0 else list(reversed(builds))
            for disp, wm, rtt, enc, size, font, wl in configs:
                for build in order:
                    k = RunKey(build, disp, wm, rtt, enc, size, font, "default", wl)
                    if k in seen:
                        continue
                    block_keys.add(k)
                    runs.append((k, it, block.get("n_bytes")))
        seen |= block_keys
    return runs


def _short_exc(e):
    text = "%s: %s" % (type(e).__name__, e)
    return text if len(text) <= 2000 else text[:2000] + "..."


def _park_pointer(display):
    subprocess.run([platform.tool("xdotool") or "xdotool", "mousemove", "0", "0"],
                   env=platform.helper_env(display), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                   check=True, timeout=10)


def _read_status(path):
    try:
        with open(path) as f:
            return [json.loads(line) for line in f if line.strip().endswith("}")]
    except OSError:
        return []


class _Context(object):
    """Per-preset constants that go into every record."""

    def __init__(self, total):
        self.total = total
        self.done = 0
        self.platform = {"tag": platform.platform_tag(), "packages": platform.packages()}

    def tick(self, key, iteration):
        self.done += 1
        sys.stderr.write("run %d/%d %s %s %s rtt=%s enc=%s %s %s %s it=%d\n" % (
            self.done, self.total, key.build, key.display_kind, key.wm, key.rtt_ms, key.vnc_encoding,
            key.size, key.font, key.workload, iteration))
        sys.stderr.flush()

    def record(self, key, iteration, metrics, flags, xlat_info, geometry=None):
        return {"schema": SCHEMA, "key": dict(key._asdict()), "iteration": iteration,
                "platform": self.platform, "host": {"xlat_info": xlat_info},
                "geometry": geometry, "metrics": metrics, "flags": flags}


def _region_px(region, geometry):
    """A (col, row, cols, rows) cell rectangle as window pixels, from the run's geometry."""
    if region is None:
        return None
    (w, h), (cols, rows) = geometry["window_px"], geometry["cells"]
    cw, ch = w / float(cols), h / float(rows)
    c0, r0, nc, nr = region
    x, y = int(c0 * cw), int(r0 * ch)
    return x, y, min(w - x, int(nc * cw) + 2), min(h - y, int(nr * ch) + 2)


def _latency_samples(xs, term, region, require_focus):
    """xlat.latency on the terminal. With `require_focus` (live runs on a real desktop) nothing is
    typed unless the terminal has keyboard focus; one refusal gets a second focus attempt."""
    for attempt in (1, 2):
        try:
            return xlat.latency(xs.display, term.window, LATENCY_SAMPLES, KEY_INTERVAL_MS, detail=True,
                                region=region, verify_pixels=region is not None, require_focus=require_focus)
        except xlat.NotFocusedError:
            if attempt == 2:
                raise
            xlat.focus(xs.display, term.window)
            time.sleep(0.5)


def _measure_latency(term, xs, rfb, metrics, wl, geometry, require_focus=False):
    region = _region_px(wl.region, geometry)
    samples = _latency_samples(xs, term, region, require_focus)
    metrics["latency_ms"] = [s["ms"] for s in samples]
    if region is None:                # pixel-checked samples need no multi-paint caveat
        metrics["latency_multi_paint"] = sum(1 for s in samples if s["paints"] > 1)
    if rfb is not None and wl.e2e:
        e2e = []
        for i in range(E2E_SAMPLES):
            t0 = time.monotonic()
            e2e.append(rfb.key_roundtrip_ms(KEYSYMS[i % 2]))
            time.sleep(max(0.0, t0 + KEY_INTERVAL_MS / 1000.0 - time.monotonic()))
        metrics["e2e_latency_ms"] = e2e


def _measure_throughput(term, dw, ctx, wl, metrics, flags):
    deadline = time.monotonic() + wl.timeout_s
    start = end = None
    while time.monotonic() < deadline:
        for ev in _read_status(ctx.status_path):
            if ev["event"] == "start" and start is None:
                start = ev
            elif ev["event"] == "end":
                end = ev
        if end is not None:
            break
        time.sleep(0.02)
    if start is None or end is None:
        raise RuntimeError("%s: no %s event within %d s" % (wl.name, "start" if start is None else "end",
                                                           wl.timeout_s))
    if not dw.wait_quiet(QUIET_MS, DRAIN_CAP_S):
        flags["drain_timeout"] = True
    last = dw.last_event_t
    elapsed = end["t"] - start["t"]
    drain = max(0.0, (last if last is not None else end["t"]) - end["t"])
    metrics["elapsed_s"] = elapsed
    metrics["drain_s"] = drain
    metrics["total_s"] = elapsed + drain
    if end.get("bytes"):
        metrics["throughput_mb_s"] = end["bytes"] / 1e6 / max(elapsed + drain, 1e-9)
    if end.get("frames") is not None:
        metrics["frames"] = end["frames"]


def _cpu_s(pid):
    """proc_cpu_s(pid), or None when there is no pid (a remote X server) or it cannot be read."""
    if not pid:
        return None
    try:
        return proc_cpu_s(pid)
    except OSError:
        return None


def run_one(key, iteration, n_bytes, registry, xs, xlat_info, rfb, proxy, rc, live=False, observe=None):
    """One measured run; always returns a record (errors go to flags.errors).

    `live`: on a user's real desktop. Keys are typed only while the terminal has focus, the
    pointer is left alone, and `xs.pid` may be None (X server on another host). `observe(term)` is
    called once the terminal is up."""
    metrics = {}
    flags = {"drain_timeout": False, "errors": []}
    geometry = None
    wl = workloads.WORKLOADS[key.workload]
    try:
        with contextlib.ExitStack() as stack:
            workdir = tempfile.mkdtemp(prefix="xtrp-run-")
            stack.callback(shutil.rmtree, workdir, True)
            ctx = workloads.WorkloadCtx(os.path.join(workdir, "status.jsonl"), workdir,
                                        sync=(key.variant == "sync"), n_bytes=n_bytes)
            stack.callback(workloads.cleanup, ctx)
            build = registry[key.build]
            if not live:
                _park_pointer(xs.display)
            if rfb is not None:
                rfb.reset_stats()
            x11_launch = proxy.stats() if proxy is not None else None
            term = Terminal(build, proxy.display if proxy is not None else xs.display, key.size, key.font,
                            wl.command(ctx), workdir, xlat_display=xs.display)
            stack.callback(term.stop)
            term.start()
            metrics["startup_ms"] = term.startup_ms
            if observe is not None:
                observe(term)
            if proxy is not None:
                metrics["startup_x11_replies"] = proxy.stats()["replies"] - x11_launch["replies"]
            dw = DamageWatch(xs.display, term.window)
            stack.callback(dw.stop)
            dw.start()
            xlat.focus(xs.display, term.window)
            # Let startup (and nvim/tmux's first screen) finish painting; throughput payloads are
            # parked on the go file meanwhile. Workload-phase metrics start from here.
            if not dw.wait_quiet(QUIET_MS, SETTLE_CAP_S):
                flags["drain_timeout"] = True
            g, cells = xlat.geometry(xs.display, term.window), term.cells()
            geometry = {"window_px": [g["width"], g["height"]], "position": [g["x"], g["y"]],
                        "cells": list(cells) if cells else None}
            if wl.load:                   # background output first; the probes run under it
                open(ctx.go_path, "w").close()
                time.sleep(LOAD_WARMUP_S)
            if rfb is not None:
                rfb.reset_stats()
            x11_0 = proxy.stats() if proxy is not None else None
            # Terminal and X server CPU share one window: from the start of the workload phase until
            # its damage has drained, so work a build moves into the drain is still counted.
            tcpu0, xcpu0 = proc_cpu_s(term.pid), _cpu_s(xs.pid)
            dw.reset()
            if wl.kind == "latency":
                _measure_latency(term, xs, rfb, metrics, wl, geometry, require_focus=live)
            else:
                open(ctx.go_path, "w").close()
                _measure_throughput(term, dw, ctx, wl, metrics, flags)
            dmg = dw.stop()
            metrics["damage_events"] = dmg["events"]
            metrics["damage_area_px"] = dmg["area_px"]
            metrics["term_cpu_s"] = proc_cpu_s(term.pid) - tcpu0
            xcpu1 = _cpu_s(xs.pid)
            if xcpu0 is not None and xcpu1 is not None:
                metrics["xserver_cpu_s"] = xcpu1 - xcpu0
            if rfb is not None:
                st = rfb.stats()
                metrics.update(vnc_bytes=st["bytes"], vnc_updates=st["updates"],
                               vnc_rects=sum(st["rects"].values()), vnc_copyrect_area=st["copyrect_area"])
            if proxy is not None:
                x11_1 = proxy.stats()
                for m in ("c2s_bytes", "s2c_bytes", "replies", "image_bytes"):
                    metrics["x11_" + m] = x11_1[m] - x11_0[m]
                metrics["x11_requests"] = sum(x11_1["requests"].values()) - sum(x11_0["requests"].values())
    except Exception as e:  # noqa: BLE001 - one broken run must not stop the matrix
        flags["errors"].append(_short_exc(e))
    return rc.record(key, iteration, metrics, flags, xlat_info, geometry)


def _run_group(gkey, runs, registry, out_dir, rc):
    display_kind, wm, encoding, rtt = gkey
    written = 0
    with contextlib.ExitStack() as stack:
        try:
            xs = stack.enter_context(XServer("xvfb" if display_kind == "xvfb" else "xvnc"))
            stack.enter_context(WindowManager(wm, xs.display))
            _park_pointer(xs.display)
            info = xlat.info(xs.display)
            rfb = proxy = None
            if display_kind != "xvfb":
                rfb = RfbClient("127.0.0.1", xs.rfb_port, [encoding, "copyrect"])
                stack.callback(rfb.close)
                rfb.connect()
                rfb.start()
            if display_kind == "xvnc+x11remote":
                proxy = stack.enter_context(X11Proxy(xs.display, rtt_ms=rtt))
        except Exception as e:  # noqa: BLE001 - recorded on every run of the group
            err = "group setup failed (%s/%s): %s" % (display_kind, wm, _short_exc(e))
            for key, it, _ in runs:
                rc.tick(key, it)
                write_record(out_dir, rc.record(key, it, {}, {"drain_timeout": False, "errors": [err]}, None))
                written += 1
            return written
        for key, it, n_bytes in runs:
            rc.tick(key, it)
            write_record(out_dir, run_one(key, it, n_bytes, registry, xs, info, rfb, proxy, rc))
            written += 1
    return written


def _interrupt(signum, frame):
    raise KeyboardInterrupt("signal %d" % signum)


def run_preset(preset, builds, out_dir, iterations=None, builds_path=None, wms=None):
    """Run every (key, iteration) of `preset` (a name or a list of blocks); return records written.
    `wms` replaces every block's window-manager list (e.g. marco-comp on the host)."""
    registry = load_builds(builds_path)
    runs = expand(preset, builds, iterations, wms)
    if platform.platform_tag() == "host":
        missing = sorted({k.wm for k, _, _ in runs if not WindowManager.available(k.wm)})
        for wm in missing:
            sys.stderr.write("skipped wm %s: not installed\n" % wm)
        runs = [r for r in runs if r[0].wm not in missing]
    groups = collections.OrderedDict()
    for run in runs:
        k = run[0]
        groups.setdefault((k.display_kind, k.wm, k.vnc_encoding, k.rtt_ms), []).append(run)
    rc = _Context(len(runs))
    main = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGTERM, _interrupt) if main else None
    written = 0
    try:
        for gkey, gruns in groups.items():
            written += _run_group(gkey, gruns, registry, out_dir, rc)
    finally:
        if main:
            signal.signal(signal.SIGTERM, previous)
    return written
