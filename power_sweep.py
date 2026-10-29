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
laser "superk" (only to check its emission is on).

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
  power sweep    mirror down: the meter's dark (its zero) -> mirror up -> each position.
  counts sweep   mirror up: the PDA45's dark counts -> mirror down -> each position.
Each dark is subtracted from that sweep's readings (both kept: *_raw columns,
and the dark in the header). The mirror goes back where it was afterwards. Its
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
warm-up). A laser already on is used as it is (no warm-up), and still turned
off at the end. devices["laser"] = "" leaves the laser alone (another source).
Emission goes off by itself, too, if the last program on the server goes away
(the SuperK driver's rule), so a crashed window doesn't leave it on.

Before a sweep the band is centered on the wavelength and the PM100D's
correction wavelength set to it; the stage must be homed.

SAVING (save_run / load_run) — one CSV per sweep in experiments/power_sweep/
<YYYY-MM-DD>/, named <HHMMSS>[_name]_power.csv / _counts.csv: "# key: value"
header lines (the settings, the dark, the time …), then the columns. A counts
file names its power file (power_file), so either can be loaded on its own, and
a loaded power run can be the reference for a new counts sweep.
"""

import csv
import math
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import instruments  # noqa: E402

DEVICES = {"stage": "zaber", "meter": "pm100d", "pda": "pda45", "band": "band",
           "mirror": "flipper", "laser": "superk"}
OD_PER_MM = 0.052096                # the ND filter's density per mm (scripts/power_to_position.py, 550 nm)
DATA_DIR = os.path.join(HERE, "experiments", "power_sweep")
CONNECT_TIMEOUT_S = 30
MOVE_TIMEOUT_S = 60.0
BAND_TIMEOUT_S = 60.0
MIRROR_TIMEOUT_S = 10.0
MIRROR_SETTLE_S = 0.75              # flipper.py's DEFAULT_SETTLE_S: the flip itself takes this long
POSITION_TOL_MM = 0.01              # "arrived": this close to the target, and not moving
BAND_TOL_NM = 1.0
METER_PERIOD_S = 0.1                # the PM100D is read at 10 Hz
LASER_ON_TIMEOUT_S = 30.0           # emission_on until the laser says it's on (it ramps up)
LASER_OFF_TIMEOUT_S = 10.0
POLL_S = 0.01

POWER_COLUMNS = ["index", "target_mm", "position_mm", "power_W", "power_std_W", "power_raw_W"]
COUNTS_COLUMNS = ["index", "target_mm", "position_mm", "power_W", "count_rate", "count_rate_std",
                  "count_rate_raw", "overflows"]


class SweepError(RuntimeError):
    pass


class Stopped(SweepError):
    pass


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
        if os.path.exists(ref):
            try:
                run.reference = load_run(ref)
            except (OSError, SweepError):
                pass
    return run


# ---- The sweeps -------------------------------------------------------------------------------
class Sweeper:
    """Runs sweeps over its own instrument-server connection. measure_power /
    measure_counts block (scripts); start_power / start_counts / start_both run
    them on a thread (the window) — watch state, phase, progress and run."""

    def __init__(self, devices=None, client=None):
        self.devices = dict(DEVICES, **(devices or {}))
        self.client = client or instruments.InstrumentClient()
        self.state = "idle"             # idle / running / done / stopped / error
        self.kind = None                # the sweep running (or last run): "power" / "counts"
        self.phase = ""                 # what it's doing now, in words
        self.message = ""               # how the last one ended
        self.progress = (0, 0)          # (points done, of how many)
        self.power_run = None           # the newest power run: the reference for a counts sweep
        self.counts_run = None
        self.laser_problem = ""         # the laser didn't go off when asked (said with the result)
        self._laser_since = None        # when the laser came on, until it's warmed up
        self._stop = threading.Event()
        self._thread = None

    # --- Connection ---------------------------------------------------------------------
    def start(self):
        """Begin connecting (starting the server if needed) without waiting. Returns self."""
        self.client.want("power_sweep", True)
        self.client.start()
        return self

    def connect(self, timeout=CONNECT_TIMEOUT_S):
        """Connect and wait for the server's device list. Returns self."""
        self.start()
        self._wait(lambda: self.client.connected and self.client.catalog_in, timeout, "the instrument server")
        return self

    def close(self):
        self.stop()
        if self._thread is not None:
            self._thread.join(timeout=LASER_OFF_TIMEOUT_S + MIRROR_TIMEOUT_S + 5)
        self.client.want("power_sweep", False)

    def status(self, role):
        """The device's status: "offline", "missing", "starting", "ok", "error"."""
        return self.client.status(self.devices[role])

    def values(self, role):
        d = self.client.device(self.devices[role])
        return d["values"] if d and d.get("status") == "ok" else {}

    def param(self, role, name):
        d = self.client.device(self.devices[role])
        p = d and d.get("params", {}).get(name)
        return p if p else {}

    # --- On a thread (the window) ------------------------------------------------------
    @property
    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def start_power(self, settings):
        self._launch("power", lambda: self.measure_power(settings))

    def start_counts(self, settings, reference=None):
        self._launch("counts", lambda: self.measure_counts(settings, reference))

    def start_both(self, settings):
        self._launch("power", lambda: self.measure_both(settings))

    def stop(self):
        """Stop the sweep under way (after the step it's on; the points so far stay)."""
        self._stop.set()

    def _launch(self, kind, work):
        if self.busy:
            raise SweepError("a sweep is already running")
        self._stop.clear()
        self.state, self.kind, self.phase, self.message, self.progress = "running", kind, "starting…", "", (0, 0)
        self.laser_problem = ""

        def go():
            try:
                work()
                state, message = "done", f"{self.kind} sweep done"
            except Stopped:
                state, message = "stopped", f"{self.kind} sweep stopped — the points so far are kept"
            except SweepError as e:
                state, message = "error", str(e)
            except Exception as e:                      # a bug: say so rather than die silently
                state, message = "error", f"{type(e).__name__}: {e}"
            if self.laser_problem:
                message += f" — {self.laser_problem}"
            self.state, self.message, self.phase = state, message, ""
        self._thread = threading.Thread(target=go, name="power sweep", daemon=True)
        self._thread.start()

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
            if laser:
                self._laser_on()
            self._set_wavelength(s.wavelength_nm)
            self._warm_up(s.warmup_s)
            self.phase = "the meter's dark (mirror down)"
            self._set_mirror(up=False)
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
            if laser:
                self._laser_off()
            if restore_mirror:
                self._restore_mirror(was_up)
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
        ref_rows = list(reference.rows)
        positions = [r["target_mm"] for r in ref_rows]
        self._positions(s, positions)
        was_up = self._mirror_known()
        wavelength = reference.meta.get("wavelength_nm", s.wavelength_nm)
        meta = self._meta(s, positions)
        meta.update(wavelength_nm=wavelength, power_file=reference.name)
        run = Run("counts", meta, reference=reference)
        self.counts_run = run
        self.progress = (0, len(positions))
        period = s.gate_s + 0.05
        try:
            if laser:
                self._laser_on()
            self._set_wavelength(wavelength, meter=False)
            self.client.forget(self.devices["pda"], "gate")
            self.client.set(self.devices["pda"], "gate", float(s.gate_s))
            self._warm_up(s.warmup_s)
            self.phase = "the PDA45's dark counts (mirror up)"
            self._set_mirror(up=True)
            dark = self._samples("pda", "count_rate", s.count_samples, period)[0]
            run.meta["dark_count_rate"] = dark
            self._set_mirror(up=False)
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
            if laser:
                self._laser_off()
            if restore_mirror:
                self._restore_mirror(was_up)
        return run

    def measure_both(self, s):
        """A power sweep, then a counts sweep at its positions: the laser on (one
        warm-up) through both, the mirror back where it was at the end."""
        self._need("stage", "meter", "pda", "mirror")       # the checks first: no laser for nothing
        self._positions(s)
        was_up = self._mirror_known()
        try:
            self._laser_on()
            power = self.measure_power(s, restore_mirror=False, laser=False)
            self.measure_counts(s, power, restore_mirror=False, laser=False)
        finally:
            self._laser_off()
            self._restore_mirror(was_up)
        return self.power_run, self.counts_run

    # --- Steps ---------------------------------------------------------------------------
    def _meta(self, s, positions):
        meta = {"started": datetime.now().isoformat(timespec="seconds")}
        meta.update(asdict(s))
        meta["points"] = len(positions)
        meta["devices"] = " ".join(f"{k}={v}" for k, v in self.devices.items())
        return meta

    def _need(self, *roles):
        for role in roles:
            name = self.devices[role]
            status = self.status(role)
            if status == "offline":
                raise SweepError("not connected to the instrument server")
            if status == "missing":
                raise SweepError(f"the instrument server has no device {name!r}")
            if status != "ok":
                d = self.client.device(name) or {}
                raise SweepError(f"{name} isn't ready ({status}{': ' + d['message'] if d.get('message') else ''})")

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

    def _laser_on(self):
        """Turn the laser's emission on (unless it is) and wait until it says it's
        on; its warm-up counts from then (see _warm_up)."""
        name = self.devices.get("laser")
        if not name:
            return                                      # no laser of ours: another source
        self._need("laser")
        v = self.values("laser")
        if v.get("emission") == 1:
            return                                      # already on (and warm): use it as it is
        if v.get("interlock_ok") == 0:
            raise SweepError(f"{name}'s interlock is open ({v.get('interlock') or 'open'}) — close it first")
        self.phase = f"turning {name} on"
        self.client.send({"op": "action", "device": name, "name": "emission_on"})
        try:
            self._wait(lambda: self.values("laser").get("emission") == 1, LASER_ON_TIMEOUT_S, f"{name} to turn on")
        except Stopped:
            raise
        except SweepError:
            msg = (self.client.device(name) or {}).get("message")
            raise SweepError(f"{name} didn't turn on{' — ' + msg if msg else ''}") from None
        self._laser_since = time.monotonic()

    def _warm_up(self, seconds):
        """Wait until the laser has been on `seconds` (nothing to wait for if it was on already)."""
        since, self._laser_since = self._laser_since, None
        if since is None:
            return
        while (left := seconds - (time.monotonic() - since)) > 0:
            self.phase = f"laser warming up: {math.ceil(left)} s"
            self._sleep(min(0.2, left))

    def _laser_off(self):
        """Emission off: at the end, after a stop or an error. Never stopped itself."""
        self._laser_since = None
        name = self.devices.get("laser")
        if not name or self.client.status(name) != "ok":
            return
        self.phase = f"turning {name} off"
        self.client.send({"op": "action", "device": name, "name": "emission_off"})
        end = time.monotonic() + LASER_OFF_TIMEOUT_S
        while time.monotonic() < end:
            if self.values("laser").get("emission") == 0:
                return
            time.sleep(POLL_S * 5)
        self.laser_problem = f"{name} didn't say it's off — check it!"

    def _set_wavelength(self, nm, meter=True):
        """Center the band on nm (when there's a band) and set the meter's correction."""
        if meter:
            self.client.forget(self.devices["meter"], "wavelength")
            self.client.set(self.devices["meter"], "wavelength", float(nm))
        band = self.devices.get("band")
        if not band:
            return
        self._need("band")
        if self.values("band").get("homed") != 1:
            raise SweepError(f"{band} (the excitation filters) isn't homed — home it on the canvas first")
        self.phase = f"centering the band on {nm:g} nm"
        self.client.forget(band, "center")
        self.client.set(band, "center", float(nm))

        def there():
            v = self.values("band")
            return v.get("moving") == 0 and abs((v.get("actual_center") or 0) - nm) <= BAND_TOL_NM
        try:
            self._wait(there, BAND_TIMEOUT_S, f"the band to center on {nm:g} nm")
        except Stopped:
            raise
        except SweepError:
            got = self.values("band").get("actual_center")
            msg = (self.client.device(band) or {}).get("message") or "out of the filters' range?"
            raise SweepError(f"the band didn't reach {nm:g} nm (it's at {got} nm) — {msg}") from None

    def _mirror_known(self):
        is_up = self.values("mirror").get("is_up")
        if is_up is None:
            raise SweepError(f"{self.devices['mirror']}'s position is unknown (no readback) — on the canvas, "
                             f"use It's at … or Find position first")
        return is_up

    def _set_mirror(self, up):
        """Flip the detection mirror up (power meter) or down (sphere) and let it settle."""
        name, want = self.devices["mirror"], 1.0 if up else 0.0
        if self.values("mirror").get("is_up") == want:
            return
        self.phase = f"mirror {'up (power meter)' if up else 'down (sphere)'}"
        self.client.forget(name, "up")
        self.client.set(name, "up", want)
        try:
            self._wait(lambda: self.values("mirror").get("is_up") == want, MIRROR_TIMEOUT_S,
                       f"{name} to flip {'up' if up else 'down'}")
        except Stopped:
            raise
        except SweepError as e:
            msg = (self.client.device(name) or {}).get("message")
            raise SweepError(f"{e}{' — ' + msg if msg else ''}") from None
        self._sleep(MIRROR_SETTLE_S, stoppable=False)

    def _restore_mirror(self, was_up):
        """Put the mirror back (even after a stop or an error, if the server's still there)."""
        if was_up is None or self.status("mirror") != "ok":
            return
        stopping = self._stop.is_set()
        self._stop.clear()
        try:
            self._set_mirror(up=bool(was_up))
        except SweepError:
            pass
        finally:
            if stopping:
                self._stop.set()

    def _move(self, mm):
        """Move the stage to mm and wait until it's there; returns where it is."""
        name = self.devices["stage"]
        mm = round(float(mm), 4)
        self.client.forget(name, "target")
        self.client.set(name, "target", mm)

        def arrived():
            v = self.values("stage")
            return (v.get("moving") == 0 and v.get("position") is not None
                    and abs(v["position"] - mm) <= POSITION_TOL_MM)
        try:
            self._wait(arrived, MOVE_TIMEOUT_S, f"{name} to reach {mm:.3f} mm")
        except Stopped:
            raise
        except SweepError as e:
            msg = (self.client.device(name) or {}).get("message")
            raise SweepError(f"{e}{' — ' + msg if msg else ''}") from None
        return self.values("stage").get("position")

    def _samples(self, role, key, n, period, extra=None):
        """(mean, std, sum of `extra`) of n fresh readings of `key` (see A FRESH
        READING); the reading under way when it starts is thrown away."""
        last = self._fresh(role, key, self.values(role).get(key), period)[key]
        readings, extras = [], 0.0
        for _ in range(max(1, int(n))):
            v = self._fresh(role, key, last, period)
            last = v[key]
            readings.append(last)
            if extra:
                extras += float(v.get(extra) or 0)
        a = np.array(readings, dtype=float)
        return float(a.mean()), float(a.std(ddof=1)) if len(a) > 1 else 0.0, extras

    def _fresh(self, role, key, last, period):
        """The device's values once `key` differs from `last` (or a while passed with no change)."""
        end = time.monotonic() + 2 * period + 0.5
        while True:
            if self._stop.is_set():
                raise Stopped()
            v = self.values(role)
            if v.get(key) is not None and (v[key] != last or time.monotonic() > end):
                return v
            if time.monotonic() > end + 5.0:
                raise SweepError(f"{self.devices[role]} gave no {key} reading")
            time.sleep(POLL_S)

    def _sleep(self, seconds, stoppable=True):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if stoppable and self._stop.is_set():
                raise Stopped()
            time.sleep(min(POLL_S * 5, max(0.0, end - time.monotonic())))

    def _wait(self, condition, timeout, what):
        end = time.monotonic() + timeout
        while True:
            if self._stop.is_set():
                raise Stopped()
            if condition():
                return
            if time.monotonic() > end:
                raise SweepError(f"timed out waiting for {what}")
            time.sleep(POLL_S * 2)


SETTINGS_FIELDS = [f.name for f in fields(Settings)]


if __name__ == "__main__":
    for spacing in ("power", "position"):
        xs = sweep_positions(90, 60, 20, spacing)
        p = [10 ** (-OD_PER_MM * x) for x in xs]
        print(f"{spacing:8s}", " ".join(f"{x:.2f}" for x in xs))
        print(f"{'':8s} power steps (relative):", " ".join(f"{(b - a) / (p[-1] - p[0]):.3f}" for a, b in zip(p, p[1:])))
