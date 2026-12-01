"""STS compiler driver: SIR -> LIR -> PIR -> SIR (see ir.py).

    frontends.load -> P1 cleanup -> P3 strip_swaps -> P4 stage -> P5 fuse -> P6 specialise
    -> backends.emit

    python stsc.py circuit.qasm -w 20 --to qops -o out.qops
    python stsc.py circuit.qasm --mem-budget 400G --to qplan -o out.qplan
    python stsc.py circuit.qasm --plain --to qops -o out.qops     # no passes: the baseline

Transitions carry one swap each (max_swaps=1): staged_runner does one swap per disk pass.
"""
import argparse
import math

import backends
import costs as cost_tables
import frontends
import ir
import lpasses
import ppasses


BUFFERS = 3        # chunk-sized buffers staged_runner holds: 3 I/O slots (read next / compute /
                   # write previous); the window Qureg's own array is released (runtime/staged/window.cpp)
MIN_W = 9          # a transition moves half chunks: 2^(w-1) x 16 B must be a 4096-B multiple


def window_bits(n, mem_budget):
    """Largest w whose BUFFERS chunk buffers of 2^w x 16 B fit in mem_budget bytes, capped at n."""
    w = min(n, int(math.floor(math.log2(mem_budget / (BUFFERS * 16)))))
    if w < MIN_W:
        raise ValueError(f"mem_budget {mem_budget} B gives w = {w} < {MIN_W}")
    return w


def parse_bytes(text):
    """'400G' -> bytes (K, M, G, T are powers of 1024)."""
    units = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}
    t = text.strip().upper()
    return int(float(t[:-1]) * units[t[-1]]) if t[-1] in units else int(t)


def compile_program(src, w=None, fmt=None, init="first_use", reorder=True, costs="aer",
                    max_qubit=5, cleanup=True, fuse=True, mem_budget=None, threads=None):
    """Source (QuantumCircuit or path) -> specialised ir.Program. Give w, or mem_budget (bytes)
    to derive it with window_bits. costs: a table dict, or a spec for costs.resolve (resolved
    at n = w, with threads)."""
    circ = frontends.load(src, fmt)
    if w is None:
        w = window_bits(circ.n, mem_budget)
    if fuse and isinstance(costs, str):
        costs = cost_tables.resolve(costs, w, threads)
    if cleanup:
        circ = lpasses.cleanup(circ)
    prog = lpasses.stage(lpasses.strip_swaps(circ), w, init, reorder, max_swaps=1)
    if fuse:
        prog = ppasses.fuse(prog, costs, max_qubit)
    return ppasses.specialise(prog)


def plain_program(src, fmt=None):
    """Source -> ir.Program with no passes: the front end's circuit (gates in source order, swaps
    kept) as one Stage, identity layout, w = n (one chunk, no Transitions). The baseline the
    passes are measured against; the front end still lowers out-of-basis gates to QuEST's."""
    circ = frontends.load(src, fmt)
    ident = list(range(circ.n))
    return ir.Program(circ.n, circ.n, [ir.Stage(list(circ.gates), ident)], ident, list(ident),
                      circ.phase, None, dict(circ.meta))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plain", action="store_true", help="no passes (see plain_program)")
    g.add_argument("-w", type=int, help="window bits (statevector chunk = 2^w)")
    g.add_argument("--mem-budget", help="DRAM for the chunk buffers, e.g. 400G; derives w")
    ap.add_argument("--fmt", choices=["qasm2", "qops", "qsim"], help="input format (default: by extension)")
    ap.add_argument("--to", choices=backends.TARGETS[1:], default="qasm2")
    ap.add_argument("-o", "--out")
    ap.add_argument("--init", choices=["first_use", "identity"], default="first_use")
    ap.add_argument("--no-reorder", action="store_true")
    ap.add_argument("--no-cleanup", action="store_true")
    ap.add_argument("--no-fuse", action="store_true")
    ap.add_argument("--costs", default="aer", help="'aer', 'aer-avx2', a cost-table JSON, 'quest' (this "
                    "machine's profile at n = w) or a host name (that machine's profile); see costs.py")
    ap.add_argument("--threads", type=int, help="threads the plan will run with (picks the cost table)")
    ap.add_argument("--max-qubit", type=int, default=5)
    a = ap.parse_args()
    prog = plain_program(a.src, a.fmt) if a.plain else compile_program(
        a.src, a.w, a.fmt, a.init, not a.no_reorder, a.costs, a.max_qubit, not a.no_cleanup,
        not a.no_fuse, a.mem_budget and parse_bytes(a.mem_budget), a.threads)
    print(f"n = {prog.n}, w = {prog.w}")
    print(ppasses.stats(prog))
    text = backends.emit(prog, a.to, a.out)
    if a.out is None and text is not None:
        print(text)


if __name__ == "__main__":
    main()
