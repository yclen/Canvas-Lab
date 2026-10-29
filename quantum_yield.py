"""quantum_yield.py — a quantum yield from files: an emission spectrum, the detector's
spectral response, and numbers typed in (the count rate, the absorbed power). The
engine of the Quantum Yield window (quantum_yield_gui.py), and usable from scripts:

    from quantum_yield import (absorbed_photon_rate, emitted_photon_rate, load_emission,
                               load_response)

    em = load_emission("experiments/spectra/2026-10-28/spectrum_001.csv")
    r = load_response("experiments/spectral_response_quick/PLA cap/quick_450-700nm_….csv")
    n_em = emitted_photon_rate(em.nm, em.y, r, counts_per_s=1.18e6, lo=400, hi=520)["rate"]
    n_abs = absorbed_photon_rate(power_W=2e-3, wavelength_nm=405)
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

The absorbed photon rate is the absorbed power over one photon's energy at the
excitation wavelength:

    N_absorbed = P_absorbed * λ_exc / (h c)

and the quantum yield is N_emitted / N_absorbed.
"""

import csv
import math
import os
import sys
from dataclasses import dataclass, field

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from spectrometer_client import SpectrometerError, integrate, load_spectrum, spectra_dir  # noqa: E402,F401

RESPONSE_DIR = os.path.join(HERE, "experiments", "spectral_response_quick")
EMISSION_FROM_NM = 400.0            # where the integrated part starts, by default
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
    s.readings["path"] = path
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
    return Response(path, columns, skipped)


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


def absorbed_photon_rate(power_W, wavelength_nm):
    """N_absorbed (photons/s): the absorbed power over h c / λ at the excitation wavelength."""
    return power_W * wavelength_nm * 1e-9 / (H * C)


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
