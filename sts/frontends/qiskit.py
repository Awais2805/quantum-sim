"""F1: Qiskit QuantumCircuit -> ir.Circuit (also the lowering used by the OpenQASM 2 front end).

from_qiskit(qc) -> Circuit(qc.num_qubits), flat qubit indices (find_bit), phase = global phase.
Each instruction becomes Gates:
  - name in ir.GATES: Gate(qubits, "named", name, params) (QuEST has native kernels)
  - UnitaryGate: "diag" if every off-diagonal entry is <= DIAG_ATOL, else "dense".
    Matched by class, not name: a QASM 2 gate *named* 'unitary' (what qasm2.dumps writes for a
    UnitaryGate) is a user-defined gate and follows the rules below.
  - diagonal out-of-basis gates (rzz, u1, cu1, mcphase, ...): one "diag" Gate on the same
    qubits, so no bit-flipping cx is introduced. Tested only on gates of <= MATRIX_MAX_QUBITS
    qubits: the test builds the 2^k x 2^k matrix (QFTGate(25) would need 8 PiB)
  - other out-of-basis gates: transpile(basis_gates=QUEST_BASIS, optimization_level=0), one gate
    at a time so the diagonal rule is not undone; the part's global phase is added to Circuit.phase
  - 'id' and barriers: dropped
meta = {"source": "qiskit", "final_measure": [qubit, ...]}: qubits measured at the end, in
circuit order. Final measurements are removed.

Rejected (ValueError): mid-circuit measure, reset, control flow / classical conditions, and any
other non-gate instruction.

Diagonal test: off-diagonal entries of Operator(gate) all <= DIAG_ATOL; the Gate keeps only the
diagonal. Gates with a closed-form to_matrix (rzz, u1, cu1, mcphase with <=2 controls) have exact
zeros; the tolerance is only for gates whose matrix comes from synthesis (mcphase with 3
controls: max off-diagonal 3.9e-16).
"""
import numpy as np
from qiskit import QuantumCircuit, transpile
from qiskit.circuit import ControlFlowOp, Gate as QiskitGate
from qiskit.circuit.library import UnitaryGate
from qiskit.quantum_info import Operator

from circuits import QUEST_BASIS
from ir import GATES, Circuit, Gate

DIAG_ATOL = 1e-12
MATRIX_MAX_QUBITS = 10   # 2^10 x 2^10 complex = 16 MiB


def _matrix_or_diagonal(op):
    """(matrix, diagonal) of op; diagonal is None unless op is diagonal within DIAG_ATOL."""
    m = Operator(op).data
    d = np.diagonal(m)
    return m, (d.copy() if np.abs(m - np.diag(d)).max() <= DIAG_ATOL else None)


def from_qiskit(qc):
    insts = [(inst.operation, [qc.find_bit(q).index for q in inst.qubits]) for inst in qc.data]

    # a measure is final if nothing but barriers touches its qubit afterwards
    touched_later, final = set(), set()
    for i in range(len(insts) - 1, -1, -1):
        op, qubits = insts[i]
        if op.name == "measure":
            if qubits[0] in touched_later:
                raise ValueError(f"mid-circuit measurement on qubit {qubits[0]} (instruction {i}) is not supported")
            final.add(i)
        if op.name != "barrier":
            touched_later.update(qubits)

    out = Circuit(qc.num_qubits, phase=float(qc.global_phase),
                  meta={"source": "qiskit", "final_measure": []})
    for i, (op, qubits) in enumerate(insts):
        name = op.name
        if i in final:
            out.meta["final_measure"].append(qubits[0])
        elif name in ("barrier", "id"):
            continue
        elif name == "reset":
            raise ValueError(f"reset on qubit {qubits[0]} (instruction {i}) is not supported")
        elif isinstance(op, ControlFlowOp) or getattr(op, "condition", None) is not None:
            raise ValueError(f"classically controlled '{name}' (instruction {i}) is not supported")
        elif not isinstance(op, QiskitGate):
            raise ValueError(f"non-unitary instruction '{name}' (instruction {i}) is not supported")
        elif name in GATES:
            out.gates.append(Gate(qubits, "named", name, op.params))
        else:
            small = len(qubits) <= MATRIX_MAX_QUBITS or isinstance(op, UnitaryGate)
            m, d = _matrix_or_diagonal(op) if small else (None, None)
            if d is not None:
                out.gates.append(Gate(qubits, "diag", data=d))
            elif isinstance(op, UnitaryGate):
                out.gates.append(Gate(qubits, "dense", data=m))
            else:
                part = QuantumCircuit(len(qubits))
                part.append(op, range(len(qubits)))
                part = transpile(part, basis_gates=QUEST_BASIS, optimization_level=0)
                out.phase += float(part.global_phase)
                for inst in part.data:
                    out.gates.append(Gate([qubits[part.find_bit(q).index] for q in inst.qubits],
                                          "named", inst.operation.name, inst.operation.params))
    return out
