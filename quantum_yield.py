"""quantum_yield.py — a quantum yield from files: an emission spectrum, the detector's
spectral response, and numbers typed in (the count rate, the beam's power). The
engine of the Quantum Yield window (quantum_yield_gui.py), and usable from scripts:

    from quantum_yield import (absorbed_fraction, absorbed_share, absorbed_photon_rate, absorbed_power,
                               emitted_photon_rate, load_emission, load_response)

    em = load_emission("experiments/spectra/2026-10-28/spectrum_001.csv")
    r = load_response("experiments/spectral_response_quick/PLA cap/quick_450-700nm_….csv")
    n_em = emitted_photon_rate(em.nm, em.y, r, counts_per_s=1.18e6, lo=400, hi=520)["rate"]
    a = absorbed_share(raw_W=2.2e-3, blank_W=2.0e-3, sample_W=1.4e-3)   # 27 % of the raw beam absorbed
    n_abs = absorbed_photon_rate(absorbed_power(input_W=5e-3, fraction=a), wavelength_nm=405)
    qy = n_em / n_abs

Nothing here talks to a device: the inputs are files other tools wrote, and numbers.

EMISSION — a spectrum the spectrometer saved (spectrometer_gui.py's Save, or
spectrometer_client's save(): "# key: value" header lines, then wavelength_nm,
intensity at full precision). The part from `lo` (400 nm in the window) to the
cutoff is integrated, trapezoids, with the ends interpolated exactly there
(spectrometer_client.integrate). Always the raw spectrum: binning is for
viewing only.

DETECTOR RESPONSE — a run of scripts/spectral_response_quick.py: its .csv, one
row per wavelength (the columns are that script's COLUMNS: response_per_mW,
response_per_photon, count_net, power_net_mW, …). A wavelength that failed has
blanks; those rows are left out (their note is kept in `skipped`). The run's
folder name (e.g. "PLA cap") is its `group`.

THE MEASUREMENT — the emitted photon rate, from the detector's count rate:

    N_emitted = C_measured * ∫ P(λ) λ dλ / ∫ P(λ) λ η(λ) dλ        (λmin to λmax)

P(λ) is the emission spectrum (power per nm, any scale: it cancels), λ turns it
into photon flux (hc cancels too), η(λ) is the detector's response per photon
(response_per_photon, linearly interpolated between the run's wavelengths) and
C_measured its count rate, dark subtracted. The ratio of the integrals is
1 / η̄, the efficiency averaged over the emission's photons: N = C / η̄.

η per photon IN THE SPHERE: the response run divides its counts by the photons
at the PM100D, but only the power transmission factor's share of those reaches
the sphere (see ABSORPTION), so the window takes η = response_per_photon / that
factor — the counts per photon actually in the sphere, like the emitted ones.
(Without it the factor would count twice, once in N_absorbed and once in η, and
the yield come out 1/factor too high. With it, the factor cancels from the yield
— both powers are the PM100D's — as long as it's the same at the excitation and
across the emission.)

λmin to λmax is the emission's integrated part (lo to the cutoff), in both
integrals. Where it runs past the wavelengths the response was measured at, η
is held at the nearest measured value; `extrapolated` says what share of the
integrated photons that applies to. The raw spectrum is used, on its own
wavelengths.

η's span (eta_span): the lowest and highest η at the response's measured
wavelengths inside λmin–λmax where the emission's photon flux is at least
ETA_SPAN_SHARE (20 %) of its peak — what η̄ could be if the emission sat at
any one of the wavelengths it mostly covers. The window's η slider spans it.

SATURATION — the PDA45 undercounts as its count rate rises (≈1.5 % at 2 Mcps, ≈7 %
at 10 Mcps), by the count rate whatever the wavelength. With dead_time_s set
(DEAD_TIME_S, from the 2026-10-30 power sweeps at 450–620 nm), every net count
rate is corrected before it's used:

    C = C_measured / (1 - τ C_measured)                     (τ = 7.44 ns)

— the measurement's count rate, each point of a sweep, and the response's own
counts: η per photon was measured at 1–11 Mcps (count_net), so it is
corrected too, row by row (η / (1 - τ count_net)). Within ±1 % to 10 Mcps and
±2 % to 20 Mcps at every wavelength measured; past that it spreads (3 % by 30
Mcps), and at τC ≥ 1 it has no answer (NaN). A response file without
count_net is used as it is.

ABSORPTION — the share of the beam the sample absorbs, from the power past a
blank and past the sample, at the excitation wavelength:

    T = P_sample / P_blank,   A = 1 - T   (absorbance, OD: -log10 T)

A is a share of the light past the blank, not of the light reaching the cuvette:
the blank's own loss (the cuvette's walls, the solvent: 1 - P_blank / P_raw)
isn't the dye's to absorb. So with the raw beam (no cuvette) measured too, the
share of the beam the sample absorbs is

    A_raw = (P_blank - P_sample) / P_raw   (= A * P_blank / P_raw)

and without one, A (too high by P_raw / P_blank). The beam's power is measured
before the sphere (the input power); only a share of it reaches the sphere — the
power transmission factor, SPHERE_TRANSMISSION (91 %) unless set — so the
absorbed power is

    P_absorbed = P_input * transmission factor * A_raw

and the absorbed photon rate that over one photon's energy at the excitation
wavelength:

    N_absorbed = P_absorbed * λ_exc / (h c)

and the quantum yield is N_emitted / N_absorbed.

SAVING (save_measurement) — each measurement gets its own folder,
experiments/quantum_yield/<YYYY-MM-DD>/qy_<HHMMSS>[_name]/, holding
<the same name>.csv and copies of the two input files as they were. The .csv:
"# key: value" header lines (the input files, the range, every number typed,
every result), then the emission as used — wavelength_nm, emission (its first
two columns, so it loads as a spectrum too), photon_flux (P·λ), eta (η at that
wavelength, as used), integrated (1 inside From–cutoff) — and beside it the
response as measured: response_nm, response_per_photon, response_per_mW
(shorter: its rows past the end are blank).

THE SWEEP — quantum yield vs power: a Power Sweep counts run (power_sweep.py:
the ND stage stepped through positions, the PM100D's power at each, then the
PDA45's count rate, dark subtracted, at the same positions) turned point by
point into a yield (qy_sweep). Each point's power is the input power; with the
absorption, the transmission factor and the excitation it gives N_absorbed,
and its count rate over η̄ (the emission's, from THE MEASUREMENT) gives
N_emitted. The same A, η̄ and spectrum shape are assumed at every power.
The sweep's one number (linear_range_qy): the mean of the points whose measured
count rate is at most QY_RATE_LIMIT (10 Mcps: the detector still nearly linear,
its saturation correction good to ±1 %), with their spread.

THE ASYMPTOTE (tta_fit) — for upconversion by triplet-triplet annihilation the
yield rises with power and levels off. Triplets made at G (∝ the absorbed
power P) decay on their own (k1) or annihilate in pairs (k2): at steady state
the share that annihilates is (s − 1)/(s + 1), s = √(1 + 8P/P_th), with P_th
the absorbed power where it's ½ (k1² = 8 k2 G there). So

    Φ(P) = Φ∞ · (s − 1)/(s + 1)                ∝ P at low power, → Φ∞

Φ∞ and P_th are fitted to the points up to QY_RATE_LIMIT, each weighed by its
spread (so the noisy low-power points count little); "reached" is the share of
Φ∞ at the highest power fitted — low, and Φ∞ is mostly extrapolated. P_th is
an absorbed power, not an intensity: it depends on the beam's size. An emitter
whose yield doesn't depend on power fits with P_th far below the data (Φ = Φ∞).

That is for a flat beam ("plain"). A Gaussian beam ("gaussian") is brighter at
its centre than at its edges, so the centre saturates first and the rise is
more gradual: averaged over its absorbed photons, with x = 8P/P_th (P_th now
the absorbed power at which the beam's centre is at its threshold),

    Φ(P) = Φ∞ · ∫₀¹ f(x·t) dt = Φ∞ · [1 − (4/x)(s − 1 − ln((s + 1)/2))]

— the same two numbers; ½ of Φ∞ at about 2.7 P_th. chi2_dof says how well each fits.

With floor, either model gets a third number, Φ0: a part of the yield that
doesn't depend on power at all (another emitter, or light past the cutoff),

    Φ(P) = Φ_TTA · share(P) + Φ0,      the asymptote Φ_TTA + Φ0

— on the 2026-10-30 PdTPTBP + Perylene sweep it took χ²/dof from 630 to ~20
(scripts/plot_qy_sweep.py compares more models). Neither part goes below 0.

save_sweep writes experiments/quantum_yield/<date>/qysweep_<HHMMSS>[_name]/:
<the same name>.csv ("# key: value" header lines, then one row per point:
index, target_mm, position_mm, input_power_W, absorbed_power_W, count_rate,
count_rate_std, count_rate_used (corrected for saturation, if it was),
N_absorbed_per_s, N_emitted_per_s, quantum_yield,
quantum_yield_std, quantum_yield_percent) and copies of the emission, the
response, and the Power Sweep power and counts files.

LOADING (load_saved) — a saved folder read back: its header, and its inputs —
the copies in the folder (what the run used), else the originals where the
header says they were. The window puts them back to show the run again.
"""

import csv
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from spectrometer_client import SpectrometerError, integrate, load_spectrum, spectra_dir  # noqa: E402,F401

RESPONSE_DIR = os.path.join(HERE, "experiments", "spectral_response_quick")
EMISSION_FROM_NM = 400.0            # where the integrated part starts, by default
DATA_DIR = os.path.join(HERE, "experiments", "quantum_yield")
SPHERE_TRANSMISSION = 0.91          # the share of the input power that reaches the sphere, by default
DEAD_TIME_S = 7.44e-9               # the PDA45's saturation correction (see SATURATION)
SATURATION_GOOD_TO = 20e6           # counts/s: the correction is within ±2 % up to here
QY_RATE_LIMIT = 10e6                # counts/s: a sweep's one QY is from the points up to here (see THE SWEEP)
ETA_SPAN_SHARE = 0.2                # η's span: the wavelengths where the emission's photons are ≥ this of its peak
RESPONSE_KINDS = {                  # what a response can be plotted as: column -> (label, unit)
    "response_per_photon": ("response per photon", "counts/photon"),
    "response_per_mW": ("response per mW", "counts/s per mW"),
}


class QYError(RuntimeError):
    pass


# ---- Emission ---------------------------------------------------------------------------------
def load_emission(path):
    """A saved spectrum -> spectrometer_client.Spectrum (nm, y, readings: its
    header, plus "file" and "path"), sorted by wavelength."""
    try:
        s = load_spectrum(path)
    except SpectrometerError as e:
        raise QYError(str(e)) from None
    order = np.argsort(s.nm)
    s.nm, s.y = s.nm[order], s.y[order]
    s.readings["path"] = os.path.abspath(path)
    return s


def emission_integral(nm, y, lo=None, hi=None):
    """The area under the spectrum from lo to hi nm (None: its start / end). y's units x nm."""
    return integrate(nm, y, lo, hi)


# ---- Detector response ------------------------------------------------------------------------
@dataclass
class Response:
    path: str
    columns: dict                   # column -> numpy array (NaN where the file had a blank)
    skipped: list = field(default_factory=list)     # (nm or None, note) of the rows left out
    saved_group: str = None         # a copy in a saved folder: the group it had (its folder isn't one)

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def group(self):
        """The folder the run sits in, when it isn't the script's own folder or the run's
        folder (e.g. "PLA cap"); else ""."""
        if self.saved_group is not None:
            return self.saved_group
        folder = os.path.dirname(os.path.abspath(self.path))
        if os.path.basename(folder) == os.path.splitext(self.name)[0]:     # the run's own folder
            folder = os.path.dirname(folder)
        if os.path.normcase(folder) == os.path.normcase(os.path.abspath(RESPONSE_DIR)):
            return ""
        return os.path.basename(folder)

    @property
    def nm(self):
        return self.columns["wavelength_nm"]

    def column(self, name):
        return self.columns[name]

    def __len__(self):
        return len(self.nm)

    def measured(self):
        """When it was taken: the first and last rows' times ("" if not there)."""
        times = self.columns.get("time_text") or []
        return (times[0], times[-1]) if times else ("", "")

    def eta(self, dead_time_s=None, transmission=1.0):
        """η, the response per photon at each wavelength — with dead_time_s, corrected
        for saturation at the count rate it was measured at (see SATURATION); per photon
        reaching the sphere with transmission, the share of the PM100D's that does
        (the file's is per photon at the PM100D; see THE MEASUREMENT)."""
        eta = self.columns["response_per_photon"] / transmission
        if dead_time_s and "count_net" in self.columns:
            eta = eta * saturation_factor(np.nan_to_num(self.columns["count_net"]), dead_time_s)
        return eta


# ---- Saturation ---------------------------------------------------------------------------------
def saturation_factor(counts_per_s, dead_time_s=DEAD_TIME_S):
    """1 / (1 - τ C): what a net count rate is multiplied by to undo the detector's
    saturation (see SATURATION); NaN where τ C ≥ 1. Arrays or numbers."""
    loss = np.asarray(counts_per_s, float) * dead_time_s
    with np.errstate(divide="ignore", invalid="ignore"):
        f = np.where(loss < 1, 1 / (1 - loss), np.nan)
    return float(f) if f.ndim == 0 else f


def corrected_rate(counts_per_s, dead_time_s=DEAD_TIME_S):
    """A net count rate with the detector's saturation undone (see SATURATION)."""
    c = counts_per_s if np.ndim(counts_per_s) == 0 else np.asarray(counts_per_s, float)
    return c * saturation_factor(c, dead_time_s)


def _number(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return math.nan
    return v if math.isfinite(v) else math.nan


def load_response(path):
    """A spectral_response_quick.py .csv -> Response (rows without a wavelength
    or a response left out, in `skipped`), sorted by wavelength."""
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields_in = reader.fieldnames or []
        if "wavelength_nm" not in fields_in or not any(k in fields_in for k in RESPONSE_KINDS):
            raise QYError(f"{os.path.basename(path)}: not a spectral_response_quick.py file "
                          f"(no wavelength_nm / response columns)")
        rows, skipped = [], []
        for row in reader:
            nm = _number(row.get("wavelength_nm"))
            if math.isnan(nm) or all(math.isnan(_number(row.get(k))) for k in RESPONSE_KINDS):
                skipped.append((None if math.isnan(nm) else nm, (row.get("note") or "").strip()))
                continue
            rows.append(row)
    if not rows:
        raise QYError(f"{os.path.basename(path)}: no measured wavelengths in it")
    rows.sort(key=lambda r: _number(r["wavelength_nm"]))
    columns = {k: np.array([_number(r.get(k)) for r in rows]) for k in fields_in if k not in ("time", "note")}
    columns["time_text"] = [r.get("time", "") for r in rows]
    columns["note_text"] = [r.get("note", "") for r in rows]
    return Response(os.path.abspath(path), columns, skipped)


# ---- The measurement --------------------------------------------------------------------------
H = 6.62607015e-34                  # J s
C = 2.99792458e8                    # m/s


def emitted_photon_rate(nm, p, response, counts_per_s, lo=None, hi=None, dead_time_s=None, transmission=1.0):
    """N_emitted (photons/s) from the emission nm, p, a Response and the net count
    rate, over lo-hi nm (None: the spectrum's start / end; see THE MEASUREMENT).
    With dead_time_s, the count rate and η are corrected for saturation first
    (see SATURATION); with transmission, η is per photon reaching the sphere
    (Response.eta). Returns {"rate", "counts" (the count rate used), "eta" (η̄,
    counts/photon), "range" (λmin, λmax), "extrapolated" (share of the range's
    photons where η was held at the nearest measured value, 0-1)}; raises QYError
    when there's nothing to weigh."""
    nm, p = np.asarray(nm, float), np.asarray(p, float)
    eta = response.eta(dead_time_s, transmission)
    ok = np.isfinite(eta)
    if ok.sum() < 2:
        raise QYError("the response has fewer than 2 wavelengths with a response per photon")
    r_nm, eta = response.nm[ok], eta[ok]
    lo = float(nm[0]) if lo is None else max(float(lo), float(nm[0]))
    hi = float(nm[-1]) if hi is None else min(float(hi), float(nm[-1]))
    if hi <= lo:
        raise QYError(f"nothing to integrate: from {lo:.1f} nm to {hi:.1f} nm")
    flux = p * nm                                       # photons per nm, to a scale
    photons = integrate(nm, flux, lo, hi)
    detected = integrate(nm, flux * np.interp(nm, r_nm, eta), lo, hi)    # η flat past the ends
    if not photons > 0 or not detected > 0:
        raise QYError(f"the emission between {lo:.1f} and {hi:.1f} nm isn't above zero")
    a, b = max(lo, float(r_nm[0])), min(hi, float(r_nm[-1]))
    measured = integrate(nm, flux, a, b) if b > a else 0.0
    eta_bar = detected / photons
    counts = corrected_rate(counts_per_s, dead_time_s) if dead_time_s else counts_per_s
    return {"rate": counts / eta_bar, "counts": counts, "eta": eta_bar, "range": (lo, hi),
            "extrapolated": min(1.0, max(0.0, 1.0 - measured / photons))}


def eta_span(nm, p, response, lo=None, hi=None, dead_time_s=None, share=ETA_SPAN_SHARE, transmission=1.0):
    """(lowest, highest) η per photon among the response's measured wavelengths in
    lo-hi where the emission's photon flux is at least share of its peak there (see
    THE MEASUREMENT: the η a single wavelength of the emission could give), or None.
    transmission: as for emitted_photon_rate."""
    nm, p = np.asarray(nm, float), np.asarray(p, float)
    eta = response.eta(dead_time_s, transmission)
    lo = float(nm[0]) if lo is None else max(float(lo), float(nm[0]))
    hi = float(nm[-1]) if hi is None else min(float(hi), float(nm[-1]))
    flux = p * nm
    inside = (nm >= lo) & (nm <= hi)
    if not inside.any() or not np.nanmax(flux[inside]) > 0:
        return None
    there = np.interp(response.nm, nm, flux) / np.nanmax(flux[inside])
    ok = np.isfinite(eta) & (response.nm >= lo) & (response.nm <= hi) & (there >= share)
    return (float(eta[ok].min()), float(eta[ok].max())) if ok.any() else None


def absorbed_fraction(blank_W, sample_W):
    """A (0-1): the share of the beam the sample absorbs, from the power past a blank
    and past the sample (see ABSORPTION); raises QYError when that can't be one."""
    if blank_W is None or not blank_W > 0:
        raise QYError("the blank's power must be above zero")
    if sample_W is None or sample_W < 0:
        raise QYError("the sample's power can't be negative")
    if sample_W > blank_W:
        raise QYError("more power past the sample than past the blank")
    return 1.0 - sample_W / blank_W


def absorbed_share(raw_W, blank_W, sample_W):
    """The share of the raw beam the sample absorbs, (P_blank − P_sample) / P_raw — A
    less the blank's own loss (see ABSORPTION); raises QYError when that can't be one."""
    if raw_W is None or not raw_W > 0:
        raise QYError("the raw beam's power must be above zero")
    a = absorbed_fraction(blank_W, sample_W)            # its checks
    if blank_W > 1.2 * raw_W:
        raise QYError("more power past the blank than in the raw beam")
    return a * blank_W / raw_W


def absorbed_power(input_W, fraction, transmission=SPHERE_TRANSMISSION):
    """P_absorbed (W): the input power, times the share that reaches the sphere, times the
    share of it the sample absorbs (absorbed_share; A when there's no raw beam)."""
    return input_W * transmission * fraction


def absorbed_photon_rate(power_W, wavelength_nm):
    """N_absorbed (photons/s): the absorbed power over h c / λ at the excitation wavelength."""
    return power_W * wavelength_nm * 1e-9 / (H * C)


def qy_sweep(power_W, counts_per_s, eta, fraction, wavelength_nm, transmission=SPHERE_TRANSMISSION,
             counts_std=None, dead_time_s=None):
    """Quantum yield at each point of a power sweep (see THE SWEEP): arrays of the
    input power (W) and net count rate, η̄ (counts/photon, emitted_photon_rate's
    "eta" — corrected or not, as the counts are to be), A and the excitation. With
    dead_time_s each count rate (and its spread) is corrected for saturation first
    (see SATURATION). Returns {"absorbed_power", "absorbed", "counts" (the count
    rates used), "emitted", "qy", "qy_std"} (arrays; qy_std from counts_std, the
    count rate's spread)."""
    p = np.asarray(power_W, float)
    c = np.asarray(counts_per_s, float)
    std = np.asarray(counts_std, float) if counts_std is not None else np.full(len(p), np.nan)
    if dead_time_s:
        f = saturation_factor(c, dead_time_s)
        c, std = c * f, std * f * f                     # d(C/(1-τC))/dC = 1/(1-τC)²
    p_abs = absorbed_power(p, fraction, transmission)
    n_abs = absorbed_photon_rate(p_abs, wavelength_nm)
    n_em = c / eta
    with np.errstate(divide="ignore", invalid="ignore"):
        qy = np.where(n_abs > 0, n_em / n_abs, np.nan)
        qy_std = np.where(n_abs > 0, std / eta / n_abs, np.nan)
    return {"absorbed_power": p_abs, "absorbed": n_abs, "counts": c, "emitted": n_em, "qy": qy, "qy_std": qy_std}


def linear_range_qy(qy, measured_counts, limit=QY_RATE_LIMIT):
    """A sweep's one quantum yield (see THE SWEEP): {"qy" (the mean), "std" (the
    points' spread), "n", "limit"} over the points whose measured count rate is at
    most limit, or None when there are none."""
    qy, c = np.asarray(qy, float), np.asarray(measured_counts, float)
    ok = np.isfinite(qy) & np.isfinite(c) & (c <= limit)
    if not ok.any():
        return None
    return {"qy": float(qy[ok].mean()), "std": float(qy[ok].std(ddof=1)) if ok.sum() > 1 else math.nan,
            "n": int(ok.sum()), "limit": limit}


TTA_MODELS = {"plain": "a flat beam", "gaussian": "a Gaussian beam"}     # see THE ASYMPTOTE


def tta_share(absorbed_W, threshold_W, model="plain"):
    """The TTA model's share of Φ∞ at each absorbed power (see THE ASYMPTOTE).
    plain: (s − 1)/(s + 1), s = √(1 + 8P/P_th) — ½ at P_th, → 1. gaussian: that
    averaged over a Gaussian beam's absorbed photons, 1 − (4/x)(s − 1 − ln((s + 1)/2)),
    x = 8P/P_th (P_th then the beam's centre's threshold)."""
    x = 8 * np.asarray(absorbed_W, float) / threshold_W
    s = np.sqrt(1 + x)
    if model != "gaussian":
        return (s - 1) / (s + 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        avg = 1 - 4 / x * (s - 1 - np.log((s + 1) / 2))
    return np.where(x > 1e-4, avg, x / 8)               # tiny x: its first term (no cancelling)


def tta_curve(absorbed_W, fit):
    """The yield tta_fit's fit gives at each absorbed power: Φ_TTA · share + Φ0."""
    return fit["qy_tta"] * tta_share(absorbed_W, fit["threshold_W"], fit["model"]) + fit["qy_floor"]


def _amplitudes(f, q, w, floor):
    """(Φ_TTA, Φ0) of q ≈ Φ_TTA·f + Φ0 by weighted least squares, neither below 0 (Φ0 = 0 without floor)."""
    a_only = np.sum(w * f * q) / np.sum(w * f * f)
    if not floor:
        return a_only, 0.0
    sw, sf, sff, sq, sfq = w.sum(), np.sum(w * f), np.sum(w * f * f), np.sum(w * q), np.sum(w * f * q)
    det = sw * sff - sf * sf
    a, c = ((sw * sfq - sf * sq) / det, (sff * sq - sf * sfq) / det) if det > 0 else (a_only, 0.0)
    if c < 0:                                           # a floor below 0: none
        return a_only, 0.0
    if a < 0:                                           # no rise at all: only a floor
        return 0.0, sq / sw
    return a, c


def tta_fit(absorbed_W, qy, qy_std=None, measured_counts=None, limit=QY_RATE_LIMIT, model="plain", floor=False):
    """Φ = Φ_TTA · tta_share(P, P_th, model) [+ Φ0, with floor] fitted to a sweep's yields
    (see THE ASYMPTOTE): {"qy_inf" (the asymptote, Φ_TTA + Φ0), "qy_inf_std", "qy_tta",
    "qy_floor" (0 without floor), "threshold_W", "threshold_std_W", "reached" (the share
    of the asymptote at the highest power fitted), "n", "limit", "model", "floor",
    "chi2_dof"}, or None (too few points, or no fit). Each point weighed by its qy_std;
    points whose measured count rate is past limit are left out. The amplitudes are
    linear for a given P_th, so P_th is searched (log grid, then golden section) and
    they're solved at each (neither below 0)."""
    p, q = np.asarray(absorbed_W, float), np.asarray(qy, float)
    sd = np.asarray(qy_std, float) if qy_std is not None else np.full(len(p), np.nan)
    ok = np.isfinite(p) & (p > 0) & np.isfinite(q)
    if measured_counts is not None:
        c = np.asarray(measured_counts, float)
        ok &= np.isfinite(c) & (c <= limit)
    p, q, sd = p[ok], q[ok], sd[ok]
    k = 3 if floor else 2                               # the parameters fitted
    if len(p) < k + 1:
        return None
    good = np.isfinite(sd) & (sd > 0)
    sd = np.where(good, sd, np.median(sd[good]) if good.any() else 1.0)
    w = 1 / sd ** 2

    def solve(log_th):
        f = tta_share(p, math.exp(log_th), model)
        a, c = _amplitudes(f, q, w, floor)
        return (a, c), float(np.sum(w * (q - a * f - c) ** 2))

    lo, hi = math.log(p.min() / 100), math.log(p.max() * 100)
    grid = np.linspace(lo, hi, 241)
    i = int(np.argmin([solve(g)[1] for g in grid]))
    a, b = grid[max(0, i - 1)], grid[min(len(grid) - 1, i + 1)]
    g = (math.sqrt(5) - 1) / 2
    for _ in range(60):                                 # golden section between the best's neighbours
        c1, c2 = b - g * (b - a), a + g * (b - a)
        if solve(c1)[1] < solve(c2)[1]:
            b = c2
        else:
            a = c1
    log_th = (a + b) / 2
    (phi, c), chi2 = solve(log_th)
    if not (math.isfinite(phi) and math.isfinite(c) and phi + c > 0):
        return None
    th = math.exp(log_th)
    h = 1e-4                                            # the uncertainties: from the Jacobian, χ² scaled
    d_log = (tta_share(p, th * math.exp(h), model) - tta_share(p, th * math.exp(-h), model)) / (2 * h)
    cols = [tta_share(p, th, model), phi * d_log] + ([np.ones(len(p))] if floor else [])    # d/dΦ_TTA, d/d ln P_th, d/dΦ0
    J = np.column_stack(cols)
    grad = np.array([1.0, 0.0] + ([1.0] if floor else []))  # the asymptote, Φ_TTA + Φ0
    try:
        with np.errstate(invalid="ignore"):
            cov = np.linalg.inv(J.T @ (J * w[:, None])) * (chi2 / max(1, len(p) - k))
            phi_std, log_std = math.sqrt(grad @ cov @ grad), math.sqrt(cov[1, 1])
    except (np.linalg.LinAlgError, ValueError):
        phi_std = log_std = math.nan
    fit = {"qy_inf": float(phi + c), "qy_inf_std": phi_std, "qy_tta": float(phi), "qy_floor": float(c),
           "threshold_W": th, "threshold_std_W": th * log_std, "n": int(len(p)), "limit": limit, "model": model,
           "floor": floor, "chi2_dof": chi2 / max(1, len(p) - k)}
    fit["reached"] = float(tta_curve(p.max(), fit) / fit["qy_inf"])
    return fit


# ---- Saving -------------------------------------------------------------------------------------
def _cell(v):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return ""
    return repr(float(v)) if isinstance(v, (float, np.floating)) else str(v)


def _new_save(when, prefix, name, folder=None):
    """A new folder, <folder or DATA_DIR/date>/<prefix>_<HHMMSS>[_name][_n]/; returns
    the path of the .csv to write in it (named as the folder)."""
    safe = re.sub(r'[<>:"/\\|?*\s]+', "_", name.strip()).strip("_")
    run = f"{prefix}_{when:%H%M%S}" + (f"_{safe}" if safe else "")
    parent = folder or os.path.join(DATA_DIR, f"{when:%Y-%m-%d}")
    run_dir, n = os.path.join(parent, run), 1
    while os.path.exists(run_dir):                      # saved twice within the second: never overwrite
        n += 1
        run_dir = os.path.join(parent, f"{run}_{n}")
    os.makedirs(run_dir)
    return os.path.join(run_dir, os.path.basename(run_dir) + ".csv")


def _copy_inputs(run_dir, paths):
    for src in paths:                                   # the inputs, as they were
        if src and os.path.exists(src):
            dest = os.path.join(run_dir, os.path.basename(src))
            if not os.path.exists(dest):
                shutil.copy2(src, dest)


def save_measurement(emission, response, values, name="", notes="", folder=None, when=None, dead_time_s=None):
    """Write a measurement (see SAVING) and copy its inputs beside it; returns the
    .csv's path. emission: a Spectrum (readings["path"] its file); values: the
    header's {key: number or text}, in order — lo_nm / hi_nm (the range integrated)
    are used for the columns too; dead_time_s: the saturation correction the
    measurement used, if any (its η column is then the corrected one)."""
    when = when or datetime.now()
    path = _new_save(when, "qy", name, folder)
    run_dir = os.path.dirname(path)

    nm, p = np.asarray(emission.nm, float), np.asarray(emission.y, float)
    eta_col = response.eta(dead_time_s)
    ok = np.isfinite(eta_col)
    eta = np.interp(nm, response.nm[ok], eta_col[ok]) if ok.sum() >= 2 else np.full(len(nm), np.nan)
    lo, hi = values.get("lo_nm"), values.get("hi_nm")
    inside = (nm >= (nm[0] if lo is None else lo)) & (nm <= (nm[-1] if hi is None else hi))
    r_cols = [response.nm] + [response.columns.get(k, np.full(len(response), np.nan))
                              for k in ("response_per_photon", "response_per_mW")]

    header = {"app": "Quantum Yield (quantum_yield_gui.py)", "saved": f"{when:%Y-%m-%d %H:%M:%S}",
              "name": name, "notes": notes,
              "emission_file": emission.readings.get("path", ""), "emission_taken": emission.readings.get("time", ""),
              "response_file": response.path, "response_group": response.group}
    header.update(values)
    with open(path, "w", encoding="utf-8", newline="") as f:
        for key, value in header.items():
            f.write(f"# {key}: {_cell(value)}\n")
        w = csv.writer(f)
        w.writerow(["wavelength_nm", "emission", "photon_flux", "eta", "integrated",
                    "response_nm", "response_per_photon", "response_per_mW"])
        for i in range(max(len(nm), len(response))):
            row = ([_cell(nm[i]), _cell(p[i]), _cell(p[i] * nm[i]), _cell(eta[i]), int(inside[i])]
                   if i < len(nm) else [""] * 5)
            row += [_cell(c[i]) for c in r_cols] if i < len(response) else [""] * 3
            w.writerow(row)
    _copy_inputs(run_dir, (emission.readings.get("path"), response.path))
    return path


SWEEP_COLUMNS = ["index", "target_mm", "position_mm", "input_power_W", "absorbed_power_W", "count_rate",
                 "count_rate_std", "count_rate_used", "N_absorbed_per_s", "N_emitted_per_s", "quantum_yield",
                 "quantum_yield_std", "quantum_yield_percent"]


def save_sweep(counts_run, curve, emission, response, values, name="", notes="", folder=None, when=None):
    """Write a QY-vs-power sweep (see THE SWEEP) and copy its inputs beside it;
    returns the .csv's path. counts_run: a power_sweep Run (kind "counts"; its
    file and its power run's, if saved, are copied); curve: qy_sweep's dict for
    its points; values: more header {key: number or text}, in order."""
    when = when or datetime.now()
    path = _new_save(when, "qysweep", name, folder)
    ref = counts_run.reference
    header = {"app": "Quantum Yield (quantum_yield_gui.py), Sweep", "saved": f"{when:%Y-%m-%d %H:%M:%S}",
              "name": name, "notes": notes,
              "emission_file": emission.readings.get("path", ""), "response_file": response.path,
              "response_group": response.group, "counts_file": os.path.abspath(counts_run.path) if counts_run.path else "",
              "power_file": os.path.abspath(ref.path) if ref is not None and ref.path else "",
              "sweep_started": counts_run.meta.get("started", ""), "laser": counts_run.meta.get("laser", ""),
              "dark_count_rate": counts_run.meta.get("dark_count_rate")}
    header.update(values)
    rows = list(counts_run.rows)
    with open(path, "w", encoding="utf-8", newline="") as f:
        for key, value in header.items():
            f.write(f"# {key}: {_cell(value)}\n")
        w = csv.writer(f)
        w.writerow(SWEEP_COLUMNS)
        for i, row in enumerate(rows):
            qy = curve["qy"][i]
            w.writerow([_cell(row.get("index")), _cell(row.get("target_mm")), _cell(row.get("position_mm")),
                        _cell(row.get("power_W")), _cell(curve["absorbed_power"][i]), _cell(row.get("count_rate")),
                        _cell(row.get("count_rate_std")), _cell(curve["counts"][i]), _cell(curve["absorbed"][i]),
                        _cell(curve["emitted"][i]), _cell(qy), _cell(curve["qy_std"][i]), _cell(qy * 100)])
    _copy_inputs(os.path.dirname(path), (emission.readings.get("path"), response.path, counts_run.path,
                                         ref.path if ref is not None else None))
    return path


@dataclass
class Saved:
    """A saved folder read back (see LOADING): its header, and the inputs' files —
    the copies beside it, else the originals where the header says, else None."""
    path: str                                   # its .csv
    header: dict
    emission: str = None
    response: str = None
    counts: str = None

    @property
    def name(self):
        return os.path.basename(os.path.dirname(self.path))

    def get(self, key):
        """A header number (None if it's blank or not one)."""
        v = self.header.get(key)
        return v if isinstance(v, float) and math.isfinite(v) else None


def load_saved(path):
    """A qysweep_ (or qy_) folder, or its .csv -> Saved; raises QYError if it isn't one."""
    if os.path.isdir(path):
        csv_path = os.path.join(path, os.path.basename(os.path.normpath(path)) + ".csv")
    else:
        csv_path = path
    if not os.path.isfile(csv_path):
        raise QYError(f"{os.path.basename(os.path.normpath(path))}: no {os.path.basename(csv_path)} in it "
                      f"— pick a qysweep_… folder")
    header = {}
    with open(csv_path, encoding="utf-8") as f:
        for line in f:
            if not line.startswith("#"):
                break
            key, sep, value = line[1:].partition(":")
            if sep and key.strip():
                value = value.strip()
                try:
                    header[key.strip()] = float(value)
                except ValueError:
                    header[key.strip()] = value
    if not str(header.get("app", "")).startswith("Quantum Yield"):
        raise QYError(f"{os.path.basename(csv_path)} wasn't saved by Quantum Yield")
    run_dir = os.path.dirname(os.path.abspath(csv_path))

    def find(key):
        original = header.get(key)
        if not isinstance(original, str) or not original:
            return None
        copy = os.path.join(run_dir, os.path.basename(original))
        return copy if os.path.isfile(copy) else original if os.path.isfile(original) else None

    return Saved(os.path.abspath(csv_path), header, find("emission_file"), find("response_file"),
                 find("counts_file"))


if __name__ == "__main__":
    for p in sys.argv[1:]:
        if os.path.basename(p).startswith("quick_"):
            r = load_response(p)
            print(f"{r.name} ({r.group or 'ungrouped'}): {len(r)} wavelengths, "
                  f"{r.nm[0]:g}-{r.nm[-1]:g} nm, {len(r.skipped)} skipped")
        else:
            s = load_emission(p)
            print(f"{s.readings['file']}: {len(s.nm)} points, {s.nm[0]:.1f}-{s.nm[-1]:.1f} nm, "
                  f"integral {emission_integral(s.nm, s.y):.5g}")
