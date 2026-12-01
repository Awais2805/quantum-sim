"""ir.Circuit -> qsim text: first line n, then `time name qubits` per gate, time = gate index.

Only h, t, x, y, z, s, cz and cx (-> cnot <control> <target>) are emitted. Global phase is
dropped. UNVERIFIED (E-F5): qsim qubit k is taken to be Qiskit qubit k, as in frontends.qsim;
qsim's bit order and gate conventions have not been checked against qsim itself.
"""
_NAMES = {"h": "h", "t": "t", "x": "x", "y": "y", "z": "z", "s": "s", "cz": "cz", "cx": "cnot"}


def to_qsim(circ):
    lines = [str(circ.n)]
    for i, g in enumerate(circ.gates):
        if g.kind != "named" or g.name not in _NAMES:
            raise ValueError(f"gate '{g.name or g.kind}' on {g.qubits} has no qsim mapping")
        lines.append(" ".join([str(i), _NAMES[g.name], *map(str, g.qubits)]))
    return "\n".join(lines) + "\n"
