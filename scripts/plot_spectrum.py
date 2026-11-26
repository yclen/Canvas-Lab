"""plot_spectrum.py — a saved CCS200 spectrum, plotted as photons per nm.

    python scripts/plot_spectrum.py                          # pick a file in a dialog
    python scripts/plot_spectrum.py experiments/spectra/2026-11-02/PdTPTBP+tipsAnthracene_001.csv
    python scripts/plot_spectrum.py a.csv b.csv --range 400:600     # several, overlaid, 400-600 nm

Reads the files the spectrometer saves to experiments/spectra/<date>/ (a "# key: value"
header, then wavelength_nm,intensity). With amplitude correction on, the intensity is
spectral power: energy per nm. A photon at wavelength l carries h·c/l, so

    photons per nm = intensity · l / (h·c)

which tilts the spectrum toward the red: the red side gains on the blue by the ratio
of their wavelengths. The intensity has no absolute scale, so neither do the photons:
each curve is normalized to its peak (NORMALIZE below; --raw for intensity · l / h·c
as it comes). The terminal prints each spectrum's peak and its photon-weighted
mean wavelength, both before and after the conversion.
"""

import argparse
import csv
import os
import sys

import matplotlib.pyplot as plt
import numpy as np

# ---- PARAMETERS ----------------------------------------------------------------------------
RANGE_NM = None          # (lo, hi) to plot and summarize, e.g. (400, 600); None: the whole file
NORMALIZE = True         # each curve to its peak = 1 (in RANGE_NM); False: intensity · λ / (h·c)
SHOW_POWER = True        # also draw the original (energy per nm) curve, dashed, normalized the same way
# ---------------------------------------------------------------------------------------------

HC = 6.62607015e-34 * 2.99792458e8      # J·m
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "experiments", "spectra")


def load(path):
    """(meta, wavelength_nm, intensity): the "# key: value" header and the two columns."""
    meta, lines = {}, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                key, sep, value = line[1:].partition(":")
                if sep:
                    meta[key.strip()] = value.strip()
            elif line.strip():
                lines.append(line)
    rows = list(csv.DictReader(lines))
    wl = np.array([float(r["wavelength_nm"]) for r in rows])
    y = np.array([float(r["intensity"]) for r in rows])
    return meta, wl, y


def pick_files():
    from tkinter import Tk, filedialog
    root = Tk()
    root.withdraw()
    paths = filedialog.askopenfilenames(title="Open spectra (Ctrl-click for several)",
                                        initialdir=os.path.normpath(DATA_DIR),
                                        filetypes=[("Spectra", "*.csv"), ("All files", "*.*")])
    root.destroy()
    return list(paths)


def mean_nm(wl, weight):
    """The weighted mean wavelength (negative values, i.e. noise below zero, count as zero)."""
    w = np.clip(weight, 0, None)
    return float(np.trapezoid(w * wl, wl) / np.trapezoid(w, wl))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="A saved spectrum as photons per nm.")
    p.add_argument("files", nargs="*", help="spectrum .csv files (none: pick in a dialog)")
    p.add_argument("--range", help="lo:hi in nm, e.g. 400:600 (default: RANGE_NM)")
    p.add_argument("--raw", action="store_true", help="don't normalize: intensity · λ / (h·c)")
    args = p.parse_args()
    lo_hi = tuple(float(v) for v in args.range.split(":")) if args.range else RANGE_NM
    normalize = NORMALIZE and not args.raw

    paths = args.files or pick_files()
    if not paths:
        return
    fig, ax = plt.subplots(num="Spectrum, photons per nm", figsize=(10, 5.5))
    colors = plt.rcParams["axes.prop_cycle"].by_key()["color"]
    for i, path in enumerate(paths):
        meta, wl, power = load(path)
        if lo_hi:
            keep = (wl >= lo_hi[0]) & (wl <= lo_hi[1])
            wl, power = wl[keep], power[keep]
        photons = power * (wl * 1e-9) / HC             # intensity taken as W per nm -> photons/s per nm
        if normalize:
            photons = photons / np.max(photons)
            power = power / np.max(power)
        color = colors[i % len(colors)]
        name = meta.get("sample") or os.path.basename(path)
        label = f"{name}  ({meta.get('time', '')})".replace("  ()", "")
        ax.plot(wl, photons, color=color, lw=1.2, label=f"{label}, photons/nm")
        if SHOW_POWER:
            ax.plot(wl, power, "--", color=color, lw=0.9, alpha=0.6, label=f"{label}, energy/nm (as saved)")

        print(f"\n{os.path.basename(path)}  ({name}, {meta.get('time', '?')})")
        print(f"  integration {meta.get('integration_ms', '?')} ms × {meta.get('scans', '?')} scans, "
              f"correction {meta.get('correction', '?')}, background {meta.get('background', '?')}")
        if meta.get("correction", "").startswith("off"):
            print("  NOTE: amplitude correction was off — the intensity carries the CCD's own response,"
                  " so the photon curve does too.")
        print(f"  {wl.min():.1f}–{wl.max():.1f} nm")
        print(f"  peak:  energy/nm {wl[np.argmax(power)]:.1f} nm,  photons/nm {wl[np.argmax(photons)]:.1f} nm")
        print(f"  mean:  energy-weighted {mean_nm(wl, power):.1f} nm,  photon-weighted {mean_nm(wl, photons):.1f} nm")

    ax.set_xlabel("Wavelength (nm)")
    ax.set_ylabel("Photons per nm (normalized to peak)" if normalize
                  else "Photons/s per nm (intensity · λ / hc, arbitrary scale)")
    ax.set_title("Spectrum as photons per nm")
    ax.axhline(0, color="black", lw=0.6)
    ax.grid(alpha=0.3)
    ax.legend(fontsize="small")
    fig.tight_layout()
    plt.show()


if __name__ == "__main__":
    main()
