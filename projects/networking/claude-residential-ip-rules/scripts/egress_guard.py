"""Loopback CONNECT gate for one approved residential transport. No tokens in diagnostics."""

import asyncio
import base64
import contextlib
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time

from claude_dns_proxy import authority, answer_addresses, Resolver, TIMEOUT
from urllib.parse import urlencode


def read_yaml(path):
    from manage import read

    return read(path)


def fingerprint(node):
    identity = {k: value for k, value in node.items() if k != "name"}
    return hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def authorization(user, password):
    return "Basic " + base64.b64encode((user + ":" + password).encode()).decode()


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(value, ensure_ascii=False).encode())
    os.replace(f.name, path)


class Transport:
    """Private probe and data core. It can reach destinations only through the pinned leaf."""

    def __init__(self, config, directory):
        self.cfg = config
        self.directory = directory
        self.cfg["dns_ip"] = str(ipaddress.IPv4Address(config["dns_ip"]))
        self.proc = None
        self.key = None
        self.interface = None
        self.auth = None
        self.port = None

    async def stop(self):
        p, self.proc = self.proc, None
        if p is not None and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 4)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()

    async def ensure(self, node):
        interface = self.cfg.get("interface")
        if not interface and sys.platform == "darwin":
            route = await asyncio.to_thread(
                subprocess.check_output,
                ["/sbin/route", "-n", "get", "default"],
                text=True,
                timeout=4,
            )
            found = re.search(r"(?m)^\s*interface:\s*(en[0-9]+)\s*$", route)
            interface = found[1] if found else None
        if not interface:
            raise ValueError("physical route unavailable")
        key = fingerprint(node)
        if (
            self.proc
            and self.proc.returncode is None
            and (self.key, self.interface) == (key, interface)
        ):
            return
        await self.stop()
        self.interface, self.key = interface, key
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        password = secrets.token_hex(24)
        self.auth = authorization("internal", password)
        name = "approved-transport"
        private = {
            "mixed-port": self.port,
            "authentication": ["internal:" + password],
            "skip-auth-prefixes": [],
            "allow-lan": False,
            "bind-address": "127.0.0.1",
            "ipv6": False,
            "mode": "rule",
            "log-level": "silent",
            "tun": {"enable": False},
            "dns": {"enable": False},
            "geo-auto-update": False,
            "interface-name": interface,
            "proxies": [dict(node, name=name)],
            "proxy-groups": [],
            "rules": ["MATCH," + name],
            "profile": {"store-selected": False, "store-fake-ip": False},
        }
        if self.cfg.get("bootstrap"):
            private["dns"].update(
                enable=True,
                listen="127.0.0.1:0",
                nameserver=self.cfg["bootstrap"],
                **{"proxy-server-nameserver": self.cfg["bootstrap"]},
            )
        config_path = self.directory / "core.json"
        atomic_json(config_path, private)
        self.proc = await asyncio.create_subprocess_exec(
            self.cfg["kernel"],
            "-d",
            str(self.directory),
            "-f",
            str(config_path),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(75):
            if self.proc.returncode is not None:
                raise OSError("private core exited")
            try:
                _, w = await asyncio.open_connection("127.0.0.1", self.port)
                w.close()
                await w.wait_closed()
                return
            except OSError:
                await asyncio.sleep(0.08)
        raise OSError("private core not ready")

    def https(self, host, path, accept, address=None):
        proxy = http.client.HTTPConnection("127.0.0.1", self.port, timeout=TIMEOUT)
        proxy.set_tunnel(
            address or host, 443, headers={"Proxy-Authorization": self.auth}
        )
        c = http.client.HTTPConnection(host, 443, timeout=TIMEOUT)
        try:
            proxy.connect()
            c.auto_open = 0
            c.sock = ssl.create_default_context().wrap_socket(
                proxy.sock, server_hostname=host
            )
            proxy.sock = None
            c.request(
                "GET",
                path,
                headers={
                    "Host": host,
                    "Accept": accept,
                    "Cache-Control": "no-cache",
                    "Connection": "close",
                },
            )
            r = c.getresponse()
            data = r.read(65537)
            if r.status != 200 or len(data) > 65536:
                raise ValueError("verifier response invalid")
            return data
        finally:
            c.close()
            proxy.close()

    def egress(self):
        # Test the DNS destination itself plus an independent HTTPS service using the SAME
        # DoH -> numeric destination -> original TLS name sequence as application traffic.
        body = self.https(
            self.cfg["dns_ip"],
            "/cdn-cgi/trace?check=" + secrets.token_hex(6),
            "text/plain",
        )
        ips = re.findall(rb"(?m)^ip=([^\r\n]+)\r?$", body)
        if len(ips) != 1:
            raise ValueError("missing DNS-path egress")
        dns_ip = str(ipaddress.ip_address(ips[0].decode("ascii")))
        host = "checkip.amazonaws.com"
        addresses, _ = self.lookup(host)
        web_ip = str(
            ipaddress.ip_address(
                self.https(host, "/", "text/plain", addresses[0])
                .strip()
                .decode("ascii")
            )
        )
        if dns_ip != web_ip:
            raise ValueError("egress probes disagree")
        return web_ip

    def lookup(self, host):
        path = "/dns-query?" + urlencode({"name": host, "type": "A"})
        return answer_addresses(
            json.loads(self.https(self.cfg["dns_ip"], path, "application/dns-json")),
            host,
        )

    async def dial(self, ip, port):
        if ip in {"1.0.0.1", "1.1.1.1"} and ip != self.cfg["dns_ip"]:
            raise OSError("unapproved destination path")
        r, w = await asyncio.open_connection("127.0.0.1", self.port, limit=16384)
        try:
            target = ip + ":" + str(port)
            w.write(
                f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\nProxy-Authorization: {self.auth}\r\n\r\n".encode()
            )
            await w.drain()
            response = await r.readuntil(b"\r\n\r\n")
            if not re.match(rb"HTTP/1\.[01] 200(?: |\r\n)", response):
                raise OSError("upstream refused")
            return r, w
        except BaseException:
            w.close()
            raise


class PrivateDNS(Resolver):
    def __init__(self, transport):
        super().__init__(0)
        self.transport = transport

    async def refresh(self, host):
        try:
            ips, ttl = await asyncio.to_thread(self.transport.lookup, host)
            if ttl:
                self.cache[host] = time.monotonic() + ttl, ips
                if len(self.cache) > 1024:
                    self.cache.popitem(last=False)
            return ips
        finally:
            self.inflight.pop(host, None)


class Gate:
    def __init__(self, cfg, transport):
        self.cfg = cfg
        self.transport = transport
        self.resolver = PrivateDNS(transport)
        self.paths = [Path(p) for p in cfg["watch"]]
        self.required_paths = {
            Path(cfg["residential"]),
            *[Path(p) for p in cfg.get("required_paths", [])],
        }
        self.stamp = None
        self.next_check = 0
        self.open = False
        self.lock = asyncio.Lock()
        self.streams = set()
        self.clients = 0
        self.last_status = None
        self.auth = authorization(cfg["username"], cfg["password"])

    def version_now(self):
        fields = []
        for path in self.paths:
            try:
                stat = path.stat()
                fields.append((stat.st_ino, stat.st_size, stat.st_mtime_ns))
            except FileNotFoundError:
                if path in self.required_paths:
                    return None
                fields.append(None)
            except OSError:
                return None
        return tuple(fields)

    def node(self):
        src = read_yaml(Path(self.cfg["residential"]))
        if not isinstance(src, dict) or not isinstance(src.get("proxies"), list):
            raise ValueError("unapproved node")
        nodes = [
            n
            for n in src["proxies"]
            if isinstance(n, dict) and fingerprint(n) == self.cfg["node_digest"]
        ]
        if not nodes:
            raise ValueError("unapproved node")
        # Duplicate labels for byte-identical transports do not change the route.
        return nodes[0]

    def status(self, reason):
        self.last_status = reason
        atomic_json(
            Path(self.cfg["status"]),
            {
                "state": "open" if self.open else "closed",
                "reason": reason,
                "time": time.time(),
                "pid": os.getpid(),
            },
        )

    async def admit(self, force_check=False):
        now = time.monotonic()
        stamp = self.version_now()
        if (
            not force_check
            and stamp is not None
            and stamp == self.stamp
            and now < self.next_check
            and self.open
        ):
            return True
        async with self.lock:
            stamp = self.version_now()
            now = time.monotonic()
            if stamp == self.stamp and now < self.next_check and not force_check:
                return self.open
            self.open = False
            self.status("verifying")
            try:
                if stamp is None:
                    raise ValueError("missing source")
                if stamp != self.stamp and self.cfg.get("preexisting_sessions"):
                    legacy_file = Path(self.cfg["preexisting_sessions"])
                    if legacy_file.is_file():
                        known = json.loads(legacy_file.read_text())
                        if known:
                            await self.retire_legacy(set(known), required=True)
                            atomic_json(legacy_file, [])
                node = await asyncio.to_thread(self.node)
                await self.transport.ensure(node)
                ip = await asyncio.to_thread(self.transport.egress)
                if ip != self.cfg["expected"]:
                    raise ValueError("egress mismatch")
                if stamp != self.version_now():
                    raise ValueError("source changed during probe")
                self.open = True
                self.stamp = stamp
                self.next_check = time.monotonic() + self.cfg["ttl"]
                self.status("verified")
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                http.client.HTTPException,
                subprocess.SubprocessError,
                asyncio.TimeoutError,
            ) as exc:
                safe_reasons = {
                    "unapproved node",
                    "source changed during probe",
                    "egress mismatch",
                    "egress probes disagree",
                    "missing source",
                    "missing DNS-path egress",
                    "verifier response invalid",
                    "private core exited",
                    "physical route unavailable",
                    "private core not ready",
                }
                self.failure_reason = (
                    str(exc) if str(exc) in safe_reasons else type(exc).__name__
                )
                self.stamp = stamp
                self.next_check = time.monotonic() + self.cfg["retry"]
                # Close already admitted app-side and transport-side streams on negative or inconclusive evidence.
                for w in tuple(self.streams):
                    w.transport.abort()
                self.resolver.cache.clear()
                self.status("verification failed: " + self.failure_reason)
                await self.retire_legacy()
            return self.open

    async def retire_legacy(self, ids=None, required=False):
        if not self.cfg.get("controller"):
            return

        def close():
            from manage import api

            for row in api(self.cfg["controller"], "/connections")["connections"] or []:
                if ids is not None and row["id"] not in ids:
                    continue
                if self.cfg["node_name"] not in (row.get("chains") or []):
                    continue
                if re.fullmatch(r"[a-fA-F0-9-]{36}", row["id"]):
                    api(self.cfg["controller"], "/connections/" + row["id"], "DELETE")

        if required:
            await asyncio.to_thread(close)
        elif Path(self.cfg["preexisting_sessions"]).is_file():
            # The installation marker is written at cutover. A standby probe that
            # fails before activation must leave the previous network alone.
            with contextlib.suppress(
                OSError,
                ValueError,
                KeyError,
                subprocess.SubprocessError,
                http.client.HTTPException,
            ):
                await asyncio.to_thread(close)

    async def monitor(self):
        while True:
            stamp = self.version_now()
            if (
                stamp != self.stamp
                or (self.streams or not self.open)
                and time.monotonic() >= self.next_check
            ):
                await self.admit()
            await asyncio.sleep(0.25)

    async def pipe(self, r, w):
        while True:
            data = await r.read(65536)
            if not data:
                if w.can_write_eof():
                    w.write_eof()
                    await w.drain()
                return
            if not await self.admit():
                raise OSError("closed")
            w.write(data)
            await w.drain()

    async def relay(self, cr, cw, pr, pw):
        a = asyncio.create_task(self.pipe(cr, pw))
        b = asyncio.create_task(self.pipe(pr, cw))
        try:
            done, _ = await asyncio.wait([a, b], return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            if b not in done:
                await b
        finally:
            for t in (a, b):
                t.cancel()
            await asyncio.gather(a, b, return_exceptions=True)

    async def client(self, r, w):
        self.clients += 1
        peer = None
        accepted = False
        try:
            if self.clients > 256:
                raise OSError("busy")
            head = (await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), TIMEOUT)).decode(
                "ascii"
            )
            rows = head.split("\r\n")
            method, target, _ = rows[0].split()
            hdr = {
                k.strip().lower(): val.strip()
                for k, sep, val in (line.partition(":") for line in rows[1:])
                if sep
            }
            if method != "CONNECT" or not hmac.compare_digest(
                hdr.get("proxy-authorization", ""), self.auth
            ):
                raise ValueError("invalid local request")
            host, port = authority(target)
            if not await self.admit():
                raise OSError("closed")
            for ip in (await self.resolver.lookup(host))[:4]:
                try:
                    peer = await asyncio.wait_for(
                        self.transport.dial(ip, port), TIMEOUT
                    )
                    break
                except (OSError, EOFError):
                    continue
            if peer is None or not await self.admit():
                raise OSError("closed")
            self.streams.update((w, peer[1]))
            accepted = True
            w.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await w.drain()
            await self.relay(r, w, peer[0], peer[1])
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            EOFError,
            http.client.HTTPException,
            subprocess.SubprocessError,
            asyncio.TimeoutError,
            asyncio.LimitOverrunError,
        ):
            if not accepted:
                w.write(
                    b"HTTP/1.1 502 Route unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
                with contextlib.suppress(OSError):
                    await w.drain()
        finally:
            self.streams.discard(w)
            if peer:
                self.streams.discard(peer[1])
                peer[1].close()
            w.close()
            self.clients -= 1


async def main(config):
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="approved-transport-") as d:
        transport = Transport(config, Path(d))
        gate = Gate(config, transport)
        gate.status("starting")
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        if sys.platform != "win32":
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, stop.set)
        server = await asyncio.start_server(
            gate.client, "127.0.0.1", config["port"], limit=16384
        )
        monitor = asyncio.create_task(gate.monitor())
        try:
            async with server:
                while not stop.is_set():
                    if (Path(config["status"]).parent / "stop-request").is_file():
                        break
                    try:
                        await asyncio.wait_for(stop.wait(), 1)
                    except asyncio.TimeoutError:
                        pass
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            for w in tuple(gate.streams):
                w.transport.abort()
            await transport.stop()


if __name__ == "__main__":
    asyncio.run(main(json.loads(Path(sys.argv[1]).read_bytes())))
