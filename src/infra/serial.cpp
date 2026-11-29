#include "serial.hpp"

#include <cerrno>
#include <charconv>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <stdexcept>
#include <system_error>
#include <termios.h>
#include <sys/ioctl.h>
#include <unistd.h>

namespace edge {
namespace {
[[noreturn]] void systemFailure(const char* operation)
{
    throw std::system_error(errno, std::generic_category(), operation);
}

speed_t speed(unsigned baud)
{
    switch (baud) {
    case 1200: return B1200;
    case 2400: return B2400;
    case 4800: return B4800;
    case 9600: return B9600;
    case 19200: return B19200;
    case 38400: return B38400;
    case 57600: return B57600;
    case 115200: return B115200;
    default: throw std::invalid_argument("unsupported baud rate");
    }
}

void waitFor(int fd, short events, Clock::time_point deadline)
{
    while (Clock::now() < deadline) {
        const auto remaining = std::chrono::ceil<std::chrono::milliseconds>(deadline - Clock::now());
        pollfd port{fd, events, 0};
        const int result = poll(&port, 1, static_cast<int>(remaining.count()));
        if (result < 0 && errno == EINTR) continue;
        if (result < 0) systemFailure("poll");
        if (port.revents & (POLLERR | POLLHUP | POLLNVAL)) {
            throw std::runtime_error("serial port disconnected or unavailable");
        }
        if (port.revents & events) return;
    }
    throw std::runtime_error("serial timeout");
}
}

unsigned number(const char* value, unsigned min, unsigned max)
{
    unsigned result{};
    const auto end = value + std::strlen(value);
    const auto parsed = std::from_chars(value, end, result);
    if (parsed.ec != std::errc{} || parsed.ptr != end || result < min || result > max) {
        throw std::invalid_argument("numeric argument out of range");
    }
    return result;
}

Serial::Serial(const char* path, unsigned baud, const char* format)
    : fd_(-1)
{
    const auto baudRate = speed(baud);
    if (std::strlen(format) != 3 || format[0] != '8' ||
        !std::strchr("NEO", format[1]) || !std::strchr("12", format[2])) {
        throw std::invalid_argument("serial format must be 8[N/E/O][1/2]");
    }
    fd_ = open(path, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
    if (fd_ < 0) systemFailure("open serial");
    try {
        if (ioctl(fd_, TIOCEXCL) < 0) systemFailure("lock serial");
        termios options{};
        if (tcgetattr(fd_, &options) < 0) systemFailure("get serial settings");
        cfmakeraw(&options);
        options.c_cflag &= ~(CSIZE | PARENB | PARODD | CSTOPB | CRTSCTS);
        options.c_cflag |= CS8 | CLOCAL | CREAD;
        if (format[1] != 'N') {
            options.c_cflag |= PARENB;
            options.c_iflag |= INPCK | IGNPAR;
        }
        if (format[1] == 'O') options.c_cflag |= PARODD;
        if (format[2] == '2') options.c_cflag |= CSTOPB;
        if (cfsetispeed(&options, baudRate) < 0 || cfsetospeed(&options, baudRate) < 0 ||
            tcsetattr(fd_, TCSANOW, &options) < 0 || tcflush(fd_, TCIOFLUSH) < 0) {
            systemFailure("configure serial");
        }
    } catch (...) {
        close(fd_);
        throw;
    }
}

Serial::~Serial()
{
    close(fd_);
}

void Serial::write(const Bytes& bytes)
{
    const auto deadline = Clock::now() + std::chrono::seconds(2);
    std::size_t offset = 0;
    while (offset < bytes.size()) {
        waitFor(fd_, POLLOUT, deadline);
        const auto count = ::write(fd_, bytes.data() + offset, bytes.size() - offset);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count < 0) systemFailure("write serial");
        offset += static_cast<std::size_t>(count);
    }
}

std::uint8_t Serial::read(Clock::time_point deadline)
{
    for (;;) {
        waitFor(fd_, POLLIN, deadline);
        std::uint8_t byte{};
        const auto count = ::read(fd_, &byte, 1);
        if (count == 1) return byte;
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count < 0) systemFailure("read serial");
    }
}
}
