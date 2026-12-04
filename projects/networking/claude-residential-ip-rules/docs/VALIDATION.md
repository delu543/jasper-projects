# 验证记录

## 2026-11-14 微软 / Outlook 公共域名增量

- 本机 Node 21 项：20 通过、1 项 Windows 检查跳过；Python 93 项：91 通过、2 项 Windows 检查跳过。
- 新回归验证两个不同的示例固定节点、自定义代理 DoH、13 个新域名的规则位置和去重；从候选中移除新域名及其原有机制生成的 UDP/DNS 项后，与此前生成结果完全一致。普通池、国内分流、TUN、监听器和其他设置没有附带变化。
- 通用清单拒绝与新保护域名冲突的 DIRECT；Shadowrocket / Surge 的离线生成均覆盖新增域名并保留单个固定节点，未增加原生 DNS 能力或设备实测声明。
- Mihomo v1.19.15 的 file-provider 与多来源 inline 快照两种隔离集成均通过。测试使用真正生成的 DOMAIN-SUFFIX 规则，signup.live.com、login.live.com、微软登录、Outlook 和验证码样本走本地假固定上游；固定上游失效时请求失败，不借普通池。原普通地区备用、普通全失效拒绝、本地直连和监听关闭测试仍通过。
- 仅测试回环假上游，没有操作本机现网、真实账号注册、其他设备或公开任何个人节点信息。仓库 Actions 总开关本次读取仍为关闭，因此没有当前提交的云端多系统测试结果，也未修改该开关。

Changed Existing Capabilities：公共保护域名增加 13 个，沿用已有固定出口、DNS 和 UDP 机制；没有移除能力。网络路由测试不证明邮箱注册错误已解除。

## 2026-11-07 合并仓库当前维护版本

- 本机 Python 92 项：90 通过，2 项原生 Windows 检查在 Mac 跳过；Node 19 项：18 通过，1 项 Windows 独立恢复进程检查在 Mac 跳过。
- 新回归：真实存在的内置 Code 根目录被发现；新版本子目录不改变发现结果；目录缺失不虚构；Windows 继续用原生盘点；TCP 固定与 UDP 拒绝共用严格路径范围，不匹配 Codex/共享 Node/Python/相似目录。
- 本机 Mihomo 1.19.15 隔离多来源集成通过：普通美国优先、其他地区接管、全部普通失效拒绝且不借专线、固定路线失败拒绝且不借普通、专用监听关闭后失败、私网直连。
- 新增隔离热加载回归通过：本地普通与专用 HTTP 入口的两条既存 CONNECT 流在 force=false 载入新规则后仍收发成功，连接 ID 保持。测试使用回环 echo、临时端口、TUN/DNS 关闭；不请求服务商或真实 Claude。
- 自动测试定义已迁入合并仓库根目录。发布时读取仓库设置为 `Actions enabled=false`，因此本次没有云端三系统运行结果，也没有擅自修改该开关；维护者启用后才会执行 workflow。后续提交状态见 [Network rules tests](https://github.com/delu543/jasper-projects/actions/workflows/network-rules.yml)。下方旧独立仓库 Actions 链接属于历史证据，不能用于当前提交。
- 本次没有修改发布主机的运行网络、客户端或浏览器政策；没有新增目标 Windows、iPhone/Android/Surge 的实机验收。手机仍是实验适配。CI/假上游/热加载结果不证明真实供应商稳定、永久同出口、全进程树隔离或账号状态。

Changed Existing Capabilities：路径发现补漏、当前 main 安装入口和 CI 生效位置修复；分流策略、节点角色、隐私适配与回退边界不变。个人订阅、路径、出口和历史本机卸载记录未纳入发布。

## 通用角色/多来源版本：2026-10-31

本轮只修改仓库并运行离线/本机隔离测试，没有改生产Mac网络、浏览器、TUN、DNS、手机或真实订阅。

- Python：89项，macOS 87通过、2项Windows专用跳过；覆盖单来源mixed、三来源、仅一节点的拒绝约束、来源改名/哈希漂移、专用来源排除、别名入口去重、未分配角色、未知客户端/格式、DNS输入、移动端WebRTC选项和UDP影响选择、候选保护。
- Node：18项，macOS 17通过、1项Windows专用跳过；旧路由/控制/回退测试保留，新增跨来源快照、活动订阅解耦、过期provider剔除及Claude域名UDP拒绝。
- 原生Mihomo v1.19.15隔离集成：旧file-provider模式和新multi-inline快照模式均通过；全本机假代理、TUN关闭，不下载大测速、不消耗真实套餐。美国优先、跨普通地区切换、普通全失效不借固定节点、Claude固定节点失效、专用监听器退出失败与本地DIRECT分别验证。
- USB使用模拟Documents服务验证schema2清单、版本校验及传输读回；没有连接真实手机。Verge部署桥接测试使用真实Node生成、模拟原生语法检查，确认当前普通profile不需要切到固定节点profile；不把模拟编译称为客户端原生验收。
- 文档UTF-8、相对链接、个人参数/秘密标记和diff检查通过；通用提示词是唯一维护入口，具体平台说明保留为条件分支。

**仍需目标设备验收**：Windows真实服务/Chrome/Claude连接；其他Mihomo客户端原生导入；Android实际VPN与浏览器；iPhone原生引擎、文件共享、VPN、Wi-Fi/蜂窝、DNS/STUN；Surge原生编译和运行。未知引擎无自动写入器。全进程VPN退出隔离、服务商出口长期不变、账号可用性不属于已通过能力。CI执行结果应按本提交SHA查看，不能把旧CI当本提交证据。

### 既有能力的变化

双来源HTTP/file模式、原Mac/Windows客户端与回退、USB边界均保留。新增模式按源快照工作，不自动刷新和扩大节点池；规则/组/DNS替换先审阅。新增Surge是实验原生适配，没有复制第三方代码、安装商业App或宣称已实机。没有删除用户数据或修改其他设备。

2026-10-29，发布前验证；不包含作者的订阅、实际IP、个人路径或日志。

## 已执行

- Node配置单元测试：美国优先分组、普通provider来源隔离、住宅单节点/监听器、入口缺失/重名/改变拒绝、Claude与Codex优先级、TUN及无关监听器保留、幂等、DNS路线、端口冲突和未审阅链式代理拒绝。
- Python测试：私有文件权限、设置校验、客户端保留无关键、清除NO_PROXY旁路、未知客户端不写入、错误出口拒绝、应用失败恢复两个文件、并发修改保护及回滚保护。
- **真实Mihomo v1.19.15隔离集成测试通过**：本机假HTTP代理模拟普通美国、普通其他地区、固定住宅三个独立入口。验证美国优先，美国失败其他地区接管，普通全失败拒绝且住宅请求数不增加，住宅失败不借普通路线，私网直连，专用监听关闭后显式代理请求失败。无需真实订阅，不关闭主Clash。
- 在源Mac真实配置上执行 `init → prepare`，候选通过本机Mihomo语法检查；只读来源、生成私有候选和备份，没有对生产Clash执行apply。

## 未执行与边界

- 本次仓库发布没有把新版通用分组热加载到作者生产环境，也没有替其他电脑完成真实客户端验收。
- 集成测试为避免下载Geo数据，用少量受控域名规则替代完整GEOSITE规则；完整生成配置另做本机语法检查。完整国内/国外数据集分类正确性不由模拟测试证明。
- 本机假代理测试不是住宅供应商稳定性、真实出口、账号状态或全进程树隔离的证明。
- 未进行真实生产断网、付费模型调用、浏览器登录、系统过滤器启用或客户端强制退出。

可复现命令见README，实际部署还须按SETUP.md完成当地网络和客户端验收。


## 2026-10-29 防泄露与费用分流修订

- 9 项 Node 配置测试、12 项 Python 测试通过。新增：ChatGPT 默认普通/住宅显式选择、已启用 TUN 的两种 DNS 传输、浏览器策略备份/并发修改拒绝、Mac 安装器在 Windows 修改前停止。
- 本机 Mihomo 1.19.15 隔离集成通过：普通美国优先、美国失败去其他普通地区、全部普通失败不借住宅、Claude住宅失败不走普通、专用代理关闭后请求失败、本地 DIRECT、ChatGPT 默认普通。
- 本机 Chrome 实测：设置 WebRtcIPHandling 并由用户重新加载政策后，同一页面 9 个国内/海外 STUN 检测全部显示未检测到 IP 泄露，页面 HTTP 出口仍是普通订阅。不是将检测域名改走住宅。未做 Windows 实机测试。
- 系统 DNS UDP/TCP 对 Claude 域名均返回 fake-IP；普通浏览器的 DNS 检测观察到普通节点地区递归解析器，没有观察到本地运营商解析器。这是有范围的样本，不是全部 DNS 永久无泄露证明。
- 住宅网络可用性与防泄露分开验收：节点入站 TCP 不可达时不能把账号暂停归咎于泄露，也不能宣称修复策略已恢复住宅服务。

## Windows扩展（2026-10-29，本次新增）

- 本地12项Node测试通过：含实际IPC HTTP往返、Windows路径转义和严格DNS配置；原有住宅无备用/普通fallback保持。
- Python增加Windows配置、注册表事务/冲突、DNS审计失败、运行中客户端拒绝、默认Chrome和DNS前置条件测试。Windows真实注册表测试只操作独立测试键，不触碰产品政策；Mac上明确跳过。
- 本机Mihomo隔离故障回归通过：US优先、其他普通备用、全部普通失效拒绝、不借住宅、住宅失效拒绝、专用监听关闭失败、私网直连。
- CI扩展到Windows/macOS/Linux；目标Windows的Verge服务/TUN、Chrome政策加载、STUN/DNS和Claude真实连接仍需现场验收。任何CI通过都不表示账号恢复或全进程强隔离。

Changed Existing Capabilities：安装器从Mac-only扩展平台分派；Windows明确选择TUN时可启用，已开启时增加strict-route；Chrome的DNS政策只在已验收的TUN前提下改变。Mac已有配置不自动更新；本次未修改作者运行网络。

## 通用化与TUN安装顺序修订

本节取代前版“初始化可直接启用TUN”的默认流程：先检查可用系统代理，默认不启用TUN/不改Chrome DoH。TUN改为可选独立试验，并始终恢复基线；Windows独立进程与假内核命名管道回归验证超时恢复路径，实际网络驱动/远程设备根因仍须现场检查。

回归覆盖：端口占用与复用、普通本地订阅、非VLESS节点、非US出口国家、无Codex、domain-only空正则防护、地区/DNS个性化、Chrome默认无DNS改动、基线失败停止、超时恢复与备份冲突。原住宅失败拒绝/普通跨地区fallback继续用隔离Mihomo验证。模板保留空个人字段，不能直接应用。

Changed Existing Capabilities：端口由默认常量改为自动选择且稳定保存；Windows的TUN/DNS全面验收从安装必需改为后续可选；固定住宅不自动换节点、数据保留和逆序回退不变。
# 2026-10-29 手机/USB 实验版本（未手机验收）

- Python：54 项，53 通过、1 项原生 Windows 注册表检查在 Mac 跳过；其中新增手机/USB 23 项通过。
- Node：16 项，15 通过、1 项 Windows 独立恢复进程检查在 Mac 跳过。新增无 require/文件系统环境的 Verge 脚本回归。
- 隔离 Mihomo 集成：普通美国优先、其他地区回退、普通全失效不借住宅、住宅失效拒绝、专用监听关闭失败、国内私网直连通过；没有改变生产网络。
- USB 依赖：独立 Python 3.12.14 / OpenSSL 3.5.8、pymobiledevice3 11.48.0 导入与调用签名核对通过。没有发起真实设备配对、导出或写入。
- 模拟 USB：只选 USB、歧义拒绝、Documents 路径/文件类型/大小、版本漂移停止、传输读回、损坏回执、重复写入拒绝、无共享不退回完整容器。
- 未验证：iPhone Shadowrocket 2.2.93（3488）的 Documents 共享、实际节点导出格式、原生编译/分组/DNS/STUN、真实故障与回滚；用户选择之后再连接手机。
- 本增量作为实验版本发布，手机实机验收另行进行。各提交的跨平台 CI 状态见 [GitHub Actions](https://github.com/delu543/claude-residential-ip-rules/actions/workflows/test.yml)，不能把旧提交的 CI 结果用于新提交。上述离线结果及 CI 通过均不可作为手机全自动安装或防泄露成功证明。

## 2026-10-30 Windows 主机 + iPhone 顺序扩展

- 本地 Python 68 项：66 通过，2 项原生 Windows 注册表/PowerShell 语法测试在 Mac 跳过；Node 16 项：15 通过，1 项 Windows 恢复进程测试在 Mac 跳过。
- 新增覆盖：Apple 服务/依赖失败与无手机区分、USB 指纹隐私、Windows 后端平台支持、全部 Code 代理环境回读、Chrome 缺项/机器政策覆盖、工作流中断与旧成功失效、桌面检查失败不操作手机、UTF-8 及私有事件回执、健康 TUN 保留。
- CI 新增 Windows/macOS 真实安装固定 USB 依赖并导入后端，不连接设备。每个提交结果见 [Actions](https://github.com/delu543/claude-residential-ip-rules/actions/workflows/test.yml)。
- 无新代理内核语义变化，保留前版隔离 Mihomo 证据；本轮未对当前 Mac 执行网络 apply、TUN/系统代理/DNS 改动或手机操作。
- 未验证：目标 Windows 的真实 Apple 服务/配对、Shadowrocket 共享和导出格式、手机导入/VPN、两台目标设备的真实 DNS/STUN/客户端及故障恢复。提示词与工具不等于这些实机验收。

Changed Existing Capabilities：Windows 检查由路由/联网扩展为所选组件回读；Mac-only USB 平台限制替换为 Windows/macOS 支持。无其他能力删除。

## 2026-10-30 准备清单与执行提示词更新

- 本次仅更新文档和代理执行指令，运行代码、依赖版本及网络规则不变；已有代码测试证据继续适用，新提交CI结果另见Actions。
- 检查新增/修改文档的UTF-8、相对链接、私人参数和diff格式；入口已接入README、AGENTS、Windows与两阶段流程。
- 核对执行顺序：缺依赖先补齐、健康环境复用、系统确认后续接、手机未连接先完成电脑、无共享改正式导入、安装后验证以及配置/实测证据分开。
- 未在当前电脑安装新软件或修改网络；没有增加Windows/iPhone实机验收结果。自动补齐由目标本地Codex按授权执行，doctor仍为只读检查。

Changed Existing Capabilities：准备清单成为实施前置步骤，提示词明确自动补齐与持续执行；无代码改动或功能删除。

## 固定出口刷新保护

`python -m unittest discover -s tests` 覆盖传输指纹、保留规则优先级、脚本抛错后的覆写、校验等待、出口不符或超时、已建立连接的关闭、恢复及部分写入失败时回退。Node 测试覆盖可选的公网 STUN 匹配器。已有 Mihomo 集成测试继续覆盖普通节点地区切换、专线失败、国内直连和热加载。

本次在 macOS 的临时 Verge 目录用两份真实订阅缓存跑通了新版 `prepare → rehearse → apply → verify → rollback`。隔离内核实测了受保护的域名和专用入口、另一路普通 HTTPS、删除固定节点、恢复，以及回滚文件的摘要。未重载日常使用的 Clash。该测试不含真实 GUI 自动刷新事件、Windows 登录启动、手机、登录后的模型调用或语音。

其他设备可先用 `python scripts/egress_setup.py rehearse` 复验本机准备的候选。记录缓存来源和下载状态，私有凭据以及出口 IP 只保存在本机。
