// QuEST API recorder: link an unmodified QuEST v4.2.0 program against this library
// instead of libQuEST. Each supported gate call appends one .qops v1 op; nothing is
// simulated. The file is written to $QOPS_OUT at destroyQureg / finalizeQuESTEnv / exit.
//
// Byte layout and opcodes are exactly qops.write_qops (sts/qops.py). quest_runner.cpp
// passes .qops qubits to QuEST unchanged (qubits[j] -> j-th QuEST target/control
// argument), so the recorder stores QuEST's arguments unchanged: CX/CY/CZ/CRx = [control,
// target], CP = [target1, target2], DENSE/DIAG = targets in QuEST order (targets[0] is
// the least significant bit of the matrix index, as in Qiskit).
//
// Any QuEST function not defined here is a link error. One Qureg per program.

#include "quest.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static_assert(sizeof(qcomp) == 16 && sizeof(qreal) == 8, ".qops stores f64 / c16: build QuEST with FLOAT_PRECISION=2");

namespace {

enum Opcode : uint8_t {
    OP_H = 0, OP_X, OP_Y, OP_Z, OP_S, OP_T, OP_PHASE, OP_RX, OP_RY, OP_RZ,
    OP_CX, OP_CY, OP_CZ, OP_CRX, OP_CRY, OP_CRZ, OP_CP, OP_SWAP, OP_DENSE, OP_DIAG,
};

bool envInit = false;
bool quregMade = false;   // ever created (only one Qureg per program)
bool quregLive = false;
bool written = false;
int numQubits = 0;
uint32_t numOps = 0;
std::vector<uint8_t> body;  // encoded ops, after the 16-byte header

[[noreturn]] void fail(const char* func, const char* msg) {
    std::fprintf(stderr, "quest-recorder: %s: %s\n", func, msg);
    std::fflush(nullptr);
    std::_Exit(1);  // no atexit handlers: a failed run writes no file
}

void put(const void* p, size_t bytes) {
    auto* b = static_cast<const uint8_t*>(p);
    body.insert(body.end(), b, b + bytes);
}

void checkQureg(Qureg q, const char* func) {
    if (!quregLive || q.numQubits != numQubits) fail(func, "Qureg is not the live recorded Qureg");
}

// one op: u8 opcode | u8 k | k x u32 qubits | u8 nparams | nparams x f64 | payload
void record(const char* func, Qureg q, uint8_t op, std::vector<int> qubits,
            std::vector<double> params = {}, const qcomp* payload = nullptr, size_t payloadLen = 0) {
    checkQureg(q, func);
    for (size_t i = 0; i < qubits.size(); i++) {
        if (qubits[i] < 0 || qubits[i] >= numQubits) fail(func, "qubit index out of range");
        for (size_t j = 0; j < i; j++)
            if (qubits[i] == qubits[j]) fail(func, "repeated qubit index");
    }
    uint8_t k = (uint8_t) qubits.size(), np = (uint8_t) params.size();
    put(&op, 1);
    put(&k, 1);
    for (int t : qubits) { uint32_t u = (uint32_t) t; put(&u, 4); }
    put(&np, 1);
    put(params.data(), 8 * params.size());
    put(payload, sizeof(qcomp) * payloadLen);  // std::complex<double> is (re, im) f64
    numOps++;
}

void writeFile(const char* func) {
    if (written || !quregMade) return;
    written = true;
    const char* path = std::getenv("QOPS_OUT");
    if (!path || !*path) fail(func, "QOPS_OUT is not set");
    FILE* f = std::fopen(path, "wb");
    if (!f) fail(func, "cannot open $QOPS_OUT for writing");
    uint32_t hdr[3] = {1, (uint32_t) numQubits, numOps};
    bool ok = std::fwrite("QOPS", 1, 4, f) == 4 && std::fwrite(hdr, 4, 3, f) == 3 &&
              std::fwrite(body.data(), 1, body.size(), f) == body.size();
    if (std::fclose(f) != 0 || !ok) fail(func, "write to $QOPS_OUT failed");
}

void atExit() { writeFile("exit"); }

// heap matrices: only cpu memory, flags left null (nothing reads them here)
CompMatr newCompMatr(int k, const char* func) {
    if (k < 1 || k > 16) fail(func, "numQubits must be in 1..16");
    CompMatr m{};
    m.numQubits = k;
    m.numRows = qindex(1) << k;
    m.cpuElemsFlat = new qcomp[m.numRows * m.numRows]();
    m.cpuElems = new qcomp*[m.numRows];
    for (qindex r = 0; r < m.numRows; r++) m.cpuElems[r] = m.cpuElemsFlat + r * m.numRows;
    return m;
}

DiagMatr newDiagMatr(int k, const char* func) {
    if (k < 1 || k > 30) fail(func, "numQubits must be in 1..30");
    DiagMatr m{};
    m.numQubits = k;
    m.numElems = qindex(1) << k;
    m.cpuElems = new qcomp[m.numElems]();
    return m;
}

}  // namespace

// The extern "C" block makes a signature that differs from the header a compile error.
extern "C" {

// declared by the headers only for C (matrices.h, wrappers.h); copied here with the same signatures
void _validateParamsToSetCompMatrFromArr(CompMatr matr);
void _validateParamsToSetInlineCompMatr(CompMatr matr, int numQb);
void _validateParamsToSetInlineDiagMatr(DiagMatr matr, int numQb);
void _validateParamsToCreateInlineCompMatr(int numQb);
void _validateParamsToCreateInlineDiagMatr(int numQb);
void _wrap_calcInnerProduct(Qureg bra, Qureg ket, qcomp* out);
void _wrap_calcExpecNonHermitianPauliStrSum(qcomp*, Qureg, PauliStrSum);
void _wrap_calcExpecNonHermitianFullStateDiagMatr(qcomp*, Qureg, FullStateDiagMatr);
void _wrap_calcExpecNonHermitianFullStateDiagMatrPower(qcomp*, Qureg, FullStateDiagMatr, qcomp);
void _wrap_getQuregAmp(qcomp* out, Qureg qureg, qindex index);
void _wrap_getDensityQuregAmp(qcomp* out, Qureg qureg, qindex row, qindex column);

// ---------------------------------------------------------------- environment / qureg

void initQuESTEnv() {
    if (envInit) fail(__func__, "environment already initialised");
    const char* out = std::getenv("QOPS_OUT");
    if (!out || !*out) fail(__func__, "set QOPS_OUT to the .qops output path");
    envInit = true;
    std::atexit(atExit);
}

void finalizeQuESTEnv() {
    if (!envInit) fail(__func__, "environment not initialised");
    writeFile(__func__);
    envInit = false;
}

Qureg createQureg(int n) {
    if (!envInit) fail(__func__, "call initQuESTEnv() first");
    if (quregMade) fail(__func__, "the recorder supports one Qureg per program");
    if (n < 1) fail(__func__, "numQubits must be >= 1");
    quregMade = quregLive = true;
    numQubits = n;
    Qureg q{};  // no amplitudes: cpuAmps stays null, so the state cannot be read
    q.numNodes = 1;
    q.numQubits = n;
    q.numAmps = q.numAmpsPerNode = qindex(1) << n;
    q.logNumAmps = q.logNumAmpsPerNode = n;
    return q;
}

Qureg createCustomQureg(int n, int isDensMatr, int, int, int) {
    if (isDensMatr) fail(__func__, "density matrices are not supported");
    return createQureg(n);
}

void destroyQureg(Qureg q) {
    checkQureg(q, __func__);
    writeFile(__func__);
    quregLive = false;
}

// the recorded circuit is applied to |0...0>; re-initialising after a gate cannot be encoded
void initZeroState(Qureg q) {
    checkQureg(q, __func__);
    if (numOps) fail(__func__, "re-initialising after gates cannot be recorded");
}

// |+...+> = H on every qubit of |0...0>
void initPlusState(Qureg q) {
    checkQureg(q, __func__);
    if (numOps) fail(__func__, "re-initialising after gates cannot be recorded");
    for (int t = 0; t < numQubits; t++) record(__func__, q, OP_H, {t});
}

// ---------------------------------------------------------------- named gates

void applyHadamard(Qureg q, int t) { record(__func__, q, OP_H, {t}); }
void applyPauliX(Qureg q, int t) { record(__func__, q, OP_X, {t}); }
void applyPauliY(Qureg q, int t) { record(__func__, q, OP_Y, {t}); }
void applyPauliZ(Qureg q, int t) { record(__func__, q, OP_Z, {t}); }
void applyS(Qureg q, int t) { record(__func__, q, OP_S, {t}); }
void applyT(Qureg q, int t) { record(__func__, q, OP_T, {t}); }
void applyPhaseShift(Qureg q, int t, qreal a) { record(__func__, q, OP_PHASE, {t}, {a}); }
void applyRotateX(Qureg q, int t, qreal a) { record(__func__, q, OP_RX, {t}, {a}); }
void applyRotateY(Qureg q, int t, qreal a) { record(__func__, q, OP_RY, {t}, {a}); }
void applyRotateZ(Qureg q, int t, qreal a) { record(__func__, q, OP_RZ, {t}, {a}); }
void applyControlledPauliX(Qureg q, int c, int t) { record(__func__, q, OP_CX, {c, t}); }
void applyControlledPauliY(Qureg q, int c, int t) { record(__func__, q, OP_CY, {c, t}); }
void applyControlledPauliZ(Qureg q, int c, int t) { record(__func__, q, OP_CZ, {c, t}); }
void applyControlledRotateX(Qureg q, int c, int t, qreal a) { record(__func__, q, OP_CRX, {c, t}, {a}); }
void applyControlledRotateY(Qureg q, int c, int t, qreal a) { record(__func__, q, OP_CRY, {c, t}, {a}); }
void applyControlledRotateZ(Qureg q, int c, int t, qreal a) { record(__func__, q, OP_CRZ, {c, t}, {a}); }
void applyTwoQubitPhaseShift(Qureg q, int t1, int t2, qreal a) { record(__func__, q, OP_CP, {t1, t2}, {a}); }
void applySwap(Qureg q, int q1, int q2) { record(__func__, q, OP_SWAP, {q1, q2}); }

// ---------------------------------------------------------------- matrices -> DENSE / DIAG

void applyCompMatr1(Qureg q, int t, CompMatr1 m) { record(__func__, q, OP_DENSE, {t}, {}, &m.elems[0][0], 4); }
void applyCompMatr2(Qureg q, int t1, int t2, CompMatr2 m) { record(__func__, q, OP_DENSE, {t1, t2}, {}, &m.elems[0][0], 16); }
void applyCompMatr(Qureg q, int* targets, int numTargets, CompMatr m) {
    if (!targets || numTargets != m.numQubits || !m.cpuElemsFlat) fail(__func__, "targets do not match the matrix size");
    record(__func__, q, OP_DENSE, std::vector<int>(targets, targets + numTargets), {}, m.cpuElemsFlat, size_t(m.numRows * m.numRows));
}

void applyDiagMatr1(Qureg q, int t, DiagMatr1 m) { record(__func__, q, OP_DIAG, {t}, {}, m.elems, 2); }
void applyDiagMatr2(Qureg q, int t1, int t2, DiagMatr2 m) { record(__func__, q, OP_DIAG, {t1, t2}, {}, m.elems, 4); }
void applyDiagMatr(Qureg q, int* targets, int numTargets, DiagMatr m) {
    if (!targets || numTargets != m.numQubits || !m.cpuElems) fail(__func__, "targets do not match the matrix size");
    record(__func__, q, OP_DIAG, std::vector<int>(targets, targets + numTargets), {}, m.cpuElems, size_t(m.numElems));
}

CompMatr createCompMatr(int k) { return newCompMatr(k, __func__); }
DiagMatr createDiagMatr(int k) { return newDiagMatr(k, __func__); }
void destroyCompMatr(CompMatr m) { delete[] m.cpuElems; delete[] m.cpuElemsFlat; }
void destroyDiagMatr(DiagMatr m) { delete[] m.cpuElems; }
void syncCompMatr(CompMatr) {}  // cpu memory is the only copy
void syncDiagMatr(DiagMatr) {}

void setCompMatr(CompMatr m, qcomp** vals) {
    if (!vals || !m.cpuElems) fail(__func__, "null matrix or values");
    for (qindex r = 0; r < m.numRows; r++)
        if (!vals[r]) fail(__func__, "null row pointer");
        else std::memcpy(m.cpuElems[r], vals[r], sizeof(qcomp) * m.numRows);
}

void setDiagMatr(DiagMatr m, qcomp* vals) {
    if (!vals || !m.cpuElems) fail(__func__, "null matrix or values");
    std::memcpy(m.cpuElems, vals, sizeof(qcomp) * m.numElems);
}

// private validators called by the header's static-inline C helpers (getCompMatr1,
// setCompMatr from a 2D array, setInline*/createInline* macros)
void _validateNewNestedElemsPtrNotNull(qcomp** ptrs, int numQubits, const char* caller) {
    if (!ptrs) fail(caller, "null matrix pointer");
    for (int r = 0; r < (1 << numQubits); r++)
        if (!ptrs[r]) fail(caller, "null row pointer");
}
void _validateNewElemsPtrNotNull(qcomp* ptr, const char* caller) {
    if (!ptr) fail(caller, "null pointer");
}
void _validateParamsToSetCompMatrFromArr(CompMatr m) {
    if (!m.cpuElems) fail("setCompMatr", "matrix not created");
}
void _validateParamsToSetInlineCompMatr(CompMatr m, int k) {
    if (!m.cpuElems || m.numQubits != k) fail("setInlineCompMatr", "numQb does not match the matrix");
}
void _validateParamsToSetInlineDiagMatr(DiagMatr m, int k) {
    if (!m.cpuElems || m.numQubits != k) fail("setInlineDiagMatr", "numQb does not match the matrix");
}
void _validateParamsToCreateInlineCompMatr(int) {}
void _validateParamsToCreateInlineDiagMatr(int) {}

// wrappers.h defines calcInnerProduct, getQuregAmp, ... in every C file that includes
// quest.h, and they call these. They need the state, so they stop the program when called.
void _wrap_calcInnerProduct(Qureg, Qureg, qcomp*) { fail("calcInnerProduct", "needs the state: not supported by the recorder"); }
void _wrap_calcExpecNonHermitianPauliStrSum(qcomp*, Qureg, PauliStrSum) { fail("calcExpecNonHermitianPauliStrSum", "needs the state: not supported by the recorder"); }
void _wrap_calcExpecNonHermitianFullStateDiagMatr(qcomp*, Qureg, FullStateDiagMatr) { fail("calcExpecNonHermitianFullStateDiagMatr", "needs the state: not supported by the recorder"); }
void _wrap_calcExpecNonHermitianFullStateDiagMatrPower(qcomp*, Qureg, FullStateDiagMatr, qcomp) { fail("calcExpecNonHermitianFullStateDiagMatrPower", "needs the state: not supported by the recorder"); }
void _wrap_getQuregAmp(qcomp*, Qureg, qindex) { fail("getQuregAmp", "needs the state: not supported by the recorder"); }
void _wrap_getDensityQuregAmp(qcomp*, Qureg, qindex, qindex) { fail("getDensityQuregAmp", "needs the state: not supported by the recorder"); }

}  // extern "C"

// ---------------------------------------------------------------- C++-only overloads

void applyCompMatr(Qureg q, std::vector<int> targets, CompMatr m) { applyCompMatr(q, targets.data(), (int) targets.size(), m); }
void applyDiagMatr(Qureg q, std::vector<int> targets, DiagMatr m) { applyDiagMatr(q, targets.data(), (int) targets.size(), m); }

static void checkDims(size_t rows, const std::vector<std::vector<qcomp>>& in, const char* func) {
    if (in.size() != rows) fail(func, "wrong number of rows");
    for (auto& r : in) if (r.size() != rows) fail(func, "wrong number of columns");
}

CompMatr1 getCompMatr1(std::vector<std::vector<qcomp>> in) {
    checkDims(2, in, __func__);
    CompMatr1 m{1, 2, {}};
    for (int r = 0; r < 2; r++) for (int c = 0; c < 2; c++) m.elems[r][c] = in[r][c];
    return m;
}
CompMatr2 getCompMatr2(std::vector<std::vector<qcomp>> in) {
    checkDims(4, in, __func__);
    CompMatr2 m{2, 4, {}};
    for (int r = 0; r < 4; r++) for (int c = 0; c < 4; c++) m.elems[r][c] = in[r][c];
    return m;
}
DiagMatr1 getDiagMatr1(std::vector<qcomp> in) {
    if (in.size() != 2) fail(__func__, "expected 2 elements");
    return DiagMatr1{1, 2, {in[0], in[1]}};
}
DiagMatr2 getDiagMatr2(std::vector<qcomp> in) {
    if (in.size() != 4) fail(__func__, "expected 4 elements");
    return DiagMatr2{2, 4, {in[0], in[1], in[2], in[3]}};
}

void setCompMatr(CompMatr m, std::vector<std::vector<qcomp>> in) {
    checkDims(size_t(m.numRows), in, __func__);
    for (qindex r = 0; r < m.numRows; r++) std::memcpy(m.cpuElems[r], in[r].data(), sizeof(qcomp) * m.numRows);
}
void setDiagMatr(DiagMatr m, std::vector<qcomp> in) {
    if (in.size() != size_t(m.numElems)) fail(__func__, "wrong number of elements");
    std::memcpy(m.cpuElems, in.data(), sizeof(qcomp) * m.numElems);
}
void setInlineCompMatr(CompMatr m, int k, std::vector<std::vector<qcomp>> in) {
    if (m.numQubits != k) fail(__func__, "numQb does not match the matrix");
    setCompMatr(m, in);
}
void setInlineDiagMatr(DiagMatr m, int k, std::vector<qcomp> in) {
    if (m.numQubits != k) fail(__func__, "numQb does not match the matrix");
    setDiagMatr(m, in);
}
CompMatr createInlineCompMatr(int k, std::vector<std::vector<qcomp>> in) {
    CompMatr m = newCompMatr(k, __func__);
    setCompMatr(m, in);
    return m;
}
DiagMatr createInlineDiagMatr(int k, std::vector<qcomp> in) {
    DiagMatr m = newDiagMatr(k, __func__);
    setDiagMatr(m, in);
    return m;
}
