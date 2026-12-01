"""Cost table for the fusion pass: measured seconds per gate kind on this machine.

Keys are "name/width" for native gates ("h/1", "cp/2") and "dense/w" / "diag/w" for fused
blocks. Every kind is timed on stock QuEST through quest_runner: a circuit of `copies` copies of
the gate on random qubits at n_cal qubits, best of `reps` timed runs, divided by `copies`.

Recalibrate per machine and per memory tier (e.g. under numactl --membind for DRAM vs CXL).
Use an n_cal whose statevector overflows every cache, and one thread per physical core.

Machine profiles: tables live with the machine's other results, as
results/<host>/cost_table_quest_t<threads>_n<n>.json, so profiles of several machines sit side
by side and any one can drive a compile (resolve). For a staged run measure at n = w: the
fused blocks run on a 2^w-amplitude window, not on the whole state.

  python costs.py --n 22 --threads 4     # measure this machine's table (kept if it exists)
  python costs.py --list                 # every machine's tables
  python stsc.py c.qasm --mem-budget 256M --costs quest --threads 4      # this machine, n = w
  python stsc.py c.qasm --mem-budget 400G --costs parsimon --threads 46  # another machine's
"""
import argparse
import json
import os
import re
import socket
import tempfile
import time
from pathlib import Path

import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit.library import UnitaryGate, get_standard_gate_name_mapping
from qiskit.quantum_info import random_unitary

from circuits import QUEST_BASIS
from qops import parse_times, run_runner, write_qops

MAX_DENSE_W = 5  # widest dense block the fuser may build (Aer's default fusion_max_qubit)
MAX_DIAG_W = 8   # widest diagonal block (diagonal_blocks)


def calibration_gates(rng, max_dense_w=MAX_DENSE_W, max_diag_w=MAX_DIAG_W):
    """table key -> gate instance: every native in QUEST_BASIS plus fused dense/diag widths."""
    mapping = get_standard_gate_name_mapping()
    gates = {}
    for name in QUEST_BASIS:
        std = mapping[name]
        gate = std.base_class(*rng.uniform(0.1, 2 * np.pi, len(std.params)))
        gates[f"{name}/{gate.num_qubits}"] = gate
    for w in range(1, max_dense_w + 1):
        gates[f"dense/{w}"] = UnitaryGate(random_unitary(2**w, seed=w).data, check_input=False)
    for w in range(1, max_diag_w + 1):
        gates[f"diag/{w}"] = UnitaryGate(np.diag(np.exp(1j * rng.uniform(0, 2 * np.pi, 2**w))),
                                         check_input=False)
    return gates


def measure(n, threads, copies=8, reps=3, seed=0):
    """{kind: seconds per gate} for every kind in calibration_gates, timed on QuEST at n qubits."""
    rng = np.random.default_rng(seed)
    gates = calibration_gates(rng)
    env = {**os.environ, "OMP_NUM_THREADS": str(threads), "OMP_PROC_BIND": "close"}
    with tempfile.TemporaryDirectory(prefix="qcal_") as td:
        plans = []
        for i, gate in enumerate(gates.values()):
            qc = QuantumCircuit(n)
            for _ in range(copies):  # random placements average over low/high qubit strides
                qc.append(gate, rng.choice(n, gate.num_qubits, replace=False).tolist())
            plans.append(Path(td) / f"{i}.qops")
            write_qops(qc, plans[-1])
        times = parse_times(run_runner(["--reps", reps, "--warmup", 1, *plans], env), len(plans))
    return {k: min(t) / copies for k, t in zip(gates, times)}


def calibrate(n_cal, threads, cache):
    """Load the table from `cache` if it exists, otherwise measure it and save it there."""
    cache = Path(cache)
    if cache.exists():
        print(f"cost table: {cache} (delete it to re-measure)", flush=True)
        return load(cache)
    t0 = time.perf_counter()
    table = measure(n_cal, threads)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(table, indent=1, sort_keys=True))
    print(f"measured {len(table)} gate kinds on QuEST at {n_cal} qubits, {threads} threads "
          f"({time.perf_counter() - t0:.1f}s) -> {cache}", flush=True)
    return table


def load(path):
    return json.loads(Path(path).read_text())


RESULTS = Path(__file__).resolve().parent / "results"
TABLE = re.compile(r"cost_table_quest_t(\d+)_n(\d+)\.json")


def profile_path(host, threads, n):
    return RESULTS / host / f"cost_table_quest_t{threads}_n{n}.json"


def resolve(spec, n, threads):
    """Fusion costs for a compile whose window is n qubits.

    'aer' / 'aer-avx2'  Aer's built-in model (returned as is)
    a .json path        that table
    'quest'             this machine's table for (threads, n), measured now if missing
    any other name      that host's profile: its table for `threads` measured at the n nearest n
                        (flagged: a table from another machine or another n is an approximation)
    """
    if spec.startswith("aer"):
        return spec
    if spec.endswith(".json"):
        return load(spec)
    if threads is None:
        raise SystemExit(f"--costs {spec} needs --threads: tables are per thread count")
    if spec == "quest":
        return calibrate(n, threads, profile_path(socket.gethostname(), threads, n))
    have = {}
    for p in (RESULTS / spec).glob("cost_table_quest_t*_n*.json"):
        t, m = map(int, TABLE.fullmatch(p.name).groups())
        if t == threads:
            have[m] = p
    if not have:
        raise SystemExit(f"no {spec} cost table at {threads} threads in {RESULTS / spec} (see costs.py --list)")
    m = min(have, key=lambda m: (abs(m - n), -m))
    notes = ([f"from host {spec}, not this one ({socket.gethostname()})"] if spec != socket.gethostname() else []) \
        + ([f"measured at n={m}, window is n={n}"] if m != n else [])
    print(f"cost table: {have[m]}" + "".join(f"\n  WARNING: {x}" for x in notes), flush=True)
    return load(have[m])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, help="qubits to measure at (the window size w for staged runs)")
    ap.add_argument("--threads", type=int)
    ap.add_argument("--list", action="store_true", help="list every machine's cost tables")
    a = ap.parse_args()
    if a.list:
        for p in sorted(RESULTS.glob("*/cost_table_quest_t*_n*.json")):
            t, m = TABLE.fullmatch(p.name).groups()
            print(f"{p.parent.name:12} threads={t:>3}  n={m:>3}  {len(load(p))} kinds  {p}")
        return
    if a.n is None or a.threads is None:
        ap.error("--n and --threads are required (or --list)")
    calibrate(a.n, a.threads, profile_path(socket.gethostname(), a.threads, a.n))


if __name__ == "__main__":
    main()
