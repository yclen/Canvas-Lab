"""_pulse_box.py — the one Pulse Streamer connection the drivers share.

The box has ONE state for all ten outputs: every constant level and every
sequence sets all of them at once, so two drivers that each opened it would
overwrite each other. The galvo (galvo_scanner: the analog outputs) and the
laser pulses (laser_pulses: one digital line) both get it here instead — one
connection per address, opened by the first device that asks and parked
(digital low, analog 0 V) when the last one lets go.

How the two share it:
- a PULSE TRAIN keeps running while the galvo holds a spot: a constant write
  during a train (the galvo moving the spot, centring) re-streams the train
  with the new analog levels. The train restarts from the start of a pulse
  when that happens — one pulse may come out short;
- a galvo SCAN and a pulse train can't run together (each is a sequence with
  its own period), so starting one while the other runs is refused, with the
  reason — never silently stopped;
- a line HELD high (a laser gate held open) is carried through scans, as
  galvo.py does for any held line.

Not a driver (the underscore keeps it out of the server's list), and never
reloaded by the server, so the connection outlives either driver restarting.
"""

import math
import os
import sys
import threading
import time

LAB_DRIVERS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                            "..", "..", "hardware drivers"))


def lab(module):
    """A module from the lab's `hardware drivers` folder (imported, not copied)."""
    if LAB_DRIVERS not in sys.path:
        sys.path.insert(0, LAB_DRIVERS)
    return __import__(module)


_boxes = {}                   # key -> [SharedStreamer, users]
_registry_lock = threading.Lock()
_shared_class = None


def box_key(address):
    """Which box an address means: "sim://", or a real address ("auto" resolved,
    so a galvo on "auto" and pulses on the same IP share one connection)."""
    address = str(address or "auto").strip()
    if address.startswith("sim://"):
        return "sim://"
    return lab("pulse_streamer").IP_ADDRESS if address.lower() == "auto" else address


def acquire(address):
    """The shared streamer for `address`, connecting it if nobody has yet.
    Every acquire() needs a release()."""
    key = box_key(address)
    with _registry_lock:
        if key in _boxes:
            _boxes[key][1] += 1
            return _boxes[key][0]
        streamer = _streamer_class()(None if key == "sim://" else key)
        if key == "sim://":
            streamer.address, streamer.serial = "sim://", "sim"
            streamer.ps, streamer.connected = SimBox(), True
        elif not streamer.connect():
            raise IOError(streamer.last_error.splitlines()[0]
                          if streamer.last_error else "no Pulse Streamer answered")
        _boxes[key] = [streamer, 1]
        return streamer


def release(streamer):
    """Let go of a streamer from acquire(); the last user parks the box."""
    with _registry_lock:
        for key, entry in list(_boxes.items()):
            if entry[0] is streamer:
                entry[1] -= 1
                if entry[1] <= 0:
                    del _boxes[key]
                    streamer.disconnect()        # parks: digital low, analog 0 V
                return


def _streamer_class():
    """SharedStreamer, built on the lab PulseStreamer the first time it's needed
    (so the drivers still list without Swabian's package installed)."""
    global _shared_class
    if _shared_class is not None:
        return _shared_class
    PulseStreamer = lab("pulse_streamer").PulseStreamer

    class SharedStreamer(PulseStreamer):
        """The lab PulseStreamer, plus a pulse train that survives constant
        writes, and a note of whose sequence is playing."""

        def __init__(self, address=None):
            super().__init__(address)
            self.lock = threading.RLock()     # the drivers run on their own threads
            self.owner = None                 # "scan" / "pulses": whose sequence was streamed last
            self.train = None                 # the pulse train: channel, on_ns, off_ns, runs, started

        # -- whose sequence is playing --------------------------------------------
        def scanning(self):
            with self.lock:
                return self.owner == "scan" and self.is_streaming()

        def pulsing(self):
            with self.lock:
                return self.owner == "pulses" and self.train is not None and self.is_streaming()

        # -- the lab API, sharing-aware -------------------------------------------
        def set_constant(self, high=(), a0=0.0, a1=0.0):
            with self.lock:
                if self.pulsing():
                    self._stream_train(set(high), a0, a1)     # keep pulsing, at the new levels
                else:
                    self.train = None
                    super().set_constant(high, a0, a1)

        def stream(self, seq, runs=1, final=None, start="immediate"):
            with self.lock:
                if self.pulsing():
                    raise RuntimeError(f"laser pulses are running on D{self.train['channel']}: "
                                       f"stop them before a scan")
                self.train = None
                super().stream(seq, runs=runs, final=final, start=start)
                self.owner = "scan"

        # -- the pulse train ------------------------------------------------------
        def start_train(self, channel, on_ns, off_ns, runs=None):
            """Square-wave pulses on digital `channel`: `on_ns` high, `off_ns` low,
            `runs` times (None: until stop_train()). Everything else holds."""
            with self.lock:
                if self.scanning():
                    raise RuntimeError("a galvo scan is running: stop it before pulsing")
                channel = self._check_digital(channel)
                on_ns, off_ns = int(round(on_ns)), int(round(off_ns))
                if on_ns < 1 or off_ns < 1:
                    raise ValueError("on and off times must each be at least 1 ns")
                high, analog = self.held()
                self.train = {"channel": channel, "on_ns": on_ns, "off_ns": off_ns,
                              "runs": None if runs is None else max(1, int(runs)),
                              "started": time.monotonic()}
                self._stream_train(set(high), *analog)

        def _stream_train(self, high, a0, a1):
            t = self.train
            ch, period = t["channel"], t["on_ns"] + t["off_ns"]
            high.discard(ch)
            runs = t["runs"]
            if runs is not None:                 # re-streamed mid-train: only what's left
                done = math.floor((time.monotonic() - t["started"]) * 1e9 / period)
                runs = max(1, runs - done)
            seq = self.new_sequence()
            seq.setDigital(ch, [(t["on_ns"], 1), (t["off_ns"], 0)])
            for other in sorted(high):
                seq.setDigital(other, [(period, 1)])
            seq.setAnalog(0, [(period, float(a0))])
            seq.setAnalog(1, [(period, float(a1))])
            PulseStreamer.stream(self, seq, runs=runs, final=(sorted(high), a0, a1))
            self.owner = "pulses"

        def stop_train(self):
            """End the pulse train now: its line goes low, everything else holds."""
            with self.lock:
                if self.pulsing():
                    self.stop()                  # to the final state: the line low
                self.train = None

        def hold_line(self, channel, high):
            """Hold digital `channel` high or low (stopping a train on it)."""
            with self.lock:
                if self.train is not None and self.train["channel"] == int(channel):
                    self.stop_train()
                self.set_digital(channel, high)

    _shared_class = SharedStreamer
    return SharedStreamer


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
