"""Unit tests for roles.py. Run: cd sts && ../qiskit-lab/.venv/bin/python tests/test_roles.py

Each expected value is what the roles.py definition gives. Where it differs from the informal
expectation in the task, the comment says so (the definition was not changed to fit)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from qiskit import QuantumCircuit  # noqa: E402
from qiskit.circuit.library import (CPhaseGate, CXGate, CYGate, CZGate, HGate,  # noqa: E402
                                    PhaseGate, RZGate, RZZGate, SGate, SwapGate, TGate,
                                    UnitaryGate, XGate, YGate, ZGate)
from qiskit.quantum_info import Operator, random_unitary  # noqa: E402

from fusion import is_diagonal  # noqa: E402
from roles import classify, count, qubit_roles  # noqa: E402


def roles_of(gate):
    return qubit_roles(Operator(gate).data)


def test_one_qubit():
    assert roles_of(XGate()) == ["antidiag"]
    assert roles_of(YGate()) == ["antidiag"]
    assert roles_of(HGate()) == ["flip"]
    assert roles_of(RZGate(0.3)) == ["diag"]
    # Expected "diag", but Z, S, T, P(θ) = diag(1, phase): the bit-0 = 0 block is [1] = identity,
    # so by the definition they are control-on-1 (a phase applied only where the bit is 1).
    for g in (ZGate(), SGate(), TGate(), PhaseGate(0.7)):
        assert roles_of(g) == ["control"], g.name


def test_controlled():
    # Qiskit CXGate: operand 0 = control, operand 1 = target (cx(c, t) -> qargs [c, t]).
    m = Operator(CXGate()).data
    assert np.allclose(m[:, 1], [0, 0, 0, 1])  # |01> (control=1, target=0) -> |11>
    # Expected (control, antidiag): the target is "flip" because the control-0 entries (0,0),
    # (2,2) do not flip bit 1. Only the control-1 block is anti-diagonal.
    assert roles_of(CXGate()) == ["control", "flip"]
    assert roles_of(CYGate()) == ["control", "flip"]  # same reason as CX
    # CZ/CP are symmetric: for either operand the bit = 0 block is the identity.
    assert roles_of(CZGate()) == ["control", "control"]
    assert roles_of(CPhaseGate(0.4)) == ["control", "control"]


def test_swap_rzz_random():
    # SWAP: entries (0,0),(3,3) flip nothing, (1,2),(2,1) flip both bits -> flip on both.
    # The definition does NOT see SWAP as a relabel ([M] argument); strip_swaps handles it.
    assert roles_of(SwapGate()) == ["flip", "flip"]
    assert roles_of(RZZGate(0.5)) == ["diag", "diag"]
    assert qubit_roles(random_unitary(4, seed=11).data) == ["flip", "flip"]


def test_fused_cx_rz_cx():
    qc = QuantumCircuit(2)
    qc.cx(0, 1)
    qc.rz(0.9, 1)
    qc.cx(0, 1)
    block = QuantumCircuit(2)
    block.append(UnitaryGate(Operator(qc)), [0, 1])  # the fused block, as fusion.py emits it
    assert is_diagonal(block.data[0].operation)
    assert classify(block) == [("unitary", [0, 1], ["diag", "diag"])]


def test_classify_count():
    qc = QuantumCircuit(3)
    qc.h(0)
    qc.barrier()
    qc.cx(2, 0)  # control on qubit 2
    qc.x(1)
    qc.id(1)
    got = classify(qc)
    assert got == [("h", [0], ["flip"]), ("cx", [2, 0], ["control", "flip"]),
                   ("x", [1], ["antidiag"])], got
    c = count(qc)
    assert c == {"ops": 3, "flip": 2, "antidiag": 1, "control": 1, "diag": 0,
                 "ops_with_flip": 2, "ops_antidiag_only": 1, "u_count": 0}, c
    qc.measure_all()
    try:
        classify(qc)
    except ValueError:
        pass
    else:
        raise AssertionError("measure must be rejected")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
