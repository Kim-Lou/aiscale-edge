# scale001 大字现场屏 v1.3.17

2026-12-10 用户确认：本次最终部署基线为 v1.3.17。四个运行文件与本地源码 SHA-256 已逐一核对一致，校验值见 release-manifest.json。保持当前运行及开机启动入口，不为确认版本重启或生成业务记录。

## 当前有效流程（取代下方历史版本的完成判定）

PLACE BIN → 放桶 >1 kg → SCAN CODE → VERIFYING → PLEASE WAIT → 数据和 JPEG 写入本地 SQLite 队列成功 → SUCCESS + 大号重量。

本地提交前不显示重量；身份失败显示两行红色 ACCESS DENIED / SCAN AGAIN，采集或保存失败显示 ERROR，不伪报成功。本地成功后重量数字保留，kg 为右下角小号粗体，SUCCESS 为黑色小提示。SUCCESS 仅表示本地采集和保存成功，不代表云端已入账。

队列上传在后台运行：保存后触发一次，应用运行期间每 5 秒检查，已有上传任务时不并发启动。网络暂时失败保持 pending 自动重试；云端明确拒绝仍按既有机制保留 attention 记录供处理，不无限重试无效事件。二维码缓存刷新失败不再阻止上传。同步结果不覆盖主界面的 SUCCESS。应用重启后复用原持久化队列继续处理，不需要再次扫码补传。

SUCCESS 后只有有效重量读数 <=1 kg 才回 PLACE BIN，读数失败、重复扫码、点击或 ESC 均不提前开始下一笔。主界面不再显示 DONE/SENDING/SENT。旧的重量实时回调不再由现场屏使用。

部署：releases/screen-1.3.16-local-success。回退：releases/screen-1.3.15-gated-weight。未改变数据库结构、校准、相机参数和上传事件编号规则。验证通过：13 项控制器测试（包括本地写入失败不显示重量、重复码单事件、后台断网不撤销本地成功、移桶阈值）与 4 项离线采集测试，Python 语法和 diff 检查通过；实机启动正常。尚未新做一轮现场扫码验收，没有为本次测试额外生成云端记录。

## 历史变更记录（与当前流程冲突处已被上文取代）

2026-12-10：部署至 scale001；界面状态与身份门禁按严格模式验证。用户要求不截屏，实机视觉效果由现场查看。

按最新确认改为无装饰全屏，不显示独立称重屏标题或系统顶栏。顶部同一行显示设备编号、v1.3.3、秤/扫码/相机/云端状态、本机联网状态和设置按钮；底部无说明文字，中间业务提示保持大字英文。设备编号过长时省略显示，悬停可看完整编号。

联网状态每 15 秒异步检测：NetworkManager full→NET ON，none→NET OFF，limited→NET LOCAL，portal→NET LOGIN。unknown 时尝试连接已配置云端域名的 HTTPS TCP 端口（不做账号认证），成功→NET ON，无法确认→NET ?。此检测独立于云端登录/心跳，探测失败不等同设备已断网。

## 操作流程

- 重量小于等于 1 kg：PLACE BIN。每 750 ms 尝试一次只读检测，每次探针最多 4 秒；同一应用内串口互斥，无并发轮询。
- 重量严格大于 1 kg：SCAN；扫描字符进入 500 ms 静默合帧，CHECKING 进行身份核验。上秤检测不是业务称重，不保存记录、不拍照、不上传。
- 只有核验成功才进入 WEIGHING，读取连续三次一致重量，拍照并本地持久化。
- 本地保存后显示 DONE 与重量，1 秒后 SENDING。仅本笔事件队列状态 synced 才显示 SENT；pending 显示 OFFLINE，attention 显示红色 ERROR。
- 无效、未授权或核验失败显示红色 INVALID / RESCAN，不进入正式称重拍照。可立即重新扫码，也可点屏幕重试；3 秒后自动恢复 SCAN 或 PLACE BIN，并重新检测上秤状态。旧回调不能覆盖新一轮核验。
- 采集失败显示红色 ERROR，3 秒后恢复等待；不会伪报 DONE 或 SENT。
- SENT 后移走桶、检测到小于等于 1 kg 时回到 PLACE BIN。ESC 可在非进行中状态清台；F2 或顶部设置按钮打开原设置界面。

“有重量”按用户确认改为按克四舍五入后严格大于 1000 g；未更改标定、去皮或增加去皮阈值。串口不可读时保守显示 PLACE BIN，不进入扫码核验。身份核验沿用现有在线/离线授权机制；已缓存且有效的离线身份仍可称重。本次没有改变二维码协议或云端接口。

## 验证追踪

| 不变量 | 实现 | 验证 |
| --- | --- | --- |
| 空秤不进入扫码、负载状态不生成记录 | presence_grams / presence_finished | 控制器空秤、正重量、归零测试 |
| 识别失败不调用业务称重拍照 | verify_scan 在 verify 成功后才调用 record | 无效格式、403、网络失败及旧轮回调测试 |
| 重复码只进入一个事件 | normalize_qr_scan 与忙状态门禁 | 五份重复码仅调用一次 record |
| 失败三秒恢复，旧回调不覆盖新轮 | retry_ready + generation/stage 检查 | 恢复及核验中不覆盖测试 |
| SENT 必须有本笔云端确认 | event_state(event_id) 查询队列 | pending / attention / synced 分别验证 |
| 采集失败不能伪报完成 | weighing_failed | record 失败不上传测试 |

执行 `python3 tests/replay/field_screen_flow_test.py`（8 项）和 `python3 tests/replay/offline_weighing_test.py`（3 项），以及 Python 语法和 diff 空白检查。测试为模拟控制器测试，不代表新界面已完成现场扫码上传验收；此前本机已验证独立扫码、72.8 kg、拍照和云端入账。本次未为测试创建额外云端记录。

部署目录：`~/.local/share/aiscale-edge/releases/screen-1.3.3-network`。启动入口继续使用 `~/.local/share/aiscale-edge/current/deploy/k1mini/field-screen.py`，自动启动设置不变。上一版位置记录在板端 `screen-update-plan.json`；最初旧版为 `releases/app.D7Kr3bj7`。回退可恢复 current 链接后重启现场屏。设备绑定和密码文件未修改，scale002 未部署。

本轮上一版保留在 `releases/screen-1.3.1-presence`。已通过控制器 8 项回归测试及语法检查；不截图、不产生额外业务记录。

## v1.3.3 联网方式单一标识

仅从已连接且具备 IPv4/IPv6 默认路由的接口中选择，显示优先级 LAN > WIFI > 4G，不修改系统路由优先级。相机专用 end1 无默认路由，不参与。当前实机识别 WIFI。

USB 蜂窝模块按明确驱动、制造商/产品描述或 `~/.config/aiscale-edge/network-types.json` 映射分类。未知通用 USB 网卡不猜测为 LAN 或 4G。可配置如 `{"usb:1234:5678":"4G"}`（示例 ID，必须替换为实机 VID:PID），也支持接口名称键。已知 USB 有线适配器可映射为 LAN。当前 scale001 未接入 4G 模块，其 USB 身份映射与实际 4G 切换尚未实机验证。

有联网确认时显示单个 LAN/WIFI/4G；联网状态未确认时追加 ?。无可分类上网接口时保留 NET 状态。网络检测、状态栏不表示路由配置已调整。增加 2 项自动测试，覆盖优先级、相机排除和通用 USB 映射；8 项流程回归仍通过。回退目录为 `releases/screen-1.3.2-header`。

## v1.3.4 顶栏居中

左侧设备编号及版本号，中央秤/扫码/相机/云端与联网方式状态，右侧设置按钮。使用 GTK 中央容器及等宽两侧区域，使状态组居中；保持单行全屏。部署目录 `releases/screen-1.3.4-centered`，回退目录 `releases/screen-1.3.3-network`。仅布局变更，未改采集与上传逻辑；语法及 diff 检查通过，实际窗口启动确认。按用户要求不截图。

## v1.3.5 操作提示字体

中间操作提示与重量绘制使用已安装的 DS-Digital Bold；顶部导航和设置界面保持原字体。没有重新安装字体。实机 Pango 验证解析为 DS-Digital Bold；fontconfig 命令需要 `fc-match "DS\\-Digital"` 转义连字符，未转义结果不能用于判断字体缺失。部署目录 `releases/screen-1.3.5-digital`，回退 `releases/screen-1.3.4-centered`。语法检查与实机启动通过。

## v1.3.6 主界面指针

称重窗口 realize 后使用 GDK BLANK_CURSOR，隐藏主窗口鼠标指针；触控和按钮点击继续有效，独立设置对话框保留系统默认指针。未更改 Ubuntu 全局鼠标设置。语法及启动检查通过；部署 `releases/screen-1.3.6-cursor`，回退 `releases/screen-1.3.5-digital`。

## v1.3.7 设置快捷键

恢复 F1 打开原设置密码入口，同时保留 F2 与顶部设置按钮，不绕过设置权限。语法和实机启动检查通过。部署 `releases/screen-1.3.7-f1`，回退 `releases/screen-1.3.6-cursor`。

## v1.3.8 上桶阈值

针对空秤残余 0.8 kg，用户确认上桶阈值为严格大于 1 kg。0.8 kg 与 1.000 kg 显示 PLACE BIN，1.001 kg 显示 SCAN；SENT 后同一阈值用于判断桶已移走。只改界面上桶判定，不修改仪表、去皮或实际称重数值。9 项控制器测试通过，含阈值边界；部署 `releases/screen-1.3.8-threshold`，回退 `releases/screen-1.3.7-f1`。

## v1.3.9 最终字体与颜色

取代 v1.3.5 的中间全数码字体方案：操作提示使用 DejaVu Sans Bold，重量读数保留 DS-Digital Bold。提示以统一 100 pt 基准绘制，仅空间不足时缩小，短词不再过度放大。正常及成功均为黑色；失败、离线异常使用红色，重量保持黑色。顶部和设置字体不变。语法、diff 和实机启动检查通过；部署 `releases/screen-1.3.9-fonts`，回退 `releases/screen-1.3.8-threshold`。

## v1.3.10 恢复超大字号

按用户确认取消 v1.3.9 提示字号上限，恢复根据可用区域自动放大：最大宽度约区域的 90%，最大高度约 78%，保持长宽比。操作提示仍为无衬线粗体，重量仍为数码字体，失败红色、其他黑色。部署 `releases/screen-1.3.10-large`，回退 `releases/screen-1.3.9-fonts`；语法及实机启动检查通过。

## v1.3.11 自动采集抓拍入口修复

现场报错仅记录 TimeoutExpired，无法从旧日志确定具体超时环节；该次未生成新的队列记录。发现自动业务采集仍直接调用 SDK，未接入已固化的备用抓拍路径。新增可选 CAMERA_CAPTURE_HELPER，scale001 配置为 /home/kickpi/.local/bin/aiscale-camera-snapshot。调用前核对相机绑定，调用后仅接受本轮成功回执与新 JPEG，拒绝旧图；SDK 失败会由入口切换 HTTP，外层超时 65 秒。不改变身份门禁、称重协议、重量或上传契约。错误日志增加具体子进程、超时秒数与退出码，不打印密码。

验证：4 项离线采集测试与 9 项控制器测试通过；新自动采集调用路径实机生成 30897 字节 JPEG，目录 ~/aiscale-auto-capture-check-2_tfg3vb，未上传业务记录。部署 releases/screen-1.3.11-capture，回退 releases/screen-1.3.10-large；配置备份 ~/.config/aiscale-edge/k1mini.conf.before-1.3.11。完整新版扫码自动上传仍待现场重测，不能将单项抓拍成功当成完整流程通过。

## v1.3.12 重量主显示与移桶复位

用户现场确认 v1.3.11 自动流程已到 SENT。新版有有效重量时，重量读数使用主显示区 86% 的高度区域，状态提示使用 14%。待扫码阶段显示只读上桶重量，正式称重阶段通过本轮样本回调更新数字；完成后保留本笔锁定重量。身份门禁不变，待扫码读数不生成记录。

SENT 后仅在有效读取到 <=1000 g 时自动回 PLACE BIN；>1000 g 或读取失败不复位。SENT 不再通过点击或 ESC 提前清台，防止同桶重复进入下一笔。其余失败恢复保持原规则。11 项控制器与 4 项离线采集测试通过，含 1000/1001 g 边界及读取失败不复位；已部署并确认启动。目录 releases/screen-1.3.12-weight，回退 releases/screen-1.3.11-capture。未产生额外测试云端记录。

## v1.3.13 重量单位布局

重量数字继续 DS-Digital Bold 大字，kg 单独使用 DejaVu Sans 普通字体，基准字号为数字的 26%，置于数字右下方并底部对齐。整体联合测量后等比适配，避免长重量与单位重叠。未改变业务逻辑。部署 releases/screen-1.3.13-unit，回退 releases/screen-1.3.12-weight；语法及启动检查通过。

## v1.3.14 kg 加粗

kg 改为 DejaVu Sans Bold，保留 26% 基准字号及数字右下方底部对齐。语法与实机启动检查通过。部署 releases/screen-1.3.14-bold-unit，回退 releases/screen-1.3.13-unit。

## v1.3.15 扫码前隐藏重量

修正 v1.3.12 的待扫码显示行为：上桶重量仅后台用于 >1 kg 检测，PLACE BIN、SCAN、CHECKING、INVALID 均不显示重量。仅身份核验成功进入 WEIGHING 后，由正式采集样本更新大号数字；DONE/SENDING/SENT 保留本笔结果。移桶 <=1 kg 后复位，再次放桶必须重新扫码。渲染状态门禁和前置状态读数清空同时生效。12 项控制器测试及语法检查通过；部署 releases/screen-1.3.15-gated-weight，回退 releases/screen-1.3.14-bold-unit。

## HTTP 优先抓拍更新（界面仍为 v1.3.16）

当前绑定抓拍入口已改为 HTTP 优先（5 秒网络超时、10 秒外层上限），失败再尝试 SDK（30 秒上限）；应用外层 65 秒上限不变。三次实机完整抓拍耗时 0.62～0.66 秒，未产生业务数据。原日志分析：最近 SDK 抓拍 12～25 秒，本地队列写入独立对照 0.05～0.07 秒，瓶颈为 SDK 路径。备份 ~/.local/bin/aiscale-camera-snapshot.before-http-first；本次没有修改重量、身份门禁、SUCCESS 含义或云端队列。

备用路径验证：临时副本模拟 HTTP 失败后确实执行 SDK；SDK 本次超时返回 124，未伪报成功。SDK 偶发超时未解决，不能声称备用抓拍始终成功。HTTP JPEG 已用板端 GdkPixbuf 完整解码为 768×432。

## v1.3.17 最终英文提示

身份失败显示 ACCESS DENIED 与 SCAN AGAIN 两行红字，禁止进入采集，3 秒后自动恢复等待，可立即重扫。正常流程 PLACE BIN → SCAN CODE → VERIFYING → PLEASE WAIT → SUCCESS；本地保存成功后 SUCCESS + 大号重量保持 2 秒，再提示 REMOVE BIN，重量仍保留。有效读数 <=1 kg 后回 PLACE BIN。移桶提示回调带轮次和状态校验，不覆盖下一轮。后台上传和 HTTP 优先抓拍不变。14 项控制器测试、语法和 diff 检查通过。部署 releases/screen-1.3.17-prompts，回退 releases/screen-1.3.16-local-success。
