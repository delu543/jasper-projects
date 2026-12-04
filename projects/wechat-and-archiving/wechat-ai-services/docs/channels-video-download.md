# 视频号视频下载

把本人已经能在桌面微信里打开的视频号分享链接保存成普通 MP4。脚本在 [scripts/channels_video.py](../scripts/channels_video.py)。它只在 macOS 上调用固定版本的第三方程序，仓库里不放置那个程序。

这条能力和「链接转 MP3」分开。它会安装本机根证书并改系统代理，只能在用户明确要求下载视频号视频之后执行。套件安装、`doctor` 和打开仓库都不会启动它，也不会读微信聊天数据库。

## 用到的程序

[ltaoo/wx_channels_download](https://github.com/ltaoo/wx_channels_download) 发布包里的 `wx_video_download`。许可证是 MIT，并带有 Commons Clause：不得把这个程序本身拿去出售。本仓库不复制它的源码或二进制，只记录已核对过的发布版本。

已核对的发布是 `v261123`（2026-11-23）。macOS 压缩包：

| 架构 | 文件 | SHA256 |
| --- | --- | --- |
| `arm64` | `wx_video_download_v261123_darwin_arm64.zip` | `8a110cd95f3eb36d12a9820d04fe0e63722662ddd097973bfb547f9589c2013a` |
| `x86_64` | `wx_video_download_v261123_darwin_x86_64.zip` | `d721c882631eb96a92c1bf13546f91196643a49575788cfa53f48510b77a2296` |

摘要来自同一发布里的 `wx_video_download_v261123_checksums.txt`。`install` 会重新下载这份校验文件，确认其中的行和上表一致，再核对压缩包字节。

压缩包根目录有三份文件：`wx_video_download`、`config.yaml`、`LICENSE`。

## 原理

`wx_video_download` 启动后做三件事：

1. 在 `127.0.0.1:2023` 开本地中间人代理，安装名为 SunnyNet 的本地根证书，并把 macOS 系统 HTTP/HTTPS 代理指到这个端口。证书和代理都只为这一次本机抓取服务。
2. 在 `127.0.0.1:2022` 开本地 API 和管理页。
3. 微信内置浏览器（`WeChatAppEx`）打开视频号页面时，页面流量经过这个代理。程序往页面注入脚本，脚本用当前已经登录的微信会话向视频号取这条 feed 的视频地址和 `decodeKey`。

视频号视频通常只有开头约 128KB 用 `decodeKey` 派生的 ISAAC64 密钥流做了 XOR。源码里的解密长度是 `131072` 字节，实现在 `pkg/scraper/wxchannels/decrypt.go` 的 `DecryptData`。解密后的文件是普通 MP4。

页面只要加载完成即可，不需要把整段视频播完。没有打开视频号页面时，本地接口 `GET /api/channels/status` 的 `data.available` 是 `false`。

## 接口

下面的字段来自标签 `v261123` 的源码，不是猜的。调用本地 API 时必须绕过系统代理，否则请求会再进 `127.0.0.1:2023`。脚本使用空代理；手工调用时用 `curl --noproxy '*'`。

成功和失败的 HTTP 状态通常都是 200。以 JSON 里的 `code` 为准：`0` 是成功，`msg` 为「成功」。定义在 `internal/apiresult/result.go`。

### 页面是否已连上

`GET http://127.0.0.1:2022/api/channels/status`

`internal/adapter/wxchannels/routes.go` 的 `HandleStatus` 返回：

```json
{"code": 0, "msg": "成功", "data": {"available": true}}
```

`available` 为真，表示视频号页面的 WebSocket 已连上，可以替已登录会话取 feed。

### 解析分享链接

`GET http://127.0.0.1:2022/api/channels/parse_sph?url=<urlencoded>`

查询参数只有 `url`。`HandleParseSph` 把这个 URL 交给 `client.Fetch`。`https://weixin.qq.com/sph/<id>` 在页面已连接时走 `FetchChannelsFeedProfile`，由注入脚本调用微信自己的资料接口，再原样放进 `data`。

页面已连接时，`data` 里用这些字段：

| 用途 | JSON 路径 |
| --- | --- |
| 作者 | `data.object.contact.nickname` |
| 简介 | `data.object.objectDesc.description` |
| 视频地址 | `data.object.objectDesc.media[0].url` 后面直接接 `urlToken` |
| 解密密钥 | `data.object.objectDesc.media[0].decodeKey` |

`decodeKey` 在源码里按十进制无符号整数解析。`0` 或空字符串表示没有可用密钥。

### 创建下载任务

`POST http://127.0.0.1:2022/api/v1/download_task/create_by_url`

`Content-Type: application/json`。请求体在 `internal/services/download_task.go` 的 `CreateDownloadTaskByURLBody`，外层是 `objects` 数组。前端 `frontend/inject/download/model.js` 的 `createWithURL` 也是这个形状：

```json
{
  "objects": [
    {
      "url": "https://视频地址",
      "download_dir": "/绝对路径/输出目录",
      "filename": "sph_<id>.mp4",
      "auto_start": true
    }
  ]
}
```

`url` 必须带协议和主机。`download_dir` 为空时用 `config.yaml` 的 `download.dir`。`filename` 为空时从 URL 路径取。`auto_start` 省略或为真时，任务写入后立即开始。成功时：

```json
{
  "code": 0,
  "msg": "成功",
  "data": {
    "tasks": [
      {"success": true, "data": {"task": {"id": 1}, "resource": {}, "endpoint": {}}}
    ]
  }
}
```

`create_by_url` 只按 URL 把字节存成文件，资源类型是 `file`，不会把 `decodeKey` 写进视频号后处理。页面里的下载按钮走的是另一条 `POST /api/v1/download_task/create`，`platform` 为 `wxchannels`，后处理里才会在 `resource_has_decode_key` 为真时调用 `decrypt_node`。因此脚本在文件落盘后另调用解密接口。

### 解密

`POST http://127.0.0.1:2022/api/channels/decrypt?filepath=<绝对路径>&key=<十进制 decodeKey>`

`HandleDecryptVideo` 读取该文件，用 `DecryptData` 就地解密前 `131072` 字节，再写回。`key` 必须是非 0 整数。密钥为 0 时不要调用它，否则会用全 0 种子把本来没加密的文件改坏。

### 查询任务

`GET http://127.0.0.1:2022/api/v1/download_task/list?task_id=<id>`

`task_id` 大于 0 时，`data` 就是一条任务，不是 `list`。状态是整数，定义在 `internal/database/model/download_task.go`：

| 值 | 含义 |
| --- | --- |
| 0 | waiting |
| 1 | preparing |
| 2 | downloading |
| 3 | paused |
| 4 | merging |
| 5 | finished |
| 6 | failed |
| 7 | cancelled |

完成时看 `data.files[].file_path`、`download_dir` 和 `name`。`error` 在失败时有文字。不带 `task_id` 时，`data` 是 `{list, total, page, page_size, stats}`，可用 `page` 和 `page_size`（1 到 100，默认 20）。

## 安全

- 版本固定在 `v261123`。安装时用发布目录里的 checksums 文件核对 SHA256，并和本文上表比对。两边不一致就停止。
- 程序运行期间，系统 HTTP/HTTPS 代理指向 `127.0.0.1:2023`，本机其他程序的网页流量也会经过它。用完立刻 `stop`。
- 停止时程序调用 `networksetup -setwebproxystate <服务> off` 和 `-setsecurewebproxystate <服务> off`（`pkg/system/proxy_darwin.go` 的 `disable_proxy`）。它不会把原来的上游代理写回去。例如原来是 `127.0.0.1:7897`，停止后会变成关闭，而不是回到 `7897`。所以 `start` 先用 `networksetup -getwebproxy`、`-getsecurewebproxy`、`-getsocksfirewallproxy` 把每个启用的网络服务记到安装目录的 `proxy_backup.txt`，`stop` 再用 `-setwebproxy` / `-setsecurewebproxy`（以及 SOCKS，如果备份里是开着的）写回。
- 对微信聊天记录、联系人和账号库是只读边界：这套脚本不打开那些数据库，也不上传视频。只处理用户这次给出的 `https://weixin.qq.com/sph/<id>`。
- 证书可选卸载：`./wx_video_download uninstall` 会关掉代理并删除 SunnyNet / SunnyRoot 根证书。这个子命令在结束前等待回车，脚本会喂给它一个换行。macOS 可能会弹出管理员授权。

## 在 macOS、微信 4.2.0 上核对过的顺序

实机是 Apple Silicon、官方微信 4.2.0、下载器 `v261123` darwin_arm64。顺序如下。

1. 用 Cmd+Q 完全退出微信，然后再启动下载器。程序启动时会检查、备份并移走微信 LiteApp SDK 缓存。微信还开着时它不会做这件事，日志里是「微信仍在运行。请完全退出微信……」，注入用的套接字也不会连上。
2. 备份当前代理。对实际在用的网络服务执行 `networksetup -getwebproxy`、`-getsecurewebproxy`、`-getsocksfirewallproxy`。
3. 在安装目录后台启动 `./wx_video_download`。下载目录写在同目录的 `config.yaml`，键是 `download.dir`。
4. 用户再打开微信，进入视频号，打开任意一条视频，直到页面加载出来。
5. 轮询 `GET http://127.0.0.1:2022/api/channels/status`，直到 `data.available` 为 `true`。请求加 `curl --noproxy '*'`。
6. 对每个 `https://weixin.qq.com/sph/<id>`：先 `parse_sph`，再 `create_by_url`，然后轮询 `download_task/list?task_id=` 直到状态为 `5`。有非 0 的 `decodeKey` 时调用 `/api/channels/decrypt`。
7. 用文件头确认第 4 到第 8 字节是 `ftyp`，再用 `ffprobe` 读出大于 0 的时长。
8. `stop` 只结束这次安装写在 `wx_video_download.pid` 里的进程，并且先核对它的可执行文件就是 `~/tools/wx_channels_download/wx_video_download`、用户 id 与当前用户一致。其他目录里同名的进程不会被结束。进程自己只会关闭系统代理；脚本随后按 `proxy_backup.txt` 恢复。
9. 不再使用时：在安装目录执行 `./wx_video_download uninstall`，再删除安装目录。

脚本把这些步骤收成五个子命令：

```sh
python3 scripts/channels_video.py install --download-dir ~/Downloads/WeChatChannels
python3 scripts/channels_video.py start
python3 scripts/channels_video.py download --output ~/Downloads/WeChatChannels \
  'https://weixin.qq.com/sph/<id>'
python3 scripts/channels_video.py stop
python3 scripts/channels_video.py uninstall
```

`install` 按 `uname -m` 选择 `arm64` 或 `x86_64` 压缩包，解压到 `~/tools/wx_channels_download`，并把 `download.dir` 改成绝对路径。默认是 `~/Downloads/WeChatChannels`。`start` 发现微信进程（`WeChat`、`Weixin`、`微信` 或 `WeChatAppEx`）时直接拒绝；只有显式加上 `--force` 才继续，并且仍然会打印上面那句原因。它只阅读这次启动新写入的日志，旧日志里的「微信仍在运行」不会再次把进程停掉。`2022` 或 `2023` 已有其他程序监听时，`start` 会停下来，不会去结束那个进程。`download` 把文件改名为 `<作者>_<简介>.mp4`，路径分隔符和 `<>:"/\|?*` 会换成下划线。整段文件名按 UTF-8 限制在 255 字节以内，并留出 `_9999` 给重名。同名文件会加上 `_2`、`_3`。

`python3 scripts/channels_video.py self-check` 只检查分享链接、解析字段、校验和行和代理恢复命令，不联网，也不启动代理。

## 不能用的匿名兜底

不打开视频号页面、也不走已登录会话时，拿不到可下载的视频。

- 公开预览 `finder-preview` 一类的 `api/feed/get_feed_info` 只返回作者、简介和封面，没有 `videoUrl`。
- `yt-dlp` 没有视频号提取器。
- 下载器自己在页面未连接时，会尝试用 `yuanbao.tencent.com` 的 Cookie 调分享详情。那个结果即使带了 `feedInfo.videoUrl`，源码转换（`shared_video_profile_to_channels_object`）也不带 `decodeKey`。没有密钥就解不开开头的 128KB。脚本仍然要求 `data.available == true`，并且在文件头不是 `ftyp` 时失败。

## 排障

先看安装目录里的 `wx_video_download.log`，以及 `GET /api/status`。`data.api.listening` 和 `data.proxy.listening` 应同时为真。API 是 `127.0.0.1:2022`，代理是 `127.0.0.1:2023`。

| 现象 | 处理 |
| --- | --- |
| 日志出现「微信仍在运行」 | Cmd+Q 退出微信，`stop` 之后重新 `start`，再打开视频号 |
| `available` 一直是 `false` | 确认是在下载器启动之后才打开视频号页面，并且页面已经加载出来 |
| 页面能开，但没有注入 | 先确认系统代理确实是 `127.0.0.1:2023`，而且没有把 `*.qq.com` 放进代理例外 |
| 停止后上不了网，或科学上网没有回来 | 用 `proxy_backup.txt` 恢复。备份丢失时，按自己原来的代理地址手工执行 `networksetup -setwebproxy` 和 `-setsecurewebproxy` |
| `parse_sph` 没有视频地址 | 还在匿名预览结果上，回到已登录的视频号页面 |
| 文件下完了，`ffprobe` 报错且文件头不是 `ftyp` | 解密没有执行，或 `decodeKey` 为空。不要把这种文件当成成品 |

微信 4.2.x 上如果页面始终不注入，上游 `docs/faq/button_inject_failed.md` 写的兜底是：先备份微信应用数据目录里的 `engineConfig.json`，把 `featureSwitch.handleFinder` 改成布尔值 `false`。本次微信 4.2.0 实机里看到的键名是 `handleSwitch.handleFinder`。打开文件后只改已经存在的那一个布尔值，不要同时造出两个键。改完要重启微信。这一步有风险，视频号本身可能打不开；它不是默认步骤，脚本也不会改这个文件。确认无效后，用备份把原文件放回去。

证书或页面一直转圈时，先 `stop` 并把代理恢复，确认微信在没有这个代理时能正常打开，再决定是否重新安装证书。不要从旧issue里下载别人的 SunnyNet 证书。
