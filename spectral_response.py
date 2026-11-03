"""spectral_response.py — the PDA45's spectral response from one power per wavelength:
the engine of the Spectral Response window (spectral_response_gui.py), and usable
from scripts. The same measurement, and the same files, as
scripts/spectral_response_quick.py:

    from spectral_response import Settings, Responder

    responder = Responder().connect()             # waits for the instrument server
    run = responder.measure(Settings(wavelengths="450:700:10", target_mW=0.02),
                            name="dye A", folder="reflective cap")
    print(run.path)                               # saved as it goes: …/quick_450-700nm_dye A_<time>.csv
    responder.close()

Like the canvas, it talks to the instrument server (starting it if it isn't
running) and never holds a device itself. Devices, by their devices.json names
(DEVICES): the ND stage "zaber", the power meter "pm100d", the detector
"pda45", the excitation band "band", the detection flip mirror "flipper", the
laser "superk". The steps on the bench are bench.Bench's.

THE MEASUREMENT — the PDA45 is linear in power (detector_spectral_response.py
showed it), so one well-measured power per wavelength gives the slope, once
both zero levels are taken off:
1. Dark, laser off (turned off if it's on): the PDA45's dark count rate
   (dark_points readings, mirror down), then the PM100D's zero at every
   wavelength of the series (zero_samples each, mirror up — the meter divides
   its photocurrent by the sensor's responsivity at its correction wavelength,
   so the zero in mW is different at each one).
2. The band to the first wavelength, the ND stage to where the calibration
   (scripts/power_to_position.py) puts target_mW; laser on (at power_level_pct,
   if set), then warmup_s of watching the power (the trace is kept). It stays
   on for the whole series.
3. At each wavelength, mirror up: the band (width_nm wide) and the meter's
   wavelength, then the ND stage moved until the power is within tolerance_pct
   of target_mW (the calibration's slope gives the step; at most MAX_ND_STEPS
   tries; the measured power is what counts), and the power read. A power over
   max_power_factor × the target skips the wavelength (never flood the
   detector). Mirror down: `points` PDA45 readings. Mirror up: the power again,
   so laser drift between the two is bracketed.

   response = (counts - dark) / (mean of the two powers - zero)   counts/s per mW
   and per photon (÷ photons/s in 1 mW at that wavelength).

The mirror is only flipped down once the power is on target, so the PDA45 never
sees the light while the ND stage is hunting. The laser goes off at the end
(after a stop or an error too) unless leave_laser_on; the mirror goes back
where it was. With devices["laser"] = "" the laser is left alone: it must be
off for the dark, and measure() asks for it to be turned on (on_prompt).

SAVING — as it goes, like the script: each run gets its own folder,
experiments/spectral_response_quick/[folder/]quick_<first>-<last>nm[_name]_<time>/,
holding <the same name>.csv (one row per wavelength, rewritten after each — the
file Quantum Yield and the Graphs read), and at the end .xlsx (data, dark,
settings, warmup sheets) and .png. load_run() reads a run back (the .xlsx's
sheets too, when it's there); latest_run_file() finds the newest.
"""

import csv
import math
import os
import re
import sys
import time
from dataclasses import dataclass, fields
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "scripts"))
from bench import METER_PERIOD_S, Bench, BenchError  # noqa: E402
import canvas_run  # noqa: E402
import power_to_position  # noqa: E402
from spectral_response_quick import (DATA_FOLDER, MAX_ND_STEPS, METER_SETTLE_S, PHOTONS_PER_MW_NM,  # noqa: E402
                                     PLOT, nd_step, parse_wavelengths, save_plot, write_csv, write_xlsx)

DEVICES = {"stage": "zaber", "meter": "pm100d", "pda": "pda45", "band": "band",
           "mirror": "flipper", "laser": "superk"}
DATA_DIR = os.path.join(HERE, "experiments", DATA_FOLDER)
ResponseError = BenchError
PROMPT_LASER_ON = "Dark readings done. Turn the laser ON, then carry on."


@dataclass
class Settings:
    wavelengths: str = "450:700:10"     # nm: first:last:step and/or a comma list
    target_mW: float = 0.02             # the power at each wavelength
    tolerance_pct: float = 10.0         # how close to the target is close enough
    max_power_factor: float = 2.0       # over this × the target: skip the wavelength rather than flip down
    width_nm: float = 10.0              # the band's width
    points: int = 3                     # PDA45 readings per wavelength
    gate_s: float = 0.0                 # the PDA45's gate (0: leave it as it is)
    dark_points: int = 5                # PDA45 readings for the dark rate
    power_samples: int = 5              # PM100D readings averaged per power
    zero_samples: int = 10              # PM100D readings averaged for each meter zero
    warmup_s: float = 10.0              # watching the power after emission on, before measuring
    settle_s: float = 0.3               # after each move, before reading
    power_level_pct: float = 0.0        # the laser's setpoint (0: leave it as it is)
    leave_laser_on: bool = False        # don't turn emission off at the end


SETTINGS_FIELDS = [f.name for f in fields(Settings)]


class Run:
    """One spectral-response run: a row per wavelength (dicts of COLUMNS), the
    dark, the meter zeros, the warm-up trace and the settings sheet."""

    def __init__(self, settings=None, wavelengths=()):
        self.settings = dict(settings or {})    # the .xlsx's settings sheet
        self.wavelengths = list(wavelengths)    # planned
        self.rows = []                          # appended to as it goes (read with list(run.rows))
        self.dark = {}                          # count_rate, count_rate_std, voltage_V …
        self.zeros = {}                         # {nm: (mW, std)}
        self.warmup = []                        # [(s since emission on, mW)]
        self.path = None                        # its .csv (None until the run's folder is made)

    def column(self, name):
        return np.array([_number(r.get(name)) for r in list(self.rows)], dtype=float)

    def __len__(self):
        return len(self.rows)

    @property
    def name(self):
        return os.path.splitext(os.path.basename(self.path))[0] if self.path else "not saved"

    @property
    def folder(self):
        return os.path.dirname(self.path) if self.path else None


def _number(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def now():
    return datetime.now().isoformat(sep=" ", timespec="seconds")


# ---- Saving and loading -----------------------------------------------------------------------
def _safe(text):
    return "".join(c for c in text.strip() if c not in '\\/:*?"<>|').strip(" .")


def start_files(run, s, name="", folder=""):
    """The run's own folder and its (empty) .csv, from the start, so a Graph sees a
    run, not a group; the label it has in a Graph's legend. Sets run.path."""
    out_dir = os.path.join(DATA_DIR, _safe(folder)) if _safe(folder) else DATA_DIR
    os.makedirs(out_dir, exist_ok=True)
    canvas_run.update_folder_file(out_dir, plot=canvas_run.plot_spec(PLOT))
    started = datetime.now()
    nms = run.wavelengths
    label = f"_{_safe(name)}" if _safe(name) else ""
    run_name = f"quick_{min(nms):g}-{max(nms):g}nm{label}_{started:%Y%m%d_%H%M%S}"
    run_dir = os.path.join(out_dir, run_name)
    os.makedirs(run_dir, exist_ok=True)
    run.path = os.path.join(run_dir, run_name + ".csv")
    write_csv([], run.path)
    legend = " · ".join(t for t in (_safe(folder), name.strip(), f"{s.target_mW:g} mW") if t)
    canvas_run.update_folder_file(run_dir, runs={os.path.basename(run.path): legend})


def save_rows(run):
    write_csv(list(run.rows), run.path)


def finish_files(run):
    """The .csv once more, the .xlsx and the .png beside it. Returns what was
    written, and a word on what wasn't (no openpyxl)."""
    base = os.path.splitext(run.path)[0]
    rows = list(run.rows)
    write_csv(rows, run.path)
    written, problem = [run.path], ""
    try:
        write_xlsx(rows, run.dark, run.zeros, run.settings, run.warmup, base + ".xlsx")
        written.append(base + ".xlsx")
    except ImportError:
        problem = "no openpyxl (pip install openpyxl) — the data is in the .csv only"
    try:
        if save_plot(rows, run.settings, base + ".png"):
            written.append(base + ".png")
    except ImportError:
        pass
    return written, problem


def latest_run_file(folder=None):
    """The newest run's .csv under folder (default: all of them), by the time in its name, or None."""
    found = []
    for root, _, files in os.walk(folder or DATA_DIR):
        for f in files:
            m = re.match(r"quick_.*_(\d{8}_\d{6})\.csv$", f)
            if m:
                found.append((m.group(1), os.path.join(root, f)))
    return max(found)[1] if found else None


def load_run(path):
    """A saved run back as a Run: the .csv's rows, and — when the .xlsx beside it is
    there (and openpyxl) — its dark, meter zeros, settings and warm-up."""
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if "wavelength_nm" not in (reader.fieldnames or []):
            raise ResponseError(f"{os.path.basename(path)}: not a spectral response run (no wavelength_nm column)")
        rows = []
        for row in reader:
            out = {}
            for k, v in row.items():
                if v in (None, ""):
                    continue
                out[k] = v if k in ("time", "note") else _number(v)
            rows.append(out)
    run = Run()
    run.rows = rows
    run.path = os.path.abspath(path)
    run.wavelengths = [r["wavelength_nm"] for r in rows if "wavelength_nm" in r]
    xlsx = os.path.splitext(path)[0] + ".xlsx"
    if os.path.exists(xlsx):
        try:
            _read_xlsx(run, xlsx)
        except Exception:                           # no openpyxl, or a sheet not as expected: the .csv is enough
            pass
    return run


def _read_xlsx(run, path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    if "settings" in wb.sheetnames:
        for key, value, *_ in wb["settings"].iter_rows(values_only=True):
            if key:
                run.settings[str(key)] = value
    if "dark" in wb.sheetnames:
        rows = list(wb["dark"].iter_rows(values_only=True))
        for label, value, std, *_ in [r + (None,) * 3 for r in rows]:
            if label == "PDA45 count rate (counts/s)":
                run.dark.update(count_rate=value, count_rate_std=std)
            elif label == "PDA45 voltage (V)":
                run.dark.update(voltage_V=value, voltage_std_V=std)
            elif isinstance(label, (int, float)) and isinstance(value, (int, float)):
                run.zeros[float(label)] = (float(value), std)
    if "warmup" in wb.sheetnames:
        run.warmup = [(float(t), float(p)) for t, p, *_ in wb["warmup"].iter_rows(min_row=2, values_only=True)
                      if isinstance(t, (int, float)) and isinstance(p, (int, float))]
    wb.close()


# ---- The measurement ---------------------------------------------------------------------------
class Responder(Bench):
    """Runs the spectral response over its own instrument-server connection.
    measure() blocks (scripts); start_measure() runs it on a thread (the window) —
    watch state, phase, progress, run, and prompt (a question for the user while
    it waits: answer() carries on, stop() gives up)."""

    CLIENT_NAME = "spectral_response"
    THREAD_NAME = "spectral response"
    DONE = "spectral response done"
    STOPPED = "spectral response stopped — the wavelengths so far are saved"

    def __init__(self, devices=None, client=None):
        super().__init__(dict(DEVICES, **(devices or {})), client)
        self.run = None                 # the newest run, growing a row per wavelength
        self.prompt = ""                # a question for the user while the run waits for the answer
        self.saved = []                 # the files the last run wrote at its end
        self.save_problem = ""
        self._answered = False

    # --- On a thread (the window) ------------------------------------------------------
    def start_measure(self, settings, name="", folder="", notes=""):
        self.check(settings)
        self._launch("response", lambda: self.measure(settings, name, folder, notes, on_prompt=self._ask))

    def answer(self):
        """The user did what the prompt asked."""
        self._answered, self.prompt = True, ""

    def _ask(self, text):
        self._answered, self.prompt = False, text
        try:
            while not self._answered:
                self._sleep(0.05)
        finally:
            self.prompt = ""

    # --- Blocking -----------------------------------------------------------------------
    @staticmethod
    def check(s):
        """The settings' wavelengths (raises ResponseError with what's wrong)."""
        try:
            nms = parse_wavelengths(s.wavelengths)
        except ValueError as e:
            raise ResponseError(f"wavelengths: {e}") from None
        if s.target_mW <= 0:
            raise ResponseError("the target power must be > 0")
        if s.points < 1 or s.dark_points < 1:
            raise ResponseError("readings per wavelength and dark readings must be at least 1")
        return nms

    def measure(self, s, name="", folder="", notes="", on_prompt=None):
        """The whole run (see THE MEASUREMENT); saved as it goes. Returns the Run.
        on_prompt(text): wait for the user (no laser of ours); default: input()."""
        self.kind = "response"
        nms = self.check(s)
        laser = self.devices.get("laser")
        self._need(*[r for r in ("stage", "meter", "pda", "band", "mirror", "laser") if self.devices.get(r)])
        if self.values("stage").get("homed") != 1:
            raise ResponseError(f"{self.devices['stage']} isn't homed — home it on the canvas first")
        was_up = self._mirror_known()
        target = self.param("stage", "target")
        low = max(_number(target.get("min")) if target.get("min") is not None else -math.inf,
                  power_to_position.VALID_MM[0])
        high = min(_number(target.get("max")) if target.get("max") is not None else math.inf,
                   power_to_position.VALID_MM[1])

        if s.gate_s > 0:
            self.client.forget(self.devices["pda"], "gate")
            self.client.set(self.devices["pda"], "gate", float(s.gate_s))
            self._wait(lambda: abs((self.param("pda", "gate").get("value") or 0) - s.gate_s) < 1e-6, 5.0,
                       f"{self.devices['pda']}'s gate")
        gate = self.param("pda", "gate").get("value") or 0.2

        run = Run(wavelengths=nms)
        run.settings = {"started": now(), "wavelengths_nm": ", ".join(f"{w:g}" for w in nms),
                        "target_mW": s.target_mW, "tolerance_pct": s.tolerance_pct, "width_nm": s.width_nm,
                        "pda_points": s.points, "pda_gate_s": gate, "power_samples": s.power_samples,
                        "dark_points": s.dark_points, "zero_samples": s.zero_samples,
                        "warmup_s": s.warmup_s, "settle_s": s.settle_s,
                        "nd_slope_dex_per_mm": power_to_position.SLOPE, "nd_range_mm": f"{low:g}–{high:g}",
                        "devices": f"stage {self.devices['stage']}, meter {self.devices['meter']}, "
                                   f"mirror {self.devices['mirror']}, band {self.devices['band']}, "
                                   f"detector {self.devices['pda']}, laser {laser or '-'}",
                        "sample": name.strip(), "folder": folder.strip(), "notes": " ".join(notes.split()),
                        "app": "spectral_response_gui.py"}
        self.run, self.saved, self.save_problem = run, [], ""
        self.progress = (0, len(nms))
        start_files(run, s, name, folder)
        try:
            self._dark(run, s, nms, gate)
            self._start_laser(run, s, nms[0], on_prompt)
            for i, nm in enumerate(nms, 1):
                self.progress = (i - 1, len(nms))
                row = self._one(run, s, nm, i, len(nms), gate, low, high)
                run.rows.append(row)
                save_rows(run)
                self.progress = (i, len(nms))
        finally:
            self.prompt = ""
            self._mirror_safe()                         # off the sphere before anything else
            if laser and not s.leave_laser_on:
                self._laser_off()
            self._restore_mirror(was_up)                # down again only if no laser is on
            run.settings["finished"] = now()
            if run.rows or run.dark:
                self.phase = "writing the spreadsheet and the plot"
                self.saved, self.save_problem = finish_files(run)
        return run

    def _dark(self, run, s, nms, gate):
        """1. The laser off: the PDA45's dark (mirror down), then the meter's zero at each wavelength."""
        if self.devices.get("laser") and self.values("laser").get("emission") == 1:
            self._laser_off()
            if self.laser_problem:
                raise ResponseError(f"the laser has to be off for the dark readings — {self.laser_problem}")
            self._sleep(1.0)
        self._set_mirror(up=False)
        self.phase = "the PDA45's dark (mirror down)"
        run.dark = self._pda(s.dark_points, gate)
        run.settings.update(dark_rate=run.dark["count_rate"], dark_rate_std=run.dark["count_rate_std"],
                            dark_voltage_V=run.dark["voltage_V"])
        self._set_mirror(up=True)
        for k, nm in enumerate(nms, 1):
            self.phase = f"meter zero at {nm:g} nm ({k} / {len(nms)})"
            self._meter_wavelength(nm)
            mean, std, _ = self._samples("meter", "power", s.zero_samples, METER_PERIOD_S)
            run.zeros[nm] = (mean * 1e3, std * 1e3)

    def _start_laser(self, run, s, first, on_prompt):
        """2. The band at the first wavelength, the ND near the target; laser on; warm-up."""
        self._set_wavelength(first, width=s.width_nm)
        self._move(power_to_position.power_to_position(s.target_mW, clamp=True))
        laser = self.devices.get("laser")
        if laser:
            if s.power_level_pct > 0:
                self.client.forget(laser, "power_level")
                self.client.set(laser, "power_level", float(s.power_level_pct))
            self._laser_on()
            v = self.values("laser")
            run.settings.update({f"laser {k}": val for k, val in v.items() if isinstance(val, (int, float, str))})
            run.settings["laser power_level"] = self.param("laser", "power_level").get("value")
        else:
            self.phase = "waiting for you to turn the laser on"
            (on_prompt or (lambda text: input(text + " Press Enter… ")))(PROMPT_LASER_ON)
        self._laser_since = None
        t0 = time.monotonic()
        while (t := time.monotonic() - t0) < s.warmup_s:
            self.phase = f"laser warming up: {math.ceil(s.warmup_s - t)} s"
            v = self._fresh("meter", "power", self.values("meter").get("power"), METER_PERIOD_S)
            run.warmup.append((round(time.monotonic() - t0, 3), v["power"] * 1e3))

    def _one(self, run, s, nm, i, n, gate, low, high):
        """3. One wavelength: band + meter, power on target, counts, power again. Ends mirror up."""
        zero = run.zeros[nm][0]
        row = {"wavelength_nm": nm, "pm_zero_mW": zero, "dark_rate": run.dark.get("count_rate"),
               "dark_voltage_V": run.dark.get("voltage_V")}
        where = f"{nm:g} nm ({i} / {n})"
        self._set_wavelength(nm, meter=False, width=s.width_nm)
        self._meter_wavelength(nm)
        band = self.values("band")
        row.update(band_center_nm=band.get("actual_center"), band_width_nm=band.get("actual_width"),
                   meter_wavelength_nm=self.param("meter", "wavelength").get("value"))

        self._set_mirror(up=True)
        at = self.values("stage").get("position")
        at, steps, before = self._find_power(s, at, zero, low, high, where)
        row.update(position_mm=at, nd_steps=steps, power_before_mW=before)
        off = (before - zero) / s.target_mW - 1
        if abs(off) * 100 > s.tolerance_pct:
            row["note"] = f"power {off:+.0%} off target (ND range end?)"
        if before - zero > s.max_power_factor * s.target_mW:      # never flood the detector
            row["note"] = f"skipped: {before:.3g} mW is over {s.max_power_factor:g}× the target"
            row["time"] = now()
            return row

        self._set_mirror(up=False)
        self.phase = f"{where}: counts (mirror down)"
        row.update(self._pda(s.points, gate))
        self._set_mirror(up=True)
        self.phase = f"{where}: power again"
        self._sleep(s.settle_s)
        after = self._samples("meter", "power", s.power_samples, METER_PERIOD_S)[0] * 1e3

        power = (before + after) / 2 - zero
        row.update(power_after_mW=after, power_net_mW=power, time=now(),
                   power_drift_pct=(after - before) / before * 100 if before else None)
        dark = run.dark
        if row.get("count_rate") is not None and dark.get("count_rate") is not None and power > 0:
            row["count_net"] = row["count_rate"] - dark["count_rate"]
            row["response_per_mW"] = row["count_net"] / power
            row["photons_per_s"] = power * nm * PHOTONS_PER_MW_NM
            row["response_per_photon"] = row["count_net"] / row["photons_per_s"]
        if row.get("voltage_V") is not None and dark.get("voltage_V") is not None and power > 0:
            row["voltage_per_mW"] = (row["voltage_V"] - dark["voltage_V"]) / power
        return row

    def _find_power(self, s, at, zero, low, high, where):
        """Move the ND stage until (power - zero) is within tolerance of the target.
        Returns (position, steps, power mW) — the power is the raw reading."""
        mw = math.nan
        for step in range(1, MAX_ND_STEPS + 1):
            self.phase = f"{where}: power to {s.target_mW:g} mW (ND step {step})"
            self._sleep(s.settle_s)
            mw = self._samples("meter", "power", s.power_samples, METER_PERIOD_S)[0] * 1e3
            net = mw - zero
            if net > 0 and abs(net / s.target_mW - 1) * 100 <= s.tolerance_pct:
                return at, step, mw
            if net <= 0:
                raise ResponseError(f"no power on the meter at {at:.3f} mm ({mw:.3g} mW, zero {zero:.3g}) — "
                                    f"is the laser on and the beam reaching the meter?")
            new = nd_step(at, net, s.target_mW, low, high)
            if abs(new - at) < 0.005:                   # at the end of the stage's range
                return at, step, mw
            at = self._move(new)
        return at, MAX_ND_STEPS, mw

    def _meter_wavelength(self, nm):
        """The meter's correction wavelength, and wait until it says so."""
        meter = self.devices["meter"]
        self.client.forget(meter, "wavelength")
        self.client.set(meter, "wavelength", float(nm))
        try:
            self._wait(lambda: abs((self.param("meter", "wavelength").get("value") or 0) - nm) < 0.5, 5.0,
                       f"{meter}'s wavelength")
        except ResponseError:
            got = self.param("meter", "wavelength").get("value")
            raise ResponseError(f"{meter} didn't take {nm:g} nm (it's at {got}) — outside the sensor's range?") \
                from None
        self._sleep(METER_SETTLE_S)

    def _pda(self, n, gate):
        """n fresh PDA45 readings: mean / std of count rate and voltage, the worst overflows / clipped."""
        key = "count_rate" if self.values("pda").get("count_rate") is not None else "voltage"
        period = gate + 0.05
        last = self._fresh("pda", key, self.values("pda").get(key), period)[key]   # the one under way
        got = []
        for _ in range(max(1, int(n))):
            v = self._fresh("pda", key, last, period)
            last = v[key]
            got.append(v)

        def stats(k):
            xs = [g[k] for g in got if g.get(k) is not None]
            if not xs:
                return None, None
            a = np.array(xs, dtype=float)
            return float(a.mean()), float(a.std(ddof=1)) if len(a) > 1 else 0.0
        rate, rate_std = stats("count_rate")
        volts, volts_std = stats("voltage")
        worst = lambda k: max((g[k] for g in got if g.get(k) is not None), default=None)   # noqa: E731
        return {"count_rate": rate, "count_rate_std": rate_std, "voltage_V": volts, "voltage_std_V": volts_std,
                "overflows": worst("overflows"), "clipped": worst("clipped")}
