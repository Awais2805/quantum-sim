// staged_runner: execute a .qplan (staged plan, format in qplan.h) on a statevector file,
// one chunk of 2^w amplitudes in memory at a time, and time it.
//
// Usage: staged_runner --store PATH --init zero|plus|keep plan.qplan
//   zero/plus: create PATH (2^n * 16 bytes) and fill it with |0..0> / |+..+> (not timed).
//   keep:      use PATH as is (e.g. the compiler's verify wrote an initial state into it).
//   STAGE:      one sweep over the chunks some op changes (a chunk whose blocks are all SKIP is
//               not read); each op applies the block selected by the chunk's chunk-bit values
//               (QuEST in-window kernel, window.h).
//   TRANSITION: one sweep exchanging address bits a (window) and b (chunk), see transition().
// Prints RESULT,<plan>,<n>,<w>,<stages>,<transitions>,<total_s>,<stage_s>,<transition_s>,
//        <bytes_read>,<bytes_written>
// The store file is left in place (the caller deletes it). Threads: OMP_NUM_THREADS.

#include "chunk_store.h"
#include "qplan.h"
#include "window.h"

#include "quest.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using Items = std::vector<std::vector<Segment>>;

// Exchange address bits a (< w) and b (>= w): amplitude with bit a = 1, bit b = 0 <-> the one
// with bit a = 0, bit b = 1. Pairs chunk c0 (chunk bit b-w = 0) with c1 = c0 | 1 << (b-w).
// a == w-1: c0's upper half <-> c1's lower half, one item {c0 upper, c1 lower}.
// a <  w-1: per half v (address bit w-1 = v), item {c0 half v, c1 half v}; within the halves
//           x = c0 half, y = c1 half, x[i | 1 << a] <-> y[i] for i with bit a = 0.
static Items transition_items(int n, int w, int a, int b, uint64_t CB) {
    Items items;
    uint64_t H = CB / 2, cbit = uint64_t(1) << (b - w);
    for (uint64_t c0 = 0; c0 < (uint64_t(1) << (n - w)); c0++) {
        if (c0 & cbit) continue;
        uint64_t c1 = c0 | cbit;
        if (a == w - 1) items.push_back({{c0 * CB + H, H}, {c1 * CB, H}});
        else
            for (uint64_t v = 0; v < 2; v++) items.push_back({{c0 * CB + v * H, H}, {c1 * CB + v * H, H}});
    }
    return items;
}

static void transition(cpx* buf, int w, int a) {
    int64_t half = int64_t(1) << (w - 1);
    cpx *x = buf, *y = buf + half;
    if (a == w - 1) {
#pragma omp parallel for
        for (int64_t i = 0; i < half; i++) std::swap(x[i], y[i]);
    } else {
        int64_t m = int64_t(1) << a;
#pragma omp parallel for
        for (int64_t i = 0; i < half; i++)
            if (!(i & m)) std::swap(x[i | m], y[i]);
    }
}

static int run(const std::string& store_path, const std::string& init, const std::string& plan_path) {
    Plan plan = read_qplan(plan_path);
    const int n = plan.n, w = plan.w;
    if (w < 9) throw std::runtime_error("w >= 9 needed (half chunks must be 4096-byte multiples for O_DIRECT)");
    const uint64_t CB = (uint64_t(1) << w) * sizeof(cpx), C = uint64_t(1) << (n - w);

    ChunkStore store(store_path, (uint64_t(1) << n) * sizeof(cpx), CB, init != "keep");
    if (init == "zero") store.fill(1.0, 0.0);
    else if (init == "plus") store.fill(std::pow(2.0, -n / 2.0), std::pow(2.0, -n / 2.0));

    // prepare one Window op per non-SKIP block
    Window win(w);
    std::vector<std::vector<std::vector<std::shared_ptr<WinOp>>>> prepared(plan.steps.size());
    for (size_t s = 0; s < plan.steps.size(); s++)
        for (const StageOp& op : plan.steps[s].ops) {
            std::vector<std::shared_ptr<WinOp>> blocks;
            for (const Block& blk : op.blocks) {
                if (blk.kind == SKIP) blocks.push_back(nullptr);
                else if (blk.kind == SCALAR || op.window.empty()) blocks.push_back(win.scalar(blk.data[0]));
                else if (blk.kind == DIAG) blocks.push_back(win.diag(op.window, blk.data));
                else blocks.push_back(win.dense(op.window, blk.data));
            }
            prepared[s].push_back(std::move(blocks));
        }

    using clk = std::chrono::steady_clock;
    double stage_s = 0, transition_s = 0;
    int stages = 0, transitions = 0;
    auto t_start = clk::now();
    for (size_t s = 0; s < plan.steps.size(); s++) {
        const Step& step = plan.steps[s];
        if (step.transition) {
            Items items = transition_items(n, w, step.a, step.b, CB);
            auto t0 = clk::now();
            store.sweep(items, [&](size_t, cpx* buf) { transition(buf, w, step.a); });
            transition_s += std::chrono::duration<double>(clk::now() - t0).count();
            transitions++;
        } else {
            const auto& ops = prepared[s];
            auto block = [&](size_t k, uint64_t c) {   // op k's prepared block for chunk c
                const std::vector<int>& cb = step.ops[k].chunk;
                size_t v = 0;
                for (size_t i = 0; i < cb.size(); i++) v |= ((c >> (cb[i] - w)) & 1) << i;
                return ops[k][v].get();
            };
            std::vector<uint64_t> active;              // chunks with at least one non-SKIP block
            for (uint64_t c = 0; c < C; c++)
                for (size_t k = 0; k < ops.size(); k++)
                    if (block(k, c)) { active.push_back(c); break; }
            Items items;
            for (uint64_t c : active) items.push_back({{c * CB, CB}});
            auto t0 = clk::now();
            store.sweep(items, [&](size_t i, cpx* buf) {
                for (size_t k = 0; k < ops.size(); k++)
                    if (WinOp* op = block(k, active[i])) win.apply(*op, buf);
            });
            stage_s += std::chrono::duration<double>(clk::now() - t0).count();
            stages++;
        }
    }
    double total_s = std::chrono::duration<double>(clk::now() - t_start).count();

    std::printf("RESULT,%s,%d,%d,%d,%d,%.9f,%.9f,%.9f,%llu,%llu\n", plan_path.c_str(), n, w, stages,
                transitions, total_s, stage_s, transition_s, (unsigned long long) store.bytes_read,
                (unsigned long long) store.bytes_written);
    return 0;
}

int main(int argc, char** argv) {
    std::string store_path, init, plan_path;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--store" && i + 1 < argc) store_path = argv[++i];
        else if (a == "--init" && i + 1 < argc) init = argv[++i];
        else if (a.rfind("--", 0) == 0 || !plan_path.empty()) { plan_path.clear(); break; }
        else plan_path = a;
    }
    if (store_path.empty() || plan_path.empty() || (init != "zero" && init != "plus" && init != "keep")) {
        std::fprintf(stderr, "usage: staged_runner --store PATH --init zero|plus|keep plan.qplan\n");
        return 2;
    }
    initQuESTEnv();
    int rc;
    try {
        rc = run(store_path, init, plan_path);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "error: %s\n", e.what());
        rc = 1;
    }
    finalizeQuESTEnv();
    return rc;
}
