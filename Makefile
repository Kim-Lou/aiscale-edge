CXX ?= c++
CXXFLAGS ?= -O2 -Wall -Wextra -Wpedantic
BUILD_DIR ?= build

.PHONY: all
all: $(BUILD_DIR)/aiscale-edge

EDGE_SOURCES := src/app/main.cpp src/adapters/sqlite/outbox.cpp src/adapters/cloud/upload.cpp src/adapters/cloud/jpeg.cpp
EDGE_HEADERS := src/adapters/sqlite/outbox.hpp src/adapters/cloud/upload.hpp src/adapters/cloud/jpeg.hpp

$(BUILD_DIR)/aiscale-edge: $(EDGE_SOURCES) $(EDGE_HEADERS) Makefile
	mkdir -p "$(@D)"
	$(CXX) $(CPPFLAGS) -std=c++17 $(CXXFLAGS) -Isrc/adapters/sqlite -Isrc/adapters/cloud $(EDGE_SOURCES) $(LDFLAGS) -lsqlite3 -lcurl -lturbojpeg -lcrypto $(LDLIBS) -o "$@"

HCNET_SDK ?= ../HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64

.PHONY: probes hcnet-probe
probes: $(BUILD_DIR)/serial-probe
hcnet-probe: $(BUILD_DIR)/hcnet-probe

$(BUILD_DIR)/serial-probe: tools/probes/serial_probe.cpp src/infra/serial.cpp src/infra/serial.hpp Makefile
	mkdir -p "$(@D)"
	$(CXX) $(CPPFLAGS) -std=c++17 $(CXXFLAGS) -Isrc/infra $(filter %.cpp,$^) $(LDFLAGS) $(LDLIBS) -o "$@"

$(BUILD_DIR)/hcnet-probe: tools/probes/hcnet_probe.cpp $(HCNET_SDK)/incCn/HCNetSDK.h $(HCNET_SDK)/MakeAll/libhcnetsdk.so Makefile
	mkdir -p "$(@D)"
	$(CXX) $(CPPFLAGS) -std=c++17 $(CXXFLAGS) -isystem "$(HCNET_SDK)/incCn" "$<" $(LDFLAGS) -L"$(HCNET_SDK)/MakeAll" -lhcnetsdk $(LDLIBS) -o "$@"
