"""F3: .qops v1 file (written by qops.write_qops or the QuEST API recorder) -> ir.Circuit.

Decodes the bytes directly into Gates (no Qiskit), same layout as qops.read_qops. Opcodes map to
ir.GATES names (PHASE -> "p", the rest lower-cased), DENSE -> "dense", DIAG -> "diag".
.qops has no measurements or global phase: meta = {"source": "qops", "final_measure": []}.
"""
import struct

import numpy as np

from ir import Circuit, Gate
from qops import MAGIC, VERSION, Op


def load(path):
    data = open(path, "rb").read()
    if data[:4] != MAGIC:
        raise ValueError(f"{path}: bad magic {data[:4]!r}")
    version, n, num_ops = struct.unpack_from("<III", data, 4)
    if version != VERSION:
        raise ValueError(f"{path}: version {version}, expected {VERSION}")
    pos = 16
    out = Circuit(n, meta={"source": "qops", "final_measure": []})
    for _ in range(num_ops):
        code, k = struct.unpack_from("<BB", data, pos); pos += 2
        qubits = struct.unpack_from(f"<{k}I", data, pos); pos += 4 * k
        (npar,) = struct.unpack_from("<B", data, pos); pos += 1
        params = struct.unpack_from(f"<{npar}d", data, pos); pos += 8 * npar
        code = Op(code)
        if code == Op.DENSE:
            m = np.frombuffer(data, "<c16", 4**k, pos).reshape(2**k, 2**k).copy(); pos += 16 * 4**k
            out.gates.append(Gate(qubits, "dense", data=m))
        elif code == Op.DIAG:
            d = np.frombuffer(data, "<c16", 2**k, pos).copy(); pos += 16 * 2**k
            out.gates.append(Gate(qubits, "diag", data=d))
        else:
            name = "p" if code == Op.PHASE else code.name.lower()
            out.gates.append(Gate(qubits, "named", name, params))
    if pos != len(data):
        raise ValueError(f"{path}: {len(data) - pos} trailing bytes")
    if any(q >= n for g in out.gates for q in g.qubits):
        raise ValueError(f"{path}: qubit index out of range for n = {n}")
    return out
