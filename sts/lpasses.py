"""LIR passes: P1 clean-up, P3 swap relabel and P4 layout + staging (LIR -> PIR). See ir.py.

    cleanup(circ)                                  -> Circuit (fewer ops, no new flips)
    strip_swaps(circ)                              -> Circuit (no swaps, wire set)
    stage(circ, w, init="first_use", reorder=True) -> Program

A gate can run in a stage iff every qubit it flips is on a window bit (0..w-1); reads of
chunk bits are fine (P6 splits them per chunk value). reorder=True list-schedules on
ir.predecessors, so a gate that needs a transition does not block later commuting gates.
"""
import copy
import heapq

from qiskit.circuit.library import (CXGate, CYGate, CZGate, HGate, SdgGate, SGate, SwapGate,
                                    TdgGate, TGate, XGate, YGate, ZGate)
from qiskit.transpiler import PassManager
from qiskit.transpiler.passes import (CommutativeCancellation, InverseCancellation,
                                      Optimize1qGatesDecomposition)

from backends.qiskit import to_qiskit
from circuits import QUEST_BASIS
from frontends.qiskit import from_qiskit
from ir import Circuit, Program, Stage, Transition, predecessors


# --------------------------------------------------------------------------- P1

def cleanup(circ):
    """Variant f of E2: cancel inverse pairs, merge commuting rotations, re-synthesise 1-qubit
    runs without 'u' (u is dense in .qops; E2 found f cuts ops and adds no flip roles).
    Runs on Qiskit and converts back; phase, wire and meta are kept."""
    pm = PassManager([
        InverseCancellation([HGate(), XGate(), YGate(), ZGate(), CXGate(), CYGate(), CZGate(),
                             SwapGate(), (SGate(), SdgGate()), (TGate(), TdgGate())]),
        CommutativeCancellation(basis_gates=QUEST_BASIS),
        Optimize1qGatesDecomposition(basis=[b for b in QUEST_BASIS if b != "u"]),
    ])
    out = from_qiskit(pm.run(to_qiskit(circ)))
    out.wire, out.meta = circ.wire, dict(circ.meta)
    return out


# --------------------------------------------------------------------------- P3

def _is_swap(g):
    return g.kind == "named" and g.name == "swap"


def strip_swaps(circ):
    """Remove every swap by renaming the qubits of later gates (planner.strip_swaps on the IR).
    Source qubit q ends on logical qubit wire[q]; an existing circ.wire is composed."""
    wire = list(range(circ.n))
    gates = []
    for g in circ.gates:
        if _is_swap(g):
            a, b = g.qubits
            wire[a], wire[b] = wire[b], wire[a]
        else:
            h = copy.copy(g)  # roles are per operand, so they survive the relabel
            h.qubits = tuple(wire[q] for q in g.qubits)
            gates.append(h)
    src = circ.wire if circ.wire is not None else range(circ.n)
    return Circuit(circ.n, gates, circ.phase, [wire[q] for q in src], dict(circ.meta))


# --------------------------------------------------------------------------- P4

def first_use_layout(gates, n):
    """Initial layout (logical -> address bit): qubits ordered by their first flipping gate
    (never-flipped last, ties by qubit index) take bits 0, 1, ...: the window first."""
    first = {}
    for i, g in enumerate(gates):
        for q in g.flips:
            first.setdefault(q, i)
    order = sorted(range(n), key=lambda q: (first.get(q, len(gates)), q))
    phys = [0] * n
    for p, q in enumerate(order):
        phys[q] = p
    return phys


def stage(circ, w, init="first_use", reorder=True, max_swaps=None):
    """Split circ into Stages joined by Transitions.
    Each round runs the lowest-index ready gate whose flips are all in the window; when no
    ready gate can run, a Transition brings in the flips of the lowest-index ready gate,
    evicting the window bits whose next flipping use (among unscheduled gates) is furthest.
    reorder=False: ready = the next gate in program order (same plan as planner.plan).
    max_swaps: split a transition into back-to-back Transitions of at most this many swaps
    (staged_runner does one swap per pass, so stsc uses 1)."""
    n, gates = circ.n, circ.gates
    if any(_is_swap(g) for g in gates):
        raise ValueError("strip_swaps first: swaps are relabels, not gates")
    if any(len(g.flips) > w for g in gates):
        raise ValueError(f"a gate flips more qubits than the window (w={w})")
    if init not in ("identity", "first_use"):
        raise ValueError(f"init must be 'identity' or 'first_use', not {init!r}")
    phys = first_use_layout(gates, n) if init == "first_use" else list(range(n))  # logical -> bit
    log = [0] * n           # address bit -> logical
    for q, p in enumerate(phys):
        log[p] = q
    init_phys = list(phys)

    preds = predecessors(gates) if reorder else [{i - 1} if i else set() for i in range(len(gates))]
    npred = [len(p) for p in preds]
    succ = [[] for _ in gates]
    for i, p in enumerate(preds):
        for j in p:
            succ[j].append(i)
    flips_of = [[] for _ in range(n)]   # logical -> indices of the gates that flip it
    for i, g in enumerate(gates):
        for q in g.flips:
            flips_of[q].append(i)
    ptr = [0] * n
    done = [False] * len(gates)

    def next_flip(q):
        """Index of the first unscheduled gate that flips q (len(gates) if none)."""
        f = flips_of[q]
        while ptr[q] < len(f) and done[f[ptr[q]]]:
            ptr[q] += 1
        return f[ptr[q]] if ptr[q] < len(f) else len(gates)

    steps = [Stage([], list(phys))]
    ready = [i for i in range(len(gates)) if not npred[i]]   # heap of ready gate indices
    blocked = []            # ready gates that flip a chunk bit under the current layout
    while ready or blocked:
        if not ready:       # transition for the lowest-index blocked gate
            g = gates[min(blocked)]
            need = [q for q in g.qubits if q in g.flips and phys[q] >= w]
            victims = sorted((p for p in range(w) if log[p] not in g.flips),
                             key=lambda p: -next_flip(log[p]))
            swaps = list(zip(victims, (phys[q] for q in need)))
            for pw, pc in swaps:
                lw, lc = log[pw], log[pc]
                phys[lw], phys[lc], log[pw], log[pc] = pc, pw, lc, lw
            m = max_swaps or len(swaps)
            steps += [Transition(swaps[k:k + m]) for k in range(0, len(swaps), m)]
            steps.append(Stage([], list(phys)))
            ready, blocked = blocked, []
            heapq.heapify(ready)
        i = heapq.heappop(ready)
        if any(phys[q] >= w for q in gates[i].flips):
            blocked.append(i)
            continue
        steps[-1].gates.append(gates[i])
        done[i] = True
        for j in succ[i]:
            npred[j] -= 1
            if not npred[j]:
                heapq.heappush(ready, j)
    return Program(n, w, [s for s in steps if not (isinstance(s, Stage) and not s.gates)],
                   init_phys, list(phys), circ.phase,
                   None if circ.wire is None else list(circ.wire), dict(circ.meta))
