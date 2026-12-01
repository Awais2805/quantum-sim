"""ir.Circuit -> OpenQASM 2.0 text. QASM 2 has no global phase, so it is lost."""
from qiskit import qasm2

from .qiskit import to_qiskit


def to_qasm2(circ):
    return qasm2.dumps(to_qiskit(circ))
