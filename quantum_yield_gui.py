"""quantum_yield_gui.py — the Quantum Yield window: an emission spectrum and the detector's
spectral response, from files, and from those and the numbers typed in, the quantum yield.

    python quantum_yield_gui.py
    python quantum_yield_gui.py --emission <spectrum .csv> --response <spectral_response_quick .csv>

No devices: it only reads files other tools wrote (quantum_yield.py says which,
and how they're read), so it needs neither the bench nor the instrument server.
Opened from the canvas by the Quantum Yield app object, or on its own.

Three tabs, each a plot on the instrument's screen with its own panel:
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
MEASUREMENT
  Detector     Count rate and Dark (counts/s; "1.2M", "850k" work): C measured
               is the difference.
  Absorbed     Absorbed power ("2.1 mW", "350 µW", "1e-3 W"; a bare number is
               mW) and the Excitation wavelength: N absorbed = P λ / hc.
  Quantum yield
               N emitted = C x ∫P·λ / ∫P·λ·η over From to the cutoff
               (quantum_yield.py, THE MEASUREMENT), the mean response η̄, and
               QY = N emitted / N absorbed (also on the header chip). A warning
               says how much of the integrated emission lies where η wasn't
               measured (it's held at the nearest measured value there).
  The screen: the emission as photons (P·λ) and η, each normalized to its
  peak, the range integrated tinted.
The plots: drag a band / box to zoom, the wheel zooms, right-drag pans,
double-click shows it all; the mouse reads off the nearest point.
Settings, and the files last loaded, are kept for next time
(saves/quantum_yield_settings.json).
"""

import argparse
import json
import math
import os
import sys
from datetime import date

import numpy as np
import pygame

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from gui_kit import (ACCENT, AXIS_TEXT, BODY, CURVE, GOOD, LABEL, PAD, PANEL_BG, PANEL_BORDER, PANEL_W,  # noqa: E402
                     SCREEN, TITLE, WARN, BaseApp, Plot, Series, clip_text, font, format_si, shade)
from quantum_yield import (EMISSION_FROM_NM, RESPONSE_DIR, RESPONSE_KINDS, QYError,  # noqa: E402
                           absorbed_photon_rate, emission_integral, emitted_photon_rate, load_emission,
                           load_response, spectra_dir)
from spectrometer_client import bin_spectrum  # noqa: E402

ICON = os.path.join(HERE, "assets", "quantum_yield.png")
SETTINGS_FILE = os.path.join(HERE, "saves", "quantum_yield_settings.json")
EMISSION_COLOR = CURVE
RESPONSE_COLOR = (255, 196, 90)
CUTOFF_COLOR = (255, 236, 160)

TABS = [("emission", "Emission spectrum"), ("response", "Detector response"), ("measurement", "Measurement")]
BINS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64]    # the Bin slider's stops (pixels)
CUTOFF_STEP_NM = 0.5                # ← / →; with Shift, ×10
LABELS = {"from_nm": "From", "cutoff_nm": "Cutoff", "counts_cps": "Count rate", "dark_cps": "Dark",
          "abs_power_W": "Absorbed power", "exc_nm": "Excitation"}
RATE_FIELDS = ("counts_cps", "dark_cps")       # count rates, typed: "1.2e6", "1.2M", "850k"
NM_FIELDS = ("from_nm", "cutoff_nm", "exc_nm")
POWER_UNITS = {"nw": 1e-9, "uw": 1e-6, "µw": 1e-6, "mw": 1e-3, "w": 1.0}    # a bare number is mW
DEFAULTS = {"tab": "emission", "from_nm": EMISSION_FROM_NM, "cutoff_nm": None, "bin": 1,
            "response_kind": "response_per_photon", "response_log": False,
            "emission_path": "", "response_path": "", "counts_cps": None, "dark_cps": 0.0,
            "abs_power_W": None, "exc_nm": None}


def format_nm(v):
    return "—" if v is None else f"{v:.1f} nm"


class App(BaseApp):
    TITLE = "Quantum Yield"
    APP_ID = "Yaakov.QuantumYieldApp"
    ICON = ICON
    MIN_WINDOW = (900, 720)
    LABELS = LABELS
    EDIT_ORDERS = [["from_nm", "cutoff_nm"], ["counts_cps", "dark_cps", "abs_power_W", "exc_nm"]]

    def __init__(self, emission=None, response=None, size=None):
        super().__init__(size=size)
        self.settings = self.load_settings()
        self.tab = self.settings["tab"] if self.settings["tab"] in dict(TABS) else "emission"
        self.emission = None            # spectrometer_client.Spectrum, sorted by nm
        self.response = None            # quantum_yield.Response
        self.binned = (None, None)      # (key, (nm, y)): the emission as drawn
        self.plots = {
            "emission": Plot("wavelength (nm)", "intensity (a.u.)",
                             x_fmt=lambda v: f"{v:.1f} nm", y_fmt=lambda v: f"{v:.4g}"),
            "response": Plot("wavelength (nm)", "", x_fmt=lambda v: f"{v:.1f} nm"),
            "measurement": Plot("wavelength (nm)", "each normalized to its peak",
                                x_fmt=lambda v: f"{v:.1f} nm", y_fmt=lambda v: f"{v:.3f}"),
        }
        self.plots["response"].set_log(y_log=self.settings["response_log"])
        for path, load in ((emission or self.settings["emission_path"], self.load_emission_file),
                           (response or self.settings["response_path"], self.load_response_file)):
            if path and os.path.exists(path):
                load(path, quiet=not (emission or response))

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
        for key in NM_FIELDS + RATE_FIELDS + ("abs_power_W",):
            if not isinstance(s[key], (int, float)) or not math.isfinite(s[key]):
                s[key] = DEFAULTS[key]
        return s

    def save_settings(self):
        self.settings["tab"] = self.tab
        try:
            os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except OSError as e:
            self.say(f"couldn't keep the settings: {e}", WARN)

    # --- Fields (gui_kit types them) ------------------------------------------------------
    def field_value(self, key):
        return self.settings[key]

    def format_value(self, key, value):
        if key == "cutoff_nm":
            return "none (the end)" if value is None else format_nm(value)
        if key == "from_nm":
            return "the start" if value is None else format_nm(value)
        if key == "exc_nm":
            return format_nm(value)
        if key in RATE_FIELDS:
            return "—" if value is None else f"{value:,.0f} /s"
        if key == "abs_power_W":
            return format_si(value, "W")
        return super().format_value(key, value)

    def edit_text(self, key, value):
        if key in RATE_FIELDS and value is not None:
            return f"{value:.10g}"
        if key == "abs_power_W" and value is not None:
            return f"{value * 1e3:.6g} mW"
        return super().edit_text(key, value)

    def parse_value(self, key, text):
        t = text.strip().lower().replace(" ", "").replace("μ", "µ")
        if key in NM_FIELDS + ("abs_power_W",) and t in ("", "none", "all"):
            return None
        if key == "abs_power_W":                        # "2.1 mW", "350 µW" / "350uW", "1.2e-3 W"; bare: mW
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
        if key == "cutoff_nm":
            self.set_cutoff(value)
            return
        if value is not None and key in RATE_FIELDS + ("abs_power_W",) and value < 0:
            self.say(f"{LABELS[key]}: can't be negative", WARN)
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
        power, exc = self.settings["abs_power_W"], self.settings["exc_nm"]
        m["absorbed"] = absorbed_photon_rate(power, exc) if power is not None and exc is not None else None
        m["qy"] = m["rate"] / m["absorbed"] if m["rate"] is not None and m["absorbed"] else None
        return m, ""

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
                                     [("Response runs", "quick_*.csv"), ("CSV", "*.csv"), ("All files", "*.*")])}[kind]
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
        else:
            self.load_response_file(path)

    def data_folder(self, kind, make=True):
        """The loaded file's folder, else (emission) today's spectra, else the kind's folder."""
        shown = self.emission.readings.get("path") if kind == "emission" and self.emission else \
            self.response.path if kind == "response" and self.response else None
        if shown and os.path.isdir(os.path.dirname(shown)):
            return os.path.dirname(shown)
        base = spectra_dir() if kind == "emission" else RESPONSE_DIR
        today = os.path.join(base, f"{date.today():%Y-%m-%d}")
        if kind == "emission" and os.path.isdir(today):
            return today
        if make:
            os.makedirs(base, exist_ok=True)
        return base

    def open_folder(self, kind):
        try:
            os.startfile(self.data_folder(kind))
        except (OSError, AttributeError) as e:
            self.say(f"couldn't open the folder: {e}", WARN)

    # --- Events -----------------------------------------------------------------------------
    def on_event(self, event):
        self.plots[self.tab].handle(event, self.mouse)

    def on_key(self, event):
        if event.mod & pygame.KMOD_CTRL:
            if event.key == pygame.K_o and self.tab in ("emission", "response"):
                self.choose_file(self.tab)
            return
        if self.tab == "emission" and self.emission is not None and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
            step = CUTOFF_STEP_NM * (10 if event.mod & pygame.KMOD_SHIFT else 1)
            cut = self.settings["cutoff_nm"]
            if cut is None:
                cut = float(self.emission.nm[-1])
            self.set_cutoff(cut + (step if event.key == pygame.K_RIGHT else -step))

    def close(self):
        self.save_settings()

    def status_line(self):
        loaded = [n for n, have in (("emission", self.emission), ("detector response", self.response)) if have]
        text = "loaded: " + ", ".join(loaded) if loaded else "load an emission spectrum and a detector response"
        right = {"emission": self.emission.readings.get("file", "") if self.emission else "",
                 "response": self.response.name if self.response else ""}.get(self.tab, "")
        return text, LABEL, right

    # --- Drawing ----------------------------------------------------------------------------
    def draw(self, surface, area):
        self.draw_instrument(surface, pygame.Rect(area.x, area.y, area.width - PANEL_W, area.height))
        self.draw_panel(surface, pygame.Rect(area.right - PANEL_W, area.y, PANEL_W, area.height))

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
        tabs_w = min(560, body.right - PAD - tabs_x - 170)
        if tabs_w > 300:
            self.tabs(surface, tabs_x, cy - 18, tabs_w, TABS, self.tab, self.set_tab, height=36, size=16)
        self.draw_chip(surface, tabs_x + max(tabs_w, 0) + 16, cy, body.right - PAD)

        screen = pygame.Rect(body.x + 12, body.y + header_h + 8, body.width - 24, body.height - header_h - 20)
        pygame.draw.rect(surface, (16, 16, 20), screen.inflate(6, 6), border_radius=10)
        pygame.draw.rect(surface, SCREEN, screen, border_radius=8)
        clip = surface.get_clip()
        surface.set_clip(screen)
        try:
            {"emission": self.draw_emission_screen, "response": self.draw_response_screen,
             "measurement": self.draw_measurement_screen}[self.tab](surface, screen)
        finally:
            surface.set_clip(clip)

    def set_tab(self, key):
        self.tab = key

    def chip(self):
        """(text, color) for the header: what the shown tab has."""
        if self.tab == "emission":
            return (f"FILE  {self.emission.readings.get('file', '')}", ACCENT) if self.emission \
                else ("NO SPECTRUM", LABEL)
        if self.tab == "response":
            return (f"FILE  {self.response.name}", ACCENT) if self.response else ("NO RESPONSE", LABEL)
        m, _ = self.measurement()
        if m is not None and m["qy"] is not None:
            return f"QY  {m['qy']:.4g}", GOOD
        if m is not None and m["rate"] is not None:
            return f"N  {m['rate']:.4g} photons/s", GOOD
        have = (self.emission is not None) + (self.response is not None)
        return (f"INPUTS  {have} / 2", GOOD if have == 2 else LABEL)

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

    # The panel: one per tab.
    def draw_panel(self, surface, panel):
        pygame.draw.rect(surface, PANEL_BG, panel)
        pygame.draw.line(surface, PANEL_BORDER, panel.topleft, panel.bottomleft)
        x, w = panel.x + PAD, panel.width - 2 * PAD
        y = panel.y + 18
        {"emission": self.draw_emission_panel, "response": self.draw_response_panel,
         "measurement": self.draw_measurement_panel}[self.tab](surface, x, y, w)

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
        y = self.field_row(surface, "abs_power_W", "Absorbed power", x, y, w)
        y = self.field_row(surface, "exc_nm", "Excitation", x, y, w)
        m, why = self.measurement()
        absorbed = m["absorbed"] if m else None
        if absorbed is None and self.settings["abs_power_W"] is not None and self.settings["exc_nm"] is not None:
            absorbed = absorbed_photon_rate(self.settings["abs_power_W"], self.settings["exc_nm"])
        y = self.text_row(surface, "N absorbed", "—" if absorbed is None else f"{absorbed:.4g} photons/s",
                          x, y, w, color=TITLE if absorbed is not None else LABEL)
        y += 10

        y = self.section(surface, "QUANTUM YIELD", x, y, w)
        f = font(14)
        if m is None:
            for line in self.wrap(why, f, w):
                surface.blit(f.render(line, True, WARN if self.emission and self.response else LABEL), (x, y + 6))
                y += 20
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
            missing = "the count rate" if m["rate"] is None else "the absorbed power and excitation"
            y = self.text_row(surface, "QY", f"type {missing}", x, y, w, color=LABEL)
        if m["extrapolated"] > 0.005:
            rr = self.response
            text = (f"{m['extrapolated']:.0%} of the integrated photons are outside the response's "
                    f"{rr.nm[0]:g}–{rr.nm[-1]:g} nm: η is held at its nearest value there")
            for line in self.wrap(text, f, w):
                surface.blit(f.render(line, True, WARN), (x, y + 6))
                y += 20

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
    args = parser.parse_args()
    App(args.emission, args.response).run()


if __name__ == "__main__":
    main()
