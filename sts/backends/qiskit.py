"""ir.Circuit -> Qiskit QuantumCircuit."""
import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit.library import UnitaryGate


def to_qiskit(circ):
    """named -> the QuantumCircuit method of that name; dense -> UnitaryGate; diag ->
    UnitaryGate(diag(v)) (qops.encode turns that back into DIAG). Ignores wire (see emit)."""
    qc = QuantumCircuit(circ.n, global_phase=circ.phase)
    for g in circ.gates:
        if g.kind == "named":
            getattr(qc, g.name)(*g.params, *g.qubits)
        else:
            qc.append(UnitaryGate(g.data if g.kind == "dense" else np.diag(g.data)), g.qubits)
    return qc
