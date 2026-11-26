"""plot_pulse.py — a pulsed-excitation trace (counts per bin vs time) with the
excitation pulse drawn over it as a square wave.

    python scripts/plot_pulse.py                                   # pick a file in a dialog
    python scripts/plot_pulse.py "../Pulse data/perylene_1usPulse.txt"
    python scripts/plot_pulse.py --mode fluorescence "../Pulse data/Perylene_ps_pulse2.txt"
    python scripts/plot_pulse.py --mode fl --log "../Pulse data/Perylene_ps_pulse2.txt"

The files are the counter's two-column text export: "Time (ps)", "Counts per bin"
(tab separated, one header line). Counts are on a linear axis, or a log one with
LOG_COUNTS / --log (zero-count bins are left as gaps).

MODE — "tta" (µs-scale delayed emission after a µs-long pulse) or "fluorescence"
(ns-scale prompt decay after a ps pulse). It sets the time unit (µs or ns) and
picks that mode's pulse settings from MODES; --mode on the command line overrides.

THE PULSE — a square wave from pulse_start, pulse_width wide (in the mode's unit),
on its own axis (right, 0 – 1). With pulse_period set, it repeats every period
across the whole trace (and before the start, if the trace begins earlier); None:
one pulse. pulse_start None: no pulse drawn.

Set up the plot in PARAMETERS below.
"""

import os
import sys

import matplotlib.pyplot as plt
import numpy as np

# ---- PARAMETERS ----------------------------------------------------------------------------
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Pulse data")
MODE = "fluorescence"                    # "tta" (µs timescale) or "fluorescence" (ns timescale)
MODES = {
    # unit: the time axis' unit; ps_per: picoseconds per unit (the file is in ps)
    # pulse_start / pulse_width / pulse_period / time_min / time_max: in that unit
    # pulse_color: the pulse's colour (line, fill, right axis label, title)
    "tta": dict(unit="µs", ps_per=1e6,
                pulse_start=2.0, pulse_width=2.0, pulse_period=None,
                time_min=None, time_max=None, pulse_color="C3"),
    "fluorescence": dict(unit="ns", ps_per=1e3,
                         pulse_start=46.55, pulse_width=1, pulse_period=None,
                         time_min=None, time_max=None, pulse_color="darkviolet"),
}
SHOW_PULSE = False               # draw the excitation pulse (when the mode gives a start)
MARKERS = False                 # a dot at each bin, as well as the line
LOG_COUNTS = False             # counts axis on a log scale (--log on the command line)
# --------------------------------------------------------------------------------------------


def load(path, ps_per):
    """(time in the mode's unit, counts per bin) from the counter's text export."""
    data = np.loadtxt(path, skiprows=1, delimiter="\t")
    return data[:, 0] / ps_per, data[:, 1]


def pick_file():
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    path = filedialog.askopenfilename(
        title="Pulse data file", initialdir=os.path.normpath(DATA_DIR),
        filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
    root.destroy()
    return path


def pulse_shape(t0, t1, start, width, period):
    """A square wave's corners (t, level 0/1) spanning t0 – t1."""
    if period:
        k0 = int(np.floor((t0 - start) / period))
        k1 = int(np.ceil((t1 - start) / period))
        starts = start + period * np.arange(k0, k1 + 1)
    else:
        starts = np.array([start])
    t, y = [t0], [0.0]
    for s in starts:
        t += [s, s, s + width, s + width]
        y += [0.0, 1.0, 1.0, 0.0]
    t.append(t1)
    y.append(0.0)
    # pulses past the window's edges collapse onto them (clipped, not dropped)
    return np.clip(t, t0, t1), np.array(y)


def parse_args(argv):
    """(mode, log, path or None) from [--mode tta|fluorescence] [--log|--linear] [path]."""
    mode, log, path = MODE, LOG_COUNTS, None
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--mode" and args:
            mode = args.pop(0)
        elif a.startswith("--mode="):
            mode = a.split("=", 1)[1]
        elif a == "--log":
            log = True
        elif a == "--linear":
            log = False
        else:
            path = a
    mode = {"fl": "fluorescence", "fluor": "fluorescence"}.get(mode.lower(), mode.lower())
    if mode not in MODES:
        sys.exit(f"unknown mode {mode!r}; pick one of {', '.join(MODES)}")
    return mode, log, path


def main():
    mode, log, path = parse_args(sys.argv[1:])
    m = MODES[mode]
    unit = m["unit"]
    path = path or pick_file()
    if not path:
        return
    t, counts = load(path, m["ps_per"])
    sel = np.ones_like(t, dtype=bool)
    if m["time_min"] is not None:
        sel &= t >= m["time_min"]
    if m["time_max"] is not None:
        sel &= t <= m["time_max"]
    t, counts = t[sel], counts[sel]

    fig, ax = plt.subplots(figsize=(10, 5.5))
    ax.plot(t, counts, ".-" if MARKERS else "-", color="C0", lw=1.2, ms=3, label="counts")
    ax.set_xlabel(f"time ({unit})")
    ax.set_ylabel("counts per bin", color="C0")
    if log:
        ax.set_yscale("log")
        pos = counts[counts > 0]
        ax.set_ylim(max(pos.min(), 1) * 0.8 if len(pos) else 0.8, counts.max() * 1.5)
    else:
        ax.set_ylim(0, counts.max() * 1.05)
    ax.set_xlim(t[0], t[-1])
    ax.grid(alpha=0.3)

    if SHOW_PULSE and m["pulse_start"] is not None:
        axp = ax.twinx()
        pt, py = pulse_shape(t[0], t[-1], m["pulse_start"], m["pulse_width"], m["pulse_period"])
        pc = m.get("pulse_color", "C3")
        axp.plot(pt, py, color=pc, lw=1.5, label="excitation")
        axp.fill_between(pt, py, color=pc, alpha=0.12, lw=0)
        axp.set_ylim(0, 1.05)
        axp.set_ylabel("excitation (a.u.)", color=pc)
        rep = f", every {m['pulse_period']:g} {unit}" if m["pulse_period"] else ""
        axp.set_title(f"pulse: {m['pulse_start']:g} {unit} start, "
                      f"{m['pulse_width']:g} {unit} wide{rep}",
                      fontsize=9, loc="right", color=pc)

    bin_ns = np.median(np.diff(t)) * m["ps_per"] / 1e3 if len(t) > 1 else 0
    ax.set_title(f"{os.path.basename(path)}   ({bin_ns:g} ns bins, {mode})", loc="left")
    fig.canvas.manager.set_window_title(os.path.basename(path))
    fig.tight_layout()
    plt.show()


if __name__ == "__main__":
    main()
