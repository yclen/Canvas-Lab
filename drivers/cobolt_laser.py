"""cobolt_laser.py — a Cobolt (HÜBNER Photonics) 06-01 Series laser (06-MLD / 06-DPL).

Talks to the laser directly over its USB serial port — no Cobolt Monitor. One
device per laser, by its serial number (`device_key = "serial"`), so five
lasers are five devices.

The protocol is the one in the owner's manual (D0951-C, sections 4.2-4.6):
115200 baud 8N1, commands and answers end in CR, the laser only ever answers
(one line per command; "OK" for a command with no listed answer). The
commands are the manual's SCPI-style ones, written out in its long form
(case doesn't matter). Cobolt's own pycobolt waits 100 ms between commands
"to prevent issues with sending commands too rapidly" — so do we.

Finding the laser never opens anybody else's port: every Cobolt shows up with
USB vendor id 25DC (product 03EC = 06-MLD, 03ED = 06-DPL), and Windows' USB
serial number for the port IS the laser's S/N (COM4 = USB\\VID_25DC&PID_03EC\\32070
= S/N 32070). So "auto" picks the port from the port list alone, and still
finds the laser after Windows renumbers the COM ports. (Cobolt Monitor's own
scan writes to every port — the Arduino, the Zabers — and crashed on one.)

Safety rules, as for the SuperK:
- connecting changes nothing: the power setpoint is read, not written;
- emission changes only by an explicit action (never a linked param);
- "emission_on" is refused while the interlock is open or the laser has a
  fault, with the reason;
- emission goes OFF (STOP: standby, the TECs keep running) when the canvas
  closes or crashes (no clients left), the device is restarted / removed, a
  read fails, or the server stops.
Only one program can hold the port: close Cobolt Monitor first.

devices.json options:
  serial                  the laser's S/N (on its label / in Cobolt Monitor), e.g. "32070";
                          "auto": the first Cobolt found
  port                    "auto" (the port with that USB serial number), e.g. "COM4", or
                          "sim://" to pretend
  off_when_canvas_closes  true (default): emission off when no canvas is connected any more

params:   power — the constant-power setpoint, mW (0 to the laser's maximum setpoint, a little
          above its nominal power: 190 mW for the 180 mW 638 nm; specs hold at nominal); starts
          at the laser's own setting, so connecting changes nothing. Setting it puts the
          laser in constant-power run mode if it isn't.
readings: emission (1 / 0, or missing while it's starting up — waiting for its TECs, warming
          up, or waiting for the key / remote signal), power_out (mW), current (mA),
          interlock_ok (1/0), interlock, status (the fault, or the state when it isn't
          plain on / standby), state (the laser's own state word), run_mode, model,
          wavelength (nm, from the model number), serial, port, hours
actions:  emission_on, emission_off, clear_fault
"""

import re
import time

from drivers.base import Driver, Param, Reading

COBOLT_VID = 0x25DC
BAUD = 115200
COMMAND_GAP = 0.1                 # s between one answer and the next command (as pycobolt)
DEFAULT_MAX_MW = 100.0            # if neither the laser nor its model number gives the maximum

# STATe? answers (manual 4.6 / 7.1). "Autostart…" only while autostart is enabled.
EMITTING = {"LaserOn", "AutostartLaserOn"}
NOT_EMITTING = {"Standby", "AutostartStandby", "Aborted", "AutostartAborted", "Fault"}
STATE_TEXT = {"AutostartWaitingForKeyOn": "waiting for the key: turn it off and on again",
              "AutostartWaitingForRemote": "waiting for the remote ON signal",
              "AutostartWaitingForTecs": "waiting for its temperatures",
              "AutostartWarmingUp": "warming up",
              "Aborted": "aborted", "AutostartAborted": "aborted"}


def cobolt_ports():
    """{port: USB serial number} for the Cobolt lasers plugged into this PC."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return {}
    return {p.device: str(p.serial_number or "") for p in sorted(list_ports.comports(), key=lambda p: p.device)
            if p.vid == COBOLT_VID}


def model_info(model):
    """(wavelength nm, maximum power mW) from a model number like
    0638-06-01-0180-1100 (638 nm, 180 mW); None for a part it doesn't give."""
    parts = re.findall(r"\d+", model or "")
    if len(parts) >= 4 and len(parts[0]) == 4:
        return float(parts[0]), float(parts[3])
    return None, None


class CoboltError(IOError):
    pass


class CoboltLink:
    """The serial line to one laser: send a command, get its one-line answer."""

    def __init__(self, port):
        import serial
        self.port = port
        try:
            self.serial = serial.Serial(port, BAUD, timeout=1.0, write_timeout=1.0)
        except serial.SerialException as e:
            if "denied" in str(e).lower():
                raise IOError(f"{port} is held by another program — close Cobolt Monitor") from None
            raise
        self.serial.reset_input_buffer()
        self._last = 0.0

    def ask(self, command):
        wait = COMMAND_GAP - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self.serial.write((command + "\r").encode("ascii"))
        raw = self.serial.read_until(b"\r")          # the manual says answers end in CR; firmware
        self._last = time.monotonic()                # 1.2.1.0 sends CR LF: the LF starts the next
                                                     # answer and is stripped off it
        answer = raw.decode("ascii", "replace").strip()
        if not raw.endswith(b"\r"):
            raise CoboltError(f"no answer to {command!r} on {self.port}" +
                              (f" (got {answer!r})" if answer else ""))
        if "error" in answer.lower():
            raise CoboltError(f"the laser refused {command!r}: {answer}")
        return answer

    def close(self):
        self.serial.close()


class CoboltLaser(Driver):
    params = {"power": Param(0, DEFAULT_MAX_MW, unit="mW")}
    readings = {"emission": Reading(), "power_out": Reading(unit="mW"), "current": Reading(unit="mA"),
                "interlock_ok": Reading(), "interlock": Reading(), "status": Reading(),
                "state": Reading(kind="text"), "run_mode": Reading(kind="text"),
                "model": Reading(kind="text"), "wavelength": Reading(unit="nm"),
                "serial": Reading(kind="text"), "port": Reading(kind="text"), "hours": Reading(unit="h")}
    actions = ["emission_on", "emission_off", "clear_fault"]
    poll_hz = 1               # a read is 5-6 commands, 100 ms apart
    device_key = "serial"     # one device per laser

    @classmethod
    def device_key_value(cls, options):
        return str(options.get("serial") or "auto")

    def open(self):
        serial = str(self.options.get("serial") or "auto")
        port = str(self.options.get("port") or "auto")
        if port.startswith("sim://"):
            self.link = SimCobolt(serial)
            self.actions = CoboltLaser.actions + ["sim_open_interlock"]   # for testing refusals
        else:
            self.link = CoboltLink(self._find_port(serial) if port.lower() == "auto" else port)
        try:
            self.serial = self.link.ask("SYSTem:SERial:NUMber?")
            if serial.lower() != "auto" and self.serial != serial:
                raise CoboltError(f"{self.link.port} is laser S/N {self.serial}, not {serial}")
            self.model = self._try("SYSTem:MODel:NUMber?") or ""
            self.wavelength, model_mw = model_info(self.model)
            max_mw = self._number(self._try("LASer:POWer:SETPoint:MAX?")) or model_mw or DEFAULT_MAX_MW
            self.params = {"power": Param(0, max_mw, unit="mW")}
            self.hours = self._number(self._try("LASer:HOURs?"))
            setpoint = float(self.link.ask("LASer:ConstantPower:POWer:SETPoint?"))
            self.values = {"power": round(setpoint, 3)}                        # don't change it
            self.run_mode = self._try("LASer:RUNMode?") or ""
        except Exception:
            self.link.close()
            raise
        print(f"  [cobolt] S/N {self.serial} ({self.model or 'model ?'}) @ {self.link.port}, "
              f"max {max_mw:g} mW, {self.run_mode or 'run mode ?'}", flush=True)

    def _find_port(self, serial):
        """The port whose USB serial number is the laser's S/N ("auto": the first Cobolt)."""
        ports = cobolt_ports()
        if serial.lower() == "auto":
            if not ports:
                raise IOError("no Cobolt laser plugged in (none with USB id 25DC)")
            return next(iter(ports))
        for port, usb_serial in ports.items():
            if usb_serial == serial:
                return port
        found = ", ".join(f"{s} on {p}" for p, s in ports.items()) or "none"
        raise IOError(f"Cobolt S/N {serial} isn't plugged in (Cobolts found: {found})")

    def _try(self, command):
        """The answer, or None if this model doesn't know the command."""
        try:
            return self.link.ask(command)
        except CoboltError:
            return None

    @staticmethod
    def _number(text):
        try:
            return float(text)
        except (TypeError, ValueError):
            return None

    def apply(self, name, value):
        if name == "power":
            value = round(float(value), 3)
        return super().apply(name, value)

    def set_power(self, mw):
        if self.run_mode.lower() != "constantpower":   # the setpoint only acts in constant power
            self.link.ask("LASer:RUNMode ConstantPower")
            self.run_mode = "ConstantPower"
        self.link.ask(f"LASer:ConstantPower:POWer:SETPoint {mw:.3f}")

    def emission_on(self):
        if self.link.ask("INTerlock?").strip() != "1":            # 1 = closed
            raise RuntimeError("interlock is open: close it (the interlock plug / key), then Clear fault")
        if self.link.ask("FAULt:STATe?").strip() != "0":
            fault = self._try("FAULt?") or "?"
            raise RuntimeError(f"the laser has a fault ({fault}): Clear fault first")
        state = self.link.ask("STATe?")
        # STARt runs the start-up sequence through to Laser ON; out of Aborted (after a cleared
        # fault) the manual restarts it with AUTOstart:RESTart.
        self.link.ask("AUTOstart:RESTart" if state in ("Aborted", "AutostartAborted") else "STARt")

    def emission_off(self):
        self.link.ask("STOP")

    def clear_fault(self):
        self.link.ask("FAULt:CLEar")

    def sim_open_interlock(self):
        self.link.sim_open_interlock()

    def on_no_clients(self):
        if self.options.get("off_when_canvas_closes", True):
            self.link.ask("STOP")
            print(f"  [cobolt] S/N {self.serial}: no canvas connected, emission off", flush=True)

    def read(self):
        state = self.link.ask("STATe?")
        interlock_ok = self.link.ask("INTerlock?").strip() == "1"
        faulted = self.link.ask("FAULt:STATe?").strip() != "0"
        if faulted:
            status = self._try("FAULt?") or "fault"
        elif state in EMITTING or state in NOT_EMITTING:
            status = STATE_TEXT.get(state, "ok")
        else:
            status = STATE_TEXT.get(state, state)
        values = {"power_out": round(float(self.link.ask("LASer:POWer?")), 3),
                  "current": float(self.link.ask("LASer:CURRent?")),
                  "interlock_ok": 1.0 if interlock_ok else 0.0,
                  "interlock": "OK" if interlock_ok else "open",
                  "status": status, "state": state, "run_mode": self.run_mode, "model": self.model,
                  "serial": self.serial, "port": str(self.link.port)}
        if state in EMITTING:
            values["emission"] = 1.0
        elif state in NOT_EMITTING or faulted:
            values["emission"] = 0.0
        # (else it's on its way to Laser ON, or waiting for the key: no emission reading,
        # as for the SuperK ramping up — the object shows STARTING…, its switch "?")
        if self.wavelength:
            values["wavelength"] = self.wavelength
        if self.hours is not None:
            values["hours"] = self.hours
        return values

    def close(self):
        link = getattr(self, "link", None)
        if link is None:
            return
        try:
            link.ask("STOP")                      # no beam left running without its controls
        except Exception as e:
            print(f"  [cobolt] couldn't turn emission off on close: {e}", flush=True)
        link.close()


DRIVER = CoboltLaser


class SimCobolt:
    """A pretend laser answering the same commands (so the parsing is tested
    too). It passes through WaitingForTecs for a moment after STARt, like the
    real one. Its interlock starts closed; `sim_open_interlock()` opens it,
    which stops emission with an InterlockOpen fault, as the real one does."""

    START_SECONDS = 1.0

    def __init__(self, serial):
        self.port = "sim://"
        self.serial = "32070" if serial.lower() == "auto" else serial
        self.state, self.setpoint, self.mode = "Standby", 2.0, "ConstantPower"
        self.interlock_open, self.fault, self._started = False, "", 0.0

    def _state(self):
        if self.state == "starting":
            return "AutostartWaitingForTecs" if time.monotonic() - self._started < self.START_SECONDS else "LaserOn"
        return self.state

    def ask(self, command):
        cmd, _, arg = command.partition(" ")
        cmd = cmd.lower()
        on = self._state() == "LaserOn"
        if cmd == "laser:constantpower:power:setpoint" and arg:
            self.setpoint = float(arg)
            return "OK"
        if cmd == "laser:runmode" and arg:
            self.mode = arg
            return "OK"
        answers = {"system:serial:number?": self.serial, "system:model:number?": "0638-06-01-0180-1100",
                   "laser:power:setpoint:max?": "190.000", "laser:hours?": "147.46888733",
                   "laser:constantpower:power:setpoint?": f"{self.setpoint:.3f}",
                   "laser:runmode?": self.mode, "state?": self._state(),
                   "laser:power?": f"{self.setpoint if on else 0.0:.3f}",
                   "laser:current?": "56.7" if on else "0.0",
                   "interlock?": "0" if self.interlock_open else "1",
                   "fault:state?": "1" if self.fault else "0", "fault?": self.fault or "NoFault"}
        if cmd in answers:
            return answers[cmd]
        if cmd in ("start", "autostart:restart"):
            if self.interlock_open:
                self.state, self.fault = "Fault", "InterlockOpen"
            else:
                self.state, self._started = "starting", time.monotonic()
        elif cmd == "stop":
            self.state = "Standby" if self.state != "Fault" else "Fault"
        elif cmd == "fault:clear":
            self.fault = ""
            if self.state == "Fault":
                self.state = "Aborted"
        else:
            raise CoboltError(f"the laser refused {command!r}: Syntax error: illegal command")
        return "OK"

    def sim_open_interlock(self):
        self.interlock_open, self.state, self.fault = True, "Fault", "InterlockOpen"

    def close(self):
        if self.state != "Fault":
            self.state = "Standby"
