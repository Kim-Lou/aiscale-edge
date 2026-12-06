#include "jpeg.hpp"

#include <openssl/sha.h>
#include <turbojpeg.h>

#include <algorithm>
#include <memory>
#include <stdexcept>
#include <vector>

namespace aiscale {
namespace {
int scaled(int size, tjscalingfactor factor)
{
    return TJSCALED(size, factor);
}
}

std::string compressUploadJpeg(const std::string& jpeg)
{
    std::unique_ptr<void, decltype(&tjDestroy)> decoder(tjInitDecompress(), tjDestroy);
    std::unique_ptr<void, decltype(&tjDestroy)> encoder(tjInitCompress(), tjDestroy);
    if (!decoder || !encoder) throw std::runtime_error("cannot initialize JPEG compression");

    const auto* input = reinterpret_cast<const unsigned char*>(jpeg.data());
    int width, height, subsampling, colorspace;
    if (tjDecompressHeader3(decoder.get(), input, jpeg.size(), &width, &height, &subsampling, &colorspace) ||
        width <= 0 || height <= 0 || width > 16384 || height > 16384) {
        throw std::runtime_error("invalid source JPEG");
    }

    int count = 0;
    const auto* factors = tjGetScalingFactors(&count);
    int limit = 1536;
    while (limit > 0) {
        tjscalingfactor factor{0, 1};
        for (int i = 0; i < count; ++i) {
            const auto candidate = factors[i];
            if (candidate.num <= candidate.denom &&
                scaled(std::max(width, height), candidate) <= limit &&
                candidate.num * factor.denom > factor.num * candidate.denom) {
                factor = candidate;
            }
        }
        if (factor.num == 0) break;

        const int outputWidth = scaled(width, factor);
        const int outputHeight = scaled(height, factor);
        std::vector<unsigned char> pixels(static_cast<std::size_t>(outputWidth) * outputHeight * 3);
        if (tjDecompress2(decoder.get(), input, jpeg.size(), pixels.data(), outputWidth, 0,
                          outputHeight, TJPF_RGB, TJFLAG_STOPONWARNING)) {
            throw std::runtime_error("cannot decode source JPEG");
        }

        for (int quality : {85, 75, 65, 55, 45}) {
            unsigned char* output = nullptr;
            unsigned long size = 0;
            const int result = tjCompress2(encoder.get(), pixels.data(), outputWidth, 0, outputHeight,
                                           TJPF_RGB, &output, &size, TJSAMP_420, quality, 0);
            std::unique_ptr<unsigned char, decltype(&tjFree)> compressed(output, tjFree);
            if (result) throw std::runtime_error("cannot encode upload JPEG");
            if (size <= maxUploadJpegBytes) {
                if (outputWidth == width && outputHeight == height && jpeg.size() <= size) return jpeg;
                return std::string(reinterpret_cast<const char*>(compressed.get()), size);
            }
        }
        limit = std::max(outputWidth, outputHeight) - 1;
    }
    throw std::runtime_error("cannot compress JPEG to 500000 bytes");
}

std::string jpegSha256(const std::string& jpeg)
{
    unsigned char digest[SHA256_DIGEST_LENGTH];
    if (!SHA256(reinterpret_cast<const unsigned char*>(jpeg.data()), jpeg.size(), digest)) {
        throw std::runtime_error("cannot calculate upload JPEG SHA-256");
    }
    const char hex[] = "0123456789abcdef";
    std::string result;
    result.reserve(sizeof(digest) * 2);
    for (auto byte : digest) {
        result.push_back(hex[byte >> 4]);
        result.push_back(hex[byte & 15]);
    }
    return result;
}
}
