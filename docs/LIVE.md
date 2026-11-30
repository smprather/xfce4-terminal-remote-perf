# Running xtrp on a real VM

One command per scenario. It needs no root and no installs, only the system
Python 3 (EL8's `platform-python` is enough). Everything comes from a clone of
this repository; `git pull` updates it, and the command unpacks the new version
by itself.

## Hosts without git

Only two files are needed, side by side in one directory: `dist/xtrp-live`
and `dist/xtrp-live.tar.gz`. Copy both from a clone (or download both from
GitHub) and run the launcher with `sh`, which works even if the copy lost the
executable bit:

```sh
sh <dir>/xtrp-live
```

Wherever this document says `<clone>/dist/xtrp-live`, use `sh <dir>/xtrp-live`.
To test an xfce4-terminal that is not on your PATH, set `XTRP_TERMINAL` (see
below).

## T1: the terminal runs on the remote-desktop VM

In a terminal inside your desktop session (TigerVNC, NoMachine, or ETX):

```sh
<clone>/dist/xtrp-live
```

It first prints the scenario it detected, such as `T1 MATE TigerVNC`. If that
is wrong, press Ctrl-C during the 5 s countdown and run it again with
`--label "T1 MATE TigerVNC"`. Then keep your hands off the keyboard and mouse
for about two minutes.

Please do this once in each desktop session you use (GNOME Classic, MATE,
XFCE) on each remote-desktop system you use (TigerVNC, NoMachine, ETX).

If the desktop host has its own xfce4-terminal but the farm nodes use a
different one, run T1 a second time with `XTRP_TERMINAL` set to the farm's
terminal and `--label` ending in `farm-terminal`. That separates what the
terminal build costs from what the farm hop costs.

## T2: the terminal runs on a farm node, displaying on the VM

Set these once, for example in your shell startup file:

```sh
export XTRP_BSUB_ARGS='<your usual bsub options>'   # -I is added unless you give -I or -Is
export XTRP_FARM_TERMINAL=<path to xfce4-terminal on the farm nodes>
# export XTRP_T2_DISPLAY=<host>:<n>                 # only if <this host>:<n> is wrong
```

Then, in a terminal inside the VM's desktop session:

```sh
<clone>/dist/xtrp-live t2
```

It submits the measuring side with bsub and waits for it. The farm node must
see your home directory and the clone at the same paths. The terminal there
opens its windows on this desktop, so keep your hands off as for T1. One T2 run
is enough.

## What it does to your desktop

- Opens a maximised xfce4-terminal window for each test (13 tests, plus 5
  quick launch-time checks) and closes it again. The windows run test programs
  (bash with no startup files, tmux on a private socket, nvim, output
  generators), never your own shell.
- Types only `a` and BackSpace, only into a window it opened, and only while
  that window has keyboard focus, which it checks before every key. If focus is
  elsewhere, that test stops, nothing is typed, and the results say so. It
  never types Return and never moves the mouse pointer.
- Those windows use fixed settings (DejaVu Sans Mono 12, no cursor blinking)
  from a private settings directory, so your own terminal settings are never
  touched and runs compare with each other. The launch-time checks use your
  normal settings.
- If nvim or tmux is not installed, the tests that need it are skipped and
  listed under `skipped`.

`XTRP_TERMINAL=<path>` makes it test a different xfce4-terminal than the one
on your PATH (for T2, that is what `XTRP_FARM_TERMINAL` sets on the node).

## What to send back

Each run saves its results to `~/xtrp-results/<time>-<label>.json` (about
2-3 KB, label inside) and then refreshes `~/xtrp-results.tar.gz`, one archive
of every result saved so far (half a dozen runs come to roughly 5 KB). Send
that one file back. To leave a run out (a wrong label, an aborted run), delete
its `.json` and rebuild the archive with `<clone>/dist/xtrp-live pack`.

Host names, user names, IP addresses, and site paths are replaced with
`<host>`, `<user>`, `<ip>`, and `<path>`, and the archive records no file
owner, but read the results before sending them anywhere.

## Other commands

`<clone>/dist/xtrp-live diag` and `<clone>/dist/xtrp-live live latency`,
`live startup`, and `live watch` still work for one-off checks; `--help` on
any of them lists its options.
