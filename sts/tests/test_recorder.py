"""F3 QuEST API recorder: unmodified QuEST C programs -> .qops, decoded with qops.read_qops.

Run: cd sts && ../qiskit-lab/.venv/bin/python tests/test_recorder.py   (pytest also works)

  qft          examples/qft.c for n = 4..10: same gate list as circuits.build("qft", n),
               and Operator(decoded).equiv(Operator(reference))
  every call   a generated C program using every supported call once (random unitaries
               for the matrices) against a hand-built Qiskit reference
  errors       unsupported call -> link error naming it; state-reading wrapper -> runtime
               error and no file; a second Qureg -> runtime error
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from qiskit import QuantumCircuit
from qiskit.quantum_info import Operator, random_unitary

STS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STS))
import qops  # noqa: E402
from circuits import build  # noqa: E402

REC = STS / "runtime" / "recorder"
LIB = REC / "build" / "libquest_recorder.a"


def build_recorder():
    subprocess.run([str(REC / "build_recorder.sh")], check=True, capture_output=True)
    return subprocess.run([str(REC / "build_recorder.sh"), "--cflags"], check=True,
                          capture_output=True, text=True).stdout.split()


def compile_c(src, exe, cflags):
    """Compile C source against the recorder; returns the CompletedProcess (not checked)."""
    c = exe.with_suffix(".c")
    c.write_text(src)
    return subprocess.run(["cc", "-O1", *cflags, str(c), str(LIB), "-lstdc++", "-lm", "-o", str(exe)],
                          capture_output=True, text=True)


def record(exe, out, *args):
    return subprocess.run([str(exe), *map(str, args)], env={**os.environ, "QOPS_OUT": str(out)},
                          capture_output=True, text=True)


def gate_list(qc):
    return [(i.operation.name, [qc.find_bit(q).index for q in i.qubits], [float(p) for p in i.operation.params])
            for i in qc.data]


def same_gates(a, b):
    ga, gb = gate_list(a), gate_list(b)
    return len(ga) == len(gb) and all(
        x[0] == y[0] and x[1] == y[1] and np.allclose(x[2], y[2], rtol=0, atol=1e-15) for x, y in zip(ga, gb))


def test_qft(tmp_path):
    build_recorder()
    for n in range(4, 11):
        out = tmp_path / f"qft{n}.qops"
        r = record(REC / "build" / "qft", out, n)
        assert r.returncode == 0, r.stderr
        dec, ref = qops.read_qops(out), build("qft", n)
        assert dec.num_qubits == n
        assert same_gates(dec, ref), f"n={n}: gate list differs from circuits.build('qft', {n})"
        assert Operator(dec).equiv(Operator(ref)), f"n={n}: operator differs"
        print(f"qft n={n}: {len(dec.data)} ops, gate list identical, Operator.equiv True")


def c_mat(name, m):
    rows = ", ".join("{" + ", ".join(f"getQcomp({float(z.real)!r}, {float(z.imag)!r})" for z in row) + "}" for row in m)
    return f"qcomp {name}[{len(m)}][{len(m)}] = {{{rows}}};"


def c_vec(name, v):
    return f"qcomp {name}[{len(v)}] = {{" + ", ".join(f"getQcomp({float(z.real)!r}, {float(z.imag)!r})" for z in v) + "};"


def test_every_call(tmp_path):
    cflags = build_recorder()
    n = 4
    U1, U2, U3 = (random_unitary(2**k, seed=k).data for k in (1, 2, 3))
    D1, D2, D3 = (np.exp(1j * np.random.default_rng(k).uniform(0, 2 * np.pi, 2**k)) for k in (1, 2, 3))
    src = f"""#include "quest.h"
int main(void) {{
    initQuESTEnv();
    Qureg q = createQureg({n});
    initPlusState(q);
    applyHadamard(q, 0); applyPauliX(q, 1); applyPauliY(q, 2); applyPauliZ(q, 3);
    applyS(q, 0); applyT(q, 1); applyPhaseShift(q, 2, 0.3);
    applyRotateX(q, 3, 0.4); applyRotateY(q, 0, 0.5); applyRotateZ(q, 1, 0.6);
    applyControlledPauliX(q, 0, 3); applyControlledPauliY(q, 3, 1); applyControlledPauliZ(q, 2, 0);
    applyControlledRotateX(q, 1, 2, 0.7); applyControlledRotateY(q, 2, 3, 0.8); applyControlledRotateZ(q, 3, 0, 0.9);
    applyTwoQubitPhaseShift(q, 0, 2, 1.1); applySwap(q, 1, 3);
    {c_mat("u1", U1)} applyCompMatr1(q, 2, getCompMatr1(u1));
    {c_mat("u2", U2)} applyCompMatr2(q, 3, 1, getCompMatr2(u2));
    {c_mat("u3", U3)} CompMatr m3 = createCompMatr(3); setCompMatr(m3, u3);
    int t3[] = {{2, 0, 3}}; applyCompMatr(q, t3, 3, m3); destroyCompMatr(m3);
    {c_vec("d1", D1)} applyDiagMatr1(q, 1, getDiagMatr1(d1));
    {c_vec("d2", D2)} applyDiagMatr2(q, 0, 3, getDiagMatr2(d2));
    {c_vec("d3", D3)} DiagMatr e3 = createDiagMatr(3); setDiagMatr(e3, d3);
    int s3[] = {{3, 1, 2}}; applyDiagMatr(q, s3, 3, e3); destroyDiagMatr(e3);
    destroyQureg(q);
    finalizeQuESTEnv();
    return 0;
}}
"""
    exe = tmp_path / "every_call"
    c = compile_c(src, exe, cflags)
    assert c.returncode == 0, c.stderr
    r = record(exe, tmp_path / "every.qops")
    assert r.returncode == 0, r.stderr

    ref = QuantumCircuit(n)
    ref.h(range(n))  # initPlusState
    ref.h(0); ref.x(1); ref.y(2); ref.z(3)
    ref.s(0); ref.t(1); ref.p(0.3, 2)
    ref.rx(0.4, 3); ref.ry(0.5, 0); ref.rz(0.6, 1)
    ref.cx(0, 3); ref.cy(3, 1); ref.cz(2, 0)
    ref.crx(0.7, 1, 2); ref.cry(0.8, 2, 3); ref.crz(0.9, 3, 0)
    ref.cp(1.1, 0, 2); ref.swap(1, 3)
    ref.unitary(U1, [2]); ref.unitary(U2, [3, 1]); ref.unitary(U3, [2, 0, 3])
    ref.unitary(np.diag(D1), [1]); ref.unitary(np.diag(D2), [0, 3]); ref.unitary(np.diag(D3), [3, 1, 2])

    dec = qops.read_qops(tmp_path / "every.qops")
    assert len(dec.data) == len(ref.data)
    assert Operator(dec).equiv(Operator(ref)), "every-call circuit differs from reference"
    print(f"every supported call: {len(dec.data)} ops, Operator.equiv True")


def test_errors(tmp_path):
    cflags = build_recorder()
    head = '#include "quest.h"\nint main(void) { initQuESTEnv(); Qureg q = createQureg(2); applyHadamard(q, 0);\n'

    c = compile_c(head + "calcProbOfQubitOutcome(q, 0, 0); return 0; }\n", tmp_path / "unsupported", cflags)
    assert c.returncode != 0 and "undefined reference to `calcProbOfQubitOutcome'" in c.stderr, c.stderr
    print("unsupported call -> link error:", next(l for l in c.stderr.splitlines() if "undefined reference" in l).strip())

    exe = tmp_path / "amp"
    assert compile_c(head + "getQuregAmp(q, 0); return 0; }\n", exe, cflags).returncode == 0
    r = record(exe, tmp_path / "amp.qops")
    assert r.returncode == 1 and "getQuregAmp" in r.stderr and not (tmp_path / "amp.qops").exists(), r
    print("getQuregAmp -> runtime error:", r.stderr.strip())

    exe = tmp_path / "two"
    assert compile_c(head + "createQureg(2); return 0; }\n", exe, cflags).returncode == 0
    r = record(exe, tmp_path / "two.qops")
    assert r.returncode == 1 and "one Qureg" in r.stderr, r
    print("second Qureg -> runtime error:", r.stderr.strip())


if __name__ == "__main__":
    for t in (test_qft, test_every_call, test_errors):
        with tempfile.TemporaryDirectory() as d:
            t(Path(d))
    print("all recorder tests passed")
