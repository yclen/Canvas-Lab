"""emission_photons.py — emitted photons/s from a PDA45 count rate and an emission spectrum.

    python scripts/emission_photons.py                         # newest .spf2, asks for counts/s
    python scripts/emission_photons.py --cps 2.4e6             # one answer, no prompt
    python scripts/emission_photons.py --cps 2.4e6 --absorbed 0.05 --exc-nm 485   # + quantum yield
    python scripts/emission_photons.py --spectrum Rubrene2.spf2 --range 520:760

The PDA45's response depends on wavelength, so a count rate only becomes a power
once you know how the light is spread over wavelength. This script takes that
spread from a two-scan integrating-sphere .spf2 (blank + sample, read with
qy_analysis.py) and the response from a spectral_response_quick calibration:

1. Emission spectrum S(l) = sample - blank over the emission band, with the dark
   level and the difference baseline taken off exactly as qy_analysis does.
2. The band is cut into bins one calibration step wide (10 nm), each centred on a
   calibration wavelength l_i, and integrated exactly over the spectrometer's
   pixels (the rectangles in the plot are each bin's mean height, for show):

       f_i = INT_bin S dl / INT S dl                  fraction of the power in bin i
       g_i = INT_bin S l dl / INT S l dl              fraction of the photons in bin i

3. With m_i the response (counts/s per mW) at l_i, the count rate is

       cps = m_1 P_1 + m_2 P_2 + ...   with P_i = f_i P
           = P * SUM f_i m_i                     so  P = cps / SUM f_i m_i

   and the photon rate, bin by bin, carries each bin's own wavelengths:

       N = SUM P_i * <l>_i / (h c)                <l>_i = power-weighted mean l in bin i

Bins outside the calibration's range get its nearest wavelength's response
(--outside hold) or a straight line through its last two points (--outside linear);
the share of the power that relies on this is printed.

With --absorbed (mW) and the excitation wavelength (--exc-nm, default the
excitation peak found in the spectrum) it also gives the quantum yield:

       N_abs = P_abs * l_exc / (h c)              QY = N / N_abs

The calibration's response is net of dark, so the counts/s you give must be too.
Nothing is subtracted unless you set --dark (or DARK) to a dark rate.

The spectrometer's amplitudes are not radiometrically corrected, so S(l) carries
the CCS200's own wavelength response; this is a limit on the answer, not a bug.

Output: experiments/emission_photons/<spectrum>_<time>.csv (one row per bin) and
.png (emission spectrum with the bins, response per bin).
"""

import argparse
import csv
import os
import sys
from datetime import datetime

import numpy as np

# =====================================================================================
#   PARAMETERS — fill these in and run. Leave one as None to use its default (or, for
#   CPS and ABSORBED_MW, to be asked when the script runs). Command-line flags win.
# =====================================================================================
CPS = 4.1e6*(1/0.95)              # measured PDA45 count rate, counts/s (DARK, if set, is taken off)
DARK = None             # dark counts/s to subtract; None = nothing subtracted (CPS already net)
ABSORBED_MW = 0.126      # absorbed excitation power, mW (for the quantum yield)
EXC_NM = 474           # excitation wavelength, nm; None = excitation peak in the spectrum
SPECTRUM = None         # .spf2 in Integrating Sphere/data, e.g. "Rubrene.spf2"; None = newest
CALIBRATION = None      # spectral_response_quick .csv; None = the PLA cap run
EMISSION_RANGE = None   # (lo, hi) nm of the emission band; None = found automatically
OUTSIDE = "linear"        # response beyond the calibration's range: "hold" or "linear"
SHOW_PLOT = True        # False = save the plot without opening a window
# =====================================================================================

ROOT =os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
QY_SCRIPTS = r"G:\Shared drives\Research\AI notebook\Integrating Sphere\scripts"
sys.path.insert(0, QY_SCRIPTS)

import qy_analysis as qa                                                          # noqa: E402

DEFAULT_CALIBRATION = os.path.join(ROOT, "experiments", "spectral_response_quick", "PLA cap",
                                   "quick_450-700nm_20261019_161741.csv")
OUT_DIR = os.path.join(ROOT, "experiments", "emission_photons")
HC = 6.62607015e-34 * 2.99792458e8      # J m
MW = 1e-3                               # W per mW


# --- Inputs --------------------------------------------------------------------------

def newest_spectrum():
    files = sorted(qa.DATA_DIR.glob("*.spf2"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise SystemExit(f"no .spf2 files in {qa.DATA_DIR}")
    return files[-1]


def load_calibration(path):
    with open(path, newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("response_per_mW")]
    nm = np.array([float(r["wavelength_nm"]) for r in rows])
    order = np.argsort(nm)
    return {"nm": nm[order],
            "per_mW": np.array([float(r["response_per_mW"]) for r in rows])[order],
            "width": float(rows[0]["band_width_nm"]),
            "dark": float(rows[0]["dark_rate"])}


def load_emission(path, band=None):
    """Wavelength axis and emission spectrum (sample - blank), and the band used."""
    traces, _ = qa.read_spf2(path)
    ref_t, sam_t = qa.identify_traces(traces)
    wl = ref_t.wavelength
    ref = ref_t.amplitude - qa.dark_level(wl, ref_t.amplitude)
    sam = sam_t.amplitude - qa.dark_level(wl, sam_t.amplitude)
    win = qa.auto_windows(wl, ref, sam)
    emission = sam - ref
    if win.baseline is not None:
        emission = emission - win.baseline
    return wl, emission, band or win.emis, win.exc_peak


def parse_range(text):
    lo, hi = (float(v) for v in text.split(":"))
    return lo, hi


# --- The maths -----------------------------------------------------------------------

def integral(wl, y, lo, hi):
    """Trapezoid integral of y over [lo, hi], with the end points interpolated in."""
    inside = (wl > lo) & (wl < hi)
    x = np.concatenate(([lo], wl[inside], [hi]))
    v = np.concatenate(([np.interp(lo, wl, y)], y[inside], [np.interp(hi, wl, y)]))
    return float(np.trapezoid(v, x))


def response_at(cal, nm, outside):
    """Calibration response (counts/s per mW) at nm, and whether it was extrapolated."""
    lo, hi = cal["nm"][0], cal["nm"][-1]
    if lo <= nm <= hi or outside == "hold":
        return float(np.interp(nm, cal["nm"], cal["per_mW"])), not lo <= nm <= hi
    i = (0, 1) if nm < lo else (-2, -1)
    x, y = cal["nm"][list(i)], cal["per_mW"][list(i)]
    return float(y[0] + (y[1] - y[0]) * (nm - x[0]) / (x[1] - x[0])), True


def make_bins(wl, emission, band, cal, outside):
    """One bin per calibration step, centred on the calibration grid, clipped to band."""
    step, origin = cal["width"], cal["nm"][0]
    first = origin + step * np.floor((band[0] - origin) / step + 0.5)
    total_p = integral(wl, emission, *band)
    total_n = integral(wl, emission * wl, *band)
    bins = []
    centre = first
    while centre - step / 2 < band[1]:
        lo, hi = max(centre - step / 2, band[0]), min(centre + step / 2, band[1])
        if hi > lo:
            power = integral(wl, emission, lo, hi)
            m, extrapolated = response_at(cal, centre, outside)
            bins.append({"centre_nm": centre, "lo_nm": lo, "hi_nm": hi,
                         "height": power / (hi - lo),
                         "power_fraction": power / total_p,
                         "photon_fraction": integral(wl, emission * wl, lo, hi) / total_n,
                         "mean_nm": integral(wl, emission * wl, lo, hi) / power if power else centre,
                         "response_per_mW": m, "extrapolated": extrapolated})
        centre += step
    return bins


def solve(bins, cps_net):
    """Total power (mW) and photons/s for a net count rate; fills in each bin's share."""
    effective = sum(b["power_fraction"] * b["response_per_mW"] for b in bins)   # counts/s per mW
    power_mW = cps_net / effective
    photons = 0.0
    for b in bins:
        b["power_mW"] = b["power_fraction"] * power_mW
        b["cps"] = b["power_mW"] * b["response_per_mW"]
        b["photons_per_s"] = b["power_mW"] * MW * b["mean_nm"] * 1e-9 / HC
        photons += b["photons_per_s"]
    return power_mW, photons, effective


def absorbed_photons(absorbed_mW, exc_nm):
    """Photons/s in absorbed_mW of monochromatic light at exc_nm."""
    return absorbed_mW * MW * exc_nm * 1e-9 / HC


# --- Output --------------------------------------------------------------------------

def report(bins, cps, dark, power_mW, photons, effective):
    print(f"\n  {'bin (nm)':>14} {'P frac':>8} {'ph frac':>8} {'cps/mW':>11} "
          f"{'P (mW)':>11} {'cps':>11} {'photons/s':>11}")
    for b in bins:
        flag = " *" if b["extrapolated"] else ""
        print(f"  {b['lo_nm']:6.1f}-{b['hi_nm']:6.1f} {b['power_fraction']:8.4f} "
              f"{b['photon_fraction']:8.4f} {b['response_per_mW']:11.4g} "
              f"{b['power_mW']:11.4g} {b['cps']:11.4g} {b['photons_per_s']:11.4g}{flag}")
    outside = sum(b["power_fraction"] for b in bins if b["extrapolated"])
    if outside:
        print(f"  * outside the calibration's range: {100 * outside:.1f} % of the power")
    print(f"\n  counts/s           {cps:.6g}  - dark {dark:.6g}  = {cps - dark:.6g}")
    print(f"  effective response {effective:.6g} counts/s per mW  (SUM f_i m_i)")
    print(f"  emitted power      {power_mW:.6g} mW")
    print(f"  emitted photons    {photons:.6g} photons/s\n")


def report_qy(photons, absorbed_mW, exc_nm):
    absorbed = absorbed_photons(absorbed_mW, exc_nm)
    print(f"  absorbed power     {absorbed_mW:.6g} mW at {exc_nm:.1f} nm")
    print(f"  absorbed photons   {absorbed:.6g} photons/s")
    print(f"  quantum yield      {photons / absorbed:.4f}   (emitted / absorbed photons)\n")


def write_csv(bins, path):
    keys = ["centre_nm", "lo_nm", "hi_nm", "mean_nm", "power_fraction", "photon_fraction",
            "response_per_mW", "extrapolated", "power_mW", "cps", "photons_per_s"]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(bins)


def plot(wl, emission, band, bins, cal, title, path, show):
    import matplotlib
    if show:
        # qy_analysis pinned "Agg"; switch to whatever interactive backend exists.
        for backend in ("TkAgg", "QtAgg", "Qt5Agg"):
            try:
                matplotlib.use(backend, force=True)
                break
            except Exception:
                continue
    import matplotlib.pyplot as plt

    pad = 15.0
    view = (wl >= band[0] - pad) & (wl <= band[1] + pad)
    fig, (ax_s, ax_m) = plt.subplots(2, 1, figsize=(11, 7.5), sharex=True,
                                     gridspec_kw={"height_ratios": [3, 1.4]})
    for b in bins:
        ax_s.bar(b["lo_nm"], b["height"], width=b["hi_nm"] - b["lo_nm"], align="edge",
                 color="tab:orange", alpha=0.25 if not b["extrapolated"] else 0.12,
                 edgecolor="tab:orange", lw=0.8)
        if b["power_fraction"] >= 0.01:
            ax_s.text(b["centre_nm"], b["height"], f"{100 * b['power_fraction']:.1f}%",
                      ha="center", va="bottom", fontsize=7)
    ax_s.plot(wl[view], emission[view], color="tab:green", lw=1.2, label="emission (sample - blank)")
    ax_s.axhline(0, color="k", lw=0.6)
    ax_s.set_ylabel("amplitude (a.u.)")
    ax_s.set_title(title)
    ax_s.legend(loc="upper right")
    ax_s.grid(True, alpha=0.3)

    ax_m.plot(cal["nm"], cal["per_mW"], "o-", ms=3, lw=1, color="tab:blue", label="calibration")
    ext = [b for b in bins if b["extrapolated"]]
    if ext:
        ax_m.plot([b["centre_nm"] for b in ext], [b["response_per_mW"] for b in ext], "x",
                  color="tab:red", label="extrapolated")
    ax_m.set_ylabel("counts/s per mW")
    ax_m.set_xlabel("wavelength (nm)")
    ax_m.set_ylim(bottom=0)
    ax_m.set_xlim(band[0] - pad, band[1] + pad)
    ax_m.legend(loc="upper left")
    ax_m.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    if show:
        plt.show(block=False)
        plt.pause(0.1)
    else:
        plt.close(fig)


# --- The run -------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--spectrum", default=SPECTRUM,
                   help=f".spf2 file (default: newest in {qa.DATA_DIR})")
    p.add_argument("--calibration", default=CALIBRATION or DEFAULT_CALIBRATION,
                   help="spectral_response_quick .csv (default: the PLA cap run)")
    p.add_argument("--range", type=parse_range, default=EMISSION_RANGE,
                   help="emission band lo:hi nm (default: automatic)")
    p.add_argument("--cps", type=float, default=CPS,
                   help="measured counts/s (else asked for, repeatedly)")
    p.add_argument("--dark", type=float, default=DARK,
                   help="dark counts/s to subtract (default: none)")
    p.add_argument("--absorbed", type=float, default=ABSORBED_MW,
                   help="absorbed excitation power, mW (for the quantum yield)")
    p.add_argument("--exc-nm", type=float, default=EXC_NM,
                   help="excitation wavelength, nm (default: the excitation peak in the spectrum)")
    p.add_argument("--outside", choices=("hold", "linear"), default=OUTSIDE,
                   help="response outside the calibration's range (default: hold)")
    p.add_argument("--no-plot", action="store_true", default=not SHOW_PLOT,
                   help="save the plot but do not show it")
    args = p.parse_args()

    spectrum = qa.DATA_DIR / args.spectrum if args.spectrum else newest_spectrum()
    if not spectrum.is_absolute():
        spectrum = spectrum.resolve()
    cal = load_calibration(args.calibration)
    dark = args.dark or 0.0
    wl, emission, band, exc_peak = load_emission(spectrum, args.range)
    bins = make_bins(wl, emission, band, cal, args.outside)

    print(f"spectrum     {spectrum}")
    print(f"calibration  {args.calibration}")
    print(f"emission band {band[0]:.1f}-{band[1]:.1f} nm, {len(bins)} bins of {cal['width']:g} nm")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(OUT_DIR, exist_ok=True)
    base = os.path.join(OUT_DIR, f"{spectrum.stem}_{stamp}")
    plot(wl, emission, band, bins, cal, f"{spectrum.stem}: emission in {cal['width']:g} nm "
         f"calibration bins", base + ".png", show=not args.no_plot)

    absorbed_mW = args.absorbed
    exc_nm = args.exc_nm or exc_peak

    def answer(cps):
        power_mW, photons, effective = solve(bins, cps - dark)
        report(bins, cps, dark, power_mW, photons, effective)
        if absorbed_mW:
            report_qy(photons, absorbed_mW, exc_nm)
        write_csv(bins, base + ".csv")
        return photons

    if args.cps is not None:
        photons = answer(args.cps)
        print("=" * 60)
        print(f"  {spectrum.stem}: {args.cps:.6g} counts/s -> {photons:.6g} photons/s emitted")
        if absorbed_mW:
            qy = photons / absorbed_photons(absorbed_mW, exc_nm)
            print(f"  QUANTUM YIELD = {qy:.4f}   ({absorbed_mW:g} mW absorbed at {exc_nm:g} nm)")
        print("=" * 60)
    else:
        if absorbed_mW is None:
            text = input("absorbed power, mW (blank to skip the quantum yield): ").strip()
            absorbed_mW = float(text) if text else None
        if absorbed_mW and args.exc_nm is None:
            text = input(f"excitation wavelength, nm [{exc_peak:.1f}, the spectrum's peak]: ").strip()
            exc_nm = float(text) if text else exc_peak
        while True:
            text = input("measured counts/s (blank to quit): ").strip()
            if not text:
                break
            try:
                answer(float(text))
            except ValueError:
                print("  not a number")
    print(f"saved {base}.png" + (f" and {base}.csv" if os.path.exists(base + ".csv") else ""))
    if not args.no_plot:
        import matplotlib.pyplot as plt
        plt.show()      # keeps the window open until you close it


if __name__ == "__main__":
    main()
