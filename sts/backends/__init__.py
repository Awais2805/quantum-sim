"""Back ends: an ir.Circuit or ir.Program -> source format (IR -> SIR).

    qiskit   QuantumCircuit (backends.qiskit)
    qasm2    OpenQASM 2.0 text via qiskit.qasm2.dumps (backends.qasm2); drops global phase
    qops     .qops v1 file, written straight from the Gates (backends.qops); drops global phase
    qsim     qsim text (backends.qsim); conventions unverified (E-F5)
    qplan    .qplan v1 staged plan, Program only (backends.qplan); drops global phase

The output acts like the SOURCE circuit: if wire is set (P3 removed swaps), swaps that undo it
are appended at the end. Except qplan: it keeps the Program's layout and wire, and
ppasses.to_logical undoes them on the results.
"""
from dataclasses import replace
from pathlib import Path

import ir

from .qasm2 import to_qasm2
from .qiskit import to_qiskit
from .qops import write as write_qops
from .qplan import write as write_qplan
from .qsim import to_qsim

TARGETS = ("qiskit", "qasm2", "qops", "qsim", "qplan")


def flatten(prog):
    """Program -> Circuit: the Stages' gates in step order (Transitions are physical only)."""
    gates = [g for s in prog.steps if isinstance(s, ir.Stage) for g in s.gates]
    return ir.Circuit(prog.n, gates, prog.phase, prog.wire, dict(prog.meta))


def unwire(circ):
    """circ with swaps appended so source qubit q ends back on qubit q; wire cleared.
    cur[q] = qubit holding source qubit q. Position by position, swap source i home from
    cur[i] with whichever source k sits on i; positions < i are already home and never touched."""
    if circ.wire is None or list(circ.wire) == list(range(circ.n)):
        return circ
    cur, swaps = list(circ.wire), []
    for i in range(circ.n):
        j = cur[i]
        if j != i:
            k = cur.index(i)
            swaps.append(ir.Gate((i, j), "named", "swap"))
            cur[i], cur[k] = i, j
    return replace(circ, gates=circ.gates + swaps, wire=None)


def emit(obj, target, path=None):
    """Circuit or Program -> QuantumCircuit (qiskit), str (qasm2, qsim; also written to path if
    given) or None (qops, qplan: path required). path is ignored for qiskit."""
    if target == "qplan":
        if not isinstance(obj, ir.Program):
            raise ValueError("qplan target needs a Program, not a Circuit")
        if path is None:
            raise ValueError("qplan target needs a path")
        write_qplan(obj, path)
        return None
    circ = unwire(flatten(obj) if isinstance(obj, ir.Program) else obj)
    if target == "qiskit":
        return to_qiskit(circ)
    if target == "qops":
        if path is None:
            raise ValueError("qops target needs a path")
        write_qops(circ, path)
        return None
    if target == "qasm2":
        text = to_qasm2(circ)
    elif target == "qsim":
        text = to_qsim(circ)
    else:
        raise ValueError(f"unknown target {target!r}, expected one of {TARGETS}")
    if path is not None:
        Path(path).write_text(text)
    return text
