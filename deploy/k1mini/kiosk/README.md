# K1 MINI 专用显示服务 v1.3.32

由 install-release.sh 调用。仅支持 kickpi 账户，主机名与配对编号必须同为 scale001 或 scale002。要求 aarch64、1024×600 的 32 位 /dev/fb0、Xorg、libfbdevhw、xfwm4、dbus-run-session 和 wmctrl。首次切换如果本机没有 FBDEV 驱动，需要可用的 APT 源下载 xserver-xorg-video-fbdev。安装器只提取模块，保留系统 Xorg 和原有驱动。后续版本可复用已安装模块。

升级前确认秤空闲。系统保留旧应用目录、显示入口和旧服务配置，在 /usr/local/lib/aiscale-kiosk/standard.* 安装独立副本。95-aiscale-standard.conf 优先于早期 80-fbdev.conf。启动时保留 Xorg 连接，应用启动后关闭屏保与节能。窗口管理器连接失败时最多尝试三次。FBDEV 初始化失败后，下次服务重试可用原生驱动。升级验收要求 FBDEV 日志、tty7 和连续五次检测到 1024×600 AIScale 窗口，否则自动恢复原配置。首次部署没有先前应用可恢复。

## 验收

在 SSH 终端检查以下信息。重启后应显示专用服务、FBDEV、零次服务重试、全屏窗口和禁用节能。启动耗时以通电到现场显示称重页为准，目标 30 秒以内。服务 active 时间不能替代画面时间。另验收触摸、空闲常亮和断网启动。本次升级不更改授权、配对和称重记录。

```sh
systemctl show display-manager -p Id -p DropInPaths -p NRestarts
grep 'FBDEV(0)' /var/log/Xorg.0.log | head
DISPLAY=:0 wmctrl -lGp
DISPLAY=:0 xset q
```

## 手动回退

在空闲时通过 SSH 执行安装成功时打印的 rollback 命令。也可以用下面的命令找到当前版本的脚本。回退会短暂停止显示并恢复上一版应用与启动入口。

```sh
entry=$(sed -n 's/^ExecStart=\(.*\)\/display.sh$/\1/p' /etc/systemd/system/aiscale-kiosk.service.d/95-aiscale-standard.conf)
test -n "$entry" && sudo bash "$entry/switch.sh" rollback
```
