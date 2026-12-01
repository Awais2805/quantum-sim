// QuEST v4.2.0 as the in-window kernel (see window.h).
//
// The caller's buffer is handed to QuEST by passing a copy of the Qureg whose cpuAmps points at
// it. Safe for this Qureg kind (CPU, multithreaded, not distributed, not GPU): the API takes Qureg
// by value; kernels read qureg.cpuAmps of that copy; no comm buffer or GPU mirror is used; QuEST
// does the same spoofing internally (core/localiser.cpp getSpoofed*). The member Qureg keeps its
// own cpuAmps, so destroyQureg frees what createCustomQureg allocated.
//
// That own array (2^w amplitudes) is never computed on, but createCustomQureg's initZeroState
// writes all of it, so it would stay resident as a fourth chunk-sized buffer next to the
// ChunkStore's three slots. The constructor hands its pages back to the OS (madvise
// MADV_DONTNEED: the mapping stays, untouched pages cost no RAM), so the runner holds three
// buffers (stsc.BUFFERS). Its pointer is not page-aligned (glibc calloc), so it cannot serve as
// an O_DIRECT slot instead.
//
// Validation is left as the caller set it (it is global QuEST state). With it on, the heap
// CompMatr/DiagMatr unitarity check runs once and is cached (core/utilities.cpp util_isUnitary).
#include "window.h"

#include "quest.h"

#include <sys/mman.h>
#include <unistd.h>

#include <cstdint>
#include <type_traits>

static_assert(std::is_same_v<qcomp, cpx>, "QuEST must be built in double precision");

enum class WinKind { SCALAR, DIAG, DENSE };

struct WinOp {
    WinKind kind;
    std::vector<int> targets;       // targets[j] = bit j of the matrix index (= QuEST's order)
    CompMatr dense{};
    DiagMatr diag{};
    cpx c = 1;
};

struct Window::Impl {
    Qureg q;
    std::vector<std::shared_ptr<WinOp>> ops;    // matrices freed in ~Window
};

Window::Window(int w) : impl_(new Impl) {
    // isDensMatr=0, useDistrib=0, useGpuAccel=0, useMultithread = as the env (it refuses 1 when
    // OMP_NUM_THREADS=1 makes the env single-threaded)
    impl_->q = createCustomQureg(w, 0, 0, 0, getQuESTEnv().isMultithreaded);
    // release the unused array's whole pages (see top of file)
    uintptr_t page = uintptr_t(sysconf(_SC_PAGESIZE));
    uintptr_t lo = (uintptr_t(impl_->q.cpuAmps) + page - 1) & ~(page - 1);
    uintptr_t hi = uintptr_t(impl_->q.cpuAmps + impl_->q.numAmps) & ~(page - 1);
    if (hi > lo) madvise(reinterpret_cast<void*>(lo), hi - lo, MADV_DONTNEED);
}

Window::~Window() {
    for (auto& op : impl_->ops) {
        if (op->kind == WinKind::DENSE) destroyCompMatr(op->dense);
        if (op->kind == WinKind::DIAG) destroyDiagMatr(op->diag);
    }
    destroyQureg(impl_->q);
}

std::shared_ptr<WinOp> Window::dense(const std::vector<int>& qubits, const std::vector<cpx>& m) {
    int k = (int) qubits.size();
    size_t dim = size_t(1) << k;
    auto op = std::make_shared<WinOp>();
    op->kind = WinKind::DENSE;
    op->targets = qubits;
    op->dense = createCompMatr(k);
    std::vector<qcomp*> rows(dim);
    for (size_t r = 0; r < dim; r++) rows[r] = const_cast<qcomp*>(&m[r * dim]);  // QuEST only reads
    setCompMatr(op->dense, rows.data());
    impl_->ops.push_back(op);
    return op;
}

std::shared_ptr<WinOp> Window::diag(const std::vector<int>& qubits, const std::vector<cpx>& d) {
    auto op = std::make_shared<WinOp>();
    op->kind = WinKind::DIAG;
    op->targets = qubits;
    op->diag = createDiagMatr((int) qubits.size());
    setDiagMatr(op->diag, const_cast<qcomp*>(d.data()));                          // QuEST only reads
    impl_->ops.push_back(op);
    return op;
}

std::shared_ptr<WinOp> Window::scalar(cpx c) {
    auto op = std::make_shared<WinOp>();
    op->kind = WinKind::SCALAR;
    op->c = c;
    return op;
}

void Window::apply(const WinOp& op, cpx* amps) {
    if (op.kind == WinKind::SCALAR) {
        long long n = impl_->q.numAmps;
        #pragma omp parallel for
        for (long long i = 0; i < n; i++) amps[i] *= op.c;
        return;
    }
    Qureg q = impl_->q;             // by-value copy aimed at the caller's buffer
    q.cpuAmps = amps;
    int* t = const_cast<int*>(op.targets.data());                                 // QuEST only reads
    int k = (int) op.targets.size();
    if (op.kind == WinKind::DENSE) applyCompMatr(q, t, k, op.dense);
    else applyDiagMatr(q, t, k, op.diag);
}
