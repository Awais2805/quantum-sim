"""P2: per-operand role of every op, from its matrix alone (no names).

Matrix convention (Qiskit): a k-qubit op is a 2^k x 2^k matrix m; operand j is bit j of the
row/column index. "Entry (r, c) flips bit j" means m[r, c] is non-zero (|m| > planner.ATOL)
and bit j of r != bit j of c. For operand j exactly one role holds, tested in this order:

    "antidiag"  EVERY non-zero entry flips bit j. The op maps bit-j value v -> 1-v for every
                amplitude; on a chunk bit that is a chunk rename plus per-entry phases, no data
                move (Atlas "insular" anti-diagonal, Def. 2). E.g. X, Y.
    "flip"      SOME but not every non-zero entry flips bit j (planner.flipped_operands minus
                the antidiag operands). E.g. H, the target of CX, both operands of SWAP.
    "control"   no entry flips bit j, and the sub-matrix with bit j = 0 in both row and column
                is the identity (control-on-1), or the bit j = 1 sub-matrix is (control-on-0).
                On a chunk bit, half of the chunks are untouched by the op. E.g. both qubits
                of CZ/CP, the control of CX, and also 1-qubit P/Z/S/T (their bit-0 block is [1]).
    "diag"      no entry flips bit j and it is not a control. E.g. RZ, RZZ.

Roles are per operand of the whole matrix, never conditioned on other operands' values, so the
target of CX is "flip" (the control-0 half does not flip it), not "antidiag".

    qubit_roles(m) -> list[str]                    role of each operand j
    classify(qc)   -> list[(name, qubits, roles)]  skips barrier/id, rejects measure/reset
    count(qc)      -> dict                         totals (ops, per-role counts, ...)
"""
from collections import Counter

import numpy as np
from qiskit.quantum_info import Operator

from planner import ATOL, flipped_operands

ROLES = ("flip", "antidiag", "control", "diag")
SKIP = {"barrier", "id"}


def qubit_roles(m):
    """Role of each operand of the 2^k x 2^k matrix m (see module docstring)."""
    m = np.asarray(m)
    k = int(np.log2(m.shape[0]))
    assert m.shape == (2 ** k, 2 ** k), m.shape
    rows, cols = np.nonzero(np.abs(m) > ATOL)
    flips = flipped_operands(m)
    idx = np.arange(2 ** k)
    roles = []
    for j in range(k):
        if j in flips:
            every = bool(np.all(((rows ^ cols) >> j) & 1))
            roles.append("antidiag" if every else "flip")
            continue
        is_ctrl = False
        for v in (0, 1):  # bit j = 0 block identity -> control-on-1; = 1 -> control-on-0
            sel = idx[((idx >> j) & 1) == v]
            blk = m[np.ix_(sel, sel)]
            if np.allclose(blk, np.eye(len(sel)), atol=ATOL, rtol=0):
                is_ctrl = True
        roles.append("control" if is_ctrl else "diag")
    return roles


def classify(qc):
    """[(name, qubits, roles)] for every op of qc, in circuit order."""
    out = []
    for inst in qc.data:
        name = inst.operation.name
        if name in SKIP:
            continue
        if name in ("measure", "reset"):
            raise ValueError(f"cannot classify non-unitary op {name!r}")
        q = [qc.find_bit(b).index for b in inst.qubits]
        out.append((name, q, qubit_roles(Operator(inst.operation).data)))
    return out


def count(qc):
    """Totals over classify(qc): ops, role counts (one per operand), ops with >= 1 flip,
    ops whose only movers are antidiag (>= 1 antidiag, no flip), and 'u' ops."""
    c = Counter()
    for name, _, roles in classify(qc):
        c["ops"] += 1
        c.update(roles)
        c["ops_with_flip"] += "flip" in roles
        c["ops_antidiag_only"] += "antidiag" in roles and "flip" not in roles
        c["u_count"] += name == "u"
    keys = ("ops",) + ROLES + ("ops_with_flip", "ops_antidiag_only", "u_count")
    return {key: c[key] for key in keys}
