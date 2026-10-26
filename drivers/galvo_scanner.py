"""galvo_scanner.py — the galvo scan mirrors, driven by the Swabian Pulse Streamer.

Wraps the lab drivers `hardware drivers/galvo.py` (positions and scan patterns)
and `pulse_streamer.py` (the box) — imported, not copied.

EVERYTHING HERE IS IN VOLTS. The lab Galvo is built with um_per_volt = 1, so
its "um" arguments are the analog output voltages and its soft limit is the
box's +/-1 V. The um/V calibration is the canvas object's: it only changes
what is shown and typed, never what a wire or a stored setting means.

Connecting never moves the mirrors (the box keeps its outputs; the held
position is unknown until something is sent). Closing the device — server
stop, restart, removal — stops any scan, centres the mirrors and parks the box.

devices.json options:
  address   "auto" (pulse_streamer.IP_ADDRESS), an IP address / hostname, or
            "sim://" to pretend (the real driver code, against a fake box)

params:   x_v, y_v — hold the spot there (V; stops a running scan)
          clock_channel — digital output for a pixel clock, -1 = none
          <scan>_<setting> — each scan's settings (see SCANS); <scan>_s is
          its duration in seconds, 0 = until stopped
readings: hold_x_v, hold_y_v (where the spot sits when not scanning),
          scanning (1/0), scan (text), elapsed_s, total_s (absent: until
          stopped), path (data: the running scan's shape, for drawing)
actions:  start_<scan> for each scan, stop_scan, center
"""

import os
import sys
import time

import numpy as np

from drivers.base import Driver, Param, Reading

LAB_DRIVERS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                            "..", "..", "hardware drivers"))


def _lab(module):
    if LAB_DRIVERS not in sys.path:
        sys.path.insert(0, LAB_DRIVERS)
    return __import__(module)


# Each scan's settings: (name, min, max, unit, default). Positions and sizes are
# volts, speeds V/ms, dwells µs; the last setting of each is its duration, s.
DURATION = ("s", 0, 86400, "s", 10.0)
SCANS = {
    "line": [("axis", 0, 1, "", 0), ("amp_v", 0, 1, "V", 0.25), ("freq_hz", 0.01, 100000, "Hz", 100.0),
             DURATION],
    "square": [("size_v", 0, 2, "V", 0.5), ("speed", 1e-6, 1000, "V/ms", 0.1), DURATION],
    "raster": [("width_v", 0, 2, "V", 0.5), ("height_v", 0, 2, "V", 0.5), ("pixel_v", 1e-5, 2, "V", 0.01),
               ("dwell_us", 0.002, 1e6, "µs", 100.0), ("serpentine", 0, 1, "", 1),
               ("s", 0, 86400, "s", 0.0)],
    "polygon": [("sides", 3, 64, "", 6), ("radius_v", 0, 1, "V", 0.5), ("speed", 1e-6, 1000, "V/ms", 0.1),
                DURATION],
    "rotating_square": [("size_v", 0, 1.414, "V", 0.5), ("speed", 1e-6, 1000, "V/ms", 0.1),
                        ("deg_per_lap", 0.1, 360, "°", 5.0), DURATION],
    "spiral": [("radius_v", 0, 1, "V", 0.5), ("turns", 1, 1000, "", 5), ("steps_per_turn", 3, 100000, "", 100),
               ("dwell_us", 0.002, 1e6, "µs", 10.0), DURATION],
    "lissajous": [("ax_v", 0, 1, "V", 0.5), ("ay_v", 0, 1, "V", 0.5), ("fx_hz", 1, 100000, "Hz", 30.0),
                  ("fy_hz", 1, 100000, "Hz", 20.0), ("phase_deg", -360, 360, "°", 90.0),
                  ("dwell_us", 0.002, 1e6, "µs", 10.0), DURATION],
    "rose": [("amp_v", 0, 1, "V", 0.5), ("k", 1, 50, "", 3), ("steps", 8, 1000000, "", 300),
             ("dwell_us", 0.002, 1e6, "µs", 100.0), DURATION],
}
PATH_POINTS = 800             # the most points sent to the canvas to draw a scan's shape


def scan_params():
    return {f"{scan}_{name}": Param(lo, hi, unit, default)
            for scan, fields in SCANS.items() for name, lo, hi, unit, default in fields}


class GalvoScanner(Driver):
    params = {"x_v": Param(-1, 1, "V", 0.0), "y_v": Param(-1, 1, "V", 0.0),
              "clock_channel": Param(-1, 7, "", -1), **scan_params()}
    readings = {"hold_x_v": Reading("V"), "hold_y_v": Reading("V"), "scanning": Reading(),
                "scan": Reading(kind="text"), "elapsed_s": Reading("s"), "total_s": Reading("s"),
                "path": Reading(kind="data")}
    actions = [f"start_{scan}" for scan in SCANS] + ["stop_scan", "center"]
    poll_hz = 5

    def open(self):
        ps_mod = _lab("pulse_streamer")
        galvo_mod = _lab("galvo")
        address = str(self.options.get("address") or "auto")
        if address.startswith("sim://"):
            self.streamer = ps_mod.PulseStreamer("sim://")
            self.streamer.ps, self.streamer.connected = SimBox(), True
        else:
            self.streamer = ps_mod.PulseStreamer(None if address.lower() == "auto" else address)
            if not self.streamer.connect():
                raise IOError(self.streamer.last_error.splitlines()[0]
                              if self.streamer.last_error else "no Pulse Streamer answered")
        self.galvo = galvo_mod.Galvo(streamer=self.streamer, um_per_volt=1.0, limit_um=1.0)
        self.galvo.connect()
        self.values["x_v"] = self.values["y_v"] = None      # unknown until something is sent
        self._scan_label = ""
        self._path = None
        self._path_seq = 0
        print(f"  [galvo] on {self.streamer}, holding where it was (nothing sent)", flush=True)

    # --- Params ----------------------------------------------------------------------
    def apply(self, name, value):
        """Scan settings are only stored; x_v / y_v move the spot (both axes in one write)."""
        value = self.params[name].clamp(float(value))
        if name in ("x_v", "y_v"):
            held = self.galvo.voltage() or (0.0, 0.0)
            x, y = (value, held[1]) if name == "x_v" else (held[0], value)
            self.galvo.set_voltage(x, y)
            self._scan_label = ""
        self.values[name] = value
        return value

    def _setting(self, scan, name):
        return float(self.values[f"{scan}_{name}"])

    # --- Scans -----------------------------------------------------------------------
    def _start(self, scan):
        g, v = self.galvo, lambda name: self._setting(scan, name)
        seconds = v("s")
        opts = {"runs": None} if seconds <= 0 else {"duration_s": seconds}
        clock = int(round(self.values["clock_channel"]))
        if clock >= 0:
            opts["clock_channel"] = clock
        if scan == "line":
            axis = "y" if v("axis") >= 0.5 else "x"
            info = g.line(axis, v("amp_v"), v("freq_hz"), **opts)
            label = f"line {axis}, ±{v('amp_v'):.4g} V, {info['freq_hz']:.4g} Hz"
        elif scan == "square":
            info = g.square(v("size_v"), v("speed"), **opts)
            label = f"square {v('size_v'):.4g} V"
        elif scan == "raster":
            info = g.raster(v("width_v"), v("height_v"), v("pixel_v"), v("dwell_us") * 1e-6,
                            serpentine=v("serpentine") >= 0.5, **opts)
            label = f"raster {info['nx']}×{info['ny']}, {v('dwell_us'):.4g} µs"
        elif scan == "polygon":
            info = g.polygon(round(v("sides")), v("radius_v"), v("speed"), **opts)
            label = f"polygon {round(v('sides'))}, r {v('radius_v'):.4g} V"
        elif scan == "rotating_square":
            info = g.rotating_square(v("size_v"), v("speed"), v("deg_per_lap"), **opts)
            label = f"rotating square {v('size_v'):.4g} V, {v('deg_per_lap'):.4g}°/lap"
        elif scan == "spiral":
            info = g.spiral(v("radius_v"), round(v("turns")), round(v("steps_per_turn")),
                            v("dwell_us") * 1e-6, **opts)
            label = f"spiral r {v('radius_v'):.4g} V, {round(v('turns'))} turns"
        elif scan == "lissajous":
            info = g.lissajous(v("ax_v"), v("ay_v"), v("fx_hz"), v("fy_hz"), v("phase_deg"),
                               v("dwell_us") * 1e-6, **opts)
            label = f"Lissajous {info['freq_x_hz']}:{info['freq_y_hz']}"
        elif scan == "rose":
            info = g.rose(v("amp_v"), round(v("k")), round(v("steps")), v("dwell_us") * 1e-6, **opts)
            label = f"rose, {info['petals']} petals"
        else:
            raise ValueError(f"no scan {scan!r}")
        self._scan_label = label
        self._path = simplify_path(*g.last_path())
        self._path_seq += 1

    def stop_scan(self):
        self.galvo.stop()

    def center(self):
        self.galvo.center()
        self.values["x_v"] = self.values["y_v"] = 0.0
        self._scan_label = ""

    def read(self):
        scanning = self.galvo.is_scanning()
        held = self.galvo.voltage()
        values = {"scanning": 1.0 if scanning else 0.0, "scan": self._scan_label if scanning else "none"}
        if held is not None:
            values["hold_x_v"], values["hold_y_v"] = held
        scan = self.galvo.last_scan()
        if scanning and scan is not None:
            values["elapsed_s"] = time.time() - scan["started"]
            if scan["total_s"] is not None:
                values["total_s"] = scan["total_s"]
            if self._path is not None:
                values["path"] = {"label": self._scan_label, "seq": self._path_seq,
                                  "x": self._path[0], "y": self._path[1]}
        return values

    def close(self):
        galvo = getattr(self, "galvo", None)
        if galvo is not None and galvo.is_connected():
            galvo.disconnect()                       # stops the scan, centres the mirrors
        streamer = getattr(self, "streamer", None)
        if streamer is not None:
            streamer.disconnect()                    # parks the box: digital low, analog 0 V


for _scan in SCANS:                                  # start_line, start_square, … (actions take no arguments)
    setattr(GalvoScanner, f"start_{_scan}", lambda self, s=_scan: self._start(s))

DRIVER = GalvoScanner


def simplify_path(x, y, limit=PATH_POINTS):
    """A scan's points cut to its turning points (a raster becomes its row ends),
    then thinned to `limit` — as plain lists, rounded, for the canvas to draw."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if x.size > 2:
        dx, dy = np.diff(x), np.diff(y)
        turn = np.abs(dx[1:] * dy[:-1] - dy[1:] * dx[:-1]) > 1e-12      # direction changes here
        stopped = (dx[1:] == 0) & (dy[1:] == 0)
        keep = np.concatenate([[True], turn & ~stopped, [True]])
        x, y = x[keep], y[keep]
    if x.size > limit:
        idx = np.unique(np.linspace(0, x.size - 1, limit).round().astype(int))
        x, y = x[idx], y[idx]
    return np.round(x, 5).tolist(), np.round(y, 5).tolist()


class SimBox:
    """A pretend Pulse Streamer 8/2 (Swabian's client API, the calls the lab
    drivers make): constant levels, and sequences that 'play' for their length."""

    REPEAT_INFINITELY = -1

    def __init__(self):
        self._ends = None            # when the streamed sequence finishes; inf = forever

    def constant(self, state):
        self._ends = None

    def setTrigger(self, start, rearm=None):
        pass

    def stream(self, seq, n_runs, final):
        period = seq.getDuration() / 1e9
        self._ends = float("inf") if n_runs < 0 else time.monotonic() + period * n_runs

    def forceFinal(self):
        self._ends = None

    def isStreaming(self):
        return self._ends is not None and time.monotonic() < self._ends

    def hasFinished(self):
        return not self.isStreaming()

    def getUnderflow(self):
        return False

    def getSerial(self):
        return "sim"
