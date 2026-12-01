#!/usr/bin/env python3
"""Out-of-core staged runs on staged_runner: what each compiler pass buys in disk passes and time.

For each (kind, n, config): compile (timed), emit the .qplan into --store, run staged_runner
from |+...+> (state file in --store), delete the state file and the plan, write a CSV row.

  full           all passes (stsc defaults)
  none           no compiler optimisation: identity layout, no reorder, no clean-up, no fusion
  no-cleanup     full minus P1 clean-up
  no-reorder     full minus reordering in P4 staging
  identity-init  full with the identity initial layout instead of first_use
  no-fuse        full minus P5 fusion

w comes from --mem-budget (stsc.window_bits: 3 chunk buffers of 2^w x 16 B, the I/O slots).
The predicted bytes are passes x 2^n x 16 x 2 (passes from ppasses.stats; each pass reads and
writes the state once); the measured bytes are staged_runner's bytes_read + bytes_written.

On parsimon (NVMe RAID 0, 512 GB DRAM, 2 x 24 cores), once:

  # from the laptop (sts/ and QuEST/ side by side; build dirs are machine-specific):
  rsync -a --exclude build --exclude __pycache__ ~/Desktop/quantum-sim/sts ~/Desktop/quantum-sim/QuEST parsimon:~/quantum-sim/
  # on parsimon:
  cd ~/quantum-sim/sts
  runtime/build_staged.sh               # -> runtime/build/quest-linux/staged_runner
  python3 -m venv ~/sts-venv
  ~/sts-venv/bin/pip install qiskit==2.6.1 qiskit-aer==0.18.2 numpy
  ~/sts-venv/bin/python verify.py plan staged

Then (--store = a directory on the RAID 0 mount; one 2^n x 16 B state file at a time;
--threads = physical cores minus 2, leaving cores for staged_runner's reader and writer threads):

  cd ~/quantum-sim/sts
  ~/sts-venv/bin/python bench_staged.py --kinds qft rqc --ns 34 35 36 --mem-budget 400G \\
      --store /mnt/raid0/sts --threads 46

Writes results/<host>/staged.csv (overwritten each run).
"""
import argparse
import csv
import os
import shutil
import socket
import sys
import time
from pathlib import Path

import backends
import circuits
import ppasses
import stsc
from qops import run_runner

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "runtime" / "build" / "quest-linux" / "staged_runner"

CONFIGS = {  # config -> compile_program flags
    "full": {},
    "none": {"init": "identity", "reorder": False, "cleanup": False, "fuse": False},
    "no-cleanup": {"cleanup": False},
    "no-reorder": {"reorder": False},
    "identity-init": {"init": "identity"},
    "no-fuse": {"fuse": False},
}
RESULT = ["plan", "n", "w", "stages", "transitions", "total_s", "stage_s", "transition_s",
          "bytes_read", "bytes_written"]
FIELDS = ["circuit", "n", "w", "config", "gates", "stages", "transitions", "passes", "chunk_loads",
          "pred_bytes", "meas_bytes", "total_s", "stage_s", "transition_s", "compile_s", "threads"]


def run_staged(plan, store, init, env=None):
    """staged_runner --store store --init init plan; returns its RESULT line as a dict (strings)."""
    # spinning OpenMP workers starve staged_runner's 2 I/O threads (rqc n=22: 38.8 s vs 3.7 s at 6 threads)
    env = {**(env or os.environ), "OMP_WAIT_POLICY": "passive"}
    lines = run_runner(["--store", store, "--init", init, plan], env, RUNNER)
    return dict(zip(RESULT, next(l for l in lines if l.startswith("RESULT,")).split(",")[1:]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kinds", nargs="+", choices=circuits.KINDS, default=list(circuits.KINDS))
    ap.add_argument("--ns", nargs="+", type=int, required=True)
    ap.add_argument("--mem-budget", required=True, help="DRAM for the chunk buffers, e.g. 400G; derives w")
    ap.add_argument("--store", type=Path, required=True, help="directory for the state file and plan")
    ap.add_argument("--threads", type=int, default=os.cpu_count())
    ap.add_argument("--configs", nargs="+", choices=list(CONFIGS), default=list(CONFIGS))
    ap.add_argument("--costs", default="aer", help="fusion costs: 'aer', 'aer-avx2', a cost-table JSON, 'quest' "
                    "(this machine's profile at n = w; Aer's model over-fuses QFT on QuEST) or a host name")
    ap.add_argument("--out", type=Path, default=HERE / "results" / socket.gethostname() / "staged.csv")
    a = ap.parse_args()

    free, need = shutil.disk_usage(a.store).free, 2 ** max(a.ns) * 16
    print(f"store {a.store}: {free / 2**30:.1f} GiB free, n={max(a.ns)} state needs {need / 2**30:.1f} GiB")
    if need > free:
        sys.exit("state file does not fit in --store")

    budget = stsc.parse_bytes(a.mem_budget)
    env = {**os.environ, "OMP_NUM_THREADS": str(a.threads), "OMP_PROC_BIND": "close"}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    print(",".join(FIELDS), flush=True)
    with open(a.out, "w", newline="") as fh:
        out = csv.DictWriter(fh, fieldnames=FIELDS)
        out.writeheader()
        for kind in a.kinds:
            for n in a.ns:
                base = circuits.build(kind, n)
                for cfg in a.configs:
                    t0 = time.perf_counter()
                    prog = stsc.compile_program(base, mem_budget=budget, costs=a.costs, threads=a.threads,
                                                **CONFIGS[cfg])
                    compile_s = time.perf_counter() - t0
                    st = ppasses.stats(prog)
                    plan, store = a.store / f"{kind}_n{n}_{cfg}.qplan", a.store / f"{kind}_n{n}_{cfg}.state"
                    try:
                        backends.emit(prog, "qplan", plan)
                        r = run_staged(plan, store, "plus", env)
                    finally:
                        store.unlink(missing_ok=True)
                        plan.unlink(missing_ok=True)
                    row = {"circuit": kind, "n": n, "w": prog.w, "config": cfg,
                           "gates": len(backends.flatten(prog).gates), "stages": st["stages"],
                           "transitions": st["transitions"], "passes": st["passes"],
                           "chunk_loads": st["chunk_loads"], "pred_bytes": round(st["passes"] * 2**n * 16 * 2),
                           "meas_bytes": int(r["bytes_read"]) + int(r["bytes_written"]),
                           "total_s": r["total_s"], "stage_s": r["stage_s"], "transition_s": r["transition_s"],
                           "compile_s": compile_s, "threads": a.threads}
                    out.writerow(row)
                    fh.flush()
                    print(",".join(str(v) for v in row.values()), flush=True)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
