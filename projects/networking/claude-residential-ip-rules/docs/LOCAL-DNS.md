# Claude 专用 HTTPS 的本机 DNS

这个可选功能适用于已配置固定代理的 macOS Claude 桌面端和原生 Claude Code。它让通过专用入口的公网 HTTPS 域名在本机经 Cloudflare 加密解析，再让已有的固定节点连接解析得到的 IPv4。应用仍用原域名验证网站证书。客户端每次跟随 HTTPS 重定向并通过该入口建立新隧道，新的域名都经过相同处理。

如需在本地 Codex 中直接调用，将本项目的 `skills/claude-residential-dns/` 复制到个人技能目录 `~/.codex/skills/claude-residential-dns/`，已有同名技能时先比较版本并保留自定义内容。新会话中可用 `$claude-residential-dns` 请求检查。只安装 Skill 会增加操作说明，实际网络切换发生在下文的 `activate` 步骤。

已有固定分流并需要订阅刷新时持续检查公网出口，请先读[固定出口校验](EGRESS-ADMISSION.md)。下面的原 DNS 前置服务也可独立使用。

## 适用条件

- macOS 用户图形会话、Python 3.9 或以上、系统 Ruby、launchctl 和 lsof 可用。使用路径稳定的 Python，服务在该用户登录时启动。
- 当前生效的 Mihomo 配置有一个只在 IPv4 回环监听、无需认证、直接指向单个远端节点的 HTTP 入口。策略组、混合入口、额外拨号代理须另行评估。由本机正在运行的 Clash 实例确定配置路径，用户的固定公网 IPv4 应有独立的已知记录。未知地址不能靠本次回显自行批准。
- 桌面端已选用可识别的 configLibrary 配置且没有 PAC，原生 CLI 用户设置已指向同一专用代理。保留已有 localhost 例外。发现额外的 CLI 代理例外、冲突代理或未知版本时先核对，保留原用法；已有内网需求不得直接删掉。
- 安装和验证在本地完成。配置源文件可能含订阅凭据，私有备份也可能含客户端设置。公开分享时只提供脱敏结果。

## 分阶段启用

从本项目目录运行，先从用户设备实际配置设置两个变量。以下命令只引用这两个变量；不要照抄他人的端口、节点或 IP。

```sh
/usr/bin/python3 scripts/claude_dns_setup.py prepare --runtime "$ACTIVE_MIHOMO_YAML" --expected-ip "$APPROVED_EXIT_IPV4"
/usr/bin/python3 scripts/claude_dns_setup.py start
/usr/bin/python3 scripts/claude_dns_setup.py verify
```

`prepare` 从桌面端读取原端口，验证入口与节点绑定，并自动选择空闲的新端口。`start` 启动仅本机可用的个人后台服务。这两步都保留应用的当前配置。`verify` 通过新旧入口分别请求 Cloudflare 的 HTTPS 出口回显，并用 BrowserLeaks 的一次性随机域名交叉检查新入口 DNS。两家测试服务会收到对应探测请求。第三方探测不可用时应保留原配置。

先在隔离环境验证真实客户端、跨域下载、localhost、DNS 和专线故障。确认用户已保存并正常退出桌面端，安排 CLI 下次启动使用新配置。然后运行：

```sh
/usr/bin/python3 scripts/claude_dns_setup.py activate
/usr/bin/python3 scripts/claude_dns_setup.py status
```

激活前会再次验证线路，在当前用户私有目录备份两个客户端文件，再合并桌面端代理字段和 CLI 的代理环境字段。保留其他开发设置。应用正常启动后，观察桌面网络辅助进程的连接是否到新端口，再核对 Clash 的专用入口和固定节点。用原生 CLI 独立检查。临时启动参数、合成响应、未登录页面和登录后的模型请求须分别记录。

## 故障与回滚

服务只与原回环专用入口建立上游连接。Cloudflare 的两个 HTTPS 解析地址均走同一入口；首次查新域名多一次解析，成功记录按有效期短暂缓存。查询无结果、目标仅支持 IPv6、专线故障或配置中的节点绑定变化时，对应新连接失败。已缓存的有效地址仍可在缓存有效期内使用。服务没有自行直连或改用其他供应商的逻辑。固定节点配置的指纹可以发现配置变化；服务商在服务器端改变出口时，需要再次运行 `verify` 检查公网回显。

在应用可正常重启时，即使断网也可以恢复。命令可在任意目录运行：

```sh
/usr/bin/python3 "$HOME/Library/Application Support/ClaudeResidentialDNS/claude_dns_setup.py" rollback
```

回滚按字段恢复，保留其他应用设置及私有备份，并停用该用户后台服务。若这些字段另有人改动，工具会停止，先核对当前设置与私有回执再处理。升级已安装版本时，先回滚，再用已审阅的新仓库副本运行 `prepare --upgrade` 并重复验收。

## 覆盖范围

| 路径 | 能验证的效果 |
| --- | --- |
| 进入新端口的 HTTPS 和 HTTPS 下载 | 本机 Cloudflare 加密解析，固定上游只收到数字目标地址。TLS 仍由应用验证 |
| 本地开发 | 通过客户端现有的 localhost 例外访问回环服务。私网、容器和第三方工具按其实际连接单独验收 |
| 绕开该代理的进程、实时媒体、普通浏览器 | 沿用各自网络。此服务不接管系统 DNS、浏览器自选 DoH、IPv6、普通 HTTP 或 UDP，不提供全进程防火墙 |
| Windows、手机 | 本适配器仅支持 macOS。继续使用各自的原有分流和验证流程 |

使用全局模式时，其他程序仍按全局选项计费。Safari/Chrome 检测页可以继续显示其他解析商；解析商名称和网页或 WebRTC 的公网地址是不同观测。保留通话时需在实际通话平台单独测试。

[Cloudflare 加密 DNS 接口说明](https://developers.cloudflare.com/1.1.1.1/encryption/dns-over-https/make-api-requests/)
