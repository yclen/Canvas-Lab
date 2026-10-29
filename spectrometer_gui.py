"""spectrometer_gui.py — a window for the CCS200 spectrometer, in the canvas's look.

    python spectrometer_gui.py                      # the device called "spectrometer"
    python spectrometer_gui.py --device spec2

It talks to the instrument server through spectrometer_client.py (starting the
server if it isn't running), so it works alongside the canvas: both show the
same device, and a setting changed in one shows in the other.

The window: the spectrum on the instrument's screen (left) and a panel of
controls (right), styled after the canvas's Spectrometer object and inspector,
in three tabs. The screen's header says what's shown: LIVE, AVERAGING 3 / 5,
COLLECTED, STOPPED, a FILE, or COMPARE.

INSTRUMENT
  GO LIVE / LIVE   a preview, one exposure at a time (Space).
  ACQUIRE ×N       averages N exposures (Averaging), showing 1 / N, 2 / N … on
                   the button and the screen, then stops and holds the result:
                   collected. Click again to stop early (the partial average stays).
  Settings         click a value, type, Enter (Tab: the next one; Esc: never
                   mind). A value sent but not yet applied shows amber — a
                   setting lands between exposures, so after the one under way.
  Display          Auto-scale y (A), as on the canvas object: on, y fits each
                   scan; off, the axis holds where it was (Y from – Y to), and
                   typing either one turns auto-scale off.
  Background       Take background… (block the light first) / Clear.
THE PLOT
  Drag a band across it to zoom into those wavelengths (y keeps auto-scaling);
  drag a box to zoom into it in y too (y then holds, as typing a Y range).
  The wheel zooms around the mouse, right-drag pans while zoomed, and a
  double-click shows it all again. The mouse reads off the curve: the
  wavelength and intensity under it.
DATA
  Spectrum         Load… a saved spectrum to look at (it replaces the device's
                   on the screen; Back to device, Live or Acquire return).
  Save             Name and notes, then Save spectrum (Ctrl+S): the device's
                   spectrum, raw and at full precision (see the driver's SAVING).
  Smoothing        Bin: every N pixels averaged into one point — for viewing
                   and the numbers below only; what's saved is never binned.
  Analysis         the integral (area under the curve, a.u. x nm) over the whole
                   spectrum or between Integrate from – to, and the peak, both
                   of the binned curve.
COMPARE (the screen shows the spectra listed here, while this tab is open)
  Spectra          Add files… (several at once): each its own color. Click a
                   swatch to hide / show it, × to take it off the list; the
                   number beside it is its integral.
  Smoothing        the same Bin as the Data tab, for all of them.
  Difference       A and B (the buttons on each row) and A - B: the difference
                   of their integrals, over Integrate from – to (the Data tab's
                   range too), each of its own binned curve.
Everything the device says (a refused setting, an error) shows in the bar at
the bottom.
"""

import argparse
import math
import os
import sys
import time
from datetime import date

import numpy as np
import pygame

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plotting  # noqa: E402
from gui_kit import (ACCENT, AXIS_TEXT, BUTTONS, DOUBLE_CLICK_S, DRAG_PX, GO, HOVER, LABEL, PAD,  # noqa: E402
                     PANEL_BG, PANEL_BORDER, PANEL_W, PENDING, ROW_H, STATUS_COLORS, STATUS_TEXT, TITLE, VALUE,
                     WARN, ZOOM_STEP, BaseApp, clip_text, font, shade)
from spectrometer_client import (DEVICE, Spectrometer, SpectrometerError, bin_spectrum, close_to,  # noqa: E402
                                 integrate, load_spectrum, spectra_dir)

# ---- Look: the canvas's Spectrometer object (things.py); the rest is gui_kit's -----------
SPEC_BODY = (36, 38, 46)
SPEC_SCREEN = (7, 9, 13)
SPEC_GRID = (28, 34, 46)
SPEC_CURVE = (150, 230, 255)
SPEC_LIVE = (235, 70, 60)
SPEC_FIBER = (240, 150, 40)
SPEC_BRASS = (196, 162, 92)
ICON = os.path.join(HERE, "assets", "spectrometer.png")

PENDING_SECONDS = 2.0               # longest a clicked button shows where it was asked to go
RATE_WINDOW_S = 5.0                 # scans/s is counted over this long
MIN_ZOOM_NM = 0.5                   # the narrowest zoom
BINS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64]    # the Bin slider's stops (pixels)
TABS = [("instrument", "Instrument"), ("data", "Data"), ("compare", "Compare")]
COMPARE_COLORS = [(255, 170, 80), (120, 200, 255), (240, 110, 160), (140, 220, 120), (200, 150, 255),
                  (250, 220, 90), (90, 220, 210), (255, 130, 100), (170, 180, 255), (220, 220, 220)]
MAX_COMPARE = len(COMPARE_COLORS)   # each one its own color

FIELDS = [  # (setting, label) — the device's, shown and edited on the Instrument tab
    ("integration_ms", "Integration time"),
    ("scans", "Averaging (scans)"),
    ("min_nm", "Window from"),
    ("max_nm", "Window to"),
]
LABELS = dict(FIELDS + [("y_min", "Y from"), ("y_max", "Y to"), ("sample", "Name"), ("notes", "Notes"),
                        ("int_lo", "Integrate from"), ("int_hi", "Integrate to")])
EDIT_ORDERS = [[k for k, _ in FIELDS] + ["y_min", "y_max"],          # Tab goes round one of these
               ["sample", "notes", "int_lo", "int_hi"]]
COMPARE_EDIT_ORDERS = [["int_lo", "int_hi"]]                         # … on the Compare tab
TEXT_FIELDS = ("sample", "notes")    # typed as text; the rest are numbers
VIEW_FIELDS = ("y_min", "y_max", "int_lo", "int_hi")    # the window's own, not the device's


def format_ms(ms):
    if ms >= 1000:
        return f"{ms / 1000:g} s"
    return f"{ms:.3g} ms" if ms < 1 else f"{ms:g} ms"


def format_value(key, value):
    if key in TEXT_FIELDS:
        return value or ""
    if value is None:
        return "all" if key in ("int_lo", "int_hi") else "—"
    if key == "integration_ms":
        return format_ms(value)
    if key == "scans":
        return f"{value:g}"
    if key in ("y_min", "y_max"):
        return plotting.format_tick(float(f"{value:.4g}"))
    return f"{value:g} nm"


def parse_value(key, text):
    """What was typed -> the field's value (integration: "250", "250 ms", "2 s";
    an integration limit left empty: None, the whole spectrum)."""
    if key in TEXT_FIELDS:
        return " ".join(text.split())
    t = text.strip().lower().replace(" ", "")
    if key in ("int_lo", "int_hi") and t in ("", "all"):
        return None
    scale = 1.0
    if key == "integration_ms":
        if t.endswith("ms"):
            t = t[:-2]
        elif t.endswith("s"):
            t, scale = t[:-1], 1000.0
    elif t.endswith("nm"):
        t = t[:-2]
    value = float(t) * scale
    if not math.isfinite(value):
        raise ValueError(text)
    return value


class App(BaseApp):
    TITLE = "Spectrometer"
    APP_ID = "Yaakov.SpectrometerApp"
    ICON = ICON
    MIN_WINDOW = (860, 720)             # the panel's rows all fit
    TEXT_FIELDS = TEXT_FIELDS
    LABELS = LABELS

    @property
    def EDIT_ORDERS(self):
        return COMPARE_EDIT_ORDERS if self.tab == "compare" else EDIT_ORDERS

    def __init__(self, device=DEVICE, size=None, spec=None):
        super().__init__(f"Spectrometer — {device}", size)
        self.spec = (spec or Spectrometer(device)).start()
        self.tab = "instrument"
        # self.sent: setting -> (value sent, when, the device's message then):
        # amber until the device has it (or refuses it)
        self.pending = None             # ("live" | "acquiring", wanted, when) after a click, until the
                                        # device confirms
        self.rates = []                 # [(when, scan seq)] for scans/s
        self.autoscale = True           # y fits each scan; off: y_min .. y_max (as the canvas object)
        self.y_min, self.y_max = 0.0, 1.0
        self.view = None                # a Spectrum loaded from a file, shown instead of the device's
        self.sample, self.notes = "", ""
        self.bin = 1                    # pixels per point on screen (BINS)
        self.int_lo = self.int_hi = None    # the integral's range in nm (None: that end of the spectrum)
        self.curve = plotting.CurveImage()
        self.strip = (None, None)       # (key, surface): the rainbow under the plot
        self.colors = (None, None)      # (key, array): the fill color of each plot column
        self.binned = (None, None)      # (key, (nm, y)): the shown spectrum, binned
        self.d = None                   # this frame's snapshot of the device
        self.saved_seen = False         # the device's last saved file, as last seen (False: not yet)
        self.x_zoom = None              # (lo, hi) nm shown, or None: the whole spectrum
        self.plot_map = None            # (plot rect, lo, hi, ymin, ymax) as last drawn: for the mouse
        self.box_from = None            # where a drag-to-zoom started (screen px)
        self.pan_from = None            # (x, x range) where a right-drag pan started
        self.last_down = (0.0, (0, 0))  # (when, where) of the last click on the plot: double-clicks
        self.compare = []               # the Compare tab's spectra: Entry, in the order added
        self.cmp_a = self.cmp_b = None  # the two in A - B (Entry, or None)

    # --- The device ---------------------------------------------------------------------
    def status(self):
        return self.spec.status()

    def values(self):
        return (self.d or {}).get("values", {}) if self.status() == "ok" else {}

    def setting(self, key):
        p = (self.d or {}).get("params", {}).get(key)
        return p.get("value") if p else None

    def _state(self, which):
        if self.pending is not None and self.pending[0] == which:
            return self.pending[1]
        return bool(self.values().get(which))

    def is_live(self):
        return self._state("live")

    def is_acquiring(self):
        return self._state("acquiring")

    def progress(self):
        v = self.values()
        return int(v.get("avg_done") or 0), int(v.get("avg_n") or 0)

    def latest(self):
        if self.status() != "ok":
            return None
        try:
            return self.spec.latest()
        except (SpectrometerError, ValueError, KeyError, TypeError):
            return None

    def act(self, name, **args):
        try:
            self.spec.action(name, **args)
            return True
        except SpectrometerError as e:
            self.say(str(e), WARN)
            return False

    def toggle_live(self):
        if self.status() != "ok":
            return
        wanted = not self.is_live()
        if wanted:
            self.view = None                            # back to the device's spectrum
        self.pending = ("live", wanted, time.monotonic())
        self.act("go_live" if wanted else "stop")

    def toggle_acquire(self):
        if self.status() != "ok":
            return
        wanted = not self.is_acquiring()
        if wanted:
            self.view = None
        self.pending = ("acquiring", wanted, time.monotonic())
        self.act("acquire" if wanted else "stop")

    def send_setting(self, key, value):
        try:
            self.spec.set(wait=False, **{key: value})
        except SpectrometerError as e:
            self.say(str(e), WARN)
            return
        self.sent[key] = (value, time.monotonic(), (self.d or {}).get("message", ""))

    def take_background(self):
        self.ask("Take a background?",
                 "Block the light into the spectrometer first — 10 scans are averaged and "
                 "subtracted from every scan after.",
                 "Take it", lambda: self.act("take_background"))

    def update(self):
        self.d = self.spec.client.device(self.spec.device)
        now = time.monotonic()
        if self.status() == "ok":
            saved = self.values().get("saved")
            if self.saved_seen is not False and saved != self.saved_seen:   # not the one there at the start
                self.say(f"saved {os.path.basename(saved)}", (90, 200, 110))
            self.saved_seen = saved
        if self.pending is not None:
            which, wanted, since = self.pending
            if bool(self.values().get(which)) == wanted or now - since > PENDING_SECONDS:
                self.pending = None
        message = (self.d or {}).get("message", "")
        for key, (value, since, old_message) in list(self.sent.items()):
            current = self.setting(key)
            limit = self.exposure_seconds() + 5.0      # it lands after the exposure under way
            refused = message != old_message and message.startswith(f"{key}:")
            if current is not None and (close_to(current, value) or refused or now - since > limit):
                del self.sent[key]
        spectrum = self.latest()
        if spectrum is not None and (not self.rates or self.rates[-1][1] != spectrum.seq):
            self.rates.append((now, spectrum.seq))
        self.rates = [r for r in self.rates if now - r[0] <= RATE_WINDOW_S]

    def exposure_seconds(self):
        return (self.setting("integration_ms") or 100) / 1e3

    def scan_rate(self):
        if not self.is_live() or len(self.rates) < 2:
            return None
        (t0, s0), (t1, s1) = self.rates[0], self.rates[-1]
        return (s1 - s0) / (t1 - t0) if t1 > t0 else None

    # --- What's shown: the device's spectrum or a file's, binned ------------------------------
    def shown(self):
        """(key, Spectrum) on screen now: the loaded file, else the device's latest; or (None, None)."""
        if self.view is not None:
            return ("file", self.view.readings.get("path")), self.view
        s = self.latest()
        return (("device", s.seq), s) if s is not None else (None, None)

    def display_data(self):
        """(key, nm, y) of what's drawn — the shown spectrum binned — or None."""
        key, s = self.shown()
        if s is None or len(s.y) < 2:
            return None
        key = (key, self.bin)
        if self.binned[0] != key:
            self.binned = (key, bin_spectrum(s.nm, s.y, self.bin))
        nm, y = self.binned[1]
        return key, nm, y

    def comparing(self):
        """The screen shows the Compare tab's spectra (while that tab is open and has some)."""
        return self.tab == "compare" and bool(self.compare)

    def plotted(self):
        """[(nm, y)] of every curve on the plot now, binned."""
        if self.comparing():
            return [e.data(self.bin) for e in self.compare if e.shown]
        data = self.display_data()
        return [data[1:]] if data is not None else []

    def bin_nm(self):
        """The width of one bin in nm (the shown spectrum's mean pixel spacing x the bin)."""
        _, s = self.shown()
        if self.comparing():
            s = self.compare[0].spec
        if s is None or len(s.nm) < 2:
            return None
        return (s.nm[-1] - s.nm[0]) / (len(s.nm) - 1) * self.bin

    def analysis(self):
        """{"integral", "peak", "peak_nm", "points"} of the binned curve over the
        integration range (the peak too), or None."""
        data = self.display_data()
        if data is None:
            return None
        _, nm, y = data
        lo = self.int_lo if self.int_lo is not None else float(nm[0])
        hi = self.int_hi if self.int_hi is not None else float(nm[-1])
        lo, hi = min(lo, hi), max(lo, hi)
        inside = (nm >= lo) & (nm <= hi)
        out = {"integral": integrate(nm, y, lo, hi), "points": int(np.count_nonzero(inside)),
               "range": (max(lo, float(nm[0])), min(hi, float(nm[-1])))}
        if inside.any():
            i = int(np.argmax(np.where(inside, y, -np.inf)))
            out.update(peak=float(y[i]), peak_nm=float(nm[i]))
        return out

    def load_file(self, path):
        try:
            s = load_spectrum(path)
        except (OSError, SpectrometerError) as e:
            self.say(f"couldn't load {os.path.basename(path)}: {e}", WARN)
            return
        s.readings["path"] = path
        self.view = s
        self.say(f"showing {os.path.basename(path)}")

    def choose_file(self):
        """Load… : Windows' own open dialog, starting in the newest spectra folder."""
        start = self.data_folder(make=False)
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askopenfilename(parent=root, title="Load a spectrum", initialdir=start,
                                              filetypes=[("Spectra", "*.csv"), ("All files", "*.*")])
            root.destroy()
        except Exception as e:                          # no Tk: say so rather than crash
            self.say(f"no file dialog: {e}", WARN)
            return
        if path and os.path.basename(path) != "spectra_log.csv":
            self.load_file(path)
        elif path:
            self.say("that's the folder's log, not a spectrum — pick one of the others", WARN)

    def back_to_device(self):
        self.view = None

    def save(self):
        """Save the device's spectrum (raw, full precision: the driver writes it)."""
        if self.view is not None:
            self.say("this is a file already — Back to device to save the device's spectrum", WARN)
            return
        if self.latest() is None:
            self.say("nothing to save yet — Live or Acquire first", WARN)
            return
        if self.act("save", sample=self.sample, notes=self.notes):
            self.say(f"saving {self.sample or 'spectrum'}…")

    def data_folder(self, make=True):
        """Where saved spectra are: the last save's folder, else today's, else experiments/spectra/."""
        saved = self.values().get("saved")
        if saved:
            folder = os.path.dirname(saved if os.path.isabs(saved) else os.path.join(spectra_dir(), saved))
            if os.path.isdir(folder):
                return folder
        today = os.path.join(spectra_dir(), f"{date.today():%Y-%m-%d}")
        if os.path.isdir(today):
            return today
        if make:
            os.makedirs(spectra_dir(), exist_ok=True)
        return spectra_dir()

    def open_folder(self):
        try:
            os.startfile(self.data_folder())
        except (OSError, AttributeError) as e:
            self.say(f"couldn't open the folder: {e}", WARN)

    # --- Compare: several saved spectra, overlaid ------------------------------------------
    def choose_compare_files(self):
        """Add files… : the open dialog, several at once."""
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            paths = filedialog.askopenfilenames(parent=root, title="Add spectra to compare",
                                                initialdir=self.data_folder(make=False),
                                                filetypes=[("Spectra", "*.csv"), ("All files", "*.*")])
            root.destroy()
        except Exception as e:                          # no Tk: say so rather than crash
            self.say(f"no file dialog: {e}", WARN)
            return
        self.add_compare(paths)

    def add_compare(self, paths):
        added, problems = 0, []
        have = {os.path.normcase(os.path.abspath(e.path)) for e in self.compare}
        for path in paths:
            name = os.path.basename(path)
            if name == "spectra_log.csv":
                problems.append("the folder's log isn't a spectrum")
                continue
            if os.path.normcase(os.path.abspath(path)) in have:
                problems.append(f"{name} is already on the list")
                continue
            if len(self.compare) >= MAX_COMPARE:
                problems.append(f"{MAX_COMPARE} at most")
                break
            try:
                spec = load_spectrum(path)
            except (OSError, ValueError, SpectrometerError) as e:
                problems.append(f"couldn't load {name}: {e}")
                continue
            if len(spec.y) < 2:
                problems.append(f"{name} has no spectrum in it")
                continue
            used = {e.color for e in self.compare}
            color = next(c for c in COMPARE_COLORS if c not in used)
            entry = Entry(spec, path, color)
            self.compare.append(entry)
            have.add(os.path.normcase(os.path.abspath(path)))
            added += 1
            if self.cmp_a is None:
                self.cmp_a = entry
            elif self.cmp_b is None:
                self.cmp_b = entry
        if problems:
            self.say(("added %d  ·  " % added if added else "") + problems[0], WARN)
        elif added:
            self.say(f"added {added} spectr{'um' if added == 1 else 'a'}")

    def remove_compare(self, entry):
        self.compare.remove(entry)
        if self.cmp_a is entry:
            self.cmp_a = None
        if self.cmp_b is entry:
            self.cmp_b = None

    def clear_compare(self):
        self.compare, self.cmp_a, self.cmp_b = [], None, None

    def set_compare(self, which, entry):
        """Make entry A (or B); if it was the other one, they swap."""
        if which == "a":
            if self.cmp_b is entry:
                self.cmp_b = self.cmp_a
            self.cmp_a = entry
        else:
            if self.cmp_a is entry:
                self.cmp_a = self.cmp_b
            self.cmp_b = entry

    def integral_of(self, entry):
        """entry's integral, of its binned curve over the integration range (a.u. x nm)."""
        nm, y = entry.data(self.bin)
        lo, hi = self.int_lo, self.int_hi
        if lo is not None and hi is not None:
            lo, hi = min(lo, hi), max(lo, hi)
        return integrate(nm, y, lo, hi)

    def set_bin(self, t):
        self.bin = BINS[round(t * (len(BINS) - 1))]

    # --- The x axis: the whole spectrum, or zoomed into part of it --------------------------
    def full_x_range(self):
        """All of what's plotted, in nm (before a scan: the device's window)."""
        curves = self.plotted() or ([e.data(self.bin) for e in self.compare] if self.comparing() else [])
        if curves:
            lo, hi = min(float(nm[0]) for nm, _ in curves), max(float(nm[-1]) for nm, _ in curves)
        else:
            lo, hi = self.setting("min_nm") or 360.0, self.setting("max_nm") or 1000.0
        return (lo, hi) if hi > lo else (lo, lo + 1.0)

    def x_range(self):
        """What the plot shows: the zoom, kept inside the spectrum; else all of it."""
        full = self.full_x_range()
        if self.x_zoom is None:
            return full
        lo, hi = max(self.x_zoom[0], full[0]), min(self.x_zoom[1], full[1])
        if hi - lo < MIN_ZOOM_NM:                       # the spectrum moved away from it: all again
            self.x_zoom = None
            return full
        return lo, hi

    def set_x_zoom(self, lo, hi):
        """Zoom to lo .. hi nm (at least MIN_ZOOM_NM); all of it or more: no zoom."""
        full = self.full_x_range()
        lo, hi = min(lo, hi), max(lo, hi)
        if hi - lo < MIN_ZOOM_NM:
            mid = (lo + hi) / 2
            lo, hi = mid - MIN_ZOOM_NM / 2, mid + MIN_ZOOM_NM / 2
        if hi - lo >= full[1] - full[0]:
            self.x_zoom = None
            return
        if lo < full[0]:                                # slide it back inside, keeping its width
            lo, hi = full[0], full[0] + (hi - lo)
        elif hi > full[1]:
            lo, hi = full[1] - (hi - lo), full[1]
        self.x_zoom = (lo, hi)

    def full_view(self):
        """Double-click: the whole spectrum, y auto-scaled."""
        self.x_zoom = None
        self.set_autoscale(True)

    def nm_at(self, x):
        """The wavelength under screen column x, by the plot as last drawn (or None)."""
        if self.plot_map is None:
            return None
        plot, lo, hi, _, _ = self.plot_map
        return lo + (x - plot.x) / max(1, plot.width - 1) * (hi - lo)

    # --- The y axis (as the canvas's YScale) ------------------------------------------------
    def auto_y_range(self):
        """Fitted to what's shown (the zoomed part, when zoomed): from 0 (or below,
        for negative dark pixels) to a little over its top; None before the first scan."""
        curves = self.plotted()
        if not curves:
            return None
        lo, hi = self.x_range()
        parts = []
        for nm, y in curves:
            inside = (nm >= lo) & (nm <= hi)
            if np.count_nonzero(inside) >= 2:
                parts.append(y[inside])
            elif nm[-1] >= lo and nm[0] <= hi:          # zoomed between two points
                parts.append(np.interp([max(lo, nm[0]), min(hi, nm[-1])], nm, y))
        if not parts:
            return None
        y = np.concatenate(parts)
        low = min(0.0, float(np.min(y)))
        return low, max(float(np.max(y)) * 1.08, low + 1e-9)

    def y_range(self):
        """What the plot shows: the fitted range while auto-scaling, else Y from .. Y to."""
        if self.autoscale:
            return self.auto_y_range() or (0.0, 1.0)
        lo, hi = sorted((float(self.y_min), float(self.y_max)))
        return lo, hi if hi > lo else lo + (abs(lo) * 0.1 or 1.0)

    def set_autoscale(self, on):
        """Off: the axis freezes where it is now (into Y from / Y to)."""
        if not on and self.autoscale:
            self.y_min, self.y_max = (float(f"{v:.4g}") for v in self.y_range())
        self.autoscale = on

    # --- Editing a field (gui_kit types it; these say what the fields are) -----------------
    def field_value(self, key):
        """What a field shows: ours (name, notes, an integration limit, a y limit
        — while auto-scaling, the fitted one), or the device's setting."""
        if key in ("y_min", "y_max"):
            return self.y_range()[0 if key == "y_min" else 1]
        if key in TEXT_FIELDS or key in VIEW_FIELDS:
            return getattr(self, key)
        return self.setting(key)

    def can_edit(self, key):
        return self.status() == "ok" or key in TEXT_FIELDS or key in VIEW_FIELDS

    def edit_text(self, key, value):
        if key in TEXT_FIELDS:
            return value
        if value is None:
            return ""
        return f"{value:.4g}" if key in ("y_min", "y_max") else f"{value:g}"

    def format_value(self, key, value):
        return format_value(key, value)

    def parse_value(self, key, text):
        return parse_value(key, text)

    def apply_value(self, key, value):
        if key in ("y_min", "y_max"):
            self.set_autoscale(False)                   # a typed range means: hold this
            setattr(self, key, value)
        elif key in TEXT_FIELDS or key in VIEW_FIELDS:
            setattr(self, key, value)
        elif self.setting(key) is None or not close_to(self.setting(key), value):
            self.send_setting(key, value)

    # --- Events (gui_kit takes clicks on widgets and typing; these are the plot's) ----------
    def on_event(self, event):
        if event.type == pygame.MOUSEMOTION:
            if self.pan_from is not None and self.plot_map is not None:
                (x0, (lo, hi)), plot = self.pan_from, self.plot_map[0]
                shift = (x0 - event.pos[0]) / max(1, plot.width - 1) * (hi - lo)
                self.set_x_zoom(lo + shift, hi + shift)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            if self.box_from is not None:
                self.finish_box(event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 3:
            self.pan_from = None
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.on_plot(event.pos):
                when, where = self.last_down
                now = time.monotonic()
                if now - when < DOUBLE_CLICK_S and math.dist(where, event.pos) < DRAG_PX:
                    self.full_view()
                    self.last_down = (0.0, (0, 0))
                else:
                    self.box_from, self.last_down = event.pos, (now, event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
            if self.on_plot(event.pos) and self.x_zoom is not None:
                self.pan_from = (event.pos[0], self.x_range())
        elif event.type == pygame.MOUSEWHEEL:
            if self.on_plot(self.mouse) and event.y:
                lo, hi = self.x_range()
                at, k = self.nm_at(self.mouse[0]), ZOOM_STEP ** event.y
                self.set_x_zoom(at - (at - lo) * k, at + (hi - at) * k)

    def on_plot(self, pos):
        return self.plot_map is not None and self.plot_map[0].collidepoint(pos)

    def finish_box(self, pos):
        """A drag on the plot: zoom to the box. Wide but flat: x only (y keeps
        auto-scaling); taller too: y as well (fixed, as typing a Y range)."""
        start, self.box_from = self.box_from, None
        if self.plot_map is None:
            return
        plot, lo, hi, ymin, ymax = self.plot_map
        x0, x1 = sorted(min(max(x, plot.x), plot.right - 1) for x in (start[0], pos[0]))
        y0, y1 = sorted(min(max(y, plot.y), plot.bottom - 1) for y in (start[1], pos[1]))
        if x1 - x0 < DRAG_PX:
            return
        self.set_x_zoom(self.nm_at(x0), self.nm_at(x1))
        if y1 - y0 >= 3 * DRAG_PX:
            to_v = lambda y: ymax - (y - plot.y) / max(1, plot.height - 1) * (ymax - ymin)    # noqa: E731
            self.set_autoscale(False)
            self.y_min, self.y_max = (float(f"{v:.4g}") for v in (to_v(y1), to_v(y0)))

    def on_key(self, event):
        if event.mod & pygame.KMOD_CTRL:
            if event.key == pygame.K_s:
                self.commit_edit()
                self.save()
            return
        if event.key == pygame.K_SPACE:
            self.toggle_live()
        elif event.key == pygame.K_a:
            self.set_autoscale(not self.autoscale)

    # --- Drawing ------------------------------------------------------------------------
    def draw(self, surface, area):
        self.draw_instrument(surface, pygame.Rect(area.x, area.y, area.width - PANEL_W, area.height))
        self.draw_panel(surface, pygame.Rect(area.right - PANEL_W, area.y, PANEL_W, area.height))

    def close(self):
        self.spec.close()

    def status_line(self):
        text, color = (self.d["message"], WARN) if self.d and self.d.get("message") else ("", LABEL)
        saved = self.values().get("saved")
        if saved and os.path.isabs(saved):             # somewhere else: just its name
            saved = os.path.basename(saved)
        return text, color, f"saved  {saved}" if saved else ""

    # The instrument: fiber, body, header, screen.
    def draw_instrument(self, surface, area):
        status = self.status()
        led_color = STATUS_COLORS.get(status, (110, 110, 120))
        port_w = 34
        body = pygame.Rect(area.x + PAD + port_w, area.y + PAD, area.width - 2 * PAD - port_w, area.height - 2 * PAD)
        cy = body.y + round(body.height * 0.42)
        conn = pygame.Rect(body.x - 18, cy - 9, 18, 18)
        pygame.draw.line(surface, shade(SPEC_FIBER, 0.6), (area.x, cy + 2), (conn.x, cy + 2), 7)
        pygame.draw.line(surface, SPEC_FIBER, (area.x, cy), (conn.x, cy), 6)
        pygame.draw.rect(surface, SPEC_BRASS, conn, border_radius=3)
        pygame.draw.rect(surface, shade(SPEC_BRASS, 0.6), conn, width=2, border_radius=3)

        pygame.draw.rect(surface, (12, 12, 16), body.move(0, 4), border_radius=14)
        pygame.draw.rect(surface, SPEC_BODY, body, border_radius=14)
        pygame.draw.rect(surface, shade(SPEC_BODY, 1.6), body, width=2, border_radius=14)
        header_h = 44
        led = (body.right - PAD - 6, body.y + header_h // 2 + 4)
        pygame.draw.circle(surface, shade(led_color, 0.4), led, 11)
        pygame.draw.circle(surface, led_color, led, 6)
        ts = font(22).render("CCS200 spectrometer", True, (200, 204, 218))
        title = ts.get_rect(midleft=(body.x + PAD, led[1]))
        surface.blit(ts, title)
        name = font(15).render(self.spec.device, True, AXIS_TEXT)
        name_rect = name.get_rect(midright=(led[0] - 20, led[1]))
        chip_right = led[0] - 20
        if status == "ok" or self.view is not None or self.comparing():    # the chip first; the name if there's room
            chip_right = self.draw_mode_chip(surface, title.right + 18, led[1], led[0] - 20)
        if name_rect.x > chip_right + 12:
            surface.blit(name, name_rect)

        screen = pygame.Rect(body.x + 12, body.y + header_h + 8, body.width - 24, body.height - header_h - 20)
        pygame.draw.rect(surface, (16, 16, 20), screen.inflate(6, 6), border_radius=10)
        pygame.draw.rect(surface, SPEC_SCREEN, screen, border_radius=8)
        clip = surface.get_clip()
        surface.set_clip(screen)
        try:
            self.draw_screen(surface, screen, status, led_color)
        finally:
            surface.set_clip(clip)

    def mode(self):
        """(text, color, progress 0-1 or None) for the screen's header: what's shown, and why."""
        if self.comparing():
            shown = sum(e.shown for e in self.compare)
            hidden = len(self.compare) - shown
            return f"COMPARE  {shown}" + (f"  ·  {hidden} hidden" if hidden else ""), ACCENT, None
        if self.view is not None:
            return f"FILE  {self.view.readings.get('file', '')}", ACCENT, None
        done, n = self.progress()
        if self.is_acquiring():
            return f"AVERAGING  {done} / {n or int(self.setting('scans') or 1)}", PENDING, (done / n if n else 0.0)
        if self.is_live():
            return "LIVE", SPEC_LIVE, None
        if self.values().get("collected"):
            return f"COLLECTED  ·  {done} scan{'s' if done != 1 else ''} averaged", (90, 200, 110), None
        if n and done:
            return f"STOPPED  ·  {done} of {n} averaged", LABEL, None
        return "STOPPED", LABEL, None

    def draw_mode_chip(self, surface, x, cy, right):
        """Returns where the chip ends (x, if there was no room for it)."""
        text, color, progress = self.mode()
        f = font(14, bold=True)
        ts = f.render(clip_text(text, f, max(20, right - x - 20)), True, color)
        chip = ts.get_rect(midleft=(x + 10, cy)).inflate(20, 10)
        if chip.right > right:
            return x
        pygame.draw.rect(surface, shade(color, 0.22), chip, border_radius=6)
        if progress is not None:                        # an acquire: the chip fills as it goes
            fill = chip.copy()
            fill.width = max(0, round(chip.width * progress))
            pygame.draw.rect(surface, shade(color, 0.45), fill, border_radius=6)
        pygame.draw.rect(surface, shade(color, 0.6), chip, width=1, border_radius=6)
        surface.blit(ts, ts.get_rect(center=chip.center))
        return chip.right

    def draw_screen(self, surface, screen, status, led_color):
        self.plot_map = None
        if status != "ok" and self.view is None and not self.comparing():
            text = STATUS_TEXT.get(status, status)
            if status == "error" and self.d:
                text = self.d.get("message") or text
            f = font(20)
            ts = f.render(clip_text(text, f, screen.width - 40), True,
                          shade(led_color, 0.8) if status in ("error", "missing") else (90, 96, 110))
            surface.blit(ts, ts.get_rect(center=screen.center))
            return
        plot = pygame.Rect(screen.x + 62, screen.y + 18, screen.width - 62 - 22, screen.height - 18 - 52)
        if plot.width < plotting.MIN_PLOT_PX or plot.height < 40:
            return
        data = self.display_data()
        lo, hi = self.x_range()
        ymin, ymax = self.y_range()
        self.plot_map = (plot, lo, hi, ymin, ymax)
        to_x = lambda nm: plot.x + (nm - lo) / (hi - lo) * (plot.width - 1)          # noqa: E731
        to_y = lambda v: plot.y + (ymax - v) / (ymax - ymin) * (plot.height - 1)     # noqa: E731

        # Grid and axes: nm along the bottom (over a rainbow strip), intensity up the left.
        f = font(14)
        x_ticks = plotting.linear_ticks(lo, hi, max(3, plot.width // 80))
        y_ticks = plotting.linear_ticks(ymin, ymax, max(2, plot.height // 60))
        for _, v in x_ticks:
            x = round(to_x(v))
            pygame.draw.line(surface, SPEC_GRID, (x, plot.y), (x, plot.bottom - 1))
        for _, v in y_ticks:
            y_px = round(to_y(v))
            pygame.draw.line(surface, SPEC_GRID, (plot.x, y_px), (plot.right - 1, y_px))
            ts = f.render(plotting.format_tick(v), True, AXIS_TEXT)
            surface.blit(ts, ts.get_rect(midright=(plot.x - 8, y_px)))
        strip = pygame.Rect(plot.x, plot.bottom + 2, plot.width, 8)
        surface.blit(self.rainbow(strip.size, lo, hi), strip.topleft)
        for _, v in x_ticks:
            ts = f.render(plotting.format_tick(v), True, AXIS_TEXT)
            surface.blit(ts, ts.get_rect(midtop=(round(to_x(v)), strip.bottom + 5)))
        unit = f.render("nm", True, AXIS_TEXT)
        surface.blit(unit, unit.get_rect(topright=(plot.right, strip.bottom + 24)))
        notes = (["zoomed  ·  double-click: all"] if self.x_zoom is not None else []) + \
                ([] if self.autoscale else ["y fixed  ·  A: auto-scale"]) + \
                ([f"binned ×{self.bin}"] if self.bin > 1 else [])
        if notes:                                       # under the axis: a scan may run off the top
            ts = f.render("   ·   ".join(notes), True, AXIS_TEXT)
            surface.blit(ts, ts.get_rect(topleft=(plot.x, strip.bottom + 24)))
        if self.comparing():
            self.draw_compare(surface, plot, lo, hi, ymin, ymax, to_x, to_y)
            return

        if data is None:
            ts = font(20).render("press GO LIVE or ACQUIRE", True, (80, 88, 104))
            surface.blit(ts, ts.get_rect(center=plot.center))
            return
        key, nm, y = data

        # The integration range, when one is set: a tint between two lines (the part in view).
        if self.int_lo is not None or self.int_hi is not None:
            a = self.analysis()
            if a is not None and a["range"][1] > lo and a["range"][0] < hi:
                x0, x1 = (round(to_x(min(max(v, lo), hi))) for v in a["range"])
                tint = pygame.Surface((max(1, x1 - x0), plot.height), pygame.SRCALPHA)
                tint.fill((*ACCENT, 26))
                surface.blit(tint, (x0, plot.y))
                for v, xe in zip(a["range"], (x0, x1)):
                    if lo <= v <= hi:
                        pygame.draw.line(surface, shade(ACCENT, 0.8), (xe, plot.y), (xe, plot.bottom - 1))

        bright = self.view is not None or self.is_live() or self.is_acquiring() or self.values().get("collected")
        image = self.curve.get(key, plot, plot, nm, y, (lo, hi), (ymin, ymax),
                               color=SPEC_CURVE if bright else shade(SPEC_CURVE, 0.7), sorted_x=True,
                               fill_colors=self.column_colors(lo, hi, plot.width), fill_alpha=70 if bright else 45)
        surface.blit(image, plot.topleft)

        # The peak of what's in view: a marker and its label; SATURATED in the corner.
        inside = (nm >= lo) & (nm <= hi)
        if inside.any():
            i = int(np.argmax(np.where(inside, y, -np.inf)))
            px, py = to_x(float(nm[i])), to_y(float(y[i]))
            mk = 6
            top = min(max(plot.y + mk, round(py) - mk), plot.bottom - 1)
            pygame.draw.polygon(surface, (255, 236, 160), [(px, top + mk), (px - mk, top - mk), (px + mk, top - mk)])
            ts = f.render(f"{float(nm[i]):.1f} nm", True, (255, 236, 160))
            surface.blit(ts, ts.get_rect(midbottom=(min(max(px, plot.x + 40), plot.right - 40), top - mk - 2)))
        saturated = (self.view.readings.get("saturated") if self.view is not None
                     else self.values().get("saturated"))
        if saturated:
            badge = font(15, bold=True).render("SATURATED", True, (255, 240, 236))
            box = badge.get_rect(topright=(plot.right - 6, plot.y + 6)).inflate(14, 6)
            pygame.draw.rect(surface, SPEC_LIVE, box, border_radius=5)
            surface.blit(badge, badge.get_rect(center=box.center))

        if self.modal is not None:
            return
        if self.box_from is not None:
            self.draw_zoom_box(surface, plot)
        elif plot.collidepoint(self.mouse):
            self.draw_cursor(surface, plot, nm, y, lo, hi, to_x, to_y)

    def draw_cursor(self, surface, plot, nm, y, lo, hi, to_x, to_y):
        """Under the mouse: a line, the curve's point, and its wavelength and intensity."""
        at = self.nm_at(self.mouse[0])
        if not nm[0] <= at <= nm[-1]:
            return
        v = float(np.interp(at, nm, y))
        x, py = round(to_x(at)), round(to_y(v))
        pygame.draw.line(surface, (90, 98, 116), (x, plot.y), (x, plot.bottom - 1))
        if plot.y <= py < plot.bottom:
            pygame.draw.circle(surface, SPEC_SCREEN, (x, py), 5)
            pygame.draw.circle(surface, TITLE, (x, py), 4, width=2)
        ts = font(15).render(f"{at:.2f} nm   " + (f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.4g}"), True, TITLE)
        box = ts.get_rect().inflate(14, 8)
        box.topleft = (x + 10, plot.y + 8)
        if box.right > plot.right - 4:                  # near the right edge: on the line's left
            box.topright = (x - 10, plot.y + 8)
        pygame.draw.rect(surface, (22, 26, 34), box, border_radius=5)
        pygame.draw.rect(surface, (70, 78, 96), box, width=1, border_radius=5)
        surface.blit(ts, ts.get_rect(center=box.center))

    def draw_compare(self, surface, plot, lo, hi, ymin, ymax, to_x, to_y):
        shown = [e for e in self.compare if e.shown]
        if not shown:
            ts = font(20).render("all hidden — click a swatch to show it", True, (80, 88, 104))
            surface.blit(ts, ts.get_rect(center=plot.center))
            return
        if self.int_lo is not None or self.int_hi is not None:      # the integration range, in view
            nms = [e.data(self.bin)[0] for e in shown]
            a = self.int_lo if self.int_lo is not None else min(float(nm[0]) for nm in nms)
            b = self.int_hi if self.int_hi is not None else max(float(nm[-1]) for nm in nms)
            a, b = min(a, b), max(a, b)
            if b > lo and a < hi:
                x0, x1 = (round(to_x(min(max(v, lo), hi))) for v in (a, b))
                tint = pygame.Surface((max(1, x1 - x0), plot.height), pygame.SRCALPHA)
                tint.fill((*ACCENT, 26))
                surface.blit(tint, (x0, plot.y))
                for v, xe in ((a, x0), (b, x1)):
                    if lo <= v <= hi:
                        pygame.draw.line(surface, shade(ACCENT, 0.8), (xe, plot.y), (xe, plot.bottom - 1))
        for e in shown:                                 # the first added on top
            nm, y = e.data(self.bin)
            surface.blit(e.curve.get((e.path, self.bin), plot, plot, nm, y, (lo, hi), (ymin, ymax),
                                     color=e.color, sorted_x=True), plot.topleft)
        if self.modal is not None:
            return
        if self.box_from is not None:
            self.draw_zoom_box(surface, plot)
        elif plot.collidepoint(self.mouse):
            self.draw_compare_cursor(surface, plot, shown, to_x, to_y)

    def draw_compare_cursor(self, surface, plot, shown, to_x, to_y):
        """Under the mouse: a line, each curve's point, and a box of their values there."""
        at = self.nm_at(self.mouse[0])
        x = round(to_x(at))
        pygame.draw.line(surface, (90, 98, 116), (x, plot.y), (x, plot.bottom - 1))
        f = font(15)
        rows = []
        for e in shown:
            nm, y = e.data(self.bin)
            if not nm[0] <= at <= nm[-1]:
                continue
            v = float(np.interp(at, nm, y))
            py = round(to_y(v))
            if plot.y <= py < plot.bottom:
                pygame.draw.circle(surface, SPEC_SCREEN, (x, py), 5)
                pygame.draw.circle(surface, e.color, (x, py), 4, width=2)
            rows.append((e, f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.4g}"))
        name_w = min(170, max([f.size(e.name)[0] for e, _ in rows] + [0]))
        value_w = max([f.size(t)[0] for _, t in rows] + [0])
        head = f.render(f"{at:.2f} nm", True, TITLE)
        box = pygame.Rect(0, 0, max(head.get_width(), 16 + name_w + 14 + value_w) + 16, 26 + 20 * len(rows))
        box.topleft = (x + 10, plot.y + 8)
        if box.right > plot.right - 4:                  # near the right edge: on the line's left
            box.topright = (x - 10, plot.y + 8)
        pygame.draw.rect(surface, (22, 26, 34), box, border_radius=5)
        pygame.draw.rect(surface, (70, 78, 96), box, width=1, border_radius=5)
        surface.blit(head, (box.x + 8, box.y + 5))
        for i, (e, text) in enumerate(rows):
            ry = box.y + 26 + 20 * i
            pygame.draw.rect(surface, e.color, (box.x + 8, ry + 5, 10, 10), border_radius=2)
            surface.blit(f.render(clip_text(e.name, f, name_w), True, LABEL), (box.x + 24, ry))
            ts = f.render(text, True, TITLE)
            surface.blit(ts, ts.get_rect(topright=(box.right - 8, ry)))

    def draw_zoom_box(self, surface, plot):
        """Dragging out a zoom: the box (or the band, when it's flat)."""
        mx, my = self.mouse
        x0, x1 = sorted(min(max(v, plot.x), plot.right - 1) for v in (self.box_from[0], mx))
        y0, y1 = sorted(min(max(v, plot.y), plot.bottom - 1) for v in (self.box_from[1], my))
        if y1 - y0 < 3 * DRAG_PX:
            y0, y1 = plot.y, plot.bottom - 1
        if x1 - x0 >= DRAG_PX:
            box = pygame.Rect(x0, y0, x1 - x0, y1 - y0)
            tint = pygame.Surface(box.size, pygame.SRCALPHA)
            tint.fill((255, 255, 255, 22))
            surface.blit(tint, box.topleft)
            pygame.draw.rect(surface, (200, 206, 220), box, width=1)

    def rainbow(self, size, lo, hi):
        key = (size, lo, hi)
        if self.strip[0] != key:
            s = pygame.Surface(size)
            for j in range(size[0]):
                nm = lo + j / max(1, size[0] - 1) * (hi - lo)
                pygame.draw.line(s, plotting.wavelength_rgb(nm), (j, 0), (j, size[1] - 1))
            self.strip = (key, s)
        return self.strip[1]

    def column_colors(self, lo, hi, width):
        key = (lo, hi, width)
        if self.colors[0] != key:
            nms = lo + np.arange(width) / max(1, width - 1) * (hi - lo)
            self.colors = (key, np.array([shade(plotting.wavelength_rgb(float(v)), 0.8) for v in nms],
                                         dtype=np.uint8).reshape(-1, 3))
        return self.colors[1]

    # The panel: tabs, then the tab's sections.
    def draw_panel(self, surface, panel):
        pygame.draw.rect(surface, PANEL_BG, panel)
        pygame.draw.line(surface, PANEL_BORDER, panel.topleft, panel.bottomleft)
        x, w = panel.x + PAD, panel.width - 2 * PAD
        y = self.tabs(surface, x, panel.y + 12, w, TABS, self.tab, self.set_tab)
        if self.tab == "instrument":
            self.draw_instrument_tab(surface, x, y, w)
        elif self.tab == "data":
            self.draw_data_tab(surface, x, y, w)
        else:
            self.draw_compare_tab(surface, x, y, w)

    def set_tab(self, key):
        self.tab = key

    def draw_instrument_tab(self, surface, x, y, w):
        ok = self.status() == "ok"
        acquiring = ok and self.is_acquiring()
        live = ok and self.is_live()
        go = pygame.Rect(x, y, w, 48)
        self.draw_live_button(surface, go, ok, live)
        y = go.bottom + 8
        self.draw_acquire_button(surface, pygame.Rect(x, y, w, 40), ok, acquiring)
        y += 40 + 16

        y = self.section(surface, "SETTINGS", x, y, w)
        for key, label in FIELDS:
            y = self.field_row(surface, key, label, x, y, w, ok)
        pending = self.sent.get("correction")
        on = (pending[0] if pending else self.setting("correction") or 0) >= 0.5
        y = self.toggle_row(surface, "Amplitude correction", on, pending is not None,
                            lambda: self.send_setting("correction", 0.0 if on else 1.0), x, y, w, ok)
        y += 12

        y = self.section(surface, "DISPLAY", x, y, w)
        y = self.toggle_row(surface, "Auto-scale y", self.autoscale, False,
                            lambda: self.set_autoscale(not self.autoscale), x, y, w, True, hint="A")
        y = self.range_row(surface, "Y range", "y_min", "y_max", x, y, w, ok, dim=self.autoscale)
        y += 12

        y = self.section(surface, "BACKGROUND", x, y, w)
        has_dark = bool(self.values().get("background"))
        y = self.text_row(surface, "Dark", ("subtracted" if has_dark else "none") if ok else "—", x, y, w)
        half = (w - 10) // 2
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Take background…", self.take_background,
                    enabled=ok, size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Clear",
                    lambda: self.act("clear_background"), enabled=ok and has_dark, size=15)
        y += 34 + 20

        y = self.section(surface, "READINGS", x, y, w)
        v = self.values()
        peak = (f"{v['peak']:.4g} at {v['peak_nm']:.1f} nm" if v.get("peak_nm") is not None else "—")
        y = self.text_row(surface, "Peak", peak, x, y, w)
        rate = self.scan_rate()
        self.text_row(surface, "Scans / s", f"{rate:.2g}" if rate else "—", x, y, w)

    def draw_data_tab(self, surface, x, y, w):
        ok = self.status() == "ok"
        half = (w - 10) // 2
        y = self.section(surface, "SPECTRUM", x, y, w)
        if self.view is not None:
            r = self.view.readings
            y = self.text_row(surface, "Showing", r.get("file", "a file"), x, y, w, color=ACCENT)
            taken = []
            if isinstance(r.get("integration_ms"), float):
                taken.append(format_ms(r["integration_ms"]))
            if isinstance(r.get("scans"), float):
                taken.append(f"×{r['scans']:g}")
            if r.get("time"):
                taken.append(str(r["time"])[5:16])
            y = self.text_row(surface, "Taken", "  ".join(taken) or "—", x, y, w)
        else:
            y = self.text_row(surface, "Showing", "the device" if ok else "—", x, y, w)
            done, n = self.progress()
            state = (f"collected ({done} averaged)" if self.values().get("collected")
                     else "live" if self.is_live() else f"averaging {done} / {n}" if self.is_acquiring()
                     else "stopped" if self.latest() is not None else "nothing yet")
            y = self.text_row(surface, "State", state if ok else "—", x, y, w)
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Load…", self.choose_file, size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Back to device",
                    self.back_to_device, enabled=self.view is not None, size=15)
        y += 34 + 20

        y = self.section(surface, "SAVE", x, y, w)
        y = self.text_field_row(surface, "sample", "Name", "spectrum", x, y, w)
        y = self.text_field_row(surface, "notes", "Notes", "—", x, y, w)
        can_save = ok and self.view is None and self.latest() is not None
        self.button(surface, pygame.Rect(x, y + 4, w, 36), "Save spectrum   Ctrl+S", self.save, style="go",
                    enabled=can_save)
        y += 36 + 10
        saved = self.values().get("saved")
        y = self.text_row(surface, "Last saved", os.path.basename(saved) if saved else "—", x, y, w)
        self.button(surface, pygame.Rect(x, y + 2, w, 30), "Open folder", self.open_folder, size=15)
        y += 30 + 18

        y = self.section(surface, "SMOOTHING", x, y, w)
        width_nm = self.bin_nm()
        label = f"{self.bin} px" + (f"  ~ {width_nm:.2g} nm" if width_nm and self.bin > 1 else "")
        y = self.text_row(surface, "Bin", label if self.bin > 1 else "off (1 px)", x, y, w)
        y = self.slider(surface, x, y, w, BINS.index(self.bin) / (len(BINS) - 1), self.set_bin)
        y += 12

        y = self.section(surface, "ANALYSIS", x, y, w)
        y = self.range_row(surface, "Integrate", "int_lo", "int_hi", x, y, w, True)
        a = self.analysis()
        y = self.text_row(surface, "Integral", f"{a['integral']:.5g}  a.u.·nm" if a else "—", x, y, w)
        peak = f"{a['peak']:.4g} at {a['peak_nm']:.1f} nm" if a and "peak" in a else "—"
        self.text_row(surface, "Peak", peak, x, y, w)

    def draw_compare_tab(self, surface, x, y, w):
        half = (w - 10) // 2
        y = self.section(surface, "SPECTRA", x, y, w)
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Add files…", self.choose_compare_files, size=15,
                    enabled=len(self.compare) < MAX_COMPARE)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Clear all", self.clear_compare,
                    enabled=bool(self.compare), size=15)
        y += 34 + 10
        if not self.compare:
            ts = font(15).render("saved spectra to overlay, each its own color", True, LABEL)
            surface.blit(ts, ts.get_rect(midleft=(x, y + ROW_H // 2)))
            y += ROW_H
        for entry in self.compare:
            y = self.compare_row(surface, entry, x, y, w)
        y += 14

        y = self.section(surface, "SMOOTHING", x, y, w)
        width_nm = self.bin_nm()
        label = f"{self.bin} px" + (f"  ~ {width_nm:.2g} nm" if width_nm and self.bin > 1 else "")
        y = self.text_row(surface, "Bin", label if self.bin > 1 else "off (1 px)", x, y, w)
        y = self.slider(surface, x, y, w, BINS.index(self.bin) / (len(BINS) - 1), self.set_bin)
        y += 12

        y = self.section(surface, "DIFFERENCE", x, y, w)
        y = self.range_row(surface, "Integrate", "int_lo", "int_hi", x, y, w, True)
        for which, entry in (("A", self.cmp_a), ("B", self.cmp_b)):
            y = self.text_row(surface, which, entry.name if entry else "— pick one above", x, y, w,
                              color=entry.color if entry else LABEL)
        if self.cmp_a is not None and self.cmp_b is not None:
            diff = self.integral_of(self.cmp_a) - self.integral_of(self.cmp_b)
            text = f"{diff:+.5g}  a.u.·nm"
        else:
            text = "—"
        ls = font(16).render("A - B", True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        vs = font(19, bold=True).render(text, True, TITLE)
        surface.blit(vs, vs.get_rect(midright=(x + w, y + ROW_H // 2)))

    def compare_row(self, surface, entry, x, y, w):
        """[swatch] name   integral  [A][B] [×]"""
        cy = y + ROW_H // 2
        row = pygame.Rect(x - 6, y + 1, w + 12, ROW_H - 2)
        if row.collidepoint(self.mouse):
            pygame.draw.rect(surface, (40, 40, 50), row, border_radius=5)
        swatch = pygame.Rect(x, cy - 8, 16, 16)
        if entry.shown:
            pygame.draw.rect(surface, entry.color, swatch, border_radius=3)
        else:
            pygame.draw.rect(surface, shade(entry.color, 0.6), swatch, width=2, border_radius=3)
        self.hot.append((swatch.inflate(8, 8), lambda: setattr(entry, "shown", not entry.shown)))

        close = pygame.Rect(x + w - 20, cy - 10, 20, 20)
        b_chip = pygame.Rect(close.x - 6 - 22, cy - 10, 22, 20)
        a_chip = b_chip.move(-26, 0)
        for chip, which, picked in ((a_chip, "a", self.cmp_a is entry), (b_chip, "b", self.cmp_b is entry)):
            fill = shade(entry.color, 0.55) if picked else HOVER if chip.collidepoint(self.mouse) else (44, 44, 54)
            pygame.draw.rect(surface, fill, chip, border_radius=4)
            ts = font(14, bold=picked).render(which.upper(), True, TITLE if picked else LABEL)
            surface.blit(ts, ts.get_rect(center=chip.center))
            self.hot.append((chip, lambda which=which: self.set_compare(which, entry)))
        if close.collidepoint(self.mouse):
            pygame.draw.rect(surface, HOVER, close, border_radius=4)
        ts = font(17).render("×", True, LABEL)
        surface.blit(ts, ts.get_rect(center=close.center))
        self.hot.append((close, lambda: self.remove_compare(entry)))

        f = font(15)
        value = f.render(f"{self.integral_of(entry):.4g}", True, VALUE if entry.shown else LABEL)
        value_rect = value.get_rect(midright=(a_chip.x - 10, cy))
        surface.blit(value, value_rect)
        name = f.render(clip_text(entry.name, f, value_rect.x - swatch.right - 18), True,
                        VALUE if entry.shown else LABEL)
        surface.blit(name, name.get_rect(midleft=(swatch.right + 8, cy)))
        return y + ROW_H

    def draw_live_button(self, surface, rect, ok, live):
        """GO LIVE (dark) / LIVE (red, a pulsing dot); an amber ring while a click waits for the device."""
        fill = SPEC_LIVE if live else (52, 56, 68) if ok else (34, 36, 44)
        if ok and rect.collidepoint(self.mouse):
            fill = shade(fill, 1.2)
        pygame.draw.rect(surface, fill, rect, border_radius=10)
        pygame.draw.rect(surface, (8, 8, 10), rect, width=2, border_radius=10)
        if self.pending is not None and self.pending[0] == "live":
            pygame.draw.rect(surface, PENDING, rect.inflate(4, 4), width=2, border_radius=11)
        ts = font(22, bold=True).render("LIVE" if live else "GO LIVE", True,
                                        (250, 240, 236) if live else (180, 186, 200) if ok else (90, 92, 104))
        dot_r = 6
        total = ts.get_width() + (3 * dot_r if live else 0)
        tx = rect.centerx - total // 2
        if live:
            glow = 0.6 + 0.4 * math.sin(time.monotonic() * 6)
            pygame.draw.circle(surface, shade((255, 240, 240), glow), (tx + dot_r, rect.centery), dot_r)
            tx += 3 * dot_r
        surface.blit(ts, ts.get_rect(midleft=(tx, rect.centery)))
        hint = font(13).render("space", True, shade(fill, 1.8))
        surface.blit(hint, hint.get_rect(midright=(rect.right - 12, rect.centery)))
        if ok:
            self.hot.append((rect, self.toggle_live))

    def draw_acquire_button(self, surface, rect, ok, acquiring):
        """ACQUIRE ×N (green); while averaging, a bar filling with the exposures
        done (click: stop, keeping what's averaged so far)."""
        n = int(self.setting("scans") or 1)
        if acquiring:
            done, total = self.progress()
            total = total or n
            pygame.draw.rect(surface, (40, 44, 40), rect, border_radius=8)
            fill = rect.copy()
            fill.width = round(rect.width * min(1.0, done / max(1, total)))
            if fill.width:
                pygame.draw.rect(surface, GO, fill, border_radius=8)
            label, color = f"AVERAGING  {done} / {total}   ·   stop", (240, 240, 240)
        else:
            base = GO if ok else BUTTONS["off"][0]
            if ok and rect.collidepoint(self.mouse):
                base = shade(base, 1.15)
            pygame.draw.rect(surface, base, rect, border_radius=8)
            label = f"ACQUIRE  ×{n}" if n > 1 else "ACQUIRE  (1 scan)"
            color = (240, 240, 240) if ok else (120, 120, 130)
        if self.pending is not None and self.pending[0] == "acquiring":
            pygame.draw.rect(surface, PENDING, rect.inflate(4, 4), width=2, border_radius=9)
        ts = font(18, bold=True).render(label, True, color)
        surface.blit(ts, ts.get_rect(center=rect.center))
        if ok:
            self.hot.append((rect, self.toggle_acquire))


class Entry:
    """One spectrum on the Compare tab: the file's, its color, shown or not."""

    def __init__(self, spec, path, color):
        self.spec, self.path, self.color = spec, path, color
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.shown = True
        self.curve = plotting.CurveImage()
        self._binned = (None, None)                     # (bin, (nm, y))

    def data(self, n):
        """(nm, y) binned by n pixels."""
        if self._binned[0] != n:
            self._binned = (n, bin_spectrum(self.spec.nm, self.spec.y, n))
        return self._binned[1]


def main():
    parser = argparse.ArgumentParser(description="A window for the CCS200 spectrometer.")
    parser.add_argument("--device", default=DEVICE, help=f"its name on the instrument server (default {DEVICE})")
    App(parser.parse_args().device).run()


if __name__ == "__main__":
    main()
