#include "outbox.hpp"
#include "upload.hpp"

#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <sys/stat.h>

namespace {

std::string readFile(const char* path, std::size_t limit)
{
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open input file");
    std::string data(limit + 1, '\0');
    input.read(data.data(), static_cast<std::streamsize>(data.size()));
    data.resize(static_cast<std::size_t>(input.gcount()));
    if (input.bad() || data.empty() || data.size() > limit) {
        throw std::runtime_error("unreadable input or invalid size");
    }
    return data;
}

std::string token()
{
    auto tokenPath = std::getenv("AISCALE_DEVICE_TOKEN_FILE");
    if (tokenPath) {
        auto value = readFile(tokenPath, 128);
        value.erase(value.find_last_not_of("\r\n") + 1);
        return value;
    }
    const auto* value = std::getenv("AISCALE_DEVICE_TOKEN");
    if (!value) {
        const auto* config = std::getenv("XDG_CONFIG_HOME");
        const auto* home = std::getenv("HOME");
        if (config || home) {
            const auto base = config ? std::string(config) : std::string(home) + "/.config";
            auto stored = readFile((base + "/aiscale-edge/device-token").c_str(), 128);
            stored.erase(stored.find_last_not_of("\r\n") + 1);
            return stored;
        }
    }
    if (!value) throw std::invalid_argument("AISCALE_DEVICE_TOKEN required");
    return value;
}

int syncOnce(aiscale::Outbox& outbox, const char* origin)
{
    const auto event = outbox.next();
    if (!event) {
        std::cout << "no pending events\n";
        return 0;
    }
    const auto response = aiscale::upload(origin, token(), *event);
    if ((response.status == 200 || response.status == 201) && outbox.acknowledge(*event, response.body)) {
        std::cout << "synced event_id=" << event->eventId << '\n';
        return 0;
    }
    if (response.status == 400 || response.status == 409 ||
        response.status == 413 || response.status == 422) {
        outbox.quarantine(*event, response.status);
        std::cerr << "event requires attention";
    } else {
        std::cerr << "event remains pending";
    }
    std::cerr << " event_id=" << event->eventId << " http_status=" << response.status << '\n';
    return 1;
}
}

int main(int argc, char** argv)
{
    umask(0077);
    const std::string_view command = argc > 1 ? argv[1] : "";
    if ((command == "enqueue" && argc == 5) ||
        (command == "sync-once" && argc == 4) || (command == "status" && argc == 3)) {
        try {
            aiscale::Outbox outbox(argv[2]);
            if (command == "enqueue") {
                outbox.enqueue(readFile(argv[3], 8192), readFile(argv[4], 2 * 1024 * 1024));
                std::cout << "saved locally\n";
            } else if (command == "sync-once") {
                return syncOnce(outbox, argv[3]);
            } else {
                std::cout << outbox.counts() << '\n';
            }
            return 0;
        } catch (const std::exception& error) {
            std::cerr << error.what() << '\n';
            return 1;
        }
    }
    std::cerr << "Usage: aiscale-edge enqueue DB METADATA.json PHOTO.jpg\n"
                 "       aiscale-edge sync-once DB CLOUD_ORIGIN\n"
                 "       aiscale-edge status DB\n";
    return command == "--help" ? 0 : 2;
}
