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

完整包包含源码、现场屏、字体、海康 ARM64 SDK 和安装脚本。首次部署在板上通过 Ubuntu 软件源安装系统依赖，需要可访问软件源及 `sudo` 权限。安装程序编译主程序和两个探针，验证命令行和模拟回放，并设置桌面自动登录和现场屏启动。现场设备参数仍由各板的 `~/.config/aiscale-edge` 管理。安装后在空闲时重启，确认开机自动进入 AIScale、HDMI 显示和设备接入。

### 从 GitHub 更新两台设备

发布到 GitHub 的 `main` 后，在 Mac 上运行 `bash deploy/k1mini/update-from-github.sh`。它下载并打印同一个提交号，用首次安装留在板上的 SDK 重新编译主程序和探针，同时更新现场屏。更新包不包含本地未提交的修改。新版构建和回放通过后才切换 `~/.local/share/aiscale-edge/current`；已有图形会话时验证现场屏窗口，并在验证失败时恢复旧版本。

### 产品开机与屏幕常亮

已切换为 `aiscale-kiosk.service` 的设备由 systemd 直接启动 Xorg 和 AIScale，跳过 LightDM。v1.3.30 更新和完整安装均保留现有专用入口。专用服务由系统独立维护，应用包不会在其他设备上自动切换启动方式。只读检查时运行以下命令，确认显示入口是 `aiscale-kiosk.service`，LightDM 未运行且 AIScale 窗口尺寸为 1024×600。若重试计数增加，检查 Xorg 日志和专用服务状态。

```sh
systemctl show display-manager.service lightdm.service -p Id -p ActiveState -p NRestarts
DISPLAY=:0 wmctrl -lGp
```

v1.3.23 的 K1 MINI LightDM 安装及更新流程写入 `/etc/lightdm/lightdm.conf.d/99-aiscale-xorg.conf`，设置板端账号自动进入 XFCE，再由桌面自动启动 AIScale。Xorg 直接启动并关闭空闲屏保与 DPMS。现场屏启动时也关闭 XFCE 屏保和空闲熄屏。更新需要变更系统配置时由板端 `sudo` 授权，安装过程无需重启显示服务。若先前存在同名配置，安装器会备份到相邻的 `.before-aiscale-日期时间` 文件。

验收时在空闲期关机再开机，确认无需输入密码即可进入 AIScale，并空闲至少 15 分钟确认常亮。遇到显示异常可将上面的备份恢复到原路径，或在首次安装该配置时将新文件移出 LightDM 配置目录，再重启 LightDM。显示器自身的待机设置需要在显示器上关闭。

### 4G 开通与验收

统一发布包支持 K1 MINI 上的 Quectel EC200A-EU（USB `2c7c:6005`，AT 接口 03）。板端镜像需包含 `option`、`usb_wwan`、`usbnet` 和 `cdc_ether`，可以内建。应用升级包含开通工具，模组配置在现场按需执行。应用更新时不会自动改写模组配置或重启模组。

在设备本机、业务空闲时执行。串口查询和写入需要 `dialout` 权限，先确认没有其他程序占用模组 AT 口。

```sh
cellular="$HOME/.local/share/aiscale-edge/current/deploy/k1mini/cellular.py"
python3 "$cellular" status
python3 "$cellular" apply
```

`apply` 默认以空 APN 配置 CID 1 并开启自动拨号。专用 APN 用 `python3 "$cellular" apply --apn <发卡方提供的APN>`，执行时将尖括号及其中内容替换为实际值。再次执行无参数的 `apply` 可恢复空 APN。更换 APN 会中断当前 4G 数据连接。工具如果报告已请求切换 ECM，重启模组后重新执行 `apply`。模组配置持久保存在模组中，应用版本回滚后需单独恢复先前的模组设置。

ECM 网卡由 NetworkManager 通过 DHCP 获取地址。需要将其作为后备出口时，在 ECM 网卡已连接后执行 `sudo python3 "$cellular" prefer-wifi`，仅设置当前 ECM 配置的 IPv4 和 IPv6 路由 metric 为 700。保留管理网连接，并在执行前记录该配置原有的 metric 与自动连接设置。该设置在 LAN 和 Wi-Fi 的 metric 小于 700 时生效。相机网口继续使用专用路由。识别到 4G 模组时，首页优先显示 4G 自身的联网状态，鼠标悬停可查看系统实际出口。4G 网卡已连接时，工具绑定该网卡向配置的云平台发起不带凭据的 HTTPS 请求（连接超时 4 秒，总时限 8 秒，探测进程对单个 DNS 服务器等待 1 秒后尝试后续服务器），建立 HTTPS 并收到响应显示 ✓。模组已识别但没有联网网卡显示 ×，网卡已连接但无法确认云平台可达时显示 ?。拔除模组后，首页根据内核路由显示实际出口，先查询 IPv4，无路由时查询 IPv6。显示优先级不改变路由。

验收时记录发布包 SHA-256、屏幕版本、模块的 USB 识别与驱动绑定。在本机关闭 Wi-Fi 后确认屏幕显示 4G、业务接口可达，并验证整机重启后的恢复。两台使用同一份归档。默认 APN 换卡和专用 APN 分别使用对应 SIM 实测。串口工具报告未识别模组时，检查供电、连接以及 `lsusb -t` 的驱动绑定。

### 相机自动对时与名称水印

安装时会检查已配置的海康相机，使用相机专网的板端 IPv4 地址作为对时源，写入北京时间和每 5 分钟 NTP 同步。出厂镜像需在相机专网地址的 UDP 123 上提供已同步的 NTP 服务，例如 `ntpsec`。工具会先检查该服务，配置正确且相机时差在 2 秒内时不写相机。v1.3.28 同时检查右下角相机名称，按板名设为 `scale001` 或 `scale002`，保留日期时间水印。每次变更前会在板端配置目录备份原来的相关参数。安装时相机未接或服务不可用，安装仍可完成，输出中会标出待开通项。

换相机后更新设备配置中的相机 IP、账号和板端密码文件，接好相机专网后运行同一个工具。省略 `--apply` 时只检查状态。

```sh
camera_time="$HOME/.local/share/aiscale-edge/current/deploy/k1mini/camera_time.py"
python3 "$camera_time" --name "$(hostname)" --apply
```

工具默认要求相机路由直连 `end1`。其他专用接口可在板端 `k1mini.conf` 中配置 `CAMERA_INTERFACE`。配置完成后，正常的自动同步由相机与板端 NTP 服务维持。验收应独立抓拍一张新图并比较其水印与板端时间。

### 配对设备凭证

在 `~/.config/aiscale-edge/` 设置 `cloud-url`（HTTPS 云平台来源）及 `device-id`（出厂设备编号）。打开 F1/F2「设备设置」，输入云平台签发的一次性配对码并点击「配对 / 恢复激活」。激活成功后 Key 保存至该目录的 `device-token`，权限为 0600。回复中断后留空点击同一按钮恢复激活。如果换取响应丢失或待激活 Key 已过期，请管理员重新签发配对码。

无界面时在部署源码根目录运行以下命令，配对码通过隐藏输入读取。激活回执丢失时可追加 `--resume`。

```sh
python3 deploy/k1mini/device_pairing.py --config "${XDG_CONFIG_HOME:-$HOME/.config}/aiscale-edge"
```

主程序默认读取同一配置目录的 `device-token`。显式设置的 `AISCALE_DEVICE_TOKEN_FILE` 或旧版 `AISCALE_DEVICE_TOKEN` 可覆盖默认路径。切换到配对签发时，移除启动配置中的旧明文环境变量，或指定指向更新后文件的路径。

板端现场屏启动或配对成功后发送认证心跳，随后每 60 秒发送一次。收到云端回执后更新顶部连接状态和设置中的最近成功时间。Mac 浏览器联调页在页面打开期间按相同周期发送。

### v1.3.31 设备版本上报

现场屏把正在运行的 `DISPLAY_VERSION` 随后台心跳发送至 `POST /api/v2/device/heartbeat`，例如 `{"edge_version":"1.3.31"}`。版本号与秤屏共用同一来源，云端设备列表显示为 `v1.3.31`。断网时仍可按本机授权称重，恢复通信后下一次成功心跳自动上报。上报不修改称重事件或历史记录。Mac 预览不代替实机上报版本。

云端需包含迁移 019 和新版设备列表。旧云端可继续接收心跳，升级后等待一次成功心跳和页面刷新即可核对版本，无需重新配对。未上报过版本的设备显示「—」。回退至旧版 Edge 后，云端保留最近一次已知版本，直到收到新的有效版本或重新激活设备凭据。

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

- 从 v1.3.30 起，已在本机保存授权的 RFID 卡和二维码直接在本地核验，无需等待外网、心跳、授权同步或上传。重启后沿用最后一次有效授权，无 24 小时失效限制。本机授权按云地址、设备编号和配对密钥隔离，换密钥或换设备须先联网取得对应授权。
- 启动时和后台定期刷新设备授权，二维码每 5 秒、RFID 每 60 秒尝试一次。云端禁用但新清单还未成功写入本机时，已授权人员仍可继续称重。超时、HTTP 401/403、服务器故障、清单无效或写入失败均不视为撤销。设备凭据被拒时应检查云端设备状态，补传可能持续积压，需要留意本地空间。
- 成功校验并写入的完整清单替换对应类型的旧清单，包括有效空清单。从下一次核验开始执行新权限，已开始的称重继续完成。单次在线核验成功可补充本机授权，若站点或限重与已有清单冲突，则等待完整清单更新后再持久化。陌生卡补报结果不会撤销其他本地授权。
- 只有本地未命中的身份需要请求云端。未获得授权时不能称重。若陌生卡请求尚未返回，可直接换刷本机已授权的卡，上一笔迟到的回复不会触发称重。称重已开始后，直至完成并移走桶或本次失败前，不接受新的扫码或刷卡。
- 放置负载后扫码。现场屏按高字在前 float32 解码，按克取整，等待连续三次重量均大于 1 kg、未超授权上限、最大与最小相差不超过 300 克，取中位数作为锁定重量。拍照前、期间及拍后每次读数仍须大于 1 kg、未超授权上限，且与锁定重量相差不超过 300 克。完整记录连同原 JPEG 在本机持久入队后才显示重量和 SUCCESS；2 秒后提示 REMOVE BIN，重量降至 ≤1 kg 后自动开始下一笔。
- 数据位于 `${XDG_DATA_HOME:-$HOME/.local/share}/aiscale-edge/weighing/`。本机核验的事件记为 `identity_mode=offline`，在线接口直接核验的事件记为 `online`。保存后立即触发后台上传，另每 5 秒尝试补传，上传与授权清单刷新各自独立。断网或回执丢失时保留原事件编号、记录和照片，仅收到对应提交回执才标记完成。

实机验收时先确认测试卡和二维码已在目标板同步。保留相机直连和称重串口，仅断开外网。断网刷卡完成一笔并卸桶，重启现场屏并确认空秤，再扫码完成第二笔。核对本地待传记录，恢复外网后核对云端两笔各出现一次。停用测试身份并等到新清单同步，重新断网后再次验证已撤销的身份不能称重。断网不会替代本地硬件检查，秤、相机专网和本地存储仍须正常。

现场屏可识别同一次 HID 输入中连续出现的多份完全相同云平台二维码，只发起一次验码。长度错误、分段内容不同或其他格式异常时提示重扫。

## scale001 已确认版本 v1.3.17

本次部署基线及操作规则见 [现场屏说明](deploy/k1mini/bindings/scale001/SCREEN.md)，设备绑定与 HTTP 优先、SDK 备用抓拍见 [相机说明](deploy/k1mini/bindings/scale001/README.md)。[版本清单](deploy/k1mini/bindings/scale001/release-manifest.json)记录已部署文件校验值。设备密码、云端凭据和本地数据库不进入版本库。浏览器预览仅用于调试，不作为板端当前 UI 的验收基准。

```sh
python3 -m unittest discover -s tests/replay -p "*_test.py"
python3 tests/replay/probe_smoke.py
```

### v1.3.21 交易可靠性

事件编号及待提交数据持久化，保存结果不明确时核对/重试同一笔记录。重启后需连续确认卸载；加载、卸载各需三次有效读数，拍照前后及期间复核重量。异常恢复、部署与限制见 [可靠性说明](deploy/k1mini/reliability/README.md)。安全加固仍暂停。

### v1.3.29 RFID 现场登记、离线授权与称重

scale001 和 scale002 共用同一更新包。先部署 Cloud 迁移 018 及 card-snapshot、verify-card-session 接口。所有权限由云端全局管理员维护，设备不提供授权入口。现场屏空闲时可直接刷陌生卡，无需先放桶。成功上报提示「等待授权」。在云端「刷卡管理」填写使用人并手动选择一台或多台设备，授权后放桶重刷。停用或未分配的卡在同步后拒绝。首次上报和后台补报都不会启动称重。

- v1.3.30 已替换 v1.3.29 的逐次联网验证和 24 小时限制。现行规则见[现场屏断网称重与补传](#现场屏断网称重与补传)。
- 授权缓存 card-snapshot.json 使用设备密钥计算 HMAC-SHA256。离线未命中时，card-reports.json 暂存待补报卡号原文，按卡号去重，文件权限 0600。重连每轮最多补报 32 张，收到成功、待授权或明确拒绝后移除。两份文件均位于本地 weighing 数据目录，不得上传到版本库。
- 现场和办公室读卡器都用 USB HID 键盘模式。保留大小写、前导零和重复字符。支持 1 至 128 个可打印 ASCII 字符，首尾不带空格。43 字符及其倍数保留给原二维码协议。使用回车、Tab 或 500 ms 静默分帧。键盘模式只能判断输入内容，无法证明实体卡在场。设备若发送不同格式、重复帧或只支持串口，须先核对读卡器设置。
- 刷卡称重沿用 300 g 复核容差、现场拍照、SQLite 持久队列和断网补传。事件标记 card-v1，元数据不写原始卡号。实机应分别用未授权卡、单台授权卡、双台授权卡及禁用卡测试，断网时保留相机网络，重连检查一笔只上传一次。

### v1.3.30 现场屏中英文提示

| 场景 | 中文 | English |
| --- | --- | --- |
| 已放桶 | 请扫码或刷卡 | SCAN QR / TAP CARD |
| 身份核验 | 验证中 | VERIFYING |
| 读秤与拍照 | 称重中 | WEIGHING |
| 本机已保存 | 称重成功 | SUCCESS |
| 陌生卡上报成功 | 等待授权 | PENDING APPROVAL |
| 未授权 | 未授权，请重试 | ACCESS DENIED / TRY AGAIN |
| 保存失败或待恢复 | 保存失败 | SAVE FAILED |

读取失败、超限、重量不稳定、重量波动超限、拍照超时、抓拍失败和照片无效各有独立提示。称重成功后显示重量，2 秒后提示移走桶。网络状态在顶部显示。已在本机授权的卡或码不会因外网中断收到网络错误。若保存结果不明，禁止再次刷卡启动新记录，卸桶后使用原记录恢复。具体故障及离线测试见[可靠性说明](deploy/k1mini/reliability/README.md)。
