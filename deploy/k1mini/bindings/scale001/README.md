# scale001 摄像头绑定

状态：2026-12-10 已部署并实机验证独立抓拍。本文件为本次设备绑定的现场记录；不代表扫码称重业务链路已验收。

| 项目 | 已验证值 |
| --- | --- |
| 主机 / SSH | scale001 / kickpi@192.168.1.121 |
| 相机地址 / MAC | 192.168.1.64 / b0:ff:0d:55:dd:87 |
| 板端网口 / 源地址 | end1 / 192.168.1.63/32 |
| NetworkManager 配置 | aiscale-camera，autoconnect=yes，192.168.1.64/32 专用路由 |
| SDK / 通道 / 用户 | TCP 8000 / 1 / admin |
| HTTP 备用接口 | /ISAPI/Streaming/channels/101/picture，Digest 认证 |
| 已验证程序 | ~/aiscale-edge/build/hcnet-probe，aarch64 |
| 程序 SHA-256 | c7beed7e221c08f29ec6c5436278f127c162e203f4db958c22712f15503e0c7d |
| SDK 目录 | ~/HCnetARM/HCNetSDKV6.1.11.30_build20260805_ArmLinux64/MakeAll |

## 使用

在 scale001 执行，无须 sudo 或重复输入密码：

```bash
~/.local/bin/aiscale-camera-snapshot
```

密码仅保存在板端 `~/.config/aiscale-edge/camera-password`，所有者 kickpi、权限 600，不写入本记录或命令参数。绑定信息保存在同目录 `camera-binding.json`；`k1mini.conf` 同步保存地址、端口、通道、用户、SDK 和照片目录。

脚本与本目录 `aiscale-camera-snapshot` 一致。它核对主机名、路由源地址和相机 MAC，使用 flock 防止本入口并发执行，生成独立照片目录。HTTP 优先，单次网络超时 5 秒、外层最多 10 秒；失败则切换 SDK，最多等待 30 秒。成功写入 `camera-last-photo`，状态写入兼容现场屏的 `camera-capture.state`。失败返回非零，最新成功照片路径不更新；调用方必须先检查退出码及本轮状态，不能把旧照片视为本轮成功。

每次输出位于 `~/aiscale-captures/capture-<UTC时间>.<随机后缀>/`，包含 `capture.jpg`、主机时间、路由、邻居、SDK 日志和 `method.txt`。目录时间是 UTC；北京时间为 UTC+8。相机画面时间仍为 2000 年，不可作为业务时间。

## 验证与约束

| 合同 / 不变量 | 实现与证据 | 结果 |
| --- | --- | --- |
| 主机与相机绑定 | 主机名、end1 源地址、MAC 检查；现场网络探测 | 通过 |
| 密码本机保存 | 600 权限及所有者检查；实机无需输入密码抓拍 | 通过 |
| SDK 新抓拍 | 2026-12-10 11:24 北京时间；capture-20261210T032406Z.YSm7QU；照片取回可正常显示 | 通过 |
| SDK 失败可切换 HTTP | 临时副本强制 SDK 失败；capture-20261210T032450Z.REqmud，返回 0 | 通过；未修改正式入口模拟失败 |
| 并发不重复触发 | 持锁调用返回 6 | 通过 |
| 错误不伪报成功 | 首次兼容性检查失败和 SDK 超时均记 failed，退出非零；ping 参数已修正 | 通过 |
| 其他业务不受修改 | 未改称重、扫码、固件、云端提交或相机校时 | 无相关变更 |

已执行 Bash 语法检查。未执行重启验收、完整扫码称重联动或相机校时。SDK 偶发超时根因未解决，由 HTTP 备用路径处理。本入口的 MAC 校验是局域网设备匹配，不是防伪认证。绑定仅配置在 scale001，不会禁用其他设备对相机的访问。

## 回退与维护

板端备份目录：`~/.config/aiscale-edge/camera-binding-backup-20261210T032109Z/`，含旧 `k1mini.conf`、密码文件和抓拍入口；权限受板端用户保护。回退时恢复旧配置和入口，密码应使用当前相机有效密码，不应盲目恢复历史密码。此次未改 NetworkManager 路由。

部署升级若覆盖 `~/.local/bin/aiscale-camera-snapshot`，需重新安装本目录入口并复测。换板、换相机、修改通道或 SDK 时重新核验并更新本绑定记录，不应直接沿用。

## HTTP 优先更新（2026-12-10）

自动与手动抓拍均通过同一绑定入口，已切换为 HTTP 优先、SDK 备用。每轮保存 http.log、method.txt、capture-ms.txt；失败保留相应退出码，绝不回用旧图。三次 HTTP 实机完整入口耗时 0.619/0.664/0.662 秒，其中 HTTP 取图为 0.104/0.169/0.127 秒。测试未入账或上传。备份为 ~/.local/bin/aiscale-camera-snapshot.before-http-first。界面版本仍为 v1.3.16，无需重启界面。

备用路径验证：临时副本模拟 HTTP 失败后确实执行 SDK；SDK 本次超时返回 124，未伪报成功。SDK 偶发超时未解决，不能声称备用抓拍始终成功。HTTP JPEG 已用板端 GdkPixbuf 完整解码为 768×432。
