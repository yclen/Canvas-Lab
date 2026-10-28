"""spectrometer_gui.py — a window for the CCS200 spectrometer, in the canvas's look.

    python spectrometer_gui.py                      # the device called "spectrometer"
    python spectrometer_gui.py --device spec2

It talks to the instrument server through spectrometer_client.py (starting the
server if it isn't running), so it works alongside the canvas: both show the
same device, and a setting changed in one shows in the other.

The window: the spectrum on the instrument's screen (left) and a panel of
controls (right), styled after the canvas's Spectrometer object and inspector,
in two tabs. The screen's header says what's shown: LIVE, AVERAGING 3 / 5,
COLLECTED, STOPPED, or a FILE.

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
from spectrometer_client import (DEVICE, Spectrometer, SpectrometerError, bin_spectrum, close_to,  # noqa: E402
                                 integrate, load_spectrum, spectra_dir)

# ---- Look: the canvas's Spectrometer object (things.py) and inspector (canvas.py) -------
BG = (25, 25, 30)
SPEC_BODY = (36, 38, 46)
SPEC_SCREEN = (7, 9, 13)
SPEC_GRID = (28, 34, 46)
SPEC_CURVE = (150, 230, 255)
SPEC_LIVE = (235, 70, 60)
SPEC_FIBER = (240, 150, 40)
SPEC_BRASS = (196, 162, 92)
PANEL_BG = (34, 34, 42)
PANEL_BORDER = (70, 70, 84)
TITLE = (235, 235, 240)
LABEL = (150, 150, 165)
VALUE = (228, 228, 234)
SECTION = (128, 128, 146)
DIVIDER = (54, 54, 66)
HOVER = (58, 58, 72)
ACCENT = (120, 175, 255)
WARN = (240, 150, 90)
PENDING = (240, 190, 60)            # a value sent, not yet applied (the canvas's pending ring)
GO = (60, 130, 70)
AXIS_TEXT = (100, 106, 120)
BUTTONS = {"plain": ((70, 70, 88), TITLE), "go": (GO, (240, 240, 240)),
           "stop": ((170, 48, 48), (250, 240, 240)), "off": ((55, 55, 64), (120, 120, 130))}
STATUS_COLORS = {"ok": (90, 200, 110), "starting": (240, 190, 60), "error": (235, 80, 70),
                 "missing": (235, 80, 70), "offline": (110, 110, 120)}
STATUS_TEXT = {"ok": "ready", "starting": "starting…", "error": "error", "missing": "not on the server",
               "offline": "connecting to the instrument server…"}
FONT = "bahnschrift"
ICON = os.path.join(HERE, "assets", "spectrometer.png")

WINDOW = (1280, 760)
MIN_WINDOW = (860, 720)             # the panel's rows all fit
PANEL_W = 320
STATUS_H = 30
PAD = 16
ROW_H = 31
FPS = 60
PENDING_SECONDS = 2.0               # longest a clicked button shows where it was asked to go
NOTE_SECONDS = 6.0                  # how long a note of ours stays in the status bar
RATE_WINDOW_S = 5.0                 # scans/s is counted over this long
MIN_ZOOM_NM = 0.5                   # the narrowest zoom
ZOOM_STEP = 0.8                     # one wheel notch: this much of the range shown
DRAG_PX = 6                         # a drag shorter than this is a click
DOUBLE_CLICK_S = 0.4
BINS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64]    # the Bin slider's stops (pixels)
TABS = [("instrument", "Instrument"), ("data", "Data")]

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
TEXT_FIELDS = ("sample", "notes")    # typed as text; the rest are numbers
VIEW_FIELDS = ("y_min", "y_max", "int_lo", "int_hi")    # the window's own, not the device's

_fonts = {}


def font(size, bold=False):
    key = (size, bold)
    if key not in _fonts:
        _fonts[key] = pygame.font.SysFont(FONT, size, bold=bold)
    return _fonts[key]


def shade(color, factor):
    return tuple(max(0, min(255, int(c * factor))) for c in color)


def clip_text(text, f, max_width):
    if f.size(text)[0] <= max_width:
        return text
    while text and f.size(text + "…")[0] > max_width:
        text = text[:-1]
    return text + "…"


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


class App:
    def __init__(self, device=DEVICE, size=WINDOW, spec=None):
        if os.name == "nt":                             # its own taskbar button and icon, not python's
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Yaakov.SpectrometerApp")
            except (AttributeError, OSError):
                pass
        pygame.init()
        pygame.key.set_repeat(400, 35)
        try:
            pygame.display.set_icon(pygame.image.load(ICON))
        except (pygame.error, FileNotFoundError):
            pass
        self.screen = pygame.display.set_mode(size, pygame.RESIZABLE)
        pygame.display.set_caption(f"Spectrometer — {device}")
        self.clock = pygame.time.Clock()
        self.spec = (spec or Spectrometer(device)).start()
        self.running = True
        self.mouse = (-1, -1)
        self.hot = []                   # [(rect, callback)] drawn this frame: what a click can hit
        self.tab = "instrument"
        self.editing = None             # the field being typed into, and its text
        self.text = ""
        self.fresh = False              # the text is as it was (shown selected): typing replaces it
        self.sent = {}                  # setting -> (value sent, when, the device's message then):
                                        # amber until the device has it (or refuses it)
        self.pending = None             # ("live" | "acquiring", wanted, when) after a click, until the
                                        # device confirms
        self.modal = None               # (title, text, ok label, on ok) — a question over everything
        self.note = None                # (text, color, when): ours, shown in the status bar
        self.rates = []                 # [(when, scan seq)] for scans/s
        self.autoscale = True           # y fits each scan; off: y_min .. y_max (as the canvas object)
        self.y_min, self.y_max = 0.0, 1.0
        self.view = None                # a Spectrum loaded from a file, shown instead of the device's
        self.sample, self.notes = "", ""
        self.bin = 1                    # pixels per point on screen (BINS)
        self.int_lo = self.int_hi = None    # the integral's range in nm (None: that end of the spectrum)
        self.dragging = None            # the slider being dragged ("bin")
        self.bin_track = None           # its track on screen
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

    def say(self, text, color=VALUE):
        self.note = (text, color, time.monotonic())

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
        self.modal = ("Take a background?",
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

    def bin_nm(self):
        """The width of one bin in nm (the shown spectrum's mean pixel spacing x the bin)."""
        _, s = self.shown()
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

    def set_bin_from_x(self, x):
        track = self.bin_track
        if track is None:
            return
        t = min(1.0, max(0.0, (x - track.x) / max(1, track.width)))
        self.bin = BINS[round(t * (len(BINS) - 1))]

    # --- The x axis: the whole spectrum, or zoomed into part of it --------------------------
    def full_x_range(self):
        """The shown spectrum's whole range in nm (before a scan: the device's window)."""
        data = self.display_data()
        if data is not None:
            lo, hi = float(data[1][0]), float(data[1][-1])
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
        data = self.display_data()
        if data is None:
            return None
        _, nm, y = data
        lo, hi = self.x_range()
        inside = (nm >= lo) & (nm <= hi)
        y = y[inside] if np.count_nonzero(inside) >= 2 else np.interp([lo, hi], nm, y)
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

    # --- Editing a field ----------------------------------------------------------------
    def field_value(self, key):
        """What a field shows: ours (name, notes, an integration limit, a y limit
        — while auto-scaling, the fitted one), or the device's setting."""
        if key in ("y_min", "y_max"):
            return self.y_range()[0 if key == "y_min" else 1]
        if key in TEXT_FIELDS or key in VIEW_FIELDS:
            return getattr(self, key)
        return self.setting(key)

    def start_edit(self, key):
        self.commit_edit()
        if self.status() != "ok" and key not in TEXT_FIELDS and key not in VIEW_FIELDS:
            return
        self.editing, self.fresh = key, True
        value = self.field_value(key)
        if key in TEXT_FIELDS:
            self.text = value
        elif value is None:
            self.text = ""
        else:
            self.text = f"{value:.4g}" if key in ("y_min", "y_max") else f"{value:g}"

    def commit_edit(self, advance=False):
        key, self.editing = self.editing, None
        if key is None:
            return
        try:
            value = parse_value(key, self.text)
        except ValueError:
            self.say(f"{LABELS[key]}: {self.text!r} isn't a number", WARN)
            return
        if key in ("y_min", "y_max"):
            self.set_autoscale(False)                   # a typed range means: hold this
            setattr(self, key, value)
        elif key in TEXT_FIELDS or key in VIEW_FIELDS:
            setattr(self, key, value)
        elif self.setting(key) is None or not close_to(self.setting(key), value):
            self.send_setting(key, value)
        if advance:
            order = next(o for o in EDIT_ORDERS if key in o)
            self.start_edit(order[(order.index(key) + 1) % len(order)])

    # --- Events -------------------------------------------------------------------------
    def handle(self, event):
        if event.type == pygame.QUIT:
            self.running = False
        elif event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
            if self.dragging == "bin":
                self.set_bin_from_x(event.pos[0])
            if self.pan_from is not None and self.plot_map is not None:
                (x0, (lo, hi)), plot = self.pan_from, self.plot_map[0]
                shift = (x0 - event.pos[0]) / max(1, plot.width - 1) * (hi - lo)
                self.set_x_zoom(lo + shift, hi + shift)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.dragging = None
            if self.box_from is not None:
                self.finish_box(event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 3:
            self.pan_from = None
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.mouse = event.pos
            for rect, callback in reversed(self.hot):
                if rect.collidepoint(event.pos):
                    callback()
                    return
            if self.modal is None:
                self.commit_edit()                      # a click anywhere else: keep what was typed
                if self.on_plot(event.pos):
                    when, where = self.last_down
                    now = time.monotonic()
                    if now - when < DOUBLE_CLICK_S and math.dist(where, event.pos) < DRAG_PX:
                        self.full_view()
                        self.last_down = (0.0, (0, 0))
                    else:
                        self.box_from, self.last_down = event.pos, (now, event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
            if self.modal is None and self.on_plot(event.pos) and self.x_zoom is not None:
                self.pan_from = (event.pos[0], self.x_range())
        elif event.type == pygame.WINDOWLEAVE:
            self.mouse = (-1, -1)                       # no cursor readout left behind
        elif event.type == pygame.MOUSEWHEEL:
            if self.modal is None and self.on_plot(self.mouse) and event.y:
                lo, hi = self.x_range()
                at, k = self.nm_at(self.mouse[0]), ZOOM_STEP ** event.y
                self.set_x_zoom(at - (at - lo) * k, at + (hi - at) * k)
        elif event.type == pygame.TEXTINPUT and self.editing:
            self.text = event.text if self.fresh else self.text + event.text
            self.fresh = False
        elif event.type == pygame.KEYDOWN:
            self.on_key(event)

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
        ctrl = event.mod & pygame.KMOD_CTRL
        if self.modal is not None:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                on_ok, self.modal = self.modal[3], None
                on_ok()
            elif event.key == pygame.K_ESCAPE:
                self.modal = None
            return
        if ctrl and event.key == pygame.K_s:
            self.commit_edit()
            self.save()
            return
        if self.editing:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.commit_edit()
            elif event.key == pygame.K_TAB:
                self.commit_edit(advance=True)
            elif event.key == pygame.K_ESCAPE:
                self.editing = None
            elif event.key == pygame.K_BACKSPACE:
                self.text = "" if self.fresh else self.text[:-1]
                self.fresh = False
            elif event.key in (pygame.K_END, pygame.K_RIGHT, pygame.K_LEFT, pygame.K_HOME):
                self.fresh = False                      # keep the text, add to it
            return
        if event.key == pygame.K_SPACE:
            self.toggle_live()
        elif event.key == pygame.K_a:
            self.set_autoscale(not self.autoscale)

    # --- Drawing ------------------------------------------------------------------------
    def frame(self):
        for event in pygame.event.get():
            self.handle(event)
        self.update()
        surface = self.screen
        w, h = surface.get_size()
        if w < MIN_WINDOW[0] or h < MIN_WINDOW[1]:
            self.screen = surface = pygame.display.set_mode((max(w, MIN_WINDOW[0]), max(h, MIN_WINDOW[1])),
                                                            pygame.RESIZABLE)
            w, h = surface.get_size()
        self.hot = []
        surface.fill(BG)
        self.draw_instrument(surface, pygame.Rect(0, 0, w - PANEL_W, h - STATUS_H))
        self.draw_panel(surface, pygame.Rect(w - PANEL_W, 0, PANEL_W, h - STATUS_H))
        self.draw_status_bar(surface, pygame.Rect(0, h - STATUS_H, w, STATUS_H))
        if self.modal is not None:
            self.hot = []                               # only the question can be clicked
            self.draw_modal(surface)
        pygame.display.flip()
        self.clock.tick(FPS)

    def run(self):
        try:
            while self.running:
                self.frame()
        finally:
            self.spec.close()
            pygame.quit()

    def button(self, surface, rect, label, callback, style="plain", enabled=True, size=17):
        fill, text = BUTTONS[style if enabled else "off"]
        if enabled and rect.collidepoint(self.mouse):
            fill = tuple(min(255, c + 14) for c in fill)
        pygame.draw.rect(surface, fill, rect, border_radius=6)
        f = font(size)
        ts = f.render(clip_text(label, f, rect.width - 12), True, text)
        surface.blit(ts, ts.get_rect(center=rect.center))
        if enabled:
            self.hot.append((rect, callback))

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
        if status == "ok" or self.view is not None:     # the chip first; the device's name if there's room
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
        if status != "ok" and self.view is None:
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
        mx, my = self.mouse
        if self.box_from is not None:                   # dragging out a zoom: the box (or the band)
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
        elif plot.collidepoint(mx, my):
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
        y = self.draw_tabs(surface, x, panel.y + 12, w)
        if self.tab == "instrument":
            self.draw_instrument_tab(surface, x, y, w)
        else:
            self.draw_data_tab(surface, x, y, w)

    def draw_tabs(self, surface, x, y, w):
        tab_w = w // len(TABS)
        for i, (key, label) in enumerate(TABS):
            rect = pygame.Rect(x + i * tab_w, y, tab_w, 34)
            selected = self.tab == key
            if not selected and rect.collidepoint(self.mouse):
                pygame.draw.rect(surface, HOVER, rect, border_radius=6)
            ts = font(17, bold=selected).render(label, True, TITLE if selected else LABEL)
            surface.blit(ts, ts.get_rect(center=rect.center))
            if selected:
                pygame.draw.line(surface, ACCENT, (rect.x + 10, rect.bottom - 2), (rect.right - 10, rect.bottom - 2), 3)
            self.hot.append((rect, lambda key=key: self.set_tab(key)))
        pygame.draw.line(surface, DIVIDER, (x, y + 34), (x + w, y + 34))
        return y + 34 + 14

    def set_tab(self, key):
        self.commit_edit()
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
        y = self.slider(surface, x, y, w)
        y += 12

        y = self.section(surface, "ANALYSIS", x, y, w)
        y = self.range_row(surface, "Integrate", "int_lo", "int_hi", x, y, w, True)
        a = self.analysis()
        y = self.text_row(surface, "Integral", f"{a['integral']:.5g}  a.u.·nm" if a else "—", x, y, w)
        peak = f"{a['peak']:.4g} at {a['peak_nm']:.1f} nm" if a and "peak" in a else "—"
        self.text_row(surface, "Peak", peak, x, y, w)

    def slider(self, surface, x, y, w):
        track = pygame.Rect(x + 8, y + 10, w - 16, 6)
        self.bin_track = track
        t = BINS.index(self.bin) / (len(BINS) - 1)
        knob = (track.x + round(t * track.width), track.centery)
        pygame.draw.rect(surface, (55, 55, 66), track, border_radius=3)
        pygame.draw.rect(surface, ACCENT, (track.x, track.y, knob[0] - track.x, track.height), border_radius=3)
        hot = track.inflate(16, 22)
        r = 10 if (hot.collidepoint(self.mouse) or self.dragging == "bin") else 9
        pygame.draw.circle(surface, (230, 230, 236), knob, r)

        def grab():
            self.dragging = "bin"
            self.set_bin_from_x(self.mouse[0])
        self.hot.append((hot, grab))
        return y + 26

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

    def section(self, surface, title, x, y, w):
        ts = font(13, bold=True).render(title, True, SECTION)
        surface.blit(ts, (x, y))
        pygame.draw.line(surface, DIVIDER, (x + ts.get_width() + 10, y + ts.get_height() // 2),
                         (x + w, y + ts.get_height() // 2))
        return y + ts.get_height() + 6

    def text_row(self, surface, label, value, x, y, w, color=VALUE):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        f = font(16)
        vs = f.render(clip_text(value, f, w - ls.get_width() - 16), True, color)
        surface.blit(vs, vs.get_rect(midright=(x + w, y + ROW_H // 2)))
        return y + ROW_H

    def field_row(self, surface, key, label, x, y, w, ok):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        self.value_box(surface, key, pygame.Rect(x + w - 130, y + 3, 130, ROW_H - 6), ok)
        return y + ROW_H

    def text_field_row(self, surface, key, label, placeholder, x, y, w):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        box = pygame.Rect(x + 70, y + 3, w - 70, ROW_H - 6)
        self.value_box(surface, key, box, True, placeholder=placeholder, align="left")
        return y + ROW_H

    def range_row(self, surface, label, low_key, high_key, x, y, w, ok, dim=False):
        """low – high: two values to type (Y range: while auto-scaling, the fitted range, dimmed)."""
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        box_w = 84
        high = pygame.Rect(x + w - box_w, y + 3, box_w, ROW_H - 6)
        low = high.move(-box_w - 18, 0)
        self.value_box(surface, low_key, low, ok, dim=dim or self.field_value(low_key) is None)
        dash = font(16).render("–", True, LABEL)
        surface.blit(dash, dash.get_rect(center=((low.right + high.x) // 2, low.centery)))
        self.value_box(surface, high_key, high, ok, dim=dim or self.field_value(high_key) is None)
        return y + ROW_H

    def value_box(self, surface, key, box, ok, dim=False, placeholder="", align="right"):
        """A value to click and type into: the text being typed, or the value
        (amber while it's on its way to the device)."""
        f = font(17 if align == "right" else 16)
        clip = surface.get_clip()
        if self.editing == key:
            pygame.draw.rect(surface, (24, 24, 30), box, border_radius=5)
            pygame.draw.rect(surface, ACCENT, box, width=2, border_radius=5)
            ts = f.render(self.text, True, TITLE)
            surface.set_clip(box.inflate(-6, 0))
            if align == "right" or ts.get_width() > box.width - 20:
                text_rect = ts.get_rect(midright=(box.right - 12, box.centery))
            else:
                text_rect = ts.get_rect(midleft=(box.x + 8, box.centery))
            if self.fresh and self.text:                # selected: typing replaces it
                pygame.draw.rect(surface, shade(ACCENT, 0.45), text_rect.inflate(4, 2), border_radius=3)
            surface.blit(ts, text_rect)
            surface.set_clip(clip)
            if int(time.monotonic() * 2) % 2 == 0:
                cx = text_rect.right + 2
                pygame.draw.line(surface, TITLE, (cx, box.y + 6), (cx, box.bottom - 7), 2)
        else:
            if ok and box.collidepoint(self.mouse):
                pygame.draw.rect(surface, HOVER, box, border_radius=5)
            elif align == "left":
                pygame.draw.rect(surface, (44, 44, 54), box, border_radius=5)
            pending = self.sent.get(key)
            value = pending[0] if pending else self.field_value(key)
            text = format_value(key, value) if ok else "—"
            color = PENDING if pending else LABEL if dim else VALUE
            if not text and placeholder:
                text, color = placeholder, (95, 95, 110)
            ts = f.render(clip_text(text, f, box.width - 16), True, color)
            if align == "right":
                surface.blit(ts, ts.get_rect(midright=(box.right - 8, box.centery)))
            else:
                surface.blit(ts, ts.get_rect(midleft=(box.x + 8, box.centery)))
            if ok:
                self.hot.append((box, lambda: self.start_edit(key)))

    def toggle_row(self, surface, label, on, pending, callback, x, y, w, ok, hint=""):
        ls = font(16).render(label, True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        track = pygame.Rect(x + w - 46, y + ROW_H // 2 - 11, 46, 22)
        if hint:                                        # its key, faintly
            hs = font(13).render(hint, True, SECTION)
            surface.blit(hs, hs.get_rect(midright=(track.x - 10, track.centery)))
        color = GO if on and ok else (70, 70, 88) if ok else (55, 55, 64)
        if pending:
            color = shade(PENDING, 0.7)
        pygame.draw.rect(surface, color, track, border_radius=11)
        knob_x = track.right - 11 if on else track.x + 11
        pygame.draw.circle(surface, (230, 230, 236) if ok else (120, 120, 130), (knob_x, track.centery), 8)
        if ok:
            self.hot.append((track.inflate(8, 8), callback))
        return y + ROW_H

    def draw_status_bar(self, surface, bar):
        pygame.draw.rect(surface, (30, 30, 37), bar)
        pygame.draw.line(surface, DIVIDER, bar.topleft, bar.topright)
        f = font(15)
        text, color = "", LABEL
        if self.note and time.monotonic() - self.note[2] < NOTE_SECONDS:
            text, color = self.note[0], self.note[1]
        elif self.d and self.d.get("message"):
            text, color = self.d["message"], WARN
        saved = self.values().get("saved")
        if saved and os.path.isabs(saved):             # somewhere else: just its name
            saved = os.path.basename(saved)
        right = f.render(clip_text(f"saved  {saved}", f, bar.width // 2), True, LABEL) if saved else None
        room = bar.width - 2 * PAD - (right.get_width() + 24 if right else 0)
        if text:
            ts = f.render(clip_text(text, f, room), True, color)
            surface.blit(ts, ts.get_rect(midleft=(bar.x + PAD, bar.centery)))
        if right:
            surface.blit(right, right.get_rect(midright=(bar.right - PAD, bar.centery)))

    def draw_modal(self, surface):
        title, text, ok_label, on_ok = self.modal
        shade_layer = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        shade_layer.fill((0, 0, 0, 140))
        surface.blit(shade_layer, (0, 0))
        box = pygame.Rect(0, 0, 440, 190)
        box.center = surface.get_rect().center
        pygame.draw.rect(surface, PANEL_BG, box, border_radius=10)
        pygame.draw.rect(surface, PANEL_BORDER, box, width=1, border_radius=10)
        ts = font(20).render(title, True, TITLE)
        surface.blit(ts, (box.x + 20, box.y + 18))
        f, line, y = font(16), "", box.y + 56
        for word in text.split():                               # wrap the text
            if f.size(f"{line} {word}".strip())[0] > box.width - 40:
                surface.blit(f.render(line, True, LABEL), (box.x + 20, y))
                line, y = word, y + 22
            else:
                line = f"{line} {word}".strip()
        surface.blit(f.render(line, True, LABEL), (box.x + 20, y))

        def ok():
            self.modal = None
            on_ok()

        def cancel():
            self.modal = None
        self.button(surface, pygame.Rect(box.right - 250, box.bottom - 52, 110, 36), "Cancel", cancel)
        self.button(surface, pygame.Rect(box.right - 130, box.bottom - 52, 110, 36), ok_label, ok, style="go")


def main():
    parser = argparse.ArgumentParser(description="A window for the CCS200 spectrometer.")
    parser.add_argument("--device", default=DEVICE, help=f"its name on the instrument server (default {DEVICE})")
    App(parser.parse_args().device).run()


if __name__ == "__main__":
    main()
