"""quantum_yield_gui.py — the Quantum Yield window: an emission spectrum and the detector's
spectral response, from files, and from those and a power sweep, the quantum yield vs power.

    python quantum_yield_gui.py
    python quantum_yield_gui.py --emission <spectrum .csv> --response <spectral_response_quick .csv>
    python quantum_yield_gui.py --sim      # the sweep on pretend hardware: its own instrument server
                                           # (devices_sim.json, port 47899), nothing on the bench moves
    python quantum_yield_gui.py --saved experiments/quantum_yield/<date>/qysweep_<time>   # a saved run, again

The first three tabs need no devices: they read files other tools wrote
(quantum_yield.py says which, and how they're read). Counts vs power runs Power
Sweep's sweeps (power_sweep.py) over the instrument server — connecting (and
starting the server, if it isn't running) only when that tab or QY vs power is
first opened. Opened from the canvas by the Quantum Yield app object, or on its own.

Five tabs, each a picture on the instrument's screen with its own panel:
EMISSION SPECTRUM
  Spectrum     Load… a spectrum the spectrometer saved (Ctrl+O) / Open folder.
  Integrate    From (400 nm) to the cutoff — shaded on the plot. The cutoff:
               type it, drag the slider, or ← / → (0.5 nm; Shift: 5); empty
               From / cutoff: the spectrum's start / end.
  Result       the integral of that part (a.u. x nm, the raw spectrum), its
               range, and its share of the whole.
  Smoothing    Bin: pixels averaged into one point, for viewing only.
DETECTOR RESPONSE
  Run          Load… a scripts/spectral_response_quick.py .csv / Open folder:
               the run's group (its folder), when it was taken, its wavelengths
               (rows that failed are left out, and counted).
  Display      Per: the response per photon (dashed across it, η̄ — the response
               averaged over the emission's photons, from the response as
               measured, as drawn) or per mW (a log axis), or
               + Emission: the emission as photons (P·λ) and η, each normalized
               to its peak, the range integrated tinted — does η cover it?
ABSORPTION
  Beam power   at the excitation ("2.1 mW", "350 µW", "1e-3 W"; a bare number
               is mW): the Raw beam (no cuvette), the Blank and the Sample.
               The blank is measured once: typed with the raw beam, its
               transmission (Blank / Raw) is kept, with its date. To measure the
               sample again later, type only a new Raw beam and Sample — the
               blank's power is then Raw × that transmission, whatever the laser
               does now. No raw beam: the Blank as typed. T = Sample / the
               blank's, the absorbed fraction A = 1 - T, the absorbance (OD).
               What the yield uses is the share of the raw beam the sample
               absorbs, (Blank − Sample) / Raw: A less the blank's own loss
               (walls, solvent). No raw beam: A, which counts that loss as
               the sample's (too high; the screen warns).
  To the sphere
               the Power transmission factor: the share of the input power that
               reaches the sphere (91 % unless set; "91", "91 %" or "0.91").
  The screen: the powers (shares of the raw beam, when it's typed), and the
  shares of the input power, as bars.
COUNTS VS POWER — the measurement (quantum_yield.py, THE SWEEP)
  Instrument   RUN SWEEP: Power Sweep's "Run both" — the ND stage from Start
               to Stop, Points of them, spaced evenly in power (OD per mm) or
               in mm; the PM100D's power at each (Power samples), then the
               PDA45's count rate (Gate, Count samples) at the same positions,
               each minus its dark; the laser on (Laser warm-up) through both
               and off at the end, or when stopped. Excitation: the band's
               center and the meter's (a Cobolt: its own line). Devices: what
               each says; Switch picks the laser (kept for next time).
  Data         the counts run shown (the one just measured, or Load… a Power
               Sweep _counts.csv, Ctrl+O — no devices needed), the Saturation
               correction (on unless switched off, kept for next time: each
               count rate C becomes C / (1 - τ C), and η is corrected at the
               rates it was measured at; quantum_yield.py, SATURATION), the
               highest count rate, and log axes.
  The screen: the count rate vs the input power, its spread as error bars;
  with the correction on, the corrected rates too; dashed, 10 Mcps (the QY's
  points end there) and 20 Mcps (the correction good to ±2 % up to there).
QY VS POWER — the result
  Inputs       the emission, its integrated range, and the response.
  To a yield   A, the transmission factor, the saturation correction (the
               same switch), η̄ — the response averaged over the emission's
               photons, per photon in the sphere (the response ÷ the transmission
               factor): N emitted = C / η̄ (quantum_yield.py, THE MEASUREMENT)
               — and the excitation (the run's). A warning says how much of
               the integrated emission lies where η wasn't measured.
               Applied η: η̄, or the slider's, to see what η does to the QY —
               it spans η at the measured wavelengths where the emission's
               photons are ≥ 20 % of its peak (quantum_yield.py, eta_span),
               η̄ ticked on it (it snaps back there; or Reset). A new
               emission or response puts η̄ back; Save keeps what's applied.
  QY           Fit: Plain or Gaussian beam, + Floor (a part of the yield that
               doesn't depend on power; both kept for next time). The asymptote
               Φ∞ of a fit of that TTA model (quantum_yield.py, THE ASYMPTOTE;
               its χ²/dof on the plot, to compare them) to the points up to
               10 Mcps, with its threshold
               P_th (absorbed; amber when the top point is short of 70 % of Φ∞,
               mostly extrapolated), and Φ∞ at either end of η's span — on the
               header chip too, and dashed on the plot over the fit. No fit:
               the mean QY of those points, as before (it's saved either way).
  Save         Name and Notes, then Save (Ctrl+S, from any tab): the Power
               Sweep files (if not saved yet) and a folder of its own,
               experiments/quantum_yield/<date>/qysweep_<time>[_name]/, with a
               .csv of every number and point, and copies of the inputs
               (quantum_yield.py, THE SWEEP). Folder: the last save's.
  Load run…    (Ctrl+Shift+O, or --saved <folder>) a saved qysweep_ folder
               shown again: its inputs (the copies in it), its absorption,
               range, factor and correction, its counts run, name and notes —
               a bar over the screen says which, and whether its QY computes
               the same now. Change anything and Save: a new folder; the saved
               one is never touched. Nothing it puts back is kept for next
               time, and RUN SWEEP waits: Back to live puts the session's own back.
  The screen: QY (%) at each point vs absorbed or input power (log), the
  count rate's spread as error bars, the TTA fit and its asymptote, dashed.
The plots: drag a band / box to zoom, the wheel zooms, right-drag pans,
double-click shows it all; the mouse reads off the nearest point.
Settings, and the files last loaded, are kept for next time
(saves/quantum_yield_settings.json).
"""

import argparse
import dataclasses
import json
import math
import os
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
SIM_PORT = 47899
if "--sim" in sys.argv:                 # before instruments is imported: it reads these once
    os.environ.setdefault("CANVAS_INSTRUMENT_PORT", str(SIM_PORT))
    os.environ.setdefault("CANVAS_DEVICES", "devices_sim.json")

import numpy as np  # noqa: E402
import pygame  # noqa: E402

sys.path.insert(0, HERE)
from gui_kit import (ACCENT, AXIS_TEXT, BODY, CURVE, GOOD, LABEL, LIVE, PAD, PANEL_BG, PANEL_BORDER,  # noqa: E402
                     PANEL_W, PENDING, ROW_H, SCREEN, STATUS_TEXT, TITLE, VALUE, WARN, BaseApp, Plot, Series, clip_text,
                     font, format_si, shade)
from power_sweep import DATA_DIR as SWEEP_DIR  # noqa: E402
from power_sweep import Settings as SweepSettings  # noqa: E402
from power_sweep import Sweeper, SweepError, load_run, run_folder, save_run  # noqa: E402
from power_sweep_gui import App as PowerSweepWindow  # noqa: E402
from power_sweep_gui import INTEGER_FIELDS as SWEEP_INTEGERS  # noqa: E402
from power_sweep_gui import LIMITS as SWEEP_LIMITS  # noqa: E402
from power_sweep_gui import SPACINGS  # noqa: E402
from power_sweep_gui import UNITS as SWEEP_UNITS  # noqa: E402
from quantum_yield import (DATA_DIR, DEAD_TIME_S, EMISSION_FROM_NM, QY_RATE_LIMIT, RESPONSE_DIR,  # noqa: E402
                           RESPONSE_KINDS, SATURATION_GOOD_TO, SPHERE_TRANSMISSION, QYError, absorbed_fraction,
                           absorbed_share,
                           ETA_SPAN_SHARE, corrected_rate, emission_integral, emitted_photon_rate, eta_span,
                           linear_range_qy, load_emission, load_response, load_saved, qy_sweep, save_sweep,
                           spectra_dir, TTA_MODELS, tta_curve, tta_fit)
from spectrometer_client import bin_spectrum  # noqa: E402

ICON = os.path.join(HERE, "assets", "quantum_yield.png")
SETTINGS_FILE = os.path.join(HERE, "saves", "quantum_yield_settings.json")
EMISSION_COLOR = CURVE
RESPONSE_COLOR = (255, 196, 90)
CUTOFF_COLOR = (255, 236, 160)
BEAM_COLOR = (170, 140, 255)        # the excitation beam, on the Absorption screen
QY_COLOR = (120, 225, 150)
FIT_COLOR = (255, 196, 90)          # the TTA fit, on QY vs power
TTA_REACHED_OK = 0.7                # below this share of Φ∞ at the top power, the asymptote is mostly extrapolated

TABS = [("emission", "Emission"), ("response", "Detector"), ("absorption", "Absorption"),
        ("counts", "Counts vs power"), ("qy", "QY vs power")]
OLD_TABS = {"measurement": "qy", "sweep": "counts"}     # a tab kept from before these two
COUNTS_COLOR = (150, 230, 255)
CORRECTED_COLOR = (255, 160, 120)
SWEEP_PANELS = [("instrument", "Instrument"), ("data", "Data")]
POWER_AXES = [("absorbed", "Absorbed"), ("input", "Input")]
RESPONSE_VIEWS = [("response_per_photon", "Photon"), ("response_per_mW", "mW"), ("overlay", "+ Emission")]
SWEEP_FIELDS = ("start_mm", "stop_mm", "points", "od_per_mm", "settle_s", "warmup_s", "power_samples",
                "count_samples", "gate_s")      # power_sweep.Settings' (its wavelength: the Excitation)
BINS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64]    # the Bin slider's stops (pixels)
CUTOFF_STEP_NM = 0.5                # ← / →; with Shift, ×10
LABELS = {"from_nm": "From", "cutoff_nm": "Cutoff",
          "raw_W": "Raw beam", "blank_W": "Blank", "sample_W": "Sample",
          "sphere_factor": "Power transmission factor",
          "exc_nm": "Excitation",
          "start_mm": "Start", "stop_mm": "Stop", "points": "Points", "od_per_mm": "OD per mm",
          "settle_s": "Settle", "warmup_s": "Laser warm-up", "power_samples": "Power samples",
          "count_samples": "Count samples", "gate_s": "Gate"}
NM_FIELDS = ("from_nm", "cutoff_nm", "exc_nm")
POWER_FIELDS = ("raw_W", "blank_W", "sample_W")
SHARE_FIELDS = ("sphere_factor",)              # typed as "91", "91 %" or "0.91"
POWER_UNITS = {"nw": 1e-9, "uw": 1e-6, "µw": 1e-6, "mw": 1e-3, "w": 1.0}    # a bare number is mW
DEFAULTS = {"tab": "emission", "from_nm": EMISSION_FROM_NM, "cutoff_nm": None, "bin": 1,
            "response_kind": "response_per_photon", "response_log": False,
            "emission_path": "", "response_path": "",
            "raw_W": None, "blank_W": None, "sample_W": None,
            "blank_T": None, "blank_T_from": "", "sphere_factor": SPHERE_TRANSMISSION,
            "exc_nm": None, "saturation_correction": True,
            "sweep": {}, "laser": "", "sweep_axis": "absorbed", "sweep_log_x": False, "counts_log": False,
            "tta_model": "plain", "tta_floor": False}
# What a saved run puts back while it's viewed, and Back to live restores (the display's settings stay).
VIEW_KEYS = ("emission_path", "response_path", "from_nm", "cutoff_nm", "raw_W", "blank_W", "sample_W",
             "blank_T", "blank_T_from", "sphere_factor", "exc_nm", "saturation_correction", "tta_model", "tta_floor")
FIT_MODELS = [("plain", "Plain"), ("gaussian", "Gaussian beam")]     # quantum_yield.TTA_MODELS, on the switch
VIEW_H = 40                         # the Viewing bar, over the screen
# η's units in a save (from 2026-11-02; before, with no eta_per, η was per photon at the PM100D)
ETA_PER_SPHERE = "photon in the sphere (response_per_photon / power_transmission_factor)"


def format_nm(v):
    return "—" if v is None else f"{v:.1f} nm"


class App(BaseApp):
    TITLE = "Quantum Yield"
    APP_ID = "Yaakov.QuantumYieldApp"
    ICON = ICON
    WINDOW = (1280, 944)
    MIN_WINDOW = (900, 924)             # QY vs power's panel, down to Save
    TEXT_FIELDS = ("sample", "notes")
    LABELS = LABELS
    EDIT_ORDERS = [["from_nm", "cutoff_nm"], ["raw_W", "blank_W", "sample_W", "sphere_factor"],
                   ["sample", "notes"],
                   ["start_mm", "stop_mm", "points", "od_per_mm", "exc_nm", "settle_s", "warmup_s",
                    "power_samples", "count_samples", "gate_s"]]

    def __init__(self, emission=None, response=None, size=None, sim=False):
        super().__init__("Quantum Yield" + ("  (simulated devices)" if sim else ""), size)
        self.sweeper = None             # power_sweep.Sweeper: made when Counts / QY vs power is first opened
        self.settings = self.load_settings()
        self.sweep = self.load_sweep_settings()
        self.sweep_run = None           # the counts run shown (measured, or loaded)
        self.live_run = None            # the sweeper's last counts run, once it's been shown
        self.sweep_panel = "instrument"
        self.laser_menu = None          # the Switch button's rect while its list is open
        self.last_state = "idle"
        tab = OLD_TABS.get(self.settings["tab"], self.settings["tab"])
        self.tab = tab if tab in dict(TABS) else "emission"
        self.emission = None            # spectrometer_client.Spectrum, sorted by nm
        self.response = None            # quantum_yield.Response
        self.binned = (None, None)      # (key, (nm, y)): the emission as drawn
        self.sample, self.notes = "", ""  # the next save's name and notes
        self.last_saved = None          # the .csv the last Save wrote (or the saved run opened)
        self.viewing = None             # (quantum_yield.Saved, the live state to go back to) while one's shown
        self.eta_applied = None         # the η slider's, applied in η̄'s place (None: η̄); this session's only
        self.plots = {
            "emission": Plot("wavelength (nm)", "intensity (a.u.)",
                             x_fmt=lambda v: f"{v:.1f} nm", y_fmt=lambda v: f"{v:.4g}"),
            "response": Plot("wavelength (nm)", "", x_fmt=lambda v: f"{v:.1f} nm"),
            "overlay": Plot("wavelength (nm)", "each normalized to its peak",
                            x_fmt=lambda v: f"{v:.1f} nm", y_fmt=lambda v: f"{v:.3f}"),
            "counts": Plot("input power (µW)", "counts/s (dark subtracted)",
                           x_fmt=lambda v: format_si(v * 1e-6, "W"), y_fmt=lambda v: format_si(v, "counts/s")),
            "qy": Plot("absorbed power (µW)", "quantum yield (%)",
                       x_fmt=lambda v: format_si(v * 1e-6, "W"), y_fmt=lambda v: f"{v:.4g} %"),
        }
        self.plots["response"].set_log(y_log=self.settings["response_log"])
        self.plots["qy"].set_log(x_log=self.settings["sweep_log_x"])
        self.plots["counts"].set_log(x_log=self.settings["counts_log"], y_log=self.settings["counts_log"])
        for path, load in ((emission or self.settings["emission_path"], self.load_emission_file),
                           (response or self.settings["response_path"], self.load_response_file)):
            if path and os.path.exists(path):
                load(path, quiet=not (emission or response))
        if self.tab in ("counts", "qy"):
            self.ensure_sweeper()

    # --- Settings ---------------------------------------------------------------------------
    def load_settings(self):
        s = dict(DEFAULTS)
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            s.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        if s["bin"] not in BINS:
            s["bin"] = 1
        if s["response_kind"] not in dict(RESPONSE_VIEWS):
            s["response_kind"] = DEFAULTS["response_kind"]
        for key in NM_FIELDS + POWER_FIELDS + ("sphere_factor",):
            if not isinstance(s[key], (int, float)) or not math.isfinite(s[key]):
                s[key] = DEFAULTS[key]
        if not (isinstance(s["blank_T"], (int, float)) and 0 < s["blank_T"] <= 1.2):
            s["blank_T"] = None
        if not 0 < s["sphere_factor"] <= 1:
            s["sphere_factor"] = SPHERE_TRANSMISSION
        for key in ("saturation_correction", "response_log", "sweep_log_x", "counts_log", "tta_floor"):
            if not isinstance(s[key], bool):
                s[key] = DEFAULTS[key]
        if not isinstance(s["sweep"], dict):
            s["sweep"] = {}
        if s["sweep_axis"] not in dict(POWER_AXES):
            s["sweep_axis"] = DEFAULTS["sweep_axis"]
        if s["tta_model"] not in TTA_MODELS:
            s["tta_model"] = DEFAULTS["tta_model"]
        return s

    def load_sweep_settings(self):
        """power_sweep.Settings from the saved "sweep" ones (those that make sense)."""
        sweep = SweepSettings()
        for key, value in self.settings["sweep"].items():
            try:
                if key in SWEEP_FIELDS:
                    value = type(getattr(sweep, key))(value)
                    low, high = SWEEP_LIMITS.get(key, (-math.inf, math.inf))
                    if math.isfinite(value) and low <= value <= high:
                        setattr(sweep, key, value)
                elif key == "spacing" and value in dict(SPACINGS):
                    sweep.spacing = value
            except (TypeError, ValueError):
                pass
        return sweep

    def save_settings(self):
        if self.viewing is not None:                    # a saved run's values aren't the next session's
            return
        self.settings["tab"] = self.tab
        self.settings["sweep"] = {k: getattr(self.sweep, k) for k in SWEEP_FIELDS + ("spacing",)}
        if self.sweeper is not None:
            self.settings["laser"] = self.sweeper.devices.get("laser") or ""
        try:
            os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except OSError as e:
            self.say(f"couldn't keep the settings: {e}", WARN)

    # --- Fields (gui_kit types them) ------------------------------------------------------
    def field_value(self, key):
        if key in SWEEP_FIELDS:
            return getattr(self.sweep, key)
        return getattr(self, key) if key in self.TEXT_FIELDS else self.settings[key]

    def can_edit(self, key):
        """The sweep's settings (and the excitation it uses) wait while it runs."""
        busy = self.sweeper is not None and self.sweeper.busy
        return not (busy and (key in SWEEP_FIELDS or key == "exc_nm"))

    def format_value(self, key, value):
        if key == "cutoff_nm":
            return "none (the end)" if value is None else format_nm(value)
        if key == "from_nm":
            return "the start" if value is None else format_nm(value)
        if key == "exc_nm":
            return format_nm(value)
        if key in POWER_FIELDS:
            return format_si(value, "W")
        if key in SHARE_FIELDS:
            return "—" if value is None else f"{value * 100:.4g} %"
        if key in SWEEP_FIELDS:
            return f"{int(value)}" if key in SWEEP_INTEGERS else f"{value:.4g} {SWEEP_UNITS.get(key, '')}".strip()
        return super().format_value(key, value)

    def edit_text(self, key, value):
        if key in POWER_FIELDS and value is not None:
            return f"{value * 1e3:.6g} mW"
        if key in SHARE_FIELDS and value is not None:
            return f"{value * 100:.6g} %"
        return super().edit_text(key, value)

    def parse_value(self, key, text):
        if key in self.TEXT_FIELDS:
            return super().parse_value(key, text)
        t = text.strip().lower().replace(" ", "").replace("μ", "µ")
        if key in SWEEP_FIELDS:                         # "90 mm", "300 ms", "0.05 OD/mm"
            for unit in ("od/mm", "mm", "ms", "s"):
                if t.endswith(unit):
                    t = t[:-len(unit)]
                    if unit == "ms":
                        return super().parse_value(key, t) / 1000
                    break
            return super().parse_value(key, t)
        if key in NM_FIELDS + POWER_FIELDS and t in ("", "none", "all"):
            return None
        if key in SHARE_FIELDS:                         # "91", "91%", "0.91": a percentage, or a fraction up to 1
            if t in ("", "none"):
                return SPHERE_TRANSMISSION if key == "sphere_factor" else None
            v = super().parse_value(key, t.removesuffix("%"))
            return v / 100 if t.endswith("%") or v > 1 else v
        if key in POWER_FIELDS:                         # "2.1 mW", "350 µW" / "350uW", "1.2e-3 W"; bare: mW
            for unit in sorted(POWER_UNITS, key=len, reverse=True):
                if t.endswith(unit):
                    return super().parse_value(key, t[:-len(unit)]) * POWER_UNITS[unit]
            return super().parse_value(key, t) * 1e-3
        if t.endswith("nm"):
            t = t[:-2]
        return super().parse_value(key, t)

    def apply_value(self, key, value):
        if key in self.TEXT_FIELDS:
            setattr(self, key, value)
            return
        if key == "cutoff_nm":
            self.set_cutoff(value)
            return
        if key in SWEEP_FIELDS:
            low, high = SWEEP_LIMITS.get(key, (-math.inf, math.inf))
            if not low <= value <= high:
                self.say(f"{LABELS[key]}: {value:g} is outside {low:g}–{high:g}", WARN)
                return
            setattr(self.sweep, key, int(round(value)) if key in SWEEP_INTEGERS else value)
            self.save_settings()
            return
        if value is not None and key in POWER_FIELDS and value < 0:
            self.say(f"{LABELS[key]}: can't be negative", WARN)
            return
        if key == "sphere_factor" and not 0 < value <= 1:
            self.say(f"Power transmission factor: {value:.4g} isn't between 0 and 100 %", WARN)
            return
        if value is not None and key == "exc_nm" and not 200 <= value <= 2000:
            self.say(f"Excitation: {value:g} nm is outside 200–2000 nm", WARN)
            return
        self.settings[key] = value
        if key == "blank_W" or (key == "raw_W" and self.settings["blank_T"] is None):
            self.keep_blank_T()
        self.save_settings()

    def keep_blank_T(self):
        """The blank just measured: its transmission, Blank / Raw (and today's date), kept
        — when the Blank is typed with a Raw beam there, or a Raw beam right after a Blank.
        A new Raw beam later leaves it as it is (see absorption)."""
        raw, blank = self.settings["raw_W"], self.settings["blank_W"]
        ok = raw and blank is not None and 0 < blank / raw <= 1.2
        self.settings["blank_T"] = blank / raw if ok else None
        self.settings["blank_T_from"] = f"{date.today():%Y-%m-%d}" if ok else ""

    def set_cutoff(self, nm, save=True):
        """The cutoff, kept inside the spectrum (None: to the spectrum's end)."""
        if nm is not None and self.emission is not None:
            nm = min(max(nm, float(self.emission.nm[0])), float(self.emission.nm[-1]))
        self.settings["cutoff_nm"] = None if nm is None else round(nm, 2)
        if save:                                        # not while the slider's dragged: close() keeps it
            self.save_settings()

    def set_bin(self, t):
        self.settings["bin"] = BINS[round(t * (len(BINS) - 1))]

    def set_response_kind(self, kind):
        self.settings["response_kind"] = kind
        self.plots["response"].zoom = None
        self.save_settings()

    def toggle_response_log(self):
        plot = self.plots["response"]
        plot.set_log(y_log=not plot.y_log)
        self.settings["response_log"] = plot.y_log
        self.save_settings()

    # --- The emission and its integral ----------------------------------------------------
    def emission_display(self):
        """(nm, y) of the emission as drawn — binned — or None."""
        s = self.emission
        if s is None:
            return None
        key = (id(s), self.settings["bin"])
        if self.binned[0] != key:
            self.binned = (key, bin_spectrum(s.nm, s.y, self.settings["bin"]))
        return self.binned[1]

    def integrated_range(self):
        """(lo, hi) nm of the part integrated — From to the cutoff, inside the spectrum — or None."""
        s = self.emission
        if s is None:
            return None
        start, end = float(s.nm[0]), float(s.nm[-1])
        lo, hi = self.settings["from_nm"], self.settings["cutoff_nm"]
        return (start if lo is None else min(max(lo, start), end), end if hi is None else min(max(hi, start), end))

    def result(self):
        """{"integral", "total", "range"} of the raw emission, or None."""
        s = self.emission
        if s is None:
            return None
        lo, hi = self.integrated_range()
        return {"integral": emission_integral(s.nm, s.y, lo, hi), "total": emission_integral(s.nm, s.y),
                "range": (lo, hi)}

    # --- The conversion: η̄, the absorption (quantum_yield.py, THE MEASUREMENT, ABSORPTION) -----
    def dead_time(self):
        """The saturation correction's τ while it's on, else None (quantum_yield.py, SATURATION)."""
        return DEAD_TIME_S if self.settings["saturation_correction"] else None

    def toggle_saturation(self):
        self.settings["saturation_correction"] = not self.settings["saturation_correction"]
        self.save_settings()

    def blank_power(self):
        """The blank's power now: the Raw beam × the kept blank transmission, or (no raw
        beam, or no transmission kept) the Blank as typed; None if neither."""
        s = self.settings
        if s["raw_W"] is not None and s["blank_T"] is not None:
            return s["raw_W"] * s["blank_T"]
        return s["blank_W"]

    def absorption(self):
        """({"T", "A", "OD", "blank_W" (the blank's power used, blank_power), "absorbed" (the
        share of the raw beam the sample absorbs, (blank − sample) / raw — A itself with
        no raw beam), "blank_loss" (1 − blank / raw; None with no raw beam)}, "") from
        the Absorption tab's powers, or (None, why not)."""
        raw, blank, sample = self.settings["raw_W"], self.blank_power(), self.settings["sample_W"]
        if blank is None or sample is None:
            return None, ("type the power past the sample" if blank is not None
                          else "type the blank's power (once — with the raw beam) and the sample's")
        try:
            a = absorbed_fraction(blank, sample)
            absorbed = absorbed_share(raw, blank, sample) if raw else a
        except QYError as e:
            return None, str(e)
        return {"T": 1 - a, "A": a, "OD": -math.log10(1 - a) if a < 1 else math.inf, "blank_W": blank,
                "absorbed": absorbed, "blank_loss": 1 - blank / raw if raw else None}, ""

    def conversion(self, corrected=True):
        """(emitted_photon_rate's "eta" (η̄ per photon in the sphere — the response over
        the transmission factor — corrected for saturation while that's on; with
        corrected False, the response as measured: per photon at the PM100D, no
        correction), "range" and "extrapolated" for the emission and response loaded,
        or None, why not)."""
        if self.emission is None or self.response is None:
            missing = [n for n, have in (("an emission spectrum", self.emission),
                                         ("a detector response", self.response)) if not have]
            return None, f"load {' and '.join(missing)} on {'its tab' if len(missing) == 1 else 'their tabs'}"
        lo, hi = self.integrated_range()
        try:
            m = emitted_photon_rate(self.emission.nm, self.emission.y, self.response, 0.0, lo, hi,
                                    self.dead_time() if corrected else None,
                                    self.settings["sphere_factor"] if corrected else 1.0)
        except QYError as e:
            return None, str(e)
        return m, ""

    def eta_span(self):
        """(lowest, highest) η the slider spans (quantum_yield.py, eta_span), or None."""
        if self.emission is None or self.response is None:
            return None
        lo, hi = self.integrated_range()
        return eta_span(self.emission.nm, self.emission.y, self.response, lo, hi, self.dead_time(),
                        transmission=self.settings["sphere_factor"])

    def slider_span(self, eta_bar):
        """The slider's ends: η's span, widened to take in η̄ and the η applied."""
        span = self.eta_span()
        if span is None:
            return None
        values = [*span, eta_bar] + ([self.eta_applied] if self.eta_applied else [])
        return min(values), max(values)

    def set_eta(self, t, span, eta_bar):
        """The η slider, at t (0-1) of span; near η̄ (1 % of the track) it snaps back to it."""
        lo, hi = span
        eta = lo + t * (hi - lo)
        self.eta_applied = None if abs(eta - eta_bar) <= 0.01 * (hi - lo) else eta

    # --- The sweep: Power Sweep's, its counts turned into a yield (quantum_yield.py, THE SWEEP) --
    def ensure_sweeper(self):
        """The sweeper, connecting (and starting the server if need be) the first time."""
        if self.sweeper is None:
            self.sweeper = Sweeper().start()
            if self.settings["laser"]:                  # the laser chosen last time
                self.sweeper.devices["laser"] = self.settings["laser"]
        return self.sweeper

    def run_sweep(self):
        """RUN SWEEP: stop the one under way, else power then counts (Power Sweep's Run both)."""
        sw = self.ensure_sweeper()
        if sw.busy:
            sw.stop()
            return
        self.commit_edit()
        if self.viewing is not None:
            self.say("a saved run is shown — Back to live first (its absorption isn't this sample's)", WARN)
            return
        nm = sw.laser_line() or self.settings["exc_nm"]
        if nm is None:
            self.say("type the excitation wavelength first (it's the band's center and the meter's)", WARN)
            return
        self.note = None
        try:
            sw.start_both(dataclasses.replace(self.sweep, wavelength_nm=float(nm)))
        except SweepError as e:
            self.say(str(e), WARN)

    def set_sweep_spacing(self, spacing):
        if not (self.sweeper and self.sweeper.busy):
            self.sweep.spacing = spacing
            self.save_settings()

    def set_tta_model(self, model):
        self.settings["tta_model"] = model
        self.save_settings()

    def toggle_tta_floor(self):
        self.settings["tta_floor"] = not self.settings["tta_floor"]
        self.save_settings()

    def set_sweep_axis(self, axis):
        self.settings["sweep_axis"] = axis
        self.plots["qy"].zoom = None
        self.save_settings()

    def toggle_sweep_log(self):
        plot = self.plots["qy"]
        plot.set_log(x_log=not plot.x_log)
        self.settings["sweep_log_x"] = plot.x_log
        self.save_settings()

    def toggle_counts_log(self):
        on = not self.settings["counts_log"]
        self.plots["counts"].set_log(x_log=on, y_log=on)
        self.settings["counts_log"] = on
        self.save_settings()

    def update(self):
        sw = self.sweeper
        if sw is None:
            return
        if sw.state != self.last_state:
            if sw.state == "running":
                self.sweep_run = None                   # a new sweep: its counts, when they come
            elif sw.state in ("done", "stopped", "error"):
                self.say(sw.message, GOOD if sw.state == "done" else WARN)
            self.last_state = sw.state
        if sw.counts_run is not None and sw.counts_run is not self.live_run:
            self.live_run = self.sweep_run = sw.counts_run

    def sweep_curve(self, run=None):
        """(qy_sweep's dict plus "power" (input, W), "measured" (the count rates as
        measured), "wavelength", "eta" (the η applied: η̄, or the slider's),
        "eta_computed" (η̄), "A", "extrapolated" and "headline" (linear_range_qy's,
        or None) for the shown counts run, or None, why not)."""
        run = run or self.sweep_run
        if run is None or not len(run):
            return None, "run a sweep, or load a Power Sweep counts run (Counts vs power)"
        m, why = self.conversion()
        if m is None:
            return None, why
        ab, why = self.absorption()
        if ab is None:
            return None, f"{why} (Absorption)"
        nm = run.meta.get("wavelength_nm")
        nm = nm if isinstance(nm, float) else self.settings["exc_nm"]
        if nm is None:
            return None, "type the excitation wavelength (Counts vs power, Instrument)"
        power, measured = run.column("power_W"), run.column("count_rate")
        eta = self.eta_applied or m["eta"]
        curve = qy_sweep(power, measured, eta, ab["absorbed"], nm, self.settings["sphere_factor"],
                         run.column("count_rate_std"), self.dead_time())
        curve.update(power=power, measured=measured, wavelength=nm, eta=eta, eta_computed=m["eta"], A=ab["A"],
                     extrapolated=m["extrapolated"], headline=linear_range_qy(curve["qy"], measured),
                     asymptote=tta_fit(curve["absorbed_power"], curve["qy"], curve["qy_std"], measured,
                                       model=self.settings["tta_model"], floor=self.settings["tta_floor"]))
        return curve, ""

    def load_sweep_file(self, path):
        if self.sweeper is not None and self.sweeper.busy:
            self.say("a sweep is running — load when it's done", WARN)
            return
        try:
            run = load_run(path)
        except (OSError, SweepError, ValueError) as e:
            self.say(f"couldn't load {os.path.basename(path)}: {e}", WARN)
            return
        if run.kind != "counts":
            self.say(f"{run.name} is a power run — load a counts run (…_counts.csv)", WARN)
            return
        self.sweep_run = run
        self.plots["counts"].zoom = self.plots["qy"].zoom = None
        self.say(f"sweep: {run.name}")

    def save_sweep_run(self):
        """Save the shown sweep: its Power Sweep files (if they aren't yet) and the QY folder."""
        run = self.sweep_run
        if run is None or not len(run):
            self.say("nothing to save yet — run a sweep, or load one", WARN)
            return
        if self.sweeper is not None and self.sweeper.busy:
            self.say("it's still running — save when it's done (or stopped)", WARN)
            return
        curve, why = self.sweep_curve(run)
        if curve is None:
            self.say(f"can't turn it into a yield yet — {why}", WARN)
            return
        lo, hi = self.integrated_range()
        ab, _ = self.absorption()
        span = self.eta_span()
        values = {
            "lo_nm": lo, "hi_nm": hi, "eta_mean": curve["eta_computed"], "eta_extrapolated_share": curve["extrapolated"],
            "eta_applied": curve["eta"], "eta_overridden": "yes" if self.eta_applied else "no",
            "eta_per": ETA_PER_SPHERE,
            "eta_span_low": span and span[0], "eta_span_high": span and span[1], "eta_span_share": ETA_SPAN_SHARE,
            "raw_power_W": self.settings["raw_W"],
            "blank_power_W": ab["blank_W"], "sample_power_W": self.settings["sample_W"],
            "blank_transmission": self.settings["blank_T"], "blank_transmission_from": self.settings["blank_T_from"],
            "transmittance": ab["T"], "absorbed_fraction": ab["A"], "absorbance_OD": ab["OD"],
            "blank_loss_of_raw": ab["blank_loss"],
            "absorbed_share_used": ab["absorbed"],     # (blank − sample) / raw; A with no raw beam
            "power_transmission_factor": self.settings["sphere_factor"], "excitation_nm": curve["wavelength"],
            "saturation_correction": "on" if self.dead_time() else "off", "dead_time_s": self.dead_time(),
        }
        h = curve["headline"]
        values.update(qy_rate_limit_cps=QY_RATE_LIMIT, qy_linear_range=h and h["qy"],
                      qy_linear_range_std=h and h["std"], qy_linear_range_points=h["n"] if h else 0)
        fit = curve["asymptote"]
        model, floor = self.settings["tta_model"], self.settings["tta_floor"]
        share = ("(s - 1) / (s + 1), s = sqrt(1 + 8 P_absorbed / P_th)" if model == "plain"
                 else "(1 - (4 / x) * (s - 1 - ln((s + 1) / 2))), x = 8 P_absorbed / P_th, s = sqrt(1 + x)  "
                      "(a Gaussian beam; P_th: its centre's)")
        values.update(tta_model=model, tta_floor="yes" if floor else "no",
                      tta_equation=f"QY = QY_tta * {share}" + ("  + QY_floor; QY_inf = QY_tta + QY_floor" if floor
                                                             else "; QY_inf = QY_tta"),
                      qy_asymptote=fit and fit["qy_inf"], qy_asymptote_std=fit and fit["qy_inf_std"],
                      qy_tta=fit and fit["qy_tta"], qy_floor=fit and fit["qy_floor"],
                      tta_threshold_absorbed_W=fit and fit["threshold_W"],
                      tta_threshold_std_W=fit and fit["threshold_std_W"],
                      tta_reached_at_top=fit and fit["reached"], tta_points=fit["n"] if fit else 0)
        try:
            if run.path is None:                        # Power Sweep's own files first
                save_run(run, self.sample, self.notes)
            path = save_sweep(run, curve, self.emission, self.response, values, self.sample, self.notes)
        except OSError as e:
            self.say(f"couldn't save: {e}", WARN)
            return
        self.last_saved = path
        self.say(f"saved {os.path.basename(os.path.dirname(path))}/  (sweep: {run.name})", GOOD)

    # --- Loading ------------------------------------------------------------------------------
    def load_emission_file(self, path, quiet=False):
        try:
            s = load_emission(path)
        except (OSError, QYError, ValueError) as e:
            if not quiet:
                self.say(f"couldn't load {os.path.basename(path)}: {e}", WARN)
            return
        if len(s.nm) < 2:
            self.say(f"{os.path.basename(path)}: too few points to integrate", WARN)
            return
        self.emission = s
        self.eta_applied = None                         # a new spectrum: its own η̄
        self.plots["emission"].zoom = self.plots["overlay"].zoom = None
        self.settings["emission_path"] = os.path.abspath(path)
        self.set_cutoff(self.settings["cutoff_nm"])     # kept inside this spectrum (and saved)
        if not quiet:
            self.say(f"emission: {os.path.basename(path)}")

    def load_response_file(self, path, quiet=False):
        try:
            r = load_response(path)
        except (OSError, QYError, ValueError) as e:
            if not quiet:
                self.say(f"couldn't load {os.path.basename(path)}: {e}", WARN)
            return
        self.response = r
        self.eta_applied = None                         # a new response: its own η̄
        self.plots["response"].zoom = self.plots["overlay"].zoom = None
        self.settings["response_path"] = os.path.abspath(path)
        self.save_settings()
        if not quiet:
            skipped = f" ({len(r.skipped)} failed wavelength{'s' if len(r.skipped) != 1 else ''} left out)" \
                if r.skipped else ""
            self.say(f"detector response: {r.name}{skipped}", WARN if r.skipped else TITLE)

    def choose_file(self, kind):
        """Load… : Windows' own open dialog, in the kind's folder."""
        title, types = {"emission": ("Load an emission spectrum", [("Spectra", "*.csv"), ("All files", "*.*")]),
                        "response": ("Load a detector response (spectral_response_quick)",
                                     [("Response runs", "quick_*.csv"), ("CSV", "*.csv"), ("All files", "*.*")]),
                        "sweep": ("Load a Power Sweep counts run",
                                  [("Counts runs", "*_counts*.csv"), ("CSV", "*.csv"), ("All files", "*.*")])}[kind]
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askopenfilename(parent=root, title=title, initialdir=self.data_folder(kind, make=False),
                                              filetypes=types)
            root.destroy()
        except Exception as e:                          # no Tk: say so rather than crash
            self.say(f"no file dialog: {e}", WARN)
            return
        if not path:
            return
        if kind == "emission" and os.path.basename(path) == "spectra_log.csv":
            self.say("that's the folder's log, not a spectrum — pick one of the others", WARN)
        elif kind == "emission":
            self.load_emission_file(path)
        elif kind == "sweep":
            self.load_sweep_file(path)
        else:
            self.load_response_file(path)

    def data_folder(self, kind, make=True):
        """The loaded file's folder, else (emission) today's spectra, else the kind's folder."""
        shown = self.emission.readings.get("path") if kind == "emission" and self.emission else \
            self.response.path if kind == "response" and self.response else \
            self.sweep_run.path if kind == "sweep" and self.sweep_run else None
        if shown and os.path.isdir(os.path.dirname(shown)):
            return os.path.dirname(shown)
        if kind == "qy":
            if self.last_saved and os.path.isdir(os.path.dirname(self.last_saved)):
                return os.path.dirname(self.last_saved)
            if make:
                os.makedirs(DATA_DIR, exist_ok=True)
            return DATA_DIR
        base = {"emission": spectra_dir(), "response": RESPONSE_DIR, "sweep": SWEEP_DIR}[kind]
        today = run_folder() if kind == "sweep" else os.path.join(base, f"{date.today():%Y-%m-%d}")
        if kind in ("emission", "sweep") and os.path.isdir(today):
            return today
        if make:
            os.makedirs(base, exist_ok=True)
        return base

    def save(self):
        """Save (Ctrl+S, from any tab): the shown sweep and its yield (quantum_yield.py, THE SWEEP)."""
        self.save_sweep_run()

    # --- A saved run, shown again (quantum_yield.py, LOADING) -----------------------------------
    def choose_saved(self):
        """Load run… (Ctrl+Shift+O): Windows' folder dialog, in the saved runs' folder."""
        start = os.path.dirname(os.path.dirname(self.last_saved)) if self.last_saved else DATA_DIR
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askdirectory(parent=root, title="Load a saved run (a qysweep_… folder)",
                                           initialdir=start if os.path.isdir(start) else HERE, mustexist=True)
            root.destroy()
        except Exception as e:                          # no Tk: say so rather than crash
            self.say(f"no folder dialog: {e}", WARN)
            return
        if path:
            self.open_saved(path)

    def open_saved(self, path):
        """Show a saved run: its inputs (the copies in its folder), its absorption and
        settings, its counts run — over the live ones, kept for Back to live. Nothing
        it puts back is kept for next time; Save makes a new folder."""
        if self.sweeper is not None and self.sweeper.busy:
            self.say("a sweep is running — load when it's done", WARN)
            return
        try:
            saved = load_saved(path)
        except (OSError, QYError) as e:
            self.say(f"couldn't load it: {e}", WARN)
            return
        self.commit_edit()
        if self.viewing is None:
            live = {key: self.settings[key] for key in VIEW_KEYS}
            live.update(emission=self.emission, response=self.response, sweep_run=self.sweep_run,
                        sample=self.sample, notes=self.notes, last_saved=self.last_saved,
                        eta_applied=self.eta_applied)
        else:
            live = self.viewing[1]                      # one saved run after another: back to the same live
        self.viewing = (saved, live)                    # first: no settings are written from here on
        g, s = saved.get, self.settings
        s.update(from_nm=g("lo_nm"), cutoff_nm=g("hi_nm"), raw_W=g("raw_power_W"), blank_W=g("blank_power_W"),
                 sample_W=g("sample_power_W"), blank_T=g("blank_transmission"),
                 blank_T_from=self.header_text(saved, "blank_transmission_from"),
                 sphere_factor=g("power_transmission_factor") or SPHERE_TRANSMISSION, exc_nm=g("excitation_nm"),
                 saturation_correction=saved.header.get("saturation_correction") == "on")   # none: from before it
        if saved.header.get("tta_model") in TTA_MODELS:     # none (saved before the fit): the switch as it is
            s["tta_model"] = saved.header["tta_model"]
        if saved.header.get("tta_floor") in ("yes", "no"):
            s["tta_floor"] = saved.header["tta_floor"] == "yes"
        self.emission = self.response = self.sweep_run = None
        if saved.emission:
            self.load_emission_file(saved.emission, quiet=True)
        if saved.response:
            self.load_response_file(saved.response, quiet=True)
            if self.response is not None and os.path.dirname(saved.response) == os.path.dirname(saved.path):
                self.response.saved_group = self.header_text(saved, "response_group")
        if saved.counts:
            try:
                self.sweep_run = load_run(saved.counts)
            except (OSError, SweepError, ValueError):
                pass
        self.sample, self.notes = self.header_text(saved, "name"), self.header_text(saved, "notes")
        self.eta_applied = g("eta_applied") if saved.header.get("eta_overridden") == "yes" else None
        if self.eta_applied and "eta_per" not in saved.header:      # saved per photon at the PM100D: to the sphere's
            self.eta_applied /= g("power_transmission_factor") or SPHERE_TRANSMISSION
        self.last_saved = saved.path
        for plot in self.plots.values():
            plot.zoom = None
        self.tab, self.laser_menu = "qy", None
        missing = [n for n, have in (("emission", self.emission), ("detector response", self.response),
                                     ("counts run", self.sweep_run or not saved.header.get("counts_file")))
                   if not have]
        if missing:
            self.say(f"{saved.name}: couldn't find its {', '.join(missing)}", WARN)
        else:
            self.say(f"viewing {saved.name}")

    @staticmethod
    def header_text(saved, key):
        v = saved.header.get(key, "")
        return f"{v:g}" if isinstance(v, float) else v      # a name like "5" was read as a number

    def back_to_live(self):
        """Back to what was shown before the saved run (its settings kept for next time again)."""
        if self.viewing is None:
            return
        self.commit_edit()
        saved, live = self.viewing
        self.viewing = None
        self.settings.update({key: live[key] for key in VIEW_KEYS})
        self.emission, self.response, self.sweep_run = live["emission"], live["response"], live["sweep_run"]
        self.sample, self.notes, self.eta_applied = live["sample"], live["notes"], live["eta_applied"]
        if self.last_saved == saved.path:               # not saved anything since: the live session's last
            self.last_saved = live["last_saved"]
        self.binned = (None, None)
        for plot in self.plots.values():
            plot.zoom = None
        self.save_settings()
        self.say("back to live")

    def view_check(self):
        """(text, color): the saved run's QY against what it computes as now, or None."""
        saved = self.viewing[0]
        then = saved.get("qy_linear_range")
        curve, _ = self.sweep_curve()
        now = curve and curve["headline"]
        if then is None or not now:
            return None
        if abs(now["qy"] / then - 1) <= 1e-3:
            return f"QY {then * 100:.4g} %, as saved", GOOD
        text = f"saved QY {then * 100:.4g} %, now {now['qy'] * 100:.4g} %"
        tau = saved.get("dead_time_s")
        if "eta_per" not in saved.header:               # saved before η was per photon in the sphere
            text += f"  (η now per photon in the sphere: × {self.settings['sphere_factor']:.3g})"
        elif self.dead_time() and tau and abs(tau - DEAD_TIME_S) > 1e-12:
            text += f"  (τ was {tau * 1e9:.3g} ns, now {DEAD_TIME_S * 1e9:.3g})"
        return text, WARN

    def draw_viewing(self, surface, bar):
        """The bar over the screen while a saved run is shown: which, the check, Back to live."""
        saved = self.viewing[0]
        pygame.draw.rect(surface, shade(ACCENT, 0.2), bar, border_radius=8)
        pygame.draw.rect(surface, shade(ACCENT, 0.55), bar, width=1, border_radius=8)
        button = pygame.Rect(bar.right - 130, bar.y + 5, 122, bar.height - 10)
        self.button(surface, button, "Back to live", self.back_to_live, size=15)
        check = self.view_check()
        f = font(14)
        x, right = bar.x + 12, button.x - 12
        if check is not None:
            cs = f.render(clip_text(check[0], f, (right - x) // 2), True, check[1])
            surface.blit(cs, cs.get_rect(midright=(right, bar.centery)))
            right -= cs.get_width() + 16
        when = self.header_text(saved, "saved")
        ts = f.render(clip_text(f"VIEWING  {saved.name}" + (f"   ·   saved {when}" if when else ""), f, right - x),
                      True, ACCENT)
        surface.blit(ts, ts.get_rect(midleft=(x, bar.centery)))

    def open_folder(self, kind):
        try:
            os.startfile(self.data_folder(kind))
        except (OSError, AttributeError) as e:
            self.say(f"couldn't open the folder: {e}", WARN)

    # --- Events -----------------------------------------------------------------------------
    def shown_plot(self):
        """The Plot on the screen now, or None (Absorption draws bars)."""
        if self.tab == "response" and self.settings["response_kind"] == "overlay":
            return self.plots["overlay"]
        return self.plots.get(self.tab)

    def on_event(self, event):
        plot = self.shown_plot()
        if plot is not None:
            plot.handle(event, self.mouse)

    def on_key(self, event):
        if event.key == pygame.K_ESCAPE and self.laser_menu is not None:
            self.laser_menu = None
            return
        if event.mod & pygame.KMOD_CTRL:
            if event.key == pygame.K_o and event.mod & pygame.KMOD_SHIFT:
                self.choose_saved()
            elif event.key == pygame.K_o and self.tab != "absorption":
                self.choose_file(self.tab if self.tab in ("emission", "response") else "sweep")
            elif event.key == pygame.K_s:
                self.commit_edit()
                self.save()
            return
        if self.tab == "emission" and self.emission is not None and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
            step = CUTOFF_STEP_NM * (10 if event.mod & pygame.KMOD_SHIFT else 1)
            cut = self.settings["cutoff_nm"]
            if cut is None:
                cut = float(self.emission.nm[-1])
            self.set_cutoff(cut + (step if event.key == pygame.K_RIGHT else -step))

    def close(self):
        self.back_to_live()                             # the live settings are the ones kept
        self.save_settings()
        if self.sweeper is not None:
            self.sweeper.close()

    def status_line(self):
        sw = self.sweeper
        if self.tab in ("counts", "qy") and sw is not None:
            if sw.busy:
                return sw.phase, PENDING, ""
            if not sw.client.connected:
                return STATUS_TEXT["offline"], LABEL, ""
            return "", LABEL, self.sweep_run.name if self.sweep_run is not None and self.sweep_run.path else ""
        loaded = [n for n, have in (("emission", self.emission), ("detector response", self.response)) if have]
        text = "loaded: " + ", ".join(loaded) if loaded else "load an emission spectrum and a detector response"
        right = {"emission": self.emission.readings.get("file", "") if self.emission else "",
                 "response": self.response.name if self.response else ""}.get(self.tab, "")
        return text, LABEL, right

    # --- Drawing ----------------------------------------------------------------------------
    def draw(self, surface, area):
        self.draw_instrument(surface, pygame.Rect(area.x, area.y, area.width - PANEL_W, area.height))
        self.draw_panel(surface, pygame.Rect(area.right - PANEL_W, area.y, PANEL_W, area.height))
        if self.laser_menu is not None and self.tab == "counts":
            self.draw_laser_menu(surface, area)

    def draw_instrument(self, surface, area):
        body = area.inflate(-2 * PAD, -2 * PAD)
        pygame.draw.rect(surface, (12, 12, 16), body.move(0, 4), border_radius=14)
        pygame.draw.rect(surface, BODY, body, border_radius=14)
        pygame.draw.rect(surface, shade(BODY, 1.6), body, width=2, border_radius=14)
        header_h = 48
        cy = body.y + header_h // 2 + 4
        ts = font(22).render("Quantum Yield", True, (200, 204, 218))
        title = ts.get_rect(midleft=(body.x + PAD, cy))
        surface.blit(ts, title)
        tabs_x = title.right + 24
        tabs_w = min(680, body.right - PAD - tabs_x - 150)
        if tabs_w > 450:
            self.tabs(surface, tabs_x, cy - 18, tabs_w, TABS, self.tab, self.set_tab, height=36, size=14)
        self.draw_chip(surface, tabs_x + max(tabs_w, 0) + 16, cy, body.right - PAD)

        screen = pygame.Rect(body.x + 12, body.y + header_h + 8, body.width - 24, body.height - header_h - 20)
        if self.viewing is not None:
            self.draw_viewing(surface, pygame.Rect(screen.x - 3, screen.y - 3, screen.width + 6, VIEW_H))
            screen.y += VIEW_H + 8
            screen.height -= VIEW_H + 8
        pygame.draw.rect(surface, (16, 16, 20), screen.inflate(6, 6), border_radius=10)
        pygame.draw.rect(surface, SCREEN, screen, border_radius=8)
        clip = surface.get_clip()
        surface.set_clip(screen)
        try:
            {"emission": self.draw_emission_screen, "response": self.draw_response_screen,
             "absorption": self.draw_absorption_screen, "counts": self.draw_counts_screen,
             "qy": self.draw_qy_screen}[self.tab](surface, screen)
        finally:
            surface.set_clip(clip)

    def set_tab(self, key):
        self.tab = key
        self.laser_menu = None
        if key in ("counts", "qy"):
            self.ensure_sweeper()

    def chip(self):
        """(text, color) for the header: what the shown tab has."""
        if self.tab == "emission":
            return (f"FILE  {self.emission.readings.get('file', '')}", ACCENT) if self.emission \
                else ("NO SPECTRUM", LABEL)
        if self.tab == "response":
            return (f"FILE  {self.response.name}", ACCENT) if self.response else ("NO RESPONSE", LABEL)
        if self.tab == "absorption":
            ab, _ = self.absorption()
            return (f"ABSORBS  {ab['absorbed']:.2%}", GOOD) if ab else ("NO POWERS", LABEL)
        if self.tab == "counts" or (self.sweeper is not None and self.sweeper.busy):
            return self.sweep_chip()
        curve, _ = self.sweep_curve()
        h = curve and curve["headline"]
        fit = curve and curve["asymptote"]
        if fit:
            return (f"QY  {fit['qy_inf'] * 100:.4g} % asymptote   (TTA fit, P_th "     # (the font has no ∞)
                    f"{format_si(fit['threshold_W'], 'W', 3)})", GOOD)
        if h:
            return f"QY  {h['qy'] * 100:.4g} %   ({h['n']} points up to {h['limit'] / 1e6:g} Mcps)", GOOD
        if curve is not None:
            return f"NO POINT UP TO {QY_RATE_LIMIT / 1e6:g} Mcps", WARN
        have = (self.emission is not None) + (self.response is not None)
        return (f"INPUTS  {have} / 2", GOOD if have == 2 else LABEL) if have < 2 else self.sweep_chip()

    def sweep_chip(self):
        sw, run = self.sweeper, self.sweep_run
        if sw is not None and sw.busy:
            done, n = sw.progress
            if sw.phase.startswith("laser warming"):
                return f"LASER WARMING UP  ·  {sw.phase.split(': ')[-1]}", PENDING
            if done:
                return f"{'POWER' if sw.kind == 'power' else 'COUNTS'}  {done} / {n}", LIVE
            return "PREPARING", PENDING
        if run is None or not len(run):
            return "NO SWEEP", LABEL
        if run.path:
            return f"FILE  {run.name}", ACCENT
        return f"MEASURED  ·  {len(run)} points  ·  not saved", GOOD

    def draw_chip(self, surface, x, cy, right):
        text, color = self.chip()
        f = font(14, bold=True)
        if right - x < 80:
            return
        ts = f.render(clip_text(text, f, right - x - 20), True, color)
        chip = ts.get_rect(midleft=(x + 10, cy)).inflate(20, 10)
        pygame.draw.rect(surface, shade(color, 0.22), chip, border_radius=6)
        pygame.draw.rect(surface, shade(color, 0.6), chip, width=1, border_radius=6)
        surface.blit(ts, ts.get_rect(center=chip.center))

    def plot_mouse(self):
        return self.mouse if self.modal is None else (-1, -1)

    def draw_emission_screen(self, surface, screen):
        plot = self.plots["emission"]
        data = self.emission_display()
        series = [Series(data[0], data[1], color=EMISSION_COLOR, markers=False)] if data else []
        plot.draw(surface, screen, series, self.plot_mouse(), "load an emission spectrum (Ctrl+O)")
        if data is not None and plot.rect is not None:
            self.draw_integrated(surface, plot, *data)

    def draw_integrated(self, surface, plot, nm, y):
        """The part integrated, filled under the curve, and the cutoff's line and label."""
        rng = self.integrated_range()
        r, (_, (ylo, yhi)) = plot.rect, plot.view
        to_y = lambda v: r.y + (yhi - v) / (yhi - ylo) * (r.height - 1)                 # noqa: E731
        clip = surface.get_clip()
        surface.set_clip(r.clip(clip))
        inside = (nm >= rng[0]) & (nm <= rng[1])
        if inside.sum() >= 2:
            xs = np.concatenate(([rng[0]], nm[inside], [rng[1]]))
            ys = np.concatenate(([np.interp(rng[0], nm, y)], y[inside], [np.interp(rng[1], nm, y)]))
            base = min(max(to_y(0.0), r.y), r.bottom - 1)
            pts = [(plot.x_px(a) - r.x, min(max(to_y(b), -1e4), 1e4) - r.y) for a, b in zip(xs, ys)]
            poly = [(pts[0][0], base - r.y)] + pts + [(pts[-1][0], base - r.y)]
            layer = pygame.Surface(r.size, pygame.SRCALPHA)
            pygame.draw.polygon(layer, (*EMISSION_COLOR, 60), poly)
            surface.blit(layer, r.topleft)
        cut = self.settings["cutoff_nm"]
        if cut is not None:
            x = plot.x_px(cut)
            if x is not None and r.x <= x < r.right:
                x = round(x)
                pygame.draw.line(surface, CUTOFF_COLOR, (x, r.y), (x, r.bottom - 1), 2)
                ts = font(15, bold=True).render(f"cutoff {cut:.1f} nm", True, CUTOFF_COLOR)
                box = ts.get_rect(topleft=(x + 8, r.y + 8))
                if box.right > r.right - 4:
                    box.topright = (x - 8, r.y + 8)
                surface.blit(ts, box)
        surface.set_clip(clip)

    def response_series(self):
        r = self.response
        if r is None:
            return []
        y = r.column(self.settings["response_kind"]) if self.settings["response_kind"] in r.columns \
            else np.full(len(r), np.nan)
        return [Series(r.nm, y, color=RESPONSE_COLOR)]

    def draw_response_screen(self, surface, screen):
        if self.settings["response_kind"] == "overlay":
            self.draw_overlay(surface, screen)
            return
        plot = self.plots["response"]
        label, unit = RESPONSE_KINDS[self.settings["response_kind"]]
        plot.y_label = f"{label} ({unit})"
        plot.y_fmt = lambda v: f"{v:.4g} {unit}"
        plot.draw(surface, screen, self.response_series(), self.plot_mouse(),
                  "load a spectral_response_quick run (Ctrl+O)")
        if self.settings["response_kind"] == "response_per_photon" and plot.rect is not None:
            m, _ = self.conversion(corrected=False)     # as the curve is drawn: as measured
            if m is not None:
                self.hline(surface, plot, m["eta"], EMISSION_COLOR,
                           f"η̄ over the emission ({m['range'][0]:.0f}–{m['range'][1]:.0f} nm), as measured "
                           f"(per photon at the PM100D): {m['eta']:.4g} {unit}")

    def draw_absorption_screen(self, surface, screen):
        """The beam as bars: the powers measured past the blank and the sample, and
        where the input power goes — to the sphere, then absorbed or passed on."""
        ab, why = self.absorption()
        f = self.settings["sphere_factor"]
        raw, sample = self.settings["raw_W"], self.settings["sample_W"]
        blank = self.blank_power()
        x, y = screen.x + 36, screen.y + 28
        label_w, text_w = 230, 210
        bar_w = max(screen.width - 72 - label_w - text_w, 60)

        def heading(text, y):
            surface.blit(font(15, bold=True).render(text, True, AXIS_TEXT), (x, y))
            return y + 34

        def bar(label, share, power, color, y):
            surface.blit(font(16).render(label, True, LABEL), (x, y + 4))
            track = pygame.Rect(x + label_w, y, bar_w, 28)
            pygame.draw.rect(surface, shade(SCREEN, 1.6), track, border_radius=5)
            if share is not None:
                fill = track.copy()
                fill.width = max(round(bar_w * min(max(share, 0.0), 1.0)), 2)
                pygame.draw.rect(surface, shade(color, 0.75), fill, border_radius=5)
                pygame.draw.rect(surface, color, fill, width=1, border_radius=5)
            text = "—" if share is None else f"{share:.2%}"
            if power is not None:
                text += f"   {format_si(power, 'W')}"
            surface.blit(font(16, bold=True).render(text, True, TITLE if share is not None else LABEL),
                         (track.right + 14, y + 4))
            return y + 42

        if raw:                                         # shares of the raw beam
            y = heading("MEASURED  —  shares of the raw beam (no cuvette)", y)
            y = bar("Raw beam", 1.0, raw, BEAM_COLOR, y)
            y = bar("Past the blank", None if blank is None else blank / raw, blank, BEAM_COLOR, y)
            y = bar("Past the sample", None if sample is None else sample / raw, sample, BEAM_COLOR, y)
        else:
            y = heading("MEASURED  —  the power past the blank, and past the sample", y)
            y = bar("Past the blank", 1.0 if blank is not None else None, blank, BEAM_COLOR, y)
            y = bar("Past the sample", ab and ab["T"], sample, BEAM_COLOR, y)
        if ab is None:
            surface.blit(font(15).render(why, True, WARN if blank is not None and sample is not None else LABEL),
                         (x + label_w, y))
            y += 30
        y += 26
        y = heading("WHERE THE INPUT POWER GOES  —  shares of it", y)
        y = bar("Input power", 1.0, None, BEAM_COLOR, y)
        y = bar("Reaches the sphere", f, None, BEAM_COLOR, y)
        loss = ab and ab["blank_loss"]
        if ab is None or loss is not None:              # what the blank alone takes: not the dye's
            y = bar("Lost to the blank", loss and f * loss, None, LABEL, y)
        y = bar("Absorbed by the sample", ab and f * ab["absorbed"], None, GOOD, y)
        y = bar("Passes the sample", ab and f * (1 - (loss or 0) - ab["absorbed"]), None, RESPONSE_COLOR, y)
        if ab is not None and loss is None:
            surface.blit(font(15).render("no raw beam: the blank's own loss is unknown, so it's counted "
                                         "as the sample's (absorbed too high)", True, WARN), (x + label_w, y))

    def draw_overlay(self, surface, screen):
        """The emission as photon flux (P·λ) and the response per photon, each
        normalized to its peak; the range both integrals run over, tinted."""
        series = []
        data = self.emission_display()
        if data is not None:
            flux = data[1] * data[0]
            if np.nanmax(flux) > 0:
                series.append(Series(data[0], flux / np.nanmax(flux), color=EMISSION_COLOR, markers=False,
                                     label="emission photons  P·λ"))
        r = self.response
        if r is not None and "response_per_photon" in r.columns:
            eta = r.eta(self.dead_time())
            if np.isfinite(eta).any() and np.nanmax(eta) > 0:
                series.append(Series(r.nm, eta / np.nanmax(eta), color=RESPONSE_COLOR, label="η  per photon"))
        plot = self.plots["overlay"]
        plot.draw(surface, screen, series, self.plot_mouse(), "load the emission (its tab) and a response")
        if plot.rect is None or not series:
            return
        rect = plot.rect
        rng = self.integrated_range()
        if rng is not None:
            x0, x1 = (round(min(max(plot.x_px(v), rect.x), rect.right)) for v in rng)
            if x1 > x0:
                tint = pygame.Surface((x1 - x0, rect.height), pygame.SRCALPHA)
                tint.fill((*GOOD, 22))
                surface.blit(tint, (x0, rect.y))
        self.legend(surface, rect, series)

    def legend(self, surface, rect, series):
        """The series' labels, top right."""
        f, x = font(14), rect.right - 8
        for s in reversed(series):
            ts = f.render(s.label, True, s.color)
            box = ts.get_rect(topright=(x, rect.y + 8))
            surface.blit(ts, box)
            pygame.draw.line(surface, s.color, (box.x - 22, box.centery), (box.x - 6, box.centery), 3)
            x = box.x - 36

    def hline(self, surface, plot, value, color, text):
        """A dashed line across the plot at y = value, labelled (nothing if it's out of view)."""
        r, (_, (ylo, yhi)) = plot.rect, plot.view
        v = Plot._space([value], plot.y_log)[0]
        if not (np.isfinite(v) and ylo < v < yhi):
            return
        y = round(r.y + (yhi - v) / (yhi - ylo) * (r.height - 1))
        for x0 in range(r.x, r.right, 14):
            pygame.draw.line(surface, shade(color, 0.8), (x0, y), (min(x0 + 7, r.right - 1), y), 2)
        ts = font(14).render(text, True, color)
        surface.blit(ts, ts.get_rect(bottomleft=(r.x + 10, y - 4)))

    def draw_counts_screen(self, surface, screen):
        """The count rate (dark subtracted) at each point vs the input power; with the
        saturation correction on, the rates it's corrected to too."""
        plot, sw, run = self.plots["counts"], self.sweeper, self.sweep_run
        series = []
        if run is not None and len(run):
            live = sw is not None and sw.busy and run is sw.counts_run
            x, c = run.column("power_W") * 1e6, run.column("count_rate")
            order = np.arange(len(x)) if live else x.argsort()
            order = order[np.isfinite(x[order]) & np.isfinite(c[order])]
            series.append(Series(x[order], c[order], color=COUNTS_COLOR, err=run.column("count_rate_std")[order],
                                 mark_last=live, label="measured"))
            if self.dead_time() and len(order):
                fixed = corrected_rate(c[order], self.dead_time())
                ok = np.isfinite(fixed)
                series.append(Series(x[order][ok], fixed[ok], color=CORRECTED_COLOR,
                                     label="corrected for saturation"))
        if sw is not None and sw.busy and sw.kind == "power":
            empty = "measuring the power at each position — the counts come next"
        elif sw is not None and sw.busy:
            empty = ""
        else:
            empty = "press RUN SWEEP (Instrument), or load a counts run (Ctrl+O)"
        plot.draw(surface, screen, series, self.plot_mouse(), empty)
        if not series or plot.rect is None:
            return
        self.hline(surface, plot, QY_RATE_LIMIT, GOOD, f"{QY_RATE_LIMIT / 1e6:g} Mcps: the QY's points end here")
        self.hline(surface, plot, SATURATION_GOOD_TO, WARN,
                   f"{SATURATION_GOOD_TO / 1e6:g} Mcps: the correction good to ±2 % up to here")
        if len(series) > 1:
            self.legend(surface, plot.rect, series)

    def draw_qy_screen(self, surface, screen):
        """QY (%) at each point vs power, and the sweep's one QY (≤ 10 Mcps), dashed."""
        plot, sw, run = self.plots["qy"], self.sweeper, self.sweep_run
        absorbed = self.settings["sweep_axis"] == "absorbed"
        plot.x_label = f"{'absorbed' if absorbed else 'input'} power (µW)"
        curve, why = self.sweep_curve()
        series = []
        if curve is not None:
            live = sw is not None and sw.busy and run is sw.counts_run
            x = (curve["absorbed_power"] if absorbed else curve["power"]) * 1e6
            order = np.arange(len(x)) if live else x.argsort()
            order = order[np.isfinite(x[order]) & np.isfinite(curve["qy"][order])]     # no power: no yield
            series.append(Series(x[order], curve["qy"][order] * 100, color=QY_COLOR,
                                 err=curve["qy_std"][order] * 100, mark_last=live))
        if sw is not None and sw.busy and sw.kind == "power":
            empty = "measuring the power at each position — the yield comes with the counts"
        elif sw is not None and sw.busy:
            empty = ""
        else:
            empty = why or "run a sweep on Counts vs power, or load a counts run (Ctrl+O)"
        fit = curve and series and curve["asymptote"]
        if fit:                                         # the TTA fit, drawn under the points
            pa = curve["absorbed_power"]
            pa = pa[np.isfinite(pa) & (pa > 0)]
            p_abs = np.geomspace(pa.min(), pa.max(), 400) if plot.x_log else np.linspace(0, pa.max(), 400)
            per = np.nanmedian(curve["power"] / curve["absorbed_power"])    # input per absorbed: one number
            series.insert(0, Series((p_abs if absorbed else p_abs * per) * 1e6,
                                    tta_curve(p_abs, fit) * 100, color=FIT_COLOR, markers=False,
                                    label=f"TTA fit, {TTA_MODELS[fit['model']]}" + (" + floor" if fit["floor"] else "")))
        plot.draw(surface, screen, series, self.plot_mouse(), empty)
        h = curve and curve["headline"]
        if series and plot.rect is not None and fit:
            self.hline(surface, plot, fit["qy_inf"] * 100, GOOD,
                       f"asymptote {fit['qy_inf'] * 100:.4g} ± {fit['qy_inf_std'] * 100:.2g} %"
                       + (f" (floor {fit['qy_floor'] * 100:.3g} %)" if fit["floor"] else "")
                       + f"  ·  top at {fit['reached']:.0%}  ·  χ²/dof {fit['chi2_dof']:.3g}")
        elif series and plot.rect is not None and h:
            self.hline(surface, plot, h["qy"] * 100, GOOD,
                       f"QY up to {h['limit'] / 1e6:g} Mcps: {h['qy'] * 100:.4g} %  ({h['n']} points)")

    # The panel: one per tab.
    def draw_panel(self, surface, panel):
        pygame.draw.rect(surface, PANEL_BG, panel)
        pygame.draw.line(surface, PANEL_BORDER, panel.topleft, panel.bottomleft)
        x, w = panel.x + PAD, panel.width - 2 * PAD
        y = panel.y + 18
        {"emission": self.draw_emission_panel, "response": self.draw_response_panel,
         "absorption": self.draw_absorption_panel, "counts": self.draw_counts_panel,
         "qy": self.draw_qy_panel}[self.tab](surface, x, y, w)

    def file_buttons(self, surface, kind, x, y, w):
        half = (w - 10) // 2
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Load…   Ctrl+O", lambda: self.choose_file(kind),
                    size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Open folder",
                    lambda: self.open_folder(kind), size=15)
        return y + 34 + 20

    def hint(self, surface, x, y, text="drag: zoom  ·  right-drag: pan  ·  double-click: all"):
        f = font(13)
        surface.blit(f.render(clip_text(text, f, PANEL_W - 2 * PAD), True, AXIS_TEXT), (x, y + 6))

    def draw_emission_panel(self, surface, x, y, w):
        s = self.emission
        y = self.section(surface, "SPECTRUM", x, y, w)
        if s is not None:
            r = s.readings
            y = self.text_row(surface, "File", r.get("file", ""), x, y, w, color=ACCENT)
            taken = []
            if isinstance(r.get("integration_ms"), float):
                taken.append(f"{r['integration_ms']:g} ms")
            if isinstance(r.get("scans"), float):
                taken.append(f"×{r['scans']:g}")
            if r.get("time"):
                taken.append(str(r["time"])[5:16])
            y = self.text_row(surface, "Taken", "  ".join(taken) or "—", x, y, w)
            y = self.text_row(surface, "Range", f"{s.nm[0]:.1f} – {s.nm[-1]:.1f} nm", x, y, w)
            if r.get("saturated"):
                y = self.text_row(surface, "Note", "SATURATED", x, y, w, color=WARN)
        else:
            y = self.text_row(surface, "File", "none loaded", x, y, w, color=LABEL)
            y += 2 * 31
        y = self.file_buttons(surface, "emission", x, y, w)

        y = self.section(surface, "INTEGRATE", x, y, w)
        y = self.field_row(surface, "from_nm", "From", x, y, w)
        y = self.field_row(surface, "cutoff_nm", "To the cutoff", x, y, w)
        if s is not None:
            lo, hi = float(s.nm[0]), float(s.nm[-1])
            cut = self.settings["cutoff_nm"]
            t = 1.0 if cut is None else (cut - lo) / (hi - lo)
            y = self.slider(surface, x, y, w, t, lambda t: self.set_cutoff(lo + t * (hi - lo), save=False))
        y += 10

        y = self.section(surface, "RESULT", x, y, w)
        res = self.result()
        if res is not None:
            y = self.text_row(surface, "Integral", f"{res['integral']:.5g}  a.u.·nm", x, y, w, color=TITLE)
            y = self.text_row(surface, "Over", f"{res['range'][0]:.1f} – {res['range'][1]:.1f} nm", x, y, w)
            share = res["integral"] / res["total"] if res["total"] else math.nan
            y = self.text_row(surface, "Of the whole", f"{share:.1%}" if math.isfinite(share) else "—", x, y, w)
        else:
            y = self.text_row(surface, "Integral", "—", x, y, w, color=LABEL)
            y += 2 * 31
        y += 10

        y = self.section(surface, "SMOOTHING", x, y, w)
        b = self.settings["bin"]
        y = self.text_row(surface, "Bin (view only)", f"{b} px" if b > 1 else "off (1 px)", x, y, w)
        y = self.slider(surface, x, y, w, BINS.index(b) / (len(BINS) - 1), self.set_bin)
        self.hint(surface, x, y)

    def draw_response_panel(self, surface, x, y, w):
        r = self.response
        y = self.section(surface, "RUN", x, y, w)
        if r is not None:
            y = self.text_row(surface, "File", r.name, x, y, w, color=ACCENT)
            y = self.text_row(surface, "Group", r.group or "—", x, y, w)
            first, last = r.measured()
            y = self.text_row(surface, "Taken", first[5:16] if first else "—", x, y, w)
            y = self.text_row(surface, "Wavelengths", f"{len(r)},  {r.nm[0]:g} – {r.nm[-1]:g} nm", x, y, w)
            if r.skipped:
                y = self.text_row(surface, "Failed (left out)", f"{len(r.skipped)}", x, y, w, color=WARN)
        else:
            y = self.text_row(surface, "File", "none loaded", x, y, w, color=LABEL)
            y += 3 * 31
        y = self.file_buttons(surface, "response", x, y, w)

        y = self.section(surface, "DISPLAY", x, y, w)
        y = self.choice_row(surface, "Per", RESPONSE_VIEWS, self.settings["response_kind"], self.set_response_kind,
                            x, y, w, seg_w=(w - 40) // 3)
        plot = self.plots["response"]
        overlay = self.settings["response_kind"] == "overlay"
        y = self.toggle_row(surface, "Log response axis", plot.y_log, False, self.toggle_response_log, x, y, w,
                            ok=not overlay)
        y += 10

        y = self.section(surface, "READINGS", x, y, w)
        if r is not None:
            dark = r.columns.get("dark_rate")
            y = self.text_row(surface, "Dark rate", f"{dark[0]:,.0f} counts/s" if dark is not None
                              and np.isfinite(dark[0]) else "—", x, y, w)
            p = r.columns.get("power_net_mW")
            if p is not None and np.isfinite(p).any():
                y = self.text_row(surface, "Power", f"{np.nanmin(p):.3g} – {np.nanmax(p):.3g} mW", x, y, w)
        else:
            y = self.text_row(surface, "Dark rate", "—", x, y, w, color=LABEL)
        self.hint(surface, x, y)

    def draw_absorption_panel(self, surface, x, y, w):
        s = self.settings
        y = self.section(surface, "BEAM POWER (AT THE EXCITATION)", x, y, w)
        y = self.field_row(surface, "raw_W", "Raw beam (no cuvette)", x, y, w)
        y = self.field_row(surface, "blank_W", "Blank", x, y, w)
        y = self.field_row(surface, "sample_W", "Sample", x, y, w)
        t = s["blank_T"]
        y = self.text_row(surface, "Blank transmission", "—" if t is None
                          else f"{t:.2%}  ({s['blank_T_from'][5:]})", x, y, w)
        blank = self.blank_power()
        now = s["raw_W"] is not None and t is not None and blank != s["blank_W"]
        y = self.text_row(surface, "Blank, now", "—" if blank is None else format_si(blank, "W")
                          + ("  (raw × T)" if now else ""), x, y, w, color=TITLE if blank is not None else LABEL)
        f = font(13)
        for line in self.wrap("the blank once, with the raw beam; to measure the sample again, type a new raw "
                              "beam and sample", f, w)[:2]:
            surface.blit(f.render(line, True, AXIS_TEXT), (x, y + 6))
            y += 18
        y += 16

        y = self.section(surface, "ABSORPTION", x, y, w)
        ab, why = self.absorption()
        if ab is not None:
            y = self.text_row(surface, "Transmitted  T", f"{ab['T']:.2%}", x, y, w)
            y = self.text_row(surface, "Absorbed  A = 1 - T", f"{ab['A']:.2%}", x, y, w)
            y = self.text_row(surface, "Absorbance (OD)", f"{ab['OD']:.4g}" if math.isfinite(ab["OD"]) else "∞",
                              x, y, w)
            raw_known = ab["blank_loss"] is not None
            y = self.text_row(surface, "Of the raw beam" if raw_known else "Of the raw beam (no raw: A)",
                              f"{ab['absorbed']:.2%}", x, y, w, color=GOOD if raw_known else WARN)
        else:
            f = font(14)
            for line in self.wrap(why, f, w):
                surface.blit(f.render(line, True, WARN if self.settings["sample_W"] is not None else LABEL),
                             (x, y + 6))
                y += 20
            y += 4 * 31 - 20 * len(self.wrap(why, f, w))
        y += 10

        y = self.section(surface, "TO THE SPHERE", x, y, w)
        y = self.field_row(surface, "sphere_factor", "Power transmission factor", x, y, w)
        f = font(14)
        for line in self.wrap("the share of the input power that reaches the sphere: "
                              "absorbed power = input × this × (blank - sample) / raw", f, w):
            surface.blit(f.render(line, True, AXIS_TEXT), (x, y + 6))
            y += 20

    # Counts vs power's panel: Instrument (Power Sweep's) / Data (the run, the correction).
    laser_label = PowerSweepWindow.laser_label          # the laser and device rows, and the laser
    laser_state = PowerSweepWindow.laser_state          # list, are Power Sweep's own
    choose_laser = PowerSweepWindow.choose_laser
    laser_row = PowerSweepWindow.laser_row
    device_row = PowerSweepWindow.device_row
    draw_laser_menu = PowerSweepWindow.draw_laser_menu

    def draw_counts_panel(self, surface, x, y, w):
        y = self.tabs(surface, x, y - 6, w, SWEEP_PANELS, self.sweep_panel,
                      lambda key: setattr(self, "sweep_panel", key))
        if self.sweep_panel == "data":
            self.draw_counts_data(surface, x, y, w)
        else:
            self.draw_sweep_instrument(surface, x, y, w)

    def draw_sweep_instrument(self, surface, x, y, w):
        sw = self.ensure_sweeper()
        ok = not sw.busy
        done, n = sw.progress
        what = "POWER" if sw.kind == "power" else "COUNTS"
        self.progress_button(surface, pygame.Rect(x, y, w, 48), "RUN SWEEP", self.run_sweep, running=sw.busy,
                             progress=done / n if n else 0.0,
                             running_label=f"{what} {done} / {n}   ·   stop" if done
                             else f"{sw.phase.upper()}   ·   stop", enabled=sw.client.connected and ok)
        f = font(13)
        surface.blit(f.render(clip_text("the power at each position, then the counts there", f, w), True,
                              AXIS_TEXT), (x, y + 54))
        y += 48 + 30
        s = self.sweep
        y = self.section(surface, "POSITIONS", x, y, w)
        y = self.field_row(surface, "start_mm", "Start", x, y, w, locked=not ok)
        y = self.field_row(surface, "stop_mm", "Stop", x, y, w, locked=not ok)
        y = self.field_row(surface, "points", "Points", x, y, w, locked=not ok)
        y = self.choice_row(surface, "Spacing", SPACINGS, s.spacing, self.set_sweep_spacing, x, y, w, ok)
        if s.spacing == "power":
            y = self.field_row(surface, "od_per_mm", "OD per mm", x, y, w, locked=not ok)
        else:
            y = self.text_row(surface, "Step", f"{abs(s.stop_mm - s.start_mm) / max(1, s.points - 1):.3g} mm",
                              x, y, w)
        y += 8
        y = self.section(surface, "MEASUREMENT", x, y, w)
        line = sw.laser_line()
        if line:                                        # a Cobolt: its own line
            y = self.text_row(surface, "Excitation", f"{line:g} nm  (the laser's)", x, y, w)
        else:
            y = self.field_row(surface, "exc_nm", "Excitation", x, y, w, locked=not ok)
        y = self.field_row(surface, "settle_s", "Settle", x, y, w, locked=not ok)
        y = self.field_row(surface, "warmup_s", "Laser warm-up", x, y, w, locked=not ok)
        y = self.field_row(surface, "power_samples", "Power samples", x, y, w, locked=not ok)
        y = self.field_row(surface, "count_samples", "Count samples", x, y, w, locked=not ok)
        y = self.field_row(surface, "gate_s", "Gate", x, y, w, locked=not ok)
        y += 8
        y = self.section(surface, "DEVICES", x, y, w)
        for role in ("stage", "meter", "pda", "mirror"):
            y = self.device_row(surface, role, x, y, w)
        self.laser_row(surface, x, y, w)

    def draw_counts_data(self, surface, x, y, w):
        run = self.sweep_run
        y = self.section(surface, "SHOWN", x, y, w)
        if run is not None and len(run):
            y = self.text_row(surface, "Counts run", run.name if run.path else "this session's (not saved)",
                              x, y, w, color=ACCENT if run.path else TITLE)
            ref = run.reference
            y = self.text_row(surface, "Power run", "—" if ref is None else ref.name if ref.path else "not saved",
                              x, y, w)
            p = run.column("power_W")
            p = p[np.isfinite(p)]
            y = self.text_row(surface, "Points", f"{len(run)},  " + (f"{format_si(p.min(), 'W', 3)} – "
                              f"{format_si(p.max(), 'W', 3)}" if len(p) else "—"), x, y, w)
            dark = run.meta.get("dark_count_rate")
            y = self.text_row(surface, "Dark (subtracted)", format_si(dark, "counts/s") if isinstance(dark, float)
                              else "—", x, y, w)
        else:
            y = self.text_row(surface, "Counts run", "none yet", x, y, w, color=LABEL)
            y += 3 * ROW_H
        half = (w - 10) // 2
        busy = self.sweeper is not None and self.sweeper.busy
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Load…   Ctrl+O", lambda: self.choose_file("sweep"),
                    enabled=not busy, size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Runs folder",
                    lambda: self.open_folder("sweep"), size=15)
        y += 34 + 20

        y = self.section(surface, "DETECTOR", x, y, w)
        y = self.toggle_row(surface, "Saturation correction", self.settings["saturation_correction"], False,
                            self.toggle_saturation, x, y, w, hint=f"τ = {DEAD_TIME_S * 1e9:.2f} ns")
        c = run.column("count_rate") if run is not None and len(run) else np.array([])
        c = c[np.isfinite(c)]
        if len(c):
            top = float(c.max())
            fixed = corrected_rate(top, DEAD_TIME_S)
            far = top > SATURATION_GOOD_TO
            y = self.text_row(surface, "Highest count rate", format_si(top, "counts/s"), x, y, w,
                              color=WARN if far else TITLE)
            y = self.text_row(surface, "Corrected", "past what it can undo" if not math.isfinite(fixed)
                              else f"{format_si(fixed, 'counts/s', 3)}  (+{(fixed / top - 1) * 100:.2g} %)",
                              x, y, w, color=WARN if far or not math.isfinite(fixed) else VALUE)
            low = int((c <= QY_RATE_LIMIT).sum())
            y = self.text_row(surface, f"Points up to {QY_RATE_LIMIT / 1e6:g} Mcps", f"{low} of {len(c)}", x, y, w,
                              color=VALUE if low else WARN)
        else:
            y += 3 * ROW_H
        y += 10

        y = self.section(surface, "DISPLAY", x, y, w)
        y = self.toggle_row(surface, "Log axes", self.settings["counts_log"], False, self.toggle_counts_log, x, y, w)
        self.hint(surface, x, y)

    # QY vs power's panel: the inputs, the conversion, the yield, saving.
    def draw_qy_panel(self, surface, x, y, w):
        y = self.section(surface, "INPUTS", x, y, w)
        if self.emission is not None:
            lo, hi = self.integrated_range()
            y = self.text_row(surface, "Emission", self.emission.readings.get("file", ""), x, y, w, color=ACCENT)
            y = self.text_row(surface, "Integrated", f"{lo:.1f} – {hi:.1f} nm", x, y, w)
        else:
            y = self.text_row(surface, "Emission", "none — its tab", x, y, w, color=LABEL)
            y += ROW_H
        r = self.response
        y = self.text_row(surface, "Response", (r.group or r.name) if r else "none — its tab", x, y, w,
                          color=ACCENT if r else LABEL)
        run = self.sweep_run
        y = self.text_row(surface, "Counts run", (run.name if run.path else "this session's (not saved)")
                          if run is not None and len(run) else "none — Counts vs power", x, y, w,
                          color=ACCENT if run is not None and run.path else TITLE if run is not None else LABEL)
        y += 10

        y = self.section(surface, "TO A YIELD", x, y, w)
        curve, why = self.sweep_curve()
        ab, _ = self.absorption()
        y = self.text_row(surface, "Absorbed (of raw)", f"{ab['absorbed']:.2%}" if ab else "set on Absorption",
                          x, y, w, color=(TITLE if ab["blank_loss"] is not None else WARN) if ab else LABEL)
        y = self.text_row(surface, "Transmission factor", f"{self.settings['sphere_factor'] * 100:.4g} %", x, y, w)
        y = self.toggle_row(surface, "Saturation correction", self.settings["saturation_correction"], False,
                            self.toggle_saturation, x, y, w, hint=f"τ = {DEAD_TIME_S * 1e9:.2f} ns")
        m, _ = self.conversion()
        y = self.text_row(surface, "Mean η̄ (sphere)", f"{m['eta']:.4g} /photon" if m else "load the inputs",
                          x, y, w,
                          color=TITLE if m else LABEL)
        span = m and self.slider_span(m["eta"])
        if span:
            y = self.draw_eta_slider(surface, x, y, w, m["eta"], span)
        if curve is not None:
            typed = self.settings["exc_nm"]
            other = typed is not None and abs(typed - curve["wavelength"]) > 0.05
            y = self.text_row(surface, "Excitation", f"{curve['wavelength']:g} nm (the run's)"
                              + (f", not {typed:g}" if other else ""), x, y, w, color=WARN if other else VALUE)
        f = font(14)
        if m is not None and m["extrapolated"] > 0.005:
            text = (f"{m['extrapolated']:.0%} of the photons are past the response's {r.nm[0]:g}–{r.nm[-1]:g} nm "
                    f"(η held at its end there)")
            for line in self.wrap(text, f, w)[:2]:
                surface.blit(f.render(line, True, WARN), (x, y + 6))
                y += 20
        y += 10

        y = self.section(surface, "QUANTUM YIELD", x, y, w)
        h = curve and curve["headline"]
        fit = curve and curve["asymptote"]
        y = self.choice_row(surface, "Fit", FIT_MODELS, self.settings["tta_model"], self.set_tta_model, x, y, w,
                            ok=curve is not None)
        y = self.toggle_row(surface, "+ Floor (power-independent)", self.settings["tta_floor"], False,
                            self.toggle_tta_floor, x, y, w, ok=curve is not None)
        if fit:                                         # the TTA fit's asymptote (quantum_yield.py, THE ASYMPTOTE)
            qs = font(22, bold=True).render(f"{fit['qy_inf'] * 100:.4g} ± {fit['qy_inf_std'] * 100:.2g} %", True,
                                            GOOD)
            ls = font(16).render("Asymptote", True, LABEL)
            surface.blit(ls, ls.get_rect(midleft=(x, y + 18)))
            surface.blit(qs, qs.get_rect(midright=(x + w, y + 18)))
            y += 40
            short = fit["reached"] < TTA_REACHED_OK
            y = self.text_row(surface, "Threshold P_th (abs.)",
                              f"{format_si(fit['threshold_W'], 'W', 3)}" + (f"  (top: {fit['reached']:.0%})" if short
                                                                            else ""),
                              x, y, w, color=WARN if short else VALUE)
            s = self.eta_span()
            if s:                                       # QY ∝ 1 / η: at the span's ends
                at = lambda eta: fit["qy_inf"] * curve["eta"] / eta * 100     # noqa: E731
                y = self.text_row(surface, "Over η's span", f"{at(s[1]):.4g} – {at(s[0]):.4g} %", x, y, w)
        elif h:
            qs = font(22, bold=True).render(f"{h['qy'] * 100:.4g} %", True, GOOD)
            ls = font(16).render(f"Points up to {h['limit'] / 1e6:g} Mcps", True, LABEL)
            surface.blit(ls, ls.get_rect(midleft=(x, y + 18)))
            surface.blit(qs, qs.get_rect(midright=(x + w, y + 18)))
            y += 40
            y = self.text_row(surface, "Spread, points", (f"± {h['std'] * 100:.2g} %" if math.isfinite(h["std"])
                                                         else "—") + f",  {h['n']}", x, y, w)
            s = self.eta_span()
            if s:                                       # QY ∝ 1 / η: at the span's ends
                at = lambda eta: h["qy"] * curve["eta"] / eta * 100     # noqa: E731
                y = self.text_row(surface, "Over η's span", f"{at(s[1]):.4g} – {at(s[0]):.4g} %", x, y, w)
        else:
            text = why if curve is None else f"no point at or below {QY_RATE_LIMIT / 1e6:g} Mcps — less light"
            for line in self.wrap(text, f, w)[:2]:
                surface.blit(f.render(line, True, WARN if curve is not None or run is not None else LABEL),
                             (x, y + 6))
                y += 20
            y += 40 + ROW_H - 20 * len(self.wrap(text, f, w)[:2])
        y += 10

        y = self.section(surface, "DISPLAY", x, y, w)
        y = self.choice_row(surface, "Power axis", POWER_AXES, self.settings["sweep_axis"], self.set_sweep_axis,
                            x, y, w)
        y = self.toggle_row(surface, "Log power axis", self.plots["qy"].x_log, False, self.toggle_sweep_log,
                            x, y, w)
        y += 10
        busy = self.sweeper is not None and self.sweeper.busy
        self.draw_save(surface, x, y, w, curve is not None and not busy)

    def draw_eta_slider(self, surface, x, y, w, eta_bar, span):
        """Applied η: η̄, or the slider's (and how far off η̄, with Reset); the slider
        over η's span, η̄ ticked on it."""
        applied = self.eta_applied
        if applied:
            text, color = f"{applied:.4g}  ({applied / eta_bar - 1:+.1%})", WARN
            ls = font(16).render("Applied η", True, LABEL)
            self.button(surface, pygame.Rect(x + ls.get_width() + 12, y + 4, 54, ROW_H - 8), "Reset",
                        lambda: setattr(self, "eta_applied", None), size=13)
        else:
            text, color = "η̄", VALUE
        y = self.text_row(surface, "Applied η", text, x, y, w, color=color)
        lo, hi = span
        t = ((applied or eta_bar) - lo) / (hi - lo) if hi > lo else 0.5
        top = y
        y = self.slider(surface, x, y, w, t, lambda t: self.set_eta(t, span, eta_bar))
        tick = x + 8 + round((eta_bar - lo) / (hi - lo) * (w - 16)) if hi > lo else x + w // 2
        pygame.draw.line(surface, TITLE, (tick, top + 3), (tick, top + 22), 2)
        f = font(12)
        for value, anchor in ((lo, "topleft"), (hi, "topright")):
            vs = f.render(f"{value:.3g}", True, AXIS_TEXT)
            surface.blit(vs, vs.get_rect(**{anchor: (x if anchor == "topleft" else x + w, y - 2)}))
        return y + 12

    def draw_save(self, surface, x, y, w, can_save):
        y = self.section(surface, "SAVE", x, y, w)
        y = self.text_field_row(surface, "sample", "Name", "sweep", x, y, w)
        y = self.text_field_row(surface, "notes", "Notes", "—", x, y, w)
        save_w = (w - 16) * 2 // 5
        side_w = (w - 16 - save_w) // 2
        busy = self.sweeper is not None and self.sweeper.busy
        self.button(surface, pygame.Rect(x, y + 4, save_w, 36), "Save  Ctrl+S", self.save, style="go",
                    enabled=can_save, size=15)
        self.button(surface, pygame.Rect(x + save_w + 8, y + 4, side_w, 36), "Load run…", self.choose_saved,
                    enabled=not busy, size=15)
        self.button(surface, pygame.Rect(x + save_w + side_w + 16, y + 4, w - save_w - side_w - 16, 36),
                    "Folder", lambda: self.open_folder("qy"), size=15)

    @staticmethod
    def wrap(text, f, width):
        lines, line = [], ""
        for word in text.split():
            if f.size(f"{line} {word}".strip())[0] > width and line:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        return lines + ([line] if line else [])


def main():
    parser = argparse.ArgumentParser(description="Quantum yield from an emission spectrum and the detector's response.")
    parser.add_argument("--emission", help="a spectrum .csv to load (else the last one loaded)")
    parser.add_argument("--response", help="a spectral_response_quick .csv to load (else the last one loaded)")
    parser.add_argument("--sim", action="store_true",
                        help=f"the Sweep on pretend hardware: devices_sim.json on its own server (port {SIM_PORT})")
    parser.add_argument("--saved", help="a saved run (a qysweep_… folder) to show")
    args = parser.parse_args()
    app = App(args.emission, args.response, sim=args.sim)
    if args.saved:
        app.open_saved(args.saved)
    app.run()


if __name__ == "__main__":
    main()
