#pragma once

#include <string>

namespace aiscale {
struct PendingEvent;

struct UploadResponse {
    long status;
    std::string body;
};

UploadResponse upload(const std::string& origin, const std::string& token, const PendingEvent& event);
}
