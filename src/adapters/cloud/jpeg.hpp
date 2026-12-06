#pragma once

#include <cstddef>
#include <string>

namespace aiscale {
inline constexpr std::size_t maxUploadJpegBytes = 500000;
std::string compressUploadJpeg(const std::string& jpeg);
std::string jpegSha256(const std::string& jpeg);
}
