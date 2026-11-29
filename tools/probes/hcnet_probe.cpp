#include <HCNetSDK.h>

#include <charconv>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
unsigned number(std::string_view text, unsigned min, unsigned max)
{
    unsigned value{};
    const auto end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    if (result.ec != std::errc{} || result.ptr != end || value < min || value > max) {
        throw std::invalid_argument("numeric argument out of range");
    }
    return value;
}

template <std::size_t N>
void copy(char (&field)[N], std::string_view value)
{
    if (value.empty() || value.size() >= N) throw std::invalid_argument("SDK field length invalid");
    value.copy(field, value.size());
}

[[noreturn]] void fail(const char* action)
{
    throw std::runtime_error(std::string(action) + " failed, SDK error " +
                             std::to_string(NET_DVR_GetLastError()));
}

struct SdkLifetime {
    ~SdkLifetime() { NET_DVR_Cleanup(); }
};

struct LoginLifetime {
    LONG id;
    ~LoginLifetime() { NET_DVR_Logout(id); }
};
}

int main(int argc, char** argv)
{
    if (argc != 5) {
        std::cerr << "Usage: hcnet-probe HOST PORT CHANNEL OUTPUT.jpg\n"
                     "Set HCNET_LIB_DIR, AISCALE_CAMERA_USER and AISCALE_CAMERA_PASSWORD.\n";
        return 2;
    }
    try {
        const auto* lib = std::getenv("HCNET_LIB_DIR");
        const auto* user = std::getenv("AISCALE_CAMERA_USER");
        const auto* password = std::getenv("AISCALE_CAMERA_PASSWORD");
        if (!lib || !user || !password) throw std::invalid_argument("missing camera or SDK environment");
        const std::filesystem::path output(argv[4]);
        if (std::filesystem::exists(output)) throw std::invalid_argument("choose a new output filename");

        NET_DVR_LOCAL_SDK_PATH sdkPath{};
        copy(sdkPath.sPath, std::filesystem::absolute(lib).string() + "/");
        if (!NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_SDK_PATH, &sdkPath)) fail("SDK path setup");
        auto crypto = (std::filesystem::absolute(lib) / "libcrypto.so.3").string();
        auto ssl = (std::filesystem::absolute(lib) / "libssl.so.3").string();
        if (!NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_LIBEAY_PATH, crypto.data()) ||
            !NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_SSLEAY_PATH, ssl.data())) fail("SDK TLS path setup");
        if (!NET_DVR_Init()) fail("SDK init");
        const SdkLifetime sdk;
        if (!NET_DVR_SetConnectTime(2000, 1)) fail("SDK connect timeout setup");

        NET_DVR_USER_LOGIN_INFO login{};
        NET_DVR_DEVICEINFO_V40 info{};
        copy(login.sDeviceAddress, argv[1]);
        copy(login.sUserName, user);
        copy(login.sPassword, password);
        login.wPort = static_cast<WORD>(number(argv[2], 1, 65535));
        const auto channel = static_cast<LONG>(number(argv[3], 1, 65535));
        const auto id = NET_DVR_Login_V40(&login, &info);
        if (id < 0) fail("camera login");
        const LoginLifetime session{id};

        NET_DVR_JPEGPARA jpeg{};
        jpeg.wPicSize = 0xff;
        jpeg.wPicQuality = 2;
        std::vector<char> image(8 * 1024 * 1024);
        DWORD received{};
        if (!NET_DVR_CaptureJPEGPicture_NEW(id, channel, &jpeg, image.data(),
                                            static_cast<DWORD>(image.size()), &received)) {
            fail("JPEG capture");
        }
        const auto byte = [&](std::size_t i) { return static_cast<unsigned char>(image[i]); };
        if (received < 4 || received > image.size() || byte(0) != 0xff ||
            byte(1) != 0xd8 || byte(received - 2) != 0xff || byte(received - 1) != 0xd9) {
            throw std::runtime_error("invalid JPEG markers or length");
        }
        std::ofstream file(output, std::ios::binary);
        file.write(image.data(), received);
        file.close();
        if (!file) throw std::runtime_error("failed to save JPEG");
        std::cout << "jpeg_bytes=" << received << " path=" << output << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
