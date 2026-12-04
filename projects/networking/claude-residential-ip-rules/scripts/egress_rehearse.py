"""Exercise a prepared profile using disposable cores, copied subscriptions and local ports."""

import copy
import http.client
import json
from pathlib import Path
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener, Request

from egress_setup import free_port, public_probe
from manage import read, save


def wait(test, deadline=40):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        try:
            if test():
                return
        except (OSError, ValueError, http.client.HTTPException):
            pass
        time.sleep(0.15)
    raise ValueError("Disposable instance did not reach the expected state")


def connect(port, host):
    c = http.client.HTTPSConnection(
        "127.0.0.1", port, timeout=12, context=ssl.create_default_context()
    )
    try:
        c.set_tunnel(host, 443)
        c.connect()
        return c
    except BaseException:
        c.close()
        raise


def rehearse(root, plan, service, ordinary_host="github.com"):
    from claude_dns_proxy import authority

    ordinary_host, _ = authority(ordinary_host + ":443")
    baseline = read(root / "candidate.json")
    base = Path(plan["runtime"]).parent
    with tempfile.TemporaryDirectory(prefix="private-egress-") as td:
        data = Path(td)
        ports = set()
        while len(ports) < 5:
            ports.add(free_port())
        normal, dedicated, control, dns, gate = sorted(ports)
        cfg = {
            k: copy.deepcopy(baseline[k])
            for k in (
                "rules",
                "proxies",
                "proxy-groups",
                "dns",
                "proxy-providers",
                "rule-providers",
                "geodata-mode",
                "hosts",
                "find-process-mode",
            )
            if k in baseline
        }
        auth = secrets.token_hex(24)
        cfg.update(
            {
                "mode": "rule",
                "mixed-port": normal,
                "tun": {"enable": False},
                "allow-lan": False,
                "bind-address": "127.0.0.1",
                "external-controller": "127.0.0.1:" + str(control),
                "secret": auth,
                "geo-auto-update": False,
                "log-level": "silent",
                "listeners": [
                    {
                        "type": "http",
                        "name": "protected-test",
                        "listen": "127.0.0.1",
                        "port": dedicated,
                        "proxy": service["node_name"],
                    }
                ],
            }
        )
        if service.get("interface"):
            cfg["interface-name"] = service["interface"]
        elif sys.platform == "darwin":
            route = subprocess.check_output(
                ["/sbin/route", "-n", "get", "default"], text=True
            )
            match = re.search(r"(?m)^\s*interface:\s*(en\d+)\s*$", route)
            if not match:
                raise ValueError("Physical interface required for isolated test")
            cfg["interface-name"] = match[1]
        cfg["dns"]["listen"] = "127.0.0.1:" + str(dns)
        next(n for n in cfg["proxies"] if n["name"] == service["node_name"])["port"] = (
            gate
        )
        # Never fetch or write back to a production provider cache during a test.
        for kind in ("proxy-providers", "rule-providers"):
            for i, p in enumerate(cfg.get(kind, {}).values()):
                if p.get("type") == "inline":
                    continue
                if p.get("type") not in ("http", "file") or not p.get("path"):
                    raise ValueError(
                        "Export a readable provider cache for the rehearsal"
                    )
                src = base / Path(p["path"])
                rel = kind + str(i) + src.suffix
                shutil.copyfile(src, data / rel)
                p.update(type="file", path="./" + rel)
                p.pop("url", None)
        for name in ("Country.mmdb", "geoip.dat", "geosite.dat", "ASN.mmdb"):
            if (base / name).is_file():
                shutil.copyfile(base / name, data / name)
        source = data / "residential.json"
        shutil.copyfile(service["residential"], source)
        candidate = data / "core.json"
        save(candidate, json.dumps(cfg))
        status = data / "status.json"
        isolated = dict(
            service,
            controller=None,
            residential=str(source),
            status=str(status),
            port=gate,
            required_paths=[str(candidate)],
            watch=[str(candidate), str(source)],
            retry=1,
        )
        isolated.pop("preexisting_sessions", None)
        save(data / "service.json", json.dumps(isolated))
        opener = build_opener(ProxyHandler({}))

        def api(path):
            request = Request(
                "http://127.0.0.1:" + str(control) + path,
                headers={"Authorization": "Bearer " + auth},
            )
            with opener.open(request, timeout=3) as r:
                return json.load(r)

        def route(host, protected):
            c = connect(normal, host)
            try:
                source_port = str(c.sock.getsockname()[1])
                rows = api("/connections")["connections"] or []
                row = next(
                    (
                        r
                        for r in rows
                        if str(r["metadata"].get("sourcePort")) == source_port
                    ),
                    None,
                )
                if not row or (service["node_name"] in row["chains"]) != protected:
                    return False
                return protected or not any(
                    n in ("DIRECT", "REJECT") for n in row["chains"]
                )
            finally:
                c.close()

        children = []
        try:
            for args in (
                [service["kernel"], "-d", td, "-f", str(candidate)],
                [
                    sys.executable,
                    str(root / "scripts/egress_guard.py"),
                    str(data / "service.json"),
                ],
            ):
                children.append(
                    subprocess.Popen(
                        args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                    )
                )
            wait(
                lambda: status.is_file()
                and read(status)["state"] == "open"
                and api("/configs")["mode"] == "rule"
            )
            public_probe(isolated, dedicated)
            if not route("claude.ai", True) or not route(ordinary_host, False):
                raise ValueError(
                    "Baseline web or ordinary test path did not match; inspect local routing"
                )
            original = source.read_bytes()
            save(source, json.dumps({"proxies": []}))
            wait(
                lambda: read(status)["reason"] == "verification failed: unapproved node"
            )
            for port, host in [(normal, "claude.ai"), (dedicated, isolated["dns_ip"])]:
                try:
                    c = connect(port, host)
                except (OSError, http.client.HTTPException):
                    continue
                c.close()
                raise ValueError("Protected TLS succeeded after removal")
            if not route(ordinary_host, False):
                raise ValueError("Ordinary proxy did not survive")
            save(source, original)
            wait(lambda: read(status)["state"] == "open")
            public_probe(isolated, dedicated)
        finally:
            # Ask the guard to reap its own secondary core, including on Windows.
            save(data / "stop-request", "stop")
            for child in reversed(children):
                if child is children[0]:
                    child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    print(
        "Disposable web, dedicated and ordinary TLS paths, node loss, and recovery passed."
    )
