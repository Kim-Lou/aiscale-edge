#include "serial.hpp"

#include <chrono>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string_view>

using namespace std::chrono_literals;
using edge::Bytes;
using edge::Clock;
using edge::Serial;

namespace {
void hex(const Bytes& bytes, std::size_t first, std::size_t end)
{
    for (auto index = first; index < end; ++index) {
        std::cout << std::hex << std::setfill('0') << std::setw(2)
                  << static_cast<unsigned>(bytes[index]);
    }
    std::cout << std::dec << '\n';
}

Bytes scanFrame(Serial& port, Clock::time_point deadline)
{
    Bytes buffer;
    while (true) {
        buffer.push_back(port.read(deadline));
        while (!buffer.empty()) {
            if (buffer[0] != 0x55 || (buffer.size() >= 2 && buffer[1] != 0xaa)) {
                buffer.erase(buffer.begin());
                continue;
            }
            if (buffer.size() < 6) break;
            const auto payload = buffer[4] | (static_cast<unsigned>(buffer[5]) << 8);
            if (payload <= 4096) {
                const auto length = 7 + payload;
                if (buffer.size() < length) break;
                std::uint8_t checksum = 0;
                for (unsigned index = 0; index < length; ++index) checksum ^= buffer[index];
                if (checksum == 0) return Bytes(buffer.begin(), buffer.begin() + length);
            }
            buffer.erase(buffer.begin());
        }
    }
}

void scan(Serial& port)
{
    port.write({0x55, 0xaa, 0x31, 0x01, 0x00, 0x81, 0x4e});
    const auto setupDeadline = Clock::now() + 3s;
    while (true) {
        const auto frame = scanFrame(port, setupDeadline);
        if (frame[2] != 0x31) continue;
        if (frame[3] != 0) throw std::runtime_error("scanner rejected mode 0x81");
        break;
    }
    std::cerr << "Scanner mode acknowledged. Scan a test QR code within 60 seconds.\n";
    const auto deadline = Clock::now() + 60s;
    while (true) {
        const auto frame = scanFrame(port, deadline);
        if (frame[2] != 0x33 || frame[3] != 0 || frame.size() <= 8 || frame[6] != 0x10) continue;
        std::cout << "qr_bytes=" << frame.size() - 8 << " payload_hex=";
        hex(frame, 7, frame.size() - 1);
        return;
    }
}

std::uint16_t crc(const Bytes& bytes)
{
    std::uint16_t value = 0xffff;
    for (const auto byte : bytes) {
        value ^= byte;
        for (int bit = 0; bit < 8; ++bit) {
            value = (value & 1) ? (value >> 1) ^ 0xa001 : value >> 1;
        }
    }
    return value;
}

void readWeightRegisters(Serial& port, unsigned unit, unsigned function,
                         unsigned start, unsigned count)
{
    Bytes request{static_cast<std::uint8_t>(unit), static_cast<std::uint8_t>(function),
                  static_cast<std::uint8_t>(start >> 8), static_cast<std::uint8_t>(start),
                  0, static_cast<std::uint8_t>(count)};
    const auto checksum = crc(request);
    request.push_back(static_cast<std::uint8_t>(checksum));
    request.push_back(static_cast<std::uint8_t>(checksum >> 8));
    port.write(request);

    const auto deadline = Clock::now() + 2s;
    Bytes response;
    for (int i = 0; i < 3; ++i) response.push_back(port.read(deadline));
    const bool exception = response[1] == (function | 0x80);
    if (response[0] != unit ||
        (!exception && (response[1] != function || response[2] != count * 2))) {
        throw std::runtime_error("unexpected Modbus response header");
    }
    const auto remaining = exception ? 2u : 2u + response[2];
    for (unsigned index = 0; index < remaining; ++index) response.push_back(port.read(deadline));
    if (crc(response) != 0) throw std::runtime_error("Modbus CRC mismatch");
    if (exception) {
        throw std::runtime_error("Modbus exception " + std::to_string(response[2]));
    }
    std::cout << "register_data_hex=";
    hex(response, 3, response.size() - 2);
}
}

int main(int argc, char** argv)
{
    try {
        const std::string_view mode = argc > 1 ? argv[1] : "";
        if (mode == "scan" && argc == 5) {
            Serial port(argv[2], edge::number(argv[3], 1200, 115200), argv[4]);
            scan(port);
            return 0;
        }
        if (mode == "weight" && argc == 9) {
            const auto unit = edge::number(argv[5], 1, 247);
            const auto function = edge::number(argv[6], 3, 4);
            const auto address = edge::number(argv[7], 0, 65535);
            const auto count = edge::number(argv[8], 1, 125);
            if (address + count > 65536) throw std::invalid_argument("register range overflow");
            Serial port(argv[2], edge::number(argv[3], 1200, 115200), argv[4]);
            readWeightRegisters(port, unit, function, address, count);
            return 0;
        }
        std::cerr << "Usage: serial-probe scan PORT BAUD FORMAT\n"
                     "       serial-probe weight PORT BAUD FORMAT UNIT FUNCTION START COUNT\n";
        return 2;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
