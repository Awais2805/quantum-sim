#!/usr/bin/env python3
"""One circuit, three ways, same input state: runtimes and output amplitudes side by side.

  baseline  the circuit gate for gate on stock QuEST (quest_runner, state in RAM), as in
            baseline/baseline.py
  plain     stsc --plain (no passes) -> .qops -> quest_runner (state in RAM)
  full      stsc with every pass -> .qplan -> staged_runner: state file in --store on disk,
            only a 2^w-amplitude window in DRAM
  full-ram  the same compiled program -> .qops -> quest_runner (state in RAM): the compiler's
            gain without the cost of disk I/O

Input state: circuits.random_product_state, so every amplitude is non-zero. The two in-RAM
runs prepare it in QuEST (quest_runner --verify); for the full run this script writes it to
the state file in the plan's initial layout.

Times: quest_runner's gate loop (best of --reps, from |+...+>, so independent of the state);
staged_runner's total (stages + transitions, disk I/O included); compile time of each.
Amplitudes: all three are read in the source circuit's qubit order and compared up to a global
phase (.qops and .qplan both drop it). The first --show amplitudes are printed.
One row per run is appended to results/<host>/compare.csv (plot it with plot.py):
  circuit, n, w, config, gates, passes, compile_s, run_s, io_bytes, overlap, max_diff, threads

  cd sts
  ../qiskit-lab/.venv/bin/python compare.py --kind qft --n 22
  ../qiskit-lab/.venv/bin/python compare.py --kind rqc --n 20 -w 14
  ../qiskit-lab/.venv/bin/python compare.py --qasm my.qasm -w 16

RAM: quest_runner holds 2 x 2^n x 16 B (the Qureg and its read-back), this script about 4 x that.
"""
import argparse
import csv
import os
import socket
import tempfile
import time
from pathlib import Path

import numpy as np
from qiskit import qasm2, transpile
from qiskit.circuit.library import UGate

import backends
import circuits
import ir
import ppasses
import qops
import stsc
from bench_staged import run_staged

HERE = Path(__file__).resolve().parent


def load(a):
    if not a.qasm:
        return circuits.build(a.kind, a.n), a.kind
    qc = qasm2.load(a.qasm, custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS)
    qc.remove_final_measurements()
    return transpile(qc, basis_gates=circuits.QUEST_BASIS, optimization_level=0), Path(a.qasm).stem


def quest_run(plan, n, prep, reps, env):
    """quest_runner on plan: (best timed run, final amplitudes from the prep state)."""
    out = plan.with_suffix("")
    out.mkdir()
    lines = qops.run_runner(["--reps", reps, "--verify", prep, out, plan], env)
    return min(qops.parse_times(lines, 1)[0]), qops.read_amps(out / "0.amps", n)


def write_state(path, vecs, phys, w):
    """Product state of vecs[q] (logical qubit q at address bit phys[q]) into path, chunk by chunk."""
    n = len(vecs)
    log = [0] * n
    for q, p in enumerate(phys):
        log[p] = q
    low = np.ones(1, complex)
    for p in range(w):                       # address bit p is the next-slowest axis
        low = np.kron(vecs[log[p]], low)
    s = np.memmap(path, np.complex128, "w+", shape=2**n)
    for c in range(2 ** (n - w)):
        coef = np.prod([vecs[log[w + j]][(c >> j) & 1] for j in range(n - w)])
        s[c << w:(c + 1) << w] = coef * low
    s.flush()
    del s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", choices=circuits.KINDS, default="qft")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--qasm", help="an OpenQASM 2 file instead of --kind/--n")
    ap.add_argument("-w", type=int, help="window bits of the full run (default n - 4: 16 chunks)")
    ap.add_argument("--mem-budget", help="DRAM for the full run's buffers instead of -w, e.g. 64M")
    ap.add_argument("--store", type=Path, default=Path("/tmp"), help="directory for the full run's state file")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--costs", default="aer", help="fusion costs: 'aer', 'aer-avx2', a cost-table JSON, 'quest' "
                    "(this machine's profile at n = w) or a host name (see costs.py)")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--show", type=int, default=8, help="amplitudes to print")
    ap.add_argument("--out", type=Path, default=HERE / "results" / socket.gethostname() / "compare.csv")
    a = ap.parse_args()

    qc, name = load(a)
    n = qc.num_qubits
    env = {**os.environ, "OMP_NUM_THREADS": str(a.threads), "OMP_PROC_BIND": "close"}
    prep = circuits.random_product_state(n)
    vecs = [UGate(*inst.operation.params).to_matrix()[:, 0] for inst in prep.data]

    with tempfile.TemporaryDirectory(prefix="compare_") as td:
        td = Path(td)
        qops.write_qops(prep, td / "prep.qops")

        # baseline: no compiler
        qops.write_qops(qc, td / "baseline.qops")
        t_base, base = quest_run(td / "baseline.qops", n, td / "prep.qops", a.reps, env)

        # plain: stsc with no passes
        t0 = time.perf_counter()
        prog = stsc.plain_program(qc)
        c_plain = time.perf_counter() - t0
        backends.emit(prog, "qops", td / "plain.qops")
        t_plain, plain = quest_run(td / "plain.qops", n, td / "prep.qops", a.reps, env)
        g_plain = len(prog.steps[0].gates)

        # full: every pass, out of core
        t0 = time.perf_counter()
        budget = a.mem_budget and stsc.parse_bytes(a.mem_budget)
        prog = stsc.compile_program(qc, w=None if budget else (a.w or max(n - 4, stsc.MIN_W)), costs=a.costs,
                                    mem_budget=budget, threads=a.threads)
        c_full = time.perf_counter() - t0
        st = ppasses.stats(prog)
        plan, state = td / "full.qplan", a.store / f"compare_{os.getpid()}.state"
        backends.emit(prog, "qplan", plan)
        backends.emit(prog, "qops", td / "fullram.qops")
        t_fram, fram = quest_run(td / "fullram.qops", n, td / "prep.qops", a.reps, env)
        try:
            write_state(state, vecs, prog.init_phys, prog.w)
            r = run_staged(plan, state, "keep", env)
            s = np.memmap(state, np.complex128, "r")
            bit = [prog.final_phys[(prog.wire or range(n))[L]] for L in range(n)]
            k = np.arange(2**n)
            idx = sum(((k >> L) & 1) << bit[L] for L in range(n))
            full = np.array(s[idx])
            del s
        finally:
            state.unlink(missing_ok=True)

    g_full = sum(len(x.gates) for x in prog.steps if isinstance(x, ir.Stage))
    print(f"\n{name} n={n}: {n} qubits, state {2**n * 16 / 2**20:.0f} MiB, {a.threads} threads\n")
    print(f"{'run':9} {'gates':>6} {'passes':>7} {'compile s':>10} {'run s':>9}  where the state lives")
    print(f"{'baseline':9} {len(qc.data):6d} {len(qc.data):7d} {'-':>10} {t_base:9.4f}  RAM (stock QuEST)")
    print(f"{'plain':9} {g_plain:6d} {g_plain:7d} {c_plain:10.3f} {t_plain:9.4f}  RAM (stock QuEST)")
    print(f"{'full':9} {g_full:6d} {st['passes']:7.1f} {c_full:10.3f} {float(r['total_s']):9.4f}"
          f"  disk, w={prog.w}: {2**(n - prog.w)} chunks of {2**prog.w * 16 / 2**20:g} MiB")
    print(f"{'full-ram':9} {g_full:6d} {g_full:7d} {c_full:10.3f} {t_fram:9.4f}  RAM (stock QuEST)")
    print(f"\nfull run: {st['stages']} stages, {st['transitions']} transitions, "
          f"{(int(r['bytes_read']) + int(r['bytes_written'])) / 2**30:.2f} GiB disk I/O "
          f"(stages {float(r['stage_s']):.3f} s, transitions {float(r['transition_s']):.3f} s)")
    print("passes: the RAM runs sweep the state once per gate; full counts disk passes")

    def align(x):   # remove the global phase relative to the baseline
        ov = np.vdot(base, x)
        return x * (abs(ov) / ov), abs(ov)
    plain, ov_p = align(plain)
    full, ov_f = align(full)
    fram, ov_r = align(fram)
    print(f"\n|<baseline|plain>| = {ov_p:.12f}   max |diff| = {np.abs(plain - base).max():.1e}")
    print(f"|<baseline|full>|  = {ov_f:.12f}   max |diff| = {np.abs(full - base).max():.1e}")
    print(f"|<baseline|full-ram>| = {ov_r:.12f}   max |diff| = {np.abs(fram - base).max():.1e}\n")
    print(f"{'index':>8}  {'baseline':>28}  {'plain':>28}  {'full':>28}  {'full-ram':>28}")
    for i in range(min(a.show, 2**n)):
        print(f"{i:8d}  {base[i]:28.6e}  {plain[i]:28.6e}  {full[i]:28.6e}  {fram[i]:28.6e}")

    io = int(r["bytes_read"]) + int(r["bytes_written"])
    rows = [("baseline", n, len(qc.data), len(qc.data), "", t_base, 0, 1.0, 0.0),
            ("plain", n, g_plain, g_plain, c_plain, t_plain, 0, ov_p, np.abs(plain - base).max()),
            ("full", prog.w, g_full, st["passes"], c_full, float(r["total_s"]), io, ov_f, np.abs(full - base).max()),
            ("full-ram", n, g_full, g_full, c_full, t_fram, 0, ov_r, np.abs(fram - base).max())]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    new = not a.out.exists()
    with open(a.out, "a", newline="") as fh:
        out = csv.writer(fh)
        if new:
            out.writerow(["circuit", "n", "w", "config", "gates", "passes", "compile_s", "run_s",
                          "io_bytes", "overlap", "max_diff", "threads"])
        for cfg, w, g, ps, cs, rs, b, ov, md in rows:
            out.writerow([name, n, w, cfg, g, ps, cs, rs, b, f"{ov:.15f}", f"{md:.3e}", a.threads])
    print(f"\nappended 4 rows to {a.out}")


if __name__ == "__main__":
    main()
