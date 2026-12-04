# 来源、复用与许可证审阅

完整固定版本见 `sources.lock.json`：

- [聊天与回放](https://github.com/delu543/jasper-projects/tree/1c340a063837c7ea7981b55dbdf93c684ae13903)：`a4f7525c50713935dcd145f45314036fe0fe590a`，保留解析、快照、媒体、初始化、回放核心。来源仓库在该版本无许可；同一权利人已明确授权本整合仓库中复制和适配的聊天/回放源码采用 MIT。此授权不改变来源仓库自身的许可状态。
- [转录媒体依赖](https://github.com/delu543/jasper-projects/tree/4cec3daecf67d65ec10eb5f1ef0c86783efbe514)：`4cec3daecf67d65ec10eb5f1ef0c86783efbe514`，MIT，保留第三方声明。是转录的依赖来源，不另扩为一个业务整合项目。
- [公众号发布基线](https://github.com/delu543/jasper-projects/tree/0bd40506d1eee0f167638c2006b3efe8d7a2ee36)：`b2d0fc39fb52a93f482da5f6fcebee55e6c09dc9`，MIT；不是该仓库默认分支旧版本。另审阅采用业务工作区的功能增强和发布工作区的安全规则更新。
- 转录平台的本机课程实现：按职责提取清单/层级/音频优先/串行断点/完整文档，复用已通用化的 ASR。私人接口状态及内容没有复制。

整合前审阅了 [Skills 官方 CLI](https://github.com/vercel-labs/skills) 的按名称安装方式，以及 [uv 环境隔离文档](https://docs.astral.sh/uv/pip/environments/)。本版沿用已有 Python venv 与各服务依赖，避免为整合引入新的包管理运行前提；没有复制这两个项目源码。

适配范围：私有目录命名空间、统一入口、运行时 FFmpeg 路径、独立 Skills、公众号业务增强、课程清单与通用 Word 类型。未重写加密/下载/消息解析算法。
固定源版本有既有回归证据；上游持续维护状态、未来微信协议兼容性不由固定提交保证。
源码摘要清单用于安装/发布一致性审阅，不含本机绝对路径。授权范围详见 [许可范围](LICENSE_SCOPE.md)；依赖许可详见各组件 THIRD_PARTY_NOTICES、LICENSE 和根 LICENSE.md。


2026-09-29 回放范围更新：从同一聊天/回放仓库的最终公开提交 `1c340a063837c7ea7981b55dbdf93c684ae13903`
同步直播 Skill 下 11 个变动文件；聊天及其他服务基线不变。包含 `f7613aa` 时间轴与恢复更新、
`fbcceee` 面板并发读取锁，以及当前转写/已验收 Word 的逐段与段落数比对、冻结目录重算。
套件保留 `frozen_plan_changed` 错误标识，合并校验算法与上游一致。
额外适配：套件 `assemble` 路由、仅 replay doctor 的渲染器检查、独立 Skill 安装/调用命令。
共享 Word 构建器仅增加连续章节选项，保留课程标题和用户讲义。schema 2 会使旧 ASR 缓存失效但不删除；
Word builder 摘要变化会拒绝覆盖旧输出，需使用新候选路径并重新验收。原项目与其本机数据未迁移。

## 2026-11-02 功能融合

公众号引擎更新到原公开默认分支 `0bd40506d1eee0f167638c2006b3efe8d7a2ee36`，来源可在合集 `history/wechat-public-account-archiver/main` 追溯。只保留一份 `wechat_crawler`，吸收保留缓存、增量正文/覆盖校验与安全恢复。保留套件命名空间、8876 端口、隔离配置、关闭调度和清理预览。数据库连接增加事务结束即关闭，修复回归中发现的延迟 WAL 冲刷。聊天核心保留套件命名空间、课程讲义与共享 Word 适配；没有重复引入另一份聊天引擎。

## 2026-11-15 WeChatLocalExport 0.3.0-dev.1 源码

`wechat-local-export/` 收入已脱敏的 WeChatLocalExport `0.3.0-dev.1` 源码包，供其他 AI 代理按 [GUIDE.md](../wechat-local-export/GUIDE.md) 在用户自己的 Mac 上重建数据库扫描与导出。包内容包含在线刷新、日报 `daily-digest`、快照保留和发送者显示名解析，测试夹具为合成数据。包内没有 LICENSE，许可尚未决定，因此本目录不新增许可文件。固定来源是源码包 `wechat-local-export-src-0.3.0`，sha256 `3bfbfb86ec2fce67ba22278a2a3c0662cdebee07dc21a865911c5deedb4fc73c`。套件已融合的聊天引擎仍是 `components/chat`。

## 2026-11-28 视频号 MP4

[视频号视频下载](channels-video-download.md) 使用 [ltaoo/wx_channels_download](https://github.com/ltaoo/wx_channels_download) 发布 `v261123` 的 `wx_video_download`。该发布的许可证是 MIT 加 Commons Clause。本仓库只收录说明和 macOS 包装脚本，不收录该程序的源码或二进制。安装时核对发布目录中的 `wx_video_download_v261123_checksums.txt`。darwin_arm64 压缩包 SHA256 为 `8a110cd95f3eb36d12a9820d04fe0e63722662ddd097973bfb547f9589c2013a`，darwin_x86_64 为 `d721c882631eb96a92c1bf13546f91196643a49575788cfa53f48510b77a2296`。接口字段对照的是该标签下的 `internal/adapter/wxchannels/routes.go`、`internal/services/download_task.go` 和 `internal/database/model/download_task.go`。
