"""ccs200_spectrometer.py — the Thorlabs CCS200 spectrometer (200-1000 nm CCD).

Wraps the lab driver, `hardware drivers/ccs200.py` (next to this project), so
there's one CCS200 driver to maintain — its amplitude correction, wavelength
window and background handling are used as they are. It talks to Thorlabs'
TLCCS DLL (VISA), not a COM port.

devices.json options:
  address  "auto" (the first CCS-series spectrometer among the VISA resources)
           or a VISA resource, e.g. "USB0::0x1313::0x8089::M01068543::RAW".
           "sim://" is a pretend spectrometer, for trying things without hardware.
  correction_mode  "multiply" (default) or "divide": how amplitude correction
           applies the factory curve (the lab driver's correction_mode; its own
           default is "divide", which came out the wrong way round on the canvas).

params:   integration_ms (0.01 ms - 60 s), scans (1-1000: exposures an
          acquire averages — noise drops by sqrt(scans)), min_nm / max_nm (the
          wavelength window), correction (1 = amplitude correction on, 0 = off).
          Changing the integration time or the correction clears the
          background — a dark taken under other settings doesn't fit.
readings: spectrum (kind "data": the whole curve, for the canvas object to
          draw — see SPECTRUM below), peak_nm, peak, total, saturated (1/0),
          live (1/0), acquiring (1/0), avg_done / avg_n (an acquire's progress:
          exposures in the average so far, of how many), collected (1/0: the
          spectrum is a finished acquire), background (1/0: a dark is being
          subtracted), points, saved (text: the last file written, relative to
          experiments/spectra/).
actions:  go_live, stop, acquire (average `scans` exposures, then stop),
          single (one exposure, then stop), take_background (block the light
          first), clear_background, save (see SAVING)

Nothing is scanned until go_live / acquire / single: connecting only opens it.
LIVE is a preview: each poll takes one exposure and shows it. ACQUIRE takes
`scans` exposures one at a time and shows the running average after each poll
(several short exposures a poll, so 100 x 10 ms isn't held to the poll rate),
then stops and holds the average: collected. Changing a setting or the
background mid-acquire starts it over (an average of mixed settings means
nothing); stop ends it early, keeping the partial average (not collected). A
long integration time is also how long Stop takes to land. When the last
client goes away it stops scanning.

SPECTRUM — what goes to the canvas. The world sends every player all device
data whenever it changes, so a scan is packed small: the intensities as 16-bit
integers (base64; `scale` turns them back into the driver's units — 1/32767 of
the scan's largest value, finer than any screen), and the wavelength axis as a
polynomial over the point index (the CCD's own calibration is one), not 2,800
numbers. About 8 KB a scan at full resolution; the object decides how much of it
to draw for its size on screen. {"seq", "n", "axis": [poly coeffs, highest
power first, of t = i/(n-1)], "lo", "hi" (nm at the ends), "scale", "y"}.

SAVING — save(sample="", notes="", folder="") writes the last spectrum at full
precision to experiments/spectra/<date>/<sample>_<NNN>.csv (NNN counts up per
sample; sample defaults to "spectrum"; folder, if given, replaces <date>: a name
under experiments/spectra/, or an absolute path). The file starts with "# key:
value" lines — the settings the scan was taken with (not the current ones),
peak, saturated, notes — then the columns wavelength_nm, intensity, and
background (the dark that was subtracted) when there was one. Read it with
pandas.read_csv(path, comment="#"). Each save also adds a row to
spectra_log.csv in the same folder: one line per spectrum, all its settings.

Only one program can hold the spectrometer: close ThorSpectra (or any script
using it) first.
"""

import base64
import csv
import math
import os
import re
import sys
import time
from datetime import datetime

import numpy as np

from drivers.base import Driver, Param, Reading

HERE = os.path.dirname(os.path.abspath(__file__))
LAB_DRIVERS = os.path.normpath(os.path.join(HERE, "..", "..", "hardware drivers"))
DATA_DIR = os.path.normpath(os.path.join(HERE, "..", "experiments", "spectra"))
SATURATED = 0.98          # raw (uncorrected) level that counts as a full well
AXIS_FIT_NM = 0.01        # the axis polynomial must match the real wavelengths this closely
LOG_FIELDS = ["file", "time", "sample", "notes", "integration_ms", "scans", "min_nm", "max_nm",
              "correction", "background", "peak_nm", "peak", "total", "saturated", "device"]


def _lab_ccs200():
    if LAB_DRIVERS not in sys.path:
        sys.path.insert(0, LAB_DRIVERS)
    import ccs200
    return ccs200


def axis_poly(wavelengths):
    """Polynomial coefficients (highest power first) of nm over t = i/(n-1),
    the lowest degree that matches every point within AXIS_FIT_NM."""
    n = len(wavelengths)
    t = np.linspace(0.0, 1.0, n) if n > 1 else np.zeros(1)
    for degree in range(1, 8):
        if degree >= n:
            break
        coeffs = np.polyfit(t, wavelengths, degree)
        if np.max(np.abs(np.polyval(coeffs, t) - wavelengths)) <= AXIS_FIT_NM:
            return [float(c) for c in coeffs]
    return [float(c) for c in np.polyfit(t, wavelengths, min(7, max(1, n - 1)))]


def pack(values):
    """(scale, base64 text) of 16-bit integers: values ≈ ints * scale."""
    scale = max(float(np.max(np.abs(values))) if len(values) else 0.0, 1e-30) / 32767.0
    ints = np.clip(np.round(np.asarray(values) / scale), -32767, 32767).astype("<i2")
    return scale, base64.b64encode(ints.tobytes()).decode("ascii")


def clean_name(text):
    """A sample name fit for a file name: letters, digits, spaces and - _ . +
    (anything else, with the spaces around it, becomes one _: "R6G / EtOH" -> "R6G_EtOH")."""
    return re.sub(r"\s*[^A-Za-z0-9 _.+-]+\s*", "_", str(text or "")).strip(" ._")[:60]


def next_number(folder, sample):
    """1 + the highest NNN among folder's <sample>_NNN.csv files."""
    pattern = re.compile(re.escape(sample) + r"_(\d+)\.csv", re.IGNORECASE)
    numbers = [int(m.group(1)) for m in map(pattern.fullmatch, os.listdir(folder)) if m]
    return max(numbers, default=0) + 1


class CCS200Spectrometer(Driver):
    params = {"integration_ms": Param(0.01, 60000, unit="ms", default=100.0),
              "scans": Param(1, 1000, default=1.0),
              "min_nm": Param(195, 1017, unit="nm", default=360.0),       # the CCD's real span: open()
              "max_nm": Param(195, 1017, unit="nm", default=1000.0),
              "correction": Param(0, 1, default=1.0)}
    readings = {"spectrum": Reading(kind="data"), "peak_nm": Reading(unit="nm"), "peak": Reading(),
                "total": Reading(), "saturated": Reading(), "live": Reading(), "acquiring": Reading(),
                "avg_done": Reading(), "avg_n": Reading(), "collected": Reading(), "background": Reading(),
                "points": Reading(), "saved": Reading(kind="text")}
    actions = ["go_live", "stop", "acquire", "single", "take_background", "clear_background", "save"]
    poll_hz = 5          # at most this many scans a second go to the canvas

    def open(self):
        address = str(self.options.get("address") or "auto")
        mode = str(self.options.get("correction_mode") or "multiply")
        if address.startswith("sim://"):
            self.spec = SimCCS(mode)
        else:
            ccs200 = _lab_ccs200()
            self.spec = ccs200.CCS200(address=None if address.lower() == "auto" else address,
                                      integration_time=self.values["integration_ms"] / 1e3,
                                      amplitude_correction=self.values["correction"] >= 0.5,
                                      wavelength_range=(self.values["min_nm"], self.values["max_nm"]),
                                      correction_mode=mode)
            if not self.spec.connect():
                raise IOError(f"couldn't open the spectrometer at {self.spec.address} "
                              f"(is ThorSpectra or a script holding it?)")
        full = self.spec.full_wavelengths
        low, high = math.floor(float(full[0])), math.ceil(float(full[-1]))
        self.params = {"integration_ms": Param(0.01, 60000, unit="ms", default=100.0),
                       "scans": Param(1, 1000, default=1.0),
                       "min_nm": Param(low, high, unit="nm", default=360.0),
                       "max_nm": Param(low, high, unit="nm", default=1000.0),
                       "correction": Param(0, 1, default=1.0)}
        lo_nm, hi_nm = self.spec.wavelength_range
        self.values.update(integration_ms=round(self.spec.get_integration_time() * 1e3, 4),
                           min_nm=lo_nm, max_nm=hi_nm,
                           correction=1.0 if self.spec.amplitude_correction else 0.0)
        self.live, self._seq = False, 0
        self._acq = None                     # an acquire under way: {"n", "done", "sum", "saturated"}
        self._collected = False              # the spectrum shown is a finished acquire
        self._progress = (0, 0)              # (avg_done, avg_n) of the last acquire
        self._last = None                    # the last spectrum, as _publish() keeps it (for save)
        self._saved = ""
        self._window_changed()
        self._readings = self._status_readings()
        print(f"  [ccs200] {self.spec.idn or address}: {self.values['min_nm']:g}-{self.values['max_nm']:g} nm, "
              f"{self.values['integration_ms']:g} ms, correction "
              f"{'on (' + mode + ')' if self.values['correction'] else 'off'}", flush=True)

    def _window_changed(self):
        """The window (or the correction) moved: new axis, new multipliers."""
        self._wl = np.asarray(self.spec.wavelengths, dtype=float)
        self._axis = axis_poly(self._wl)
        self._mult = (np.asarray(self.spec.amplitude_multipliers, dtype=float)
                      if self.spec.amplitude_correction else None)
        self._last = None

    # --- Settings ---------------------------------------------------------------------
    def set_integration_ms(self, ms):
        if ms != self.values.get("integration_ms"):
            self.spec.set_integration_time(ms / 1e3)
            self._clear_dark("integration time changed")

    def set_scans(self, n):
        if self._acq is not None:             # mid-acquire: aim for the new count (done already: finish)
            self._acq["n"] = max(int(n), self._acq["done"] or 1)

    def set_min_nm(self, nm):
        if nm >= self.values["max_nm"] - 1:
            raise ValueError(f"the window must start below its end ({self.values['max_nm']:g} nm)")
        self.spec.set_wavelength_range(nm, self.values["max_nm"])
        self._window_changed()

    def set_max_nm(self, nm):
        if nm <= self.values["min_nm"] + 1:
            raise ValueError(f"the window must end above its start ({self.values['min_nm']:g} nm)")
        self.spec.set_wavelength_range(self.values["min_nm"], nm)
        self._window_changed()

    def set_correction(self, value):
        on = value >= 0.5
        if on != self.spec.amplitude_correction:
            self.spec.amplitude_correction = on
            self._window_changed()
            self._clear_dark("amplitude correction changed")

    def apply(self, name, value):
        if name == "correction":
            value = 1.0 if float(value) >= 0.5 else 0.0
        elif name == "scans":
            value = float(round(float(value)))
        before = self.values.get(name)
        applied = super().apply(name, value)
        if name == "integration_ms":           # the device quantises it: report what it uses
            self.values[name] = round(self.spec.get_integration_time() * 1e3, 4)
            applied = self.values[name]
        if name != "scans" and applied != before:
            self._restart_acquire(f"{name} changed")
        self._readings = self._status_readings(self._readings)
        return applied

    def _restart_acquire(self, why):
        """Settings moved mid-acquire: the exposures so far don't belong with the next ones."""
        if self._acq is not None and self._acq["done"]:
            self._acq.update(done=0, sum=None, saturated=False)
            print(f"  [ccs200] acquire started over ({why})", flush=True)

    def _clear_dark(self, why):
        if self.spec.background is not None:
            self.spec.clear_background()
            print(f"  [ccs200] background cleared ({why}): take a new one", flush=True)

    # --- Actions ----------------------------------------------------------------------
    def go_live(self):
        self._acq, self._collected = None, False
        self.live = True
        self._readings = self._status_readings(self._readings)

    def stop(self):
        self.live = False
        self._acq = None                      # an acquire ends here: its partial average stays shown
        self._readings = self._status_readings(self._readings)

    def acquire(self):
        self._start_acquire(int(self.values.get("scans", 1)))

    def single(self):
        self._start_acquire(1)

    def _start_acquire(self, n):
        self.live, self._collected = False, False
        self._acq = {"n": max(1, n), "done": 0, "sum": None, "saturated": False}
        self._progress = (0, self._acq["n"])
        self._readings = self._status_readings(self._readings)

    def take_background(self):
        self.spec.acquire_background(scans=10)
        self._restart_acquire("background taken")
        self._readings = self._status_readings(self._readings)

    def clear_background(self):
        self.spec.clear_background()
        self._restart_acquire("background cleared")
        self._readings = self._status_readings(self._readings)

    def save(self, sample="", notes="", folder=""):
        if self._last is None:
            raise RuntimeError("nothing to save yet — take a spectrum (Live or Acquire) first")
        scan = self._last
        sample = clean_name(sample) or "spectrum"
        folder = str(folder or "").strip() or f"{scan['time']:%Y-%m-%d}"
        folder = os.path.normpath(os.path.join(DATA_DIR, folder))     # an absolute folder wins
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{sample}_{next_number(folder, sample):03d}.csv")
        meta = {"sample": sample, "notes": " ".join(str(notes or "").split()),   # one line: it's a header
                "time": f"{scan['time']:%Y-%m-%d %H:%M:%S}", **scan["meta"],
                "device": self.spec.idn or "CCS200"}
        dark = scan["background"]
        columns = [scan["wavelengths"], scan["intensity"]] + ([dark] if dark is not None else [])
        with open(path, "x", newline="", encoding="utf-8") as f:    # "x": never write over a spectrum
            for key, value in meta.items():
                f.write(f"# {key}: {value}\n")
            writer = csv.writer(f)
            writer.writerow(["wavelength_nm", "intensity"] + (["background"] if dark is not None else []))
            writer.writerows(zip(*([repr(float(v)) for v in col] for col in columns)))
        log = os.path.join(folder, "spectra_log.csv")
        new_log = not os.path.exists(log)
        with open(log, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, LOG_FIELDS)
            if new_log:
                writer.writeheader()
            writer.writerow(dict(meta, file=os.path.basename(path)))
        inside = os.path.splitdrive(path)[0].lower() == os.path.splitdrive(DATA_DIR)[0].lower() and \
            os.path.commonpath([path, DATA_DIR]) == DATA_DIR
        self._saved = os.path.relpath(path, DATA_DIR).replace(os.sep, "/") if inside else path
        print(f"  [ccs200] saved {path}", flush=True)
        self._readings = self._status_readings(self._readings)

    def on_no_clients(self):
        self.live = False                     # nobody's watching: stop scanning
        self._acq = None

    # --- Scanning ---------------------------------------------------------------------
    def read(self):
        if self._acq is not None:
            self._acquire_step()
        elif self.live:
            y, saturated = self._expose()
            self._publish(y, 1, saturated)
        return self._readings

    def _acquire_step(self):
        """Add exposures to the acquire's average for up to one poll period (at
        least one), then show the average so far; the last one stops it."""
        acq, end = self._acq, time.monotonic() + 1.0 / self.poll_hz
        while True:
            y, saturated = self._expose()
            if acq["sum"] is not None and len(acq["sum"]) != len(y):    # the window moved: start over
                acq.update(done=0, sum=None, saturated=False)
            acq["sum"] = y if acq["sum"] is None else acq["sum"] + y
            acq["done"] += 1
            acq["saturated"] = acq["saturated"] or saturated
            if acq["done"] >= acq["n"] or time.monotonic() >= end:
                break
        self._progress = (acq["done"], acq["n"])
        if acq["done"] >= acq["n"]:
            self._acq, self._collected = None, True
        self._publish(acq["sum"] / acq["done"], acq["done"], acq["saturated"])

    def _expose(self):
        """One exposure: (intensities, saturated — any raw pixel at a full well)."""
        y = np.asarray(self.spec.get_spectrum(), dtype=float)
        if len(y) != len(self._wl):          # the window moved under us (shouldn't): catch up
            self._window_changed()
        raw = y
        dark = self.spec.background
        if dark is not None and len(dark) == len(y):
            raw = raw + dark
        if self._mult is not None:
            raw = raw / self._mult
        return y, bool(len(raw)) and float(np.max(raw)) >= SATURATED

    def _publish(self, y, scans, saturated):
        """Show a spectrum (an exposure, or an average of `scans`) and keep it for save."""
        dark = self.spec.background
        i = int(np.argmax(y)) if len(y) else 0
        self._seq += 1
        scale, packed = pack(y)
        spectrum = {"seq": self._seq, "n": len(y), "axis": self._axis,
                    "lo": float(self._wl[0]), "hi": float(self._wl[-1]), "scale": scale, "y": packed}
        peak_nm, peak, total = round(float(self._wl[i]), 2), float(y[i]), float(np.sum(y))
        self._last = {"wavelengths": self._wl, "intensity": y, "background": dark, "time": datetime.now(),
                      "meta": {"integration_ms": self.values["integration_ms"], "scans": scans,   # as taken
                               "min_nm": self.values["min_nm"], "max_nm": self.values["max_nm"],
                               "correction": (f"on ({self.spec.correction_mode})"
                                              if self.spec.amplitude_correction else "off"),
                               "background": "subtracted" if dark is not None else "none",
                               "peak_nm": peak_nm, "peak": peak, "total": total,
                               "saturated": int(saturated)}}
        self._readings = self._status_readings(
            {"spectrum": spectrum, "peak_nm": peak_nm, "peak": peak, "total": total,
             "saturated": 1.0 if saturated else 0.0})

    def _status_readings(self, readings=None):
        out = dict(readings or {})
        out.update(live=1.0 if self.live else 0.0,
                   acquiring=1.0 if self._acq is not None else 0.0,
                   avg_done=float(self._progress[0]), avg_n=float(self._progress[1]),
                   collected=1.0 if self._collected else 0.0,
                   background=0.0 if self.spec.background is None else 1.0,
                   points=float(len(self._wl)))
        if self._saved:                       # text: shown in the object's panel
            out["saved"] = self._saved
        return out

    def close(self):
        spec = getattr(self, "spec", None)
        if spec is not None:
            spec.disconnect()


DRIVER = CCS200Spectrometer


class SimCCS:
    """A pretend CCS200, shaped like the lab driver: a lamp continuum, a narrow
    532 nm laser line and a fluorescence band that breathes, with noise;
    raw counts saturate at 1.0 and scale with the integration time."""

    def __init__(self, correction_mode="multiply"):
        self.idn = "Thorlabs CCS200 s/n SIM0001 (simulated)"
        self.correction_mode = correction_mode
        self.address = "sim://"
        px = np.arange(3648)
        self.full_wavelengths = 195.67 + 0.2400 * px - 4.1e-6 * px ** 2      # ≈ 195.7-1016 nm
        self._range = (360.0, 1000.0)
        self._integration = 0.1
        self.amplitude_correction = True
        self._curve = 0.05 + 0.71 * np.exp(-((self.full_wavelengths - 420.0) / 260.0) ** 2)
        self._background = None
        self._window()

    def _window(self):
        inside = np.where((self.full_wavelengths >= self._range[0]) &
                          (self.full_wavelengths <= self._range[1]))[0]
        self._lo, self._hi = int(inside[0]), int(inside[-1])
        self._background = None

    @property
    def wavelength_range(self):
        return self._range

    @property
    def wavelengths(self):
        return self.full_wavelengths[self._lo:self._hi + 1].copy()

    @property
    def amplitude_multipliers(self):
        curve = self._curve[self._lo:self._hi + 1]
        return curve if self.correction_mode == "multiply" else 1.0 / curve

    @property
    def background(self):
        return None if self._background is None else self._background.copy()

    def set_wavelength_range(self, lo, hi):
        self._range = (float(lo), float(hi))
        self._window()

    def set_integration_time(self, seconds):
        self._integration = float(seconds)

    def get_integration_time(self):
        return self._integration

    def _raw(self):
        wl = self.full_wavelengths
        breathe = 0.6 + 0.4 * math.sin(time.monotonic() * 0.8)
        light = (0.25 * np.exp(-((wl - 640.0) / 150.0) ** 2)                 # lamp
                 + 0.6 * np.exp(-((wl - 532.0) / 0.6) ** 2)                  # laser line
                 + 0.35 * breathe * np.exp(-((wl - 610.0) / 25.0) ** 2))     # fluorescence
        time.sleep(min(self._integration, 2.0))                             # the exposure
        raw = light * self._integration / 0.1 + 0.004 + np.random.normal(0, 0.002, wl.size)
        return np.minimum(raw, 1.0)

    def get_spectrum(self, scans=1, subtract_background=True):
        data = sum(self._raw() for _ in range(scans)) / scans
        data = data[self._lo:self._hi + 1]
        if self.amplitude_correction:
            data = data * self.amplitude_multipliers
        if subtract_background and self._background is not None:
            data = data - self._background
        return data

    def acquire_background(self, scans=10):
        self._background = None
        self._background = np.full(self._hi - self._lo + 1, 0.004) * (
            self.amplitude_multipliers if self.amplitude_correction else 1.0)

    def clear_background(self):
        self._background = None

    def disconnect(self):
        pass
