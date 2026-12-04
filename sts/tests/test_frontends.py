"""Front-end checks (F2 OpenQASM 2, F5 qsim, dispatcher) and experiment E-B2.

Run: cd sts && ../qiskit-lab/.venv/bin/python tests/test_frontends.py
Correctness check used throughout: Operator(a).equiv(b) (equal up to global phase).
"""
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qiskit import QuantumCircuit, qasm2
from qiskit.circuit.library import UnitaryGate
from qiskit.quantum_info import Operator, random_unitary

import circuits
import backends
import frontends
import qops
from frontends import qasm2 as fe_qasm2
from frontends import qsim as fe_qsim
from fusion import is_diagonal

HEADER = 'OPENQASM 2.0;\ninclude "qelib1.inc";\n'


def _unitary(qc):
    """Full unitary. Operator(qc) takes ~60 s (qft) to minutes (rqc) at n=12, so above n=10 the
    matrix comes from Aer's unitary simulator (same matrix as Operator at n=10, checked)."""
    if qc.num_qubits <= 10:
        return Operator(qc)
    from qiskit_aer import AerSimulator
    c = qc.copy()
    c.save_unitary()
    return Operator(AerSimulator(method="unitary").run(c).result().get_unitary())


def equiv(a, b):
    return _unitary(a).equiv(_unitary(b))


def raises(exc, fn, *args):
    try:
        fn(*args)
    except exc as e:
        return str(e)
    raise AssertionError(f"{fn.__name__} did not raise {exc.__name__}")


def test_roundtrip():
    for kind in circuits.KINDS:
        for n in range(4, 13):
            qc = circuits.build(kind, n)
            circ = fe_qasm2.loads(qasm2.dumps(qc))
            out = backends.emit(circ, "qiskit")
            assert equiv(out, qc), f"{kind} n={n}: round trip not equivalent"
            assert circ.meta["final_measure"] == []
            qops.encode(out)  # every gate has a .qops mapping
    print("roundtrip qft/rqc n=4..12: ok")


def test_fixture():
    src = HEADER + """qreg q[3]; creg c[3];
u1(0.3) q[0];
u2(0.1,0.2) q[1];
u3(0.4,0.5,0.6) q[2];
cu1(0.7) q[0],q[1];
ccx q[0],q[1],q[2];
rzz(0.8) q[1],q[2];
barrier q;
measure q[0] -> c[0];
measure q[2] -> c[2];
"""
    ref = QuantumCircuit(3)
    ref.p(0.3, 0)
    ref.u(3.141592653589793 / 2, 0.1, 0.2, 1)
    ref.u(0.4, 0.5, 0.6, 2)
    ref.cp(0.7, 0, 1)
    ref.ccx(0, 1, 2)
    ref.rzz(0.8, 1, 2)
    circ = fe_qasm2.loads(src)
    out = backends.emit(circ, "qiskit")
    names = [i.operation.name for i in out.data]
    assert equiv(out, ref), "fixture not equivalent"
    assert "measure" not in names and "barrier" not in names
    assert circ.meta["final_measure"] == [0, 2], circ.meta
    diag = [i for i in out.data if i.operation.name == "unitary"]
    assert len(diag) == 3 and all(is_diagonal(i.operation) for i in diag), names  # u1, cu1, rzz
    assert [[out.find_bit(q).index for q in i.qubits] for i in diag] == [[0], [0, 1], [1, 2]]
    assert sum(c == qops.Op.DIAG for c, *_ in qops.encode(out)) == 3

    rzz = fe_qasm2.loads(HEADER + "qreg q[2];\nrzz(0.8) q[0],q[1];\n")
    assert [g.kind for g in rzz.gates] == ["diag"], "rzz must not become cx.rz.cx"
    mcp = QuantumCircuit(4)
    mcp.mcp(0.3, [0, 1, 2], 3)  # Operator() has 3.9e-16 off-diagonal
    low = frontends.load(mcp)
    assert [g.kind for g in low.gates] == ["diag"] and equiv(backends.emit(low, "qiskit"), mcp)
    print(f"fixture u1/u2/u3/cu1/ccx/rzz + measures, mcphase(3 ctrl): ok  (gates: {names})")


def test_rejections():
    cases = {
        "mid-circuit measure": "qreg q[2]; creg c[2];\nmeasure q[0] -> c[0];\nh q[0];\n",
        "reset": "qreg q[1];\nreset q[0];\n",
        "c_if": "qreg q[2]; creg c[1];\nmeasure q[0] -> c[0];\nif (c==1) x q[1];\n",
    }
    for what, body in cases.items():
        msg = raises(ValueError, fe_qasm2.loads, HEADER + body)
        print(f"reject {what}: ok  ({msg})")
    msg = raises(ValueError, fe_qasm2.loads, "OPENQASM 3.0;\nqubit[1] q;\nh q[0];\n")
    print(f"reject OpenQASM 3: ok  ({msg})")


QSIM = """3
0 h 0
0 h 1
1 cnot 0 2
1 t 1
2 cz 1 2
2 s 0
3 x 1
3 id1 2
4 m 0 1 2
"""


def test_qsim():
    ref = QuantumCircuit(3)
    ref.h(0); ref.h(1); ref.cx(0, 2); ref.t(1); ref.cz(1, 2); ref.s(0); ref.x(1)
    out = fe_qsim.loads(QSIM)
    assert equiv(backends.emit(out, "qiskit"), ref), "qsim circuit not equivalent"
    assert out.meta["final_measure"] == [0, 1, 2]
    ref2 = QuantumCircuit(2)
    ref2.rx(0.3, 0); ref2.ry(-0.4, 1); ref2.cp(-0.7, 0, 1); ref2.rz(0.5, 0); ref2.sx(1); ref2.swap(0, 1)
    out2 = fe_qsim.loads("2\n0 rx 0 0.3\n0 ry 1 -0.4\n1 cp 0 1 0.7\n2 rz 0 0.5\n2 x_1_2 1\n3 sw 0 1\n")
    assert equiv(backends.emit(out2, "qiskit"), ref2), "qsim parameterised gates not equivalent (cp sign?)"
    raises(ValueError, fe_qsim.loads, "2\n0 rx 0\n")                 # missing angle
    raises(ValueError, fe_qsim.loads, "2\n0 rx 0 nan\n")
    raises(NotImplementedError, fe_qsim.loads, "3\n0 c 0 1 h 2\n")
    raises(ValueError, fe_qsim.loads, "2\n0 h 0\n0 cz 0 1\n")       # same time, same qubit
    raises(ValueError, fe_qsim.loads, "2\n1 h 0\n0 h 1\n")          # time goes back
    raises(ValueError, fe_qsim.loads, "2\n0 m 0\n1 h 0\n")          # mid-circuit measurement
    print("qsim h/cnot/cz/t/s/x/id1/m/rx/ry/rz/cp/x_1_2/sw: ok")


def test_dispatch():
    qc = circuits.build("qft", 5)
    qc.append(UnitaryGate(random_unitary(4, seed=3)), [1, 3])            # -> DENSE
    qc.append(UnitaryGate(np.diag(np.exp(1j * np.array([0.1, 0.2, 0.3, 0.4])))), [0, 4])  # -> DIAG
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "a.qasm").write_text(qasm2.dumps(qc))
        (d / "a.qsim").write_text(QSIM)
        qops.write_qops(qc, d / "a.qops")
        assert equiv(backends.emit(frontends.load(d / "a.qasm"), "qiskit"), qc)
        out = frontends.load(d / "a.qops")
        assert equiv(backends.emit(out, "qiskit"), qc)
        assert [(g.kind, g.qubits) for g in out.gates if g.kind != "named"] == [
            ("dense", (1, 3)), ("diag", (0, 4))]
        assert frontends.load(d / "a.qsim").meta["final_measure"] == [0, 1, 2]
    print("dispatcher .qasm/.qsim/.qops: ok")


def experiment_b2():
    """E-B2: does qasm2.dumps write a dense 3-qubit UnitaryGate that reads back equal?"""
    qc = QuantumCircuit(4)
    qc.h(0)
    qc.append(UnitaryGate(random_unitary(8, seed=11)), [0, 2, 3])
    qc.cx(1, 3)
    try:
        text = qasm2.dumps(qc)
    except Exception as e:
        print(f"E-B2: qasm2.dumps raised {type(e).__name__}: {e}")
        return
    print(f"E-B2: dumps ok, {len(text.splitlines())} lines; gate definitions emitted:")
    for line in text.splitlines():
        if line.startswith("gate "):
            print("   ", line[:160] + (" ..." if len(line) > 160 else ""))
    try:
        back = qasm2.loads(text, custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS)
    except Exception as e:
        print(f"E-B2: qasm2.loads raised {type(e).__name__}: {e}")
        return
    ok = equiv(back, qc)
    names = sorted({i.operation.name for i in back.decompose(reps=10).data})
    print(f"E-B2: loads ok; Operator.equiv = {ok}; reloaded top-level ops "
          f"{[i.operation.name for i in back.data]}; fully decomposed gate set {names}")
    print(f"E-B2: reloaded 'unitary' is {type(back.data[1].operation).__name__}, "
          f"UnitaryGate: {isinstance(back.data[1].operation, UnitaryGate)}")
    out = backends.emit(frontends.load(back), "qiskit")
    print(f"E-B2: after lower: equiv = {equiv(out, qc)}, {len(out.data)} gates "
          f"{dict(out.count_ops())}, .qops ops {len(qops.encode(out))}")


if __name__ == "__main__":
    test_roundtrip()
    test_fixture()
    test_rejections()
    test_qsim()
    test_dispatch()
    print("ALL FRONT-END TESTS PASSED")
    experiment_b2()
