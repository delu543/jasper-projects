#!/usr/bin/env python3
"""macOS helper for a pinned wx_channels_download release.

Does not vendor the third-party binary. Subcommands: install, start,
download, stop, uninstall, self-check. Local API calls bypass proxies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

VERSION = 'v261123'
RELEASE_BASE = (
    'https://github.com/ltaoo/wx_channels_download/releases/download/' + VERSION + '/'
)
CHECKSUMS_NAME = 'wx_video_download_v261123_checksums.txt'
ASSETS = {
    'arm64': 'wx_video_download_v261123_darwin_arm64.zip',
    'x86_64': 'wx_video_download_v261123_darwin_x86_64.zip',
}
# Observed on the v261123 checksums asset. install still requires the
# downloaded checksums file to carry the same digest.
PINNED_SHA256 = {
    'wx_video_download_v261123_darwin_arm64.zip':
        '8a110cd95f3eb36d12a9820d04fe0e63722662ddd097973bfb547f9589c2013a',
    'wx_video_download_v261123_darwin_x86_64.zip':
        'd721c882631eb96a92c1bf13546f91196643a49575788cfa53f48510b77a2296',
}
BINARY_NAME = 'wx_video_download'
API_ORIGIN = 'http://127.0.0.1:2022'
ZIP_MEMBERS = {'LICENSE', 'config.yaml', BINARY_NAME}
SPH_RE = re.compile(r'^https://weixin\.qq\.com/sph/[A-Za-z0-9_-]+/?$')
TASK_FINISHED = 5
TASK_FAILED = 6
TASK_CANCELLED = 7
TERMINAL_STATUSES = {TASK_FINISHED, TASK_FAILED, TASK_CANCELLED}
NAME_MAX_BYTES = 255
COLLISION_RESERVE = '_9999'


def install_dir() -> Path:
    path = Path.home() / 'tools' / 'wx_channels_download'
    if path.is_symlink():
        raise SystemExit('安装目录是符号链接，已停止：' + str(path))
    return path


def binary_path() -> Path:
    return install_dir() / BINARY_NAME


def backup_path() -> Path:
    return install_dir() / 'proxy_backup.txt'


def pid_path() -> Path:
    return install_dir() / 'wx_video_download.pid'


def log_path() -> Path:
    return install_dir() / 'wx_video_download.log'


def require_darwin(action: str) -> None:
    if sys.platform != 'darwin':
        raise SystemExit(action + ' 只在 macOS 上执行。当前系统是 ' + sys.platform)


def asset_name_for_machine() -> str:
    machine = platform.machine().lower()
    if machine in ('arm64', 'aarch64'):
        return ASSETS['arm64']
    if machine in ('x86_64', 'amd64'):
        return ASSETS['x86_64']
    raise SystemExit('不支持的 CPU：' + platform.machine() + '。只准备了 darwin arm64 与 x86_64。')


def parse_checksums(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) < 2 or not re.fullmatch(r'[0-9a-fA-F]{64}', parts[0]):
            continue
        found[parts[-1]] = parts[0].lower()
    return found


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def download_url(url: str, dest: Path, timeout: int = 180) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={'User-Agent': 'channels-video-install'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            with dest.open('wb') as handle:
                shutil.copyfileobj(response, handle)
    except urllib.error.URLError as exc:
        raise SystemExit('下载失败 ' + url + '：' + str(exc)) from exc


def set_download_dir(text: str, directory: str) -> str:
    """Replace only the download.dir scalar in the release config.yaml."""
    lines = text.splitlines(keepends=True)
    in_download = False
    replaced = False
    output: list[str] = []
    quoted = directory.replace('\\', '\\\\').replace('"', '\\"')
    for line in lines:
        body = line.rstrip('\r\n')
        newline = line[len(body):] or '\n'
        stripped = body.strip()
        if body and not body.startswith((' ', '\t', '#')) and stripped.endswith(':'):
            in_download = stripped == 'download:'
        if in_download and not replaced and re.match(r'^  dir:', body):
            output.append('  dir: "' + quoted + '"' + newline)
            replaced = True
            continue
        output.append(line if line.endswith(('\n', '\r\n')) else line + '\n')
    if not replaced:
        raise SystemExit('config.yaml 里没有 download.dir，没有改下载目录。')
    return ''.join(output)


def extract_release(archive: Path, dest: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        missing = ZIP_MEMBERS - names
        if missing:
            raise SystemExit('压缩包缺少文件：' + ', '.join(sorted(missing)))
        dest.mkdir(parents=True, exist_ok=True)
        for name in sorted(ZIP_MEMBERS):
            info = bundle.getinfo(name)
            target = (dest / name).resolve()
            if dest.resolve() not in target.parents and target != dest.resolve():
                raise SystemExit('拒绝解压到安装目录之外：' + name)
            with bundle.open(info) as source, target.open('wb') as handle:
                shutil.copyfileobj(source, handle)
    os.chmod(dest / BINARY_NAME, 0o755)


def default_download_dir() -> Path:
    return Path.home() / 'Downloads' / 'WeChatChannels'


def cmd_install(args: argparse.Namespace) -> None:
    require_darwin('install')
    asset = asset_name_for_machine()
    expected = PINNED_SHA256[asset]
    download_dir = Path(args.download_dir).expanduser().resolve()
    download_dir.mkdir(parents=True, exist_ok=True)
    dest = install_dir()
    staging = dest / '.staging'
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    checksums_file = staging / CHECKSUMS_NAME
    archive = staging / asset
    print('下载校验文件 ' + CHECKSUMS_NAME)
    download_url(RELEASE_BASE + CHECKSUMS_NAME, checksums_file)
    listed = parse_checksums(checksums_file.read_text(encoding='utf-8'))
    published = listed.get(asset)
    if published != expected:
        raise SystemExit(
            '发布校验和与固定摘要不一致。文件中是 '
            + repr(published) + '，固定值是 ' + expected
        )
    print('下载 ' + asset)
    download_url(RELEASE_BASE + asset, archive)
    actual = sha256_file(archive)
    if actual != expected:
        raise SystemExit('压缩包 SHA256 是 ' + actual + '，固定值是 ' + expected)
    extract_release(archive, dest)
    config = dest / 'config.yaml'
    config.write_text(
        set_download_dir(config.read_text(encoding='utf-8'), str(download_dir)),
        encoding='utf-8',
    )
    shutil.rmtree(staging)
    print('已安装到 ' + str(dest))
    print('download.dir = ' + str(download_dir))
    print('尚未启动代理。使用前先完全退出微信，再运行 start。')


def run_networksetup(args: list[str]) -> str:
    completed = subprocess.run(
        ['networksetup', *args],
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or '').strip()
        raise SystemExit('networksetup ' + ' '.join(args) + ' 失败：' + detail)
    return completed.stdout


def enabled_services() -> list[str]:
    output = run_networksetup(['-listallnetworkservices'])
    services = []
    for index, raw in enumerate(output.splitlines()):
        if index == 0:
            continue
        name = raw.strip()
        if not name or name.startswith('*'):
            continue
        services.append(name)
    if not services:
        raise SystemExit('没有可用的网络服务，无法备份代理。')
    return services


def parse_proxy_block(text: str) -> dict[str, str]:
    values = {'enabled': 'No', 'server': '', 'port': ''}
    for raw in text.splitlines():
        if ':' not in raw:
            continue
        key, value = raw.split(':', 1)
        key = key.strip().lower()
        value = value.strip()
        if key == 'enabled':
            values['enabled'] = value
        elif key == 'server':
            values['server'] = value
        elif key == 'port':
            values['port'] = value
    return values


def capture_service(service: str) -> list[str]:
    kinds = (
        ('web', '-getwebproxy'),
        ('secure', '-getsecurewebproxy'),
        ('socks', '-getsocksfirewallproxy'),
    )
    lines = ['[' + service.replace(']', '') + ']']
    for name, flag in kinds:
        info = parse_proxy_block(run_networksetup([flag, service]))
        lines.append(name + '_enabled=' + info['enabled'])
        lines.append(name + '_server=' + info['server'])
        lines.append(name + '_port=' + info['port'])
    return lines


def write_proxy_backup() -> Path:
    path = backup_path()
    if path.exists():
        print('保留已有代理备份：' + str(path))
        return path
    body = ['# wx_channels_download proxy backup', *sum((capture_service(service) for service in enabled_services()), [])]
    path.write_text('\n'.join(body) + '\n', encoding='utf-8')
    print('已备份代理到 ' + str(path))
    return path


def parse_proxy_backup(text: str) -> list[dict[str, str]]:
    services: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = {'service': line[1:-1]}
            services.append(current)
            continue
        if current is None or '=' not in line:
            continue
        key, value = line.split('=', 1)
        current[key] = value
    return services


def restore_commands(record: dict[str, str]) -> list[list[str]]:
    service = record.get('service', '')
    if not service:
        return []
    commands = []
    for name, set_flag, state_flag in (
        ('web', '-setwebproxy', '-setwebproxystate'),
        ('secure', '-setsecurewebproxy', '-setsecurewebproxystate'),
        ('socks', '-setsocksfirewallproxy', '-setsocksfirewallproxystate'),
    ):
        enabled = record.get(name + '_enabled', 'No')
        server = record.get(name + '_server', '')
        port = record.get(name + '_port', '')
        if enabled.lower() == 'yes':
            if not server or not port or not port.isdigit():
                raise SystemExit(service + ' 的 ' + name + ' 代理备份不完整，没有恢复。')
            commands.append(['networksetup', set_flag, service, server, port])
            commands.append(['networksetup', state_flag, service, 'on'])
        else:
            commands.append(['networksetup', state_flag, service, 'off'])
    return commands


def restore_proxy_backup() -> None:
    path = backup_path()
    if not path.is_file():
        raise SystemExit('没有代理备份 ' + str(path) + '，没有改系统代理。')
    records = parse_proxy_backup(path.read_text(encoding='utf-8'))
    if not records:
        raise SystemExit('代理备份是空的，没有改系统代理。')
    for record in records:
        for command in restore_commands(record):
            subprocess.run(command, check=True)
    path.unlink()
    print('已按备份恢复系统代理。')


def startup_log_text(data: bytes, offset: int) -> str:
    if offset < 0:
        offset = 0
    return data[offset:].decode('utf-8', errors='replace')


def local_port_open(port: int) -> bool:
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.4):
            return True
    except OSError:
        return False


def recorded_pid() -> int | None:
    path = pid_path()
    if not path.is_file():
        return None
    raw = path.read_text(encoding='utf-8').strip()
    if not raw.isdigit():
        return None
    pid = int(raw)
    return pid if pid > 0 else None


def exe_from_lsof(text: str) -> str:
    names = [line[1:] for line in text.splitlines() if line.startswith('n') and len(line) > 1]
    return names[-1] if names else ''


def worker_belongs_to_install(uid: int | None, executable: str | None, expected_uid: int, expected_exe: Path) -> bool:
    if uid != expected_uid or not executable:
        return False
    try:
        return Path(executable).resolve() == expected_exe.resolve()
    except OSError:
        return Path(executable) == expected_exe


def read_worker(pid: int) -> tuple[int | None, str | None]:
    proc = Path('/proc') / str(pid)
    if proc.is_dir():
        exe = None
        uid = None
        try:
            exe = os.readlink(proc / 'exe')
        except OSError:
            exe = None
        try:
            for line in (proc / 'status').read_text(encoding='utf-8', errors='replace').splitlines():
                if line.startswith('Uid:'):
                    uid = int(line.split()[1])
                    break
        except (OSError, ValueError, IndexError):
            uid = None
        return uid, exe
    uid_run = subprocess.run(
        ['ps', '-p', str(pid), '-o', 'uid='],
        text=True,
        capture_output=True,
        check=False,
    )
    uid = None
    if uid_run.returncode == 0 and uid_run.stdout.strip().isdigit():
        uid = int(uid_run.stdout.strip())
    lsof = subprocess.run(
        ['lsof', '-a', '-p', str(pid), '-d', 'txt', '-Fn'],
        text=True,
        capture_output=True,
        check=False,
    )
    exe = exe_from_lsof(lsof.stdout) if lsof.returncode == 0 else ''
    return uid, exe or None


def owned_worker_pid() -> int | None:
    pid = recorded_pid()
    if pid is None:
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    uid, exe = read_worker(pid)
    if worker_belongs_to_install(uid, exe, os.getuid(), binary_path()):
        return pid
    return None


def clear_pid_file() -> None:
    if pid_path().is_file():
        pid_path().unlink()


def wechat_running() -> bool:
    patterns = ('WeChat', 'Weixin', '微信')
    for name in patterns:
        found = subprocess.run(['pgrep', '-x', name], capture_output=True, check=False)
        if found.returncode == 0:
            return True
    found = subprocess.run(['pgrep', '-f', 'WeChatAppEx'], capture_output=True, check=False)
    return found.returncode == 0


def api_request(method: str, path: str, payload: dict | None = None, timeout: int = 60) -> dict:
    url = API_ORIGIN + path
    data = None
    headers = {'Accept': 'application/json'}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read().decode('utf-8')
    except urllib.error.URLError as exc:
        raise SystemExit('无法访问 ' + url + '：' + str(exc)) from exc
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise SystemExit('接口返回的不是 JSON：' + url) from exc
    if not isinstance(parsed, dict):
        raise SystemExit('接口返回结构异常：' + url)
    return parsed


def wait_for_api(timeout: int) -> None:
    deadline = time.time() + timeout
    last = ''
    while time.time() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', 2022), timeout=2):
                pass
            payload = api_request('GET', '/api/status', timeout=5)
            if payload.get('code') == 0:
                return
            last = str(payload.get('msg') or payload)
        except (OSError, SystemExit) as exc:
            last = str(exc)
        time.sleep(1)
    raise SystemExit('等待本地 API 超时。最后一次结果：' + last)


def cmd_start(args: argparse.Namespace) -> None:
    require_darwin('start')
    binary = binary_path()
    if not binary.is_file():
        raise SystemExit('还没有安装。先运行 install。')
    if wechat_running():
        message = (
            '微信仍在运行。请先用 Cmd+Q 完全退出微信，再启动下载器。'
            '否则它不会搬走 LiteApp SDK 缓存，注入连接不会建立。'
        )
        if not args.force:
            raise SystemExit(message)
        print(message)
    if owned_worker_pid() is not None:
        raise SystemExit('这次安装的 wx_video_download 已在运行。')
    if local_port_open(2022) or local_port_open(2023):
        raise SystemExit('127.0.0.1:2022 或 2023 已有程序监听。这次安装不会结束那个进程。')
    write_proxy_backup()
    log_file = log_path()
    log_offset = log_file.stat().st_size if log_file.is_file() else 0
    log_handle = log_file.open('ab')
    try:
        process = subprocess.Popen(
            [str(binary)],
            cwd=str(install_dir()),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_handle.close()
    pid_path().write_text(str(process.pid) + '\n', encoding='utf-8')
    print('已启动 pid ' + str(process.pid) + '，日志 ' + str(log_path()))
    try:
        wait_for_api(args.api_timeout)
        fresh = startup_log_text(log_file.read_bytes(), log_offset) if log_file.is_file() else ''
        if '微信仍在运行' in fresh:
            raise SystemExit('这次启动的日志里出现「微信仍在运行」。先完全退出微信，再重新 start。')
    except SystemExit:
        stop_tool()
        if backup_path().is_file():
            restore_proxy_backup()
        raise
    print('API 已在 127.0.0.1:2022 监听。现在可以打开微信并进入视频号。')
    print('系统代理会指向 127.0.0.1:2023。用完后执行 stop，从备份恢复原来的代理。')


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def stop_tool() -> None:
    """Signal only the pid recorded for this install, after checking its binary and uid."""
    recorded = recorded_pid()
    pid = owned_worker_pid()
    if pid is None:
        if recorded is not None:
            print('记录的 pid ' + str(recorded) + ' 不是这次安装的 wx_video_download，没有向它发信号。')
        clear_pid_file()
        return
    try:
        os.kill(pid, 15)
    except OSError:
        clear_pid_file()
        return
    deadline = time.time() + 20
    while time.time() < deadline and process_alive(pid):
        time.sleep(0.5)
    if process_alive(pid):
        uid, exe = read_worker(pid)
        if worker_belongs_to_install(uid, exe, os.getuid(), binary_path()):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
    clear_pid_file()


def cmd_stop(_args: argparse.Namespace) -> None:
    require_darwin('stop')
    had_worker = owned_worker_pid() is not None
    stop_tool()
    if backup_path().is_file():
        restore_proxy_backup()
    else:
        print('没有代理备份，没有改系统代理。')
    if had_worker:
        print('已停止这次安装的 wx_video_download。它自己只会关闭系统代理，原来的上游代理已从备份写回。')


def sph_id(url: str) -> str:
    cleaned = url.strip()
    if not SPH_RE.fullmatch(cleaned):
        raise SystemExit('只接受 https://weixin.qq.com/sph/<id> ：' + url)
    return cleaned.rstrip('/').rsplit('/', 1)[-1]


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _text(value: object) -> str:
    if value is None:
        return ''
    return str(value).strip()


def media_from_profile(profile: dict) -> dict[str, str]:
    """Read author, description, video URL and decodeKey from parse_sph data."""
    data = _dict(profile.get('data'))
    obj = _dict(data.get('object'))
    if not obj:
        obj = _dict(profile.get('object'))
    if obj:
        contact = _dict(obj.get('contact'))
        desc = _dict(obj.get('objectDesc'))
        media = _list(desc.get('media'))
        first = _dict(media[0]) if media else {}
        video = _text(first.get('url')) + _text(first.get('urlToken'))
        return {
            'author': _text(contact.get('nickname')),
            'description': _text(desc.get('description')),
            'video_url': video,
            'decode_key': _text(first.get('decodeKey')),
        }
    feed = _dict(data.get('feedInfo')) or _dict(profile.get('feedInfo'))
    author_info = _dict(data.get('authorInfo')) or _dict(profile.get('authorInfo'))
    h264 = _dict(feed.get('h264VideoInfo'))
    h265 = _dict(feed.get('h265VideoInfo'))
    video = _text(h264.get('videoUrl')) or _text(feed.get('videoUrl')) or _text(h265.get('videoUrl'))
    return {
        'author': _text(author_info.get('nickname')),
        'description': _text(feed.get('description')),
        'video_url': video,
        'decode_key': _text(feed.get('decodeKey')),
    }


def decode_key_value(raw: str) -> int:
    text = raw.strip()
    if not text or not re.fullmatch(r'[0-9]+', text):
        return 0
    return int(text)


def limit_utf8(text: str, max_bytes: int) -> str:
    if max_bytes <= 0:
        return ''
    raw = text.encode('utf-8')
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode('utf-8', errors='ignore').rstrip(' ._')


def fit_filename(stem: str, marker: str, ext: str) -> str:
    budget = NAME_MAX_BYTES - len((marker + ext).encode('utf-8'))
    fitted = limit_utf8(stem, budget)
    if not fitted:
        fitted = limit_utf8('sph', budget) or 'sph'
    return fitted + marker + ext


def sanitize_component(value: str) -> str:
    cleaned = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', '_', value).strip(' ._')
    cleaned = re.sub(r'\s+', ' ', cleaned)
    return cleaned.replace(' ', '_')


def output_filename(author: str, description: str, sph: str) -> str:
    parts = [sanitize_component(author), sanitize_component(description)]
    parts = [part for part in parts if part]
    stem = '_'.join(parts) if parts else sph
    # Leave room for a collision suffix such as _9999 before .mp4.
    budget = NAME_MAX_BYTES - len('.mp4'.encode('utf-8')) - len(COLLISION_RESERVE.encode('utf-8'))
    return limit_utf8(stem, budget) + '.mp4'


def unique_path(directory: Path, filename: str) -> Path:
    ext = '.mp4' if filename.endswith('.mp4') else Path(filename).suffix
    stem = filename[:-len(ext)] if ext else filename
    candidate = directory / fit_filename(stem, '', ext)
    if not candidate.exists():
        return candidate
    index = 2
    while True:
        nxt = directory / fit_filename(stem, '_' + str(index), ext)
        if not nxt.exists():
            return nxt
        index += 1


def wait_until_available(timeout: int) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = api_request('GET', '/api/channels/status', timeout=10)
        data = payload.get('data')
        if payload.get('code') == 0 and isinstance(data, dict) and data.get('available') is True:
            return
        time.sleep(2)
    raise SystemExit(
        '视频号页面还没有连上。打开微信，进入视频号，把任意一条视频打开到页面加载完成，'
        '然后重试。不需要把整段播完。'
    )


def parse_share_link(url: str) -> dict[str, str]:
    query = urllib.parse.urlencode({'url': url.strip()})
    payload = api_request('GET', '/api/channels/parse_sph?' + query, timeout=40)
    if payload.get('code') != 0:
        raise SystemExit('parse_sph 失败：' + _text(payload.get('msg')))
    data = payload.get('data')
    if not isinstance(data, dict):
        raise SystemExit('parse_sph 没有返回 data 对象。')
    if data.get('errCode') not in (None, 0):
        raise SystemExit('视频号页面解析失败：' + _text(data.get('errMsg')))
    media = media_from_profile(data)
    if not media['video_url'].startswith('http'):
        raise SystemExit(
            '解析结果没有视频地址。匿名预览接口只返回作者、简介和封面，不能下载视频。'
        )
    return media


def create_task(video_url: str, download_dir: Path, filename: str) -> int:
    payload = api_request('POST', '/api/v1/download_task/create_by_url', {
        'objects': [{
            'url': video_url,
            'download_dir': str(download_dir),
            'filename': filename,
            'auto_start': True,
        }],
    })
    if payload.get('code') != 0:
        raise SystemExit('创建下载任务失败：' + _text(payload.get('msg')))
    data = _dict(payload.get('data'))
    tasks = _list(data.get('tasks'))
    if not tasks or not isinstance(tasks[0], dict):
        raise SystemExit('创建下载任务没有返回 tasks。')
    first = tasks[0]
    if first.get('success') is not True:
        raise SystemExit('创建下载任务失败：' + _text(first.get('error') or first.get('msg')))
    task = _dict(_dict(first.get('data')).get('task'))
    task_id = task.get('id')
    if not isinstance(task_id, int) or task_id <= 0:
        raise SystemExit('创建下载任务没有返回 task.id。')
    return task_id


def task_record(task_id: int) -> dict:
    payload = api_request(
        'GET',
        '/api/v1/download_task/list?task_id=' + str(task_id),
        timeout=20,
    )
    if payload.get('code') != 0:
        raise SystemExit('查询任务失败：' + _text(payload.get('msg')))
    data = payload.get('data')
    if isinstance(data, dict) and 'status' in data:
        return data
    if isinstance(data, dict):
        for item in _list(data.get('list')):
            if isinstance(item, dict) and item.get('id') == task_id:
                return item
    raise SystemExit('任务列表里没有 id ' + str(task_id))


def wait_task(task_id: int, timeout: int) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = task_record(task_id)
        status = last.get('status')
        if status in TERMINAL_STATUSES:
            return last
        time.sleep(2)
    raise SystemExit('等待任务 ' + str(task_id) + ' 超时。最后状态：' + json.dumps(last, ensure_ascii=False))


def located_file(record: dict, download_dir: Path, filename: str, identity: str, before: set[str]) -> Path:
    candidates = []
    for item in _list(record.get('files')):
        if isinstance(item, dict):
            raw = _text(item.get('file_path'))
            if raw:
                candidates.append(Path(raw))
            name = _text(item.get('name'))
            folder = _text(item.get('download_dir'))
            if name and folder:
                candidates.append(Path(folder) / name)
                candidates.append(Path(folder) / (name + '.mp4'))
    candidates.append(download_dir / filename)
    candidates.extend(sorted(download_dir.glob('sph_' + identity + '*')))
    appeared = [download_dir / name for name in sorted(os.listdir(download_dir)) if name not in before]
    files = [path for path in appeared if path.is_file() and not path.name.endswith(('.part', '.tmp'))]
    if len(files) == 1:
        candidates.append(files[0])
    seen = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            return candidate
    raise SystemExit('任务已结束，但没有找到下载文件。查询结果：' + json.dumps(record, ensure_ascii=False))


def decrypt_file(path: Path, key: int) -> None:
    query = urllib.parse.urlencode({'filepath': str(path), 'key': str(key)})
    payload = api_request('POST', '/api/channels/decrypt?' + query, timeout=180)
    if payload.get('code') != 0:
        raise SystemExit('解密失败：' + _text(payload.get('msg')))


def has_ftyp(path: Path) -> bool:
    with path.open('rb') as handle:
        head = handle.read(32)
    return len(head) >= 8 and head[4:8] == b'ftyp'


def probe_duration(path: Path) -> str:
    ffprobe = shutil.which('ffprobe')
    if not ffprobe:
        raise SystemExit('文件有 ftyp，但本机没有 ffprobe，不能确认时长。')
    completed = subprocess.run(
        [ffprobe, '-v', 'error', '-show_entries', 'format=duration',
         '-of', 'default=noprint_wrappers=1:nokey=1', str(path)],
        text=True,
        capture_output=True,
        check=False,
    )
    duration = completed.stdout.strip()
    if completed.returncode != 0 or not duration:
        detail = (completed.stderr or completed.stdout or '').strip()
        raise SystemExit('ffprobe 没有读出时长：' + detail)
    try:
        seconds = float(duration)
    except ValueError as exc:
        raise SystemExit('ffprobe 时长不是数字：' + duration) from exc
    if seconds <= 0:
        raise SystemExit('ffprobe 时长不是正数：' + duration)
    return duration


def cmd_download(args: argparse.Namespace) -> None:
    require_darwin('download')
    output = Path(args.output).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    links = []
    for url in args.urls:
        sph_id(url)
        links.append(url.strip())
    wait_until_available(args.status_timeout)
    results = []
    for url in links:
        identity = sph_id(url)
        media = parse_share_link(url)
        staging_name = 'sph_' + identity + '.mp4'
        before = set(os.listdir(output))
        task_id = create_task(media['video_url'], output, staging_name)
        record = wait_task(task_id, args.download_timeout)
        if record.get('status') != TASK_FINISHED:
            raise SystemExit(
                '任务 ' + str(task_id) + ' 没有完成：'
                + _text(record.get('error') or record.get('status'))
            )
        saved = located_file(record, output, staging_name, identity, before)
        key = decode_key_value(media['decode_key'])
        if key:
            decrypt_file(saved, key)
        if not has_ftyp(saved):
            raise SystemExit(
                '文件没有 ftyp 头，还不是可播放的 MP4。'
                'parse_sph 给出的 decodeKey 是 ' + (media['decode_key'] or '空') + '。'
            )
        final = unique_path(output, output_filename(media['author'], media['description'], identity))
        if saved.resolve() != final.resolve():
            saved.rename(final)
        duration = probe_duration(final)
        item = {
            'share_url': url.strip(),
            'path': str(final),
            'bytes': final.stat().st_size,
            'duration': duration,
            'author': media['author'],
            'description': media['description'],
        }
        results.append(item)
        print(json.dumps(item, ensure_ascii=False))
    print(json.dumps({'ok': True, 'files': results}, ensure_ascii=False))


def cmd_uninstall(args: argparse.Namespace) -> None:
    require_darwin('uninstall')
    dest = install_dir()
    binary = binary_path()
    if owned_worker_pid() is not None or pid_path().is_file():
        stop_tool()
        if backup_path().is_file():
            restore_proxy_backup()
    if binary.is_file():
        try:
            completed = subprocess.run(
                [str(binary), 'uninstall'],
                cwd=str(dest),
                input='\n',
                text=True,
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SystemExit('卸载证书超时。若系统弹出管理员授权，确认后再运行 uninstall。安装目录仍保留。') from exc
        sys.stdout.write(completed.stdout)
        sys.stderr.write(completed.stderr)
        if completed.returncode != 0:
            raise SystemExit('uninstall 退出码 ' + str(completed.returncode) + '。安装目录仍保留。')
    if dest.exists():
        shutil.rmtree(dest)
        print('已删除 ' + str(dest))
    else:
        print('安装目录不存在。')


def self_check() -> None:
    checksums = parse_checksums(
        '8a110cd95f3eb36d12a9820d04fe0e63722662ddd097973bfb547f9589c2013a'
        '  wx_video_download_v261123_darwin_arm64.zip\n'
    )
    assert checksums[ASSETS['arm64']] == PINNED_SHA256[ASSETS['arm64']]
    profile = {
        'errCode': 0,
        'data': {
            'object': {
                'contact': {'nickname': '作者 A'},
                'objectDesc': {
                    'description': '说明/第一行',
                    'media': [{
                        'url': 'https://example.invalid/video',
                        'urlToken': '&token=1',
                        'decodeKey': '12345',
                    }],
                },
            },
        },
    }
    media = media_from_profile(profile)
    assert media['video_url'] == 'https://example.invalid/video&token=1'
    assert media['author'] == '作者 A'
    assert decode_key_value(media['decode_key']) == 12345
    assert output_filename(media['author'], media['description'], 'abc') == '作者_A_说明_第一行.mp4'
    long_name = output_filename('作者名字较长' * 30, '描' * 80, 'abc')
    assert len(long_name.encode('utf-8')) <= NAME_MAX_BYTES
    assert len((long_name[:-4] + COLLISION_RESERVE + '.mp4').encode('utf-8')) <= NAME_MAX_BYTES
    assert long_name.endswith('.mp4')
    old = '旧日志 微信仍在运行\n'.encode('utf-8')
    fresh = startup_log_text(old + '新日志 启动完成\n'.encode('utf-8'), len(old))
    assert '微信仍在运行' not in fresh
    assert '启动完成' in fresh
    install_exe = Path('/tmp/wx_channels_download/wx_video_download')
    assert worker_belongs_to_install(1000, str(install_exe), 1000, install_exe)
    assert not worker_belongs_to_install(1000, '/other/wx_video_download', 1000, install_exe)
    assert not worker_belongs_to_install(1001, str(install_exe), 1000, install_exe)
    assert exe_from_lsof('p10\nftxt\nn' + str(install_exe) + '\n') == str(install_exe)
    anonymous = {'data': {'authorInfo': {'nickname': '甲'}, 'feedInfo': {'description': '乙', 'coverUrl': 'https://example.invalid/c.jpg'}}}
    assert media_from_profile(anonymous)['video_url'] == ''
    shared = {'data': {'authorInfo': {'nickname': '甲'}, 'feedInfo': {'description': '乙', 'videoUrl': 'https://example.invalid/v.mp4'}}}
    assert media_from_profile(shared)['video_url'] == 'https://example.invalid/v.mp4'
    sample = 'download:\n  dir: "%UserDownloads%"\n  maxRunning: 3\nproxy:\n  hostname: 127.0.0.1\n'
    changed = set_download_dir(sample, '/tmp/WeChatChannels')
    assert 'dir: "/tmp/WeChatChannels"' in changed
    assert 'hostname: 127.0.0.1' in changed
    backup = parse_proxy_backup(
        '[Wi-Fi]\nweb_enabled=Yes\nweb_server=127.0.0.1\nweb_port=7897\n'
        'secure_enabled=No\nsecure_server=\nsecure_port=0\n'
        'socks_enabled=No\nsocks_server=\nsocks_port=0\n'
    )
    commands = restore_commands(backup[0])
    assert commands[0] == ['networksetup', '-setwebproxy', 'Wi-Fi', '127.0.0.1', '7897']
    assert commands[1] == ['networksetup', '-setwebproxystate', 'Wi-Fi', 'on']
    assert ['networksetup', '-setsecurewebproxystate', 'Wi-Fi', 'off'] in commands
    try:
        sph_id('https://example.invalid/sph/abc')
    except SystemExit:
        pass
    else:
        raise AssertionError('bad share link accepted')
    assert sph_id('https://weixin.qq.com/sph/Ab-1_c/') == 'Ab-1_c'
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw)
        target = folder / 'sph_abc.mp4'
        target.write_bytes(b'\x00\x00\x00\x18ftypisom')
        found = located_file(
            {'files': [{'file_path': str(target), 'name': 'sph_abc.mp4', 'download_dir': str(folder)}]},
            folder,
            'sph_abc.mp4',
            'abc',
            set(),
        )
        assert found == target
        assert has_ftyp(target)
    print('self-check ok')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='视频号 MP4 下载包装。不捆绑第三方二进制。')
    sub = parser.add_subparsers(dest='command', required=True)

    install = sub.add_parser('install', help='下载固定版本、核对 SHA256，并写入下载目录')
    install.add_argument('--download-dir', default=str(default_download_dir()))
    install.set_defaults(func=cmd_install)

    start = sub.add_parser('start', help='备份代理并在后台启动本地 API')
    start.add_argument('--api-timeout', type=int, default=60)
    start.add_argument('--force', action='store_true', help='微信仍在运行时只警告，不拒绝')
    start.set_defaults(func=cmd_start)

    download = sub.add_parser('download', help='等待视频号页面，解析分享链接并保存 MP4')
    download.add_argument('--output', required=True)
    download.add_argument('--status-timeout', type=int, default=180)
    download.add_argument('--download-timeout', type=int, default=900)
    download.add_argument('urls', nargs='+')
    download.set_defaults(func=cmd_download)

    stop = sub.add_parser('stop', help='停止进程，并按备份恢复系统代理')
    stop.set_defaults(func=cmd_stop)

    uninstall = sub.add_parser('uninstall', help='卸载本地根证书并删除安装目录')
    uninstall.set_defaults(func=cmd_uninstall)

    check = sub.add_parser('self-check', help='检查解析、校验和与代理恢复命令')
    check.set_defaults(func=lambda _args: self_check())
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
