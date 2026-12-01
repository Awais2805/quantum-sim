"""F2: OpenQASM 2.0 front end.

Parsed by qiskit.qasm2 with LEGACY_CUSTOM_INSTRUCTIONS: the default qelib1.inc lacks cp, swap,
p, u and sx, which Qiskit's own qasm2.dumps emits. Then lowered by frontends.qiskit.from_qiskit.
OpenQASM 3 is not supported (qasm3.loads needs qiskit_qasm3_import, which is not installed).
"""
import re

from qiskit import qasm2

from .qiskit import from_qiskit

_QASM3 = re.compile(r"^\s*OPENQASM\s+3", re.M)


def _check_version(text, where):
    if _QASM3.search(text):
        raise ValueError(f"{where}: OpenQASM 3 is not supported (only OpenQASM 2.0)")


def _lower(qc):
    out = from_qiskit(qc)
    out.meta["source"] = "qasm2"
    return out


def loads(text):
    """OpenQASM 2.0 source -> ir.Circuit; see frontends.qiskit."""
    _check_version(text, "<string>")
    return _lower(qasm2.loads(text, custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS))


def load(path):
    """OpenQASM 2.0 file -> ir.Circuit."""
    with open(path) as f:
        _check_version(f.read(), path)
    return _lower(qasm2.load(path, custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS))
