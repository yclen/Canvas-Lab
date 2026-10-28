"""spectrometer_client.py — the CCS200 spectrometer, for scripts and the spectrometer GUI.

Talks to the instrument server (instrument_server.py, which runs the driver,
drivers/ccs200_spectrometer.py) like the canvas does, so it works alongside the
canvas and never holds the device itself. The server is started if it isn't
running.

    from spectrometer_client import Spectrometer

    spec = Spectrometer().connect()              # waits for the device to be ready
    spec.set(integration_ms=200, scans=5)        # waits until the device has applied them
    s = spec.acquire()                           # 5 exposures averaged: s.nm, s.y, s.peak_nm …
    path = spec.save(sample="R6G", notes="488 nm, 2 mW")    # -> the CSV written
    spec.close()

    s = load_spectrum(path)                      # a saved file back (s.readings: its header)
    nm, y = bin_spectrum(s.nm, s.y, 8)           # every 8 pixels averaged into one point
    area = integrate(nm, y, 600, 700)            # the area under it, 600-700 nm (a.u. x nm)

Settings: integration_ms, scans, min_nm, max_nm, correction (see the driver).
The spectra here come over packed for display (16-bit, 1/32767 of each scan's
top); save() has the server write the full-precision scan. Errors raise
SpectrometerError with the device's own message.

    python spectrometer_client.py            # status, settings and one acquire
"""

import base64
import os
import sys
import time
from dataclasses import dataclass, field

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import instruments  # noqa: E402

DEVICE = "spectrometer"              # the device's name in devices.json
SETTINGS = ("integration_ms", "scans", "min_nm", "max_nm", "correction")
CONNECT_TIMEOUT_S = 30               # the server may have to start, and open every device
APPLY_TIMEOUT_S = 5
ACTION_TIMEOUT_S = 10
POLL_S = 0.02


class SpectrometerError(RuntimeError):
    pass


def decode_spectrum(spec):
    """A driver's packed spectrum (see drivers/ccs200_spectrometer.py) ->
    (wavelengths, intensities) as numpy arrays, at full resolution."""
    y = np.frombuffer(base64.b64decode(spec["y"]), dtype="<i2").astype(float) * float(spec["scale"])
    t = np.linspace(0.0, 1.0, len(y)) if len(y) > 1 else np.zeros(len(y))
    return np.polyval(spec["axis"], t), y


@dataclass
class Spectrum:
    nm: np.ndarray                   # wavelengths
    y: np.ndarray                    # intensities (the driver's units: ~0-1 of a full well)
    seq: int                         # counts up with every scan the device takes
    readings: dict = field(default_factory=dict)    # peak_nm, peak, total, saturated, background …

    @property
    def peak_nm(self):
        return self.readings.get("peak_nm")

    @property
    def peak(self):
        return self.readings.get("peak")

    @property
    def saturated(self):
        return bool(self.readings.get("saturated"))


class Spectrometer:
    def __init__(self, device=DEVICE, client=None):
        self.device = device
        self.client = client or instruments.InstrumentClient()     # its own connection
        self._decoded = (None, None)          # (seq, Spectrum): each scan decoded once

    # --- Connection ---------------------------------------------------------------------
    def start(self):
        """Begin connecting (starting the server if needed) without waiting:
        watch status() for "ok". Returns self."""
        self.client.want("spectrometer_client", True)
        self.client.start()
        return self

    def connect(self, timeout=CONNECT_TIMEOUT_S):
        """Connect (starting the server if needed) and wait for the device. Returns self."""
        self.start()
        self._wait(lambda: self.status() in ("ok", "error") or
                   (self.status() == "missing" and self.client.catalog_in),
                   timeout, "the instrument server")
        if self.status() == "missing":
            raise SpectrometerError(f"the instrument server has no device {self.device!r} "
                                    f"(devices: {', '.join(self.client.device_names()) or 'none'})")
        if self.status() == "error":
            raise SpectrometerError(f"{self.device}: {self.message()}")
        return self

    def close(self):
        """Disconnect. (The last client leaving stops the scanning: see the driver.)"""
        self.client.want("spectrometer_client", False)

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()

    def status(self):
        """"offline", "missing", "starting", "ok" or "error"."""
        return self.client.status(self.device)

    def message(self):
        d = self.client.device(self.device)
        return d["message"] if d else ""

    @property
    def ready(self):
        return self.status() == "ok"

    # --- Settings -----------------------------------------------------------------------
    def settings(self):
        """{name: value} as the device has them now."""
        d = self._info()
        return {k: d["params"][k]["value"] for k in SETTINGS if k in d["params"]}

    def limits(self, name):
        """(min, max, unit) of a setting."""
        p = self._info()["params"][name]
        return p.get("min"), p.get("max"), p.get("unit", "")

    def set(self, wait=True, timeout=APPLY_TIMEOUT_S, **values):
        """Send settings (e.g. integration_ms=200, scans=5). With wait, return
        once the device reports each applied, as {name: value it uses} (the
        device rounds some: integration time, scans)."""
        for name, value in values.items():
            if name not in SETTINGS:
                raise SpectrometerError(f"no setting {name!r} (settings: {', '.join(SETTINGS)})")
            value = float(value)
            self.client.forget(self.device, name)     # the canvas may have changed it since: always send
            self.client.set(self.device, name, value)
        if not wait:
            return None

        def applied():
            now = self.settings()
            return all(name in now and close_to(now[name], self._expected(name, float(v)))
                       for name, v in values.items())
        try:
            self._wait(applied, timeout, "the settings to apply")
        except SpectrometerError:
            message = self.message()
            raise SpectrometerError(message or f"the device didn't take {values}") from None
        now = self.settings()
        return {name: now[name] for name in values}

    def _expected(self, name, value):
        low, high, _ = self.limits(name)
        value = min(high, max(low, value)) if low is not None and high is not None else value
        if name == "scans":
            return float(round(value))
        if name == "correction":
            return 1.0 if value >= 0.5 else 0.0
        return value

    # --- Spectra ------------------------------------------------------------------------
    def readings(self):
        """The device's latest readings (peak_nm, peak, total, saturated, live,
        background, points, saved …) without the spectrum itself."""
        return {k: v for k, v in self._info()["values"].items() if k != "spectrum"}

    def latest(self):
        """The newest scan as a Spectrum, or None before the first."""
        values = self._info()["values"]
        spec = values.get("spectrum")
        if not isinstance(spec, dict):
            return None
        seq = spec.get("seq")
        if self._decoded[0] != seq:
            nm, y = decode_spectrum(spec)
            self._decoded = (seq, Spectrum(nm, y, seq, {k: v for k, v in values.items() if k != "spectrum"}))
        return self._decoded[1]

    def seq(self):
        """The newest scan's number (0 before the first)."""
        s = self.latest()
        return s.seq if s else 0

    def wait_scan(self, after=None, timeout=None):
        """The first scan numbered above `after` (default: the newest now)."""
        after = self.seq() if after is None else after
        if timeout is None:
            timeout = self._exposure_seconds() * 3 + ACTION_TIMEOUT_S
        self._wait(lambda: self.seq() > after, timeout, "a scan")
        return self.latest()

    def acquire(self, scans=None, timeout=None):
        """Average `scans` exposures (default: the scans setting; scans=1 is
        one fresh exposure) and return the result. Stops Live; the device
        holds the result afterwards (readings: collected)."""
        if scans is not None:
            self.set(scans=scans)
        n = int(self.settings().get("scans", 1))
        after = self.seq()
        self.action("acquire")
        if timeout is None:
            timeout = self._exposure_seconds() * n * 2 + ACTION_TIMEOUT_S

        def done():
            r = self.readings()
            return self.seq() > after and r.get("collected") and not r.get("acquiring")
        self._wait(done, timeout, f"an acquire of {n} scans")
        return self.latest()

    def progress(self):
        """(exposures averaged so far, of how many) of the acquire under way or last finished."""
        r = self.readings()
        return int(r.get("avg_done") or 0), int(r.get("avg_n") or 0)

    def _exposure_seconds(self):
        return self.settings().get("integration_ms", 100) / 1e3

    # --- Actions ------------------------------------------------------------------------
    def action(self, name, **args):
        """Run a driver action (go_live, stop, acquire, single, take_background,
        clear_background, save) — queued, not waited for."""
        if name not in self._info().get("actions", []):
            raise SpectrometerError(f"no action {name!r}")
        message = {"op": "action", "device": self.device, "name": name}
        if args:
            message["args"] = args
        self.client.send(message)

    def is_live(self):
        return bool(self.readings().get("live"))

    def go_live(self, wait=True):
        self.action("go_live")
        if wait:
            self._wait(self.is_live, ACTION_TIMEOUT_S, "live")

    def stop(self, wait=True):
        """Stop Live or an acquire (keeping its partial average); lands once the
        exposure under way ends (with wait, return then)."""
        self.action("stop")
        if wait:
            self._wait(lambda: not self.is_live() and not self.readings().get("acquiring"),
                       self._exposure_seconds() + ACTION_TIMEOUT_S, "the stop")

    def take_background(self, timeout=None):
        """Store a dark (block the light first!): 10 scans, subtracted from every scan after."""
        self.action("take_background")
        if timeout is None:
            timeout = self._exposure_seconds() * 10 * 2 + ACTION_TIMEOUT_S
        self._wait(lambda: self.readings().get("background"), timeout, "the background")

    def clear_background(self):
        self.action("clear_background")
        self._wait(lambda: not self.readings().get("background"), ACTION_TIMEOUT_S, "the background to clear")

    def save(self, sample="", notes="", folder="", timeout=ACTION_TIMEOUT_S):
        """Have the server save the last scan at full precision (see the
        driver's SAVING); returns the file's path."""
        before, old_message = self.readings().get("saved"), self.message()
        self.action("save", sample=sample, notes=notes, folder=folder)

        def done():
            message = self.message()
            if message != old_message and message.startswith("save:"):
                raise SpectrometerError(message)
            return self.readings().get("saved") not in (None, before)
        self._wait(done, timeout, "the save")
        saved = self.readings()["saved"]
        return saved if os.path.isabs(saved) else os.path.join(spectra_dir(), saved)

    # --- Helpers ------------------------------------------------------------------------
    def _info(self):
        d = self.client.device(self.device)
        if d is None or d.get("status") != "ok":
            raise SpectrometerError(f"{self.device} isn't ready ({self.status()}"
                                    f"{': ' + self.message() if self.message() else ''})")
        return d

    def _wait(self, condition, timeout, what):
        end = time.monotonic() + timeout
        while True:
            if condition():
                return
            if time.monotonic() > end:
                raise SpectrometerError(f"timed out waiting for {what}")
            time.sleep(POLL_S)


def close_to(a, b):
    return abs(a - b) <= max(1e-9, 0.01 * abs(b))   # the device quantises the integration time


def spectra_dir():
    """Where saves go: experiments/spectra/ (the driver's DATA_DIR)."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "experiments", "spectra")


# --- Saved spectra and analysis -------------------------------------------------------------
def load_spectrum(path):
    """A spectrum the driver saved (see its SAVING) -> Spectrum: nm, y, and the
    header's "# key: value" lines as readings (numbers as floats), plus "file"."""
    meta, rows, header = {"file": os.path.basename(path)}, [], None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                key, sep, value = line[1:].partition(":")
                if sep and key.strip() and " " not in key.strip():
                    try:
                        meta[key.strip()] = float(value)
                    except ValueError:
                        meta[key.strip()] = value.strip()
            elif header is None:
                header = [h.strip() for h in line.split(",")]
            else:
                rows.append(line.split(","))
    if header is None or not rows or len(header) < 2:
        raise SpectrometerError(f"{os.path.basename(path)}: no wavelength / intensity columns")
    try:
        data = np.array([[float(v) for v in row[:2]] for row in rows])
    except ValueError as e:
        raise SpectrometerError(f"{os.path.basename(path)}: {e}") from None
    return Spectrum(data[:, 0], data[:, 1], 0, meta)


def bin_spectrum(nm, y, n):
    """Every n neighbouring pixels averaged into one point (the last bin may be
    smaller). n = 1: unchanged. For viewing — saved data is never binned."""
    n = max(1, int(n))
    nm, y = np.asarray(nm, float), np.asarray(y, float)
    if n == 1 or len(y) < 2:
        return nm, y
    starts = np.arange(0, len(y), n)
    counts = np.diff(np.append(starts, len(y)))
    return np.add.reduceat(nm, starts) / counts, np.add.reduceat(y, starts) / counts


def integrate(nm, y, lo=None, hi=None):
    """The area under y from lo to hi nm (default: all of it), trapezoids, the
    ends interpolated exactly at lo / hi. Units: y's units x nm."""
    nm, y = np.asarray(nm, float), np.asarray(y, float)
    lo = nm[0] if lo is None else max(float(lo), nm[0])
    hi = nm[-1] if hi is None else min(float(hi), nm[-1])
    if len(nm) < 2 or hi <= lo:
        return 0.0
    inside = (nm > lo) & (nm < hi)
    xs = np.concatenate(([lo], nm[inside], [hi]))
    ys = np.concatenate(([np.interp(lo, nm, y)], y[inside], [np.interp(hi, nm, y)]))
    return float(np.trapezoid(ys, xs))


if __name__ == "__main__":
    with Spectrometer() as spec:
        print(f"{spec.device}: {spec.status()}")
        print("settings:", spec.settings())
        s = spec.acquire()
        print(f"scan {s.seq}: {len(s.y)} points, {s.nm[0]:.1f}-{s.nm[-1]:.1f} nm, "
              f"peak {s.peak:.4g} at {s.peak_nm:.1f} nm{'  SATURATED' if s.saturated else ''}")
