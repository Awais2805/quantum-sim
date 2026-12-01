"""ir.Circuit -> .qops v1, straight from the Gates (same name mapping as qops.encode)."""
import qops
from qops import Op


def _op(g):
    """One Gate -> (opcode, qubits, params, matrix-or-None), as qops.encode maps that name."""
    if g.kind == "dense":
        return Op.DENSE, g.qubits, [], g.data
    if g.kind == "diag":
        return Op.DIAG, g.qubits, [], g.data
    if g.name in qops._NATIVE:
        return qops._NATIVE[g.name][0], g.qubits, list(g.params), None
    if g.name in qops._FIXED_PHASE:
        return Op.PHASE, g.qubits, [qops._FIXED_PHASE[g.name]], None
    if g.name in qops._AS_DENSE:
        return Op.DENSE, g.qubits, [], g.matrix()
    raise ValueError(f"gate '{g.name}' has no .qops mapping")


def write(circ, path):
    """Write circ as a .qops file. Returns the number of ops written."""
    # .qops has no global phase field: circ.phase is dropped.
    return qops.pack(circ.n, [_op(g) for g in circ.gates], path)
