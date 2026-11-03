"""bench.py — what the measuring apps' engines share (power_sweep.py, spectral_response.py):
one instrument-server connection, a measurement on a thread the window can
watch and stop, and the careful steps on the optical bench.

    class MyRunner(bench.Bench):
        CLIENT_NAME = "my_app"              # what it asks the server for (client.want)
        def measure(self, s): ...           # blocks; uses the steps below
        def start_measure(self, s):
            self._launch("mine", lambda: self.measure(s))

Devices by role (self.devices: role -> devices.json name): "stage" the ND
stage, "meter" the PM100D, "pda" the PDA45, "band" the excitation band,
"mirror" the detection flip mirror, "laser" the SuperK or a Cobolt ("" = none
of ours; lasers() lists them, set_laser(name) picks one, laser_line() is a
Cobolt's own wavelength).

MANUAL LIGHT (manual_light = True) — the light is whatever the user turned on
by hand (any lasers, through any filters): no laser is turned on or warmed up,
the band is left where it is, and the meter's correction is the wavelength
given (an effective one). A run refuses to start with no laser on
(lasers_on()); at the end — or after a stop or an error — every laser that's
on is turned off.

THE SPHERE IS THE SENSITIVE SPOT — light goes to it (mirror down) only as
part of a measurement: _to_sphere(mm) moves the ND stage to the measurement's
position first, then flips. Everywhere else the mirror is up, at the power
meter (the safe spot): before a laser is turned on, and at the end — or after
a stop or an error — _mirror_safe() flips it up before the laser goes off.
_restore_mirror then puts it back down only if no laser is still on.

What the window watches, written only by the thread: busy, state (idle /
running / done / stopped / error), kind, phase (in words), progress
(done, of), message (how the last one ended).

The steps wait for a device to *say* it got there, never a fixed sleep, and
raise Stopped between steps once stop() is called. BenchError carries a
sentence the user can act on.
  _need(role, …)          on the server and ok
  _laser_on / _warm_up / _laser_off
  _set_wavelength(nm)     the band centered (and its width), the meter's correction
  _mirror_known / _set_mirror(up) / _to_sphere(mm) / _mirror_safe / _restore_mirror(was_up)
  _move(mm)               the ND stage there
  _samples / _fresh       averages of fresh readings (see A FRESH READING in power_sweep.py)
  _sleep / _wait
"""

import math
import os
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import instruments  # noqa: E402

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
LASER_DRIVERS = ("superk_laser", "cobolt_laser")    # what the "laser" role can be (same actions, readings)
POLL_S = 0.01


class BenchError(RuntimeError):
    pass


class Stopped(BenchError):
    pass


class Bench:
    """A runner over its own instrument-server connection (see the module docstring)."""

    CLIENT_NAME = "bench"           # client.want(...) while open
    THREAD_NAME = "bench"
    DONE = "{kind} done"            # how a run ended, said in the window ({kind}: self.kind)
    STOPPED = "{kind} stopped — the points so far are kept"

    def __init__(self, devices, client=None):
        self.devices = dict(devices)
        self.client = client or instruments.InstrumentClient()
        self.state = "idle"             # idle / running / done / stopped / error
        self.kind = None                # the measurement running (or last run)
        self.phase = ""                 # what it's doing now, in words
        self.message = ""               # how the last one ended
        self.progress = (0, 0)          # (points done, of how many)
        self.laser_problem = ""         # the laser didn't go off when asked (said with the result)
        self._laser_since = None        # when the laser came on, until it's warmed up
        self._laser_ours = False        # we turned it on (so we turn it off); one found on stays on
        self.manual_light = False       # the user's light, by hand (see MANUAL LIGHT)
        self._stop = threading.Event()
        self._thread = None

    # --- Connection ---------------------------------------------------------------------
    def start(self):
        """Begin connecting (starting the server if needed) without waiting. Returns self."""
        self.client.want(self.CLIENT_NAME, True)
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
        self.client.want(self.CLIENT_NAME, False)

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

    def stop(self):
        """Stop the run under way (after the step it's on; the points so far stay)."""
        self._stop.set()

    def _launch(self, kind, work):
        if self.busy:
            raise BenchError("a measurement is already running")
        self._stop.clear()
        self.state, self.kind, self.phase, self.message, self.progress = "running", kind, "starting…", "", (0, 0)
        self.laser_problem = ""

        def go():
            try:
                work()
                state, message = "done", self.DONE.format(kind=self.kind)
            except Stopped:
                state, message = "stopped", self.STOPPED.format(kind=self.kind)
            except BenchError as e:
                state, message = "error", str(e)
            except Exception as e:                      # a bug: say so rather than die silently
                state, message = "error", f"{type(e).__name__}: {e}"
            if self.laser_problem:
                message += f" — {self.laser_problem}"
            self.state, self.message, self.phase = state, message, ""
        self._thread = threading.Thread(target=go, name=self.THREAD_NAME, daemon=True)
        self._thread.start()

    # --- Steps ---------------------------------------------------------------------------
    def _need(self, *roles):
        for role in roles:
            name = self.devices[role]
            status = self.status(role)
            if status == "offline":
                raise BenchError("not connected to the instrument server")
            if status == "missing":
                raise BenchError(f"the instrument server has no device {name!r}")
            if status != "ok":
                d = self.client.device(name) or {}
                raise BenchError(f"{name} isn't ready ({status}{': ' + d['message'] if d.get('message') else ''})")

    # --- The laser (any of LASER_DRIVERS: emission_on / emission_off, emission, interlock_ok) ---
    def lasers(self):
        """The server's lasers, by name: the SuperK(s) first, then the Cobolts."""
        return [name for driver in LASER_DRIVERS for name, _ in self.client.devices_for(driver)]

    def set_laser(self, name):
        if self.busy:
            raise BenchError("a measurement is running — switch lasers when it's done")
        self.devices["laser"] = name

    def set_manual_light(self, on):
        if self.busy:
            raise BenchError("a measurement is running — change the light when it's done")
        self.manual_light = bool(on)

    def lasers_on(self):
        """The server's lasers whose emission is on, by name."""
        return [name for name in self.lasers()
                if self.client.status(name) == "ok"
                and ((self.client.device(name) or {}).get("values") or {}).get("emission") == 1]

    def laser_line(self):
        """The chosen laser's own wavelength (nm): a Cobolt's line. None for a
        tunable one (the SuperK: the band picks the wavelength), none at all, or
        manual light."""
        name = None if self.manual_light else self.devices.get("laser")
        d = self.client.device(name) if name else None
        if not d or d.get("driver") != "cobolt_laser":
            return None
        nm = (d.get("values") or {}).get("wavelength")
        return float(nm) if nm else None

    def _laser_on(self):
        """Turn the laser's emission on (unless it is) and wait until it says it's
        on; its warm-up counts from then (see _warm_up). A laser found on is used
        as it is (no warm-up); _laser_off(only_ours=True) then leaves it on.
        Manual light: nothing is turned on — some laser must be on already."""
        self._laser_ours = False
        if self.manual_light:
            if not self.lasers_on():
                raise BenchError("manual light, and no laser is on — turn yours on in Canvas Lab first")
            return
        name = self.devices.get("laser")
        if not name:
            return                                      # no laser of ours: another source
        self._need("laser")
        if self.values("laser").get("emission") is None:   # between states (a Cobolt starting up …)
            self.phase = f"waiting for {name} to settle"
            try:
                self._wait(lambda: self.values("laser").get("emission") is not None, LASER_ON_TIMEOUT_S,
                           f"{name} to say whether it's on")
            except Stopped:
                raise
            except BenchError:
                pass                                    # still undecided: ask it to come on below
            if self.values("laser").get("emission") == 1:
                self._laser_since = time.monotonic()    # it was coming on: warm it up from now
                return
        v = self.values("laser")
        if v.get("emission") == 1:
            return                                      # already on (and warm): use it as it is
        if v.get("interlock_ok") == 0:
            raise BenchError(f"{name}'s interlock is open ({v.get('interlock') or 'open'}) — close it first")
        self.phase = f"turning {name} on"
        self._laser_ours = True                         # from here on, ours to turn off (even if it fails)
        self.client.send({"op": "action", "device": name, "name": "emission_on"})
        try:
            self._wait(lambda: self.values("laser").get("emission") == 1, LASER_ON_TIMEOUT_S, f"{name} to turn on")
        except Stopped:
            raise
        except BenchError:
            msg = (self.client.device(name) or {}).get("message")
            raise BenchError(f"{name} didn't turn on{' — ' + msg if msg else ''}") from None
        self._laser_since = time.monotonic()

    def _warm_up(self, seconds):
        """Wait until the laser has been on `seconds` (nothing to wait for if it was on already)."""
        since, self._laser_since = self._laser_since, None
        if since is None:
            return
        while (left := seconds - (time.monotonic() - since)) > 0:
            self.phase = f"laser warming up: {math.ceil(left)} s"
            self._sleep(min(0.2, left))

    def _laser_off(self, only_ours=False):
        """Emission off: at the end, after a stop or an error (only_ours: only if
        _laser_on turned it on — one found on stays on). Manual light: every laser
        that's on, off. Never stopped itself."""
        self._laser_since = None
        if self.manual_light:
            self._lasers_off_all()
            return
        name = self.devices.get("laser")
        ours, self._laser_ours = self._laser_ours, False
        if (only_ours and not ours) or not name or self.client.status(name) != "ok":
            return
        self.phase = f"turning {name} off"
        self.client.send({"op": "action", "device": name, "name": "emission_off"})
        end = time.monotonic() + LASER_OFF_TIMEOUT_S
        while time.monotonic() < end:
            if self.values("laser").get("emission") == 0:
                return
            time.sleep(POLL_S * 5)
        self.laser_problem = f"{name} didn't say it's off — check it!"

    def _lasers_off_all(self):
        """Emission off on every laser that's on (manual light's end); the ones that
        don't say so in time go in laser_problem."""
        on = self.lasers_on()
        for name in on:
            self.phase = f"turning {name} off"
            self.client.send({"op": "action", "device": name, "name": "emission_off"})
        end = time.monotonic() + LASER_OFF_TIMEOUT_S
        while on and time.monotonic() < end:
            on = [n for n in on if ((self.client.device(n) or {}).get("values") or {}).get("emission") != 0]
            time.sleep(POLL_S * 5)
        if on:
            self.laser_problem = f"{', '.join(on)} didn't say {'it is' if len(on) == 1 else 'they are'} off — check!"

    def _set_wavelength(self, nm, meter=True, width=None, band=True):
        """Center the band on nm (when there's a band and band=True — not for a
        Cobolt, whose line is its own; its width first, if given — kept inside
        what the filters allow; never with manual light) and set the meter's correction."""
        if meter:
            self.client.forget(self.devices["meter"], "wavelength")
            self.client.set(self.devices["meter"], "wavelength", float(nm))
        band = self.devices.get("band") if band and not self.manual_light else None
        if not band:
            return
        self._need("band")
        if self.values("band").get("homed") != 1:
            raise BenchError(f"{band} (the excitation filters) isn't homed — home it on the canvas first")
        if width is not None:
            limits = self.param("band", "width")
            if limits.get("min") is not None and limits.get("max") is not None:
                width = max(limits["min"], min(limits["max"], float(width)))
            if abs((self.values("band").get("actual_width") or 0) - width) > BAND_TOL_NM / 2:
                self.phase = f"band width {width:g} nm"
                self.client.forget(band, "width")
                self.client.set(band, "width", float(width))
                self._sleep(0.3)                        # let the set reach the stages
                self._wait(lambda: self.values("band").get("moving") == 0, BAND_TIMEOUT_S, "the band's width")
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
        except BenchError:
            got = self.values("band").get("actual_center")
            msg = (self.client.device(band) or {}).get("message") or "out of the filters' range?"
            raise BenchError(f"the band didn't reach {nm:g} nm (it's at {got} nm) — {msg}") from None

    def _mirror_known(self):
        is_up = self.values("mirror").get("is_up")
        if is_up is None:
            raise BenchError(f"{self.devices['mirror']}'s position is unknown (no readback) — on the canvas, "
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
        except BenchError as e:
            msg = (self.client.device(name) or {}).get("message")
            raise BenchError(f"{e}{' — ' + msg if msg else ''}") from None
        self._sleep(MIRROR_SETTLE_S, stoppable=False)

    def _to_sphere(self, mm):
        """The mirror down (to the sphere) only once the ND stage is at mm — a
        measurement's own position — never on whatever light it was left at."""
        self._move(mm)
        self._set_mirror(up=False)

    def _mirror_safe(self):
        """The mirror up (to the power meter, the safe spot): at the end of a
        measurement, before the laser goes off — even after a stop or an error, if
        the server's still there."""
        if self.status("mirror") != "ok":
            return
        stopping = self._stop.is_set()
        self._stop.clear()
        try:
            self._set_mirror(up=True)
        except BenchError:
            pass
        finally:
            if stopping:
                self._stop.set()

    def _restore_mirror(self, was_up):
        """Put the mirror back where it was — but back down to the sphere only when
        no laser is on (else it stays at the meter). After _mirror_safe and the laser off."""
        if was_up is None or self.status("mirror") != "ok":
            return
        if not was_up and self.lasers_on():
            return
        stopping = self._stop.is_set()
        self._stop.clear()
        try:
            self._set_mirror(up=bool(was_up))
        except BenchError:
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
        except BenchError as e:
            msg = (self.client.device(name) or {}).get("message")
            raise BenchError(f"{e}{' — ' + msg if msg else ''}") from None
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
                raise BenchError(f"{self.devices[role]} gave no {key} reading")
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
                raise BenchError(f"timed out waiting for {what}")
            time.sleep(POLL_S * 2)
