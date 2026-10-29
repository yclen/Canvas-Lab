"""quantum_yield.py — a quantum yield from files: an emission spectrum, the detector's
spectral response, and numbers typed in (the count rate, the beam's power). The
engine of the Quantum Yield window (quantum_yield_gui.py), and usable from scripts:

    from quantum_yield import (absorbed_fraction, absorbed_photon_rate, absorbed_power,
                               emitted_photon_rate, load_emission, load_response)

    em = load_emission("experiments/spectra/2026-10-28/spectrum_001.csv")
    r = load_response("experiments/spectral_response_quick/PLA cap/quick_450-700nm_….csv")
    n_em = emitted_photon_rate(em.nm, em.y, r, counts_per_s=1.18e6, lo=400, hi=520)["rate"]
    a = absorbed_fraction(blank_W=2.0e-3, sample_W=1.4e-3)          # 30 % absorbed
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

λmin to λmax is the emission's integrated part (lo to the cutoff), in both
integrals. Where it runs past the wavelengths the response was measured at, η
is held at the nearest measured value; `extrapolated` says what share of the
integrated photons that applies to. The raw spectrum is used, on its own
wavelengths.

ABSORPTION — the share of the beam the sample absorbs, from the power past a
blank and past the sample, at the excitation wavelength:

    T = P_sample / P_blank,   A = 1 - T   (absorbance, OD: -log10 T)

The beam's power is measured before the sphere (the input power); only a share
of it reaches the sphere — the power transmission factor, SPHERE_TRANSMISSION
(91 %) unless set — so the absorbed power is

    P_absorbed = P_input * transmission factor * A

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
save_sweep writes experiments/quantum_yield/<date>/qysweep_<HHMMSS>[_name]/:
<the same name>.csv ("# key: value" header lines, then one row per point:
index, target_mm, position_mm, input_power_W, absorbed_power_W, count_rate,
count_rate_std, N_absorbed_per_s, N_emitted_per_s, quantum_yield,
quantum_yield_std, quantum_yield_percent) and copies of the emission, the
response, and the Power Sweep power and counts files.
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

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def group(self):
        """The folder the run sits in, when it isn't the script's own folder or the run's
        folder (e.g. "PLA cap"); else ""."""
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


def emitted_photon_rate(nm, p, response, counts_per_s, lo=None, hi=None):
    """N_emitted (photons/s) from the emission nm, p, a Response and the net count
    rate, over lo-hi nm (None: the spectrum's start / end; see THE MEASUREMENT).
    Returns {"rate", "eta" (η̄, counts/photon), "range" (λmin, λmax), "extrapolated"
    (share of the range's photons where η was held at the nearest measured value,
    0-1)}; raises QYError when there's nothing to weigh."""
    nm, p = np.asarray(nm, float), np.asarray(p, float)
    eta = response.column("response_per_photon")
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
    return {"rate": counts_per_s / eta_bar, "eta": eta_bar, "range": (lo, hi),
            "extrapolated": min(1.0, max(0.0, 1.0 - measured / photons))}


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


def absorbed_power(input_W, fraction, transmission=SPHERE_TRANSMISSION):
    """P_absorbed (W): the input power, times the share that reaches the sphere, times A."""
    return input_W * transmission * fraction


def absorbed_photon_rate(power_W, wavelength_nm):
    """N_absorbed (photons/s): the absorbed power over h c / λ at the excitation wavelength."""
    return power_W * wavelength_nm * 1e-9 / (H * C)


def qy_sweep(power_W, counts_per_s, eta, fraction, wavelength_nm, transmission=SPHERE_TRANSMISSION,
             counts_std=None):
    """Quantum yield at each point of a power sweep (see THE SWEEP): arrays of the
    input power (W) and net count rate, η̄ (counts/photon, emitted_photon_rate's
    "eta"), A and the excitation. Returns {"absorbed_power", "absorbed", "emitted",
    "qy", "qy_std"} (arrays; qy_std from counts_std, the count rate's spread)."""
    p = np.asarray(power_W, float)
    c = np.asarray(counts_per_s, float)
    p_abs = absorbed_power(p, fraction, transmission)
    n_abs = absorbed_photon_rate(p_abs, wavelength_nm)
    n_em = c / eta
    std = np.asarray(counts_std, float) if counts_std is not None else np.full(len(p), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        qy = np.where(n_abs > 0, n_em / n_abs, np.nan)
        qy_std = np.where(n_abs > 0, std / eta / n_abs, np.nan)
    return {"absorbed_power": p_abs, "absorbed": n_abs, "emitted": n_em, "qy": qy, "qy_std": qy_std}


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


def save_measurement(emission, response, values, name="", notes="", folder=None, when=None):
    """Write a measurement (see SAVING) and copy its inputs beside it; returns the
    .csv's path. emission: a Spectrum (readings["path"] its file); values: the
    header's {key: number or text}, in order — lo_nm / hi_nm (the range integrated)
    are used for the columns too."""
    when = when or datetime.now()
    path = _new_save(when, "qy", name, folder)
    run_dir = os.path.dirname(path)

    nm, p = np.asarray(emission.nm, float), np.asarray(emission.y, float)
    eta_col = response.column("response_per_photon")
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
                 "count_rate_std", "N_absorbed_per_s", "N_emitted_per_s", "quantum_yield", "quantum_yield_std",
                 "quantum_yield_percent"]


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
                        _cell(row.get("count_rate_std")), _cell(curve["absorbed"][i]), _cell(curve["emitted"][i]),
                        _cell(qy), _cell(curve["qy_std"][i]), _cell(qy * 100)])
    _copy_inputs(os.path.dirname(path), (emission.readings.get("path"), response.path, counts_run.path,
                                         ref.path if ref is not None else None))
    return path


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
