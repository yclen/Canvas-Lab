"""quantum_yield_gui.py — the Quantum Yield window: an emission spectrum and the detector's
spectral response, from files, and from those and the numbers typed in, the quantum yield.

    python quantum_yield_gui.py
    python quantum_yield_gui.py --emission <spectrum .csv> --response <spectral_response_quick .csv>
    python quantum_yield_gui.py --sim      # the Sweep on pretend hardware: its own instrument server
                                           # (devices_sim.json, port 47899), nothing on the bench moves

The first four tabs need no devices: they read files other tools wrote
(quantum_yield.py says which, and how they're read). The Sweep runs Power
Sweep's sweeps (power_sweep.py) over the instrument server — connecting (and
starting the server, if it isn't running) only when that tab is first opened.
Opened from the canvas by the Quantum Yield app object, or on its own.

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
  Display      the response per photon or per mW; a log axis.
ABSORPTION
  Beam power   the power past a Blank and past the Sample, at the excitation
               ("2.1 mW", "350 µW", "1e-3 W"; a bare number is mW): T, the
               absorbed fraction A = 1 - T, and the absorbance (OD).
  To the sphere
               the Power transmission factor: the share of the input power that
               reaches the sphere (91 % unless set; "91", "91 %" or "0.91").
  The screen: the two powers, and where the input power goes, as bars.
MEASUREMENT
  Detector     Count rate and Dark (counts/s; "1.2M", "850k" work): C measured
               is the difference.
  Absorbed     the Input power (as on Absorption) and the Excitation wavelength:
               absorbed power = input x transmission factor x A, and
               N absorbed = that x λ / hc (quantum_yield.py, ABSORPTION).
  Quantum yield
               N emitted = C x ∫P·λ / ∫P·λ·η over From to the cutoff
               (quantum_yield.py, THE MEASUREMENT), the mean response η̄, and
               QY = N emitted / N absorbed (also on the header chip). A warning
               says how much of the integrated emission lies where η wasn't
               measured (it's held at the nearest measured value there).
  Save         Name and Notes, then Save (Ctrl+S): a folder of its own,
               experiments/quantum_yield/<date>/qy_<time>[_name]/, with a .csv
               of every input, number and result plus the emission and response
               used, and copies of the two input files (quantum_yield.py,
               SAVING). Open folder: the last save's.
  The screen: the emission as photons (P·λ) and η, each normalized to its
  peak, the range integrated tinted.
SWEEP — quantum yield vs power (quantum_yield.py, THE SWEEP)
  Instrument   RUN SWEEP: Power Sweep's "Run both" — the ND stage from Start
               to Stop, Points of them, spaced evenly in power (OD per mm) or
               in mm; the PM100D's power at each (Power samples), then the
               PDA45's count rate (Gate, Count samples) at the same positions,
               each minus its dark; the laser on (Laser warm-up) through both
               and off at the end, or when stopped. The wavelength is the
               Measurement tab's Excitation (a Cobolt: its own line). Devices:
               what each says; Switch picks the laser (kept for next time).
  Data         the counts run shown (the one just measured, or Load… a Power
               Sweep _counts.csv, Ctrl+O — no devices needed), the numbers
               the conversion uses (A, the transmission factor, η̄, the
               excitation), the power axis (absorbed or input; log), and Save
               (Ctrl+S): the Power Sweep files (if not saved yet) and a folder
               experiments/quantum_yield/<date>/qysweep_<time>[_name]/.
  The screen: QY (%) at each point vs power, the count rate's spread as
  error bars, and the Measurement tab's QY as a dashed line.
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
from quantum_yield import (DATA_DIR, EMISSION_FROM_NM, RESPONSE_DIR, RESPONSE_KINDS,  # noqa: E402
                           SPHERE_TRANSMISSION, QYError, absorbed_fraction, absorbed_photon_rate, absorbed_power,
                           emission_integral, emitted_photon_rate, load_emission, load_response,
                           qy_sweep, save_measurement, save_sweep, spectra_dir)
from spectrometer_client import bin_spectrum  # noqa: E402

ICON = os.path.join(HERE, "assets", "quantum_yield.png")
SETTINGS_FILE = os.path.join(HERE, "saves", "quantum_yield_settings.json")
EMISSION_COLOR = CURVE
RESPONSE_COLOR = (255, 196, 90)
CUTOFF_COLOR = (255, 236, 160)
BEAM_COLOR = (170, 140, 255)        # the excitation beam, on the Absorption screen
QY_COLOR = (120, 225, 150)

TABS = [("emission", "Emission"), ("response", "Detector"), ("absorption", "Absorption"),
        ("measurement", "Measurement"), ("sweep", "Sweep")]
SWEEP_PANELS = [("instrument", "Instrument"), ("data", "Data")]
POWER_AXES = [("absorbed", "Absorbed"), ("input", "Input")]
SWEEP_FIELDS = ("start_mm", "stop_mm", "points", "od_per_mm", "settle_s", "warmup_s", "power_samples",
                "count_samples", "gate_s")      # power_sweep.Settings' (its wavelength: the Excitation)
BINS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64]    # the Bin slider's stops (pixels)
CUTOFF_STEP_NM = 0.5                # ← / →; with Shift, ×10
LABELS = {"from_nm": "From", "cutoff_nm": "Cutoff", "counts_cps": "Count rate", "dark_cps": "Dark",
          "blank_W": "Blank", "sample_W": "Sample", "sphere_factor": "Power transmission factor",
          "in_power_W": "Input power", "exc_nm": "Excitation",
          "start_mm": "Start", "stop_mm": "Stop", "points": "Points", "od_per_mm": "OD per mm",
          "settle_s": "Settle", "warmup_s": "Laser warm-up", "power_samples": "Power samples",
          "count_samples": "Count samples", "gate_s": "Gate"}
RATE_FIELDS = ("counts_cps", "dark_cps")       # count rates, typed: "1.2e6", "1.2M", "850k"
NM_FIELDS = ("from_nm", "cutoff_nm", "exc_nm")
POWER_FIELDS = ("blank_W", "sample_W", "in_power_W")
POWER_UNITS = {"nw": 1e-9, "uw": 1e-6, "µw": 1e-6, "mw": 1e-3, "w": 1.0}    # a bare number is mW
DEFAULTS = {"tab": "emission", "from_nm": EMISSION_FROM_NM, "cutoff_nm": None, "bin": 1,
            "response_kind": "response_per_photon", "response_log": False,
            "emission_path": "", "response_path": "", "counts_cps": None, "dark_cps": 0.0,
            "blank_W": None, "sample_W": None, "sphere_factor": SPHERE_TRANSMISSION,
            "in_power_W": None, "exc_nm": None,
            "sweep": {}, "laser": "", "sweep_axis": "absorbed", "sweep_log_x": False}


def format_nm(v):
    return "—" if v is None else f"{v:.1f} nm"


class App(BaseApp):
    TITLE = "Quantum Yield"
    APP_ID = "Yaakov.QuantumYieldApp"
    ICON = ICON
    WINDOW = (1280, 820)
    MIN_WINDOW = (900, 800)
    TEXT_FIELDS = ("sample", "notes")
    LABELS = LABELS
    EDIT_ORDERS = [["from_nm", "cutoff_nm"], ["blank_W", "sample_W", "sphere_factor"],
                   ["counts_cps", "dark_cps", "in_power_W", "exc_nm", "sample", "notes"],
                   ["start_mm", "stop_mm", "points", "od_per_mm", "settle_s", "warmup_s", "power_samples",
                    "count_samples", "gate_s"]]

    def __init__(self, emission=None, response=None, size=None, sim=False):
        super().__init__("Quantum Yield" + ("  (simulated devices)" if sim else ""), size)
        self.sweeper = None             # power_sweep.Sweeper: made when the Sweep tab is first opened
        self.settings = self.load_settings()
        self.sweep = self.load_sweep_settings()
        self.sweep_run = None           # the counts run the Sweep shows (measured, or loaded)
        self.live_run = None            # the sweeper's last counts run, once it's been shown
        self.sweep_panel = "instrument"
        self.laser_menu = None          # the Switch button's rect while its list is open
        self.last_state = "idle"
        self.tab = self.settings["tab"] if self.settings["tab"] in dict(TABS) else "emission"
        self.emission = None            # spectrometer_client.Spectrum, sorted by nm
        self.response = None            # quantum_yield.Response
        self.binned = (None, None)      # (key, (nm, y)): the emission as drawn
        self.sample, self.notes = "", ""  # the next save's name and notes
        self.last_saved = None          # the .csv the last Save wrote
        self.plots = {
            "emission": Plot("wavelength (nm)", "intensity (a.u.)",
                             x_fmt=lambda v: f"{v:.1f} nm", y_fmt=lambda v: f"{v:.4g}"),
            "response": Plot("wavelength (nm)", "", x_fmt=lambda v: f"{v:.1f} nm"),
            "measurement": Plot("wavelength (nm)", "each normalized to its peak",
                                x_fmt=lambda v: f"{v:.1f} nm", y_fmt=lambda v: f"{v:.3f}"),
            "sweep": Plot("absorbed power (µW)", "quantum yield (%)",
                          x_fmt=lambda v: format_si(v * 1e-6, "W"), y_fmt=lambda v: f"{v:.4g} %"),
        }
        self.plots["response"].set_log(y_log=self.settings["response_log"])
        self.plots["sweep"].set_log(x_log=self.settings["sweep_log_x"])
        for path, load in ((emission or self.settings["emission_path"], self.load_emission_file),
                           (response or self.settings["response_path"], self.load_response_file)):
            if path and os.path.exists(path):
                load(path, quiet=not (emission or response))
        if self.tab == "sweep":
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
        if s["response_kind"] not in RESPONSE_KINDS:
            s["response_kind"] = DEFAULTS["response_kind"]
        for key in NM_FIELDS + RATE_FIELDS + POWER_FIELDS + ("sphere_factor",):
            if not isinstance(s[key], (int, float)) or not math.isfinite(s[key]):
                s[key] = DEFAULTS[key]
        if not 0 < s["sphere_factor"] <= 1:
            s["sphere_factor"] = SPHERE_TRANSMISSION
        if not isinstance(s["sweep"], dict):
            s["sweep"] = {}
        if s["sweep_axis"] not in dict(POWER_AXES):
            s["sweep_axis"] = DEFAULTS["sweep_axis"]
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
        if key in RATE_FIELDS:
            return "—" if value is None else f"{value:,.0f} /s"
        if key in POWER_FIELDS:
            return format_si(value, "W")
        if key == "sphere_factor":
            return f"{value * 100:.4g} %"
        if key in SWEEP_FIELDS:
            return f"{int(value)}" if key in SWEEP_INTEGERS else f"{value:.4g} {SWEEP_UNITS.get(key, '')}".strip()
        return super().format_value(key, value)

    def edit_text(self, key, value):
        if key in RATE_FIELDS and value is not None:
            return f"{value:.10g}"
        if key in POWER_FIELDS and value is not None:
            return f"{value * 1e3:.6g} mW"
        if key == "sphere_factor":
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
        if key == "sphere_factor":                      # "91", "91%", "0.91": a percentage, or a fraction up to 1
            if t in ("", "none"):
                return SPHERE_TRANSMISSION
            v = super().parse_value(key, t.removesuffix("%"))
            return v / 100 if t.endswith("%") or v > 1 else v
        if key in POWER_FIELDS:                         # "2.1 mW", "350 µW" / "350uW", "1.2e-3 W"; bare: mW
            for unit in sorted(POWER_UNITS, key=len, reverse=True):
                if t.endswith(unit):
                    return super().parse_value(key, t[:-len(unit)]) * POWER_UNITS[unit]
            return super().parse_value(key, t) * 1e-3
        if key in RATE_FIELDS:
            if t in ("", "none"):
                return None if key == "counts_cps" else 0.0
            for unit in ("counts/s", "cps", "/s"):
                t = t.removesuffix(unit)
            scale = {"k": 1e3, "m": 1e6}.get(t[-1:], 1.0)
            return super().parse_value(key, t[:-1] if scale != 1.0 else t) * scale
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
        if value is not None and key in RATE_FIELDS + POWER_FIELDS and value < 0:
            self.say(f"{LABELS[key]}: can't be negative", WARN)
            return
        if key == "sphere_factor" and not 0 < value <= 1:
            self.say(f"Power transmission factor: {value:.4g} isn't between 0 and 100 %", WARN)
            return
        if value is not None and key == "exc_nm" and not 200 <= value <= 2000:
            self.say(f"Excitation: {value:g} nm is outside 200–2000 nm", WARN)
            return
        self.settings[key] = value
        self.save_settings()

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

    # --- The measurement: N emitted, N absorbed, the yield (quantum_yield.py, THE MEASUREMENT) --
    def net_counts(self):
        """C measured: the count rate minus the dark, or None before one's typed."""
        c = self.settings["counts_cps"]
        return None if c is None else c - (self.settings["dark_cps"] or 0.0)

    def absorption(self):
        """({"T", "A", "OD"}, "") from the Blank and Sample powers, or (None, why not)."""
        blank, sample = self.settings["blank_W"], self.settings["sample_W"]
        if blank is None or sample is None:
            return None, "type the power past the blank and past the sample"
        try:
            a = absorbed_fraction(blank, sample)
        except QYError as e:
            return None, str(e)
        return {"T": 1 - a, "A": a, "OD": -math.log10(1 - a) if a < 1 else math.inf}, ""

    def absorbed_W(self):
        """The absorbed power: input x transmission factor x A, or None until all three are known."""
        ab, _ = self.absorption()
        p = self.settings["in_power_W"]
        return None if ab is None or p is None else absorbed_power(p, ab["A"], self.settings["sphere_factor"])

    def absorbed_missing(self):
        """What N absorbed still needs, in words, or ""."""
        if self.absorption()[0] is None:
            return "the blank and sample powers (Absorption)"
        return " and ".join(n for n, v in (("the input power", self.settings["in_power_W"]),
                                           ("the excitation", self.settings["exc_nm"])) if v is None)

    def measurement(self):
        """(emitted_photon_rate's dict plus "absorbed" and "qy" — each None until what it
        needs is typed — or None, why not)."""
        if self.emission is None or self.response is None:
            missing = [n for n, have in (("an emission spectrum", self.emission),
                                         ("a detector response", self.response)) if not have]
            return None, f"load {' and '.join(missing)} on {'its tab' if len(missing) == 1 else 'their tabs'}"
        lo, hi = self.integrated_range()
        net = self.net_counts()
        try:
            m = emitted_photon_rate(self.emission.nm, self.emission.y, self.response, net or 0.0, lo, hi)
        except QYError as e:
            return None, str(e)
        if net is None:
            m["rate"] = None
        power, exc = self.absorbed_W(), self.settings["exc_nm"]
        m["absorbed_power"] = power
        m["absorbed"] = absorbed_photon_rate(power, exc) if power is not None and exc is not None else None
        m["qy"] = m["rate"] / m["absorbed"] if m["rate"] is not None and m["absorbed"] else None
        return m, ""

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

    def set_sweep_axis(self, axis):
        self.settings["sweep_axis"] = axis
        self.plots["sweep"].zoom = None
        self.save_settings()

    def toggle_sweep_log(self):
        plot = self.plots["sweep"]
        plot.set_log(x_log=not plot.x_log)
        self.settings["sweep_log_x"] = plot.x_log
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
        """(qy_sweep's dict plus "power" (input, W), "wavelength", "eta", "A", "extrapolated"
        for the shown counts run, or None, why not)."""
        run = run or self.sweep_run
        if run is None or not len(run):
            return None, "run a sweep, or load a Power Sweep counts run (Data)"
        m, why = self.measurement()
        if m is None:
            return None, why
        ab, why = self.absorption()
        if ab is None:
            return None, f"{why} (Absorption)"
        nm = run.meta.get("wavelength_nm")
        nm = nm if isinstance(nm, float) else self.settings["exc_nm"]
        if nm is None:
            return None, "type the excitation wavelength (Measurement)"
        power = run.column("power_W")
        curve = qy_sweep(power, run.column("count_rate"), m["eta"], ab["A"], nm, self.settings["sphere_factor"],
                         run.column("count_rate_std"))
        curve.update(power=power, wavelength=nm, eta=m["eta"], A=ab["A"], extrapolated=m["extrapolated"])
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
        self.plots["sweep"].zoom = None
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
        values = {
            "lo_nm": lo, "hi_nm": hi, "eta_mean": curve["eta"], "eta_extrapolated_share": curve["extrapolated"],
            "blank_power_W": self.settings["blank_W"], "sample_power_W": self.settings["sample_W"],
            "transmittance": ab["T"], "absorbed_fraction": ab["A"], "absorbance_OD": ab["OD"],
            "power_transmission_factor": self.settings["sphere_factor"], "excitation_nm": curve["wavelength"],
        }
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
        self.plots["emission"].zoom = self.plots["measurement"].zoom = None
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
        self.plots["response"].zoom = self.plots["measurement"].zoom = None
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
        if kind == "measurement":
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
        """Save the measurement: inputs, numbers, results (quantum_yield.py, SAVING); on
        the Sweep tab, the sweep."""
        if self.tab == "sweep":
            self.save_sweep_run()
            return
        m, why = self.measurement()
        if m is None:
            self.say(f"nothing to save yet — {why}", WARN)
            return
        lo, hi = self.integrated_range()
        net = self.net_counts()
        ab, _ = self.absorption()
        values = {
            "lo_nm": lo, "hi_nm": hi, "from_nm": self.settings["from_nm"], "cutoff_nm": self.settings["cutoff_nm"],
            "emission_integral": emission_integral(self.emission.nm, self.emission.y, lo, hi),
            "count_rate_cps": self.settings["counts_cps"], "dark_rate_cps": self.settings["dark_cps"],
            "C_measured_cps": net,
            "blank_power_W": self.settings["blank_W"], "sample_power_W": self.settings["sample_W"],
            "transmittance": ab and ab["T"], "absorbed_fraction": ab and ab["A"], "absorbance_OD": ab and ab["OD"],
            "power_transmission_factor": self.settings["sphere_factor"],
            "input_power_W": self.settings["in_power_W"], "absorbed_power_W": m["absorbed_power"],
            "excitation_nm": self.settings["exc_nm"],
            "eta_mean": m["eta"], "eta_extrapolated_share": m["extrapolated"],
            "N_emitted_per_s": m["rate"], "N_absorbed_per_s": m["absorbed"],
            "quantum_yield": m["qy"], "quantum_yield_percent": None if m["qy"] is None else m["qy"] * 100,
        }
        try:
            path = save_measurement(self.emission, self.response, values, self.sample, self.notes)
        except OSError as e:
            self.say(f"couldn't save: {e}", WARN)
            return
        self.last_saved = path
        missing = [k for k, v in (("count rate", m["rate"]), ("absorbed photons", m["absorbed"])) if v is None]
        self.say(f"saved {os.path.basename(os.path.dirname(path))}/"
                 + (f"  (no {' or '.join(missing)} yet: left blank)" if missing else ""),
                 WARN if missing else GOOD)

    def open_folder(self, kind):
        try:
            os.startfile(self.data_folder(kind))
        except (OSError, AttributeError) as e:
            self.say(f"couldn't open the folder: {e}", WARN)

    # --- Events -----------------------------------------------------------------------------
    def on_event(self, event):
        if self.tab in self.plots:
            self.plots[self.tab].handle(event, self.mouse)

    def on_key(self, event):
        if event.key == pygame.K_ESCAPE and self.laser_menu is not None:
            self.laser_menu = None
            return
        if event.mod & pygame.KMOD_CTRL:
            if event.key == pygame.K_o and self.tab in ("emission", "response", "sweep"):
                self.choose_file(self.tab)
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
        self.save_settings()
        if self.sweeper is not None:
            self.sweeper.close()

    def status_line(self):
        sw = self.sweeper
        if self.tab == "sweep" and sw is not None:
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
        if self.laser_menu is not None and self.tab == "sweep":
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
        pygame.draw.rect(surface, (16, 16, 20), screen.inflate(6, 6), border_radius=10)
        pygame.draw.rect(surface, SCREEN, screen, border_radius=8)
        clip = surface.get_clip()
        surface.set_clip(screen)
        try:
            {"emission": self.draw_emission_screen, "response": self.draw_response_screen,
             "absorption": self.draw_absorption_screen, "measurement": self.draw_measurement_screen,
             "sweep": self.draw_sweep_screen}[self.tab](surface, screen)
        finally:
            surface.set_clip(clip)

    def set_tab(self, key):
        self.tab = key
        self.laser_menu = None
        if key == "sweep":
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
            return (f"ABSORBS  {ab['A']:.2%}", GOOD) if ab else ("NO POWERS", LABEL)
        if self.tab == "sweep":
            return self.sweep_chip()
        m, _ = self.measurement()
        if m is not None and m["qy"] is not None:
            return f"QY  {m['qy']:.4g}", GOOD
        if m is not None and m["rate"] is not None:
            return f"N  {m['rate']:.4g} photons/s", GOOD
        have = (self.emission is not None) + (self.response is not None)
        return (f"INPUTS  {have} / 2", GOOD if have == 2 else LABEL)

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
        plot = self.plots["response"]
        label, unit = RESPONSE_KINDS[self.settings["response_kind"]]
        plot.y_label = f"{label} ({unit})"
        plot.y_fmt = lambda v: f"{v:.4g} {unit}"
        plot.draw(surface, screen, self.response_series(), self.plot_mouse(),
                  "load a spectral_response_quick run (Ctrl+O)")

    def draw_absorption_screen(self, surface, screen):
        """The beam as bars: the powers measured past the blank and the sample, and
        where the input power goes — to the sphere, then absorbed or passed on."""
        ab, why = self.absorption()
        f, p_in = self.settings["sphere_factor"], self.settings["in_power_W"]
        blank, sample = self.settings["blank_W"], self.settings["sample_W"]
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

        y = heading("MEASURED  —  the power past the blank, and past the sample", y)
        y = bar("Past the blank", 1.0 if blank is not None else None, blank, BEAM_COLOR, y)
        y = bar("Past the sample", ab and ab["T"], sample, BEAM_COLOR, y)
        if ab is None:
            surface.blit(font(15).render(why, True, WARN if blank is not None and sample is not None else LABEL),
                         (x + label_w, y))
            y += 30
        y += 26
        y = heading("WHERE THE INPUT POWER GOES" + ("" if p_in is not None
                                                   else "  —  shares of it (type it on Measurement)"), y)
        watts = (lambda share: None) if p_in is None else (lambda share: None if share is None else p_in * share)
        y = bar("Input power", 1.0, p_in, BEAM_COLOR, y)
        y = bar("Reaches the sphere", f, watts(f), BEAM_COLOR, y)
        absorbed = ab and f * ab["A"]
        y = bar("Absorbed by the sample", absorbed, watts(absorbed), GOOD, y)
        bar("Passes the sample", ab and f * ab["T"], watts(ab and f * ab["T"]), RESPONSE_COLOR, y)

    def draw_measurement_screen(self, surface, screen):
        """The emission as photon flux (P·λ) and the response per photon, each
        normalized to its peak; the band both integrals run over, tinted."""
        series = []
        data = self.emission_display()
        if data is not None:
            flux = data[1] * data[0]
            if np.nanmax(flux) > 0:
                series.append(Series(data[0], flux / np.nanmax(flux), color=EMISSION_COLOR, markers=False,
                                     label="emission photons  P·λ"))
        r = self.response
        if r is not None and "response_per_photon" in r.columns:
            eta = r.column("response_per_photon")
            if np.isfinite(eta).any() and np.nanmax(eta) > 0:
                series.append(Series(r.nm, eta / np.nanmax(eta), color=RESPONSE_COLOR, label="η  per photon"))
        plot = self.plots["measurement"]
        plot.draw(surface, screen, series, self.plot_mouse(), "load both inputs on their tabs")
        if plot.rect is None or not series:
            return
        m, _ = self.measurement()
        rect = plot.rect
        if m is not None:
            x0, x1 = (round(min(max(plot.x_px(v), rect.x), rect.right)) for v in m["range"])
            if x1 > x0:
                tint = pygame.Surface((x1 - x0, rect.height), pygame.SRCALPHA)
                tint.fill((*GOOD, 22))
                surface.blit(tint, (x0, rect.y))
        f, x = font(14), rect.right - 8
        for s in reversed(series):                      # a legend, top right
            ts = f.render(s.label, True, s.color)
            box = ts.get_rect(topright=(x, rect.y + 8))
            surface.blit(ts, box)
            pygame.draw.line(surface, s.color, (box.x - 22, box.centery), (box.x - 6, box.centery), 3)
            x = box.x - 36

    def draw_sweep_screen(self, surface, screen):
        """QY (%) at each point vs power, and the Measurement tab's QY, dashed."""
        plot, sw, run = self.plots["sweep"], self.sweeper, self.sweep_run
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
            empty = why or "press RUN SWEEP (Instrument), or load a counts run (Data)"
        plot.draw(surface, screen, series, self.plot_mouse(), empty)
        m, _ = self.measurement()
        if not series or plot.rect is None or m is None or m["qy"] is None:
            return
        r, (_, (ylo, yhi)) = plot.rect, plot.view
        if plot.y_log or not ylo < m["qy"] * 100 < yhi:
            return
        y = round(r.y + (yhi - m["qy"] * 100) / (yhi - ylo) * (r.height - 1))
        for x0 in range(r.x, r.right, 14):              # dashed
            pygame.draw.line(surface, shade(GOOD, 0.8), (x0, y), (min(x0 + 7, r.right - 1), y), 2)
        ts = font(14).render(f"Measurement tab: {m['qy'] * 100:.4g} %", True, GOOD)
        surface.blit(ts, ts.get_rect(bottomleft=(r.x + 10, y - 4)))

    # The panel: one per tab.
    def draw_panel(self, surface, panel):
        pygame.draw.rect(surface, PANEL_BG, panel)
        pygame.draw.line(surface, PANEL_BORDER, panel.topleft, panel.bottomleft)
        x, w = panel.x + PAD, panel.width - 2 * PAD
        y = panel.y + 18
        {"emission": self.draw_emission_panel, "response": self.draw_response_panel,
         "absorption": self.draw_absorption_panel, "measurement": self.draw_measurement_panel,
         "sweep": self.draw_sweep_panel}[self.tab](surface, x, y, w)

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
        y = self.choice_row(surface, "Plot", [("response_per_photon", "Per photon"), ("response_per_mW", "Per mW")],
                            self.settings["response_kind"], self.set_response_kind, x, y, w)
        plot = self.plots["response"]
        y = self.toggle_row(surface, "Log response axis", plot.y_log, False, self.toggle_response_log, x, y, w)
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
        y = self.section(surface, "BEAM POWER (AT THE EXCITATION)", x, y, w)
        y = self.field_row(surface, "blank_W", "Blank", x, y, w)
        y = self.field_row(surface, "sample_W", "Sample", x, y, w)
        y += 10

        y = self.section(surface, "ABSORPTION", x, y, w)
        ab, why = self.absorption()
        if ab is not None:
            y = self.text_row(surface, "Transmitted  T", f"{ab['T']:.2%}", x, y, w)
            y = self.text_row(surface, "Absorbed  A = 1 - T", f"{ab['A']:.2%}", x, y, w, color=GOOD)
            y = self.text_row(surface, "Absorbance (OD)", f"{ab['OD']:.4g}" if math.isfinite(ab["OD"]) else "∞",
                              x, y, w)
        else:
            f = font(14)
            for line in self.wrap(why, f, w):
                surface.blit(f.render(line, True, WARN if self.settings["blank_W"] is not None
                                      and self.settings["sample_W"] is not None else LABEL), (x, y + 6))
                y += 20
            y += 3 * 31 - 20 * len(self.wrap(why, f, w))
        y += 10

        y = self.section(surface, "TO THE SPHERE", x, y, w)
        y = self.field_row(surface, "sphere_factor", "Power transmission factor", x, y, w)
        f = font(14)
        for line in self.wrap("the share of the input power that reaches the sphere: "
                              "absorbed power = input × this × A", f, w):
            surface.blit(f.render(line, True, AXIS_TEXT), (x, y + 6))
            y += 20

    def draw_measurement_panel(self, surface, x, y, w):
        y = self.section(surface, "INPUTS", x, y, w)
        if self.emission is not None:
            lo, hi = self.integrated_range()
            y = self.text_row(surface, "Emission", self.emission.readings.get("file", ""), x, y, w, color=ACCENT)
            y = self.text_row(surface, "Integrated", f"{lo:.1f} – {hi:.1f} nm", x, y, w)
        else:
            y = self.text_row(surface, "Emission", "none — its tab", x, y, w, color=LABEL)
            y += 31
        r = self.response
        y = self.text_row(surface, "Response", (r.group or r.name) if r else "none — its tab", x, y, w,
                          color=ACCENT if r else LABEL)
        y += 10

        y = self.section(surface, "EMITTED (DETECTOR)", x, y, w)
        y = self.field_row(surface, "counts_cps", "Count rate", x, y, w)
        y = self.field_row(surface, "dark_cps", "Dark", x, y, w)
        net = self.net_counts()
        y = self.text_row(surface, "C measured", format_si(net, "counts/s"), x, y, w,
                          color=WARN if net is not None and net <= 0 else TITLE)
        y += 10

        y = self.section(surface, "ABSORBED", x, y, w)
        y = self.field_row(surface, "in_power_W", "Input power", x, y, w)
        y = self.field_row(surface, "exc_nm", "Excitation", x, y, w)
        m, why = self.measurement()
        p_abs = self.absorbed_W()
        ab, _ = self.absorption()
        y = self.text_row(surface, "Absorbed power", "set the powers on Absorption" if ab is None
                          else "—" if p_abs is None else
                          f"{format_si(p_abs, 'W')}  ({self.settings['sphere_factor']:.0%} × {ab['A']:.1%})",
                          x, y, w, color=TITLE if p_abs is not None else LABEL)
        absorbed = m["absorbed"] if m else None
        if absorbed is None and p_abs is not None and self.settings["exc_nm"] is not None:
            absorbed = absorbed_photon_rate(p_abs, self.settings["exc_nm"])
        y = self.text_row(surface, "N absorbed", "—" if absorbed is None else f"{absorbed:.4g} photons/s",
                          x, y, w, color=TITLE if absorbed is not None else LABEL)
        y += 10

        y = self.section(surface, "QUANTUM YIELD", x, y, w)
        f = font(14)
        if m is None:
            for line in self.wrap(why, f, w):
                surface.blit(f.render(line, True, WARN if self.emission and self.response else LABEL), (x, y + 6))
                y += 20
            self.draw_save(surface, x, y + 16, w, False)
            return
        y = self.text_row(surface, "Mean η̄", f"{m['eta']:.4g} counts/photon", x, y, w)
        y = self.text_row(surface, "N emitted", "type the count rate" if m["rate"] is None
                          else f"{m['rate']:.4g} photons/s", x, y, w, color=LABEL if m["rate"] is None else TITLE)
        if m["qy"] is not None:
            qs = font(22, bold=True).render(f"{m['qy']:.4g}", True, GOOD)
            ls = font(16).render("QY = N emitted / N absorbed", True, LABEL)
            surface.blit(ls, ls.get_rect(midleft=(x, y + 18)))
            surface.blit(qs, qs.get_rect(midright=(x + w, y + 18)))
            y += 40
            y = self.text_row(surface, "As a percentage", f"{m['qy'] * 100:.4g} %", x, y, w, color=GOOD)
        else:
            missing = "the count rate" if m["rate"] is None else self.absorbed_missing()
            y = self.text_row(surface, "QY", f"needs {missing}", x, y, w, color=LABEL)
        if m["extrapolated"] > 0.005:
            rr = self.response
            text = (f"{m['extrapolated']:.0%} of the integrated photons are outside the response's "
                    f"{rr.nm[0]:g}–{rr.nm[-1]:g} nm: η is held at its nearest value there")
            for line in self.wrap(text, f, w):
                surface.blit(f.render(line, True, WARN), (x, y + 6))
                y += 20
        self.draw_save(surface, x, y + 16, w, True)

    def draw_save(self, surface, x, y, w, can_save):
        y = self.section(surface, "SAVE", x, y, w)
        y = self.text_field_row(surface, "sample", "Name", "measurement", x, y, w)
        y = self.text_field_row(surface, "notes", "Notes", "—", x, y, w)
        save_w = (w - 10) * 2 // 3
        self.button(surface, pygame.Rect(x, y + 4, save_w, 36), "Save   Ctrl+S", self.save, style="go",
                    enabled=can_save)
        self.button(surface, pygame.Rect(x + save_w + 10, y + 4, w - save_w - 10, 36), "Open folder",
                    lambda: self.open_folder("measurement"), size=15)

    # The Sweep's panel: Instrument (Power Sweep's) / Data (the conversion, loading, saving).
    laser_label = PowerSweepWindow.laser_label          # the laser and device rows, and the laser
    laser_state = PowerSweepWindow.laser_state          # list, are Power Sweep's own
    choose_laser = PowerSweepWindow.choose_laser
    laser_row = PowerSweepWindow.laser_row
    device_row = PowerSweepWindow.device_row
    draw_laser_menu = PowerSweepWindow.draw_laser_menu

    def draw_sweep_panel(self, surface, x, y, w):
        y = self.tabs(surface, x, y - 6, w, SWEEP_PANELS, self.sweep_panel,
                      lambda key: setattr(self, "sweep_panel", key))
        if self.sweep_panel == "data":
            self.draw_sweep_data(surface, x, y, w)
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

    def draw_sweep_data(self, surface, x, y, w):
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
        else:
            y = self.text_row(surface, "Counts run", "none yet", x, y, w, color=LABEL)
            y += 2 * ROW_H
        half = (w - 10) // 2
        busy = self.sweeper is not None and self.sweeper.busy
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Load…   Ctrl+O", lambda: self.choose_file("sweep"),
                    enabled=not busy, size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Runs folder",
                    lambda: self.open_folder("sweep"), size=15)
        y += 34 + 20

        y = self.section(surface, "TO A YIELD", x, y, w)
        curve, why = self.sweep_curve()
        ab, _ = self.absorption()
        y = self.text_row(surface, "Absorbed  A", f"{ab['A']:.2%}" if ab else "set on Absorption", x, y, w,
                          color=TITLE if ab else LABEL)
        y = self.text_row(surface, "Transmission factor", f"{self.settings['sphere_factor'] * 100:.4g} %", x, y, w)
        m, mwhy = self.measurement()
        y = self.text_row(surface, "Mean η̄", f"{m['eta']:.4g} counts/photon" if m else "load the inputs", x, y, w,
                          color=TITLE if m else LABEL)
        if curve is not None:
            typed = self.settings["exc_nm"]
            other = typed is not None and abs(typed - curve["wavelength"]) > 0.05
            y = self.text_row(surface, "Excitation", f"{curve['wavelength']:g} nm (the run's)"
                              + (f", not {typed:g}" if other else ""), x, y, w, color=WARN if other else VALUE)
        elif run is not None and len(run):
            f = font(14)
            for line in self.wrap(why, f, w)[:2]:
                surface.blit(f.render(line, True, WARN), (x, y + 6))
                y += 20
        else:
            y += ROW_H
        y += 10

        y = self.section(surface, "DISPLAY", x, y, w)
        y = self.choice_row(surface, "Power axis", POWER_AXES, self.settings["sweep_axis"], self.set_sweep_axis,
                            x, y, w)
        y = self.toggle_row(surface, "Log power axis", self.plots["sweep"].x_log, False, self.toggle_sweep_log,
                            x, y, w)
        y += 10

        y = self.section(surface, "SAVE", x, y, w)
        y = self.text_field_row(surface, "sample", "Name", "sweep", x, y, w)
        y = self.text_field_row(surface, "notes", "Notes", "—", x, y, w)
        save_w = (w - 10) * 2 // 3
        self.button(surface, pygame.Rect(x, y + 4, save_w, 36), "Save   Ctrl+S", self.save_sweep_run, style="go",
                    enabled=curve is not None and not busy)
        self.button(surface, pygame.Rect(x + save_w + 10, y + 4, w - save_w - 10, 36), "Open folder",
                    lambda: self.open_folder("measurement"), size=15)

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
    args = parser.parse_args()
    App(args.emission, args.response, sim=args.sim).run()


if __name__ == "__main__":
    main()
