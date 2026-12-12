# AIScale Edge

AI 称重机上位机的 C++ 工程。目标部署环境为 K1 MINI 上的 Ubuntu ARM64。当前提供设备探针以及用于模拟联调的 SQLite 待传队列和 v2 同步命令。

## 构建

使用支持 C++17 的编译器、Make、SQLite（3.38 及以上，启用 JSON）、libcurl、TurboJPEG 和 OpenSSL 开发文件。Ubuntu 可安装 `libsqlite3-dev`、`libcurl4-openssl-dev`、`libturbojpeg0-dev` 和 `libssl-dev`。在目标板或本机运行：

```sh
make
./build/aiscale-edge --help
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

每次本地修改现场屏，都同步递增 `deploy/k1mini/field-screen.py` 中的 `DISPLAY_VERSION`。同一版部署到多台设备时沿用同一个版本号。更新并重开界面后，可在首页右上角和 F2「设备设置」核对现场屏版本。

### scale001 和 scale002 完整部署

从能通过 SSH 登录两台板的 Mac 终端进入项目目录，打包一次，再用同一个包部署两台：

```sh
bash deploy/k1mini/package-release.sh full /tmp/aiscale-full.tgz
bash deploy/k1mini/rollout-release.sh full /tmp/aiscale-full.tgz
```

完整包包含源码、现场屏、字体、海康 ARM64 SDK 和安装脚本。首次部署在板上通过 Ubuntu 软件源安装系统依赖，需要可访问软件源及 `sudo` 权限。安装程序编译主程序和两个探针，验证命令行和模拟回放，并设置桌面自动登录和现场屏启动。现场设备参数仍由各板的 `~/.config/aiscale-edge` 管理。安装后重新登录图形桌面或在空闲时重启，确认 HDMI 显示和设备接入。

### 从 GitHub 更新两台设备

发布到 GitHub 的 `main` 后，在 Mac 上运行 `bash deploy/k1mini/update-from-github.sh`。它下载并打印同一个提交号，用首次安装留在板上的 SDK 重新编译主程序和探针，同时更新现场屏。更新包不包含本地未提交的修改。新版构建和回放通过后才切换 `~/.local/share/aiscale-edge/current`；已有图形会话时验证现场屏窗口，并在验证失败时恢复旧版本。

### 配对设备凭证

在 `~/.config/aiscale-edge/` 设置 `cloud-url`（HTTPS 云平台来源）及 `device-id`（出厂设备编号）。打开 F1/F2「设备设置」，输入云平台签发的一次性配对码并点击「配对 / 恢复激活」。激活成功后 Key 保存至该目录的 `device-token`，权限为 0600。回复中断后留空点击同一按钮恢复激活。如果换取响应丢失或待激活 Key 已过期，请管理员重新签发配对码。

无界面时在部署源码根目录运行以下命令，配对码通过隐藏输入读取。激活回执丢失时可追加 `--resume`。

```sh
python3 deploy/k1mini/device_pairing.py --config "${XDG_CONFIG_HOME:-$HOME/.config}/aiscale-edge"
```

主程序默认读取同一配置目录的 `device-token`。显式设置的 `AISCALE_DEVICE_TOKEN_FILE` 或旧版 `AISCALE_DEVICE_TOKEN` 可覆盖默认路径。切换到配对签发时，移除启动配置中的旧明文环境变量，或指定指向更新后文件的路径。

板端现场屏启动或配对成功后发送认证心跳，随后每 60 秒发送一次。收到云端回执后更新顶部连接状态和设置中的最近成功时间。Mac 浏览器联调页在页面打开期间按相同周期发送。

### Mac 浏览器联调

在项目根目录运行 `python3 -B preview/server.py`，访问 `http://127.0.0.1:18765/`。浏览器预览连接 AIScale 云平台，使用独立于板端的预览配置目录。可用 `--config` 指定另一目录。设置入口使用浏览器预览调试密码，K1 MINI 上的 GTK 现场屏继续使用板端设置 PIN。

### 主程序和探针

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

随附 D056 手册的首测候选参数为 `19200 / 8N1 / 站号 1 / 功能码 3 / 偏移 518 / 数量 2`，对应 float32 测量值。long 的起始偏移为 1542。核对到货仪表配置后再填写。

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

探针用于现场采集证据。现场屏的单次采集使用已验证的 D056 float32 配置，换仪表后先重新核对读数格式及重量稳定条件。


## 模拟称重与 v2 同步

将符合云端 v2 契约的 `metadata.json` 与对应 JPEG 交给命令行。SQLite 文件位于独立持久目录，数据库和辅助文件由当前用户管理。通过部署环境注入 `AISCALE_DEVICE_TOKEN`。

```sh
./build/aiscale-edge enqueue "$DB_PATH" metadata.json photo.jpg
./build/aiscale-edge status "$DB_PATH"
./build/aiscale-edge sync-once "$DB_PATH" "$CLOUD_ORIGIN"
./build/aiscale-edge status "$DB_PATH"
```

`CLOUD_ORIGIN` 使用 HTTPS 的主机与可选端口。端到端模拟允许 `http://127.0.0.1:端口`。上传启用 TLS 服务端验证。 `sync-once` 每次尝试一笔，收到与当前事件匹配的 200 或 201 提交回执后标记已同步。超时、断网、回执错误或鉴权失败保留待传。400、409、413、422 将原记录保留在待人工处理状态。同步退出码非零时查看终端诊断及 `status` 中的计数。

Edge 发送前处理 JPEG，上传文件最多 500,000 字节，长边最多 1536 像素。按需降低 JPEG 质量和分辨率，已足够小的图可保留原 JPEG。原图留在 SQLite；首次发送前另存上传版本，按该版本重填 `photo_size_bytes` 和 `photo_sha256`，重试复用同一份字节。压缩失败时记录保留待传并输出错误。升级前已提交到云端但丢失回执的旧记录，如果升级后图片内容变化，重试会进入待人工处理状态并返回 409。

上述命令也可用于手工检查本地队列。模拟测试方法见 [AIScale Cloud](../aiscale-cloud/docs/README.md#验证)。


## 现场屏断网称重与补传

先部署支持 `/api/v2/device/qr-snapshot` 和 `/api/v2/device/verify-qr-session` 的云端，再更新 Edge。设备须已配对。部署现场屏前，在 `k1mini.conf` 配好稳定的称重串口路径、已验证的 D056 只读参数及相机通道。现场屏用户须能直接打开称重串口，且相机密码文件 `~/.config/aiscale-edge/camera-password` 权限为 `600`。

- 设备启动后及后台每 5 秒尝试更新设备专属二维码清单。只有已同步、已授权的码可以断网使用。清单仅存码值摘要，并与云地址、设备编号和当前设备凭据绑定；更换配对密钥后须先联网重新拉取。
- 每次扫码先请求在线验码。云端明确拒绝时本次立即拒绝并清除该码的本机授权，设备凭据被拒绝时清除整份缓存。只有网络连接失败时才查缓存。断网期间使用最后一次有效清单，云端的变更首次能通信时生效。
- 放置负载后扫码。现场屏按高字在前 float32 解码，按克取整，等待连续三次相同且在设备量程内的正重量，然后抓拍。完整记录连同原 JPEG 在本机持久入队后才显示重量和 SUCCESS；2 秒后提示 REMOVE BIN，重量降至 ≤1 kg 后自动开始下一笔。
- 数据位于 `${XDG_DATA_HOME:-$HOME/.local/share}/aiscale-edge/weighing/`。后台每 5 秒尝试补传，与主界面完成状态及二维码缓存刷新独立。只有收到对应事件的提交回执才标记完成。云端停用二维码会阻止下一次授权，断网期间已完成的记录仍按原事件编号补传。

实机验收时先在线签发并验证一个测试码，再暂时切断板到云端的网络并保留相机直连。断网完成一笔，重启现场屏并核对待传记录，恢复网络后核对云历史中只有一笔。随后禁用该码并扫码，核对联网拒绝，用第二轮断网验证缓存中的旧授权没有恢复。

现场屏可识别同一次 HID 输入中连续出现的多份完全相同云平台二维码，只发起一次验码。长度错误、分段内容不同或其他格式异常时提示重扫。

## scale001 已确认版本 v1.3.17

本次部署基线及操作规则见 [现场屏说明](deploy/k1mini/bindings/scale001/SCREEN.md)，设备绑定与 HTTP 优先、SDK 备用抓拍见 [相机说明](deploy/k1mini/bindings/scale001/README.md)。[版本清单](deploy/k1mini/bindings/scale001/release-manifest.json)记录已部署文件校验值。设备密码、云端凭据和本地数据库不进入版本库。浏览器预览仅用于调试，不作为板端当前 UI 的验收基准。

```sh
python3 -m unittest discover -s tests/replay -p "*_test.py"
python3 tests/replay/probe_smoke.py
```

### v1.3.21 交易可靠性

事件编号及待提交数据持久化，保存结果不明确时核对/重试同一笔记录。重启后需连续确认卸载；加载、卸载各需三次有效读数，拍照前后及期间复核重量。异常恢复、部署与限制见 [可靠性说明](deploy/k1mini/reliability/README.md)。安全加固仍暂停。
