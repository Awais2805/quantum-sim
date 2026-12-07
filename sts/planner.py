"""Chunk/window planner: turns a (fused) circuit into stages that run one chunk at a time,
plus a numpy reference executor that runs a plan chunk by chunk.

Model (n qubits, window size w):
    The state is 2^(n-w) chunks of 2^w contiguous amplitudes. Physical qubits 0..w-1 are the
    WINDOW (inside a chunk), w..n-1 are CHUNK qubits (bit p-w of the chunk index). A layout
    table maps logical -> physical qubits.

    An op can run inside a stage if it never flips a chunk qubit: it may still READ chunk
    qubits (controls, diagonals). For each value of its chunk-qubit bits it reduces to a
    block on its window qubits, precomputed here; an identity block means that chunk is
    skipped for that op, a 1x1 block is a scalar on the whole chunk.
    An op that flips a chunk qubit ends the stage: a TRANSITION swaps that physical qubit
    with a window qubit (evicting the one whose next flipping use is furthest away).
    SWAP gates never move data: strip_swaps relabels them away before fusion.

    plan(qc, w, init)      -> Plan       (qc: no swaps, ops <= w qubits; see strip_swaps)
    execute(plan, psi)     -> amplitudes in physical order; to_logical() undoes the layout
    plan.stats()           -> stages, transitions, chunk loads, full-state passes, op sweeps

Matrix convention (Qiskit): operand j is bit j of the matrix index.
"""
from dataclasses import dataclass, field

import numpy as np
from qiskit.quantum_info import Operator

ATOL = 1e-12


# --------------------------------------------------------------------------- swaps

def strip_swaps(qc):
    """Remove every SWAP by renaming the qubits of later gates.
    Returns (circuit without swaps, wire) where original qubit q ends up on qubit wire[q]."""
    wire = list(range(qc.num_qubits))
    out = qc.copy_empty_like()
    for inst in qc.data:
        q = [qc.find_bit(b).index for b in inst.qubits]
        if inst.operation.name == "swap":
            a, b = q
            wire[a], wire[b] = wire[b], wire[a]
        else:
            out.append(inst.operation, [wire[x] for x in q])
    return out, wire


# --------------------------------------------------------------------------- plan

def flipped_operands(m):
    """Operand indices whose bit some non-zero entry of m changes (row bit != column bit)."""
    rows, cols = np.nonzero(np.abs(m) > ATOL)
    diff = np.bitwise_or.reduce(rows ^ cols) if len(rows) else 0
    k = int(np.log2(m.shape[0]))
    return {j for j in range(k) if (diff >> j) & 1}


@dataclass
class StageOp:
    window: list        # physical window qubits (operand order: window[0] = lowest block bit)
    chunk: list         # physical chunk qubits read by the op
    blocks: dict        # tuple of chunk-qubit bits -> window block (None = identity, skip)


@dataclass
class Stage:
    ops: list = field(default_factory=list)
    src: list = field(default_factory=list)  # the stage's logical instructions (for stage_first)
    phys: list | None = None                 # layout during the stage: logical -> physical


@dataclass
class Transition:
    swaps: list         # (window physical qubit, chunk physical qubit)


@dataclass
class Plan:
    n: int
    w: int
    steps: list
    phys: list          # final layout: logical qubit -> physical qubit
    wire: list | None = None  # from strip_swaps: original qubit -> logical qubit
    init_phys: list | None = None  # initial layout: logical -> physical (None = identity)

    def stats(self):
        nc = 2 ** (self.n - self.w)
        stages = [s for s in self.steps if isinstance(s, Stage)]
        loads = sweeps = 0
        for s in stages:  # a chunk is loaded if any op in the stage does something to it
            for ci in range(nc):
                k = sum(_block(op, ci, self.w) is not None for op in s.ops)
                loads += k > 0
                sweeps += k
        transitions = sum(isinstance(s, Transition) for s in self.steps)
        return {"stages": len(stages), "transitions": transitions,
                "swaps": sum(len(s.swaps) for s in self.steps if isinstance(s, Transition)),
                "chunk_loads": loads,
                "passes": loads / nc + transitions,  # transition = one read+write of the state
                "op_sweeps": sweeps / nc}  # mean in-memory op sweeps per chunk


def _block(op, ci, w):
    return op.blocks[tuple((ci >> (p - w)) & 1 for p in op.chunk)]


def stage_op(m, phys_q, w):
    """Split matrix m on physical qubits phys_q into per-chunk-value window blocks."""
    k = len(phys_q)
    win = [j for j in range(k) if phys_q[j] < w]
    chk = [j for j in range(k) if phys_q[j] >= w]
    idx = np.arange(2 ** len(win))
    blocks = {}
    for v in range(2 ** len(chk)):
        bits = tuple((v >> i) & 1 for i in range(len(chk)))
        base = sum(b << chk[i] for i, b in enumerate(bits))
        full = np.full(len(idx), base)
        for i, j in enumerate(win):
            full += ((idx >> i) & 1) << j
        blk = m[np.ix_(full, full)]
        # Tolerance-based identity matching can erase a small but meaningful diagonal phase.
        # Preserve every represented difference; exact identity blocks are still skipped.
        blocks[bits] = None if np.array_equal(blk, np.eye(len(idx), dtype=blk.dtype)) else blk
    return StageOp([phys_q[j] for j in win], [phys_q[j] for j in chk], blocks)


def _ops(qc):
    ops = []
    for inst in qc.data:
        if inst.operation.name in ("barrier", "id"):
            continue
        q = [qc.find_bit(b).index for b in inst.qubits]
        m = Operator(inst.operation).data
        ops.append((q, m, [q[j] for j in sorted(flipped_operands(m))]))
    return ops


def first_use_layout(ops, n):
    """Initial layout (logical -> physical): qubits ordered by their first flipping use
    (never-flipped last, ties by qubit index) take physical 0, 1, ...: the window first."""
    first = {}
    for i, (_, _, flips) in enumerate(ops):
        for x in flips:
            first.setdefault(x, i)
    order = sorted(range(n), key=lambda q: (first.get(q, len(ops)), q))
    phys = [0] * n
    for p, q in enumerate(order):
        phys[q] = p
    return phys


def plan(qc, w, init="identity"):
    """Greedy plan: run ops in order, transition only when an op flips a chunk qubit.
    init: initial layout, "identity" or "first_use" (see first_use_layout)."""
    n = qc.num_qubits
    if any(inst.operation.name == "swap" for inst in qc.data):
        raise ValueError("strip_swaps first: SWAPs are relabels, not ops")
    ops = _ops(qc)
    insts = [inst for inst in qc.data if inst.operation.name not in ("barrier", "id")]
    if any(len(q) > w for q, _, _ in ops):
        raise ValueError(f"an op is wider than the window (w={w})")
    if init not in ("identity", "first_use"):
        raise ValueError(f"init must be 'identity' or 'first_use', not {init!r}")
    phys = first_use_layout(ops, n) if init == "first_use" else list(range(n))  # logical -> physical
    log = [0] * n           # physical -> logical
    for lq, p in enumerate(phys):
        log[p] = lq
    init_phys = list(phys)
    steps = [Stage(phys=list(phys))]

    def next_flip(lq, start):
        for i in range(start, len(ops)):
            if lq in ops[i][2]:
                return i
        return len(ops)

    for i, (q, m, flips) in enumerate(ops):
        need = [x for x in flips if phys[x] >= w]
        if need:
            keep = set(flips)
            victims = sorted((p for p in range(w) if log[p] not in keep),
                             key=lambda p: -next_flip(log[p], i))
            swaps = list(zip(victims, (phys[x] for x in need)))
            for pw, pc in swaps:
                lw, lc = log[pw], log[pc]
                phys[lw], phys[lc], log[pw], log[pc] = pc, pw, lc, lw
            steps += [Transition(swaps), Stage(phys=list(phys))]
        steps[-1].ops.append(stage_op(m, [phys[x] for x in q], w))
        steps[-1].src.append(insts[i])
    return Plan(n, w, [s for s in steps if not (isinstance(s, Stage) and not s.ops)], phys,
                init_phys=init_phys)


def compile_circuit(qc, w, fuse=None, init="identity", order="fuse_first"):
    """strip swaps -> optional fusion (callable qc -> qc) -> plan.
    order="stage_first": plan the unfused circuit, then fuse each stage's ops on their own."""
    if order not in ("fuse_first", "stage_first"):
        raise ValueError(f"order must be 'fuse_first' or 'stage_first', not {order!r}")
    qc, wire = strip_swaps(qc)
    if fuse is not None and order == "fuse_first":
        qc = fuse(qc)
    p = plan(qc, w, init)
    if fuse is not None and order == "stage_first":
        for s in p.steps:
            if not isinstance(s, Stage):
                continue
            sub = qc.copy_empty_like()
            for inst in s.src:
                sub.append(inst)
            sub = fuse(sub)
            s.ops = []
            for q, m, flips in _ops(sub):
                # [M] a product of matrices that each preserve bit b preserves bit b
                assert all(s.phys[x] < w for x in flips), "fused op flips a chunk qubit"
                s.ops.append(stage_op(m, [s.phys[x] for x in q], w))
            s.src = list(sub.data)
    p.wire = wire
    return p


# --------------------------------------------------------------------------- reference executor

def _apply(chunk, blk, qubits, w):
    """blk on the given physical window qubits of a 2^w chunk (in place)."""
    k = len(qubits)
    if k == 0:
        chunk *= blk[0, 0]
        return
    t = chunk.reshape((2,) * w)
    axes = [w - 1 - qubits[j] for j in reversed(range(k))]  # matrix axes run operand k-1..0
    r = np.tensordot(blk.reshape((2,) * (2 * k)), t, axes=(list(range(k, 2 * k)), axes))
    chunk[:] = np.moveaxis(r, list(range(k)), axes).reshape(-1)


def execute(p, psi):
    """Run plan p on statevector psi (in logical order), one chunk at a time. Returns the
    amplitudes in the final physical order."""
    n, w = p.n, p.w
    s = np.array(psi, dtype=complex)
    if p.init_phys is not None and p.init_phys != list(range(n)):
        # Move psi into the initial physical order. A real runtime starting from |0...0> or
        # |+...+> skips this: those states are invariant under any bit permutation.
        log = [0] * n
        for lq, ph in enumerate(p.init_phys):
            log[ph] = lq
        t = s.reshape((2,) * n)
        s = np.ascontiguousarray(np.transpose(t, [n - 1 - log[n - 1 - a] for a in range(n)])).reshape(-1)
    for step in p.steps:
        if isinstance(step, Transition):
            t = s.reshape((2,) * n)
            for a, b in step.swaps:
                t = np.swapaxes(t, n - 1 - a, n - 1 - b)
            s = np.ascontiguousarray(t).reshape(-1)
            continue
        chunks = s.reshape(2 ** (n - w), 2 ** w)
        for ci in range(chunks.shape[0]):
            for op in step.ops:
                blk = _block(op, ci, w)
                if blk is not None:
                    _apply(chunks[ci], blk, op.window, w)
    return s


def to_logical(p, amps):
    """Physical-order amplitudes -> the original circuit's qubit order."""
    n = p.n
    wire = p.wire or list(range(n))
    t = np.asarray(amps).reshape((2,) * n)
    src = [n - 1 - p.phys[wire[n - 1 - a]] for a in range(n)]
    return np.transpose(t, src).reshape(-1)
