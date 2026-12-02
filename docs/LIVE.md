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
below). For the new build (`--candidate`, below), copy `dist/xtrp-candidate.tar.gz`
into the same directory too.

## T1: the terminal runs on the remote-desktop VM

In a terminal inside your desktop session (TigerVNC, NoMachine, or ETX):

```sh
<clone>/dist/xtrp-live
```

It first prints what it detected: the scenario (such as `T1 MATE TigerVNC`),
the host, and `DISPLAY`. Then keep your hands off the keyboard and mouse for
about two minutes. You never need to label a run: each one labels itself with
the scenario, the terminal's version, its VTE version, and the host, for
example `T1 XFCE TigerVNC term-1.0.4 vte-0.52.4 <host>`. `--label <words>` adds
a note to that, and `--scenario "T1 MATE TigerVNC"` overrides a wrong guess.

Please do this once in each desktop session you use (GNOME Classic, MATE,
XFCE) on each remote-desktop system you use (TigerVNC, NoMachine, ETX).

If the desktop host has its own xfce4-terminal but the farm nodes use a
different one, run T1 a second time with `XTRP_TERMINAL` set to the farm's
terminal. That separates what the terminal build costs from what the farm hop
costs. The results record which terminal ran (version, VTE, GTK, and path).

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

Any run inside an LSF job counts as T2 (it reads LSF's job variables) and
records the job's queue and submission host. So submitting it yourself works
too, as `bsub <options> <clone>/dist/xtrp-live`, as long as `DISPLAY` names this
desktop (`<host>:<n>`) and `XTRP_TERMINAL` points at the farm's terminal.

## The new build: `--candidate`

`dist/xtrp-candidate.tar.gz` is the build under test: xfce4-terminal 1.0.4 on
VTE 0.84.2, built for EL8 and running on EL8 and EL9 from wherever it is
unpacked. Add `--candidate` to any run to test it instead of your installed
terminal:

```sh
<clone>/dist/xtrp-live --candidate
<clone>/dist/xtrp-live t2 --candidate
```

It is unpacked into `~/.cache/xtrp-candidate`, and its labels say
`vte-0.84.2`, so runs of the two builds are told apart automatically. Please
run each scenario once without and once with `--candidate`.

To use the new build as your everyday terminal, unpack it once and start it
with `--disable-server` (without it, an already-running old xfce4-terminal
opens the window instead). `echo $VTE_VERSION` in it prints `8402`.

```sh
mkdir -p ~/opt && tar -xzf <clone>/dist/xtrp-candidate.tar.gz -C ~/opt
~/opt/xtrp-candidate/bin/xfce4-terminal --disable-server &
```

Besides the newer VTE, it has two changes of its own:

- **Ctrl+=** zooms in, as Ctrl++ does, with no Shift to hold.
- **Preferences > Appearance > Zoom font only** keeps the window's size when
  the font size changes and changes its rows and columns instead. It is off
  by default (stock xfce4-terminal keeps the rows and columns and resizes the
  window); tick it once and it stays on. It is the change upstream has as
  draft merge request !83.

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
that one file back. To leave a run out (an aborted run, say), delete
its `.json` and rebuild the archive with `<clone>/dist/xtrp-live pack`.

Run it wherever and as often as you like, then send the archive: every
result records the host it ran on and its `DISPLAY` as they are, so scattered
runs can be told apart. Everything else is scrubbed: user names, IP addresses,
site paths, and any other mention of a host name become `<user>`, `<ip>`,
`<path>`, and `<host>`, and the archive records no file owner. Read the results
before sending them anywhere.

## Other commands

`<clone>/dist/xtrp-live diag` and `<clone>/dist/xtrp-live live latency`,
`live startup`, and `live watch` still work for one-off checks; `--help` on
any of them lists its options.
