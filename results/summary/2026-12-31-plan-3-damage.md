# Plan 3 checkpoint: VTE 0.84 damage fix (2026-12-31)

**Builds.** `xfce-vte084` is this tree's `dist/xtrp-candidate.tar.gz` built 2026-12-30
23:45 from the Plan 3 damage fix. `alacritty-cpu` is alacritty-2d 2026.12.2
(`1f73e162`) with the CPU renderer. Both on the host's Xvnc, no WM, 1920x1080,
DejaVu Sans Mono 12, 191x56 and 192x56 cells.

**Run.** Bake-off preset, 104 records, two runs per cell, interleaved; no run errors.
Raw: `/tmp/h2h.DbI8TwRd/checkpoint-1230/` (not committed); the generated report is
`bakeoff.md` there.

## Headline

| | xfce-vte084 | alacritty-cpu |
|---|---:|---:|
| tmux-5pane-type latency, median | 1.05 ms | **0.654 ms** |
| tmux-5pane-load latency, median | 11.5 ms | **1.38 ms** |
| tmux-5pane-scroll complete, median | 2.81 ms | **1.75 ms** |
| tmux-layout-switch complete, median | 5.44 ms | **4.12 ms** |
| tmux-zoom complete, median | 24.8 ms | **10.9 ms** |
| tmux-unzoom complete, median | 34.3 ms | **8.23 ms** |
| shell-echo latency, median | **0.401 ms** | 0.460 ms |
| nvim-type latency, median | 1.48 ms | **0.887 ms** |

## Damage

Whole-run `damage_area_px`, direct Xvnc:

| workload | before Plan 3 | xfce-vte084 | alacritty-cpu |
|---|---:|---:|---:|
| shell-echo | 63.4M | **2.41M** | 0.091M |
| tmux-5pane-type | 63.0M | **2.15M** | 0.472M |
| tmux-5pane-load | 603M | 583M | **86.8M** |
| nvim-type | 124M | 120M | **0.330M** |
| tmux-5pane-scroll | — | 51.6M | **10.1M** |
| tmux-zoom | — | 162.9M | **118.4M** |
| tmux-border-drag | — | 187.8M | **163.5M** |

The quiet typing path now has row-level damage (about one row per key) instead of a
whole-widget repaint. The two remaining large rows are genuine multi-row updates:
`tmux-5pane-load` scrolls the viewport, and `nvim-type` changes the first visible row and
the status line, whose damage bounding box covers the window even though VNC bytes stay
small (6.7 kB for 60 keys in both terminals).

## Other rows (direct Xvnc)

| workload / metric | xfce-vte084 | alacritty-cpu |
|---|---:|---:|
| shell-echo X server CPU | 0.0564 s | **0.0087 s** |
| tmux-5pane-type X server CPU | 0.0524 s | **0.0119 s** |
| tmux-5pane-load X server CPU | 1.570 s | **0.836 s** |
| tmux-5pane-load terminal CPU | 0.558 s | **0.380 s** |
| tmux-5pane-load VNC bytes | 18.19 MB | **15.17 MB** |
| bulk-ascii throughput | 67.8 MB/s | **82.4 MB/s** |
| sgr-color throughput | 60.3 MB/s | **112.1 MB/s** |
| unicode throughput | 20.9 MB/s | **61.2 MB/s** |
| tmux-bulk-split throughput | **48.0 MB/s** | 43.0 MB/s |
| nvim-scroll total | 0.145 s | **0.142 s** |

## What this checkpoint proves

The Plan 2 damage regression was a VTE 0.84.2 sentinel bug, not a GTK 3.22 or xfce4-terminal
problem. Fixing it removes the whole-widget repaint from ordinary typing, and shell-echo
latency is now slightly better than alacritty-2d. It does not remove the two cases where
the application really does update many rows: scrolling output and full-screen nvim.
Those need the private back-pixmap/copy design (spec §7.5b) or a content-aware damage diff,
not a smaller invalidation rectangle.

## Pixel check

`bench/bakeoff --check-echo` on this candidate, 2026-12-31:

| build | workload | keys | seen | first damage changed nothing | wrong final screen |
|---|---|---:|---:|---:|---:|
| xfce-vte084 | tmux-5pane-type | 40 | 40 | 0 | - |
| xfce-vte084 | tmux-5pane-scroll | 40 | 40 | 0 | - |
| xfce-vte084 | tmux-layout-switch | 40 | 40 | 0 | - |
| xfce-vte084 | tmux-zoom | 20 | 20 | 0 | 0 |
| xfce-vte084 | shell-echo | 40 | 40 | 0 | - |
| xfce-vte084 | nvim-type | 40 | 40 | 0 | - |

## Frame cap

The bulk-output cap (30 fps, keystrokes exempt for 50 ms) was measured against the same
candidate with `VTE_MAX_FPS=0`:

| tmux-5pane-load | 30 fps (default) | uncapped |
|---|---:|---:|
| latency, median | 12.1 ms | 12.0 ms |
| terminal CPU | **0.434 s** | 0.556 s |
| X server CPU | **0.904 s** | 1.56 s |
| VNC bytes | **10.28 MB** | 18.04 MB |

The cap also helps the other sustained-output rows:

| direct Xvnc | 30 fps | uncapped |
|---|---:|---:|
| fullscreen-redraw damage | **250M px** | 609M px |
| fullscreen-redraw terminal CPU | **0.271 s** | 0.376 s |
| fullscreen-redraw X server CPU | **1.08 s** | 2.46 s |
| fullscreen-redraw VNC bytes | **1.93 MB** | 4.74 MB |
| nvim-scroll damage | **10.4M px** | 19.7M px |
| nvim-scroll X server CPU | **0.032 s** | 0.055 s |
| nvim-scroll VNC bytes | **0.33 MB** | 0.59 MB |
| tmux-5pane-scroll latency | **2.69 ms** | 2.86 ms |
| tmux-5pane-scroll complete, median | **2.76 ms** | 8.33 ms |
| tmux-5pane-scroll complete, p90 | 67.9 ms | **55.5 ms** |

`bulk-ascii` throughput is unchanged (68.5 against 69.1 MB/s), as are shell-echo and
tmux-5pane-type latency; nvim-type and the zoom/unzoom rows are unchanged. The
`tmux-5pane-scroll` p90 is worse with the cap, but its median is three times better; that
row is bimodal and needs several runs to judge. `--check-echo` passes with the cap on.
`VTE_MAX_FPS=0` disables it for a local display.

## Synchronized output

DEC mode 2026 (BSU/ESU) and the DCS `XDGSYNC` form are implemented. Invalidations are
accumulated while an update is open and published once at ESU; a 200 ms timer publishes
them if ESU never arrives. A `XTRP_SYNC=1` run of `shell-echo`, `nvim-type` and
`tmux-5pane-scroll` passes `--check-echo`. The default bake-off rows do not request the
mode, so their numbers are unchanged.

## Run-to-run variance

The second bake-off put `tmux-5pane-scroll` screen-complete at 18.3 ms (the first run had
2.8 ms). A five-iteration rerun of that workload alone against the same candidate gives
13.3 ms median and 57.1 ms p90, so the 2.8 ms figure was the low tail of a bimodal
measurement, not a code regression. The `tmux-5pane-scroll` row should be judged on
several runs, not on one bake-off.

The final tarball after the zero-size-clip guard is
`dist/xtrp-candidate.tar.gz`, sha256 `fb7bf31c…`.
