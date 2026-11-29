# AIScale Edge

AI 称重机上位机的 C++ 工程。目标部署环境为 K1 MINI 上的 Ubuntu ARM64。本版交付可独立运行的设备探针，用于首次硬件联调。主程序入口仍为工程骨架。

## 构建

使用支持 C++17 的编译器和 Make。在目标板或本机运行：

```sh
make
./build/aiscale-edge
```

## 目录

| 目录 | 责任 |
| --- | --- |
| `src/app` | 程序入口，组装业务与设备适配实现 |
| `src/core` | 称重会话、结果配对及业务依赖的接口 |
| `src/infra` | 时钟、日志及串口传输等基础能力，可在验证后提取到共用底座 |
| `src/adapters/vguang`、`d056`、`hcnet` | 微光扫码器、D056 仪表及海康抓拍 |
| `src/adapters/sqlite`、`cloud` | 本地事件持久化及云端同步 |
| `config`、`deploy/k1mini` | 配置模板和 K1 MINI 部署配置 |
| `tools/probes`、`tests/replay` | 实机探针和协议回放样本 |

业务层通过接口使用设备、存储和云端能力。厂商 SDK、串口名称及板卡配置由适配与部署层管理。海康 ARM64 SDK 和微光资料引用同级目录中的现有资产。

首轮分别验证微光上报、D056 实际读数及海康单张 JPEG，再接入一笔扫码到云端的称重事件。接口参数以样机确认结果为准。

[AI 称重机产品设计](../AI称重机产品需求与系统设计.md) · [ARM 上位机底座设计](../../ARM上位机底座架构设计.md)

## 首次硬件联调

保留项目与同级 `HCnetARM` 目录结构，将源码及厂商 ARM64 SDK 一起传到 K1 MINI。在 Ubuntu ARM64 上准备 Make、支持 C++17 的 G++ 及运行时依赖。探针以前台命令运行，分别确认三路设备后再接入称重会话。运行前确认端口映射、电平、供电和串口访问权限。不要同时运行占用相同串口的程序。

```sh
uname -m
make all probes hcnet-probe
```

### 从 GitHub 部署及更新

在 K1 MINI 的 Ubuntu ARM64 上准备 Git、Make、G++ 和 Python 3。私有仓库先配置只读 SSH 部署密钥。海康 SDK 另行复制到板上，保留 `incCn`、`MakeAll` 及其组件目录。

```sh
git clone git@github.com:Kim-Lou/aiscale-edge.git
cd aiscale-edge
mkdir -p "$HOME/.config/aiscale-edge" "$HOME/aiscale-captures"
cp config/k1mini.conf.example "$HOME/.config/aiscale-edge/k1mini.conf"
```

编辑配置，按实物填写参数。将 `CAPTURE_DIR` 设为刚创建的抓拍目录的绝对路径。如果 SDK 未按默认同级目录部署，填写其绝对路径。配置是本机受信任的 Bash 文件，密码在探针提示时输入。

```sh
cfg="$HOME/.config/aiscale-edge/k1mini.conf"
# 加载 SDK 路径供编译及更新使用。
source "$cfg"
export HCNET_SDK
./deploy/k1mini/build.sh

# 后续更新。仅快进，保留本机配置及照片。
./deploy/k1mini/update.sh

# 分别联调，按提示使用测试码或相机密码。
./deploy/k1mini/probe.sh scan "$cfg"
./deploy/k1mini/probe.sh weight "$cfg"
./deploy/k1mini/probe.sh camera "$cfg"
```

在维护时段执行更新。脚本从 GitHub 拉取当前跟踪分支并编译，拒绝带本地改动的工作区。每次构建输出提交号。本阶段以前台独立运行探针为交付目标，业务常驻服务在称重闭环完成后部署。

### 微光扫码

按实物配置填入端口、波特率和串口格式。运行后等待模式设置应答，再用测试二维码扫码。

```sh
./build/serial-probe scan "$SCAN_PORT" "$SCAN_BAUD" "$SCAN_FORMAT"
```

探针发送 v3.0 的 `0x31 / 0x81` 配置命令，成功后最多等待 60 秒，校验 XOR 并只接收 `0x33 / 0x10` 扫码来源。成功打印码值长度和十六进制内容。只用测试码，避免在联调记录中保存真实身份凭证。重新启动探针会重新配置模式。成功标准为收到配置应答，且读到的字节与测试二维码一致。

### D056 读重

当前实现 Modbus RTU，只发送读保持寄存器或输入寄存器功能码 3、4。先根据到货版本手册及仪表配置确认 RS232、模式、端口、串口格式、站号、功能码、起始地址和寄存器数量。起始地址用十进制协议偏移。支持串口格式 `8N1`、`8E1`、`8O1` 及对应双停止位。变量须由联调人员设置为实测配置。

```sh
./build/serial-probe weight "$SCALE_PORT" "$SCALE_BAUD" "$SCALE_FORMAT" \
  "$SCALE_UNIT" "$SCALE_FUNCTION" "$SCALE_START" "$SCALE_COUNT"
```

探针按一次请求读取数据，验证站号、功能码、长度与 CRC，并输出原始寄存器数据。联调保存空载和不同砝码下的仪表显示与原始数据，核对字节序、符号、小数位、单位和稳定标志，再冻结重量转换。若实物工作于 ASCII 主动上报模式，须先确认协议路线。本探针不写仪表寄存器，不执行置零或标定。

### 海康 JPEG 抓拍

使用具备抓拍权限的相机账号，并按实机配置填写地址、SDK 服务端口及通道。以下命令在 Bash 中执行，密码通过终端隐藏输入。输出目录须可写，每轮选择新文件名。

```bash
export HCNET_LIB_DIR="$PWD/../HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64/MakeAll"
export LD_LIBRARY_PATH="$HCNET_LIB_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export AISCALE_CAMERA_USER="$CAMERA_USER"
read -r -s -p 'Camera password: ' AISCALE_CAMERA_PASSWORD
printf '
'
export AISCALE_CAMERA_PASSWORD
timeout 30s ./build/hcnet-probe "$CAMERA_HOST" "$CAMERA_PORT" "$CAMERA_CHANNEL" ./test-capture.jpg
unset AISCALE_CAMERA_PASSWORD
```

探针使用 `NET_DVR_Login_V40` 和 `NET_DVR_CaptureJPEGPicture_NEW` 取图，检查大小和 JPEG 首尾标记。成功后用看图工具验证图像可解码，并在移动标识物的情况下连续执行两次，确认每次画面对应当次请求。失败输出 SDK 错误码和失败阶段。若构建时覆盖 `HCNET_SDK`，运行时也使用该版本的库及其完整组件目录。

## 离线验证与需求对应

```sh
make all probes
python3 tests/replay/probe_smoke.py
```

| 目标 | 现有验证 | 实机待验证 |
| --- | --- | --- |
| 扫码 A1 | 伪终端覆盖模式命令、应答、非扫码来源、坏校验、分段与连续报文 | 实际端口、电平、所用输出模式和重启重连 |
| 称重 A2 | 伪终端覆盖只读请求、合法响应、坏 CRC 与仪表异常 | D056 选配和寄存器映射、砝码、单位和稳定性 |
| 抓拍 A3 | 使用项目内 ARM64 SDK 头文件完成 C++ 语法检查 | Ubuntu ARM64 链接、依赖加载、登入、抓拍、解码和画面时效 |

首版探针以现场采集证据为交付目标。重量稳定判定、会话配对、SQLite 持久化和云端上传留待设备契约冻结后接入。
