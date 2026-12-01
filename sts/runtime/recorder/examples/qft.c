// QFT on n qubits written against the QuEST v4.2.0 C API. Same gate sequence as
// Qiskit's synth_qft_full(n) (circuits.build("qft", n)): h, cp, then the reversing swaps.
// Usage: qft [n]   (default 4)

#include "quest.h"

#include <math.h>
#include <stdlib.h>

static void qft(Qureg qureg, int n) {
    for (int j = n - 1; j >= 0; j--) {
        applyHadamard(qureg, j);
        for (int k = j - 1; k >= 0; k--)
            applyTwoQubitPhaseShift(qureg, j, k, M_PI / (1 << (j - k)));
    }
    for (int i = 0; i < n / 2; i++)
        applySwap(qureg, i, n - 1 - i);
}

int main(int argc, char** argv) {
    int n = argc > 1 ? atoi(argv[1]) : 4;
    initQuESTEnv();
    Qureg qureg = createQureg(n);
    initZeroState(qureg);
    qft(qureg, n);
    destroyQureg(qureg);
    finalizeQuESTEnv();
    return 0;
}
