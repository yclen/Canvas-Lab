"""plot_power_sweep.py — counts vs power from saved Power Sweeps, any number of
them overlaid in one matplotlib window (one color per sweep), and a second window:
each sweep's linear fit minus its data (counts/s and % of the fit) against the
measured count rate — the counts lost to saturation, comparable across wavelengths —
with, dashed black, the loss the Quantum Yield app corrects for (C0 = C / (1 − τC),
τ = quantum_yield.DEAD_TIME_S): τC²/(1 − τC) in counts/s, τC in % of C0 — and,
solid gray, a two-parameter correction, C0 = C·(1 + τC + βC²), fitted to every
sweep's points at once. Each correction is judged against straight lines fitted
with it (each sweep's own C0 = a·P + b), not the line through the lowest points:
those already lose ~1 % and bias it. The third panel: each sweep after each
correction (corrected − its line, %); the terminal compares the app's τ, that
form with τ refitted, and the two-parameter one, per sweep and over all.

    python scripts/plot_power_sweep.py                    # pick files in a dialog (Ctrl-click for several)
    python scripts/plot_power_sweep.py a_counts.csv b_counts.csv c_counts.csv

Pick the _counts.csv files; a _power.csv picked instead stands for its counts
file (the next _counts.csv in the same folder that names it).

Each sweep gets two fits, set up in PARAMETERS below, and their equations are
printed and shown in the legend (P in mW, R in counts/s):
  linear       R = slope·P + offset through the FIT_POINTS lowest-power points.
  saturation   one of SATURATION_MODELS fitted to the points up to
               SATURATION_FIT_MAX_MW (needs scipy); drawn solid there, dotted
               beyond (extrapolated). Every model starts as R = a·P, so a is the
               low-power slope (counts/s per mW): the count rate per mW the
               detector would give if it stayed linear. The fit weighs each point
               by its relative error, so the low-power points count as much as
               the high ones. Every model is fitted and compared in the terminal;
               the chosen one is drawn.
"""

import csv
import glob
import os
import sys

import matplotlib.pyplot as plt
import numpy as np

# ---- PARAMETERS ----------------------------------------------------------------------------
PLOT_MAX_MW = 1.0               # both plots show points up to this power; None: all of them
FIT_MIN_MW = 0.01               # both fits leave out points below this power (their dark subtraction is off by %)
FIT_POINTS = 10                 # the linear fit goes through this many lowest-power points (from FIT_MIN_MW)
SATURATION_MODEL = "power-law"  # a key of SATURATION_MODELS, or None for no saturation fit
SATURATION_FIT_MAX_MW = 1.0     # fit the saturation model to points up to this power; None: all of them
CORRECTION_FIT_MAX_MCPS = None  # fit the two-parameter correction to measured rates up to this; None: all shown
# ---------------------------------------------------------------------------------------------

# name: (function of P [mW] and the parameters, parameter names, equation, starting guess
# from the linear slope a0 and the largest count rate fitted)
SATURATION_MODELS = {
    # a fixed number of pixels, each firing at most once: counts level off at Rs
    "exponential": (lambda P, a, Rs: Rs * (1 - np.exp(-a * P / Rs)),
                    ["a", "Rs"], "R = Rs·(1 − exp(−a·P/Rs))",
                    lambda a0, top: [a0, 2 * top]),
    # non-paralyzable dead time: blind for τ after each count, levels off at 1/τ
    "nonparalyzable": (lambda P, a, t: a * P / (1 + a * P * t),
                       ["a", "τ"], "R = a·P / (1 + a·P·τ)",
                       lambda a0, top: [a0, 0.5 / top]),
    # paralyzable dead time: each photon restarts it, so counts peak and then fall
    "paralyzable": (lambda P, a, t: a * P * np.exp(-a * P * t),
                    ["a", "τ"], "R = a·P·exp(−a·P·τ)",
                    lambda a0, top: [a0, 0.3 / top]),
    # the first correction to a line, nothing more
    "quadratic": (lambda P, a, b: a * P - b * P ** 2,
                  ["a", "b"], "R = a·P − b·P²",
                  lambda a0, top: [a0, 0.0]),
    # a non-paralyzable dead time (τn) and a paralyzable one (τp) in series
    "hybrid": (lambda P, a, tn, tp: a * P * np.exp(-a * P * tp) / (1 + a * P * tn),
               ["a", "τn", "τp"], "R = a·P·exp(−a·P·τp) / (1 + a·P·τn)",
               lambda a0, top: [a0, 0.15 / top, 0.15 / top]),
    # empirical: no physics, but follows the slow fall past the peak closely
    "power-law": (lambda P, a, t, n: a * P / (1 + a * P * t) ** n,
                  ["a", "τ", "n"], "R = a·P / (1 + a·P·τ)^n",
                  lambda a0, top: [a0, 0.5 / top, 2.0]),
}
UNITS = {"a": "counts/s per mW", "Rs": "counts/s", "b": "counts/s per mW²"}

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "experiments", "power_sweep")
sys.path.insert(0, os.path.join(HERE, ".."))
from quantum_yield import DEAD_TIME_S  # noqa: E402  (the Quantum Yield app's saturation correction)


def load(path):
    """(meta, columns): the "# key: value" header and each column as a float array."""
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
    columns = {k: np.array([float(r[k] or "nan") for r in rows]) for k in rows[0]} if rows else {}
    return meta, columns


def counts_file(path):
    """The counts file for a picked file: itself, or, for a power file, the first
    counts file after it in its folder that names it (None if there is none)."""
    meta, _ = load(path)
    if meta.get("kind") != "power" and not path.endswith("_power.csv"):
        return path
    name = os.path.basename(path)
    for p in sorted(glob.glob(os.path.join(os.path.dirname(path), "*_counts*.csv"))):
        if os.path.basename(p) > name and load(p)[0].get("power_file", "").endswith(name):
            return p
    return None


def pick_files():
    from tkinter import Tk, filedialog
    root = Tk()
    root.withdraw()
    paths = filedialog.askopenfilenames(title="Open power sweeps (Ctrl-click for several)",
                                        initialdir=os.path.normpath(DATA_DIR),
                                        filetypes=[("Counts sweeps", "*_counts*.csv"), ("All sweeps", "*.csv")])
    root.destroy()
    return list(paths)


# ---- Fits (P in mW) -------------------------------------------------------------------------
def linear_fit(P, R, n):
    """(slope, offset) of a line through the n lowest-power points from FIT_MIN_MW."""
    keep = P >= (FIT_MIN_MW or 0)
    P, R = P[keep], R[keep]
    order = np.argsort(P)
    P, R = P[order], R[order]
    n = min(max(2, int(n)), len(P))
    slope, offset = np.polyfit(P[:n], R[:n], 1)
    return slope, offset


def saturation_fit(P, R, model, a0):
    """(params, rms %, worst %) of the model fitted to the points given (each point
    weighed by its relative error; rms and worst are each point's % off the fit), or None."""
    from scipy.optimize import curve_fit
    f, _, _, guess = SATURATION_MODELS[model]
    ok = np.isfinite(P) & np.isfinite(R) & (R > 0)
    try:
        params, _ = curve_fit(f, P[ok], R[ok], p0=guess(a0, np.max(R[ok])), sigma=R[ok], maxfev=20000)
    except RuntimeError:
        return None
    off = (R[ok] - f(P[ok], *params)) / R[ok] * 100
    return params, float(np.sqrt(np.mean(off ** 2))), float(np.max(np.abs(off)))


def describe(model, params):
    """The model's parameters as text: τ in ns, the rest in UNITS."""
    parts = []
    for name, v in zip(SATURATION_MODELS[model][1], params):
        if name.startswith("τ"):
            parts.append(f"{name} = {v * 1e9:.3g} ns")           # a·P is counts/s, so τ is in s
        else:
            parts.append(f"{name} = {v:.4g} {UNITS.get(name, '')}".rstrip())
    return ", ".join(parts)


# ---- Plot -----------------------------------------------------------------------------------
def sweep_label(path, meta):
    """A sweep's short legend name: its wavelength, and the note in its file name if any
    ("135023_saturation_curve_green_counts.csv" -> "500 nm · saturation curve green")."""
    name = f"{meta.get('wavelength_nm', '?').removesuffix('.0')} nm"
    stem = os.path.basename(path).removesuffix(".csv")
    stem = stem[:stem.rfind("_counts")] if "_counts" in stem else stem
    _, _, note = stem.partition("_")                    # the leading HHMMSS time
    return f"{name} · {note.replace('_', ' ')}" if note else name


def plot_counts(ax, path, meta, c, color):
    """One sweep on ax, in color: its points, its line and its saturation fit (the fits'
    equations go to the terminal; the legend only names the sweep).
    Returns (its largest count rate shown, its legend handle, whether a fit is extrapolated)."""
    P_all, R_all = c["power_W"] * 1e3, c["count_rate"]
    std_all = c.get("count_rate_std", np.zeros_like(R_all))
    shown = np.ones_like(P_all, bool) if PLOT_MAX_MW is None else P_all <= PLOT_MAX_MW
    P, R, std = P_all[shown], R_all[shown], std_all[shown]
    x = np.linspace(0, np.nanmax(P), 400)
    name = f"{meta.get('wavelength_nm', '?').removesuffix('.0')} nm"
    handle = ax.errorbar(P, R, yerr=std, fmt="o-", ms=3, lw=1, capsize=2, color=color,
                         label=sweep_label(path, meta))
    print(f"\n{os.path.basename(path)}, {name}   (P in mW, R in counts/s)")

    slope, offset = linear_fit(P_all, R_all, FIT_POINTS)
    linear_eq = f"R = {slope:.4g}·P {'+' if offset >= 0 else '−'} {abs(offset):.4g}"
    print(f"Linear fit, {FIT_POINTS} lowest points from {FIT_MIN_MW or 0:g} mW:  {linear_eq}")
    ax.plot(x, slope * x + offset, "--", color=color, lw=1, alpha=0.7)

    if not SATURATION_MODEL:
        return np.nanmax(R), handle, False
    try:
        import scipy  # noqa: F401
    except ImportError:
        print("Saturation fit skipped: it needs scipy (pip install scipy).")
        return np.nanmax(R), handle, False
    top = np.nanmax(P_all) if SATURATION_FIT_MAX_MW is None else min(SATURATION_FIT_MAX_MW, np.nanmax(P_all))
    k = (P_all >= (FIT_MIN_MW or 0)) & (P_all <= top)
    print(f"Saturation fits, {k.sum()} points from {FIT_MIN_MW or 0:g} to {top:.3g} mW (% off: each point vs the fit):")
    fits = {}
    for model in SATURATION_MODELS:
        fits[model] = fit = saturation_fit(P_all[k], R_all[k], model, slope)
        mark = "*" if model == SATURATION_MODEL else " "
        if fit:
            print(f" {mark}{model:<15} rms {fit[1]:5.2f} %  worst {fit[2]:5.2f} %   {describe(model, fit[0])}")
        else:
            print(f" {mark}{model:<15} did not converge")
    fit = fits.get(SATURATION_MODEL)
    extrapolated = False
    if fit:
        params = fit[0]
        f, _, equation, _ = SATURATION_MODELS[SATURATION_MODEL]
        y = f(x, *params)
        inside = x <= top
        ax.plot(x[inside], y[inside], color=color, lw=2.5, alpha=0.5, zorder=3)
        if (~inside).any():
            ax.plot(x[~inside], y[~inside], ":", color=color, lw=2, zorder=3)
            extrapolated = True
    return np.nanmax(R), handle, extrapolated


def style_key():
    """Gray legend entries saying what each line style is, once for every sweep."""
    from matplotlib.lines import Line2D
    gray = dict(color="gray")
    key = [Line2D([], [], ls="--", lw=1, label=f"linear fit, {FIT_POINTS} lowest points", **gray)]
    if SATURATION_MODEL:
        top = "" if SATURATION_FIT_MAX_MW is None else f", up to {SATURATION_FIT_MAX_MW:g} mW"
        key.append(Line2D([], [], lw=2.5, alpha=0.5, label=f"{SATURATION_MODEL} fit{top}", **gray))
    return key


def plot_deviation(ax_abs, ax_pct, path, meta, c, color):
    """One sweep's counts lost to saturation — its linear fit minus the data, in
    counts/s and in % of the line — against the measured count rate."""
    P, R = c["power_W"] * 1e3, c["count_rate"]
    shown = np.ones_like(P, bool) if PLOT_MAX_MW is None else P <= PLOT_MAX_MW
    P, R = P[shown], R[shown]
    order = np.argsort(R)
    P, R = P[order], R[order]
    slope, offset = linear_fit(c["power_W"] * 1e3, c["count_rate"], FIT_POINTS)
    line = slope * P + offset
    name = f"{meta.get('wavelength_nm', '?').removesuffix('.0')} nm: {os.path.basename(path)}"
    ax_abs.plot(R / 1e6, (line - R) / 1e6, "o-", ms=3, lw=1, color=color, label=name)
    pct = (line - R) / line * 100
    ax_pct.plot(R / 1e6, pct, "o-", ms=3, lw=1, color=color, label=name)
    return pct[R > 0.02 * np.nanmax(R)]     # for the % axis' range: near zero counts, % runs wild


def plot_correction(ax_abs, ax_pct, top):
    """The Quantum Yield app's saturation correction, C0 = C / (1 − τC), as the counts
    it says are lost at each measured rate C: C0 − C = τC² / (1 − τC), and τC of C0."""
    C = np.linspace(0, top, 400)
    C = C[C * DEAD_TIME_S < 0.95]                       # it has no answer at τC ≥ 1
    label = f"QY app's correction: C0 = C / (1 − τC), τ = {DEAD_TIME_S * 1e9:.3g} ns"
    style = dict(color="black", lw=2, ls="--", alpha=0.8, zorder=4, label=label)
    ax_abs.plot(C / 1e6, DEAD_TIME_S * C ** 2 / (1 - DEAD_TIME_S * C) / 1e6, **style)
    ax_pct.plot(C / 1e6, DEAD_TIME_S * C * 100, **style)


# ---- The correction, fitted (C the measured rate, C0 the linear fit's: the true rate) -----------
def app_factor(C):
    """C0 / C by the QY app's correction (NaN at τC ≥ 1)."""
    loss = DEAD_TIME_S * C
    return np.where(loss < 1, 1 / np.where(loss < 1, 1 - loss, 1), np.nan)


def two_factor(C, tau, beta):
    """C0 / C by the two-parameter correction, C0 = C·(1 + τC + βC²)."""
    return 1 + tau * C + beta * C ** 2


def sweep_points(c):
    """(P, C) of a sweep's points used for the correction: shown, from FIT_MIN_MW,
    counting, up to CORRECTION_FIT_MAX_MCPS; sorted by C."""
    P, R = c["power_W"] * 1e3, c["count_rate"]
    keep = np.isfinite(P) & np.isfinite(R) & (R > 0) & (P >= (FIT_MIN_MW or 0))
    if PLOT_MAX_MW is not None:
        keep &= P <= PLOT_MAX_MW
    if CORRECTION_FIT_MAX_MCPS is not None:
        keep &= R <= CORRECTION_FIT_MAX_MCPS * 1e6
    order = np.argsort(R[keep])
    return P[keep][order], R[keep][order]


# Each correction is judged against straight lines fitted with it — every sweep's own C0 = a·P + b —
# not the line through the lowest points, which are already ~1 % saturated and bias it.
def lines_for(runs, factor):
    """[(a, b)] per sweep: the straight line the rates corrected by factor (C -> C0/C)
    fall on best, each point weighed by its relative error."""
    lines = []
    for _, _, c in runs:
        P, C = sweep_points(c)
        C0 = C * factor(C)
        ok = np.isfinite(C0)
        A = np.column_stack([P[ok], np.ones(ok.sum())]) / C0[ok, None]
        (a, b), *_ = np.linalg.lstsq(A, np.ones(ok.sum()), rcond=None)
        lines.append((a, b))
    return lines


def errors(runs, factor, lines):
    """Per sweep, (C, % error): the corrected rate minus its line, % of the line."""
    out = []
    for (_, _, c), (a, b) in zip(runs, lines):
        P, C = sweep_points(c)
        line = a * P + b
        out.append((C, (C * factor(C) - line) / line * 100))
    return out


def rms(err):
    e = np.concatenate([e for _, e in err])
    e = e[np.isfinite(e)]
    return float(np.sqrt(np.mean(e ** 2))) if len(e) else np.nan


def correction_fit(runs):
    """(τ, β, lines) of C0 = C·(1 + τC + βC²) through every sweep's points at once, each
    sweep's line a·P + b fitted with it: C + τC² + βC³ = a·P + b is linear in τ, β and
    each a, b, so one least squares (each point weighed by 1/C, its relative error)."""
    pts = [sweep_points(c) for _, _, c in runs]
    n = sum(len(C) for _, C in pts)
    A, y, row = np.zeros((n, 2 + 2 * len(pts))), np.zeros(n), 0
    for i, (P, C) in enumerate(pts):
        s = slice(row, row + len(C))
        A[s, 0], A[s, 1] = C, C ** 2                    # τC² / C, βC³ / C
        A[s, 2 + 2 * i], A[s, 3 + 2 * i] = -P / C, -1 / C
        y[s] = -1.0
        row += len(C)
    scale = np.linalg.norm(A, axis=0)                   # C² next to P/C: ~20 decades apart, so each column to 1
    x, *_ = np.linalg.lstsq(A / scale, y, rcond=None)
    x /= scale
    return x[0], x[1], [(x[2 + 2 * i], x[3 + 2 * i]) for i in range(len(pts))]


def best_app_tau(runs):
    """The app's form, C0 = C / (1 − τC), with τ refitted the same way (a scan of τ,
    each sweep's line fitted at each)."""
    def cost(tau):
        f = lambda C: 1 / (1 - tau * C)                 # noqa: E731
        return rms(errors(runs, f, lines_for(runs, f)))
    top = max(np.nanmax(sweep_points(c)[1]) for _, _, c in runs)
    taus = np.linspace(0, 0.9 / top, 400)
    tau = taus[np.argmin([cost(t) for t in taus])]
    fine = np.linspace(max(0, tau - taus[1]), tau + taus[1], 200)
    return float(fine[np.argmin([cost(t) for t in fine])])


def report_fit(runs, models):
    """Each correction's error (corrected rate minus its sweep's line, % of it), rms and
    worst, per sweep and over all of them, in bands of the measured rate.
    models: [(name, factor, lines)]."""
    bands = [10e6, 20e6, None]
    head = "  ".join(f"{'≤ %g Mcps' % (b / 1e6) if b else 'all':>17}" for b in bands)
    print(f"  error, rms / worst % (corrected − its line, of the line):\n  {'':<26}{head}")
    errs = [(name, errors(runs, f, lines)) for name, f, lines in models]
    names = [f"{m.get('wavelength_nm', '?').removesuffix('.0')} nm: {os.path.basename(p)}" for p, m, _ in runs]
    for i, sweep in enumerate(names + ["all"]):
        print(f"  {sweep}")
        for model, err in errs:
            pts = err if sweep == "all" else [err[i]]
            C = np.concatenate([c for c, _ in pts])
            e = np.concatenate([e for _, e in pts])
            cells = []
            for b in bands:
                k = np.isfinite(e) & ((C <= b) if b else True)
                cells.append(f"{np.sqrt(np.mean(e[k] ** 2)):6.2f} / {np.max(np.abs(e[k])):5.2f}" if k.any()
                             else f"{'—':>15}")
            print(f"    {model:<24}{'  '.join(f'{c:>17}' for c in cells)}")


def plot_two_correction(ax_abs, ax_pct, top, tau, beta):
    """The two-parameter correction as the counts it says are lost at each measured rate."""
    C = np.linspace(0, top, 400)
    lost = C * (two_factor(C, tau, beta) - 1)
    label = f"two-parameter fit: C0 = C·(1 + τC + βC²), τ = {tau * 1e9:.3g} ns, β = {beta * 1e18:.3g} ns²"
    style = dict(color="black", lw=2.5, alpha=0.45, zorder=4, label=label)
    ax_abs.plot(C / 1e6, lost / 1e6, **style)
    ax_pct.plot(C / 1e6, lost / (C + lost) * 100, **style)


def plot_residuals(ax, runs, colors, two, app):
    """Each sweep after each correction: the corrected rate minus its line, % of it.
    two, app: per sweep (C, % error)."""
    for i, ((_, meta, _), (C, e2), (Ca, ea)) in enumerate(zip(runs, two, app)):
        color = colors[i % len(colors)]
        name = f"{meta.get('wavelength_nm', '?').removesuffix('.0')} nm"
        ax.plot(C / 1e6, e2, "o-", ms=3, lw=1, color=color, label=f"{name}, two-parameter")
        ax.plot(Ca / 1e6, ea, ":", lw=1.2, color=color, alpha=0.7, label=f"{name}, app's")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")     # the equations' ·, −, τ through a pipe on Windows
    picked = sys.argv[1:] or pick_files()
    runs = []
    for path in picked:
        found = counts_file(os.path.abspath(path))
        if found is None:
            print(f"{os.path.basename(path)}: no counts file for this power run — skipped.")
            continue
        if any(found == r[0] for r in runs):            # a counts file and its power file both picked
            continue
        meta, cols = load(found)
        if "count_rate" not in cols:
            print(f"{os.path.basename(found)}: no count_rate column — skipped.")
            continue
        runs.append((found, meta, cols))
    if not runs:
        return
    fig, ax = plt.subplots(num="Counts vs power")
    colors = plt.rcParams["axes.prop_cycle"].by_key()["color"]
    drawn = [plot_counts(ax, *run, colors[i % len(colors)]) for i, run in enumerate(runs)]
    top = max(d[0] for d in drawn)
    ax.set_ylim(0, top * 1.1)
    ax.set_xlabel("Power (mW)")
    ax.set_ylabel("Count rate (counts/s, dark subtracted)")
    ax.set_title("Counts vs power" if len(runs) > 1 else runs[0][1].get("started", ""))
    ax.grid(alpha=0.3)
    key = style_key()
    if any(d[2] for d in drawn):
        from matplotlib.lines import Line2D
        key.append(Line2D([], [], ls=":", lw=2, color="gray", label="extrapolated"))
    ax.legend(handles=[d[1] for d in drawn] + key, fontsize="small")
    fig.tight_layout()

    fig, (ax_abs, ax_pct, ax_res) = plt.subplots(3, 1, sharex=True, num="Linear fit − data vs count rate",
                                                 figsize=(10, 10), height_ratios=[1, 1, 0.8])
    pct = np.concatenate([plot_deviation(ax_abs, ax_pct, *run, colors[i % len(colors)])
                          for i, run in enumerate(runs)])
    shown_top = max(np.nanmax(c["count_rate"] if PLOT_MAX_MW is None
                              else c["count_rate"][c["power_W"] * 1e3 <= PLOT_MAX_MW]) for _, _, c in runs)
    plot_correction(ax_abs, ax_pct, shown_top)
    tau, beta, two_lines = correction_fit(runs)
    two = lambda C: two_factor(C, tau, beta)            # noqa: E731
    tau1 = best_app_tau(runs)
    refit = lambda C: 1 / (1 - tau1 * C)                # noqa: E731
    print(f"\nCorrection fits over {len(runs)} sweep(s), points from {FIT_MIN_MW or 0:g} mW"
          f"{f' up to {CORRECTION_FIT_MAX_MCPS:g} Mcps' if CORRECTION_FIT_MAX_MCPS else ''}, "
          f"each sweep's line fitted with each:")
    print(f"  app's            C0 = C / (1 − τC),     τ = {DEAD_TIME_S * 1e9:.4g} ns")
    print(f"  app's, refitted  C0 = C / (1 − τC),     τ = {tau1 * 1e9:.4g} ns")
    print(f"  two-parameter    C0 = C·(1 + τC + βC²), τ = {tau * 1e9:.4g} ns, β = {beta * 1e18:.4g} ns²")
    models = [("app's", app_factor, lines_for(runs, app_factor)), ("app's, refitted", refit, lines_for(runs, refit)),
              ("two-parameter", two, two_lines)]
    report_fit(runs, models)
    plot_two_correction(ax_abs, ax_pct, shown_top, tau, beta)
    plot_residuals(ax_res, runs, colors, errors(runs, two, two_lines), errors(runs, *models[0][1:]))
    if CORRECTION_FIT_MAX_MCPS is not None:
        ax_res.axvline(CORRECTION_FIT_MAX_MCPS, color="gray", lw=1, ls="--")
    ax_res.set_ylabel("Corrected − its line (% of line)")
    ax_res.set_title("After correction, each sweep's line fitted with it: solid two-parameter, dotted the app's",
                     fontsize="medium")
    ax_res.axhline(0, color="black", lw=0.8)
    ax_res.grid(alpha=0.3)
    ax_res.legend(fontsize="x-small", ncol=2)
    if np.isfinite(pct).any():
        lo, hi = np.nanmin(pct), np.nanmax(pct)
        pad = 0.1 * (hi - lo) + 0.5
        ax_pct.set_ylim(lo - pad, hi + pad)
    ax_abs.set_ylabel("Linear fit − data (Mcps)")
    ax_abs.set_title(f"Counts lost to saturation (linear fit through the {FIT_POINTS} lowest points from {FIT_MIN_MW or 0:g} mW)")
    ax_pct.set_ylabel("Linear fit − data (% of fit)")
    ax_res.set_xlabel("Measured count rate (Mcps, dark subtracted)")
    for a in (ax_abs, ax_pct):
        a.axhline(0, color="black", lw=0.8)
        a.grid(alpha=0.3)
    ax_abs.legend(fontsize="small")
    fig.tight_layout()
    plt.show()


if __name__ == "__main__":
    main()
