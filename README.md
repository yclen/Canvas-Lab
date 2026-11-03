# Canvas Lab

An infinite pan / zoom canvas where you place **objects** — launchers, inputs, displays,
math, data collectors, and the lab's real hardware (stages, power meter, laser, flip
mirrors, filter wheel, detector) — wire their values together, and work in the same live
**world** from several windows at once.

## Install

Python 3.13 (Anaconda on the lab PCs).

```bash
pip install -r requirements.txt
```

A player PC only needs the first section of [requirements.txt](requirements.txt); the lab PC,
which runs the hardware, needs all of it.

## Run

- **From the taskbar:** run `make_shortcut.ps1` once (it's safe to re-run after updates), then
  pin *Canvas App* from the Start menu.
- **By hand:** `python game_loop.py`

The window opens to a **home screen**:

- **Launch world** starts the world (`world_server.py`, its own small window) and joins it.
  The world keeps running when player windows close; closing its window stops it.
- **Join world** when one is already running — on this PC or another one on the same network
  (found by itself when both run the app from this shared folder; otherwise enter the world PC's
  name or IP on the home screen). Each player has a name and a color, and sees the others'
  cursors, views and selections. The world's PC must let Python through its firewall.
- **Work on my own**: the canvas by itself, no world (only while no world is running).

The instrument server (`instrument_server.py`, the hardware) starts on its own when a device
object connects.

Some instruments also have apps: windows of their own, next to (or without) the canvas, on the
same instrument server (place the app's object on the canvas: its ▶ opens the window, ✕ closes it):
- `python spectrometer_gui.py` (*Spectrometer app*) — live preview, averaged acquires, saving,
  loading, binning and integrals, and comparing saved spectra (overlaid, A - B of their integrals).
- `python power_sweep_gui.py` (*Power Sweep app*) — the ND filter stepped through positions: power
  vs position on the PM100D, then counts vs power on the PDA45. `--sim` tries it on pretend
  hardware (its own server, `devices_sim.json`), so nothing on the bench moves.
- `python quantum_yield_gui.py` (*Quantum Yield app*) — a saved emission spectrum (400 nm to a
  cutoff), the detector's response from a `spectral_response_quick.py` run and the sample's
  absorption (power past a blank and past the sample; 91 % of the input reaching the sphere), from
  files; its *Counts vs power* tab runs Power Sweep's power-then-counts sweep (or loads one), and
  *QY vs power* turns it into the quantum yield at each power, with one number from the points up to
  10 Mcps (`--sim` as above).
- `python spectral_response_gui.py` (*Spectral Response app*) — `spectral_response_quick.py` as a
  window: the PDA45's response per mW and per photon, one power per wavelength (the ND stage brings
  each to the target). Saves the same files as the script, as it goes; `--sim` as above.

Building another one: [docs/APPS.md](docs/APPS.md).

## Controls

| | |
|---|---|
| Wheel / right-drag | zoom / pan |
| **E** | object menu (place a new object; *Machines* tab for saved groups) |
| Click | select, or use the object (press a button, drag a slider, …) |
| Ctrl+click, drag a box | select without using it |
| Right-click | menu for the selection (align, create machine, delete, …) |
| Arrow keys / **WASD** | move the selection |
| **C** / **Delete** | copy the selection at the mouse / delete it (no confirm) |
| **Ctrl+Z** | undo your last delete |
| Shift+click while placing | keep placing more |
| **Esc** | cancel placing, linking or building |

## Files

| | |
|---|---|
| `game_loop.py` | the app: window, home screen, main loop |
| `canvas.py` | the world, the player's view, the UI, the object toolkit |
| `things.py` | the catalog of object types |
| `world_server.py`, `world_link.py` | the world as its own program, and the link to player windows |
| `instrument_server.py`, `instruments.py`, `drivers/`, `devices.json` | lab hardware |
| `gui_kit.py` | what the apps share: the look, the window and its widgets, a plot |
| `spectrometer_gui.py`, `spectrometer_client.py` | the spectrometer's own window, and its client for scripts |
| `power_sweep_gui.py`, `power_sweep.py` | the Power Sweep window, and its engine (sweeps, saving) for scripts |
| `quantum_yield_gui.py`, `quantum_yield.py` | the Quantum Yield window, and its engine (loading, photon rates, the quantum yield) |
| `spectral_response_gui.py`, `spectral_response.py` | the Spectral Response window, and its engine (the measurement, saving) for scripts |
| `bench.py` | what the measuring engines share: the server connection, a run on a thread, the steps on the bench |
| `devices_sim.json` | pretend versions of the bench's devices, for trying apps (`CANVAS_DEVICES`) |
| `expressions.py` | the safe equation evaluator (Function objects) |
| `scripts/`, `calibration/` | calibration procedures and their results |
| `assets/` | icons (window, taskbar, world) |
| `saves/` | everything the app writes: your world (`Nodes.json`), view (`player.json`), machines, CSV exports, `errors.log` — not in git |

## Docs

- [docs/DESIGN.md](docs/DESIGN.md) — the vision and the reasoning behind the big decisions
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — how it works: the panel, inputs / outputs,
  the world server, devices, adding an object type
- [docs/OBJECTS.md](docs/OBJECTS.md) — what each object type does
- [docs/APPS.md](docs/APPS.md) — building an app window (like the Spectrometer and Power Sweep)
- [docs/MULTIPLAYER_STUDY.md](docs/MULTIPLAYER_STUDY.md) — the multiplayer plan (partly built)
- [docs/archive/](docs/archive/) — plans that are fully built, kept as a record
