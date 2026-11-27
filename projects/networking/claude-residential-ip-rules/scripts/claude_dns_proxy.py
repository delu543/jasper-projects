"""Loopback HTTPS CONNECT service. Both DNS and application TCP use one upstream."""
import argparse
import asyncio
from collections import OrderedDict
import contextlib
import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import socket
import ssl
import subprocess
import time
from urllib.parse import urlencode

LOOPBACK = '127.0.0.1'
RESOLVERS = ('1.1.1.1', '1.0.0.1')
MAX_CONNECTIONS = 256
MAX_ANSWERS = 1024
MAX_LOOKUPS = 32
TIMEOUT = 8
LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
INTERNAL = ('localhost', 'local', 'internal', 'lan', 'home.arpa', 'onion', 'invalid', 'test')


def public_v4(text):
    ip = ipaddress.ip_address(text)
    if ip.version != 4 or not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ValueError('A public IPv4 destination is required')
    return str(ip)


def authority(text):
    host, separator, port = text.rpartition(':')
    if not separator or not re.fullmatch(r'[0-9]{1,5}', port) or not 1 <= int(port) <= 65535:
        raise ValueError('Invalid CONNECT target')
    host = host.removesuffix('.').lower()
    if re.fullmatch(r'[0-9.]+', host):
        return public_v4(host), int(port)
    if (len(host) > 253 or '.' not in host or any(not LABEL.fullmatch(x) for x in host.split('.'))
            or any(host == suffix or host.endswith('.' + suffix) for suffix in INTERNAL)):
        raise ValueError('Invalid public hostname')
    return host, int(port)


def read_binding(path, port):
    raw = path.read_bytes()
    try:
        data = json.loads(raw)
    except ValueError:
        # The supported macOS environment has Ruby/Psych even without PyYAML.
        command = 'puts JSON.generate(YAML.safe_load(STDIN.read, permitted_classes: [Time, Symbol], aliases: true))'
        parsed = subprocess.run(['/usr/bin/ruby', '-ryaml', '-rjson', '-e', command],
                                input=raw, capture_output=True, check=True, timeout=6)
        data = json.loads(parsed.stdout)
    listeners = [x for x in data.get('listeners', []) if x.get('port') == port]
    if len(listeners) != 1:
        raise ValueError('Dedicated port missing or ambiguous')
    listener = listeners[0]
    if listener.get('listen') != LOOPBACK or listener.get('type') != 'http' or listener.get('users'):
        raise ValueError('Upstream must be a dedicated loopback HTTP listener')
    nodes = [x for x in data.get('proxies', []) if x.get('name') == listener.get('proxy')]
    if len(nodes) != 1 or nodes[0].get('type') not in {
        'vless', 'vmess', 'trojan', 'ss', 'ssr', 'socks5', 'http', 'hysteria', 'hysteria2',
        'tuic', 'anytls', 'wireguard', 'ssh', 'snell', 'mieru',
    } or not nodes[0].get('server'):
        raise ValueError('Dedicated listener must pin one concrete remote node')
    if nodes[0].get('dialer-proxy'):
        raise ValueError('A separate upstream chain requires additional verification')
    value = json.dumps([listener, nodes[0]], sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(value).hexdigest()


class Binding:
    def __init__(self, config):
        self.path = Path(config['runtime'])
        self.port = config['upstream']
        self.digest = config['binding']
        self.stamp = None
        self.lock = asyncio.Lock()

    async def verify(self):
        async with self.lock:
            stat = self.path.stat()
            stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if stamp != self.stamp:
                if await asyncio.to_thread(read_binding, self.path, self.port) != self.digest:
                    raise ValueError('Dedicated listener or fixed node changed')
                self.stamp = stamp


def answer_addresses(data, hostname):
    if data.get('Status') != 0 or data.get('TC'):
        raise ValueError('Cloudflare did not return a complete answer')
    records = data.get('Answer', [])
    name = hostname
    ttl = 300
    for _ in range(12):
        rows = [r for r in records if r.get('name', '').lower().rstrip('.') == name]
        addresses = [r for r in rows if r.get('type') == 1]
        if addresses:
            ips = tuple(dict.fromkeys(public_v4(r['data']) for r in addresses))
            return ips, max(0, min(ttl, *(int(r['TTL']) for r in addresses)))
        aliases = [r for r in rows if r.get('type') == 5]
        if len(aliases) != 1:
            break
        name = aliases[0]['data'].lower().rstrip('.')
        ttl = min(ttl, int(aliases[0]['TTL']))
    raise ValueError('No usable public IPv4 answer')


def doh(port, host):
    context = ssl.create_default_context()
    for resolver in RESOLVERS:
        # HTTPSConnection verifies the certificate for the CONNECT destination.
        conn = http.client.HTTPSConnection(LOOPBACK, port, timeout=TIMEOUT, context=context)
        conn.set_tunnel(resolver, 443)
        try:
            conn.request('GET', '/dns-query?' + urlencode({'name': host, 'type': 'A'}),
                         headers={'Accept': 'application/dns-json', 'Host': resolver})
            response = conn.getresponse()
            if response.status != 200:
                continue
            body = response.read(65537)
            if len(body) > 65536:
                raise ValueError('Oversized DNS reply')
            return answer_addresses(json.loads(body), host)
        except (OSError, http.client.HTTPException):
            continue
        finally:
            conn.close()
    raise OSError('Cloudflare DNS unavailable through the fixed listener')


class Resolver:
    def __init__(self, port):
        self.port = port
        self.cache = OrderedDict()
        self.inflight = {}

    async def lookup(self, host):
        if re.fullmatch(r'[0-9.]+', host):
            return (public_v4(host),)
        entry = self.cache.get(host)
        if entry and entry[0] > time.monotonic():
            self.cache.move_to_end(host)
            return entry[1]
        if host not in self.inflight:
            if len(self.inflight) >= MAX_LOOKUPS:
                raise OSError('DNS busy')
            self.inflight[host] = asyncio.create_task(self.refresh(host))
        return await asyncio.shield(self.inflight[host])

    async def refresh(self, host):
        try:
            addresses, ttl = await asyncio.to_thread(doh, self.port, host)
            if ttl:
                self.cache[host] = time.monotonic() + ttl, addresses
                self.cache.move_to_end(host)
                if len(self.cache) > MAX_ANSWERS:
                    self.cache.popitem(last=False)
            return addresses
        finally:
            self.inflight.pop(host, None)


async def upstream(port, ip, destination_port):
    reader, writer = await asyncio.open_connection(LOOPBACK, port, limit=16384)
    try:
        target = f'{public_v4(ip)}:{destination_port}'
        writer.write(f'CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n'.encode('ascii'))
        await writer.drain()
        headers = await reader.readuntil(b'\r\n\r\n')
        if not re.match(rb'HTTP/1\.[01] 200(?: |\r\n)', headers):
            raise OSError('Upstream refused tunnel')
        return reader, writer
    except BaseException:
        writer.close()
        raise


async def copy_stream(reader, writer):
    while True:
        data = await reader.read(65536)
        if not data:
            if writer.can_write_eof():
                writer.write_eof()
                await writer.drain()
            return
        writer.write(data)
        await writer.drain()


async def tunnel(client, peer):
    send = asyncio.create_task(copy_stream(client[0], peer[1]))
    receive = asyncio.create_task(copy_stream(peer[0], client[1]))
    try:
        done, _ = await asyncio.wait([send, receive], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if receive not in done:
            await receive
    finally:
        for task in (send, receive):
            task.cancel()
        await asyncio.gather(send, receive, return_exceptions=True)


class Service:
    def __init__(self, config):
        self.port = config['upstream']
        self.binding = Binding(config)
        self.resolver = Resolver(self.port)
        self.active = 0

    async def connect(self, client, writer):
        self.active += 1
        peer = None
        status = 502
        try:
            if self.active > MAX_CONNECTIONS:
                status = 503
                raise OSError('Busy')
            request = await asyncio.wait_for(client.readuntil(b'\r\n\r\n'), TIMEOUT)
            method, target, version = request.split(b'\r\n', 1)[0].decode('ascii').split()
            if method != 'CONNECT' or version not in ('HTTP/1.0', 'HTTP/1.1'):
                status = 405
                raise ValueError('This listener only accepts CONNECT')
            host, destination_port = authority(target)
            await self.binding.verify()
            for ip in (await self.resolver.lookup(host))[:4]:
                try:
                    peer = await asyncio.wait_for(upstream(self.port, ip, destination_port), TIMEOUT)
                    break
                except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
                    pass
            if peer is None:
                raise OSError('Fixed upstream unavailable')
            writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            await writer.drain()
            await tunnel((client, writer), peer)
        except (OSError, asyncio.TimeoutError, ValueError, KeyError, TypeError, asyncio.LimitOverrunError,
                EOFError, subprocess.SubprocessError, http.client.HTTPException):
            if peer is None:
                writer.write(f'HTTP/1.1 {status} Request failed\r\nConnection: close\r\nContent-Length: 0\r\n\r\n'.encode())
                with contextlib.suppress(OSError):
                    await writer.drain()
        finally:
            if peer is not None:
                peer[1].close()
            writer.close()
            self.active -= 1


async def serve(config):
    if config['listen'] == config['upstream']:
        raise ValueError('Listener must differ from upstream')
    service = Service(config)
    await service.binding.verify()
    server = await asyncio.start_server(service.connect, LOOPBACK, config['listen'], limit=16384)
    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path)
    args = parser.parse_args()
    asyncio.run(serve(json.loads(args.config.read_bytes())))
