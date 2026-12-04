"""F5: qsim text format front end (quantumlib/qsim docs/input_format.md).

    <number of qubits>
    <time> <gate name> <qubits...> <params...>      one gate per line

Conventions were checked against upstream qsim v0.22.0 (commit 7deff0d): qsim qubit k is logical
qubit k (bit k of the state index, as in Qiskit), and cnot is `cnot <control> <target>`.
Matrices follow qsim's lib/gates_qsim.h. Note the sign: qsim `cp q0 q1 phi` is
diag(1, 1, 1, e^{-i phi}), i.e. Qiskit cp(-phi). rx, ry, rz match Qiskit.

Gates are emitted directly as ir.Gates (no Qiskit); meta = {"source": "qsim", "final_measure": [...]}.
x_1_2, rx, ry, rz, cp, sw and cx become named gates; y_1_2, hz_1_2, rxy, is and fs become dense
gates. id1 / id2 are dropped; m <qubits...> is a final measurement into meta["final_measure"]
(rejected if a later gate or m touches the qubit). Controlled gates (`c ...`) raise
NotImplementedError. Angles are plain finite numbers in radians.

Gates are applied in file order. Times must not decrease, and gates with equal time must act on
disjoint qubits (otherwise their order would be ambiguous); both are checked.
"""

import numpy as np

from ir import Circuit, Gate

# qsim name -> (number of qubits, number of params, IR gate name, parameter sign)
_NAMED = {g: (1, 0, g, 1) for g in ("h", "t", "x", "y", "z", "s")}
_NAMED.update({"x_1_2": (1, 0, "sx", 1), "rx": (1, 1, "rx", 1), "ry": (1, 1, "ry", 1),
               "rz": (1, 1, "rz", 1), "cz": (2, 0, "cz", 1), "cnot": (2, 0, "cx", 1),
               "cx": (2, 0, "cx", 1), "sw": (2, 0, "swap", 1), "cp": (2, 1, "cp", -1)})
_IDS = {"id1": 1, "id2": 2}
_R = 1 / np.sqrt(2)


def _rxy(theta, phi):
    c, s = np.cos(phi / 2), np.sin(phi / 2)
    return [[c, -1j * np.exp(-1j * theta) * s], [-1j * np.exp(1j * theta) * s, c]]


def _fs(theta, phi):
    c, s = np.cos(theta), -1j * np.sin(theta)
    return [[1, 0, 0, 0], [0, c, s, 0], [0, s, c, 0], [0, 0, 0, np.exp(-1j * phi)]]


# qsim name -> (number of qubits, number of params, params -> matrix); all symmetric in operands
_DENSE = {
    "y_1_2": (1, 0, lambda: [[0.5 + 0.5j, -0.5 - 0.5j], [0.5 + 0.5j, 0.5 + 0.5j]]),
    "hz_1_2": (1, 0, lambda: [[0.5 + 0.5j, -1j * _R], [_R, 0.5 + 0.5j]]),
    "rxy": (1, 2, _rxy),
    "is": (2, 0, lambda: [[1, 0, 0, 0], [0, 0, 1j, 0], [0, 1j, 0, 0], [0, 0, 0, 1]]),
    "fs": (2, 2, _fs),
}


def loads(text):
    """qsim text -> ir.Circuit."""
    lines = [(i + 1, ln.split()) for i, ln in enumerate(text.splitlines()) if ln.strip()]
    if not lines:
        raise ValueError("qsim: empty input")
    n = int(lines[0][1][0])
    out = Circuit(n, meta={"source": "qsim", "final_measure": []})
    measured = out.meta["final_measure"]
    last_time, used = None, set()
    for lineno, tok in lines[1:]:
        if len(tok) < 2:
            raise ValueError(f"qsim line {lineno}: expected '<time> <gate> <qubits...>'")
        time, name, args = int(tok[0]), tok[1], tok[2:]
        if name == "c":
            raise NotImplementedError("qsim controlled gates (`c ...`) are not supported")
        npar = 0
        if name in _NAMED:
            nq, npar = _NAMED[name][:2]
        elif name in _DENSE:
            nq, npar = _DENSE[name][:2]
        elif name in _IDS:
            nq = _IDS[name]
        elif name == "m":
            nq = len(args)
        else:
            raise ValueError(f"qsim line {lineno}: unknown gate '{name}'")
        if len(args) != nq + npar or nq == 0:
            raise ValueError(f"qsim line {lineno}: '{name}' takes {nq or 'at least 1'} qubit(s) and {npar} param(s); got {args}")
        qubits = [int(a) for a in args[:nq]]
        params = [float(a) for a in args[nq:]]
        if not np.isfinite(params).all():
            raise ValueError(f"qsim line {lineno}: non-finite parameter in {args[nq:]}")
        if any(not 0 <= q < n for q in qubits):
            raise ValueError(f"qsim line {lineno}: qubit out of range 0..{n - 1}: {qubits}")

        if last_time is not None and time < last_time:
            raise ValueError(f"qsim line {lineno}: time {time} < previous time {last_time}")
        if time != last_time:
            last_time, used = time, set()
        if used & set(qubits):
            raise ValueError(f"qsim line {lineno}: qubits {sorted(used & set(qubits))} already used at time {time}")
        used |= set(qubits)

        if name in _IDS:
            continue
        for q in qubits:
            if q in measured:
                raise ValueError(f"qsim line {lineno}: qubit {q} used after its measurement (mid-circuit measurement is not supported)")
            if name == "m":
                measured.append(q)
        if name in _NAMED:
            ir_name, sign = _NAMED[name][2:]
            out.gates.append(Gate(qubits, "named", ir_name, [sign * p for p in params]))
        elif name in _DENSE:
            out.gates.append(Gate(qubits, "dense", data=_DENSE[name][2](*params)))
    return out


def load(path):
    """qsim text file -> ir.Circuit."""
    with open(path) as f:
        return loads(f.read())
