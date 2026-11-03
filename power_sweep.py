"""power_sweep.py — the ND filter stage stepped through positions: the power at each
on the PM100D, then the counts at each on the PDA45. The engine of the Power Sweep
window (power_sweep_gui.py), and usable from scripts:

    from power_sweep import Settings, Sweeper, save_run

    sweeper = Sweeper().connect()                 # waits for the instrument server
    s = Settings(start_mm=90, stop_mm=60, points=20, wavelength_nm=550)
    power = sweeper.measure_power(s)              # a Run: target_mm, position_mm, power_W …
    counts = sweeper.measure_counts(s, power)     # the same positions: count_rate vs power_W
    save_run(power, name="R6G")                   # -> experiments/power_sweep/<date>/…_power.csv
    save_run(counts, name="R6G")                  # (saves its power run first, if it isn't)
    sweeper.close()

Like the canvas, it talks to the instrument server (starting it if it isn't
running) and never holds a device itself. Devices, by their devices.json names
(DEVICES): the ND stage "zaber", the power meter "pm100d", the detector
"pda45", the excitation band "band", the detection flip mirror "flipper", the
laser "superk" or a Cobolt (see WHICH LASER).

POSITIONS — from start_mm to stop_mm, `points` of them (sweep_positions):
  spacing "power"     even steps in power. The ND filter's density grows
                      linearly with position (od_per_mm, from the calibration),
                      so power is 10^(-od_per_mm * x): the powers are chosen
                      evenly between the two ends' and turned into positions —
                      big steps at the dark end, small ones at the bright end.
                      The ends are exactly start and stop; only od_per_mm is
                      needed, and a wrong one only makes the steps less even
                      (the power measured at each is what counts).
  spacing "position"  even steps in mm.

THE MIRROR — the detection flip mirror is also the shutter: up, the light goes
to the PM100D and the sphere (the PDA45) is dark; down, the other way round.
  power sweep    mirror up -> laser on -> the ND to the dimmest position -> mirror
                 down: the meter's dark (its zero) -> mirror up -> each position.
  counts sweep   mirror up -> laser on -> the PDA45's dark counts -> the ND to the
                 first position -> mirror down -> each position.
The sphere is the sensitive spot: light goes to it only at a measurement's own
ND position, never at whatever the stage was left at (bench.py, THE SPHERE IS
THE SENSITIVE SPOT). Each dark is subtracted from that sweep's readings (both
kept: *_raw columns, and the dark in the header). At the end — or after a stop
or an error — the mirror goes up to the meter first, then the laser goes off,
then the mirror goes back where it was (down only if no laser is still on). Its
position has no readback: sync it on the canvas first (It's at … / Find position).

A FRESH READING — after a move the stage settles (settle_s); then the reading
under way (it may have started mid-move) is thrown away, and `samples` new ones
are averaged: a reading counts as new when it differs from the one before (the
server's values carry no timestamp), or after a reading period with no change.

THE LASER — a sweep turns the laser's emission on itself (its emission_on
action; refused while the interlock is open), waits until the laser says it's
on, and lets it warm up (warmup_s, from when it came on — the band moves
meanwhile) before the first reading. It turns it off again at the end — after
a stop or an error too. Run both keeps it on between the two sweeps (one
warm-up). A laser already on is used as it is (no warm-up) and left on at
the end; one starting up (a Cobolt's TECs) is waited for, not asked again.
devices["laser"] = "" leaves the laser alone (another source).
Emission goes off by itself, too, if the last program on the server goes away
(the SuperK driver's rule), so a crashed window doesn't leave it on.

WHICH LASER — devices["laser"]: the SuperK or a Cobolt (Sweeper.lasers() lists
the server's; set_laser(name) picks one; the window has a Switch button). With a
Cobolt the wavelength is the laser's own line (laser_line()) and the band is left
where it is; the run's header says which laser ("laser"), and a counts sweep
won't follow a power run measured with another one.

MANUAL LIGHT — Sweeper.set_manual_light(True) (the window's Light: By hand):
the light is the user's own, turned on by hand in Canvas Lab — a SuperK
spectrum through their own filters, several Cobolts at once. No laser is turned
on or warmed up and the band isn't moved; wavelength_nm is only the PM100D's
correction (an effective wavelength). A sweep won't start with no laser on.
At the end of each sweep (Run both: of both), or after a stop or an error,
every laser that's on is turned off. The header says laser: manual and
lasers_on (the lasers on as each sweep started).

Before a sweep the band is centered on the wavelength (the SuperK) and the
PM100D's correction wavelength set to it; the stage must be homed.

SAVING (save_run / load_run) — one CSV per sweep in experiments/power_sweep/
<YYYY-MM-DD>/, named <HHMMSS>[_name]_power.csv / _counts.csv: "# key: value"
header lines (the settings, the dark, the time …), then the columns. A counts
file names its power file (power_file), so either can be loaded on its own, and
a loaded power run can be the reference for a new counts sweep.
LINEARITY (linear_fit) — a straight line through the counts run's lowest-power
points (fit_points), and the power where the counts leave it by more than
fit_tolerance_pct for good: where the detector (or the sample) stops being linear.

latest_power_file() finds the newest saved power run (the window loads it at
start, so a counts sweep can follow it without measuring the power again).
"""

import csv
import math
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from bench import METER_PERIOD_S, Bench, BenchError, Stopped  # noqa: E402,F401

DEVICES = {"stage": "zaber", "meter": "pm100d", "pda": "pda45", "band": "band",
           "mirror": "flipper", "laser": "superk"}
OD_PER_MM = 0.052096                # the ND filter's density per mm (scripts/power_to_position.py, 550 nm)
DATA_DIR = os.path.join(HERE, "experiments", "power_sweep")
SweepError = BenchError             # the name the window and scripts know

POWER_COLUMNS = ["index", "target_mm", "position_mm", "power_W", "power_std_W", "power_raw_W"]
COUNTS_COLUMNS = ["index", "target_mm", "position_mm", "power_W", "count_rate", "count_rate_std",
                  "count_rate_raw", "overflows"]



@dataclass
class Settings:
    start_mm: float = 90.0          # the first position (dark end, by default)
    stop_mm: float = 60.0           # the last
    points: int = 20
    spacing: str = "power"          # "power": even steps in power; "position": even steps in mm
    od_per_mm: float = OD_PER_MM
    wavelength_nm: float = 550.0    # the band's center and the PM100D's correction
    settle_s: float = 0.3           # after each move, before reading
    power_samples: int = 5          # PM100D readings averaged per point (and for its dark)
    count_samples: int = 3          # PDA45 gates averaged per point (and for its dark)
    gate_s: float = 0.2             # the PDA45's gate
    warmup_s: float = 5.0           # after the laser comes on, before the first reading
    fit_points: int = 3             # the linear fit: through this many lowest-power points
    fit_tolerance_pct: float = 5.0  # off the line by more than this: no longer linear


def sweep_positions(start_mm, stop_mm, points, spacing="power", od_per_mm=OD_PER_MM):
    """The positions to visit, start to stop (see POSITIONS above)."""
    n = max(2, int(points))
    if spacing != "power" or not od_per_mm > 0 or start_mm == stop_mm:
        return [start_mm + (stop_mm - start_mm) * i / (n - 1) for i in range(n)]
    dark, bright = max(start_mm, stop_mm), min(start_mm, stop_mm)      # density grows with mm
    ratio = 10 ** (od_per_mm * (dark - bright))                         # bright end's power / dark end's
    out = [dark - math.log10(1 + i * (ratio - 1) / (n - 1)) / od_per_mm for i in range(n)]
    out[0], out[-1] = dark, bright                                      # exactly, not to rounding
    return out if start_mm >= stop_mm else out[::-1]


class Run:
    """One sweep's points (rows: dicts of COLUMNS) and its header (meta)."""

    def __init__(self, kind, meta=None, reference=None):
        self.kind = kind                # "power" or "counts"
        self.meta = dict(meta or {})
        self.rows = []                  # appended to as the sweep goes (read with list(run.rows))
        self.reference = reference      # a counts run's power Run
        self.path = None                # where it's saved (or was loaded from)

    @property
    def columns(self):
        return POWER_COLUMNS if self.kind == "power" else COUNTS_COLUMNS

    def column(self, name):
        return np.array([r.get(name, np.nan) for r in list(self.rows)], dtype=float)

    def __len__(self):
        return len(self.rows)

    @property
    def name(self):
        return os.path.basename(self.path) if self.path else "not saved"


# ---- Linearity -------------------------------------------------------------------------------
def linear_fit(power, counts, n=3, tolerance=0.05):
    """A straight line (counts = slope·power + offset) through the n lowest-power
    points, and where the rest leave it. Returns None with fewer than 2 points, else
    {slope, offset, n, power, deviation (each point's (counts − line) / line, by
    power), linear_until (the highest power before the points leave the line by
    more than tolerance for good; the last point's if they never do), departs_at
    (the first power that does; None if none)}."""
    p, c = np.asarray(power, float), np.asarray(counts, float)
    ok = np.isfinite(p) & np.isfinite(c)
    p, c = p[ok], c[ok]
    order = p.argsort()
    p, c = p[order], c[order]
    n = min(max(2, int(n)), len(p))
    if n < 2 or p[n - 1] <= p[0]:
        return None
    slope, offset = np.polyfit(p[:n], c[:n], 1)
    line = slope * p + offset
    with np.errstate(divide="ignore", invalid="ignore"):
        deviation = np.where(line != 0, (c - line) / np.abs(line), np.nan)
    off = ~(np.abs(deviation) <= tolerance)             # NaN counts as off
    off[:n] = False                                     # the fitted points are the line
    departs = None
    for i in range(len(p) - 1, n - 1, -1):              # the first of the run of off points at the top
        if not off[i]:
            break
        departs = i
    return {"slope": float(slope), "offset": float(offset), "n": n, "power": p, "deviation": deviation,
            "departs_at": None if departs is None else float(p[departs]),
            "linear_until": float(p[departs - 1] if departs is not None else p[-1])}


# ---- Saving and loading ---------------------------------------------------------------------
def run_folder(when=None):
    return os.path.join(DATA_DIR, f"{when or datetime.now():%Y-%m-%d}")


def save_run(run, name="", notes="", folder=None):
    """Write a run to its CSV (see SAVING); returns the path. A counts run's
    power run is saved first if it isn't yet."""
    if run.kind == "counts" and run.reference is not None and run.reference.path is None:
        save_run(run.reference, name, notes, folder)
    started = run.meta.get("started")
    try:
        when = datetime.fromisoformat(started) if started else datetime.now()
    except ValueError:
        when = datetime.now()
    folder = folder or run_folder(when)
    os.makedirs(folder, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name.strip()).strip("_")
    base = f"{when:%H%M%S}{'_' + safe if safe else ''}_{run.kind}"
    path = os.path.join(folder, base + ".csv")
    k = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{base}_{k}.csv")
        k += 1
    meta = dict(run.meta, kind=run.kind, sample=name.strip(), notes=" ".join(notes.split()),
                saved=datetime.now().isoformat(timespec="seconds"))
    if run.kind == "counts" and run.reference is not None and run.reference.path:
        meta["power_file"] = os.path.relpath(run.reference.path, DATA_DIR).replace(os.sep, "/")
    with open(path, "w", newline="", encoding="utf-8") as f:
        for key, value in meta.items():
            f.write(f"# {key}: {value}\n")
        writer = csv.DictWriter(f, fieldnames=run.columns, extrasaction="ignore")
        writer.writeheader()
        for row in list(run.rows):
            writer.writerow({k: (repr(v) if isinstance(v, float) else v) for k, v in row.items()})
    run.path = path
    run.meta.update(sample=meta["sample"], notes=meta["notes"])
    return path


def run_laser(run):
    """The laser a run was measured with (its "laser", else from its "devices"); "" if it doesn't say."""
    laser = run.meta.get("laser")
    if isinstance(laser, str) and laser:
        return laser
    for part in str(run.meta.get("devices") or "").split():
        role, _, name = part.partition("=")
        if role == "laser":
            return name
    return ""


def latest_power_file(folder=None):
    """The newest saved power run (by its day folder, then its HHMMSS name), or None."""
    folder = folder or DATA_DIR
    found = []
    for root, _, files in os.walk(folder):
        for f in files:
            if re.search(r"_power(_\d+)?\.csv$", f):
                found.append(os.path.relpath(os.path.join(root, f), folder))
    return os.path.join(folder, max(found)) if found else None


def load_run(path):
    """A saved sweep back as a Run (its header in meta, numbers as floats). A
    counts run's power file is loaded too, as its reference, when it's there."""
    meta, lines = {}, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                key, sep, value = line[1:].partition(":")
                if sep and key.strip():
                    value = value.strip()
                    try:
                        meta[key.strip()] = float(value)
                    except ValueError:
                        meta[key.strip()] = value
            elif line.strip():
                lines.append(line)
    rows = list(csv.DictReader(lines))
    if not rows:
        raise SweepError(f"{os.path.basename(path)}: no points")
    kind = meta.get("kind") or ("counts" if "count_rate" in rows[0] else "power")
    run = Run(kind, meta)
    for row in rows:
        out = {}
        for k, v in row.items():
            try:
                out[k] = float(v)
            except (TypeError, ValueError):
                out[k] = v
        run.rows.append(out)
    run.path = path
    if kind == "counts" and meta.get("power_file"):
        ref = os.path.join(DATA_DIR, meta["power_file"])
        if not os.path.exists(ref):                     # moved, or a copy: the one beside it
            ref = os.path.join(os.path.dirname(path), os.path.basename(meta["power_file"]))
        if os.path.exists(ref):
            try:
                run.reference = load_run(ref)
            except (OSError, SweepError):
                pass
    return run


# ---- The sweeps -------------------------------------------------------------------------------
class Sweeper(Bench):
    """Runs sweeps over its own instrument-server connection. measure_power /
    measure_counts block (scripts); start_power / start_counts / start_both run
    them on a thread (the window) — watch state, phase, progress and run. The
    connection and the steps on the bench are bench.Bench's."""

    CLIENT_NAME = "power_sweep"
    THREAD_NAME = "power sweep"
    DONE = "{kind} sweep done"
    STOPPED = "{kind} sweep stopped — the points so far are kept"

    def __init__(self, devices=None, client=None):
        super().__init__(dict(DEVICES, **(devices or {})), client)
        self.power_run = None           # the newest power run: the reference for a counts sweep
        self.counts_run = None

    # --- On a thread (the window) ------------------------------------------------------
    def start_power(self, settings):
        self._launch("power", lambda: self.measure_power(settings))

    def start_counts(self, settings, reference=None):
        self._launch("counts", lambda: self.measure_counts(settings, reference))

    def start_both(self, settings):
        self._launch("power", lambda: self.measure_both(settings))

    # --- The sweeps (blocking) -----------------------------------------------------------
    def measure_power(self, s, restore_mirror=True, laser=True):
        """The PM100D's power at each position (minus its dark). Returns the Run.
        laser: turn the laser on (and warm it up) first, and off at the end."""
        self.kind = "power"
        self._need("stage", "meter", "mirror")
        positions = self._positions(s)
        was_up = self._mirror_known()
        run = Run("power", self._meta(s, positions))
        self.power_run = run
        try:
            self._set_mirror(up=True)                   # the safe spot, before any light
            if laser:
                self._laser_on()
            line = self.laser_line()                    # a Cobolt: its own line, and the band left alone
            run.meta.update(wavelength_nm=line or s.wavelength_nm, laser=self.light_name(),
                            **self._light_meta())
            self._set_wavelength(line or s.wavelength_nm, band=line is None)
            self._warm_up(s.warmup_s)
            self.phase = "the meter's dark (mirror down)"
            self._to_sphere(max(positions))             # the sweep's dimmest position (density grows with mm)
            dark = self._samples("meter", "power", s.power_samples, METER_PERIOD_S)[0]
            run.meta["dark_W"] = dark
            self._set_mirror(up=True)
            for i, target in enumerate(positions, 1):
                self.phase = f"point {i} / {len(positions)}: {target:.3f} mm"
                at = self._move(target)
                self._sleep(s.settle_s)
                mean, std, _ = self._samples("meter", "power", s.power_samples, METER_PERIOD_S)
                run.rows.append({"index": i, "target_mm": round(target, 4), "position_mm": at,
                                 "power_W": mean - dark, "power_std_W": std, "power_raw_W": mean})
                self.progress = (i, len(positions))
        finally:
            self._end(laser, restore_mirror, was_up)
        return run

    def measure_counts(self, s, reference=None, restore_mirror=True, laser=True):
        """The PDA45's count rate (minus its dark) at each of a power run's
        positions (default: the newest); each point gets that run's power there.
        laser: as for measure_power."""
        self.kind = "counts"
        reference = reference or self.power_run
        if reference is None or not len(reference):
            raise SweepError("no power sweep to follow — run one (or load one) first")
        self._need("stage", "pda", "mirror")
        ref_laser, laser_now = run_laser(reference), self.light_name()
        if ref_laser and laser_now and ref_laser != laser_now:
            raise SweepError(f"that power run was measured with {ref_laser}, and the laser now is {laser_now} — "
                             f"switch back, or run a power sweep with {laser_now}")
        ref_rows = list(reference.rows)
        positions = [r["target_mm"] for r in ref_rows]
        self._positions(s, positions)
        was_up = self._mirror_known()
        wavelength = reference.meta.get("wavelength_nm", s.wavelength_nm)
        meta = self._meta(s, positions)
        meta.update(wavelength_nm=wavelength, power_file=reference.name, laser=laser_now)
        run = Run("counts", meta, reference=reference)
        self.counts_run = run
        self.progress = (0, len(positions))
        period = s.gate_s + 0.05
        try:
            self._set_mirror(up=True)                   # the safe spot (and the dark's), before any light
            if laser:
                self._laser_on()
            run.meta.update(self._light_meta())
            self._set_wavelength(wavelength, meter=False, band=self.laser_line() is None)
            self.client.forget(self.devices["pda"], "gate")
            self.client.set(self.devices["pda"], "gate", float(s.gate_s))
            self._warm_up(s.warmup_s)
            self.phase = "the PDA45's dark counts (mirror up)"
            dark = self._samples("pda", "count_rate", s.count_samples, period)[0]
            run.meta["dark_count_rate"] = dark
            self.phase = f"to the first point, {positions[0]:.3f} mm — then the mirror down"
            self._to_sphere(positions[0])               # the ND first: never the last sweep's light
            for i, (target, ref) in enumerate(zip(positions, ref_rows), 1):
                self.phase = f"point {i} / {len(positions)}: {target:.3f} mm"
                at = self._move(target)
                self._sleep(s.settle_s)
                mean, std, overflows = self._samples("pda", "count_rate", s.count_samples, period,
                                                     extra="overflows")
                run.rows.append({"index": i, "target_mm": round(target, 4), "position_mm": at,
                                 "power_W": ref.get("power_W"), "count_rate": mean - dark,
                                 "count_rate_std": std, "count_rate_raw": mean, "overflows": overflows})
                self.progress = (i, len(positions))
        finally:
            self._end(laser, restore_mirror, was_up)
        return run

    def measure_both(self, s):
        """A power sweep, then a counts sweep at its positions: the laser on (one
        warm-up) through both, the mirror back where it was at the end (see _end)."""
        self._need("stage", "meter", "pda", "mirror")       # the checks first: no laser for nothing
        self._positions(s)
        was_up = self._mirror_known()
        try:
            self._set_mirror(up=True)                   # the safe spot, before any light
            self._laser_on()
            power = self.measure_power(s, restore_mirror=False, laser=False)
            self.measure_counts(s, power, restore_mirror=False, laser=False)
        finally:
            self._end(True, True, was_up)
        return self.power_run, self.counts_run

    def _end(self, laser, restore_mirror, was_up):
        """A sweep's end — or a stop, or an error: the mirror up to the meter first
        (off the sphere), then the laser off, then the mirror back where it was if
        that's safe (bench.py, THE SPHERE IS THE SENSITIVE SPOT). Inside Run both
        (laser and restore_mirror False) all of it waits for its own end."""
        if restore_mirror:
            self._mirror_safe()
        if laser:
            self._laser_off(only_ours=True)
        if restore_mirror:
            self._restore_mirror(was_up)

    def light_name(self):
        """What a run's "laser" says: the chosen laser's name, "manual" (see MANUAL LIGHT), or ""."""
        return "manual" if self.manual_light else self.devices.get("laser") or ""

    # --- Steps ---------------------------------------------------------------------------
    def _light_meta(self):
        """Manual light: the lasers on as the sweep starts (lasers_on), for the run's header."""
        return {"lasers_on": " ".join(self.lasers_on())} if self.manual_light else {}

    def _meta(self, s, positions):
        meta = {"started": datetime.now().isoformat(timespec="seconds")}
        meta.update(asdict(s))
        meta["points"] = len(positions)
        meta["devices"] = " ".join(f"{k}={v}" for k, v in self.devices.items())
        return meta

    def _positions(self, s, positions=None):
        """The positions (default: from the settings), checked against the stage's travel and homing."""
        if positions is None:
            if int(s.points) < 2:
                raise SweepError("a sweep needs at least 2 points")
            positions = sweep_positions(s.start_mm, s.stop_mm, s.points, s.spacing, s.od_per_mm)
        target = self.param("stage", "target")
        low, high = target.get("min"), target.get("max")
        if low is not None and high is not None:
            outside = [x for x in positions if not low - 1e-6 <= x <= high + 1e-6]
            if outside:
                raise SweepError(f"{outside[0]:g} mm is outside the stage's travel ({low:g}–{high:g} mm)")
        if self.values("stage").get("homed") != 1:
            raise SweepError(f"{self.devices['stage']} isn't homed — home it on the canvas first")
        return positions


SETTINGS_FIELDS = [f.name for f in fields(Settings)]


if __name__ == "__main__":
    for spacing in ("power", "position"):
        xs = sweep_positions(90, 60, 20, spacing)
        p = [10 ** (-OD_PER_MM * x) for x in xs]
        print(f"{spacing:8s}", " ".join(f"{x:.2f}" for x in xs))
        print(f"{'':8s} power steps (relative):", " ".join(f"{(b - a) / (p[-1] - p[0]):.3f}" for a, b in zip(p, p[1:])))
