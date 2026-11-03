"""power_sweep_gui.py — the Power Sweep window: power vs ND position, then counts vs power.

    python power_sweep_gui.py
    python power_sweep_gui.py --sim        # pretend hardware: its own instrument server
                                           # (devices_sim.json, port 47899), nothing on the bench moves

It runs power_sweep.py's sweeps over the instrument server (starting it if it
isn't running), alongside the canvas — the same devices, seen by both. Opened
from the canvas by the Power Sweep app object, or on its own.

Two tabs, each a plot on the instrument's screen with its own panel:
POWER VS POSITION
  Instrument   RUN POWER SWEEP: the ND stage from Start to Stop, Points of
               them, spaced evenly in power (OD per mm) or in position; at
               each, the PM100D's power (Samples averaged, minus its dark).
               Wavelength (the band and the meter's correction), Settle and
               Laser warm-up are shared with the counts sweep. Devices: what
               each one says.
  The laser    each sweep turns it on, waits Laser warm-up, and turns it off
               at the end — or when stopped; Run both keeps it on between
               the two (one warm-up). The run button says what it's doing.
               Switch (the Laser row) picks the SuperK or a Cobolt (kept for
               next time; a Cobolt's own line is the wavelength). One found
               already on is used as it is, and left on.
  Light        Laser (the above) or By hand (kept for next time): your own
               light — a SuperK spectrum through your own filters, several
               Cobolts at once — turned on in Canvas Lab before the run. No
               laser is turned on or warmed up, the band isn't moved, and
               Meter wavelength is only the PM100D's correction (an effective
               wavelength). Lasers on says which are on; a run won't start
               with none. At the end of each sweep (Run both: of both), or
               when stopped, EVERY laser that's on is turned off — turn them
               on again for the next one (power_sweep.py, MANUAL LIGHT).
  Data         the run shown (a sweep, or a file), Load the latest power
               run / Load… / Open folder, Save (name, notes, Ctrl+S), and
               the plot's log axes. At start the newest saved power run is
               loaded, so a counts sweep can follow it straight away.
COUNTS VS POWER
  Instrument   RUN COUNTS SWEEP: the PDA45's count rate (Gate, Samples, minus
               its dark) at the power sweep's own positions — each point gets
               the power measured there. RUN BOTH: a power sweep, then this.
  Data         as above; saving a counts run saves its power run first (if it
               isn't), and the counts file names it. Loading a counts file
               loads its power run too. LINEAR FIT: a straight line through
               the lowest-power points (Fit through), and the power where the
               counts leave it (by more than Off the line by) for good — on
               the plot as a dashed mark, and in the saved file's header.
The plots: drag a band / box to zoom, the wheel zooms, right-drag pans,
double-click shows it all; the mouse reads off the nearest point.
Settings are kept for next time (saves/power_sweep_settings.json).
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
                     VALUE, clip_text, font, format_si, shade)
from power_sweep import (DATA_DIR, DEVICES, Settings, Sweeper, SweepError, latest_power_file,  # noqa: E402
                         linear_fit, load_run, run_folder, run_laser, save_run, sweep_positions)

ICON = os.path.join(HERE, "assets", "power_sweep.png")
SETTINGS_FILE = os.path.join(HERE, "saves", "power_sweep_settings.json")
POWER_COLOR = (255, 196, 90)
COUNTS_COLOR = (150, 230, 255)
FIT_COLOR = (150, 156, 172)

TABS = [("power", "Power vs position"), ("counts", "Counts vs power")]
PANEL_TABS = [("instrument", "Instrument"), ("data", "Data")]
SPACINGS = [("power", "Even power"), ("position", "Even mm")]
LIGHTS = [("laser", "Laser"), ("manual", "By hand")]

LABELS = {"start_mm": "Start", "stop_mm": "Stop", "points": "Points", "od_per_mm": "OD per mm",
          "wavelength_nm": "Wavelength", "settle_s": "Settle", "warmup_s": "Laser warm-up",
          "power_samples": "Samples / point",
          "count_samples": "Samples / point", "gate_s": "Gate", "sample": "Name", "notes": "Notes",
          "fit_points": "Fit through", "fit_tolerance_pct": "Off the line by"}
UNITS = {"start_mm": "mm", "stop_mm": "mm", "od_per_mm": "OD/mm", "wavelength_nm": "nm",
         "settle_s": "s", "gate_s": "s", "warmup_s": "s", "fit_tolerance_pct": "%"}
LIMITS = {"points": (2, 500), "power_samples": (1, 1000), "count_samples": (1, 1000), "gate_s": (0.01, 10.0),
          "settle_s": (0.0, 60.0), "warmup_s": (0.0, 600.0), "od_per_mm": (0.0, 1.0), "wavelength_nm": (300.0, 1100.0),
          "start_mm": (0.0, 200.0), "stop_mm": (0.0, 200.0), "fit_points": (2, 500),
          "fit_tolerance_pct": (0.1, 100.0)}
INTEGER_FIELDS = ("points", "power_samples", "count_samples", "fit_points")
FIT_FIELDS = ("fit_points", "fit_tolerance_pct")      # the analysis: editable while a sweep runs


class App(BaseApp):
    TITLE = "Power Sweep"
    APP_ID = "Yaakov.PowerSweepApp"
    ICON = ICON
    MIN_WINDOW = (900, 760)
    TEXT_FIELDS = ("sample", "notes")
    LABELS = LABELS
    EDIT_ORDERS = [["start_mm", "stop_mm", "points", "od_per_mm", "wavelength_nm", "settle_s", "warmup_s",
                    "power_samples"],
                   ["gate_s", "count_samples", "settle_s", "warmup_s"],
                   ["sample", "notes", "fit_points", "fit_tolerance_pct"]]

    def __init__(self, sweeper=None, size=None, sim=False, laser_fixed=False):
        super().__init__("Power Sweep" + ("  (simulated devices)" if sim else ""), size)
        self.sim = sim
        self.sweeper = (sweeper or Sweeper()).start()
        self.settings = self.load_settings()
        if not laser_fixed and self.saved_laser:        # the laser chosen last time (--laser: that one)
            self.sweeper.devices["laser"] = self.saved_laser
        self.sweeper.set_manual_light(self.saved_manual)
        self.laser_menu = None                          # the Switch button's rect while its list is open
        self.tab = "power"
        self.panel_tab = {"power": "instrument", "counts": "instrument"}
        self.sample, self.notes = "", ""
        self.plots = {
            "power": Plot("ND position (mm)", "power (µW)", y_log=True,
                          x_fmt=lambda v: f"{v:.3f} mm", y_fmt=lambda v: format_si(v * 1e-6, "W")),
            "counts": Plot("power (µW)", "counts/s",
                           x_fmt=lambda v: format_si(v * 1e-6, "W"), y_fmt=lambda v: format_si(v, "counts/s")),
        }
        self.last_state = "idle"
        self.show_fit = True
        self.load_latest(at_start=True)

    # --- Settings ---------------------------------------------------------------------------
    def load_settings(self):
        s = Settings()
        self.saved_laser, self.saved_manual = "", False
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            self.saved_laser = str(saved.get("laser") or "")
            self.saved_manual = saved.get("manual_light") is True
            for k, v in saved.items():
                if hasattr(s, k):
                    setattr(s, k, type(getattr(s, k))(v))
        except (OSError, ValueError, TypeError):
            pass
        return s

    def save_settings(self):
        try:
            os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(dict(dataclasses.asdict(self.settings), laser=self.sweeper.devices.get("laser") or "",
                               manual_light=self.sweeper.manual_light), f, indent=2)
        except OSError as e:
            self.say(f"couldn't keep the settings: {e}", WARN)

    def positions(self):
        s = self.settings
        return sweep_positions(s.start_mm, s.stop_mm, s.points, s.spacing, s.od_per_mm)

    # --- Fields (gui_kit types them) ------------------------------------------------------
    def field_value(self, key):
        if key in self.TEXT_FIELDS:
            return getattr(self, key)
        return getattr(self.settings, key)

    def can_edit(self, key):
        return key in self.TEXT_FIELDS or key in FIT_FIELDS or not self.sweeper.busy

    def format_value(self, key, value):
        if key in self.TEXT_FIELDS:
            return value or ""
        if value is None:
            return "—"
        if key == "fit_points":
            return f"{int(value)} lowest"
        if key in INTEGER_FIELDS:
            return f"{int(value)}"
        unit = UNITS.get(key, "")
        return f"{value:.4g} {unit}".strip()

    def parse_value(self, key, text):
        if key in self.TEXT_FIELDS:
            return " ".join(text.split())
        t = text.strip().lower().replace(" ", "")
        for unit in ("od/mm", "mm", "nm", "ms", "s", "%", "lowest"):
            if t.endswith(unit):
                t = t[:-len(unit)]
                if unit == "ms":
                    t = str(float(t) / 1000)
                break
        value = float(t)
        if not math.isfinite(value):
            raise ValueError(text)
        return value

    def apply_value(self, key, value):
        if key in self.TEXT_FIELDS:
            setattr(self, key, value)
            return
        low, high = LIMITS.get(key, (-math.inf, math.inf))
        if not low <= value <= high:
            self.say(f"{LABELS[key]}: {value:g} is outside {low:g}–{high:g}", WARN)
            return
        setattr(self.settings, key, int(round(value)) if key in INTEGER_FIELDS else value)
        self.save_settings()

    def laser_label(self, name, long=False):
        """"SuperK", "Cobolt 638 nm" (long: with its S/N), else the device's name."""
        d = self.sweeper.client.device(name) or {}
        if d.get("driver") == "superk_laser":
            return "SuperK"
        if d.get("driver") == "cobolt_laser":
            nm = (d.get("values") or {}).get("wavelength")
            serial = str((d.get("options") or {}).get("serial") or name.rpartition("_")[2])
            base = f"Cobolt {nm:g} nm" if nm else "Cobolt"
            return f"{base}  ({serial})" if long or not nm else base
        return name or "none"

    def laser_state(self, name):
        """(what the laser says, its color): emission ON / off / between states, or its status."""
        status = self.sweeper.client.status(name)
        if status != "ok":
            return STATUS_TEXT.get(status, status), STATUS_COLORS.get(status, LABEL)
        on = (self.sweeper.client.device(name) or {}).get("values", {}).get("emission")
        return (("ON", GOOD) if on == 1 else ("off", LABEL) if on == 0
                else ("between states…", PENDING))   # e.g. ramping up after "on"

    def choose_laser(self, name):
        self.laser_menu = None
        try:
            self.sweeper.set_laser(name)
        except SweepError as e:
            self.say(str(e), WARN)
            return
        self.save_settings()
        ref = self.sweeper.power_run
        if ref is not None and len(ref) and run_laser(ref) and run_laser(ref) != name:
            self.say(f"laser: {self.laser_label(name)} — the power run was measured with "
                     f"{self.laser_label(run_laser(ref))}: run a power sweep before counts", WARN)
        else:
            self.say(f"laser: {self.laser_label(name, long=True)}")

    def set_spacing(self, spacing):
        if not self.sweeper.busy:
            self.settings.spacing = spacing
            self.save_settings()

    def set_light(self, light):
        """Laser (ours, turned on and off by the sweep) or By hand (power_sweep.py, MANUAL LIGHT)."""
        try:
            self.sweeper.set_manual_light(light == "manual")
        except SweepError as e:
            self.say(str(e), WARN)
            return
        self.laser_menu = None
        self.save_settings()
        if light == "manual":
            self.say("light by hand: turn your lasers on in Canvas Lab — every laser that's on is "
                     "turned off when a sweep ends")

    # --- Sweeps -----------------------------------------------------------------------------
    def run_power(self):
        self._start("power", lambda: self.sweeper.start_power(dataclasses.replace(self.settings)))

    def run_counts(self):
        self._start("counts", lambda: self.sweeper.start_counts(dataclasses.replace(self.settings)))

    def run_both(self):
        self._start("power", lambda: self.sweeper.start_both(dataclasses.replace(self.settings)))

    def _start(self, tab, go):
        """A run button: stop the sweep under way, else start this one (on its tab)."""
        if self.sweeper.busy:
            self.sweeper.stop()
            return
        self.commit_edit()
        self.tab, self.note = tab, None                 # its plot, and no word left from the last run
        try:
            go()
        except SweepError as e:
            self.say(str(e), WARN)

    def update(self):
        sw = self.sweeper
        if sw.state != self.last_state:
            if sw.state in ("done", "stopped", "error"):
                self.say(sw.message, GOOD if sw.state == "done" else WARN)
            self.last_state = sw.state
        if sw.busy and sw.kind != self.tab and sw.kind == "counts":
            self.tab = "counts"                         # Run both: follow it onto the counts tab

    def fit(self, run=None):
        """The linear fit of a counts run (default: the newest), power in W; None if too few points."""
        run = run or self.sweeper.counts_run
        if run is None or len(run) < 2:
            return None
        s = self.settings
        return linear_fit(run.column("power_W"), run.column("count_rate"), s.fit_points, s.fit_tolerance_pct / 100)

    def shown_run(self, tab=None):
        tab = tab or self.tab
        return self.sweeper.power_run if tab == "power" else self.sweeper.counts_run

    # --- Saving and loading -----------------------------------------------------------------
    def save(self):
        run = self.shown_run()
        if run is None or not len(run):
            self.say("nothing to save yet — run a sweep first", WARN)
            return
        if self.sweeper.busy and self.sweeper.kind == run.kind:
            self.say("it's still running — save when it's done (or stopped)", WARN)
            return
        if run.kind == "counts":                        # the fit as it stands, in its header
            fit = self.fit(run)
            for k in ("fit_slope_counts_per_W", "fit_offset_counts", "linear_until_W", "departs_at_W"):
                run.meta.pop(k, None)
            if fit is not None:
                run.meta.update(fit_points=fit["n"], fit_tolerance_pct=self.settings.fit_tolerance_pct,
                                fit_slope_counts_per_W=fit["slope"], fit_offset_counts=fit["offset"],
                                linear_until_W=fit["linear_until"])
                if fit["departs_at"] is not None:
                    run.meta["departs_at_W"] = fit["departs_at"]
        try:
            path = save_run(run, self.sample, self.notes)
        except OSError as e:
            self.say(f"couldn't save: {e}", WARN)
            return
        extra = f" (and its power run, {run.reference.name})" if run.kind == "counts" and run.reference else ""
        self.say(f"saved {os.path.basename(path)}{extra}", GOOD)

    def choose_file(self):
        start = self.data_folder(make=False)
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            path = filedialog.askopenfilename(parent=root, title="Load a sweep", initialdir=start,
                                              filetypes=[("Sweeps", "*.csv"), ("All files", "*.*")])
            root.destroy()
        except Exception as e:                          # no Tk: say so rather than crash
            self.say(f"no file dialog: {e}", WARN)
            return
        if path:
            self.load_file(path)

    def load_file(self, path):
        if self.sweeper.busy:
            self.say("a sweep is running — load when it's done", WARN)
            return
        try:
            run = load_run(path)
        except (OSError, SweepError, ValueError) as e:
            self.say(f"couldn't load {os.path.basename(path)}: {e}", WARN)
            return
        if run.kind == "power":
            self.sweeper.power_run = run
            self.tab = "power"
            self.say(f"showing {run.name} — the counts sweep will follow its positions")
        else:
            self.sweeper.counts_run = run
            if run.reference is not None:
                self.sweeper.power_run = run.reference
            self.tab = "counts"
            self.say(f"showing {run.name}" + (f" and its power run, {run.reference.name}" if run.reference
                                               else " (its power run isn't there)"))

    def load_latest(self, at_start=False):
        """The newest saved power run: shown, and the one the counts sweep follows."""
        path = latest_power_file()
        if path is None:
            if not at_start:
                self.say("no saved power runs yet", WARN)
            return
        tab = self.tab
        self.load_file(path)
        self.tab = tab                                  # stay put (the counts tab's button)
        run = self.sweeper.power_run
        if run is not None and run.path == path:
            self.say(f"loaded the latest power run, {run.name} — the counts sweep will follow it")

    def data_folder(self, make=True):
        for run in (self.shown_run(), self.sweeper.power_run):
            if run is not None and run.path and os.path.isdir(os.path.dirname(run.path)):
                return os.path.dirname(run.path)
        today = run_folder()
        if os.path.isdir(today):
            return today
        if make:
            os.makedirs(DATA_DIR, exist_ok=True)
        return DATA_DIR

    def open_folder(self):
        try:
            os.startfile(self.data_folder())
        except (OSError, AttributeError) as e:
            self.say(f"couldn't open the folder: {e}", WARN)

    # --- Events -----------------------------------------------------------------------------
    def on_event(self, event):
        self.plots[self.tab].handle(event, self.mouse)

    def on_key(self, event):
        if event.key == pygame.K_ESCAPE and self.laser_menu is not None:
            self.laser_menu = None
            return
        if event.mod & pygame.KMOD_CTRL:
            if event.key == pygame.K_s:
                self.commit_edit()
                self.save()
            return

    def close(self):
        self.sweeper.close()

    def status_line(self):
        sw = self.sweeper
        if sw.busy:
            return sw.phase, PENDING, ""
        if not sw.client.connected:
            return STATUS_TEXT["offline"], LABEL, ""
        run = self.shown_run()
        right = f"{run.name}" if run is not None and run.path else ""
        return "", LABEL, right

    # --- Drawing ----------------------------------------------------------------------------
    def draw(self, surface, area):
        self.draw_instrument(surface, pygame.Rect(area.x, area.y, area.width - PANEL_W, area.height))
        self.draw_panel(surface, pygame.Rect(area.right - PANEL_W, area.y, PANEL_W, area.height))
        if self.laser_menu is not None:
            self.draw_laser_menu(surface, area)

    def draw_laser_menu(self, surface, area):
        """The lasers on the server, above the Switch button: click one to use it."""
        self.hot.append((area.copy(), lambda: setattr(self, "laser_menu", None)))  # a click elsewhere: close
        names = self.sweeper.lasers()
        anchor, row_h = self.laser_menu, 36
        x, w = area.right - PANEL_W + PAD - 6, PANEL_W - 2 * PAD + 12
        h = 30 + row_h * max(1, len(names)) + 6
        box = pygame.Rect(x, max(area.y + 8, anchor.y - h - 6), w, h)
        pygame.draw.rect(surface, (12, 14, 18), box.move(0, 4), border_radius=8)
        pygame.draw.rect(surface, PANEL_BG, box, border_radius=8)
        pygame.draw.rect(surface, shade(PANEL_BORDER, 1.5), box, width=1, border_radius=8)
        ts = font(13, bold=True).render("USE WHICH LASER?", True, LABEL)
        surface.blit(ts, (box.x + 12, box.y + 9))
        y = box.y + 30
        if not names:
            ts = font(15).render("the server has no lasers", True, LABEL)
            surface.blit(ts, (box.x + 12, y + 8))
        current = self.sweeper.devices.get("laser")
        for name in names:
            state, color = self.laser_state(name)
            r = pygame.Rect(box.x + 6, y, w - 12, row_h - 4)
            self.button(surface, r, "", lambda n=name: self.choose_laser(n), style="go" if name == current else "plain")
            ls = font(15).render(self.laser_label(name, long=True), True, TITLE)
            surface.blit(ls, ls.get_rect(midleft=(r.x + 10, r.centery)))
            ss = font(14).render(state, True, TITLE if name == current else color)
            surface.blit(ss, ss.get_rect(midright=(r.right - 10, r.centery)))
            y += row_h

    def draw_instrument(self, surface, area):
        body = area.inflate(-2 * PAD, -2 * PAD)
        pygame.draw.rect(surface, (12, 12, 16), body.move(0, 4), border_radius=14)
        pygame.draw.rect(surface, BODY, body, border_radius=14)
        pygame.draw.rect(surface, shade(BODY, 1.6), body, width=2, border_radius=14)
        header_h = 48
        cy = body.y + header_h // 2 + 4
        connected = self.sweeper.client.connected
        led_color = STATUS_COLORS["ok" if connected else "offline"]
        led = (body.right - PAD - 6, cy)
        pygame.draw.circle(surface, shade(led_color, 0.4), led, 11)
        pygame.draw.circle(surface, led_color, led, 6)
        ts = font(22).render("Power Sweep", True, (200, 204, 218))
        title = ts.get_rect(midleft=(body.x + PAD, cy))
        surface.blit(ts, title)
        tabs_x = title.right + 24
        tabs_w = min(420, led[0] - 24 - tabs_x - 150)
        if tabs_w > 200:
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
        """(text, color, progress or None) for the header: what the shown tab's run is."""
        sw = self.sweeper
        run = self.shown_run()
        if sw.busy and sw.kind == self.tab:
            done, n = sw.progress
            if done:
                return f"RUNNING  {done} / {n}", LIVE, done / n
            if sw.phase.startswith("laser warming"):
                return f"LASER WARMING UP  ·  {sw.phase.split(': ')[-1]}", PENDING, None
            return "PREPARING", PENDING, None
        if sw.busy:
            return "WAITING (the other sweep is running)", LABEL, None
        if run is None or not len(run):
            return "NO DATA", LABEL, None
        if run.path:
            return f"FILE  {run.name}", ACCENT, None
        if sw.kind == self.tab and sw.state == "stopped":
            return f"STOPPED  ·  {len(run)} points", PENDING, None
        if sw.kind == self.tab and sw.state == "error":
            return f"ERROR  ·  {len(run)} points", WARN, None
        return f"MEASURED  ·  {len(run)} points  ·  not saved", GOOD, None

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
        sw = self.sweeper
        running_here = sw.busy and sw.kind == self.tab
        run = self.shown_run()
        if self.tab == "power":
            series = []
            if run is not None and len(run):
                series.append(Series(run.column("position_mm"), run.column("power_W") * 1e6, color=POWER_COLOR,
                                     err=run.column("power_std_W") * 1e6, mark_last=running_here))
            empty = "press RUN POWER SWEEP" if not sw.busy else ""
            if not series and not sw.busy:                 # where it would go: the positions, on the axis
                self.draw_planned(surface, screen)
        else:
            series = []
            if run is not None and len(run):
                p, c, e = run.column("power_W") * 1e6, run.column("count_rate"), run.column("count_rate_std")
                order = p.argsort() if not running_here else range(len(p))
                fit = self.fit(run) if self.show_fit else None
                if fit is not None:
                    series.append(self.fit_series(fit, c))
                series.append(Series(p[order], c[order], color=COUNTS_COLOR, err=e[order], mark_last=running_here))
            ref = sw.power_run
            empty = ("press RUN COUNTS SWEEP" if ref is not None and len(ref)
                     else "run a power sweep first (or load one)") if not sw.busy else ""
        plot = self.plots[self.tab]
        plot.draw(surface, screen, series, self.mouse if self.modal is None else (-1, -1), empty)
        if self.tab == "counts" and run is not None and len(run) and self.show_fit:
            self.draw_fit_notes(surface, plot, self.fit(run))

    def fit_series(self, fit, counts):
        """The fit's line over the measured powers (µW), stopping a little above the highest count."""
        p = fit["power"] * 1e6
        hi = p[-1]
        x = np.geomspace(max(p[0], 1e-12), hi, 80) if self.plots["counts"].x_log else np.linspace(0, hi, 80)
        y = fit["slope"] * 1e-6 * x + fit["offset"]
        keep = y <= 1.15 * np.nanmax(counts)
        return Series(x[keep], y[keep], color=FIT_COLOR, label="line", markers=False)

    def draw_fit_notes(self, surface, plot, fit):
        """The fit in words (top left), and a dashed mark where the counts leave the line."""
        if plot.rect is None:
            return
        r, f = plot.rect, font(14)
        if fit is None:
            lines = [("linear fit: needs 2 points", FIT_COLOR)]
        else:
            tol = f"{self.settings.fit_tolerance_pct:g} %"
            lines = [(f"line through the {fit['n']} lowest:  {format_si(fit['slope'] * 1e-6, 'counts/s')} per µW"
                      f"   (offset {format_si(fit['offset'], 'counts/s')})", FIT_COLOR)]
            if fit["departs_at"] is None:
                lines.append((f"linear (within {tol}) up to the highest point, "
                              f"{format_si(fit['linear_until'], 'W')}", GOOD))
            else:
                lines.append((f"leaves the line (by > {tol}) from {format_si(fit['departs_at'], 'W')}"
                              f"  —  linear up to {format_si(fit['linear_until'], 'W')}", WARN))
                x0, x1 = plot.x_px(fit["linear_until"] * 1e6), plot.x_px(fit["departs_at"] * 1e6)
                if x0 is not None and x1 is not None and r.x <= (mid := round((x0 + x1) / 2)) < r.right:
                    for y in range(r.y, r.bottom, 10):          # dashed, between the last linear point and the next
                        pygame.draw.line(surface, shade(WARN, 0.8), (mid, y), (mid, min(y + 5, r.bottom - 1)))
        y = r.y + 8
        for text, color in lines:
            ts = f.render(text, True, color)
            pygame.draw.rect(surface, (12, 14, 18), ts.get_rect(topleft=(r.x + 10, y)).inflate(10, 4),
                             border_radius=3)
            surface.blit(ts, (r.x + 10, y))
            y += ts.get_height() + 4

    def draw_planned(self, surface, screen):
        """Before any data: the planned positions as ticks along the bottom of the screen."""
        xs = self.positions()
        lo, hi = min(xs), max(xs)
        if hi <= lo:
            return
        y = screen.bottom - 14
        x0, x1 = screen.x + 74, screen.right - 22
        for v in xs:
            x = round(x0 + (v - lo) / (hi - lo) * (x1 - x0))
            pygame.draw.line(surface, shade(POWER_COLOR, 0.5), (x, y - 6), (x, y))

    # The panel: Instrument / Data for the shown tab.
    def draw_panel(self, surface, panel):
        pygame.draw.rect(surface, PANEL_BG, panel)
        pygame.draw.line(surface, PANEL_BORDER, panel.topleft, panel.bottomleft)
        x, w = panel.x + PAD, panel.width - 2 * PAD
        sub = self.panel_tab[self.tab]
        y = self.tabs(surface, x, panel.y + 12, w, PANEL_TABS, sub,
                      lambda key: self.panel_tab.__setitem__(self.tab, key))
        if sub == "data":
            self.draw_data_tab(surface, x, y, w)
        elif self.tab == "power":
            self.draw_power_tab(surface, x, y, w)
        else:
            self.draw_counts_tab(surface, x, y, w)

    def run_button(self, surface, rect, kind, label, callback):
        sw = self.sweeper
        running = sw.busy and sw.kind == kind
        done, n = sw.progress
        self.progress_button(surface, rect, label, callback, running=running,
                             progress=done / n if n else 0.0,
                             running_label=f"POINT {done} / {n}   ·   stop" if done else f"{sw.phase.upper()}   ·   stop",
                             enabled=sw.client.connected and not sw.busy)

    def draw_power_tab(self, surface, x, y, w):
        ok = not self.sweeper.busy
        self.run_button(surface, pygame.Rect(x, y, w, 48), "power", "RUN POWER SWEEP", self.run_power)
        y += 48 + 16
        s = self.settings
        y = self.section(surface, "POSITIONS", x, y, w)
        y = self.field_row(surface, "start_mm", "Start", x, y, w, locked=not ok)
        y = self.field_row(surface, "stop_mm", "Stop", x, y, w, locked=not ok)
        y = self.field_row(surface, "points", "Points", x, y, w, locked=not ok)
        y = self.choice_row(surface, "Spacing", SPACINGS, s.spacing, self.set_spacing, x, y, w, ok)
        if s.spacing == "power":
            y = self.field_row(surface, "od_per_mm", "OD per mm", x, y, w, locked=not ok)
        else:
            y = self.text_row(surface, "Step", f"{abs(s.stop_mm - s.start_mm) / max(1, s.points - 1):.3g} mm",
                              x, y, w)
        y += 10
        y = self.section(surface, "MEASUREMENT", x, y, w)
        line = self.sweeper.laser_line()
        manual = self.sweeper.manual_light
        if line:                                        # a Cobolt: its own line (the band is left alone)
            y = self.text_row(surface, "Wavelength", f"{line:g} nm  (the laser's)", x, y, w)
        else:                                           # by hand: only the meter's (effective) wavelength
            y = self.field_row(surface, "wavelength_nm", "Meter wavelength" if manual else "Wavelength",
                               x, y, w, locked=not ok)
        y = self.field_row(surface, "settle_s", "Settle", x, y, w, locked=not ok)
        y = self.field_row(surface, "warmup_s", "Laser warm-up", x, y, w, locked=not ok or manual)
        y = self.field_row(surface, "power_samples", "Samples / point", x, y, w, locked=not ok)
        y += 10
        y = self.section(surface, "DEVICES", x, y, w)
        y = self.device_row(surface, "stage", x, y, w)
        y = self.device_row(surface, "meter", x, y, w)
        y = self.device_row(surface, "mirror", x, y, w)
        y = self.choice_row(surface, "Light", LIGHTS, "manual" if self.sweeper.manual_light else "laser",
                            self.set_light, x, y, w, ok)
        self.laser_row(surface, x, y, w)

    def draw_counts_tab(self, surface, x, y, w):
        ok = not self.sweeper.busy
        sw = self.sweeper
        ref = sw.power_run
        have_ref = ref is not None and len(ref) > 0
        self.run_button(surface, pygame.Rect(x, y, w, 48), "counts", "RUN COUNTS SWEEP", self.run_counts)
        y += 48 + 8
        both_running = sw.busy and sw.kind == "power"
        self.button(surface, pygame.Rect(x, y, w, 32), "Run both: power, then counts", self.run_both,
                    enabled=sw.client.connected and not sw.busy, size=15)
        y += 32 + 16
        y = self.section(surface, "FOLLOWS THE POWER SWEEP", x, y, w)
        if have_ref:
            y = self.text_row(surface, "Power run", ref.name if ref.path else "this session's (not saved)", x, y, w,
                              color=ACCENT if ref.path else TITLE)
            xs = ref.column("target_mm")
            y = self.text_row(surface, "Positions", f"{len(ref)},  {xs[0]:g} to {xs[-1]:g} mm", x, y, w)
            p = ref.column("power_W")
            y = self.text_row(surface, "Power", f"{format_si(min(p), 'W', 3)} – {format_si(max(p), 'W', 3)}", x, y, w)
            wl = ref.meta.get("wavelength_nm")
            used = run_laser(ref)
            y = self.text_row(surface, "Wavelength", (f"{wl:g} nm" if isinstance(wl, float) else "—")
                              + (f",  {self.laser_label(used)}" if used else ""), x, y, w)
        else:
            y = self.text_row(surface, "Power run", "running…" if both_running else "none yet", x, y, w,
                              color=LABEL)
            if not both_running:
                self.button(surface, pygame.Rect(x, y + 6, w, 32), "Load the latest power run", self.load_latest,
                            enabled=ok, size=15)
            y += 3 * ROW_H
        y += 10
        y = self.section(surface, "MEASUREMENT", x, y, w)
        y = self.field_row(surface, "gate_s", "Gate", x, y, w, locked=not ok)
        y = self.field_row(surface, "count_samples", "Samples / point", x, y, w, locked=not ok)
        y = self.field_row(surface, "settle_s", "Settle", x, y, w, locked=not ok)
        y = self.field_row(surface, "warmup_s", "Laser warm-up", x, y, w, locked=not ok or sw.manual_light)
        y += 10
        y = self.section(surface, "DEVICES", x, y, w)
        y = self.device_row(surface, "pda", x, y, w)
        y = self.device_row(surface, "mirror", x, y, w)
        y = self.choice_row(surface, "Light", LIGHTS, "manual" if sw.manual_light else "laser",
                            self.set_light, x, y, w, ok)
        self.laser_row(surface, x, y, w)

    def laser_row(self, surface, x, y, w):
        """Laser: which one and whether it's on, and Switch (a list of the server's lasers).
        By hand (manual light): Lasers on, the ones on now."""
        sw = self.sweeper
        if sw.manual_light:
            on = sw.lasers_on()
            text = ", ".join(self.laser_label(n) for n in on) if on else "none — turn yours on in Canvas Lab"
            return self.text_row(surface, "Lasers on", text, x, y, w, color=GOOD if on else WARN)
        name = sw.devices.get("laser") or ""
        button = pygame.Rect(x + w - 62, y + 3, 62, ROW_H - 6)
        self.button(surface, button, "Switch", lambda: setattr(self, "laser_menu", button.copy()),
                    enabled=not sw.busy and sw.client.connected, size=14)
        ls = font(16).render("Laser", True, LABEL)
        surface.blit(ls, ls.get_rect(midleft=(x, y + ROW_H // 2)))
        state, color = self.laser_state(name) if name else ("none", LABEL)
        f = font(16)
        room = w - ls.get_width() - 16 - button.width - 10
        ss = f.render(clip_text(state, f, room // 2), True, color)
        ns = f.render(clip_text(self.laser_label(name), f, room - ss.get_width() - 10), True, TITLE)
        right = button.x - 10
        surface.blit(ss, ss.get_rect(midright=(right, y + ROW_H // 2)))
        surface.blit(ns, ns.get_rect(midright=(right - ss.get_width() - 10, y + ROW_H // 2)))
        return y + ROW_H

    def device_row(self, surface, role, x, y, w):
        """A device's name and what it says now (its status if it isn't running)."""
        sw = self.sweeper
        label = {"stage": "ND stage", "meter": "PM100D", "pda": "PDA45", "mirror": "Mirror", "laser": "Laser"}[role]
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
        elif role == "meter":
            text = format_si(v.get("power"), "W")
        elif role == "pda":
            text = format_si(v.get("count_rate"), "counts/s")
            if v.get("overflows"):
                text, color = text + "  OVERFLOW", WARN
        elif role == "mirror":
            if v.get("is_up") is None:
                text, color = "unknown — sync it on the canvas", WARN
            else:
                text = f"{'up' if v['is_up'] else 'down'}  ({v.get('position', '')})"
        else:
            on = v.get("emission")
            text, color = (("emission ON", GOOD) if on == 1 else ("emission off", LABEL) if on == 0
                           else ("between states…", PENDING))           # e.g. ramping up after "on"
        return self.text_row(surface, label, text, x, y, w, color=color)

    def draw_data_tab(self, surface, x, y, w):
        run = self.shown_run()
        half = (w - 10) // 2
        y = self.section(surface, "SHOWN", x, y, w)
        if run is not None and len(run):
            y = self.text_row(surface, "Run", run.name if run.path else "this session's (not saved)", x, y, w,
                              color=ACCENT if run.path else TITLE)
            started = str(run.meta.get("started", ""))
            wl = run.meta.get("wavelength_nm")
            y = self.text_row(surface, "Taken", f"{started[5:16].replace('T', ' ')}"
                              + (f"   {wl:g} nm" if isinstance(wl, float) else ""), x, y, w)
            if run.kind == "power":
                dark = format_si(run.meta.get("dark_W"), "W") if "dark_W" in run.meta else "—"
            else:
                dark = (format_si(run.meta.get("dark_count_rate"), "counts/s")
                        if "dark_count_rate" in run.meta else "—")
            y = self.text_row(surface, "Dark (subtracted)", dark, x, y, w)
        else:
            y = self.text_row(surface, "Run", "nothing yet", x, y, w, color=LABEL)
            y += 2 * ROW_H
        self.button(surface, pygame.Rect(x, y + 4, w, 34), "Load the latest power run", self.load_latest,
                    enabled=not self.sweeper.busy, size=15)
        y += 34 + 8
        self.button(surface, pygame.Rect(x, y + 4, half, 34), "Load…", self.choose_file, size=15)
        self.button(surface, pygame.Rect(x + half + 10, y + 4, w - half - 10, 34), "Open folder", self.open_folder,
                    size=15)
        y += 34 + 20

        y = self.section(surface, "SAVE", x, y, w)
        y = self.text_field_row(surface, "sample", "Name", "sweep", x, y, w)
        y = self.text_field_row(surface, "notes", "Notes", "—", x, y, w)
        can_save = run is not None and len(run) > 0 and not (self.sweeper.busy and self.sweeper.kind == run.kind)
        label = "Save power run   Ctrl+S" if self.tab == "power" else "Save counts run   Ctrl+S"
        self.button(surface, pygame.Rect(x, y + 4, w, 36), label, self.save, style="go", enabled=can_save)
        y += 36 + 10
        if self.tab == "counts":
            ts = font(13).render("saves its power run too, if it isn't saved yet", True, AXIS_TEXT)
            surface.blit(ts, (x, y))
            y += 22
        y += 8

        if self.tab == "counts":
            y = self.section(surface, "LINEAR FIT", x, y, w)
            y = self.toggle_row(surface, "Show the fit", self.show_fit, False,
                                lambda: setattr(self, "show_fit", not self.show_fit), x, y, w)
            y = self.field_row(surface, "fit_points", "Fit through", x, y, w)
            y = self.field_row(surface, "fit_tolerance_pct", "Off the line by", x, y, w)
            fit = self.fit(run)
            text = "—" if fit is None else (f"to {format_si(fit['linear_until'], 'W')}"
                                            + ("  (all of it)" if fit["departs_at"] is None else ""))
            y = self.text_row(surface, "Linear", text, x, y, w, color=LABEL if fit is None else VALUE)
            y += 8
        y = self.section(surface, "DISPLAY", x, y, w)
        plot = self.plots[self.tab]
        if self.tab == "counts":
            y = self.toggle_row(surface, "Log power axis", plot.x_log, False,
                                lambda: plot.set_log(x_log=not plot.x_log), x, y, w)
        name = "Log power axis" if self.tab == "power" else "Log counts axis"
        y = self.toggle_row(surface, name, plot.y_log, False, lambda: plot.set_log(y_log=not plot.y_log), x, y, w)
        ts = font(13).render("drag, wheel: zoom · right-drag: pan · 2× click: all", True, AXIS_TEXT)
        surface.blit(ts, (x, y + 6))


def main():
    parser = argparse.ArgumentParser(description="Power vs ND position, then counts vs power.")
    parser.add_argument("--sim", action="store_true",
                        help=f"pretend hardware: devices_sim.json on its own server (port {SIM_PORT})")
    for role, name in DEVICES.items():
        parser.add_argument(f"--{role}", default=None if role == "laser" else name,
                            help=f"the {role}'s device name (default {name}"
                                 + (", or the one chosen last time)" if role == "laser" else ")"))
    args = parser.parse_args()
    devices = {role: getattr(args, role) for role in DEVICES if getattr(args, role) is not None}
    App(Sweeper(devices), sim=args.sim, laser_fixed=args.laser is not None).run()


if __name__ == "__main__":
    main()
