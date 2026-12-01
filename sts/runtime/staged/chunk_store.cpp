// ChunkStore: see chunk_store.h.
//
// sweep pipeline (one reader thread, the caller's thread for fn, one writer thread). Item i
// uses slot i % 3. Three counters, guarded by one mutex, count the items finished per stage:
//   reader: read item i into slot i % 3 once written >= i - 2  (item i - 3 left that slot)
//   caller: fn(i) once read > i
//   writer: write item i from slot i % 3 once computed > i
// So while fn(i) runs, item i + 1 is read into the slot that held i - 2 and item i - 1 is
// written. The first error (I/O in a worker, or an exception from fn) is stored; every wait
// also wakes on it, all three stages stop, both threads are joined, and sweep rethrows it.
// Assumes the items of one sweep cover disjoint file ranges (a read may overlap an earlier
// item's write).

#include "chunk_store.h"

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <mutex>
#include <stdexcept>
#include <thread>

static const uint64_t ALIGN = 4096;

static std::runtime_error sys_error(const std::string& what) {
    return std::runtime_error(what + ": " + std::strerror(errno));
}

// pread/pwrite all of [off, off + bytes), looping over partial transfers and EINTR.
static void io_all(bool write, int fd, char* buf, uint64_t bytes, uint64_t off) {
    while (bytes > 0) {
        ssize_t r = write ? pwrite(fd, buf, bytes, off) : pread(fd, buf, bytes, off);
        if (r < 0 && errno == EINTR) continue;
        if (r < 0) throw sys_error(std::string(write ? "pwrite" : "pread") + " at byte " + std::to_string(off));
        if (r == 0) throw std::runtime_error("unexpected end of file at byte " + std::to_string(off));
        buf += r;
        bytes -= r;
        off += r;
    }
}

ChunkStore::ChunkStore(const std::string& path, uint64_t total_bytes, uint64_t slot_bytes, bool create)
    : total_bytes_(total_bytes), slot_bytes_(slot_bytes) {
    if (total_bytes % ALIGN || slot_bytes == 0 || slot_bytes % ALIGN)
        throw std::invalid_argument("ChunkStore: total_bytes and slot_bytes must be multiples of 4096");
    int flags = O_RDWR | (create ? O_CREAT : 0);
    fd_ = open(path.c_str(), flags | O_DIRECT, 0644);
    if (fd_ < 0 && errno == EINVAL) {
        std::fprintf(stderr, "warning: O_DIRECT refused for %s; using the page cache\n", path.c_str());
        fd_ = open(path.c_str(), flags, 0644);
    }
    if (fd_ < 0) throw sys_error("open " + path);
    try {
        struct stat st;
        if (create && ftruncate(fd_, total_bytes) != 0) throw sys_error("ftruncate " + path);
        if (fstat(fd_, &st) != 0) throw sys_error("fstat " + path);
        if (uint64_t(st.st_size) < total_bytes)
            throw std::runtime_error(path + " is smaller than " + std::to_string(total_bytes) + " bytes");
        for (cpx*& s : slots_) {
            void* p = nullptr;
            int e = posix_memalign(&p, ALIGN, slot_bytes);
            if (e != 0) throw std::runtime_error("posix_memalign: " + std::string(std::strerror(e)));
            s = static_cast<cpx*>(p);
        }
    } catch (...) {
        release();
        throw;
    }
}

ChunkStore::~ChunkStore() { release(); }

void ChunkStore::release() {
    for (cpx*& s : slots_) {
        std::free(s);
        s = nullptr;
    }
    if (fd_ >= 0) close(fd_);
    fd_ = -1;
}

void ChunkStore::fill(cpx first, cpx rest) {
    cpx* buf = slots_[0];
    std::fill(buf, buf + slot_bytes_ / sizeof(cpx), rest);
    buf[0] = first;
    for (uint64_t off = 0; off < total_bytes_; off += slot_bytes_) {
        io_all(true, fd_, reinterpret_cast<char*>(buf), std::min(slot_bytes_, total_bytes_ - off), off);
        buf[0] = rest;
    }
}

void ChunkStore::sweep(const std::vector<std::vector<Segment>>& items,
                       const std::function<void(size_t, cpx*)>& fn) {
    for (const auto& item : items) {
        uint64_t bytes = 0;
        for (const Segment& s : item) {
            if (s.offset % ALIGN || s.bytes % ALIGN || s.offset + s.bytes > total_bytes_)
                throw std::invalid_argument("sweep: segment not 4096-aligned or past end of file");
            bytes += s.bytes;
        }
        if (bytes > slot_bytes_) throw std::invalid_argument("sweep: item larger than slot_bytes");
    }

    const size_t N = items.size();
    std::mutex m;
    std::condition_variable cv;
    size_t read = 0, computed = 0, written = 0;     // items finished per stage
    std::exception_ptr err;                         // first failure; stops all stages

    // Block until pred() holds or a stage failed; true if pred() holds and nothing failed.
    auto wait = [&](auto pred) {
        std::unique_lock<std::mutex> lk(m);
        cv.wait(lk, [&] { return err || pred(); });
        return !err;
    };
    auto advance = [&](size_t& stage, uint64_t& counter, uint64_t bytes) {
        std::lock_guard<std::mutex> lk(m);
        stage++;
        counter += bytes;
        cv.notify_all();
    };
    auto fail = [&] {                               // call only inside a catch block
        std::lock_guard<std::mutex> lk(m);
        if (!err) err = std::current_exception();
        cv.notify_all();
    };
    // Read (write) item i's segments back to back from (to) slot i % 3; returns bytes moved.
    auto transfer = [&](bool write, size_t i) {
        char* p = reinterpret_cast<char*>(slots_[i % 3]);
        for (const Segment& s : items[i]) {
            io_all(write, fd_, p, s.bytes, s.offset);
            p += s.bytes;
        }
        return uint64_t(p - reinterpret_cast<char*>(slots_[i % 3]));
    };

    std::thread reader([&] {
        try {
            for (size_t i = 0; i < N; i++) {
                if (!wait([&] { return written + 3 > i; })) return;
                advance(read, bytes_read, transfer(false, i));
            }
        } catch (...) { fail(); }
    });
    std::thread writer([&] {
        try {
            for (size_t i = 0; i < N; i++) {
                if (!wait([&] { return computed > i; })) return;
                advance(written, bytes_written, transfer(true, i));
            }
        } catch (...) { fail(); }
    });
    try {
        uint64_t none = 0;
        for (size_t i = 0; i < N; i++) {
            if (!wait([&] { return read > i; })) break;
            fn(i, slots_[i % 3]);
            advance(computed, none, 0);
        }
    } catch (...) { fail(); }
    reader.join();
    writer.join();
    if (err) std::rethrow_exception(err);
}
