// read_qplan: parse a .qplan v1 file (format in qplan.h). The whole file is read into memory
// first, so truncation and trailing bytes are caught by bounds checks before any allocation.

#include "qplan.h"

#include <cstring>
#include <fstream>
#include <iterator>
#include <stdexcept>

namespace {

struct Reader {
    std::vector<char> bytes;
    size_t pos = 0;
    std::string path;

    [[noreturn]] void fail(const std::string& what) const {
        throw std::runtime_error(path + ": " + what + " (at byte " + std::to_string(pos) + ")");
    }
    void need(uint64_t count) const {
        if (count > bytes.size() - pos) fail("truncated file");
    }
    template <typename T> T pod() {
        need(sizeof(T));
        T v;
        std::memcpy(&v, bytes.data() + pos, sizeof(T));   // little-endian host assumed (x86)
        pos += sizeof(T);
        return v;
    }
    std::vector<cpx> complexes(uint64_t count) {
        if (count > (bytes.size() - pos) / sizeof(cpx)) fail("truncated block payload");
        std::vector<cpx> out(count);
        std::memcpy(out.data(), bytes.data() + pos, count * sizeof(cpx));
        pos += count * sizeof(cpx);
        return out;
    }
    // k distinct u32 bits, each in [lo, hi)
    std::vector<int> bits(int k, int lo, int hi, const char* what) {
        std::vector<int> out(k);
        for (int j = 0; j < k; j++) {
            uint32_t q = pod<uint32_t>();
            if (q < (uint32_t) lo || q >= (uint32_t) hi)
                fail(std::string(what) + " bit " + std::to_string(q) + " not in [" +
                     std::to_string(lo) + ", " + std::to_string(hi) + ")");
            for (int i = 0; i < j; i++)
                if (out[i] == (int) q) fail(std::string("duplicate ") + what + " bit " + std::to_string(q));
            out[j] = (int) q;
        }
        return out;
    }
};

}  // namespace

Plan read_qplan(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) throw std::runtime_error("cannot open " + path);
    Reader r;
    r.path = path;
    r.bytes.assign(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());

    r.need(4);
    if (std::memcmp(r.bytes.data(), "QPLN", 4) != 0) r.fail("bad magic, not a .qplan file");
    r.pos = 4;
    uint32_t version = r.pod<uint32_t>();
    if (version != 1) r.fail("unsupported version " + std::to_string(version));

    Plan plan;
    uint32_t n = r.pod<uint32_t>(), w = r.pod<uint32_t>();
    if (n > 62 || w < 1 || w > n) r.fail("bad sizes n=" + std::to_string(n) + " w=" + std::to_string(w));
    plan.n = (int) n;
    plan.w = (int) w;
    uint32_t num_steps = r.pod<uint32_t>();

    for (uint32_t s = 0; s < num_steps; s++) {
        Step step;
        uint8_t type = r.pod<uint8_t>();
        if (type == 1) {
            step.transition = true;
            uint32_t a = r.pod<uint32_t>(), b = r.pod<uint32_t>();
            if (!(a < w && w <= b && b < n))
                r.fail("transition needs a < w <= b < n, got a=" + std::to_string(a) +
                       " b=" + std::to_string(b));
            step.a = (int) a;
            step.b = (int) b;
        } else if (type == 0) {
            uint32_t num_ops = r.pod<uint32_t>();
            for (uint32_t o = 0; o < num_ops; o++) {
                StageOp op;
                int kw = r.pod<uint8_t>();
                if (kw > 30) r.fail("op has " + std::to_string(kw) + " window bits (max 30)");
                op.window = r.bits(kw, 0, plan.w, "window");
                int kc = r.pod<uint8_t>();
                op.chunk = r.bits(kc, plan.w, plan.n, "chunk");
                op.blocks.resize(size_t(1) << kc);     // block count is 2^kc by construction
                for (auto& blk : op.blocks) {
                    uint8_t kind = r.pod<uint8_t>();
                    if (kind > DENSE) r.fail("bad block kind " + std::to_string(kind));
                    blk.kind = (BlockKind) kind;
                    uint64_t count = kind == SKIP ? 0 : kind == SCALAR ? 1
                                   : kind == DIAG ? uint64_t(1) << kw : uint64_t(1) << (2 * kw);
                    blk.data = r.complexes(count);
                }
                step.ops.push_back(std::move(op));
            }
        } else {
            r.fail("bad step type " + std::to_string(type));
        }
        plan.steps.push_back(std::move(step));
    }
    if (r.pos != r.bytes.size())
        r.fail(std::to_string(r.bytes.size() - r.pos) + " trailing bytes");
    return plan;
}
