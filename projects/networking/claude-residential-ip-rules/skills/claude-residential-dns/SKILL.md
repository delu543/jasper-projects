---
name: claude-residential-dns
description: 核对 Claude 固定出口、订阅更新断连保护和专用 HTTPS 的 Cloudflare DNS。适用于已有分流的 Clash Verge 桌面设备；可分别审计、准备、隔离验收、启用或回滚。
---

# Claude 固定出口与专用 DNS

维护源为 [jasper-projects 中的网络子项目](https://github.com/delu543/jasper-projects/tree/main/projects/networking/claude-residential-ip-rules)。从目标设备的仓库副本运行脚本，先读根和子项目的 AGENTS.md。用户只要求审计时读取状态即可。账户、订阅链接、认证参数、真实 IP 和私有回执留在本地。

## 订阅刷新和固定出口

按子项目的 `docs/EGRESS-ADMISSION.md` 操作。优先核验已有同类服务，避免叠加两层校验。确认独立记录的固定 IPv4、实际节点来源、普通池、物理网卡及各卡的用途。已有分流使用增量入口，不重建普通策略。仅将明确共用这套分流的其他卡传给 `--card`。

用 `egress_setup.py prepare` 生成本机私有候选，执行 `rehearse` 在隔离内核验证故障和恢复。进一步核对名称重排、节点替换、双回显不符或超时、旧连接中断、普通业务并行及恢复。获准启用后运行 `start`、`apply`、`verify`。核对网页版实际连接链、桌面与 CLI 的前置代理及本地开发服务。公网出口证据和登录后的模型、语音分别记录。下载 403 和缓存节点可达性分别验证。出口测不到时保持受管连接关闭，用户明确决定撤销时运行 `rollback`。

原生 Windows 还需验收登录启动、物理网卡和命名管道；手机与其他客户端按 `docs/UNIVERSAL.md` 核对原生能力，单独记录缺少的持续校验。

## 只配置 macOS 专用 HTTPS 本机解析

按 `docs/LOCAL-DNS.md` 运行 `claude_dns_setup.py prepare`、`start`、`verify`。先验证隔离入口、重定向下载、localhost 和 DNS 或节点故障。确认客户端工作已保存、可重启后再 `activate`，通过 `status` 和实际连接核对。原来的 DNS 前置服务可以单独使用。需要恢复其原客户端字段时，使用该服务自己的 `rollback` 和本地备份。
