# Canvas Lab — Building an app

> How to add another app window like the **Spectrometer** (`spectrometer_gui.py`) and
> **Power Sweep** (`power_sweep_gui.py`): what every app is, the files it needs, the layout
> and behaviour they all share, and a checklist. What `gui_kit.py` offers is in its own
> docstring; the apps as objects on the canvas are in [OBJECTS.md](OBJECTS.md) (*Apps*,
> *App launchers*).

---

## What an app is

- **Its own window, its own program.** A pygame window (`gui_kit.BaseApp`), started on its own
  (`python my_gui.py`) or from its launcher object on the canvas (▶ opens, ✕ closes).
- **Devices only through the instrument server.** An app never opens hardware. It uses an
  `instruments.InstrumentClient` (which starts the server if nothing is listening), so it runs
  beside the canvas and both see the same devices: a value set in one shows in the other.
- **An engine and a window.** The measuring lives in a plain module with no GUI
  (`power_sweep.py`, `spectrometer_client.py`) that scripts can use too; the window
  (`*_gui.py`) only shows it and drives it.
- **Same look and feel as the canvas.** The canvas's colors and font, the instrument "body" with
  a dark screen, a panel of controls on the right, a status bar at the bottom.
- **Tries out without the bench.** `--sim` runs it against pretend devices on a server of its own.

## The files

For an app called *Thing* (`thing`):

| File | What it is |
|---|---|
| `thing.py` | the engine: settings, the measurement on a thread, saving / loading runs |
| `thing_gui.py` | the window: a `BaseApp` subclass, `main()` with `--sim` and device overrides |
| `assets/thing.png` | the icon, 256 × 256 (the window, the launcher object) |
| `assets/thing.ico` | the same at 16–256 px (Windows' taskbar) |
| `things.py` | a `ThingApp(AppLauncher)` class: the canvas object |
| `devices_sim.json` | a sim entry for any device the app uses that isn't there yet |
| `README.md`, `docs/OBJECTS.md` | a line in each (see *Docs* below) |

An app that's only a view of one device (the spectrometer) can have a *client* module
(`spectrometer_client.py`: the device's params and actions as methods) in place of a sweep engine.
An app with no devices at all (Quantum Yield: it reads files other tools wrote) keeps the engine
for loading and the maths, and leaves out the runner, `--sim`, the light and the DEVICES rows.

---

## 1. The engine (`thing.py`)

Model it on `power_sweep.py`. Its docstring says, in words, what the measurement does —
which devices, in what order, what's subtracted, how it's saved — and shows the script use:

```python
from thing import Settings, Runner, save_run

runner = Runner().connect()            # waits for the instrument server
run = runner.measure(Settings(points=20))
save_run(run, name="R6G")
runner.close()
```

**Devices by role.** `DEVICES = {"stage": "zaber", "meter": "pm100d", …}`: role → the device's
name in `devices.json`. Code says `self.devices["meter"]`, never a name; `main()` gives each role a
`--role name` flag so another device can stand in.

**Settings** are a `@dataclass` of plain numbers and strings with defaults (and a comment per
field). The window keeps them in `saves/thing_settings.json`; a run copies them
(`dataclasses.replace`) so editing during a run can't change it.

**The runner** (Power Sweep's `Sweeper`, Spectral Response's `Responder`) owns one `InstrumentClient`.
Subclass `bench.Bench`: it has all of the below except `measure` / `start_measure`, and the steps
on the bench (`_need`, `_laser_on` / `_warm_up` / `_laser_off`, `_set_wavelength`, `_set_mirror` /
`_restore_mirror`, `_move`, `_samples`, `_sleep`, `_wait`); set `CLIENT_NAME`, `DONE`, `STOPPED`.

- `start()` — `client.want("thing", True)`, `client.start()`: connect without waiting (the window).
- `connect()` — the same and wait for the device list (scripts).
- `close()` — stop, join the thread, `client.want("thing", False)`.
- `status(role)` — `"offline" / "missing" / "starting" / "ok" / "error"`;
  `values(role)` — the device's readings (`{}` unless ok); `param(role, name)` — `{min, max, unit, value}`.
- `measure(settings)` — blocks (scripts). `start_measure(settings)` — the same on a thread
  (the window), via a `_launch(kind, work)` that sets and clears the state below.
- `stop()` — sets a `threading.Event`; the work checks it between steps (`_sleep`, `_wait`
  raise `Stopped`) and keeps the points so far.

What the window watches, all plain attributes written only by the thread:

| | |
|---|---|
| `busy` | the thread is alive |
| `state` | `idle / running / done / stopped / error` |
| `kind` | which measurement is running (or ran last) |
| `phase` | what it's doing now, in words — the status bar shows it |
| `progress` | `(done, of)` |
| `message` | how the last one ended — the window says it when `state` changes |
| `run` (or `power_run` …) | the newest run, growing point by point while it runs |

**Talking to devices:**

- `client.set(device, param, value)` queues a value; repeats of the last value sent are skipped,
  so call `client.forget(device, param)` first for anything the device can change by itself
  (a position, a mirror) or the second "go back there" never goes.
- `client.send({"op": "action", "device": name, "name": "emission_off"})` runs a driver action.
- Wait for the device to *say* it got there (`_wait(lambda: …, timeout, "what")`), never a fixed sleep.
- A fresh reading after a move: settle, throw away the reading under way, then average new ones
  (Power Sweep's `_samples` / `_fresh`).
- Check what you rely on before starting (`_need(role, …)`: on the server and ok; homed; the
  laser on) and raise `SweepError` with a sentence the user can act on — it lands in the status bar.
- Put things back afterwards (a mirror, the laser) in a `finally`, even after a stop or an error.

**Saving** — one CSV per run in `experiments/thing/<YYYY-MM-DD>/<HHMMSS>[_name]_<kind>.csv`:
`# key: value` header lines (the settings, darks, start time, the notes, the files it depends
on), then the columns at full precision. `load_run(path)` reads one back (and what it names).
`run.name`, `run.path` (None until saved), `run.column("x")`, `len(run)`.

---

## 2. The window (`thing_gui.py`)

### Skeleton

```python
"""thing_gui.py — the Thing window: <one line>.

    python thing_gui.py
    python thing_gui.py --sim        # pretend hardware: its own instrument server
                                     # (devices_sim.json, port 47899), nothing on the bench moves

<What's on each tab and panel tab, in the same layout as power_sweep_gui.py's docstring.>
Settings are kept for next time (saves/thing_settings.json).
"""

import argparse, dataclasses, json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SIM_PORT = 47899
if "--sim" in sys.argv:                 # before instruments is imported: it reads these once
    os.environ.setdefault("CANVAS_INSTRUMENT_PORT", str(SIM_PORT))
    os.environ.setdefault("CANVAS_DEVICES", "devices_sim.json")

import pygame  # noqa: E402

sys.path.insert(0, HERE)
from gui_kit import BaseApp, Plot, Series, ...  # noqa: E402
from thing import DEVICES, Settings, Runner, ...  # noqa: E402


class App(BaseApp):
    TITLE = "Thing"
    APP_ID = "Yaakov.ThingApp"          # its own taskbar button and icon
    ICON = os.path.join(HERE, "assets", "thing.png")
    MIN_WINDOW = (900, 760)
    TEXT_FIELDS = ("sample", "notes")
    LABELS = {...}                      # field -> label
    EDIT_ORDERS = [[...], ["sample", "notes"]]   # Tab goes round these

    def update(self): ...               # say how a run ended; follow it onto its tab
    def draw(self, surface, area): ...  # the instrument (left), the panel (right)
    def status_line(self): ...          # the phase while running, else offline / the file shown
    def on_event(self, event): self.plots[self.tab].handle(event, self.mouse)
    def on_key(self, event): ...        # Ctrl+S saves
    def close(self): self.runner.close()


def main():
    parser = argparse.ArgumentParser(description="...")
    parser.add_argument("--sim", action="store_true", help=f"... (port {SIM_PORT})")
    for role, name in DEVICES.items():
        parser.add_argument(f"--{role}", default=name, help=f"the {role}'s device name (default {name})")
    args = parser.parse_args()
    App(Runner({r: getattr(args, r) for r in DEVICES}), sim=args.sim).run()
```

Start by copying `power_sweep_gui.py` and cutting it down: most of an app is the same drawing
with different fields.

### The layout

```
┌──────────────────────────────────────────────────────┬──────────────────┐
│ ┌ body ────────────────────────────────────────────┐ │ Instrument │ Data│
│ │ Thing   [Tab A | Tab B]   [RUNNING 3 / 20]     ● │ │ ───────────────  │
│ │ ┌ screen ──────────────────────────────────────┐ │ │ [  RUN THING   ] │
│ │ │                                              │ │ │ SECTION ──────── │
│ │ │                 Plot                         │ │ │ Field     12 mm  │
│ │ │                                              │ │ │ Field      5     │
│ │ └──────────────────────────────────────────────┘ │ │ DEVICES ──────── │
│ └──────────────────────────────────────────────────┘ │ Stage   12.0 mm  │
├──────────────────────────────────────────────────────┴──────────────────┤
│ status bar: notes (say), the phase, offline …               file shown  │
└─────────────────────────────────────────────────────────────────────────┘
```

- **The instrument** (left; `draw_instrument`): the body (`BODY`, rounded, a shadow below), its
  header — the name, the **screen tabs** (one per kind of plot; leave them out if there's one),
  the **chip**, the **light** (`STATUS_COLORS`: green connected, grey offline) — then the dark
  screen (`SCREEN`) with the plot, clipped to it.
- **The chip** says what the screen shows, one of: `RUNNING n / N` (`LIVE`, filling with
  progress), `WAITING`, `NO DATA`, `FILE <name>` (`ACCENT`), `STOPPED · n points` (`PENDING`),
  `ERROR · n points` (`WARN`), `MEASURED · n points · not saved` (`GOOD`).
- **The panel** (right, `PANEL_W` = 320): two tabs, kept per screen tab.
  - **Instrument** — the big `progress_button` (RUN …; while running a bar with
    `POINT n / N · stop`, and a click stops it), then sections of fields, then **DEVICES**: one
    `text_row` per device with what it says now, or its status in its color if it isn't ok,
    warnings in `WARN` (NOT HOMED, OVERFLOW, mirror unknown).
  - **Data** — SHOWN (the run on screen: name or "this session's (not saved)", when taken, the
    dark), Load… / Open folder; SAVE (Name, Notes, the green Save button, Ctrl+S); DISPLAY (log
    axis toggles, the one-line mouse hint).
- **The status bar** (`status_line`): the phase while running, "connecting…" while offline, the
  shown file's name on the right. `self.say(text, color)` puts a note there for a few seconds —
  every refusal, error and "saved …" goes through it.

### Fields

A value the user types is a **field**: a key, with a label, a unit and limits. The app says what
they are in four tables and four methods, and `gui_kit` does the clicking and typing:

```python
LABELS = {"start_mm": "Start", "points": "Points", ...}
UNITS = {"start_mm": "mm", "settle_s": "s"}
LIMITS = {"points": (2, 500), "settle_s": (0.0, 60.0)}
INTEGER_FIELDS = ("points",)

def field_value(self, key)        # self.settings.<key>, or self.<key> for text fields
def can_edit(self, key)           # not while running (text fields always)
def format_value(self, key, v)    # "12.5 mm", "20"
def parse_value(self, key, text)  # accepts a unit typed after it ("200 ms" -> 0.2 s)
def apply_value(self, key, v)     # check LIMITS (say why not), store, save the settings
```

Draw them with `field_row(surface, key, label, x, y, w, locked=busy)`; `range_row` for a
low – high pair, `choice_row` for a few options, `toggle_row` for on / off, `text_row` for a
read-only value. Each returns the y below it; a section is `y += 10`, then `self.section(...)`.

A field that is a **device's param** (the spectrometer's exposure) goes to the device, not the
settings: `apply_value` calls `client.set`, records `self.sent[key] = (value, …)`, and `update`
drops it once the device reports that value — until then `gui_kit` shows it amber.

### Plots

One `Plot` per screen tab, made once in `__init__` with its axis labels, log axes and the
cursor's number formats (`format_si` for SI prefixes):

```python
Plot("power (µW)", "counts/s", x_log=True, y_log=True,
     x_fmt=lambda v: format_si(v * 1e-6, "W"), y_fmt=lambda v: format_si(v, "counts/s"))
```

Each frame: `plot.draw(surface, screen, [Series(x, y, color=…, err=…, mark_last=running)],
mouse, empty_text)`. Pass `(-1, -1)` as the mouse while `self.modal` is up. `empty_text` says what
to do next ("press RUN THING", "run a power sweep first (or load one)"). The zoom / pan /
read-off is the plot's own; `on_event` hands it the events.

### Saving, loading, settings

- **Save** (Data tab, Ctrl+S): refused, with a note, while that run is still going or when there's
  nothing to save; otherwise `save_run(run, self.sample, self.notes)` and "saved <file>".
- **Load…**: a tkinter `askopenfilename` (hidden root, topmost), starting in the shown run's
  folder, else today's, else the app's data folder. Not while running.
- **Open folder**: `os.startfile` on the same folder.
- **Settings** load in `__init__` (unknown or bad keys ignored, so an old file never breaks it) and
  save on every change.

### Behaviour every app keeps

- Nothing blocks the frame loop: devices are read from the client's snapshot, measurements run
  on the runner's thread.
- While running, its fields are locked (shown, dimmed); the RUN button is the stop button.
- The window can always be closed: `close()` stops the run and puts the devices back.
- Every refusal says why, in a sentence (`self.say(…, WARN)`), never silently does nothing.
- Its title says "(simulated devices)" under `--sim`.

---

## 3. On the canvas (`things.py`)

Next to `SpectrometerApp` and `PowerSweepApp`:

```python
class ThingApp(AppLauncher):
    """Opens the Thing window (thing_gui.py): <one line on what it measures>."""

    TYPE = "thing_app"                  # saved type name — never rename once placed
    MENU_LABEL = "Add thing app"
    NAME = "Thing app"
    APP_NAME = "Thing"                  # shown on the object
    SCRIPT = "thing_gui.py"
    ICON_PATH = os.path.join(APP_DIR, "assets", "thing.png")
    LOG_NAME = "thing_app.log"          # in saves/: the app's output (it runs without a console)
```

That's all: defining the class registers it (Devices tab of the E menu). The launcher gives the
icon, ▶ / ✕, open / closing / error states, and finds its app again after a canvas restart. If the
app takes options (a device name), add a `Prop` and return them from `app_args()` — see
`SpectrometerApp`.

## 4. The icon

A 256 × 256 PNG that reads at 16 px on the taskbar: one bold shape from the app's own subject
(the spectrometer's is a real spectrum with the curve thickened) on a dark rounded square, few
details. Make the `.ico` from it with every size, or Windows shows it blank:

```python
from PIL import Image
Image.open("assets/thing.png").save("assets/thing.ico",
    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
```

## 5. Simulated devices

`--sim` sets `CANVAS_DEVICES=devices_sim.json` and `CANVAS_INSTRUMENT_PORT=47899` before
`instruments` is imported, so the app starts its own server with pretend devices beside the real
one. Every device the app uses needs an entry there (same name as in `devices.json`, options
`"sim://"`). Sim readings are noise around a constant — fine for the flow, not the physics.

## 6. Docs

- The app's docstring: how to run it, every tab and button, what's saved where (the user reads it).
- The engine's docstring: what the measurement does, step by step, and the script example.
- `README.md`: a line under the apps (*Some instruments also have apps…*) and a row in the file table.
- `docs/OBJECTS.md`: the launcher under *App launchers* (its icon, settings, what it opens).

---

## Checklist

- [ ] `thing.py`: `DEVICES`, `Settings`, runner (`start/connect/close/status/values`,
      `measure` + `start_measure`, `stop`), `save_run` / `load_run`, docstring.
- [ ] `thing_gui.py`: `BaseApp` subclass, fields (labels, units, limits, Tab order), plot(s),
      Instrument + Data panel tabs, chip, DEVICES rows, Ctrl+S, settings file, `--sim` and
      `--role` flags, docstring.
- [ ] `assets/thing.png` + `.ico` (all sizes).
- [ ] `ThingApp(AppLauncher)` in `things.py`.
- [ ] Sim devices in `devices_sim.json`.
- [ ] Tried: `python thing_gui.py --sim` — run, stop midway, run to the end, save, load, close
      while running; resize to the minimum; open and close from the canvas launcher.
- [ ] README and OBJECTS.md lines.
