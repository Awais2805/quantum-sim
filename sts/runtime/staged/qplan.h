// .qplan v1: the compiler's staged plan (ir.Program after P6), read by staged_runner.
// Written by sts/backends/qplan.py. All integers little-endian.
//
//   "QPLN" | u32 version=1 | u32 n | u32 w | u32 num_steps
//   step:  u8 type
//     type 1 TRANSITION: u32 a | u32 b            one swap of window bit a (< w) with chunk
//                                                 bit b (>= w); the compiler emits one swap
//                                                 per transition (lpasses.stage max_swaps=1)
//     type 0 STAGE:      u32 num_ops, then per op:
//       u8 kw | kw x u32 window bits | u8 kc | kc x u32 chunk bits
//       2^kc blocks; block v applies to the chunks whose chunk-bit values are v
//       (bit i of v = bit (chunk_bits[i] - w) of the chunk index). Per block:
//         u8 kind: 0 SKIP (identity) | 1 SCALAR: 1 x c16 | 2 DIAG: 2^kw x c16
//                | 3 DENSE: 4^kw x c16 row-major
//       c16 = (f64 re, f64 im). Matrix convention (Qiskit): window_bits[j] is bit j of the
//       matrix index. SCALAR multiplies the whole chunk (kw is 0 or the block is c*I).
//
// The store file holds 2^n c16 amplitudes in physical order; chunk c is amplitudes
// [c * 2^w, (c + 1) * 2^w). The layout (logical -> physical) is not in the file: the compiler
// keeps it and undoes it when reading results (ppasses.to_logical).
#pragma once
#include <complex>
#include <cstdint>
#include <string>
#include <vector>

using cpx = std::complex<double>;

enum BlockKind : uint8_t { SKIP = 0, SCALAR = 1, DIAG = 2, DENSE = 3 };

struct Block {
    BlockKind kind = SKIP;
    std::vector<cpx> data;          // SCALAR: 1, DIAG: 2^kw, DENSE: 4^kw
};

struct StageOp {
    std::vector<int> window;        // window bits (< w), operand order
    std::vector<int> chunk;         // chunk bits (>= w)
    std::vector<Block> blocks;      // 2^chunk.size()
};

struct Step {
    bool transition = false;
    int a = 0, b = 0;               // transition: window bit a <-> chunk bit b
    std::vector<StageOp> ops;       // stage
};

struct Plan {
    int n = 0, w = 0;
    std::vector<Step> steps;
};

Plan read_qplan(const std::string& path);   // throws std::runtime_error on a malformed file
