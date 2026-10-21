"""spectral_response_series.py — run detector_spectral_response.py at each of a list of
wavelengths, then file the runs in their own folder and fit them.

    python scripts/spectral_response_series.py

Edit the PARAMETERS below, then run it from a terminal. It:

1. runs detector_spectral_response.py once per wavelength in WAVELENGTHS, in order,
   with SCAN_ARGS added to each run (its output shows here as it goes),
2. moves the files those runs wrote (each run's .csv / .xlsx / .png) from
   experiments/detector_sweep/ into a new folder there, named FOLDER_NAME
   (or series_<first>-<last>nm_<date time>) — a Graph shows it as a group,
3. runs fit_spectral_response.py on that folder: the fits plot, the slope vs.
   wavelength plot and the spreadsheet go in the same folder.

If a run fails (a device not ready, an error), the series stops there; the runs
that finished are still filed and fitted. Ctrl+C stops the current run (it
saves its points, turns the laser off and puts the mirror back) and the series.
Only files this series wrote are moved — other runs in the folder stay put.
"""

# ==== PARAMETERS ======================================================================
#WAVELENGTHS = [650, 660, 670, 680, 690, 700]
WAVELENGTHS = [450, 460, 470, 480, 490, 500, 510, 520, 530, 540, 550, 560, 570, 580, 590,
               600, 610, 620, 630, 640, 650, 660, 670, 680, 690, 700]   # nm, run in this order

SCAN_ARGS = {                               # added to every run (detector_spectral_response.py's
    "width": 10,                            # flags, without the --; leave one out for its default)
    "start": 90,
    "stop": 60,
    "points": 20,
    "spacing": "power",
    "name": "run A",
}

FOLDER_NAME = ""                            # "" = series_<first>-<last>nm_<date time>
LASER_ON_BETWEEN_RUNS = False               # True: skip turning the laser off between runs
                                            # (off after the last one, and if a run fails)
SHOW_PLOTS = True                           # open the two plots at the end (they're saved either way)
# =======================================================================================

import glob
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
SCAN = os.path.join(HERE, "detector_spectral_response.py")
FIT = os.path.join(HERE, "fit_spectral_response.py")
DATA_DIR = os.path.join(ROOT, "experiments", "detector_sweep")


def run_files():
    """The run files at the top of the data folder now (not in its subfolders)."""
    return set(glob.glob(os.path.join(DATA_DIR, "sweep_*")))


def scan_command(wavelength, last):
    cmd = [sys.executable, SCAN, "--wavelength", f"{wavelength:g}"]
    for key, value in SCAN_ARGS.items():
        flag = "--" + key.replace("_", "-")
        if value is True:
            cmd.append(flag)
        elif value not in (None, False):
            cmd += [flag, str(value)]
    if LASER_ON_BETWEEN_RUNS and not last:
        cmd.append("--leave-laser-on")
    return cmd


def laser_off():
    """After a failed run with the laser left on: switch it off through the instrument server."""
    try:
        sys.path.insert(0, HERE)
        from calibrate_nd_filter import connect
        from detector_spectral_response import laser_off as turn_off
        client = connect()
        turn_off(client, SCAN_ARGS.get("laser", "superk"))
        client.enabled = False
        time.sleep(0.2)
    except Exception as exc:                                   # never hide the run's own error
        print(f"Couldn't turn the laser off ({exc}) — check it on the canvas!")


def main():
    if not WAVELENGTHS:
        print("WAVELENGTHS is empty — nothing to run.")
        return 1
    os.makedirs(DATA_DIR, exist_ok=True)
    started = datetime.now()
    before = run_files()
    done, failed = [], None
    for n, wavelength in enumerate(WAVELENGTHS, 1):
        last = n == len(WAVELENGTHS)
        print(f"\n===== {n}/{len(WAVELENGTHS)}: {wavelength:g} nm  ({datetime.now():%H:%M:%S}) =====\n", flush=True)
        try:
            code = subprocess.call(scan_command(wavelength, last), cwd=ROOT)
        except KeyboardInterrupt:
            code = "Ctrl+C"
        if code != 0:
            failed = (wavelength, code)
            break
        done.append(wavelength)
    if failed and LASER_ON_BETWEEN_RUNS:
        laser_off()                                            # the failed run may have left it on

    new = sorted(run_files() - before)
    print(f"\n===== series {'stopped at ' + format(failed[0], 'g') + ' nm' if failed else 'finished'}: "
          f"{len(done)} of {len(WAVELENGTHS)} runs complete =====")
    if not new:
        print("No run files were written, so there's nothing to file or fit.")
        return 1

    name = FOLDER_NAME.strip() or (f"series_{min(WAVELENGTHS):g}-{max(WAVELENGTHS):g}nm_"
                                   f"{started:%Y%m%d_%H%M%S}")
    folder = os.path.join(DATA_DIR, name)
    if os.path.exists(folder):
        folder += f"_{started:%H%M%S}"
    os.makedirs(folder)
    for path in new:
        shutil.move(path, os.path.join(folder, os.path.basename(path)))
    print(f"moved {len(new)} files to {folder}")

    if not glob.glob(os.path.join(folder, "*.csv")):
        print("No .csv files among them, so there's nothing to fit.")
        return 1
    print("\nfitting...")
    fit = [sys.executable, FIT, folder] + ([] if SHOW_PLOTS else ["--no-show"])
    subprocess.call(fit, cwd=ROOT)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
