#include "upload.hpp"
#include "jpeg.hpp"
#include "outbox.hpp"

#include <curl/curl.h>

#include <memory>
#include <regex>
#include <stdexcept>
#include <string_view>

namespace aiscale {
namespace {
void check(CURLcode code)
{
    if (code != CURLE_OK) throw std::runtime_error(curl_easy_strerror(code));
}

std::size_t receive(char* data, std::size_t size, std::size_t count, void* context)
{
    auto& body = *static_cast<std::string*>(context);
    const auto length = size * count;
    if (length > 8192 - body.size()) return 0;
    try {
        body.append(data, length);
        return length;
    } catch (...) {
        return 0;
    }
}

void part(curl_mime* form, const char* name, const std::string& data)
{
    auto* field = curl_mime_addpart(form);
    if (!field) throw std::runtime_error("cannot allocate multipart field");
    check(curl_mime_name(field, name));
    check(curl_mime_data(field, data.data(), data.size()));
    if (std::string_view(name) == "image") {
        check(curl_mime_filename(field, "event.jpg"));
        check(curl_mime_type(field, "image/jpeg"));
    }
}

struct CurlRuntime {
    CurlRuntime() { check(curl_global_init(CURL_GLOBAL_DEFAULT)); }
    ~CurlRuntime() { curl_global_cleanup(); }
};
}

UploadResponse upload(const std::string& origin, const std::string& token, const PendingEvent& event)
{
    if (event.jpeg.empty() || event.jpeg.size() > maxUploadJpegBytes) {
        throw std::invalid_argument("upload JPEG must be between 1 and 500000 bytes");
    }
    static const std::regex allowed(R"((https://[A-Za-z0-9.-]+(:[0-9]+)?|http://127\.0\.0\.1:[0-9]+))");
    static const std::regex tokenFormat("[0-9a-f]{64}");
    if (!std::regex_match(origin, allowed)) throw std::invalid_argument("use an HTTPS origin or a loopback test URL");
    if (!std::regex_match(token, tokenFormat)) throw std::invalid_argument("invalid device token format");

    static const CurlRuntime runtime;
    std::unique_ptr<CURL, decltype(&curl_easy_cleanup)> curl(curl_easy_init(), curl_easy_cleanup);
    if (!curl) throw std::runtime_error("cannot initialize HTTP client");
    std::unique_ptr<curl_mime, decltype(&curl_mime_free)> form(curl_mime_init(curl.get()), curl_mime_free);
    if (!form) throw std::runtime_error("cannot initialize multipart upload");
    part(form.get(), "metadata", event.metadata);
    part(form.get(), "image", event.jpeg);

    const auto auth = "Authorization: Bearer " + token;
    std::unique_ptr<curl_slist, decltype(&curl_slist_free_all)> headers(
        curl_slist_append(nullptr, auth.c_str()), curl_slist_free_all);
    if (!headers) throw std::runtime_error("cannot allocate HTTP headers");
    const auto url = origin + "/api/v2/weighing-events";
    UploadResponse response{};
    check(curl_easy_setopt(curl.get(), CURLOPT_URL, url.c_str()));
    check(curl_easy_setopt(curl.get(), CURLOPT_HTTPHEADER, headers.get()));
    check(curl_easy_setopt(curl.get(), CURLOPT_MIMEPOST, form.get()));
    check(curl_easy_setopt(curl.get(), CURLOPT_WRITEFUNCTION, receive));
    check(curl_easy_setopt(curl.get(), CURLOPT_WRITEDATA, &response.body));
    check(curl_easy_setopt(curl.get(), CURLOPT_CONNECTTIMEOUT, 3L));
    check(curl_easy_setopt(curl.get(), CURLOPT_TIMEOUT, 15L));
    check(curl_easy_setopt(curl.get(), CURLOPT_FOLLOWLOCATION, 0L));
    check(curl_easy_setopt(curl.get(), CURLOPT_NOPROXY, "127.0.0.1"));
    check(curl_easy_setopt(curl.get(), CURLOPT_SSL_VERIFYPEER, 1L));
    check(curl_easy_setopt(curl.get(), CURLOPT_SSL_VERIFYHOST, 2L));
    check(curl_easy_perform(curl.get()));
    check(curl_easy_getinfo(curl.get(), CURLINFO_RESPONSE_CODE, &response.status));
    return response;
}
}
