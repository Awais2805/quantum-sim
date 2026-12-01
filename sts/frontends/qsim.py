"""F5: qsim text format front end (quantumlib/qsim docs/input_format.md).

    <number of qubits>
    <time> <gate name> <qubits...> <params...>      one gate per line

The doc says the format is "no longer actively maintained" and does not state the bit order or
the exact matrices / sign conventions of most parametrised gates. cirq / qsimcirq are not
installed here, so nothing below has been checked against qsim itself.

UNVERIFIED (pending experiment E-F5): qsim qubit k is taken to be logical qubit k (bit k of the
state index, as in Qiskit, where qubit 0 is the least significant bit). If qsim orders bits the other way,
every circuit read here is mirrored.

Gates are emitted directly as ir.Gates (no Qiskit); meta = {"source": "qsim", "final_measure": [...]}.

Supported, because their matrices do not depend on any convention: h, t, x, y, z, s (1 qubit),
cz, cnot (2 qubits; cnot taken as `cnot <control> <target>`, emitted as "cx"), id1 / id2
(dropped), and m <qubits...> as a final measurement into meta["final_measure"] (rejected if a later
gate or m touches the qubit).
x_1_2, y_1_2, rx, ry, rz, rxy, hz_1_2, is, fs, cp and controlled gates (`c ...`) raise
NotImplementedError until E-F5 pins down their conventions.

Gates are applied in file order. Times must not decrease, and gates with equal time must act on
disjoint qubits (otherwise their order would be ambiguous); both are checked.
"""

from ir import Circuit, Gate

_ONE = {"h", "t", "x", "y", "z", "s"}
_TWO = {"cz": "cz", "cnot": "cx"}
_IDS = {"id1": 1, "id2": 2}
_UNVERIFIED = {"x_1_2", "y_1_2", "rx", "ry", "rz", "rxy", "hz_1_2", "is", "fs", "cp", "c"}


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
        if name in _UNVERIFIED:
            raise NotImplementedError(f"qsim gate {name}: convention unverified (E-F5)")
        if name in _ONE:
            nq = 1
        elif name in _TWO:
            nq = 2
        elif name in _IDS:
            nq = _IDS[name]
        elif name == "m":
            nq = len(args)
        else:
            raise ValueError(f"qsim line {lineno}: unknown gate '{name}'")
        if len(args) != nq or nq == 0:
            raise ValueError(f"qsim line {lineno}: '{name}' takes {nq or 'at least 1'} qubit(s), no params; got {args}")
        qubits = [int(a) for a in args]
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
        if name in _ONE:
            out.gates.append(Gate(qubits, "named", name))
        elif name in _TWO:
            out.gates.append(Gate(qubits, "named", _TWO[name]))
    return out


def load(path):
    """qsim text file -> ir.Circuit."""
    with open(path) as f:
        return loads(f.read())
