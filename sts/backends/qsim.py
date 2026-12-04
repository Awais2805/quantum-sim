"""ir.Circuit -> qsim text: first line n, then `time name qubits params` per gate, time = gate index.

Only named gates with an exact qsim counterpart are emitted: h, t, x, y, z, s, sx (x_1_2), rx, ry,
rz, cz, cx (cnot <control> <target>), swap (sw) and cp. qsim's cp has the opposite sign, so
cp(l) is written as `cp -l`. Global phase is dropped. Conventions checked against qsim v0.22.0.
"""
_NAMES = {"h": "h", "t": "t", "x": "x", "y": "y", "z": "z", "s": "s", "sx": "x_1_2", "rx": "rx",
          "ry": "ry", "rz": "rz", "cz": "cz", "cx": "cnot", "swap": "sw", "cp": "cp"}


def to_qsim(circ):
    lines = [str(circ.n)]
    for i, g in enumerate(circ.gates):
        if g.kind != "named" or g.name not in _NAMES:
            raise ValueError(f"gate '{g.name or g.kind}' on {g.qubits} has no qsim mapping")
        params = [-p for p in g.params] if g.name == "cp" else g.params
        lines.append(" ".join([str(i), _NAMES[g.name], *map(str, g.qubits), *map(repr, params)]))
    return "\n".join(lines) + "\n"
