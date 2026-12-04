#pragma once

#include <cstdint>
#include <optional>
#include <string>

struct sqlite3;

namespace aiscale {

struct PendingEvent {
    std::int64_t id;
    std::string eventId;
    std::string metadata;
    std::string jpeg;
};

class Outbox {
public:
    explicit Outbox(const char* file);
    ~Outbox();
    Outbox(const Outbox&) = delete;
    Outbox& operator=(const Outbox&) = delete;

    void enqueue(const std::string& metadata, const std::string& jpeg);
    std::optional<PendingEvent> next() const;
    bool acknowledge(const PendingEvent& event, const std::string& receipt);
    void quarantine(const PendingEvent& event, long status);
    std::string counts() const;

private:
    sqlite3* db_ = nullptr;
};
}
