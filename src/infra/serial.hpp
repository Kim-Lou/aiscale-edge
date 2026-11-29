#pragma once

#include <chrono>
#include <cstdint>
#include <vector>

namespace edge {
using Bytes = std::vector<std::uint8_t>;
using Clock = std::chrono::steady_clock;

class Serial {
public:
    Serial(const char* path, unsigned baud, const char* format);
    ~Serial();
    Serial(const Serial&) = delete;
    Serial& operator=(const Serial&) = delete;

    void write(const Bytes& bytes);
    std::uint8_t read(Clock::time_point deadline);

private:
    int fd_;
};

unsigned number(const char* value, unsigned min, unsigned max);
}
