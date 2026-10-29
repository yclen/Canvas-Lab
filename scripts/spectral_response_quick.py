"""spectral_response_quick.py — the PDA45's spectral response from one power per wavelength.

    python scripts/spectral_response_quick.py --wavelengths 450:700:10
    python scripts/spectral_response_quick.py --wavelengths 500,550,600 --target 0.02 --name dye A

The full sweep (detector_spectral_response.py) showed the PDA45 is linear in
power, so one well-measured power per wavelength gives the slope, once both
zero levels are taken off. This script:

1. Dark, laser off: the PDA45's dark count rate (mirror down), then the PM100D's
   zero at every wavelength of the series (mirror up — the meter divides its
   photocurrent by the sensor's responsivity at its correction wavelength, so
   the zero in mW is different at each one).
2. Laser on, and --warmup s (10) of watching the power before anything is measured.
   It stays on for the whole series.
3. At each wavelength, mirror up: sets the band and the meter's wavelength, moves
   the ND stage until the power is within --tolerance % of --target mW (the
   ND calibration's slope gives the step; the measured power is what counts),
   and reads the power. Mirror down: --points count readings. Mirror up: the
   power again, so laser drift between the two is bracketed.

   response = (counts - dark) / (mean of the two powers - zero)   counts/s per mW
   and per photon (÷ photons/s in 1 mW at that wavelength).

The mirror is only flipped down once the power is on target, so the PDA45 never
sees the light while the ND stage is hunting.

Output: each run gets its own folder,
experiments/spectral_response_quick/[--folder/]quick_<first>-<last>nm[_name]_<time>/,
holding <the same name>.csv (one row per wavelength, rewritten after each), .xlsx
(data, dark, settings, warmup sheets) and .png (response per mW and per photon vs.
wavelength). A Graph lists the run folder as one run, not as a group.

The laser goes off at the end (also on an error or Ctrl+C) unless
--leave-laser-on; the mirror is put back where it was. --laser "" leaves the
laser alone: then it must be OFF at the start (for the dark) — the script asks
you to turn it on after the dark readings.
"""

import argparse
import csv
import math
import os
import sys
import time
from datetime import datetime

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from calibrate_nd_filter import (READ_PERIOD_S, Abort, average_power, connect,   # noqa: E402
                                 device_ok, move_stage, reading, set_mirror)
from detector_spectral_response import (laser_off, laser_on, mean_std,          # noqa: E402
                                        pda_average, set_band)
import canvas_run                                                                 # noqa: E402
import power_to_position                                                          # noqa: E402

DATA_FOLDER = "spectral_response_quick"
PLOT = {"x": ["wavelength_nm"],
        "y": ["response_per_mW", "response_per_photon", "count_net", "power_net_mW"],
        "labels": {"wavelength_nm": "wavelength (nm)",
                   "response_per_mW": "response (counts/s per mW)",
                   "response_per_photon": "response (counts per photon)",
                   "count_net": "count rate - dark (counts/s)",
                   "power_net_mW": "power - zero (mW)"}}
UNITS = {"target": "mW", "width": "nm", "warmup": "s", "tolerance": "%", "settle": "s"}
OUT_DIR = os.path.join(canvas_run.EXPERIMENTS, DATA_FOLDER)
PHOTONS_PER_MW_NM = 1e-3 / (6.62607015e-34 * 2.99792458e8 / 1e-9)   # photons/s in 1 mW, per nm
MAX_ND_STEPS = 5                # tries to land on the target power before giving up on a wavelength
METER_SETTLE_S = 0.3            # after changing the meter's correction wavelength

COLUMNS = [
    ("wavelength_nm", "wavelength (nm)"),
    ("band_center_nm", "band center (nm)"),
    ("band_width_nm", "band width (nm)"),
    ("meter_wavelength_nm", "meter wavelength (nm)"),
    ("position_mm", "ND position (mm)"),
    ("nd_steps", "ND steps"),
    ("power_before_mW", "power before (mW)"),
    ("power_after_mW", "power after (mW)"),
    ("power_drift_pct", "power drift (%)"),
    ("pm_zero_mW", "meter zero (mW)"),
    ("power_net_mW", "power - zero (mW)"),
    ("count_rate", "count rate (counts/s)"),
    ("count_rate_std", "count rate std (counts/s)"),
    ("dark_rate", "dark rate (counts/s)"),
    ("count_net", "count rate - dark (counts/s)"),
    ("voltage_V", "voltage (V)"),
    ("voltage_std_V", "voltage std (V)"),
    ("dark_voltage_V", "dark voltage (V)"),
    ("overflows", "overflows (max)"),
    ("clipped", "clipped (max)"),
    ("response_per_mW", "response (counts/s per mW)"),
    ("voltage_per_mW", "voltage - dark per mW (V/mW)"),
    ("photons_per_s", "photons/s in (power - zero)"),
    ("response_per_photon", "response (counts per photon)"),
    ("time", "measured at"),
    ("note", "note"),
]


def now():
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def parse_wavelengths(text):
    """'450:700:10' (first:last:step, last included), '500,550,600', or a mix: '450:500:25,600'."""
    out = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if ":" in part:
            bits = [float(b) for b in part.split(":")]
            if len(bits) != 3 or bits[2] <= 0:
                raise ValueError(f"{part!r}: use first:last:step with a step > 0")
            first, last, step = bits
            n = int(math.floor(abs(last - first) / step + 1e-9))
            sign = 1 if last >= first else -1
            out += [round(first + sign * step * i, 6) for i in range(n + 1)]
        else:
            out.append(float(part))
    if not out:
        raise ValueError("no wavelengths")
    return out


def nd_step(position, power_mw, target_mw, low, high):
    """The ND position that should give target_mw, from power_mw at `position`
    (power ∝ 10 ** (SLOPE * mm)), kept inside [low, high]."""
    mm = position + math.log10(target_mw / power_mw) / power_to_position.SLOPE
    return min(high, max(low, mm))


# --- Measuring -----------------------------------------------------------------------
def meter_zeros(client, meter, wavelengths, samples):
    """The meter's reading with the laser off, at each correction wavelength: {nm: (mW, std)}."""
    zeros = {}
    for nm in wavelengths:
        canvas_run.check_stop()
        client.set(meter, "wavelength", nm)
        time.sleep(METER_SETTLE_S)
        watts, std = average_power(client, meter, samples)
        zeros[nm] = (watts * 1e3, std * 1e3)
        print(f"  meter zero at {nm:g} nm: {watts * 1e3:+.4g} mW ± {std * 1e3:.2g}")
    return zeros


def warm_up(client, meter, seconds):
    """Watch the power for `seconds` (the laser's start-up wobble); returns [(s, mW)]."""
    print(f"Warm-up: {seconds:g} s")
    trace, t0, next_print = [], time.monotonic(), 0.0
    while True:
        canvas_run.check_stop()
        time.sleep(READ_PERIOD_S)
        t = time.monotonic() - t0
        watts = reading(client, meter, "power")
        if watts is not None:
            trace.append((round(t, 3), watts * 1e3))
        if t >= next_print and trace:
            print(f"  {t:5.1f} s   {trace[-1][1]:10.5g} mW")
            next_print += 1.0
        if t >= seconds:
            return trace


def find_power(client, args, position, zero_mw, low, high):
    """Move the ND stage until (power - zero) is within --tolerance % of --target.
    Returns (position, steps, power_mW, std_mW) — power_mW is the raw reading."""
    at = move_stage(client, args.stage, position)
    for step in range(1, MAX_ND_STEPS + 1):
        time.sleep(args.settle)
        watts, std = average_power(client, args.meter, args.samples)
        mw = watts * 1e3
        net = mw - zero_mw
        if net > 0 and abs(net / args.target - 1) * 100 <= args.tolerance:
            return at, step, mw, std * 1e3
        if net <= 0:
            raise Abort(f"no power on the meter at {at:.3f} mm ({mw:.3g} mW, zero {zero_mw:.3g}) — "
                        f"is the laser on and the beam reaching the meter?")
        new = nd_step(at, net, args.target, low, high)
        if abs(new - at) < 0.005:                       # at the end of the stage's range
            return at, step, mw, std * 1e3
        at = move_stage(client, args.stage, new)
    return at, MAX_ND_STEPS, mw, std * 1e3


def measure_one(client, args, nm, position, zero_mw, dark, low, high, gate):
    """One wavelength: band + meter, power on target, counts, power again. Ends mirror up."""
    row = {"wavelength_nm": nm, "pm_zero_mW": zero_mw, "dark_rate": dark["count_rate"],
           "dark_voltage_V": dark["voltage_V"]}
    center, width = set_band(client, args.band, nm, args.width)
    client.set(args.meter, "wavelength", nm)
    time.sleep(METER_SETTLE_S)
    row.update(band_center_nm=center, band_width_nm=width,
               meter_wavelength_nm=client.device(args.meter)["params"]["wavelength"]["value"])

    set_mirror(client, args.mirror, up=True)
    at, steps, before, _ = find_power(client, args, position, zero_mw, low, high)
    row.update(position_mm=at, nd_steps=steps, power_before_mW=before)
    off = (before - zero_mw) / args.target - 1
    if abs(off) * 100 > args.tolerance:
        row["note"] = f"power {off:+.0%} off target (ND range end?)"
    if before - zero_mw > args.max_power_factor * args.target:      # never flood the detector
        row["note"] = f"skipped: {before:.3g} mW is over {args.max_power_factor:g}× the target"
        row["time"] = now()
        return row, at

    set_mirror(client, args.mirror, up=False)
    row.update(pda_average(client, args.pda, args.points, gate))
    set_mirror(client, args.mirror, up=True)
    time.sleep(args.settle)
    after, _ = average_power(client, args.meter, args.samples)
    after *= 1e3

    power = (before + after) / 2 - zero_mw
    row.update(power_after_mW=after, power_net_mW=power, time=now(),
               power_drift_pct=(after - before) / before * 100 if before else None)
    if row.get("count_rate") is not None and dark["count_rate"] is not None:
        row["count_net"] = row["count_rate"] - dark["count_rate"]
        row["response_per_mW"] = row["count_net"] / power
        row["photons_per_s"] = power * nm * PHOTONS_PER_MW_NM
        row["response_per_photon"] = row["count_net"] / row["photons_per_s"]
    if row.get("voltage_V") is not None and dark["voltage_V"] is not None:
        row["voltage_per_mW"] = (row["voltage_V"] - dark["voltage_V"]) / power
    return row, at


# --- Saving --------------------------------------------------------------------------
def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[k for k, _ in COLUMNS], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_xlsx(rows, dark, zeros, settings, warmup, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    def bold_header(ws):
        for cell in ws[1]:
            cell.font = Font(bold=True)

    wb = Workbook()
    data = wb.active
    data.title = "data"
    data.append([h for _, h in COLUMNS])
    for row in rows:
        data.append([row.get(k) for k, _ in COLUMNS])
    bold_header(data)
    for i, (_, header) in enumerate(COLUMNS, 1):
        data.column_dimensions[data.cell(1, i).column_letter].width = max(12, len(header) + 2)
    data.freeze_panes = "A2"

    zero = wb.create_sheet("dark")
    zero.append(["laser off", "value", "std"])
    zero.append(["PDA45 count rate (counts/s)", dark.get("count_rate"), dark.get("count_rate_std")])
    zero.append(["PDA45 voltage (V)", dark.get("voltage_V"), dark.get("voltage_std_V")])
    zero.append([])
    zero.append(["meter wavelength (nm)", "meter zero (mW)", "std (mW)"])
    for nm, (mw, std) in zeros.items():
        zero.append([nm, mw, std])
    bold_header(zero)
    zero.column_dimensions["A"].width = 24

    info = wb.create_sheet("settings")
    for key, value in settings.items():
        info.append([key, value if isinstance(value, (int, float, str, type(None))) else str(value)])
    info.column_dimensions["A"].width = 28
    info.column_dimensions["B"].width = 60
    for cell in info["A"]:
        cell.font = Font(bold=True)

    warm = wb.create_sheet("warmup")
    warm.append(["time since emission on (s)", "power (mW)"])
    for row in warmup:
        warm.append(list(row))
    bold_header(warm)
    warm.column_dimensions["A"].width = 28
    wb.save(path)


def save_plot(rows, settings, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    good = [r for r in rows if r.get("response_per_mW") is not None]
    if not good:
        return False
    nm = [r["wavelength_nm"] for r in good]
    fig, (ax_mw, ax_ph) = plt.subplots(1, 2, figsize=(12, 4.6))
    ax_mw.plot(nm, [r["response_per_mW"] for r in good], "o-", ms=4, lw=1)
    ax_mw.set_ylabel("counts/s per mW")
    ax_mw.set_title("response per mW")
    ax_ph.plot(nm, [r["response_per_photon"] for r in good], "o-", ms=4, lw=1, color="tab:green")
    ax_ph.set_ylabel("counts per photon")
    ax_ph.set_title("response per photon")
    for ax in (ax_mw, ax_ph):
        ax.set_xlabel("wavelength (nm)")
        ax.set_ylim(bottom=0)
        ax.grid(True, alpha=0.3)
    fig.suptitle(f"PDA45 spectral response at {settings['target_mW']:g} mW, dark "
                 f"{settings.get('dark_rate')} counts/s  ·  {settings['started']}")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


# --- The run -------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="PDA45 spectral response: one power per wavelength.")
    p.add_argument("--wavelengths", default="450:700:10",
                   help="nm: first:last:step and/or a comma list (default 450:700:10)")
    p.add_argument("--target", type=float, default=0.02, help="power at each wavelength, mW (default 0.02)")
    p.add_argument("--tolerance", type=float, default=10.0,
                   help="how close to the target is close enough, %% (default 10)")
    p.add_argument("--max-power-factor", type=float, default=2.0,
                   help="skip a wavelength rather than flip down if the power is over this × target (default 2)")
    p.add_argument("--width", type=float, default=10.0, help="band width, nm (default 10)")
    p.add_argument("--points", type=int, default=3, help="PDA45 readings per wavelength (default 3)")
    p.add_argument("--samples", type=int, default=5, help="power readings averaged per power (default 5)")
    p.add_argument("--dark-points", type=int, default=5, help="PDA45 readings for the dark rate (default 5)")
    p.add_argument("--zero-samples", type=int, default=10,
                   help="power readings averaged for each meter zero (default 10)")
    p.add_argument("--warmup", type=float, default=10.0, help="s to wait after emission on (default 10)")
    p.add_argument("--gate", type=float, default=None,
                   help="PDA45 gate per reading, s (default: leave it as it is)")
    p.add_argument("--settle", type=float, default=0.3, help="s to wait after each move (default 0.3)")
    p.add_argument("--name", default="", help="added to the file name")
    p.add_argument("--folder", default="",
                   help="subfolder of experiments/spectral_response_quick/ to put the run's folder in, "
                        "e.g. \"reflective cap\" (made if it isn't there; default: the folder itself)")
    p.add_argument("--stage", default="zaber", help="the ND stage's device name (default zaber)")
    p.add_argument("--meter", default="pm100d", help="the power meter's device name (default pm100d)")
    p.add_argument("--mirror", default="flipper", help="the detection flip mirror's device name")
    p.add_argument("--band", default="band", help="the excitation band's device name (default band)")
    p.add_argument("--pda", default="pda45", help="the detector's device name (default pda45)")
    p.add_argument("--laser", default="superk",
                   help='the laser\'s device name ("" = don\'t touch it: off for the dark, then you turn it on)')
    p.add_argument("--power-level", type=float, default=None,
                   help="laser power setpoint, %% of max (default: leave it as it is)")
    p.add_argument("--leave-laser-on", action="store_true", help="don't turn emission off at the end")
    job = canvas_run.start(p, data_folder=DATA_FOLDER, plot=PLOT, show=["wavelengths"], units=UNITS)
    args = job.args
    try:
        args.wavelength_list = parse_wavelengths(args.wavelengths)
    except ValueError as exc:
        p.error(f"--wavelengths: {exc}")
    if args.points < 1 or args.dark_points < 1:
        p.error("--points and --dark-points must be at least 1")
    if args.target <= 0:
        p.error("--target must be > 0")

    client = None
    try:
        client = connect()
        run(client, args)
        job.complete("experiment complete")
    except canvas_run.Stopped:
        print("\nStopped from the canvas. The wavelengths so far are saved.")
        job.stopped("stopped; the wavelengths so far are saved")
    except Abort as exc:
        print(f"\nStopped: {exc}")
        job.fail(str(exc))
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nStopped (Ctrl+C). The wavelengths so far are saved.")
        job.stopped("stopped with Ctrl+C; the wavelengths so far are saved")
        sys.exit(1)
    finally:
        if client is not None:
            client.enabled = False
            time.sleep(0.2)


def run(client, args):
    """The measurement, with the laser turned off at the end whatever happens."""
    if args.laser:
        device_ok(client, args.laser)
    try:
        measure(client, args)
    finally:
        if args.laser and not args.leave_laser_on:
            laser_off(client, args.laser)


def measure(client, args):
    stage = device_ok(client, args.stage)
    device_ok(client, args.meter)
    device_ok(client, args.pda)
    device_ok(client, args.band)
    mirror = device_ok(client, args.mirror)
    if reading(client, args.stage, "homed") != 1:
        raise Abort(f"{args.stage} isn't homed — home it on the canvas first")
    was_up = mirror["values"].get("is_up")
    if was_up is None:
        raise Abort(f"{args.mirror}'s position is unknown (no readback) — on the canvas, "
                    f"use It's at … or Find position first")
    low = max(stage["params"]["target"]["min"], power_to_position.VALID_MM[0])
    high = min(stage["params"]["target"]["max"], power_to_position.VALID_MM[1])
    wavelengths = args.wavelength_list

    if args.gate is not None:
        client.set(args.pda, "gate", args.gate)
        time.sleep(0.5)
    gate = client.device(args.pda)["params"]["gate"]["value"] or 0.2

    out_dir = os.path.join(OUT_DIR, args.folder.strip()) if args.folder.strip() else OUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    if out_dir != OUT_DIR:                               # so a Graph opened on the subfolder knows the columns
        canvas_run.update_folder_file(out_dir, plot=canvas_run.plot_spec(PLOT))
    started = datetime.now()
    label = f"_{args.name}" if args.name else ""
    run_name = f"quick_{min(wavelengths):g}-{max(wavelengths):g}nm{label}_{started:%Y%m%d_%H%M%S}"
    run_dir = os.path.join(out_dir, run_name)            # the run's own folder, its files named the same
    os.makedirs(run_dir, exist_ok=True)
    base = os.path.join(run_dir, run_name)
    write_csv([], base + ".csv")                         # from the start, so a Graph sees a run, not a group
    settings = {"started": now(), "wavelengths_nm": ", ".join(f"{w:g}" for w in wavelengths),
                "target_mW": args.target, "tolerance_pct": args.tolerance, "width_nm": args.width,
                "pda_points": args.points, "pda_gate_s": gate, "power_samples": args.samples,
                "dark_points": args.dark_points, "zero_samples": args.zero_samples,
                "warmup_s": args.warmup, "settle_s": args.settle,
                "nd_slope_dex_per_mm": power_to_position.SLOPE, "nd_range_mm": f"{low:g}–{high:g}",
                "devices": f"stage {args.stage}, meter {args.meter}, mirror {args.mirror}, "
                           f"band {args.band}, detector {args.pda}, laser {args.laser or '-'}"}
    rows, dark, zeros, warmup = [], {}, {}, []
    canvas_run.dataset(base + ".csv", label=" · ".join(
        [s for s in (args.folder.strip(), args.name, f"{args.target:g} mW") if s]))
    total = len(wavelengths)
    print(f"{total} wavelengths, {wavelengths[0]:g} → {wavelengths[-1]:g} nm, at {args.target:g} mW")
    print(f"Writing {os.path.relpath(base, ROOT)}.xlsx / .csv / .png\n")

    try:
        # 1. Dark, laser off
        canvas_run.stage("dark readings")
        if args.laser and reading(client, args.laser, "emission") == 1:
            print("Laser emission is on — turning it off for the dark readings")
            laser_off(client, args.laser)
            time.sleep(1.0)
        set_mirror(client, args.mirror, up=False)
        dark = pda_average(client, args.pda, args.dark_points, gate)
        settings.update(dark_rate=dark["count_rate"], dark_rate_std=dark["count_rate_std"],
                        dark_voltage_V=dark["voltage_V"])
        print(f"PDA45 dark: {dark['count_rate']} counts/s ± {dark['count_rate_std']}, "
              f"{dark['voltage_V']} V")
        set_mirror(client, args.mirror, up=True)
        zeros = meter_zeros(client, args.meter, wavelengths, args.zero_samples)

        # 2. Laser on, at the first wavelength, ND near the target
        canvas_run.stage("laser warm-up")
        center, width = set_band(client, args.band, wavelengths[0], args.width)
        client.set(args.meter, "wavelength", wavelengths[0])
        position = power_to_position.power_to_position(args.target, clamp=True)
        move_stage(client, args.stage, position)
        if args.laser:
            laser_on(client, args)
            laser = client.device(args.laser)
            settings.update({f"laser {k}": v for k, v in laser["values"].items()
                             if isinstance(v, (int, float, str))})
            settings["laser power_level"] = laser["params"]["power_level"]["value"]
        else:
            input("Dark readings done. Turn the laser ON, then press Enter… ")
        warmup = warm_up(client, args.meter, args.warmup)

        # 3. Each wavelength
        print(f"\n{'nm':>6} {'mm':>8} {'mW':>10} {'drift':>7} {'counts/s':>11} {'cps/mW':>11} {'cnt/photon':>11}")
        for i, nm in enumerate(wavelengths, 1):
            canvas_run.check_stop()
            canvas_run.progress(i - 1, total, f"{nm:g} nm")
            row, position = measure_one(client, args, nm, position, zeros[nm][0], dark,
                                        low, high, gate)
            rows.append(row)
            write_csv(rows, base + ".csv")
            fmt = lambda v, f: "-" if v is None else format(v, f)    # noqa: E731
            flags = "".join([" OVERFLOW" if row.get("overflows") else "",
                             " CLIPPED" if row.get("clipped") else "",
                             f"  ({row['note']})" if row.get("note") else ""])
            print(f"{nm:6g} {row['position_mm']:8.3f} {fmt(row.get('power_net_mW', row['power_before_mW']), '10.4g')} "
                  f"{fmt(row.get('power_drift_pct'), '+6.1f')}% {fmt(row.get('count_rate'), '11.4g')} "
                  f"{fmt(row.get('response_per_mW'), '11.4g')} {fmt(row.get('response_per_photon'), '11.3e')}{flags}")
            canvas_run.progress(i, total, f"{nm:g} nm")
    finally:
        settings["finished"] = now()
        if rows or dark:
            write_csv(rows, base + ".csv")
            try:
                write_xlsx(rows, dark, zeros, settings, warmup, base + ".xlsx")
                print(f"\nSpreadsheet: {os.path.relpath(base, ROOT)}.xlsx")
            except ImportError:
                print("\nNo openpyxl (pip install openpyxl) — the data is in the CSV only.")
            if save_plot(rows, settings, base + ".png"):
                print(f"Plot: {os.path.relpath(base, ROOT)}.png")
        current = reading(client, args.mirror, "is_up")
        if current is not None and current != was_up:
            set_mirror(client, args.mirror, up=bool(was_up))
            print(f"Detection mirror back {'up' if was_up else 'down'}")
    print("Done.")


if __name__ == "__main__":
    main()
