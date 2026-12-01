"""STS compiler IR.

    SIR (Qiskit, OpenQASM 2, QuEST .qops, qsim) --frontends--> LIR
    LIR --P1 clean-up, P3 swap relabel--> LIR --P4 layout + staging--> PIR
    PIR --P5 fusion, P6 per-chunk specialise, P7 stats--> PIR --backends--> SIR

LIR (logical): a Circuit of Gates on logical qubits, in program order.
PIR (physical): a Program of Stage / Transition steps. A Stage runs with a fixed layout
(logical qubit -> address bit); address bits 0..w-1 are the window, w..n-1 pick the chunk.

Matrix convention (Qiskit): operand j of a gate is bit j of its matrix index, so for the
controlled gates qubits = (control, target).

Module interfaces (each module only uses these names):
    frontends.load(src, fmt=None) -> Circuit
    backends.emit(circ_or_prog, target, path=None) -> QuantumCircuit | str | None
    lpasses.cleanup(Circuit) -> Circuit                  (P1)
    lpasses.strip_swaps(Circuit) -> Circuit              (P3, sets Circuit.wire)
    lpasses.stage(Circuit, w, init="first_use") -> Program   (P4)
    ppasses.fuse(Program, costs="aer", max_qubit=5) -> Program   (P5)
    ppasses.specialise(Program) -> Program               (P6, fills Stage.ops)
    ppasses.stats(Program) -> dict, ppasses.execute(Program, psi) -> amplitudes (P7)
"""
from dataclasses import dataclass, field

import numpy as np

from roles import qubit_roles          # flip / antidiag / control / diag per operand

# --------------------------------------------------------------------------- gate table

_I = np.eye(2, dtype=complex)
_P0 = np.diag([1, 0]).astype(complex)
_P1 = np.diag([0, 1]).astype(complex)


def _rx(t):
    c, s = np.cos(t / 2), np.sin(t / 2)
    return np.array([[c, -1j * s], [-1j * s, c]])


def _ry(t):
    c, s = np.cos(t / 2), np.sin(t / 2)
    return np.array([[c, -s], [s, c]], dtype=complex)


def _rz(t):
    return np.diag([np.exp(-0.5j * t), np.exp(0.5j * t)])


def _p(l):
    return np.diag([1, np.exp(1j * l)])


def _u(t, f, l):
    c, s = np.cos(t / 2), np.sin(t / 2)
    return np.array([[c, -np.exp(1j * l) * s], [np.exp(1j * f) * s, np.exp(1j * (f + l)) * c]])


def _ctrl(u):
    """Control on operand 0 (bit 0), u on operand 1 (bit 1)."""
    return np.kron(_I, _P0) + np.kron(u, _P1)


_SX = 0.5 * np.array([[1 + 1j, 1 - 1j], [1 - 1j, 1 + 1j]])
_X = np.array([[0, 1], [1, 0]], dtype=complex)
_Y = np.array([[0, -1j], [1j, 0]])
_Z = np.diag([1, -1]).astype(complex)

# name -> (number of qubits, number of params, params -> matrix); covers circuits.QUEST_BASIS
GATES = {
    "h": (1, 0, lambda: np.array([[1, 1], [1, -1]], dtype=complex) / np.sqrt(2)),
    "x": (1, 0, lambda: _X), "y": (1, 0, lambda: _Y), "z": (1, 0, lambda: _Z),
    "s": (1, 0, lambda: _p(np.pi / 2)), "sdg": (1, 0, lambda: _p(-np.pi / 2)),
    "t": (1, 0, lambda: _p(np.pi / 4)), "tdg": (1, 0, lambda: _p(-np.pi / 4)),
    "sx": (1, 0, lambda: _SX), "sxdg": (1, 0, lambda: _SX.conj().T),
    "rx": (1, 1, _rx), "ry": (1, 1, _ry), "rz": (1, 1, _rz), "p": (1, 1, _p), "u": (1, 3, _u),
    "cx": (2, 0, lambda: _ctrl(_X)), "cy": (2, 0, lambda: _ctrl(_Y)), "cz": (2, 0, lambda: _ctrl(_Z)),
    "cp": (2, 1, lambda l: _ctrl(_p(l))), "crx": (2, 1, lambda t: _ctrl(_rx(t))),
    "cry": (2, 1, lambda t: _ctrl(_ry(t))), "crz": (2, 1, lambda t: _ctrl(_rz(t))),
    "swap": (2, 0, lambda: np.eye(4, dtype=complex)[[0, 2, 1, 3]]),
}


def gate_matrix(name, params=()):
    _, npar, f = GATES[name]
    if len(params) != npar:
        raise ValueError(f"{name} takes {npar} params, got {len(params)}")
    return np.asarray(f(*params), dtype=complex)


# --------------------------------------------------------------------------- LIR

@dataclass(eq=False)
class Gate:
    """One operation on logical qubits.
    kind 'named': name + params from GATES (kept so back ends can emit native kernels).
    kind 'dense': data = 2^k x 2^k matrix.  kind 'diag': data = 2^k diagonal vector."""
    qubits: tuple
    kind: str
    name: str = ""
    params: tuple = ()
    data: np.ndarray | None = None
    roles: tuple = field(default=(), init=False)

    def __post_init__(self):
        self.qubits = tuple(int(q) for q in self.qubits)
        self.params = tuple(float(p) for p in self.params)
        if self.kind == "named":
            if GATES[self.name][0] != len(self.qubits):
                raise ValueError(f"{self.name} on {len(self.qubits)} qubits")
        elif self.kind in ("dense", "diag"):
            self.data = np.asarray(self.data, dtype=complex)
            if self.data.shape[0] != 2 ** len(self.qubits):
                raise ValueError(f"{self.kind} data shape {self.data.shape} for {len(self.qubits)} qubits")
        else:
            raise ValueError(f"unknown gate kind {self.kind!r}")
        if len(set(self.qubits)) != len(self.qubits):
            raise ValueError(f"repeated qubit in {self.qubits}")
        self.roles = tuple(qubit_roles(self.matrix()))

    def matrix(self):
        if self.kind == "named":
            return gate_matrix(self.name, self.params)
        return self.data if self.kind == "dense" else np.diag(self.data)

    @property
    def flips(self):
        """Logical qubits this gate forces into the window. Anti-diagonal counts as a flip
        (D3 not adopted: E3 found 0 in QFT and 4-6% of flip-forcing ops in RQC)."""
        return {q for q, r in zip(self.qubits, self.roles) if r in ("flip", "antidiag")}


@dataclass
class Circuit:
    n: int
    gates: list = field(default_factory=list)
    phase: float = 0.0                 # global phase
    wire: list | None = None           # after P3: source qubit q ends on logical qubit wire[q]
    meta: dict = field(default_factory=dict)   # source format, final_measure, ...


def depends(a, b):
    """True if gates a and b must keep their order: they share a qubit that one of them flips.
    If every shared qubit is diagonal/control for both, each gate is block-diagonal over the
    shared bits and acts on disjoint qubits inside each block, so they commute."""
    shared = set(a.qubits) & set(b.qubits)
    return bool(shared & (a.flips | b.flips))


def predecessors(gates):
    """preds[i] = indices j < i that gate i must follow (enough edges for the transitive order)."""
    last_flip = {}    # qubit -> index of the last gate that flips it
    readers = {}      # qubit -> indices of non-flipping gates on it since that flip
    preds = []
    for i, g in enumerate(gates):
        p = set()
        for q in g.qubits:
            if q in last_flip:
                p.add(last_flip[q])
            if q in g.flips:
                p.update(readers.get(q, ()))
                last_flip[q], readers[q] = i, []
            else:
                readers.setdefault(q, []).append(i)
        preds.append(p)
    return preds


# --------------------------------------------------------------------------- PIR

@dataclass
class Stage:
    gates: list                         # Gates (logical qubits) run in this stage, in order
    phys: list                          # layout during the stage: logical -> address bit
    ops: list | None = None             # P6: planner.StageOp per gate (per-chunk blocks)


@dataclass
class Transition:
    swaps: list                         # (window address bit, chunk address bit) pairs


@dataclass
class Program:
    n: int
    w: int
    steps: list                         # Stage | Transition
    init_phys: list                     # layout at the start
    final_phys: list                    # layout at the end
    phase: float = 0.0
    wire: list | None = None
    meta: dict = field(default_factory=dict)


def footprint(gate, phys):
    """Address bits the gate flips and address bits it only reads, under layout phys."""
    flip = {phys[q] for q in gate.flips}
    read = {phys[q] for q in gate.qubits} - flip
    return flip, read
