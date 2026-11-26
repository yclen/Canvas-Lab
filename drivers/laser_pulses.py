"""laser_pulses.py — Laser pulses: the lasers' pulses, a square wave on one Pulse Streamer digital line (D1).

What Hardware Control/digital_pulse_gui.py and Pulsing experiment/pulser.py
do, as a device: the line goes high for `on_us`, low for `off_us`, over and
over (or a set number of times), hardware timed to the nanosecond. ONE line for
every laser: D1 goes to all the Cobolts' digital modulation inputs (SMB), so
each laser in its pulsed mode pulses with it.

THE LASER MUST BE IN ITS PULSED MODE to listen: a Cobolt in constant power
ignores its modulation input and stays on CW, however this line pulses. The
canvas's Pulse control object switches every Cobolt to "Pulsed" (power
modulation, digital input on) when it starts the pulses; with its emission on a
laser is then armed, and emits only while this line is high.

The box is shared with the galvo (`_pulse_box.py`): pulses keep running while
the spot is held or moved, but can't start during a galvo scan (or a scan
during pulses) — that is refused with the reason.

Safety: connecting changes nothing (the line stays where it was); the line
goes low when the canvas closes or crashes (no clients left), the device is
restarted / removed, or the server stops.

devices.json options:
  address                 as the galvo's: "auto" (pulse_streamer.IP_ADDRESS), an IP address,
                          or "sim://" — the same box either way, one connection
  channel                 the digital output wired to the lasers (0-7; default 1)
  off_when_canvas_closes  true (default): the line low when no canvas is connected any more

params:   on_us, off_us — the pulse: high, then low (µs, 1 ns steps); changing either
          while pulsing restarts the train with it
          pulses — how many, 0 = until stopped
readings: pulsing (1/0), line_high (1/0: held open), gate (text: pulsing / held open /
          closed), duty (%), rate_hz, period_us, elapsed_s, channel
actions:  start_pulses, stop_pulses, hold_open (CW through the gate), close
"""

import time

from drivers import _pulse_box
from drivers.base import Driver, Param, Reading


class LaserPulses(Driver):
    params = {"on_us": Param(0.001, 1e6, unit="µs", default=50.0),
              "off_us": Param(0.001, 1e7, unit="µs", default=500.0),
              "pulses": Param(0, 1e9, unit="", default=0)}
    readings = {"pulsing": Reading(), "line_high": Reading(), "gate": Reading(kind="text"),
                "duty": Reading(unit="%"), "rate_hz": Reading(unit="Hz"), "period_us": Reading(unit="µs"),
                "elapsed_s": Reading(unit="s"), "channel": Reading()}
    actions = ["start_pulses", "stop_pulses", "hold_open", "close_gate"]
    poll_hz = 5

    def open(self):
        self.channel = int(self.options.get("channel", 1))
        if not 0 <= self.channel <= 7:
            raise ValueError(f"channel {self.channel}: the Pulse Streamer's digital outputs are 0-7")
        self.streamer = _pulse_box.acquire(self.options.get("address"))
        print(f"  [laser pulses] D{self.channel} on {self.streamer}, nothing sent", flush=True)

    # --- Params ----------------------------------------------------------------------
    def apply(self, name, value):
        value = self.params[name].clamp(float(value))
        if name == "on_us" or name == "off_us":
            value = round(value * 1000) / 1000           # the box's 1 ns steps
        elif name == "pulses":
            value = float(round(value))
        self.values[name] = value
        if self._mine_pulsing():
            self.start_pulses()                          # the newest setting, at once
        return value

    def _mine_pulsing(self):
        s = self.streamer
        return s.pulsing() and s.train["channel"] == self.channel

    # --- Actions ---------------------------------------------------------------------
    def start_pulses(self):
        count = int(self.values["pulses"])
        self.streamer.start_train(self.channel, self.values["on_us"] * 1000, self.values["off_us"] * 1000,
                                  runs=count or None)

    def stop_pulses(self):
        if self._mine_pulsing():
            self.streamer.stop_train()

    def hold_open(self):
        """The line held high: the laser emits CW through its gate."""
        self.streamer.hold_line(self.channel, True)

    def close_gate(self):
        """Pulses stopped and the line held low."""
        self.streamer.hold_line(self.channel, False)

    def on_no_clients(self):
        if self.options.get("off_when_canvas_closes", True):
            self.close_gate()
            print(f"  [laser pulses] no canvas connected, D{self.channel} low", flush=True)

    def read(self):
        on, off = self.values["on_us"], self.values["off_us"]
        period = on + off
        pulsing = self._mine_pulsing()
        high = bool(self.streamer.get_digital(self.channel)) and not pulsing
        values = {"pulsing": 1.0 if pulsing else 0.0, "line_high": 1.0 if high else 0.0,
                  "gate": "pulsing" if pulsing else "held open" if high else "closed",
                  "duty": round(100 * on / period, 3), "rate_hz": round(1e6 / period, 3),
                  "period_us": round(period, 3), "channel": float(self.channel)}
        if pulsing:
            values["elapsed_s"] = round(time.monotonic() - self.streamer.train["started"], 1)
        return values

    def close(self):
        streamer = getattr(self, "streamer", None)
        if streamer is None:
            return
        try:
            streamer.hold_line(self.channel, False)       # no beam left gated on without its controls
        except Exception as e:
            print(f"  [laser pulses] couldn't set D{self.channel} low on close: {e}", flush=True)
        finally:
            self.streamer = None
            _pulse_box.release(streamer)


DRIVER = LaserPulses
