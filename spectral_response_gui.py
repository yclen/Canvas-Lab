"""spectral_response_gui.py — the Spectral Response window: the PDA45's response per mW
and per photon, one power per wavelength (scripts/spectral_response_quick.py as an app).

    python spectral_response_gui.py
    python spectral_response_gui.py --sim  # pretend hardware: its own instrument server
                                           # (devices_sim.json, port 47899), nothing on the bench moves

It runs spectral_response.py's measurement over the instrument server
(starting it if it isn't running), alongside the canvas — the same devices,
seen by both. Opened from the canvas by the Spectral Response app object, or
on its own.

The screen has three tabs: RESPONSE (counts/s per mW, or counts per photon,
vs. wavelength — and a run to compare with, in grey), POWER (the power at each
wavelength minus the meter's zero, against the target and its tolerance;
off-target and skipped wavelengths in orange) and WARM-UP (the power while the
laser warmed up).
The panel:
  Instrument   RUN SPECTRAL RESPONSE: the dark (laser off), the meter's zero at
               every wavelength, laser on and its warm-up, then each
               wavelength: the ND stage brings the power to the Target, the
               PDA45 counts, the power again. Wavelengths (450:700:10, a comma
               list, or both), Band width, Target power, Tolerance, Skip above
               (× the target: never flood the detector). Save as: the run's
               Folder (a subfolder of experiments/spectral_response_quick/),
               Name and Notes. Devices: what each one says.
  Settings     PDA45 readings per wavelength, its Gate (0: as it is), dark
               readings; power-meter samples per power and per zero; Settle,
               Laser warm-up; the laser's power (0: as it is) and whether to
               leave it on at the end.
  Data         the run shown (this session's, or a file), Load the latest /
               Load… / Open folder; Compare with… (another run, in grey); per mW
               or per photon.
The laser goes off at the end — or when stopped — unless Leave laser on; the
mirror goes back where it was. Runs save themselves as they go (the .csv after
each wavelength, the .xlsx and .png at the end), in the same files as the script,
so Quantum Yield and the Graphs read them. The latest run is shown at start.
The plots: drag a band / box to zoom, the wheel zooms, right-drag pans,
double-click shows it all; the mouse reads off the nearest point.
Settings are kept for next time (saves/spectral_response_settings.json).
"""

import argparse
import dataclasses
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SIM_PORT = 47899
if "--sim" in sys.argv:                 # before instruments is imported: it reads these once
    os.environ.setdefault("CANVAS_INSTRUMENT_PORT", str(SIM_PORT))
    os.environ.setdefault("CANVAS_DEVICES", "devices_sim.json")

import numpy as np  # noqa: E402
import pygame  # noqa: E402

sys.path.insert(0, HERE)
from gui_kit import (ACCENT, AXIS_TEXT, BODY, GOOD, LABEL, LIVE, PAD, PANEL_BG, PANEL_BORDER, PANEL_W,  # noqa: E402
                     PENDING, ROW_H, SCREEN, STATUS_COLORS, STATUS_TEXT, TITLE, WARN, BaseApp, Plot, Series,
                     clip_text, font, format_si, shade)
from spectral_response import (DATA_DIR, DEVICES, Responder, ResponseError, Settings,  # noqa: E402
                               latest_run_file, load_run, parse_wavelengths, power_to_position)

ICON = os.path.join(HERE, "assets", "spectral_response.png")
SETTINGS_FILE = os.path.join(HERE, "saves", "spectral_response_settings.json")
RESPONSE_COLOR = (150, 230, 255)
PHOTON_COLOR = (130, 225, 150)
POWER_COLOR = (255, 196, 90)
COMPARE_COLOR = (120, 124, 140)

TABS = [("response", "Response"), ("power", "Power"), ("warmup", "Warm-up")]
PANEL_TABS = [("instrument", "Instrument"), ("settings", "Settings"), ("data", "Data")]
PER = [("mW", "per mW"), ("photon", "per photon")]

LABELS = {"wavelengths": "Wavelengths", "width_nm": "Band width", "target_mW": "Target power",
          "tolerance_pct": "Tolerance", "max_power_factor": "Skip above", "points": "Readings / λ",
          "gate_s": "Gate", "dark_points": "Dark readings", "power_samples": "Samples / power",
          "zero_samples": "Samples / zero", "settle_s": "Settle", "warmup_s": "Laser warm-up",
          "power_level_pct": "Laser power", "sample": "Name", "folder": "Folder", "notes": "Notes"}
UNITS = {"width_nm": "nm", "target_mW": "mW", "tolerance_pct": "%", "max_power_factor": "× target",
         "gate_s": "s", "settle_s": "s", "warmup_s": "s", "power_level_pct": "%"}
LIMITS = {"width_nm": (1.0, 100.0), "target_mW": (1e-6, 20.0), "tolerance_pct": (0.5, 100.0),
          "max_power_factor": (1.0, 100.0), "points": (1, 1000), "gate_s": (0.0, 10.0), "dark_points": (1, 1000),
          "power_samples": (1, 1000), "zero_samples": (1, 1000), "settle_s": (0.0, 60.0), "warmup_s": (0.0, 600.0),
          "power_level_pct": (0.0, 100.0)}
INTEGER_FIELDS = ("points", "dark_points", "power_samples", "zero_samples")
AS_SET = ("gate_s", "power_level_pct")  # 0: leave the device as it is
SUFFIXES = [("×target", 1), ("xtarget", 1), ("×", 1), ("x", 1), ("µw", 1e-3), ("uw", 1e-3), ("nw", 1e-6),
            ("mw", 1), ("nm", 1), ("ms", 1e-3), ("s", 1), ("%", 1)]


class App(BaseApp):
    TITLE = "Spectral Response"
    APP_ID = "Yaakov.SpectralResponseApp"
    ICON = ICON
    MIN_WINDOW = (960, 760)
    TEXT_FIELDS = ("wavelengths", "sample", "folder", "notes")
    LABELS = LABELS
    EDIT_ORDERS = [["wavelengths", "width_nm", "target_mW", "tolerance_pct", "max_power_factor"],
                   ["folder", "sample", "notes"],
                   ["points", "gate_s", "dark_points", "power_samples", "zero_samples", "settle_s", "warmup_s",
                    "power_level_pct"]]

    def __init__(self, responder=None, size=None, sim=False):
        super().__init__("Spectral Response" + ("  (simulated devices)" if sim else ""), size)
        self.sim = sim
        self.responder = (responder or Responder()).start()
        self.sample, self.folder, self.notes = "", "", ""
        self.settings = self.load_settings()
        self.tab = "response"
        self.panel_tab = "instrument"
        self.per = "mW"
        self.loaded = None              # a run from a file, shown instead of this session's
        self.compare = None             # a run drawn in grey on the response tab
        self.plots = {
            "mW": Plot("wavelength (nm)", "response (counts/s per mW)", x_fmt=lambda v: f"{v:.4g} nm",
                       y_fmt=lambda v: format_si(v, "counts/s per mW")),
            "photon": Plot("wavelength (nm)", "response (counts per photon)", x_fmt=lambda v: f"{v:.4g} nm",
                           y_fmt=lambda v: f"{v:.4g} counts/photon"),
            "power": Plot("wavelength (nm)", "power - zero (µW)", x_fmt=lambda v: f"{v:.4g} nm",
                          y_fmt=lambda v: format_si(v * 1e-6, "W")),
            "warmup": Plot("time since emission on (s)", "power (µW)", x_fmt=lambda v: f"{v:.1f} s",
                           y_fmt=lambda v: format_si(v * 1e-6, "W")),
        }
        self.last_state = "idle"
        self.asked = False              # the run's question is up (or was answered / cancelled)
        self.load_latest(at_start=True)

    # --- Settings ---------------------------------------------------------------------------
    def load_settings(self):
        s = Settings()
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            for k, v in saved.items():
                if k in ("sample", "folder"):
                    setattr(self, k, str(v))
                elif hasattr(s, k):
                    setattr(s, k, type(getattr(s, k))(v))
        except (OSError, ValueError, TypeError):
            pass
        return s

    def save_settings(self):
        try:
            os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(dict(dataclasses.asdict(self.settings), sample=self.sample, folder=self.folder),
                          f, indent=2)
        except OSError as e:
            self.say(f"couldn't keep the settings: {e}", WARN)

    def wavelengths(self):
        """The planned wavelengths, or None if they can't be read."""
        try:
            return parse_wavelengths(self.settings.wavelengths)
        except ValueError:
            return None

    # --- Fields (gui_kit types them) ------------------------------------------------------
    def field_value(self, key):
        if key in ("sample", "folder", "notes"):
            return getattr(self, key)
        return getattr(self.settings, key)

    def can_edit(self, key):
        return key in ("sample", "folder", "notes") or not self.responder.busy

    def format_value(self, key, value):
        if key in self.TEXT_FIELDS:
            return value or ""
        if value is None:
            return "—"
        if key in AS_SET and value == 0:
            return "as it is"
        if key in INTEGER_FIELDS:
            return f"{int(value)}"
        unit = UNITS.get(key, "")
        return f"{value:.4g} {unit}".strip()

    def parse_value(self, key, text):
        if key in self.TEXT_FIELDS:
            return " ".join(text.split())
        t = text.strip().lower().replace(" ", "")
        if key in AS_SET and t in ("", "-", "asitis", "asset", "auto", "leave"):
            return 0.0
        scale = 1.0
        for unit, factor in SUFFIXES:
            if t.endswith(unit):
                t, scale = t[:-len(unit)], factor
                break
        value = float(t) * scale
        if not math.isfinite(value):
            raise ValueError(text)
        return value

    def apply_value(self, key, value):
        if key == "wavelengths":
            try:
                nms = parse_wavelengths(value)
            except ValueError as e:
                self.say(f"Wavelengths: {e}", WARN)
                return
            self.settings.wavelengths = value
            self.save_settings()
            self.say(f"{len(nms)} wavelengths, {min(nms):g} to {max(nms):g} nm")
            return
        if key in ("sample", "folder", "notes"):
            setattr(self, key, value)
            if key != "notes":
                self.save_settings()
            if self.responder.busy:
                self.say("that's for the next run — this one already has its folder", PENDING)
            return
        low, high = LIMITS.get(key, (-math.inf, math.inf))
        if not low <= value <= high:
            self.say(f"{LABELS[key]}: {value:g} is outside {low:g}–{high:g}", WARN)
            return
        if key == "gate_s" and 0 < value < 0.01:
            self.say("Gate: at least 0.01 s (or 0: as it is)", WARN)
            return
        setattr(self.settings, key, int(round(value)) if key in INTEGER_FIELDS else value)
        self.save_settings()

    def toggle_leave_on(self):
        if not self.responder.busy:
            self.settings.leave_laser_on = not self.settings.leave_laser_on
            self.save_settings()

    # --- The run ----------------------------------------------------------------------------
    def run_response(self):
        """The run button: stop the run under way, else start one."""
        sw = self.responder
        if sw.busy:
            sw.stop()
            return
        self.commit_edit()
        self.note, self.loaded, self.asked = None, None, False
        try:
            sw.start_measure(dataclasses.replace(self.settings), self.sample, self.folder, self.notes)
        except ResponseError as e:
            self.say(str(e), WARN)
            return
        if self.tab == "warmup":
            self.tab = "response"

    def update(self):
        sw = self.responder
        if sw.state != self.last_state:
            if sw.state in ("done", "stopped", "error"):
                text = sw.message
                if sw.state != "error" or (sw.run is not None and len(sw.run)):
                    if sw.run is not None and sw.run.path:
                        text += f" — {os.path.relpath(sw.run.folder, DATA_DIR)}"
                if sw.save_problem:
                    text += f" ({sw.save_problem})"
                self.say(text, GOOD if sw.state == "done" else WARN)
            self.last_state = sw.state
        if sw.prompt and not self.asked:              # no laser of ours: the user turns it on
            self.asked = True
            self.ask("Turn the laser on", sw.prompt + " Cancel stops the run.", "It's on", sw.answer)
        elif sw.prompt and self.asked and self.modal is None:
            sw.stop()                                   # Cancel (or Esc): the run gives up
            self.say("stopped: the laser wasn't turned on", WARN)
        if not sw.prompt:
            self.asked = False

    def shown_run(self):
        return self.loaded if self.loaded is not None else self.responder.run

    # --- Loading ----------------------------------------------------------------------------
    def choose_file(self, compare=False):
        start = self.data_folder()
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askopenfilename(parent=root, title="Compare with a run" if compare else "Load a run",
                                              initialdir=start,
                                              filetypes=[("Spectral response runs", "quick_*.csv"),
                                                         ("All files", "*.*")])
            root.destroy()
        except Exception as e:                          # no Tk: say so rather than crash
            self.say(f"no file dialog: {e}", WARN)
            return
        if path:
            self.load_file(path, compare)

    def load_file(self, path, compare=False):
        if self.responder.busy and not compare:
            self.say("a run is going — load when it's done (Compare with… works now)", WARN)
            return
        try:
            run = load_run(path)
        except (OSError, ResponseError, ValueError) as e:
            self.say(f"couldn't load {os.path.basename(path)}: {e}", WARN)
            return
        if compare:
            self.compare = run
            self.tab = "response"
            self.say(f"comparing with {run.name} (grey)")
        else:
            self.loaded = run
            self.say(f"showing {run.name}")

    def load_latest(self, at_start=False):
        path = latest_run_file()
        if path is None:
            if not at_start:
                self.say("no saved runs yet", WARN)
            return
        self.load_file(path)

    def data_folder(self):
        """The shown run's subfolder (where its own folder is), else the Folder field's, else the data folder."""
        run = self.shown_run()
        if run is not None and run.folder and os.path.isdir(os.path.dirname(run.folder)):
            return os.path.dirname(run.folder)
        folder = os.path.join(DATA_DIR, self.folder.strip()) if self.folder.strip() else DATA_DIR
        return folder if os.path.isdir(folder) else DATA_DIR

    def open_folder(self):
        run = self.shown_run()
        folder = run.folder if run is not None and run.folder and os.path.isdir(run.folder) else self.data_folder()
        try:
            os.makedirs(folder, exist_ok=True)
            os.startfile(folder)
        except (OSError, AttributeError) as e:
            self.say(f"couldn't open the folder: {e}", WARN)

    # --- Events -----------------------------------------------------------------------------
    def plot_key(self):
        return self.per if self.tab == "response" else self.tab

    def on_event(self, event):
        self.plots[self.plot_key()].handle(event, self.mouse)

    def on_key(self, event):
        if event.mod & pygame.KMOD_CTRL and event.key == pygame.K_s:
            self.commit_edit()
            run = self.shown_run()
            where = f": {run.name}" if run is not None and run.path else ""
            self.say(f"runs save themselves as they go{where}")

    def close(self):
        self.responder.close()

    def status_line(self):
        sw = self.responder
        run = self.shown_run()
        right = run.name if run is not None and run.path else ""
        if sw.busy:
            return sw.phase, PENDING, right
        if not sw.client.connected:
            return STATUS_TEXT["offline"], LABEL, right
        return "", LABEL, right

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
        connected = self.responder.client.connected
        led_color = STATUS_COLORS["ok" if connected else "offline"]
        led = (body.right - PAD - 6, cy)
        pygame.draw.circle(surface, shade(led_color, 0.4), led, 11)
        pygame.draw.circle(surface, led_color, led, 6)
        ts = font(22).render("Spectral Response", True, (200, 204, 218))
        title = ts.get_rect(midleft=(body.x + PAD, cy))
        surface.blit(ts, title)
        tabs_x = title.right + 24
        tabs_w = min(330, led[0] - 24 - tabs_x - 110)       # the chip gives way first
        if tabs_w > 180:
            self.tabs(surface, tabs_x, cy - 18, tabs_w, TABS, self.tab, self.set_tab, height=36, size=16)
        self.draw_chip(surface, tabs_x + max(tabs_w, 0) + 16, cy, led[0] - 20)

        screen = pygame.Rect(body.x + 12, body.y + header_h + 8, body.width - 24, body.height - header_h - 20)
        pygame.draw.rect(surface, (16, 16, 20), screen.inflate(6, 6), border_radius=10)
        pygame.draw.rect(surface, SCREEN, screen, border_radius=8)
        clip = surface.get_clip()
        surface.set_clip(screen)
        try:
            self.draw_screen(surface, screen)
        finally:
            surface.set_clip(clip)

    def set_tab(self, key):
        self.tab = key

    def chip(self):
        """(text, color, progress or None) for the header: what the screen shows."""
        sw = self.responder
        run = self.shown_run()
        if sw.busy and self.loaded is None:
            done, n = sw.progress
            if sw.prompt:
                return "WAITING FOR YOU", PENDING, None
            if done:
                return f"RUNNING  {done} / {n}", LIVE, done / n
            if sw.phase.startswith("laser warming"):
                return f"LASER WARMING UP  ·  {sw.phase.split(': ')[-1]}", PENDING, None
            if "dark" in sw.phase or "zero" in sw.phase:
                return "DARK READINGS  ·  laser off", PENDING, None
            return "PREPARING", PENDING, None
        if run is None:
            return "NO DATA", LABEL, None
        if self.loaded is not None:
            return f"FILE  {run.name}", ACCENT, None
        n = f"{len(run)} wavelength{'s' if len(run) != 1 else ''}"
        if sw.busy:
            return "RUNNING", LIVE, None
        if sw.state == "stopped":
            return f"STOPPED  ·  {n}  ·  saved", PENDING, None
        if sw.state == "error":
            return f"ERROR  ·  {n}" + ("  ·  saved" if len(run) else ""), WARN, None
        return f"MEASURED  ·  {n}  ·  saved", GOOD, None

    def draw_chip(self, surface, x, cy, right):
        text, color, progress = self.chip()
        f = font(14, bold=True)
        if right - x < 80:
            return
        ts = f.render(clip_text(text, f, right - x - 20), True, color)
        chip = ts.get_rect(midleft=(x + 10, cy)).inflate(20, 10)
        pygame.draw.rect(surface, shade(color, 0.22), chip, border_radius=6)
        if progress is not None:
            fill = chip.copy()
            fill.width = max(0, round(chip.width * progress))
            pygame.draw.rect(surface, shade(color, 0.45), fill, border_radius=6)
        pygame.draw.rect(surface, shade(color, 0.6), chip, width=1, border_radius=6)
        surface.blit(ts, ts.get_rect(center=chip.center))

    def draw_screen(self, surface, screen):
        sw = self.responder
        run = self.shown_run()
        running_here = sw.busy and self.loaded is None
        have = run is not None and len(run) > 0
        series, empty = [], ""
        if self.tab == "response":
            key = "response_per_mW" if self.per == "mW" else "response_per_photon"
            color = RESPONSE_COLOR if self.per == "mW" else PHOTON_COLOR
            if self.compare is not None and len(self.compare):
                x, y = self.compare.column("wavelength_nm"), self.compare.column(key)
                ok = np.isfinite(y)
                series.append(Series(x[ok], y[ok], color=COMPARE_COLOR))
            if have:
                x, y = run.column("wavelength_nm"), run.column(key)
                ok = np.isfinite(y)
                if ok.any():
                    series.append(Series(x[ok], y[ok], color=color, mark_last=running_here))
            if not sw.busy and not have:
                empty = "press RUN SPECTRAL RESPONSE"
        elif self.tab == "power":
            if have:
                x = run.column("wavelength_nm")
                net = run.column("power_net_mW")
                raw = run.column("power_before_mW") - run.column("pm_zero_mW")
                y = np.where(np.isfinite(net), net, raw) * 1e3          # µW
                target = run.settings.get("target_mW")          # the run's own (a file's may lack it)
                target = target if isinstance(target, (int, float)) else self.settings.target_mW
                tol = run.settings.get("tolerance_pct")
                tol = tol if isinstance(tol, (int, float)) else self.settings.tolerance_pct
                lo, hi = float(np.nanmin(x)), float(np.nanmax(x))
                if hi <= lo:
                    lo, hi = lo - 5, hi + 5
                t = target * 1e3
                band = shade(POWER_COLOR, 0.3)                  # the tolerance, then the target
                for level, c in ((t * (1 - tol / 100), band), (t * (1 + tol / 100), band), (t, shade(POWER_COLOR, 0.55))):
                    series.append(Series([lo, hi], [level, level], color=c, markers=False))
                series.append(Series(x, y, color=POWER_COLOR, mark_last=running_here))
                notes = [i for i, r in enumerate(list(run.rows)) if r.get("note")]
                if notes:
                    series.append(Series(x[notes], y[notes], color=WARN, lines=False))
            if not sw.busy and not have:
                empty = "press RUN SPECTRAL RESPONSE"
        else:
            if run is not None and run.warmup:
                w = np.array(list(run.warmup), dtype=float)
                series.append(Series(w[:, 0], w[:, 1] * 1e3, color=POWER_COLOR, markers=False,
                                     mark_last=running_here and not have))
            elif not sw.busy:
                empty = "the power while the laser warms up shows here" if run is None or self.loaded is None \
                    else "no warm-up in this run's files (the .xlsx)"
        if not series and self.tab != "warmup" and not have:
            self.draw_planned(surface, screen)
        self.plots[self.plot_key()].draw(surface, screen, series, self.mouse if self.modal is None else (-1, -1),
                                         empty)

    def draw_planned(self, surface, screen):
        """Before any data: the planned wavelengths as ticks along the bottom of the screen."""
        xs = self.wavelengths()
        if not xs:
            return
        lo, hi = min(xs), max(xs)
        if hi <= lo:
            return
        y = screen.bottom - 14
        x0, x1 = screen.x + 74, screen.right - 22
        for v in xs:
            x = round(x0 + (v - lo) / (hi - lo) * (x1 - x0))
            pygame.draw.line(surface, shade(RESPONSE_COLOR, 0.5), (x, y - 6), (x, y))

    # The panel: Instrument / Settings / Data.
    def draw_panel(self, surface, panel):
        pygame.draw.rect(surface, PANEL_BG, panel)
        pygame.draw.line(surface, PANEL_BORDER, panel.topleft, panel.bottomleft)
        x, w = panel.x + PAD, panel.width - 2 * PAD
        y = self.tabs(surface, x, panel.y + 12, w, PANEL_TABS, self.panel_tab,
                      lambda key: setattr(self, "panel_tab", key))
        {"instrument": self.draw_instrument_tab, "settings": self.draw_settings_tab,
         "data": self.draw_data_tab}[self.panel_tab](surface, x, y, w)

    def draw_instrument_tab(self, surface, x, y, w):
        sw = self.responder
        ok = not sw.busy
        done, n = sw.progress
        running = sw.busy
        label = (f"{done} / {n} WAVELENGTHS   ·   stop" if done else
                 "WAITING FOR YOU   ·   stop" if sw.prompt else f"{(sw.phase or 'starting').upper()}   ·   stop")
        self.progress_button(surface, pygame.Rect(x, y, w, 48), "RUN SPECTRAL RESPONSE", self.run_response,
                             running=running, progress=done / n if n else 0.0, running_label=label,
                             enabled=sw.client.connected and not sw.busy)
        y += 48 + 16
        nms = self.wavelengths()
        title = (f"WAVELENGTHS  ·  {len(nms)},  {min(nms):g} to {max(nms):g} nm" if nms else "WAVELENGTHS")
        y = self.section(surface, title, x, y, w)
        y = self.field_row(surface, "wavelengths", "Wavelengths", x, y, w, locked=not ok)
        y = self.field_row(surface, "width_nm", "Band width", x, y, w, locked=not ok)
        y += 10
        y = self.section(surface, "POWER", x, y, w)
        y = self.field_row(surface, "target_mW", "Target power", x, y, w, locked=not ok)
        y = self.field_row(surface, "tolerance_pct", "Tolerance", x, y, w, locked=not ok)
        y = self.field_row(surface, "max_power_factor", "Skip above", x, y, w, locked=not ok)
        y += 10
        y = self.section(surface, "SAVE AS", x, y, w)
        y = self.text_field_row(surface, "folder", "Folder", "(the data folder)", x, y, w)
        y = self.text_field_row(surface, "sample", "Name", "—", x, y, w)
        y = self.text_field_row(surface, "notes", "Notes", "—", x, y, w)
        y += 10
        y = self.section(surface, "DEVICES", x, y, w)
        for role in ("stage", "band", "meter", "mirror", "pda", "laser"):
            y = self.device_row(surface, role, x, y, w)

    def draw_settings_tab(self, surface, x, y, w):
        ok = not self.responder.busy
        s = self.settings
        y = self.section(surface, "DETECTOR (PDA45)", x, y, w)
        y = self.field_row(surface, "points", "Readings / λ", x, y, w, locked=not ok)
        y = self.field_row(surface, "gate_s", "Gate", x, y, w, locked=not ok)
        y = self.field_row(surface, "dark_points", "Dark readings", x, y, w, locked=not ok)
        y += 10
        y = self.section(surface, "POWER METER (PM100D)", x, y, w)
        y = self.field_row(surface, "power_samples", "Samples / power", x, y, w, locked=not ok)
        y = self.field_row(surface, "zero_samples", "Samples / zero", x, y, w, locked=not ok)
        y += 10
        y = self.section(surface, "TIMING", x, y, w)
        y = self.field_row(surface, "settle_s", "Settle", x, y, w, locked=not ok)
        y = self.field_row(surface, "warmup_s", "Laser warm-up", x, y, w, locked=not ok)
        y += 10
        y = self.section(surface, "LASER", x, y, w)
        if self.responder.devices.get("laser"):
            y = self.field_row(surface, "power_level_pct", "Laser power", x, y, w, locked=not ok)
            y = self.toggle_row(surface, "Leave it on at the end", s.leave_laser_on, False, self.toggle_leave_on,
                                x, y, w, ok=ok)
        else:
            y = self.text_row(surface, "Laser", "not ours: you switch it", x, y, w, color=LABEL)
        y += 10
        y = self.section(surface, "ND CALIBRATION", x, y, w)
        lo, hi = power_to_position.VALID_MM
        y = self.text_row(surface, "Slope", f"{-power_to_position.SLOPE:.4g} OD/mm", x, y, w)
        y = self.text_row(surface, "Valid range", f"{lo:g} – {hi:g} mm", x, y, w)
        try:
            start = power_to_position.power_to_position(s.target_mW, clamp=True)
            self.text_row(surface, "Target starts at", f"{start:.2f} mm", x, y, w)
        except ValueError:
            pass

    def device_row(self, surface, role, x, y, w):
        """A device's name and what it says now (its status if it isn't running)."""
        sw = self.responder
        label = {"stage": "ND stage", "meter": "PM100D", "pda": "PDA45", "band": "Band", "mirror": "Mirror",
                 "laser": "Laser"}[role]
        if not sw.devices.get(role):
            return self.text_row(surface, label, "not ours", x, y, w, color=LABEL)
        status = sw.status(role)
        if status != "ok":
            color = STATUS_COLORS.get(status, LABEL)
            return self.text_row(surface, label, f"{sw.devices[role]}: {STATUS_TEXT.get(status, status)}",
                                 x, y, w, color=color)
        v = sw.values(role)
        color = TITLE
        if role == "stage":
            pos = v.get("position")
            text = f"{pos:.3f} mm" if pos is not None else "—"
            if v.get("moving"):
                text += "  moving"
            if v.get("homed") != 1:
                text, color = text + "  · NOT HOMED", WARN
        elif role == "band":
            c, wd = v.get("actual_center"), v.get("actual_width")
            text = f"{c:.1f} × {wd:.1f} nm" if c is not None and wd is not None else "—"
            if v.get("moving"):
                text += "  moving"
            if v.get("homed") != 1:
                text, color = text + "  · NOT HOMED", WARN
        elif role == "meter":
            nm = sw.param("meter", "wavelength").get("value")
            text = format_si(v.get("power"), "W") + (f"  @ {nm:g} nm" if isinstance(nm, (int, float)) else "")
        elif role == "pda":
            text = format_si(v.get("count_rate"), "counts/s")
            if v.get("overflows"):
                text, color = text + "  OVERFLOW", WARN
        elif role == "mirror":
            if v.get("is_up") is None:
                text, color = "unknown — sync it on the canvas", WARN
            else:
                text = "up (meter)" if v["is_up"] else "down (sphere)"
        else:
            on = v.get("emission")
            level = sw.param("laser", "power_level").get("value")
            text, color = (("emission ON", GOOD) if on == 1 else ("emission off", LABEL) if on == 0
                           else ("between states…", PENDING))           # e.g. ramping up after "on"
            if isinstance(level, (int, float)):
                text += f"  {level:g} %"
        return self.text_row(surface, label, text, x, y, w, color=color)

    def draw_data_tab(self, surface, x, y, w):
        run = self.shown_run()
        busy = self.responder.busy
        half = (w - 10) // 2
        y = self.section(surface, "SHOWN", x, y, w)
        if run is not None:
            y = self.text_row(surface, "Run", run.name if self.loaded is not None else "this session's",
                              x, y, w, color=ACCENT if self.loaded is not None else TITLE)
            sub = os.path.relpath(os.path.dirname(run.folder), DATA_DIR) if run.folder else ""
            y = self.text_row(surface, "Folder", "—" if sub in ("", ".") else sub, x, y, w)
            started = str(run.settings.get("started", "")) or str((run.rows[0] if run.rows else {}).get("time", ""))
            y = self.text_row(surface, "Taken", started[5:16] or "—", x, y, w)
            target = run.settings.get("target_mW")
            y = self.text_row(surface, "Target", f"{target:g} mW" if isinstance(target, (int, float)) else "—",
                              x, y, w)
            dark = run.dark.get("count_rate")
            y = self.text_row(surface, "Dark (subtracted)", format_si(dark, "counts/s") if dark is not None else "—",
                              x, y, w)
            flagged = sum(1 for r in list(run.rows) if r.get("note"))
            if flagged:
                y = self.text_row(surface, "Off target / skipped", f"{flagged}", x, y, w, color=WARN)
        else:
            y = self.text_row(surface, "Run", "nothing yet", x, y, w, color=LABEL)
            y += 4 * ROW_H
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Load the latest", self.load_latest,
                    enabled=not busy, size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Load…", self.choose_file,
                    enabled=not busy, size=15)
        y += 34 + 8
        self.button(surface, pygame.Rect(x, y + 4, w, 34), "Open its folder", self.open_folder, size=15)
        y += 34 + 20

        y = self.section(surface, "COMPARE", x, y, w)
        if self.compare is not None:
            y = self.text_row(surface, "With (grey)", self.compare.name, x, y, w, color=COMPARE_COLOR)
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Compare with…", lambda: self.choose_file(True),
                    size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Clear",
                    lambda: setattr(self, "compare", None), enabled=self.compare is not None, size=15)
        y += 34 + 20

        y = self.section(surface, "DISPLAY", x, y, w)
        y = self.choice_row(surface, "Response", PER, self.per, lambda key: setattr(self, "per", key), x, y, w)
        for line in ("drag or wheel: zoom  ·  right-drag: pan", "double-click: all  ·  runs save as they go"):
            ts = font(13).render(line, True, AXIS_TEXT)
            surface.blit(ts, (x, y + 6))
            y += 22


def main():
    parser = argparse.ArgumentParser(description="The PDA45's spectral response: one power per wavelength.")
    parser.add_argument("--sim", action="store_true",
                        help=f"pretend hardware: devices_sim.json on its own server (port {SIM_PORT})")
    for role, name in DEVICES.items():
        parser.add_argument(f"--{role}", default=name,
                            help=f"the {role}'s device name (default {name})"
                                 + ('; "" = not ours (you switch it)' if role == "laser" else ""))
    args = parser.parse_args()
    App(Responder({role: getattr(args, role) for role in DEVICES}), sim=args.sim).run()


if __name__ == "__main__":
    main()
