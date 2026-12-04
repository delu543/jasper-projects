# 订阅更新后的固定出口校验

在已有分流的 Clash Verge Rev 上，`scripts/egress_setup.py` 可以为 Claude 的固定节点增加一道本机检查。校验的是目标设备上已经批准的公网 IPv4。普通外网的节点、优先地区、备用地区和国内直连规则沿用该设备的配置。无需购买指定品牌或特定数量的订阅。

## 一次更新怎样生效

1. Verge 按原方式下载订阅。本机服务监视已登记的订阅缓存和有效配置。文件发生变化时，受管连接先等待，校验通过才向应用目的地址发送数据。
2. 服务按实际传输参数找到原节点，忽略显示名称和顺序。协议、服务器、端口或认证参数变化，或者原节点消失，都会关闭受管入口。服务商轮换凭据也需要按新节点重新审核。
3. 隔离的 Mihomo 实例只使用这个节点。它先向选定的 Cloudflare DNS 地址发 HTTPS 出口探测，再经该地址的 DoH 解析 AWS 回显服务并按数字 IP 建立经过证书校验的 TLS 连接。两处都须报告已批准的 IPv4。业务请求沿用相同的节点和解析方式。探测会向 Cloudflare 和 AWS 发送网络请求。
4. 探测失败、超时、结果不一致时，关闭受管连接，包括已经打开的受管隧道。失败后约 20 秒重试，使用中约每 120 秒复查。迁移前仍在使用旧节点的连接，在下一次重新载入时收回。普通外网继续使用自己的节点池。
5. Claude 域名及固定路由的 UDP 先拒绝，浏览器可以退回 HTTPS/TCP。只支持 UDP 的相关功能可能失败。Cloudflare 的两个 DNS 地址在同一住宅线路上也可能具有不同出口，所以只用实际通过校验的一个。不修改普通流量的 DNS；新设备也可以选择[仅拦截常见公网 STUN 的规则](LEAK-PROTECTION.md#公网-stun-的选择)。Chrome/WebRTC、IPv6 和通话仍按各自路径验收。[Mihomo 规则匹配顺序](https://wiki.metacubex.one/en/config/rules/#priority)

## 在目标设备使用

先从实际运行的配置核实规则模式、`claude.ai` 的单节点策略组、专用回环 HTTP 入口、Desktop 和 Claude Code 的代理指向。取得用户独立确认的固定 IPv4，不得把第一次测到的 IP 自动批准。没有基础分流时先走[通用准备与安装](UNIVERSAL.md)。已有可用规则时直接以现有配置为基线，无需重新配置整个网络。

从项目目录执行。macOS 用稳定的 Python 3.9+，Windows 用已安装仓库依赖的本机 Python 环境。下列变量由 Codex 从目标机或用户已有记录填写。

```sh
python3 scripts/egress_setup.py prepare --expected-ip "$APPROVED_IPV4"
python3 scripts/egress_setup.py rehearse
python3 scripts/egress_setup.py start
python3 scripts/egress_setup.py apply
python3 scripts/egress_setup.py verify
python3 scripts/egress_setup.py status
```

Windows PowerShell 的准备命令如下，之后用同一 Python 执行其余动作。网卡别名必须是承载现有节点连接的物理网卡。

```powershell
python scripts/egress_setup.py prepare --expected-ip $ApprovedIPv4 --interface $PhysicalInterface
```

- `prepare` 从本地配置识别具体节点、专用端口和任意数量的可读订阅缓存，分配独立的认证回环端口，并调用本机 Mihomo 检查候选。多个来源包含同一传输时用 `--source` 指定实际来源。独立缓存可以用重复的 `--watch` 增加。非默认路径使用 `--verge-dir`、`--mihomo`、`--state`。每个动作使用同一状态目录。
- 默认只绑定当前生效的卡。若多张卡有意共享完全相同的分流，在准备时对每张额外的卡传 `--card <本机 UID>`。后台刷新被监视的来源不需要切卡。切到未绑定的配置或全局模式会改变覆盖范围。
- 各卡的 Merge 和 Script 都带有已审阅的分流，脚本错误时仍保留固定入口。分流规则、组及 DNS 是准备时生效的策略快照。已有文件型或远程普通 provider 按该 provider 的配置更新；内嵌普通节点仍是快照，调整其名单需重新生成。以后改分流时须审阅并更新这层覆写。旧脚本和原文件均有私有备份。[Verge 2.4.3 覆写顺序](https://github.com/clash-verge-rev/clash-verge-rev/blob/v2.4.3/src-tauri/src/enhance/mod.rs)
- `rehearse` 使用本机真实缓存的副本和临时端口运行两个独立内核。它分别对 claude.ai 和 GitHub 建立 TLS、查询连接链，移除副本中的住宅节点后测试两个受管入口均断开，再还原并重新校验。它只使用临时控制器，GitHub 在该设备走其他策略时，用 `--ordinary-host` 指定既有普通线路的 HTTPS 测试域名。
- `start` 安装本机用户登录启动项。macOS 使用 LaunchAgent，Windows 使用当前用户的 Run 项和同一 Python 环境的 pythonw。后台服务和隔离内核需留在本机。若默认 Cloudflare 地址无法通过，保持待启用，从另一份候选用 `--dns-ip 1.1.1.1` 单独测试；两处回显条件始终相同。
- `apply` 核对备份摘要，在当前内核非强制热加载，不切换系统代理或 TUN。若使用本仓库原有的 macOS DNS 前置服务，还会更新其绑定并在入口空闲时重载。已识别的 macOS 开发命令保护若绑定同一有效配置，会与原摘要核对后一并迁移；其他沙箱按其自身绑定另验。目标机没有这些客户端或未登录时，只报告实际覆盖的入口。
- `status` 显示最近的检查和部署记录。`verify` 通过已认证的校验服务和专用入口实际连接，并从普通入口对 claude.ai 建立 TLS，再在内核按源端口核对连接链。最后还需核对桌面及 CLI 的客户端配置和业务请求，采样普通外网和国内路径。隔离副本注入出口错误、探测超时、节点移除、订阅重新排序和普通池故障，观察已有连接及恢复。两个回显服务的一致性不能证明每个目的地址都观察到了相同源 IP。
- 订阅下载报 403 时，用现有订阅链接分别核对下载状态和服务商公开给出的提示，再用已缓存的真实节点发业务请求。记录二者的数据来源。缓存可用不能证明新订阅已下载，通用权限提示也不能确定具体是哪种后台限制。

## 撤销和适配边界

需要主动撤销时，在相同状态目录下执行 `python scripts/egress_setup.py rollback`。已有更改会先做摘要对照，遇到独立编辑要先人工合并。回滚会恢复受管文件、热加载原配置并停用此次新增启动项。保留本地备份。遇到出口验证失败，默认保持关闭；只有用户决定撤销保护时才恢复原路线。首次获取仓库、读取 Skill、生成候选均不会自动改动现网。

| 环境 | 适用范围 |
|---|---|
| macOS + Clash Verge Rev / Mihomo | 提供准备、登录启动、启用、检查、回滚；基于独立实例验证。设备上需要观察真实客户端和原有连接。 |
| 原生 Windows + Clash Verge Rev / Mihomo | 共享校验逻辑，使用命名管道、用户级启动项和本地物理网卡。Windows 服务生命周期、ACL、TUN 与真实客户端需在目标 Windows 验收。 |
| iPhone、Android 及其他客户端 | 继续使用对应客户端的原生分流与固定节点。尚无已验证的手机常驻双回显校验适配，电脑端通过不能作为手机通过的依据。 |
| Clash 完全退出、未接管的进程或目的地址 | 本工具保护经过指定入口或匹配分流的连接。全系统断网保护需要另行验证。 |

私有状态目录含订阅衍生的节点配置和备份，不应公开分享。跨用户复用时只分发本仓库的源码、文档和 Skill。
