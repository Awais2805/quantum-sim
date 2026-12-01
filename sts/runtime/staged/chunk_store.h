// Statevector file on disk (NVMe RAID 0 on parsimon), read and written with O_DIRECT through a
// 3-slot pipeline: while fn runs on item i, item i+1 is being read and item i-1 written.
#pragma once
#include <complex>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

using cpx = std::complex<double>;

struct Segment {
    uint64_t offset;                // byte offset in the file (multiple of 4096)
    uint64_t bytes;                 // multiple of 4096
};

class ChunkStore {
public:
    // Opens path (created and sized to total_bytes if create). total_bytes = 2^n * 16.
    // slot_bytes = the largest item a sweep will use; 3 slots of it are allocated, 4096-aligned.
    ChunkStore(const std::string& path, uint64_t total_bytes, uint64_t slot_bytes, bool create);
    ~ChunkStore();

    // Fill the whole file: amplitude 0 = first, every other amplitude = rest (zero state:
    // first=1, rest=0; plus state: first=rest=2^(-n/2)). Not counted in the byte counters.
    void fill(cpx first, cpx rest);

    // For each item in order: read its segments back to back into one slot buffer, call
    // fn(i, buffer), write the buffer back to the same segments. Overlaps the read of i+1 and
    // the write of i-1 with fn(i). Returns when every write is done.
    void sweep(const std::vector<std::vector<Segment>>& items,
               const std::function<void(size_t, cpx*)>& fn);

    uint64_t bytes_read = 0, bytes_written = 0;

private:
    ChunkStore(const ChunkStore&) = delete;             // owns fd and slots
    ChunkStore& operator=(const ChunkStore&) = delete;
    void release();                                     // free slots, close fd

    int fd_ = -1;
    uint64_t total_bytes_ = 0, slot_bytes_ = 0;
    cpx* slots_[3] = {nullptr, nullptr, nullptr};
};
