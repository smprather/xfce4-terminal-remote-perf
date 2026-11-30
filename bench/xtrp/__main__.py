"""xtrp command line: python3 -m xtrp <command> ..."""

import argparse
import os
import socket
import sys
import time


def _cmd_workload(args):
    from xtrp import workloads
    workloads.run_payload(args.name, args.status, n_bytes=args.bytes, lines=args.lines, seconds=args.seconds,
                          cols=args.cols, rows=args.rows, steps=args.steps, exit_after=args.exit, go=args.go,
                          modes=[int(m) for m in args.modes.split(",") if m])
    return 0


def _cmd_run(args):
    from xtrp import runner
    try:
        n = runner.run_preset(args.preset, args.build, args.out, iterations=args.iterations,
                              builds_path=args.builds, wms=args.wm)
    except KeyboardInterrupt:
        sys.stderr.write("interrupted; everything started has been stopped\n")
        return 130
    sys.stderr.write("wrote %d records to %s\n" % (n, args.out))
    return 0


def _cmd_artifacts(args):
    from xtrp import artifacts
    status = 0
    for path in args.files:
        problems = artifacts.check(path, runpath=args.runpath, private_needed=tuple(args.private))
        for p in problems:
            print("%s: %s" % (path, p))
        if problems:
            status = 1
        else:
            print("%s: ok" % path)
    return status


def _cmd_report(args):
    from xtrp import report
    from xtrp.model import load_records
    sides = {}
    for label, path, build in (("base", args.base, args.base_build), ("cand", args.cand, args.cand_build)):
        recs = load_records(path) if os.path.isdir(path) else []
        if not recs:
            sys.stderr.write("no records in %s\n" % path)
            return 2
        if build is not None:
            recs = [r for r in recs if r["key"]["build"] == build]
            if not recs:
                sys.stderr.write("no records for build %s in %s\n" % (build, path))
                return 2
        builds = sorted({r["key"]["build"] for r in recs})
        if len(builds) > 1:
            sys.stderr.write("%s holds several builds (%s); pick one with --%s-build\n"
                             % (path, ", ".join(builds), label))
            return 2
        sides[label] = recs
    base, cand = sides["base"], sides["cand"]
    try:
        rows = report.compare(base, cand, threshold_pct=args.threshold, cross_platform=args.cross_platform)
    except report.PlatformMismatch as e:
        sys.stderr.write("%s\n" % e)
        return 2
    md = report.render_markdown(rows, cross_platform=args.cross_platform,
                                preamble=[report.flag_summary("base", base) + "  ",
                                          report.flag_summary("cand", cand)])
    data = md.encode("utf-8")          # independent of the locale (Python 3.6 under LANG=C)
    if args.out:
        with open(args.out, "wb") as f:
            f.write(data)
    else:
        sys.stdout.flush()
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    return 1 if any(r["regression"] for r in rows) else 0


def _emit_json(obj):
    import json
    sys.stdout.flush()
    sys.stdout.buffer.write((json.dumps(obj, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def _cmd_diag(args):
    import json
    from xtrp import diag
    d = diag.collect()
    if args.out:
        with open(args.out, "wb") as f:
            f.write((json.dumps(d, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    else:
        _emit_json(d)
    return 0


def _countdown(seconds):
    for n in range(seconds, 0, -1):
        sys.stderr.write("  %d...\n" % n)
        sys.stderr.flush()
        time.sleep(1)


_AUTO_S_PER_WORKLOAD = 8       # rough (55 s for all 13 in the el8 container); the "about N minutes" line only


def _cmd_live_auto(args):
    from xtrp import live
    display = os.environ.get("DISPLAY", "")
    if not display:
        sys.stderr.write("DISPLAY is not set: run this inside your desktop session\n")
        return 2
    workloads = args.workload or list(live.AUTO_WORKLOADS)
    scenario = args.scenario or live.detect_label(display)
    if args.what == "t2" and not args.scenario:
        scenario = "T2" + scenario[2:]
    minutes = max(1, int(round((len(workloads) * args.iterations * _AUTO_S_PER_WORKLOAD + 30) / 60.0)))
    say = lambda msg: (sys.stderr.write(msg + "\n"), sys.stderr.flush())
    if args.what == "t2":
        say("Measuring: %s. The terminal runs on a farm node (bsub) and opens its windows on DISPLAY=%s."
            % (scenario, display))
    else:
        say("Measuring: %s on %s, DISPLAY=%s" % (scenario, socket.gethostname(), display))
    say("For about %d minute%s terminal windows will open, run tests, and close. Keep your hands off\n"
        "the keyboard and mouse. Keys ('a' and BackSpace only) go only to windows this opened."
        % (minutes, "" if minutes == 1 else "s"))
    if not args.now:
        _countdown(5)
    kw = dict(scenario=scenario, note=args.label, workloads=workloads, iterations=args.iterations, n_bytes=args.bytes,
              startup_samples=args.startup_samples, out_dir=args.out_dir, progress=say)
    try:
        if args.what == "t2":
            summary, text, path = live.live_t2(display, **kw)
        else:
            summary, text, path = live.live_auto(display, **kw)
    except RuntimeError as e:
        say("failed: %s" % e)
        return 1
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()
    errs = sorted(w for w, s in summary.get("w", {}).items() if "err" in s)
    if errs:
        say("note: %d test(s) failed (%s); their error is in the results" % (len(errs), ", ".join(errs)))
    say("Saved to %s (%d bytes)." % (path, len(text.encode("utf-8"))))
    _say_pack(live.pack_results(args.out_dir), say)
    return 0


def _say_pack(packed, say):
    archive, n, size = packed
    if archive is None:
        say("no results to pack")
        return False
    say("All %d result%s so far, in one file to send back: %s (%d bytes)"
        % (n, "" if n == 1 else "s", archive, size))
    if size > 15000:
        say("note: that is large for a paste; delete runs you do not want sent, then run: dist/xtrp-live pack")
    return True


def _cmd_live_pack(args):
    from xtrp import live
    ok = _say_pack(live.pack_results(args.out_dir), lambda msg: (sys.stderr.write(msg + "\n"), sys.stderr.flush()))
    return 0 if ok else 1


def _cmd_live(args):
    from xtrp import diag, live, xlat
    display = os.environ.get("DISPLAY", "")
    if args.what == "latency":
        other = args.window is not None or args.pick
        if other:
            sys.stderr.write("In the terminal you want to measure, run `cat` and leave it there.\n"
                             "Press Enter here%s, then click into that terminal within 5 s.\n"
                             % (" (then click the terminal to pick it)" if args.pick else ""))
        else:
            sys.stderr.write("This measures the terminal you are typing in. Press Enter, then keep your hands\n"
                             "off the keyboard for about %d s. Only 'a' and BackSpace are typed.\n"
                             % (args.samples * 0.15 + 1))
        sys.stdin.readline()
        window = args.window
        if args.pick:
            window = xlat.run_json(["pick"], display, 120.0)[0]["window"]
        if other:
            _countdown(5)
        try:
            res = live.live_latency(display, window=window, samples=args.samples)
        except xlat.NotFocusedError:
            sys.stderr.write("refused: the target window does not have keyboard focus; nothing was typed\n")
            return 2
        if res["multi_paint"]:
            sys.stderr.write("note: %d of %d keys painted twice (a blinking cursor?), so their latency may be\n"
                             "understated; turn cursor blinking off in that terminal and run this again\n"
                             % (res["multi_paint"], len(res["raw"])))
    elif args.what == "startup":
        sys.stderr.write("Opening and closing a new %s window %d times (nothing is typed into it).\n"
                         % (args.exec, args.samples))
        res = live.live_startup(display, samples=args.samples, launcher=[args.exec])
    else:
        sys.stderr.write("Watching window %d for %d s: run your workload in it now.\n" % (args.window, args.seconds))
        res = live.live_watch(display, args.window, args.seconds)
    _emit_json(diag.scrub(res))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m xtrp")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("workload", help="in-terminal payload side of a workload")
    p.add_argument("name")
    p.add_argument("--status", required=True, help="status file (JSON lines) to append to")
    p.add_argument("--bytes", type=int)
    p.add_argument("--lines", type=int)
    p.add_argument("--seconds", type=float)
    p.add_argument("--cols", type=int, default=None, help="default: the terminal's own size")
    p.add_argument("--rows", type=int, default=None, help="default: the terminal's own size")
    p.add_argument("--steps", type=int)
    p.add_argument("--go", help="wait for this file to exist before starting (set by the runner)")
    p.add_argument("--exit", action="store_true", help="return after the end event (tests)")
    p.add_argument("--modes", default="", help="input-echo only: DEC private modes to set, e.g. 1003,1006,1004")
    p.set_defaults(func=_cmd_workload)

    from xtrp.runner import PRESETS
    p = sub.add_parser("run", help="run a preset matrix and write schema-1 records")
    p.add_argument("--preset", required=True, choices=list(PRESETS))
    p.add_argument("--build", action="append", required=True, help="build name from builds.json (repeatable)")
    p.add_argument("--out", required=True, help="output directory, e.g. results/raw/<stamp>")
    p.add_argument("--iterations", type=int,
                   help="override every block's iteration count (rounded up to even with several builds)")
    p.add_argument("--builds", help="alternative builds.json")
    p.add_argument("--wm", action="append", help="replace the preset's window managers (repeatable)")
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser("report", help="compare two record directories")
    p.add_argument("base")
    p.add_argument("cand")
    p.add_argument("--threshold", type=float, default=5.0, help="regression threshold in percent")
    p.add_argument("--out", help="write markdown here instead of stdout")
    p.add_argument("--base-build", help="only records of this build from BASE (interleaved runs)")
    p.add_argument("--cand-build", help="only records of this build from CAND (interleaved runs)")
    p.add_argument("--cross-platform", action="store_true",
                   help="compare records from different platforms (informational, never flags)")
    p.set_defaults(func=_cmd_report)

    p = sub.add_parser("artifacts", help="check built ELF files against EL8 (symbol floors, RUNPATH, private libs)")
    p.add_argument("files", nargs="+")
    p.add_argument("--runpath", help="the RUNPATH each file must have, e.g. '$ORIGIN/../lib64/xfce4-terminal'")
    p.add_argument("--private", action="append", default=[], metavar="SONAME",
                   help="a library each file must need and find in its RUNPATH (repeatable)")
    p.set_defaults(func=_cmd_artifacts)

    p = sub.add_parser("diag", help="scrubbed diagnostics for the display in $DISPLAY")
    p.add_argument("--out", help="write JSON here instead of stdout")
    p.set_defaults(func=_cmd_diag)

    p = sub.add_parser("live", help="measure on a real desktop (focus-guarded)")
    live_sub = p.add_subparsers(dest="what")
    q = live_sub.add_parser("latency", help="keypress latency of a focused terminal")
    g = q.add_mutually_exclusive_group()
    g.add_argument("--window", type=lambda v: int(v, 0), help="window id (default: this terminal, $WINDOWID)")
    g.add_argument("--pick", action="store_true", help="click the terminal to measure")
    q.add_argument("--samples", type=int, default=40)
    q.set_defaults(func=_cmd_live)
    q = live_sub.add_parser("startup", help="time a new terminal window from launch to mapped")
    q.add_argument("--samples", type=int, default=5)
    q.add_argument("--exec", default="xfce4-terminal", help="terminal to launch (default: from PATH)")
    q.set_defaults(func=_cmd_live)
    from xtrp.live import AUTO_WORKLOADS, DEFAULT_OUT_DIR
    for what, text in (("auto", "the whole live run in one command: diag, startup, every workload"),
                       ("t2", "the same, with the terminal on a farm node (bsub) displaying here; set "
                              "XTRP_BSUB_ARGS, XTRP_FARM_TERMINAL, optionally XTRP_T2_DISPLAY")):
        q = live_sub.add_parser(what, help=text)
        q.add_argument("--label", help="a note added to the automatic label (which already names the scenario, "
                                       "terminal, VTE and host)")
        q.add_argument("--scenario", help="override the detected scenario, e.g. \"T1 MATE TigerVNC\"")
        q.add_argument("--workload", action="append", choices=list(AUTO_WORKLOADS),
                       help="run only this workload (repeatable; default: all)")
        q.add_argument("--iterations", type=int, default=1)
        q.add_argument("--startup-samples", type=int, default=5)
        q.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
        q.add_argument("--now", action="store_true", help="skip the 5 s countdown")
        q.add_argument("--bytes", type=int, help=argparse.SUPPRESS)
        q.set_defaults(func=_cmd_live_auto)
    q = live_sub.add_parser("pack", help="put every saved result into one .tar.gz to send back")
    q.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    q.set_defaults(func=_cmd_live_pack)
    q = live_sub.add_parser("watch", help="damage and X server CPU while you drive a window")
    q.add_argument("--window", type=lambda v: int(v, 0), required=True)
    q.add_argument("--seconds", type=int, default=30)
    q.set_defaults(func=_cmd_live)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
