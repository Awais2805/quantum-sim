#!/usr/bin/env python3
"""Plot any result CSVs of the STS tools: choose x, y, lines and filters by column name.

Each tool writes one row per measurement to results/<host>/<tool>.csv: bench.csv (bench.py),
baseline.csv (baseline/baseline.py), staged.csv (bench_staged.py), compare.csv (compare.py).
Columns that mean the same thing share a name (circuit, n, w, config, gates, passes, threads,
...). Rows of all the given files are pooled, and each row also gets 'file' (the csv name
without .csv) and 'host' (its folder), so tools and machines can be put on one axis.

  python plot.py --list                                     # every csv and its columns
  python plot.py results/ar-mbp/compare.csv --x n --y run_s --by config --where circuit=rqc --logy
  python plot.py results/*/baseline.csv results/*/compare.csv --x n --y sim_med_s/run_s --by file config
  python plot.py results/parsimon/staged.csv --x config --y passes total_s --by circuit --where n=36

--y with several columns: one panel each; a/b/c in one --y takes whichever of those columns a
row has (tools name their time column differently: sim_med_s, total_s, run_s). --by: one line
per distinct value (or combination); no --by: one line. --where col=v (or col=v1,v2) keeps
matching rows; an empty value (col=v,) also keeps rows from files without that column.
Rows without a numeric y, or without an x, are left out. Several rows at the same (line, x)
are reduced with --agg (median by default). A non-numeric x (e.g. config) is drawn as grouped
bars in first-seen order. With no csv arguments, every results/*/*.csv is used.
"""
import argparse
import csv
import statistics
from pathlib import Path

import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
LABELS = {  # column -> axis label (anything else is labelled with its column name)
    "n": "qubits (n)", "w": "window bits (w)", "gates": "gates", "passes": "passes over the state",
    "run_s": "run time (s)", "total_s": "run time (s)", "sim_med_s": "simulation time (s)",
    "sim_min_s": "simulation time (s)", "compile_s": "compile time (s)", "stage_s": "stage time (s)",
    "transition_s": "transition time (s)", "io_bytes": "disk I/O (bytes)", "meas_bytes": "disk I/O (bytes)",
    "pred_bytes": "predicted disk I/O (bytes)", "sweeps": "sweeps", "ops": "ops applied",
    "nominal_gbps": "nominal bandwidth (GB/s)", "per_sweep_s": "time per sweep (s)",
    "max_diff": "max amplitude difference", "config": "configuration",
}
AGG = {"median": statistics.median, "min": min, "max": max, "mean": statistics.fmean}


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def pick(r, ycol):
    """The first of ycol's '/'-separated columns that this row has a number for."""
    return next((num(r[c]) for c in ycol.split("/") if num(r.get(c)) is not None), None)


def load(paths):
    rows = []
    for p in paths:
        for r in csv.DictReader(open(p)):
            rows.append({**r, "file": p.stem, "host": p.parent.name})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csvs", nargs="*", type=Path)
    ap.add_argument("--list", action="store_true", help="print each csv's columns and row count")
    ap.add_argument("--x")
    ap.add_argument("--y", nargs="+")
    ap.add_argument("--by", nargs="*", default=[], help="columns that split rows into lines")
    ap.add_argument("--where", nargs="*", default=[], metavar="COL=V[,V]")
    ap.add_argument("--agg", choices=list(AGG), default="median")
    ap.add_argument("--logx", action="store_true")
    ap.add_argument("--logy", action="store_true")
    ap.add_argument("--xlabel")
    ap.add_argument("--ylabel", nargs="*", default=[], help="one per --y column")
    ap.add_argument("--title")
    ap.add_argument("--out", type=Path, default=HERE / "results" / "plot.png")
    a = ap.parse_args()

    paths = a.csvs or sorted((HERE / "results").glob("*/*.csv"))
    if a.list:
        for p in paths:
            with open(p) as fh:
                cols = next(csv.reader(fh), [])
                print(f"{p} ({sum(1 for _ in fh)} rows)\n  {', '.join(cols)}")
        return
    if not a.x or not a.y:
        ap.error("--x and --y are required (or use --list)")

    rows = load(paths)
    for cond in a.where:
        col, vals = cond.split("=", 1)
        keep = set(vals.split(","))
        rows = [r for r in rows if (r.get(col) or "") in keep]

    fig, axes = plt.subplots(1, len(a.y), figsize=(5.5 * len(a.y), 4.2), squeeze=False)
    for k, (ax, ycol) in enumerate(zip(axes[0], a.y)):
        pts = [(tuple(r.get(b, "") for b in a.by), r[a.x], pick(r, ycol))
               for r in rows if r.get(a.x) not in (None, "") and pick(r, ycol) is not None]
        if not pts:
            ax.set_title(f"no rows with {a.x} and numeric {ycol}")
            continue
        numeric_x = all(num(x) is not None for _, x, _ in pts)
        order = list(dict.fromkeys(x for _, x, _ in pts))
        lines = {}
        for key, x, y in pts:
            lines.setdefault(key, {}).setdefault(x, []).append(y)
        bar = 0.8 / len(lines)
        for j, (key, by_x) in enumerate(lines.items()):
            label = ", ".join(f"{b}={v}" for b, v in zip(a.by, key)) or ycol
            if numeric_x:
                xs = sorted(by_x, key=float)
                ax.plot([float(x) for x in xs], [AGG[a.agg](by_x[x]) for x in xs], marker="o", label=label)
            else:
                xs = [x for x in order if x in by_x]
                ax.bar([order.index(x) - 0.4 + bar * (j + 0.5) for x in xs],
                       [AGG[a.agg](by_x[x]) for x in xs], bar, label=label)
        if not numeric_x:
            ax.set_xticks(range(len(order)), order)
        elif a.x in ("n", "w"):
            ax.set_xticks(sorted({float(x) for _, x, _ in pts}))
        if a.logx:
            ax.set_xscale("log")
        if a.logy:
            ax.set_yscale("log")
        ax.set_xlabel(a.xlabel or LABELS.get(a.x, a.x))
        ax.set_ylabel(a.ylabel[k] if k < len(a.ylabel) else LABELS.get(ycol.split("/")[0], ycol))
        if len(lines) > 1 or a.by:
            ax.legend(fontsize="small")
    if a.title:
        fig.suptitle(a.title)
    fig.tight_layout()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=150)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
