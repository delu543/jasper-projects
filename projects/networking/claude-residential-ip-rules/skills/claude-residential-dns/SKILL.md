---
name: claude-residential-dns
description: 在用户要求核对或配置 Claude 专用 HTTPS 本机 Cloudflare 解析时使用。适配已配置固定回环代理的 macOS Claude Desktop 和 Claude Code，提供分阶段验证、启用、维护和离线回滚。
---

# Claude 专用 DNS

1. 从用户提供的本地仓库，或 [维护源](https://github.com/delu543/jasper-projects/tree/main/projects/networking/claude-residential-ip-rules) 的已核验副本定位项目。核对远端、版本及工作区改动。先读仓库根和子项目的 AGENTS.md，再读子项目下的 docs/LOCAL-DNS.md。安装到个人技能目录时仍从上述项目定位实际脚本。
2. 辨明请求是审计、试验、启用还是回退。读取本机生效配置，确认已有专用 HTTP 入口直接固定到具体节点，两个目标客户端指向该入口。固定出口从用户既有记录核实，端口从设备读取。保留用户现有全局或规则模式、TUN、普通浏览器、通话及本地开发。对于 Windows、移动设备或未知客户端，使用 docs/UNIVERSAL.md 中对应的能力边界。
3. 严格按 docs/LOCAL-DNS.md 的顺序运行 prepare、start 和 verify。在切换前验证真实客户端的隔离请求、跨域下载、本地服务访问，以及 DNS 和节点不可用时的行为。一次性外部 DNS 探测仅使用随机测试域名。日志只记录必要观测，不发布订阅、个人 IP 或认证材料。
4. 用户授权启用后，确认可正常重启相关客户端，使用 activate 后核对 status、应用设置及实际连接链。不要用设置写入、端口监听或终端 curl 代替桌面端和 CLI 的验证。测试时使用合成数据，按用户选择区分未登录、模拟回包和真实模型调用。
5. 如启用后的实际专用路径失败，使用已安装脚本的 rollback 恢复本次接管的字段，确认原入口可用。保留现有用户备份和其他配置。报告具体测试、失败项、哪些程序经过新入口，以及如何离线回滚。
