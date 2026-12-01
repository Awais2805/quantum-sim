#!/usr/bin/env python3
"""Baseline: circuits on stock QuEST, no compiler. The reference every STS result is compared to.

Each circuit is put into QUEST_BASIS (circuits.build for qft/rqc; transpile at optimization level
0 for --qasm files), written gate for gate as a .qops plan (qops.write_qops) and timed on
runtime/build/quest-linux/quest_runner: stock QuEST v4.2.0 (QuEST/ untouched, built privately by
runtime/build_quest.sh), one QuEST call per gate, in-memory statevector, from |+...+>, gate loop
only, after one untimed warm-up, best and median of --reps.

Columns of results/<host>/baseline.csv:
  circuit, n, fingerprint   circuit name, qubits, circuits.fingerprint (same circuit as bench.py)
  gates, gates_1q, gates_2q  gates applied (barriers, id and final measurements dropped)
  depth                     circuit depth
  sweeps                    QuEST kernel calls = gates: stock QuEST makes one pass over the
                            statevector per gate
  state_bytes               2^n x 16
  nominal_bytes             sweeps x state_bytes x 2 (each sweep counted as a full read + write;
                            QuEST touches fewer amplitudes for diagonal and controlled gates)
  sim_min_s, sim_med_s      gate-loop time, best and median of reps
  per_sweep_s               sim_med_s / sweeps
  nominal_gbps              nominal_bytes / sim_med_s / 1e9
  threads, reps

Plots (baseline.png next to the csv): gates, simulation time, time per sweep and nominal
bandwidth against n, one line per circuit.

  cd sts
  ../qiskit-lab/.venv/bin/python baseline/baseline.py --ns 16 18 20 22 --threads 4
  ../qiskit-lab/.venv/bin/python baseline/baseline.py --qasm my.qasm --threads 4   # any circuit
  ../qiskit-lab/.venv/bin/python baseline/baseline.py --plot-only                # replot the csv

The runner must exist (runtime/build_quest.sh). Sizes whose statevector does not fit in 70% of
free memory are skipped. Correctness of the .qops mapping is checked by verify.py mapping.
"""
import argparse
import csv
import os
import socket
import sys
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
from qiskit import qasm2, transpile

STS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(STS))
import circuits  # noqa: E402
from bench import mem_available  # noqa: E402
from qops import RUNNER, parse_times, run_runner, write_qops  # noqa: E402

FIELDS = ["circuit", "n", "fingerprint", "gates", "gates_1q", "gates_2q", "depth", "sweeps",
          "state_bytes", "nominal_bytes", "sim_min_s", "sim_med_s", "per_sweep_s", "nominal_gbps",
          "threads", "reps"]


def load_qasm(path):
    qc = qasm2.load(path, custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS)
    qc.remove_final_measurements()
    return transpile(qc, basis_gates=circuits.QUEST_BASIS, optimization_level=0)


def measure(name, qc, env, reps, threads):
    """One csv row: circuit counts plus stock-QuEST timing."""
    n = qc.num_qubits
    gates = [i for i in qc.data if i.operation.name not in ("barrier", "id")]
    with tempfile.TemporaryDirectory(prefix="baseline_") as td:
        plan = Path(td) / "plan.qops"
        sweeps = write_qops(qc, plan)
        ts = sorted(parse_times(run_runner(["--reps", reps, "--warmup", 1, plan], env), 1)[0])
    med, state = ts[len(ts) // 2], 2**n * 16
    return {"circuit": name, "n": n, "fingerprint": circuits.fingerprint(qc), "gates": len(gates),
            "gates_1q": sum(len(i.qubits) == 1 for i in gates),
            "gates_2q": sum(len(i.qubits) == 2 for i in gates), "depth": qc.depth(),
            "sweeps": sweeps, "state_bytes": state, "nominal_bytes": sweeps * state * 2,
            "sim_min_s": ts[0], "sim_med_s": med, "per_sweep_s": med / sweeps,
            "nominal_gbps": sweeps * state * 2 / med / 1e9, "threads": threads, "reps": reps}


PANELS = [  # (column, y label, log y)
    ("gates", "gates applied (= QuEST sweeps)", False),
    ("sim_med_s", "simulation time (s)", True),
    ("per_sweep_s", "time per sweep (s)", True),
    ("nominal_gbps", "nominal bandwidth (GB/s)", False),
]


def plot(csv_path):
    rows = list(csv.DictReader(open(csv_path)))
    fig, axes = plt.subplots(2, 2, figsize=(10, 7))
    for ax, (col, ylabel, logy) in zip(axes.flat, PANELS):
        for name in dict.fromkeys(r["circuit"] for r in rows):
            pts = sorted((int(r["n"]), float(r[col])) for r in rows if r["circuit"] == name)
            ax.plot(*zip(*pts), marker="o", label=name)
        if logy:
            ax.set_yscale("log")
        ax.set(xlabel="qubits (n)", ylabel=ylabel, xticks=sorted({int(r["n"]) for r in rows}))
        ax.legend(fontsize="small")
    host, th = socket.gethostname(), rows[0]["threads"] if rows else "?"
    fig.suptitle(f"Stock QuEST baseline ({host}, {th} threads, median of reps)")
    fig.tight_layout()
    out = Path(csv_path).with_name("baseline.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"wrote {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--circuits", nargs="*", choices=circuits.KINDS, default=list(circuits.KINDS))
    ap.add_argument("--ns", nargs="+", type=int, default=[16, 18, 20, 22])
    ap.add_argument("--qasm", nargs="+", type=Path, default=[], help="also run these OpenQASM 2 files")
    ap.add_argument("--seed", type=int, default=1234, help="rqc seed; size n uses seed+n")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--threads", type=int, default=os.cpu_count())
    ap.add_argument("--out", type=Path, default=STS / "results" / socket.gethostname() / "baseline.csv")
    ap.add_argument("--plot-only", action="store_true", help="only redraw baseline.png from --out")
    a = ap.parse_args()
    if a.plot_only:
        return plot(a.out)
    if not RUNNER.exists():
        sys.exit(f"{RUNNER} missing: run runtime/build_quest.sh")

    jobs = [(k, n, lambda k=k, n=n: circuits.build(k, n, a.seed)) for k in a.circuits for n in a.ns]
    jobs += [(p.stem, None, lambda p=p: load_qasm(p)) for p in a.qasm]
    env = {**os.environ, "OMP_NUM_THREADS": str(a.threads), "OMP_PROC_BIND": "close"}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    print(",".join(FIELDS), flush=True)
    with open(a.out, "w", newline="") as fh:
        out = csv.DictWriter(fh, fieldnames=FIELDS)
        out.writeheader()
        for name, n, build in jobs:
            qc = build()
            if 16 * 2**qc.num_qubits > 0.7 * mem_available():
                print(f"skip {name} n={qc.num_qubits}: statevector does not fit in 70% of free memory", flush=True)
                continue
            row = measure(name, qc, env, a.reps, a.threads)
            out.writerow(row)
            fh.flush()
            print(",".join(str(v) for v in row.values()), flush=True)
    print(f"wrote {a.out}")
    plot(a.out)


if __name__ == "__main__":
    main()
