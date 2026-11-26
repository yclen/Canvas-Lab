"""plot_qy_sweep.py — saved Quantum Yield sweeps in three matplotlib windows: counts vs
power, quantum yield vs power, and the log-log slope of counts vs power,
d log(counts) / d log(power), any number of sweeps overlaid (one color each).

    python scripts/plot_qy_sweep.py                       # pick files in a dialog (Ctrl-click for several)
    python scripts/plot_qy_sweep.py experiments/quantum_yield/2026-10-30/qysweep_172856_PdTPTBP+Perylene

Pick the qysweep_….csv the Quantum Yield window saves (its QY vs power tab), or
the folder it's in. Each point's numbers are the window's own, as saved: the
count rate measured (dark subtracted) and as used (corrected for the detector's
saturation, if that was on), and the quantum yield with its spread. The header's
one QY (the mean of the points up to qy_rate_limit_cps) is drawn dashed.

THE SLOPE (local_slope) — of the count rate as used (corrected): 1 where the
emission grows linearly with the power, 2 where it grows as its square. The
noisy start is left out: points whose count rate is under SLOPE_MIN_SNR times
its own spread (and outside POWER_MIN_MW – POWER_MAX_MW). At each remaining
point a straight line is fitted, in log-log, to the points within
SLOPE_WINDOW_DEC decades of it (weighted by their spread): its slope is the
point's slope, with an uncertainty from the fit (scaled up by the scatter when
that's bigger than the error bars say). No model of the curve is assumed — the
window is the smoothing: wider, smoother, but sharp bends are blurred. The fitted
lines' values are drawn on the counts plot (SHOW_SLOPE_FIT), to see what was
differentiated.

THE FITS (QY_MODELS, fit_all) — models of QY vs absorbed power, each fitted to
the same points (from FIT_MIN_MW, up to the header's count-rate limit, weighed
by their spread; yields and powers bounded at 0), from several starting points.
The terminal ranks them by AIC (χ² + 2·k: lower is better, a parameter has to
earn its keep) with each one's asymptote and its rms misfit per decade of power;
a window per sweep draws the FIT_SHOW_BEST best, and below, each one's misfit;
the QY vs power figure draws the QY_PLOT_FITS best over each sweep's points.
AIC follows χ², so the high-power points (the smallest spreads) dominate it —
read the misfit per decade too, and how much the asymptotes of the good fits
differ: that, not one fit's ±, is how well the asymptote is known.

Set up the plots in PARAMETERS below.
"""

import csv
import glob
import os
import sys

import matplotlib.pyplot as plt
import numpy as np

# ---- PARAMETERS ----------------------------------------------------------------------------
POWER_AXIS = "absorbed"         # "absorbed" or "input": the power on both plots' x axes
POWER_MIN_MW = 0.01         # plot only points from this power (mW, on POWER_AXIS); None: from the lowest
POWER_MAX_MW = 1.6            # ... up to this one; None: to the highest
LOG_POWER = False               # a log power axis (both plots)
LOG_COUNTS = False              # a log count-rate axis
LOG_QY = False                  # a log quantum-yield axis
COUNTS = "both"                 # "used" (corrected, as the yield used them), "measured", or "both" — a sweep
                                # run without the saturation correction gets one line (they are the same)
QY_PERCENT = True               # the yield in % (else as a fraction)
ERROR_BARS = True               # the count rate's spread (and the yield's, from it)
SHOW_ONE_QY = False              # the sweep's one QY (its points up to qy_rate_limit_cps), dashed
SHOW_RATE_LIMIT = True          # on the counts plot: the count rate the one QY's points end at (if in view)
SLOPE_MIN_SNR = 10              # the slope leaves out points whose count rate is under this × its spread
SLOPE_WINDOW_DEC = 0.2          # ... and fits a line to the points within ± this many decades of power
SLOPE_LOG_POWER = True          # the slope plot's power axis in log (a slope per decade reads best there)
SHOW_SLOPE_FIT = False          # the smoothed counts the slope comes from, on the counts plot
FIT_MODELS = "all"              # the QY fits to compare (keys of QY_MODELS), "all", or None for none
FIT_MIN_MW = None               # fit only points from this absorbed power (mW); None: every point with a spread
FIT_SHOW = None                 # the models drawn in the fits window (None: the FIT_SHOW_BEST best, by AIC)
FIT_SHOW_BEST = 4
QY_PLOT_FITS = 0                # on the QY vs power figure: that many best fits per sweep, a list of names, or 0
FIT_STYLES = ["-", "--", "-.", (0, (1, 1))]     # their line styles, best first
SHOW_ASYMPTOTE = False          # on the QY vs power figure: the best fit's projected asymptote, dotted
# ---------------------------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "experiments", "quantum_yield")
sys.path.insert(0, os.path.join(HERE, ".."))
from quantum_yield import tta_share  # noqa: E402  (the Quantum Yield app's TTA models)


def _plain(P, t):
    return tta_share(P, t, "plain")


def _gauss(P, t):
    return tta_share(P, t, "gaussian")


# THE FITS — QY vs absorbed power P (mW). name: (function, parameter names, the
# asymptote from the parameters, starting points [(…), …] from the data's powers).
# Every model is fitted to the same points, weighed by their spread, from each
# starting point; the best is kept. The terminal ranks them by AIC (χ² + 2·k), with
# the asymptote, and the rms misfit per decade of power; the fits window draws them.
QY_MODELS = {
    # triplet-triplet annihilation, a flat beam (quantum_yield.py, THE ASYMPTOTE)
    "TTA": (lambda P, a, t: a * _plain(P, t), ["Φ∞", "P_th"], lambda a, t: a,
            lambda ts: [(1, t) for t in ts]),
    # the same, averaged over a Gaussian beam's profile
    "TTA gauss": (lambda P, a, t: a * _gauss(P, t), ["Φ∞", "P_th"], lambda a, t: a,
                  lambda ts: [(1, t) for t in ts]),
    # + a part of the emission that doesn't depend on power (another emitter, leakage)
    "TTA + floor": (lambda P, a, t, c: a * _plain(P, t) + c, ["Φ_TTA", "P_th", "Φ0"], lambda a, t, c: a + c,
                    lambda ts: [(1, t, 0.1) for t in ts]),
    "TTA gauss + floor": (lambda P, a, t, c: a * _gauss(P, t) + c, ["Φ_TTA", "P_th", "Φ0"],
                          lambda a, t, c: a + c, lambda ts: [(1, t, 0.1) for t in ts]),
    # + k/P: a constant error in the count rate (the dark's) — its share of the yield falls as 1/P
    "TTA + offset/P": (lambda P, a, t, k: a * _plain(P, t) + k / P, ["Φ∞", "P_th", "k"], lambda a, t, k: a,
                       lambda ts: [(1, t, 0) for t in ts]),
    "TTA + floor + offset/P": (lambda P, a, t, c, k: a * _plain(P, t) + c + k / P, ["Φ_TTA", "P_th", "Φ0", "k"],
                               lambda a, t, c, k: a + c, lambda ts: [(1, t, 0.1, 0) for t in ts]),
    "TTA gauss + floor + offset/P": (lambda P, a, t, c, k: a * _gauss(P, t) + c + k / P,
                                     ["Φ_TTA", "P_th", "Φ0", "k"], lambda a, t, c, k: a + c,
                                     lambda ts: [(1, t, 0.1, 0) for t in ts]),
    # empirical: a rise of any steepness n (n = 2 ≈ TTA's start), no physics
    "Hill": (lambda P, a, t, n: a * (P / t) ** n / (1 + (P / t) ** n), ["Φ∞", "P_half", "n"], lambda a, t, n: a,
             lambda ts: [(1, t, n) for t in ts for n in (0.5, 1, 2)]),
    # two TTA populations (a sample, or a beam, of two kinds), each with its threshold
    "two TTA": (lambda P, a, t, b, u: a * _plain(P, t) + b * _plain(P, u), ["Φ1", "P_th1", "Φ2", "P_th2"],
                lambda a, t, b, u: a + b, lambda ts: [(0.5, t, 0.5, u) for t in ts for u in ts if u > t]),
}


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
    columns = {k: np.array([number(r[k]) for r in rows]) for k in rows[0]} if rows else {}
    return meta, columns


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return np.nan


def sweep_file(path):
    """The qysweep_….csv for a picked path (a folder: the one inside it), or None."""
    if os.path.isdir(path):
        found = sorted(glob.glob(os.path.join(path, "qysweep_*.csv")))
        return found[0] if found else None
    return path if os.path.basename(path).startswith("qysweep_") else None


def pick_files():
    from tkinter import Tk, filedialog
    root = Tk()
    root.withdraw()
    paths = filedialog.askopenfilenames(title="Open Quantum Yield sweeps (Ctrl-click for several)",
                                        initialdir=os.path.normpath(DATA_DIR),
                                        filetypes=[("QY sweeps", "qysweep_*.csv"), ("CSV", "*.csv")])
    root.destroy()
    return list(paths)


def label(path, meta):
    name = meta.get("name") or os.path.basename(os.path.dirname(path))
    nm = meta.get("excitation_nm", "?").removesuffix(".0")
    return f"{name}, {nm} nm ({meta.get('saved', '')[5:16]})"


def shown(c):
    """The points to plot: a power on POWER_AXIS, within POWER_MIN_MW – POWER_MAX_MW."""
    p = c[f"{POWER_AXIS}_power_W"] * 1e3
    ok = np.isfinite(p)
    if POWER_MIN_MW is not None:
        ok &= p >= POWER_MIN_MW
    if POWER_MAX_MW is not None:
        ok &= p <= POWER_MAX_MW
    order = np.argsort(p[ok])
    return np.flatnonzero(ok)[order]


def local_slope(c):
    """d log(counts) / d log(power) of the count rate as used (see THE SLOPE): (power mW,
    slope, its uncertainty, the fitted count rate there) at each point used, or None."""
    i = shown(c)
    p = c[f"{POWER_AXIS}_power_W"][i] * 1e3
    counts = c["count_rate_used"][i] if "count_rate_used" in c else c["count_rate"][i]
    spread = c["count_rate_std"][i]
    ok = (counts > 0) & (p > 0) & np.isfinite(spread) & (counts >= SLOPE_MIN_SNR * spread)
    if ok.sum() < 4:
        return None
    x, y = np.log10(p[ok]), np.log10(counts[ok])
    sy = np.maximum(spread[ok] / counts[ok] / np.log(10), 1e-5)    # the spread of log10(counts)
    slope, err, fit = (np.full(len(x), np.nan) for _ in range(3))
    for k, x0 in enumerate(x):
        j = np.abs(x - x0) <= SLOPE_WINDOW_DEC
        if j.sum() < 4:
            continue
        w = 1 / sy[j] ** 2
        dx = x[j] - x0
        mx, my = np.average(dx, weights=w), np.average(y[j], weights=w)
        sxx = (w * (dx - mx) ** 2).sum()
        b = (w * (dx - mx) * (y[j] - my)).sum() / sxx
        chi2 = (w * (y[j] - my - b * (dx - mx)) ** 2).sum() / (j.sum() - 2)
        slope[k], err[k] = b, np.sqrt(max(1.0, chi2) / sxx)
        fit[k] = 10 ** (my - b * mx)                    # the line's value at this point
    return 10 ** x, slope, err, fit


def plot_slope(ax, path, meta, c, color):
    s = local_slope(c)
    if s is None:
        print(f"{label(path, meta)}: too few points above the noise for a slope")
        return
    p, slope, err, _ = s
    ax.plot(p, slope, "o-", ms=3, lw=1.2, color=color, label=label(path, meta))
    ax.fill_between(p, slope - err, slope + err, color=color, alpha=0.2, lw=0)
    good = np.isfinite(slope)
    if good.any():
        print(f"  slope ({label(path, meta)}): {slope[good][0]:.2f} at {p[good][0]:.3g} mW  →  "
              f"{slope[good][-1]:.2f} at {p[good][-1]:.3g} mW  ({good.sum()} points, from {p[0]:.3g} mW)")


def plot_counts(ax, path, meta, c, color):
    i = shown(c)
    p = c[f"{POWER_AXIS}_power_W"][i] * 1e3
    err = c["count_rate_std"][i] if ERROR_BARS else None
    name = label(path, meta)
    # Without the saturation correction the rate used IS the rate measured: one line, not two.
    corrected = meta.get("saturation_correction") == "on" and "count_rate_used" in c
    two = COUNTS == "both" and corrected
    if COUNTS in ("measured", "both") or not corrected:
        ax.errorbar(p, c["count_rate"][i], yerr=err, fmt="o-", ms=3, lw=1, capsize=2, color=color,
                    label=f"{name}: measured" if two else name)
    if corrected and COUNTS in ("used", "both"):
        ax.plot(p, c["count_rate_used"][i], "--" if two else "o-", ms=3, lw=1.2, color=color,
                label=(f"{name}: " if two else name + ", ") + "corrected for saturation")
    s = local_slope(c) if SHOW_SLOPE_FIT else None
    if s is not None:
        ax.plot(s[0], s[3], "-", lw=3, alpha=0.35, color=color, label=f"{name}: the slope's fit")


def plot_qy(ax, path, meta, c, color, fits=()):
    """One sweep's yields, and (QY_PLOT_FITS) its fits over the points fitted, in its color —
    one line style per model — with the best one's asymptote dotted (SHOW_ASYMPTOTE). Returns its legend
    handles in order: the points, the fit(s), the asymptote."""
    i = shown(c)
    p = c[f"{POWER_AXIS}_power_W"][i] * 1e3
    scale = 100 if QY_PERCENT else 1
    qy = c["quantum_yield"][i] * scale
    err = c["quantum_yield_std"][i] * scale if ERROR_BARS else None
    drawn = [nf for nf in fits if nf[0] in QY_PLOT_FITS] if isinstance(QY_PLOT_FITS, (list, tuple)) \
        else list(fits[:QY_PLOT_FITS or 0])
    # with a fit drawn, the points stand alone under it; without one, they're joined by a line
    handles = [ax.errorbar(p, qy, yerr=err, fmt="o" if drawn else "o-", ms=3, lw=1, capsize=2,
                           color=color, alpha=0.7 if drawn else 1, label=label(path, meta))]
    if drawn:
        P = fit_points(c)[0]
        x = np.geomspace(P.min(), P.max(), 400) if LOG_POWER else np.linspace(P.min(), P.max(), 400)
        per = np.nanmedian(c[f"{POWER_AXIS}_power_W"] / c["absorbed_power_W"])    # this axis' power per absorbed
        for k, (n, fit) in enumerate(drawn):            # the best is "fit"; any more say which model
            handles += ax.plot(x * per, QY_MODELS[n][0](x, *fit["params"]) * scale, FIT_STYLES[k % len(FIT_STYLES)],
                               color=color, lw=2, label="  fit" if k == 0 else f"  fit ({n})")
        unit = " %" if QY_PERCENT else ""
    if drawn and SHOW_ASYMPTOTE:
        handles.append(ax.axhline(drawn[0][1]["asymptote"] * scale, color=color, ls=":", lw=1.2,
                                  label=f"  projected asymptote: {drawn[0][1]['asymptote'] * scale:.3g}{unit}"))
    one = number(meta.get("qy_linear_range"))
    if SHOW_ONE_QY and np.isfinite(one):
        spread = number(meta.get("qy_linear_range_std")) * scale
        limit = number(meta.get("qy_rate_limit_cps"))
        handles.append(ax.axhline(one * scale, color=color, ls="--", lw=1,
                                  label=f"  one QY: {one * scale:.4g}{' %' if QY_PERCENT else ''}"
                                  + (f" ± {spread:.2g}" if np.isfinite(spread) else "")
                                  + f" ({meta.get('qy_linear_range_points', '?')} points up to {limit / 1e6:g} Mcps)"))
    return handles


def fit_points(c):
    """(P mW absorbed, QY, its spread) of the points the fits use: in POWER_MIN_MW –
    POWER_MAX_MW (on the absorbed axis), from FIT_MIN_MW, and with a spread."""
    p = c["absorbed_power_W"] * 1e3
    q, s = c["quantum_yield"], c["quantum_yield_std"]
    ok = np.isfinite(p) & (p > 0) & np.isfinite(q) & np.isfinite(s) & (s > 0)
    if POWER_MIN_MW is not None and POWER_AXIS == "absorbed":
        ok &= p >= POWER_MIN_MW
    if POWER_MAX_MW is not None and POWER_AXIS == "absorbed":
        ok &= p <= POWER_MAX_MW
    if FIT_MIN_MW is not None:
        ok &= p >= FIT_MIN_MW
    return p[ok], q[ok], s[ok]


def fit_model(name, P, q, s):
    """{"params", "errors", "asymptote", "asymptote_err", "chi2", "aic", "reached"} of one
    QY_MODELS model fitted to (P, q ± s) from each of its starting points (the best
    kept), or None if none converged."""
    from scipy.optimize import curve_fit
    f, names, asym, starts = QY_MODELS[name]
    ts = np.geomspace(P.min(), P.max(), 9)
    qmax = np.nanpercentile(q, 95)
    # yields and powers can't be negative (else two terms cancel, each absurd); k (an offset) can
    lower = [0.0 if n.startswith(("Φ", "P_")) else -np.inf for n in names]
    lower = [1e-12 if n.startswith("P_") else v for n, v in zip(names, lower)]
    best = None
    for start in starts(ts):
        p0 = [v * qmax if n.startswith("Φ") else v for n, v in zip(names, start)]
        p0 = [max(v, lo * 10) if np.isfinite(lo) and lo > 0 else v for v, lo in zip(p0, lower)]
        try:
            with np.errstate(all="ignore"):
                params, cov = curve_fit(f, P, q, p0=p0, sigma=s, maxfev=20000, bounds=(lower, np.inf))
        except (RuntimeError, ValueError):
            continue
        r = (q - f(P, *params)) / s
        chi2 = float(np.sum(r ** 2))
        if np.isfinite(chi2) and (best is None or chi2 < best[0]):
            best = (chi2, params, cov)
    if best is None:
        return None
    chi2, params, cov = best
    k = len(params)
    with np.errstate(all="ignore"):                    # the asymptote's error: its gradient through the covariance
        a0 = asym(*params)
        grad = np.array([(asym(*(params + np.eye(k)[i] * abs(v) * 1e-6 + np.eye(k)[i] * 1e-30)) - a0)
                         / (abs(v) * 1e-6 + 1e-30) for i, v in enumerate(params)])
        a_err = float(np.sqrt(grad @ cov @ grad)) if np.all(np.isfinite(cov)) else np.nan
        reached = float(f(P.max(), *params) / a0) if a0 else np.nan
    return {"params": params, "errors": np.sqrt(np.diag(cov)) if np.all(np.isfinite(cov)) else np.full(k, np.nan),
            "asymptote": float(a0), "asymptote_err": a_err, "chi2": chi2, "dof": len(P) - k,
            "aic": chi2 + 2 * k, "reached": reached}


def decade_misfit(P, q, model):
    """rms of (data − model) in % of yield, per decade of absorbed power: [(lo mW, hi mW, rms, n)]."""
    out = []
    for e in range(int(np.floor(np.log10(P.min()))), int(np.ceil(np.log10(P.max())))):
        j = (P >= 10 ** e) & (P < 10 ** (e + 1))
        if j.any():
            out.append((10 ** e, 10 ** (e + 1), float(np.sqrt(np.mean((q[j] - model[j]) ** 2))) * 100, int(j.sum())))
    return out


def fit_all(path, meta, c):
    """Every chosen model fitted to one sweep, printed ranked by AIC; returns [(name, fit)] best first."""
    names = list(QY_MODELS) if FIT_MODELS == "all" else list(FIT_MODELS or [])
    if not names:
        return []
    try:
        import scipy  # noqa: F401
    except ImportError:
        print("QY fits skipped: they need scipy (pip install scipy).")
        return []
    P, q, s = fit_points(c)
    if len(P) < 6:
        print(f"{label(path, meta)}: too few points to fit")
        return []
    fits = [(n, fit_model(n, P, q, s)) for n in names]
    for n, fit in fits:
        if fit is None:
            print(f"  {n}: did not converge")
    fits = sorted([(n, f) for n, f in fits if f], key=lambda nf: nf[1]["aic"])
    best = fits[0][1]["aic"] if fits else 0
    print(f"\nQY fits, {label(path, meta)}: {len(P)} points, {P.min():.3g} – {P.max():.3g} mW absorbed "
          f"(QY in %, P in mW; misfit: rms of data − fit, % of yield, per decade of power)")
    decades = decade_misfit(P, q, q)
    head = "".join(f"{f'{lo:g}–{hi:g}':>11}" for lo, hi, _, _ in decades)
    print(f"  {'model':<29}{'ΔAIC':>8}{'χ²/dof':>9}{'asymptote':>18}{'top at':>8}   misfit per decade:{head}")
    for n, fit in fits:
        f = QY_MODELS[n][0]
        mis = "".join(f"{r:11.3f}" for _, _, r, _ in decade_misfit(P, q, f(P, *fit["params"])))
        asym = f"{fit['asymptote'] * 100:.4g} ± {fit['asymptote_err'] * 100:.2g}"
        print(f"  {n:<29}{fit['aic'] - best:8.1f}{fit['chi2'] / fit['dof']:9.1f}{asym:>18}{fit['reached']:8.0%}"
              f"{'':>21}{mis}")
        parts = [f"{pn} = {v * 100:.4g} %" if pn.startswith("Φ") else f"{pn} = {v * 1e3:.4g} µW"
                 if pn.startswith("P_") else f"{pn} = {v:.4g}" for pn, v in zip(QY_MODELS[n][1], fit["params"])]
        print(f"  {'':<29}{', '.join(parts)}")
    return fits


def plot_fits(ax, ax_res, path, meta, c, fits, color_of):
    """One sweep's points and its fits (log power); below, each fit's misfit in % of yield."""
    P, q, s = fit_points(c)
    ax.errorbar(P, q * 100, yerr=s * 100, fmt="o", ms=3, capsize=2, color="black", alpha=0.6,
                label=f"{label(path, meta)}: the points fitted")
    show = FIT_SHOW if FIT_SHOW is not None else [n for n, _ in fits[:FIT_SHOW_BEST]]
    x = np.geomspace(P.min(), P.max(), 400)
    for n, fit in fits:
        if n not in show:
            continue
        f = QY_MODELS[n][0]
        color = color_of[n]
        ax.plot(x, f(x, *fit["params"]) * 100, lw=2, color=color,
                label=f"{n}: asymptote {fit['asymptote'] * 100:.4g} %, χ²/dof {fit['chi2'] / fit['dof']:.3g}")
        ax.axhline(fit["asymptote"] * 100, color=color, ls=":", lw=1)
        ax_res.plot(P, (q - f(P, *fit["params"])) * 100, "o-", ms=2.5, lw=1, color=color, label=n)


def print_summary(path, meta, c):
    print(f"\n{label(path, meta)}\n  {path}")
    for key in ("absorbed_fraction", "absorbed_share_used", "excitation_nm", "eta_mean", "saturation_correction", "qy_linear_range",
                "qy_linear_range_std", "qy_linear_range_points"):
        if key in meta:
            print(f"  {key}: {meta[key]}")
    i = shown(c)
    if len(i):
        p = c[f"{POWER_AXIS}_power_W"][i] * 1e3
        print(f"  shown: {len(i)} of {len(c['index'])} points, {POWER_AXIS} power {p.min():.4g} – {p.max():.4g} mW")
    else:
        print("  shown: no points in the power range")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    picked = sys.argv[1:] or pick_files()
    runs = []
    for path in picked:
        found = sweep_file(os.path.abspath(path))
        if found is None:
            print(f"{path}: not a qysweep_….csv (or a folder holding one) — skipped.")
            continue
        meta, c = load(found)
        if "quantum_yield" not in c:
            print(f"{os.path.basename(found)}: no quantum_yield column — skipped.")
            continue
        runs.append((found, meta, c))
        print_summary(found, meta, c)
    if not runs:
        return
    colors = plt.rcParams["axes.prop_cycle"].by_key()["color"]
    power_label = f"{POWER_AXIS} power (mW)"

    fig, ax = plt.subplots(num="Counts vs power")
    for k, run in enumerate(runs):
        plot_counts(ax, *run, colors[k % len(colors)])
    if SHOW_RATE_LIMIT:
        limits = {number(m.get("qy_rate_limit_cps")) for _, m, _ in runs} - {np.nan}
        top = ax.get_ylim()[1]
        for limit in sorted(x for x in limits if np.isfinite(x) and x <= top):    # never stretch the axis for it
            ax.axhline(limit, color="gray", ls=":", lw=1, label=f"{limit / 1e6:g} Mcps: the one QY's points end here")
    ax.set_xlabel(power_label)
    ax.set_ylabel("count rate (counts/s, dark subtracted)")
    ax.set_title("Counts vs power")
    ax.set_xscale("log" if LOG_POWER else "linear")
    ax.set_yscale("log" if LOG_COUNTS else "linear")
    ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize="small")
    fig.tight_layout()

    all_fits = [fit_all(*run) for run in runs]          # [(name, fit)] per sweep, best first
    fig, ax = plt.subplots(num="Quantum yield vs power")
    handles = [h for k, (run, fits) in enumerate(zip(runs, all_fits))
               for h in plot_qy(ax, *run, colors[k % len(colors)], fits)]
    ax.set_xlabel(power_label)
    ax.set_ylabel("quantum yield (%)" if QY_PERCENT else "quantum yield")
    ax.set_title("Quantum yield vs power")
    ax.set_xscale("log" if LOG_POWER else "linear")
    ax.set_yscale("log" if LOG_QY else "linear")
    ax.grid(alpha=0.3, which="both")
    ax.legend(handles=handles, fontsize="small")       # each sweep's entries together: points, fit, asymptote
    fig.tight_layout()

    fig, ax = plt.subplots(num="Log-log slope of counts vs power")
    for k, run in enumerate(runs):
        plot_slope(ax, *run, colors[k % len(colors)])
    ax.axhline(1, color="gray", ls="--", lw=1, label="slope 1: linear")
    ax.axhline(2, color="gray", ls=":", lw=1.2, label="slope 2: quadratic")
    lo, hi = ax.get_ylim()
    ax.set_ylim(min(lo, 0.8), max(hi, 2.2))
    ax.set_xlabel(power_label)
    ax.set_ylabel("d log(counts) / d log(power)")
    ax.set_title("Log-log slope of counts vs power")
    ax.set_xscale("log" if SLOPE_LOG_POWER else "linear")
    ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize="small")
    fig.tight_layout()

    color_of = {n: colors[k % len(colors)] for k, n in enumerate(QY_MODELS)}
    for (path, meta, c), fits in zip(runs, all_fits):   # one fits window per sweep: the models compared on it
        if not fits:
            continue
        fig, (ax, ax_res) = plt.subplots(2, 1, sharex=True, num=f"QY fits: {label(path, meta)}",
                                         figsize=(10, 8), height_ratios=[2, 1])
        plot_fits(ax, ax_res, path, meta, c, fits, color_of)
        ax.set_ylabel("quantum yield (%)")
        ax.set_title(f"QY fits (absorbed power; dotted: each fit's asymptote)")
        ax_res.set_ylabel("data − fit (% of yield)")
        ax_res.set_xlabel("absorbed power (mW)")
        ax_res.axhline(0, color="black", lw=0.8)
        for a in (ax, ax_res):
            a.set_xscale("log")
            a.grid(alpha=0.3, which="both")
        ax.legend(fontsize="small")
        fig.tight_layout()
    plt.show()


if __name__ == "__main__":
    main()
