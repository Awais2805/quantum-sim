"""Front ends: a source -> ir.Circuit (LIR).

    QuantumCircuit  Qiskit (frontends.qiskit)
    .qasm           OpenQASM 2.0 (frontends.qasm2)
    .qops           .qops v1 file, e.g. from the QuEST API recorder (frontends.qops)
    .qsim, .txt     qsim text format (frontends.qsim; bit order unverified, E-F5)
"""
from pathlib import Path

from qiskit import QuantumCircuit

from . import qasm2, qops, qsim
from .qiskit import from_qiskit

_LOADERS = {"qiskit": from_qiskit, "qasm2": qasm2.load, "qops": qops.load, "qsim": qsim.load}
_EXT = {".qasm": "qasm2", ".qops": "qops", ".qsim": "qsim", ".txt": "qsim"}


def load(src, fmt=None):
    """src: QuantumCircuit or path. fmt ('qiskit', 'qasm2', 'qops', 'qsim') overrides detection."""
    if fmt is None:
        if isinstance(src, QuantumCircuit):
            fmt = "qiskit"
        elif (fmt := _EXT.get(Path(src).suffix.lower())) is None:
            raise ValueError(f"{src}: unknown extension (expected .qasm, .qops, .qsim or .txt)")
    if fmt not in _LOADERS:
        raise ValueError(f"unknown format {fmt!r}, expected one of {list(_LOADERS)}")
    return _LOADERS[fmt](src)
