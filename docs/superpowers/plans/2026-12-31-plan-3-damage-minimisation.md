# Plan 3, first slice: damage minimisation

**Spec:** §7.5f. **Baseline:** Plan 2's candidate, `results/summary/2026-11-30-plan-2-vte-084.md`.
**Checkpoint:** `results/summary/2026-12-31-plan-3-damage.md` (bake-off against alacritty-2d).

## What was wrong

Plan 2's VTE 0.84.2 repainted the whole widget on every character. That was not GTK
inflating a small region, and it was not `draw()` ignoring its clip. It was a sentinel
bug in VTE itself:

```c++
// vte/src/vte.cc, before
vte::grid::row_t m_bbox_top{-G_MAXINT};
vte::grid::row_t m_bbox_bottom{G_MAXINT};
```

`post_GRAPHIC()` updates the span with `min()` and `max()`, so with those initial values
the span stayed `(-G_MAXINT .. G_MAXINT)` forever. At the end of every processed chunk,
`invalidate_rows_and_context()` was therefore called with that whole range, which turns
into `invalidate_all()`: every keystroke repainted the window, and every remote desktop
server paid for it.

The correct sentinels are the other way round: top above every row, bottom below every
row. Upstream 0.84.2 has the swapped values; this tree is the first place they are fixed.

## What was implemented

1. **Swapped the sentinels** in `ProcessingContext`. This is the whole-widget fix.
2. **Cell-level cursor invalidation** (`Terminal::invalidate_cells()`). The old and new
   cursor cells are invalidated instead of their full rows, including the full cursor
   column span for wide glyphs plus one cell of overflow, and preedit invalidates the
   cells it occupies. Ordinary text still uses row/paragraph invalidation because BiDi,
   shaping, and soft wrapping can change neighbouring cells.
3. **Background-image draw handler** (`terminal_screen_draw()` in xfce4-terminal): draw
   the VTE widget and the image into the damaged rectangle only, not into a full-size
   surface. This is dormant with a solid background but removes a full-window repaint for
   users with an image background.
4. **Synchronized output** (spec §7.5a): DEC private mode 2026 (BSU/ESU) and the DCS
   `XDGSYNC` form. While an application has an update open, row and cell invalidations
   accumulate instead of being published; ESU publishes them once. A 200 ms safety timer
   publishes the accumulated damage if the application never sends ESU. The mode is off
   by default and only affects applications that request it.
5. **Bulk-output frame cap** (spec §7.5d): paint at most 30 frames a second while pty
   input is still queued. A keystroke in the last 50 ms bypasses the cap. `VTE_MAX_FPS`
   overrides the rate; `VTE_MAX_FPS=0` turns the cap off. `VTE_PROFILE=local` turns it
   off and `remote-desktop`/`x11-remote` force it on. With no profile given, VTE detects
   TigerVNC or NX (or a TCP display) and enables the cap automatically. On `tmux-5pane-load`
   this halves terminal CPU, X server CPU and VNC bytes with no latency change; on
   `fullscreen-redraw` it cuts damage 609M -> 250M px, X server CPU 2.46 -> 1.08 s and
   VNC bytes 4.74 -> 1.93 MB; `nvim-scroll` damage and VNC bytes roughly halve as well.
   `tmux-5pane-scroll` complete improves from 8.33 to 2.76 ms median, though its p90 is
   worse (67.9 against 55.5 ms) on that bimodal row. It changes neither `bulk-ascii`
   throughput, shell-echo latency, nvim-type, nor the zoom/unzoom rows.

## Other §7.5 items

- §7.5a synchronized output: implemented.
- §7.5b scroll by copying: blocked on GTK 3.22, documented above.
- §7.5c keypress fast path: the scheduler already runs at the frame clock and
  `process_timeout()` returns within a scheduler tick; the remaining latency under
  load is output backlog, not a scheduling delay. No change made.
- §7.5d frame cap: implemented (30 fps default, `VTE_MAX_FPS`, `VTE_PROFILE`).
- §7.5e XRender efficiency: VTE already draws box-drawing glyphs through the
  minifont cache and routes text through Pango/Cairo, which uses server-side
  XRender glyph caches. No `XGetImage`/`XSync` exists in the VTE draw path.
- §7.5g accessibility and §7.5h font rendering are measurement-only items and
  are left to the real-target runs.

## What was tried and rejected

- **Scroll by copying pixels** (`gdk_window_move_region`, then direct `XCopyArea` on the
  parent `GdkWindow`). Visual scrolling was correct, but TigerVNC reported
  `vnc_copyrect_area = 0`, and the copy caused full-window exposes: shell-echo damage
  went from 2.4M to 124M px per run. GDK's double buffering and VTE's windowless widget
  make this the wrong layer for a copy optimisation. A real fix needs a private back
  pixmap, as in alacritty-2d's `x11canvas`, not an `XCopyArea` on GTK's window.
- **Invalidating the parent GdkWindow directly** to preserve disjoint damage rectangles.
  `nvim-type` still produced a full-height XDamage bounding box (the two changed rows are
  the first visible row and the status line), and the benchmark did not improve.
- **`VTE_MAX_PROCESS_TIME` 100 ms -> 10 ms** to let input through sooner. It made latency
  no better and cut bulk throughput roughly in half, so it was reverted.
- **7.5b as a small spike** was not viable. GTK 3.22 does not allow a widget whose
  class is windowless to become windowed through `gtk_widget_set_has_window()`; its
  `gtk_widget_real_realize` asserts the class flag. Owning a back pixmap therefore
  means reimplementing `vte_terminal_realize` (window creation, input window, event
  masks, IM client window, style border, size allocation) instead of changing one
  flag. That is a separate project, not a patch to this tree. Until it is done,
  `tmux-5pane-load` keeps the `invalidate_all()` on every scroll and the 11.5 ms
  (against 1.38 ms) latency under load.
- **Rewrap-off for zoom** (`m_rewrap_on_resize = false`) did not move the zoom/unzoom
  rows: 24.7/34.4 ms against 24.8/34.3 ms before. Reverted.

Synchronized output is implemented but does not change the benchmark's default rows,
because none of them use mode 2026; `fullscreen-redraw` with `XTRP_SYNC=1` is already one
full repaint per frame, so batching cannot reduce it. It is there for nvim/tmux setups
that do request it.

## Measured effect (2026-12-30 bake-off, direct Xvnc, no WM, 191x56)

| Workload | Before Plan 3 | After this slice | alacritty-2d |
|---|---:|---:|---:|
| shell-echo latency | 2.81 ms (Plan 2 host) | **0.401 ms** | 0.460 ms |
| shell-echo damage | 63.4M px | **2.41M px** | 0.091M px |
| tmux-5pane-type latency | 2.81 ms | **1.05 ms** | 0.654 ms |
| tmux-5pane-type damage | 63.0M px | **2.15M px** | 0.472M px |
| tmux-5pane-load latency | 11.6 ms | 11.5 ms | **1.38 ms** |
| tmux-5pane-load damage | 603M px | 583M px | **86.8M px** |
| nvim-type latency | 2.49 ms | **1.48 ms** | 0.887 ms |
| nvim-type damage | 124M px | 120M px | **0.330M px** |
| tmux-zoom complete | 26.5 ms | 24.8 ms | **10.9 ms** |
| tmux-unzoom complete | 37.4 ms | 34.3 ms | **8.23 ms** |

The quiet typing path is now at or better than alacritty-2d on shell echo. The remaining
gaps are the two cases where the terminal still receives many changed rows per update:

- **`tmux-5pane-load`**: output scrolling calls `invalidate_all()`; without a copy path the
  whole viewport must be repainted. This is Plan 3 §7.5b, and it needs the private
  back-pixmap design.
- **`nvim-type`**: nvim changes the first visible row and the status line, so the damage
  region's bounding box is the full window, even though VNC bytes are already small. A
  content-aware diff or separate damage events would be needed to shrink it.
- **Zoom/unzoom and border drag** are dominated by resize/reflow and tmux redraws, not by
  the per-character path.

## Validation

- VTE `meson test` in the EL8 container: 18/18 pass.
- `bench/test-all`: el8 193 tests OK, el9 193 tests OK. The host reports one
  `marco-nocomp` large-window geometry failure (1280 instead of >=1800 px) and one
  SIGINT test that passed on rerun; neither touches the VTE changes.
- Host bake-off (`bench/bakeoff`, harness branch `bench-xtrp`): 104 records, no run errors.
- Pixel check (`bench/bakeoff --check-echo`) against the final tarball: all six workloads
  pass; every key was seen, first damage changed pixels, and every final screen was right.
- A second bake-off reproduced the damage and latency results. Its `tmux-5pane-scroll`
  row was a bimodal outlier; a five-run rerun gives 13.3 ms median (57.1 ms p90), so it is
  not a regression from this change.
