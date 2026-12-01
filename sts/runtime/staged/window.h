// QuEST as the in-window kernel: ops on one 2^w-amplitude chunk held in a caller's buffer.
// Uses stock QuEST v4 (QuEST/ is not edited). The caller runs initQuESTEnv / finalizeQuESTEnv.
#pragma once
#include <complex>
#include <memory>
#include <vector>

using cpx = std::complex<double>;

struct WinOp;                       // a prepared op: QuEST matrix + targets, or a scalar

class Window {
public:
    explicit Window(int w);
    ~Window();

    // Prepare once (at plan load); m is 2^k x 2^k row-major, d is 2^k, qubits[j] = bit j of the
    // matrix index (Qiskit convention), all qubits < w.
    std::shared_ptr<WinOp> dense(const std::vector<int>& qubits, const std::vector<cpx>& m);
    std::shared_ptr<WinOp> diag(const std::vector<int>& qubits, const std::vector<cpx>& d);
    std::shared_ptr<WinOp> scalar(cpx c);

    // Apply op to the 2^w amplitudes at amps, in place.
    void apply(const WinOp& op, cpx* amps);

private:
    struct Impl;                    // the Qureg and the ops made here (keeps quest.h out of this header)
    std::unique_ptr<Impl> impl_;
};
