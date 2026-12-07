"""ir.Program -> .qplan v1 (format: runtime/staged/qplan.h), from the specialised Stage.ops."""
import struct

import numpy as np

import ppasses
from ir import Stage

MAGIC = b"QPLN"
VERSION = 1
ATOL = 1e-12
SKIP, SCALAR, DIAG, DENSE = range(4)


def _block(blk):
    """One window block (None = identity) -> its bytes: u8 kind + c16 data."""
    if blk is None:
        return struct.pack("<B", SKIP)
    d = np.diag(blk)
    if np.all(np.abs(blk - np.diag(d)) <= ATOL):
        # Do not erase a small relative phase by encoding it as a scalar block.
        if np.array_equal(d, np.full_like(d, d[0])):  # c*I, also every 1x1 (kw = 0) block
            return struct.pack("<B", SCALAR) + np.asarray(d[:1], dtype="<c16").tobytes()
        return struct.pack("<B", DIAG) + np.ascontiguousarray(d, dtype="<c16").tobytes()
    return struct.pack("<B", DENSE) + np.ascontiguousarray(blk, dtype="<c16").tobytes()


def _op(op):
    kw, kc = len(op.window), len(op.chunk)
    out = bytearray(struct.pack(f"<B{kw}IB{kc}I", kw, *op.window, kc, *op.chunk))
    for v in range(2**kc):  # block v: bit i of v = value of chunk bit op.chunk[i]
        out += _block(op.blocks[tuple((v >> i) & 1 for i in range(kc))])
    return out


def write(prog, path):
    """Write prog's staged plan as a .qplan file. Returns the number of steps written."""
    # .qplan has no global phase or layout: prog.phase is dropped, the layout stays with prog
    # (ppasses.to_logical).
    if any(isinstance(s, Stage) and s.ops is None for s in prog.steps):
        prog = ppasses.specialise(prog)
    out = bytearray(MAGIC)
    out += struct.pack("<IIII", VERSION, prog.n, prog.w, len(prog.steps))
    for s in prog.steps:
        if isinstance(s, Stage):
            out += struct.pack("<BI", 0, len(s.ops))
            for op in s.ops:
                out += _op(op)
        else:
            if len(s.swaps) != 1:
                raise ValueError(f"transition has {len(s.swaps)} swaps, .qplan takes 1 (max_swaps=1)")
            out += struct.pack("<BII", 1, *s.swaps[0])
    with open(path, "wb") as f:
        f.write(out)
    return len(prog.steps)
