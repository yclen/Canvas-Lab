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

The spectrometer also has a window of its own, next to (or without) the canvas:
`python spectrometer_gui.py` — live preview, averaged acquires, saving, loading, binning and integrals
(or place a *Spectrometer app* object on the canvas: its ▶ opens the window, ✕ closes it).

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
| `spectrometer_gui.py`, `spectrometer_client.py` | the spectrometer's own window, and its client for scripts |
| `expressions.py` | the safe equation evaluator (Function objects) |
| `scripts/`, `calibration/` | calibration procedures and their results |
| `assets/` | icons (window, taskbar, world) |
| `saves/` | everything the app writes: your world (`Nodes.json`), view (`player.json`), machines, CSV exports, `errors.log` — not in git |

## Docs

- [docs/DESIGN.md](docs/DESIGN.md) — the vision and the reasoning behind the big decisions
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — how it works: the panel, inputs / outputs,
  the world server, devices, adding an object type
- [docs/OBJECTS.md](docs/OBJECTS.md) — what each object type does
- [docs/MULTIPLAYER_STUDY.md](docs/MULTIPLAYER_STUDY.md) — the multiplayer plan (partly built)
- [docs/archive/](docs/archive/) — plans that are fully built, kept as a record
