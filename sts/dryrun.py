#!/usr/bin/env python3
"""Dry-run planner stats for E1 (fuse order, D1) and E4 (initial layout). Never builds the state.

    kind in {qft, rqc}, n in {30..38}, w in {n-8, n-6, n-4} (256/64/16 chunks),
    config: unfused | fuse_first fuse<=5 | stage_first fuse<=5, each x init in {identity, first_use}.

  python dryrun.py   -> results/ar-mbp/dryrun_E1_E4.csv and .md
"""
import csv
import datetime
import socket
import time
from pathlib import Path

import circuits
import planner
from fusion import fuse

NS = (30, 32, 34, 36, 38)
FUSE = 5
COLS = ["kind", "n", "w", "order", "fuse", "init", "stages", "transitions", "swaps", "chunk_loads",
        "passes", "op_sweeps", "plan_seconds"]
OUT = Path(__file__).parent / "results" / "ar-mbp" / "dryrun_E1_E4"


def fz(c):  # same fuse callable as verify.check_plan (Aer costs, dp, max_qubit=k)
    return fuse(c, "aer", "dp", max_qubit=FUSE)


def main():
    seed = circuits.build.__defaults__[0]
    head = (f"E1/E4 dry run: planner stats only, no statevector. circuits.build seed={seed} "
            f"(rqc uses seed+n), date {datetime.date.today()}, host {socket.gethostname()}.")
    print(head)
    rows = []
    for kind in circuits.KINDS:
        for n in NS:
            base = circuits.build(kind, n)
            for w in (n - 8, n - 6, n - 4):
                for order, f in (("-", None), ("fuse_first", fz), ("stage_first", fz)):
                    for init in ("identity", "first_use"):
                        t = time.perf_counter()
                        p = planner.compile_circuit(base, w, f, init, "fuse_first" if f is None else order)
                        st = p.stats()
                        r = {"kind": kind, "n": n, "w": w, "order": order,
                             "fuse": FUSE if f else 0, "init": init, **st,
                             "passes": round(st["passes"], 4), "op_sweeps": round(st["op_sweeps"], 2),
                             "plan_seconds": round(time.perf_counter() - t, 2)}
                        rows.append(r)
                        print("  " + "  ".join(f"{c}={r[c]}" for c in COLS), flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT.with_suffix(".csv"), "w", newline="") as fh:
        fh.write(f"# {head}\n")
        wr = csv.DictWriter(fh, COLS)
        wr.writeheader()
        wr.writerows({c: r[c] for c in COLS} for r in rows)
    with open(OUT.with_suffix(".md"), "w") as fh:
        fh.write(f"# E1/E4 dry run\n\n{head}\n\nfuse = max fused width (0 = unfused); "
                 "plan_seconds includes fusion and Plan.stats.\n\n")
        fh.write("| " + " | ".join(COLS) + " |\n|" + "---|" * len(COLS) + "\n")
        for r in rows:
            fh.write("| " + " | ".join(str(r[c]) for c in COLS) + " |\n")
    print(f"wrote {OUT}.csv, {OUT}.md")


if __name__ == "__main__":
    main()
