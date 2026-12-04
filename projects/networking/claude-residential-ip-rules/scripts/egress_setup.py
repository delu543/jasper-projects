"""Stage, start, verify or revert a fixed-egress gate for an existing Verge rule profile."""

import argparse
from contextlib import contextmanager
import hashlib
import copy
import http.client
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import secrets
import socket
import ssl
import subprocess
import sys
import time

from claude_dns_proxy import public_v4, read_binding
from egress_guard import fingerprint
from manage import api, digest, dump, profile_path, read, save
from platform_support import (
    controller_options,
    default_mihomo,
    default_verge_dir,
    require_platform,
)
from universal import validate_mihomo_node

SCRIPTS = Path(__file__).resolve().parent
LOCK_FIELDS = (
    "mode",
    "rules",
    "proxies",
    "proxy-groups",
    "proxy-providers",
    "rule-providers",
    "listeners",
    "dns",
    "find-process-mode",
    "hosts",
)
MARK = "// managed fixed-egress generation"
JOB = "org.jasper.fixed-egress"


def projection(base, gate, group=None):
    """Transform the effective baseline, preserving unrelated routes, order and ordinary providers."""
    cfg = copy.deepcopy(base)
    if cfg.get("mode") != "rule" or cfg.get("tunnels") or cfg.get("sub-rules"):
        raise ValueError(
            "Requires a reviewed rule-mode baseline without custom tunnels/sub-rules"
        )
    groups = {g["name"]: g for g in cfg["proxy-groups"]}
    matches = [
        r.split(",")[-1]
        for r in cfg["rules"]
        if r.startswith("DOMAIN-SUFFIX,claude.ai,")
    ]
    if len(matches) != 1 or (group and group != matches[0]):
        raise ValueError(
            "Identify one existing claude.ai domain route and its fixed group"
        )
    group = matches[0]
    fixed = groups[group]
    if (
        fixed["type"] != "select"
        or len(fixed.get("proxies", [])) != 1
        or fixed.get("use")
        or fixed.get("include-all-providers")
        or fixed.get("include-all-proxies")
        or fixed.get("include-all")
    ):
        raise ValueError("Claude must use one concrete fixed node")
    leaf = fixed["proxies"][0]
    slots = [i for i, n in enumerate(cfg["proxies"]) if n["name"] == leaf]
    if len(slots) != 1:
        raise ValueError("Missing or ambiguous fixed node")
    original = cfg["proxies"][slots[0]]
    validate_mihomo_node(original)
    try:
        entrance = ipaddress.ip_address(original["server"])
        is_local = entrance.is_loopback or entrance.is_unspecified
    except ValueError:
        is_local = original["server"].lower().rstrip(".") == "localhost"
    if is_local:
        raise ValueError(
            "An existing local gateway requires checking its own binding; do not wrap twice"
        )
    listeners = [n for n in cfg.get("listeners", []) if n.get("proxy") == leaf]
    if (
        len(listeners) != 1
        or listeners[0].get("listen") != "127.0.0.1"
        or listeners[0].get("type") != "http"
        or listeners[0].get("users")
    ):
        raise ValueError("Need one existing dedicated loopback HTTP listener")
    cfg["proxies"][slots[0]] = dict(gate, name=leaf)
    protect = {leaf, group}
    # Include explicit opt-ins using another singleton selector for the protected transport.
    for _ in groups:
        protect.update(
            g["name"]
            for g in groups.values()
            if g["type"] == "select"
            and not g.get("use")
            and len(g.get("proxies", [])) == 1
            and g["proxies"][0] in protect
        )
    aliases = {
        n["name"]
        for n in cfg["proxies"]
        if n.get("server") == original.get("server")
        and n.get("port") == original.get("port")
    }
    for g in groups.values():
        if g["name"] not in protect and aliases.intersection(g.get("proxies", [])):
            raise ValueError(
                "An ordinary group contains the fixed endpoint under another name"
            )
        if (
            g.get("include-all")
            or g.get("include-all-proxies")
            or (g["name"] not in protect and protect.intersection(g.get("proxies", [])))
        ):
            raise ValueError(
                "Another group can select the protected route; review roles first"
            )
    ordered = []
    dns = cfg["dns"]["nameserver-policy"]
    if cfg["dns"].get("enable") is not True:
        raise ValueError("The current DNS policy must be enabled")
    for rule in cfg["rules"]:
        matcher, _, target = rule.rpartition(",")
        if target not in protect:
            ordered.append(rule)
            continue
        if matcher == "MATCH":
            raise ValueError("An all-traffic fixed rule conflicts with split routing")
        block = f"AND,((NETWORK,udp),({matcher})),REJECT"
        if block not in ordered:
            ordered.append(block)
        ordered.append(rule)
        if matcher.startswith(("DOMAIN-SUFFIX,", "DOMAIN,")):
            kind, domain = matcher.split(",", 1)
            dns[("+." if kind == "DOMAIN-SUFFIX" else "") + domain] = [
                f"https://{gate_dns(gate)}/dns-query#{group}"
            ]
    # DNS semantics also include entries that are not exact copies of domain rules.
    for key, values in list(dns.items()):
        entries = [values] if isinstance(values, str) else values
        if any(s.rsplit("#", 1)[-1] in protect for s in entries):
            dns[key] = [f"https://{gate_dns(gate)}/dns-query#{group}"]
    cfg["rules"] = ordered
    cfg["proxies"][slots[0]].pop("_dns_ip")
    return cfg, original, listeners[0]["port"], leaf


def gate_dns(node):
    ip = node["_dns_ip"]
    if ip not in ("1.1.1.1", "1.0.0.1"):
        raise ValueError("Choose a supported Cloudflare DoH endpoint")
    return ip


def protected_overlays(runtime, original_merge, original_script):
    if MARK in original_script:
        raise ValueError("Already managed: inspect the previous installation")
    fields = {k: runtime[k] for k in LOCK_FIELDS if k in runtime}
    fields.update(tunnels=[], **{"sub-rules": {}})
    merge = {**(original_merge or {}), **fields}
    # Native Merge is the safe path when Verge skips a failed JS enhancement.
    script = (
        MARK
        + "\nconst approved = "
        + json.dumps(fields, ensure_ascii=False)
        + ";\n"
        + "function main(config, name) {\n  let result = config;\n  try {\n"
        + "    const prior = (function (main) {\n"
        + original_script
        + '\nreturn typeof main === "function" ? main : null;\n})();\n'
        + "    if (prior) result = prior(config, name) || config;\n"
        + "  } catch (_) { result = config; }\n"
        + "  return Object.assign(result, JSON.parse(JSON.stringify(approved)));\n}\n"
    )
    return merge, script


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def development_binding(runtime, port):
    listener = next(n for n in runtime["listeners"] if n.get("port") == port)
    node = next(n for n in runtime["proxies"] if n["name"] == listener["proxy"])
    raw = json.dumps({"listener": listener, "node": node}, sort_keys=True).encode()
    return {"port": port, "fingerprint": hashlib.sha256(raw).hexdigest()}


def prepare(a):
    root = a.state.resolve()
    if root.exists():
        raise ValueError("Choose a new private state directory; keep prior receipts")
    base = a.verge_dir.resolve()
    runtime = base / "clash-verge.yaml"
    inputs = {
        str(p): digest(p)
        for p in (
            runtime,
            base / "profiles.yaml",
            base / "config.yaml",
            base / "verge.yaml",
        )
        if p.is_file()
    }
    current = read(runtime)
    index = read(base / "profiles.yaml")
    available = {row["uid"]: row for row in index["items"]}
    selected = list(dict.fromkeys([index["current"], *a.card]))
    secret = secrets.token_hex(32)
    gateway = {
        "type": "http",
        "server": "127.0.0.1",
        "port": free_port(),
        "username": "approved-local",
        "password": secret,
        "udp": False,
        "_dns_ip": a.dns_ip,
    }
    candidate, node, port, name = projection(current, gateway, a.group)
    pin = fingerprint(node)
    paths = [
        profile_path(base, r)
        for r in available.values()
        if r.get("type") in ("remote", "local") and r.get("file")
    ]
    watches = list(dict.fromkeys([*paths, *(p.resolve() for p in a.watch)]))
    # Explicit source selection is needed only when several files contain the same transport.
    search = [a.source.resolve()] if a.source else watches
    inputs.update({str(p): digest(p) for p in [*watches, *search] if p.is_file()})
    found = []
    for path in search:
        if not path.is_file():
            continue
        obj = read(path)
        if isinstance(obj, dict) and any(
            isinstance(n, dict) and fingerprint(n) == pin
            for n in obj.get("proxies") or []
        ):
            found.append(path)
    if len(found) != 1:
        raise ValueError(
            "Cannot uniquely bind the reviewed node to a source file; inspect --source"
        )
    watch = list(dict.fromkeys([found[0], *watches, runtime]))
    if not all(p.is_file() for p in watch):
        raise ValueError("Watched profile file missing")
    executable = a.mihomo
    if not executable or not executable.is_file():
        raise ValueError("Locate the installed Mihomo executable with --mihomo")
    # Existing Verge core overrides are applied after the profile's own extensions.
    # Reject conflicts here so a later reload cannot silently bypass the gate.
    core_settings = (
        read(base / "config.yaml") if (base / "config.yaml").is_file() else {}
    )
    if any(
        k in core_settings and core_settings[k] != candidate.get(k) for k in LOCK_FIELDS
    ):
        raise ValueError("Verge core override conflicts with the protected profile")
    verge_settings = (
        read(base / "verge.yaml") if (base / "verge.yaml").is_file() else {}
    )
    if verge_settings.get("enable_dns_settings"):
        raise ValueError(
            "Review the final Verge DNS override before enabling this adapter"
        )
    bootstrap = []
    try:
        ipaddress.ip_address(node["server"])
    except ValueError:
        for entry in current["dns"].get("proxy-server-nameserver") or []:
            val = entry.removesuffix("#DIRECT")
            if "#" in val:
                raise ValueError("Node hostname needs independent bootstrap DNS")
            bootstrap.append(val)
        if not bootstrap:
            raise ValueError(
                "Node hostname requires the existing reviewed bootstrap resolver"
            )
    if sys.platform == "win32" and not a.interface:
        raise ValueError(
            "Supply the reviewed physical interface alias with --interface"
        )
    patches = {}
    for uid in selected:
        row = available[uid]
        if row["type"] not in ("local", "remote"):
            raise ValueError("Choose only an intended subscription/base card")
        for kind in ("script", "merge"):
            ext = available[row["option"][kind]]
            if ext["type"] != kind:
                raise ValueError("Profile extension type mismatch")
            if any(
                other.get("uid") not in selected
                and (other.get("option") or {}).get(kind) == ext["uid"]
                for other in available.values()
            ):
                raise ValueError("Extension shared with an unmanaged profile")
        script = profile_path(base, available[row["option"]["script"]])
        merge = profile_path(base, available[row["option"]["merge"]])
        inputs.update({str(p): digest(p) for p in (merge, script)})
        merged, wrapped = protected_overlays(
            candidate, read(merge), script.read_text(encoding="utf-8-sig")
        )
        patches[merge] = dump(merged)
        patches[script] = wrapped
    patches[runtime] = dump(candidate)
    check = base / "clash-verge-check.yaml"
    if check.is_file():
        patches[check] = dump(candidate)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    if sys.platform == "win32":
        from platform_support import powershell

        sid = powershell(
            "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value"
        )
        subprocess.run(
            ["icacls", str(root), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
            check=True,
            capture_output=True,
        )
    save(root / "candidate.json", dump(candidate))
    subprocess.run(
        [str(executable), "-t", "-d", str(base), "-f", str(root / "candidate.json")],
        check=True,
        capture_output=True,
        timeout=45,
    )
    # The optional previous DNS frontend pins the entire leaf. Update its binding
    # in the same transaction without rewriting proxy settings in either client.
    frontend = None
    if sys.platform == "darwin":
        from claude_dns_setup import directory

        cfgpath = directory(Path.home()) / "config.json"
        if cfgpath.is_file():
            inputs[str(cfgpath)] = digest(cfgpath)
            front = read(cfgpath)
            if (
                Path(front["runtime"]).resolve() == runtime
                and front["upstream"] == port
            ):
                if front["binding"] != read_binding(runtime, port):
                    raise ValueError("Existing DNS frontend binding differs")
                front["binding"] = read_binding(root / "candidate.json", port)
                patches[cfgpath] = dump(front)
                frontend = front["listen"]
        devpath = Path.home() / ".local/share/claude-development-guard/config.json"
        if devpath.is_file():
            inputs[str(devpath)] = digest(devpath)
            dev = read(devpath)
            if (
                dev.get("runtimeConfig")
                and Path(dev["runtimeConfig"]).resolve() == runtime
            ):
                if dev.get("binding") != development_binding(current, port):
                    raise ValueError("External development guard binding differs")
                dev["binding"] = development_binding(candidate, port)
                patches[devpath] = dump(dev)
    payload = {
        "kernel": str(executable.resolve()),
        "watch": [*map(str, watch), str(root / "probe-request")],
        "required_paths": [str(runtime)],
        "residential": str(found[0]),
        "node_digest": pin,
        "node_name": name,
        "expected": public_v4(a.expected_ip),
        "dns_ip": a.dns_ip,
        "port": gateway["port"],
        "username": gateway["username"],
        "password": secret,
        "ttl": 120,
        "retry": 20,
        "controller": controller_options(current),
        "interface": a.interface,
        "bootstrap": bootstrap,
        "preexisting_sessions": str(root / "legacy.json"),
        "status": str(root / "status.json"),
    }
    files = []
    for i, (path, content) in enumerate(patches.items()):
        save(root / f"before-{i}", path.read_bytes())
        save(root / f"after-{i}", content)
        files.append(
            {
                "path": str(path),
                "before": digest(root / f"before-{i}"),
                "after": digest(root / f"after-{i}"),
            }
        )
    save(root / "service.json", dump(payload))
    for n in (
        "egress_guard.py",
        "egress_rehearse.py",
        "egress_setup.py",
        "claude_dns_proxy.py",
        "manage.py",
        "platform_support.py",
        "adapt.py",
        "controller.cjs",
        "universal.py",
        "mobile.py",
        "surge_adapter.py",
        "claude_dns_setup.py",
    ):
        save(root / "scripts" / n, (SCRIPTS / n).read_bytes())
    save(
        root / "src" / "policy.json",
        (SCRIPTS.parent / "src" / "policy.json").read_bytes(),
    )
    if any(digest(p) != h for p, h in inputs.items()):
        raise ValueError("Source changed while preparing; create a fresh candidate")
    save(
        root / "plan.json",
        dump(
            {
                "files": files,
                "inputs": inputs,
                "runtime": str(runtime),
                "port": port,
                "frontend": frontend,
                "cards": selected,
                "serviceHash": digest(root / "service.json"),
            }
        ),
    )
    print(
        f"Prepared {len(selected)} profile(s); watching {len(watch) - 1} local sources. Network unchanged."
    )


def public_probe(config, port, authenticated=False):
    from egress_guard import authorization

    conn = http.client.HTTPSConnection(
        "127.0.0.1", port, context=ssl.create_default_context(), timeout=18
    )
    headers = (
        {"Proxy-Authorization": authorization(config["username"], config["password"])}
        if authenticated
        else {}
    )
    try:
        ip = config["dns_ip"]
        conn.set_tunnel(ip, 443, headers=headers)
        conn.request(
            "GET", "/cdn-cgi/trace", headers={"Host": ip, "Connection": "close"}
        )
        response = conn.getresponse()
        lines = response.read(8192).decode("ascii").splitlines()
        if response.status != 200 or "ip=" + config["expected"] not in lines:
            raise ValueError("Approved egress was not observed")
    finally:
        conn.close()


def launch(root, enable):
    args = [
        sys.executable,
        str(root / "scripts/egress_guard.py"),
        str(root / "service.json"),
    ]
    if sys.platform == "darwin":
        path = Path.home() / "Library/LaunchAgents" / (JOB + ".plist")
        spec = {
            "Label": JOB,
            "ProgramArguments": args,
            "KeepAlive": True,
            "RunAtLoad": True,
            "Umask": 0o077,
            "ThrottleInterval": 10,
        }
        if path.exists() and plistlib.loads(path.read_bytes()) != spec:
            raise ValueError("Another installation owns the login service")
        key = f"gui/{os.getuid()}"
        loaded = (
            subprocess.run(
                ["launchctl", "print", key + "/" + JOB], capture_output=True
            ).returncode
            == 0
        )
        if loaded and not path.exists():
            raise ValueError("Unidentified service already loaded")
        if enable:
            if not path.exists():
                save(path, plistlib.dumps(spec))
            if not loaded:
                subprocess.run(
                    ["launchctl", "bootstrap", key, str(path)],
                    check=True,
                    capture_output=True,
                )
        else:
            if loaded:
                subprocess.run(
                    ["launchctl", "bootout", key + "/" + JOB],
                    check=True,
                    capture_output=True,
                )
            if path.exists():
                path.replace(root / f"disabled-{time.time_ns()}.plist")
        return
    import winreg

    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise ValueError(
            "A stable pythonw.exe in the selected Python environment is required"
        )
    args[0] = str(pythonw)
    cmdline = subprocess.list2cmdline(args)
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
    ) as key:
        try:
            old = winreg.QueryValueEx(key, JOB)[0]
        except FileNotFoundError:
            old = None
        if old is not None and old != cmdline:
            raise ValueError("Another installation owns the login entry")
        if enable:
            winreg.SetValueEx(key, JOB, 0, winreg.REG_SZ, cmdline)
            # An existing listener must pass the authenticated check; do not start a duplicate.
            try:
                with socket.create_connection(
                    ("127.0.0.1", read(root / "service.json")["port"]), timeout=0.5
                ):
                    return
            except OSError:
                pass
            subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        else:
            if old is not None:
                winreg.DeleteValue(key, JOB)
            save(root / "stop-request", "stop")


def check_target(root, plan, current_key, payload_key):
    for i, row in enumerate(plan["files"]):
        if (
            digest(row["path"]) != row[current_key]
            or digest(root / f"{payload_key}-{i}") != row[payload_key]
        ):
            raise ValueError(
                "A target or a backup changed independently; compare before writing"
            )


def reload_dns(plan):
    if plan.get("frontend"):
        from claude_dns_setup import LABEL

        subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}"],
            check=True,
            capture_output=True,
        )


def check_front_idle(plan):
    if plan.get("frontend"):
        r = subprocess.run(
            ["lsof", "-nP", "-iTCP:" + str(plan["frontend"]), "-sTCP:ESTABLISHED"],
            capture_output=True,
        )
        if r.returncode != 1 or r.stdout or r.stderr:
            raise ValueError(
                "Existing DNS frontend is busy; allow its connections to finish"
            )


def active_ids(cfg):
    rows = api(cfg["controller"], "/connections")["connections"] or []
    return {row["id"] for row in rows if cfg["node_name"] in (row.get("chains") or [])}


def verify(root, plan, cfg):
    opts = cfg["controller"]
    if api(opts, "/configs")["mode"] != "rule":
        raise ValueError("Live core must use rule mode")
    groups = api(opts, "/proxies")["proxies"]
    group = next(
        r.split(",")[-1]
        for r in read(plan["runtime"])["rules"]
        if r.startswith("DOMAIN-SUFFIX,claude.ai,")
    )
    if (
        groups[group].get("all") != [cfg["node_name"]]
        or groups[cfg["node_name"]].get("type", "").lower() != "http"
    ):
        raise ValueError("Active core did not adopt the local gate")
    public_probe(cfg, cfg["port"], True)
    public_probe(cfg, plan["port"])
    if plan.get("frontend"):
        public_probe(cfg, plan["frontend"])
    verify_web_route(plan, cfg)


def verify_web_route(plan, cfg):
    runtime = read(plan["runtime"])
    port = runtime.get("mixed-port") or runtime.get("port")
    if not port:
        raise ValueError(
            "Verify web routing through an available normal HTTP/mixed listener"
        )
    web = http.client.HTTPSConnection(
        "127.0.0.1", port, timeout=15, context=ssl.create_default_context()
    )
    try:
        web.set_tunnel("claude.ai", 443)
        web.connect()
        src = str(web.sock.getsockname()[1])
        rows = api(cfg["controller"], "/connections")["connections"] or []
        if not any(
            str(r["metadata"].get("sourcePort")) == src
            and cfg["node_name"] in (r.get("chains") or [])
            for r in rows
        ):
            raise ValueError(
                "Normal web listener did not select the guarded route for claude.ai"
            )
    finally:
        web.close()


def apply(root, plan, cfg):
    if (root / "activation.json").exists() and read(root / "activation.json")[
        "phase"
    ] != "restored-before-reload":
        raise ValueError("Installation already started; use status or rollback")
    for p, h in plan["inputs"].items():
        if digest(p) != h:
            raise ValueError("Inputs changed; review a fresh candidate")
    save(root / "probe-request", secrets.token_hex(16))
    public_probe(cfg, cfg["port"], True)
    check_target(root, plan, "before", "after")
    check_front_idle(plan)
    if api(cfg["controller"], "/configs")["mode"] != "rule":
        raise ValueError("Current mode changed")
    legacy = active_ids(cfg)
    save(root / "activation.json", dump({"phase": "writing"}))
    written = []
    try:
        for i, row in enumerate(plan["files"]):
            if digest(row["path"]) != row["before"]:
                raise ValueError("Concurrent edit before reload")
            save(row["path"], (root / f"after-{i}").read_bytes())
            written.append((i, row))
    except (OSError, ValueError):
        for i, row in reversed(written):
            if (
                digest(row["path"]) != row["after"]
                or digest(root / f"before-{i}") != row["before"]
            ):
                raise ValueError(
                    "Concurrent edit during recovery; inspect the private backups"
                )
            save(row["path"], (root / f"before-{i}").read_bytes())
        save(root / "activation.json", dump({"phase": "restored-before-reload"}))
        raise
    api(cfg["controller"], "/configs?force=false", "PUT", {"path": plan["runtime"]})
    # New flows already pass through the gate. Old pre-cutover tunnels can stay
    # on a verified route until the next refresh, when the guard retires them.
    save(root / "legacy.json", dump(sorted(legacy | active_ids(cfg))))
    if read(root / "status.json")["reason"].startswith("verification failed"):
        # The guard reads this marker at the next probe, even if there are no new clients.
        for row_id in legacy & active_ids(cfg):
            api(cfg["controller"], "/connections/" + row_id, "DELETE")
    reload_dns(plan)
    verify(root, plan, cfg)
    save(root / "activation.json", dump({"phase": "verified"}))


def rollback(root, plan, cfg):
    receipt = root / "activation.json"
    if not receipt.exists():
        launch(root, False)
        return
    check_front_idle(plan)
    for i, row in enumerate(plan["files"]):
        if (
            digest(row["path"]) not in (row["before"], row["after"])
            or digest(root / f"before-{i}") != row["before"]
        ):
            raise ValueError("Target changed since staging; refusing to overwrite it")
    for i, row in enumerate(plan["files"]):
        if digest(row["path"]) == row["after"]:
            save(row["path"], (root / f"before-{i}").read_bytes())
    api(cfg["controller"], "/configs?force=false", "PUT", {"path": plan["runtime"]})
    reload_dns(plan)
    launch(root, False)
    save(receipt, dump({"phase": "restored"}))


@contextmanager
def exclusive(root):
    with (root / "operation.lock").open("a+b") as handle:
        if sys.platform == "win32":
            import msvcrt

            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "action",
        choices=[
            "prepare",
            "rehearse",
            "start",
            "verify",
            "apply",
            "status",
            "rollback",
        ],
    )
    default_root = (
        Path(os.environ.get("LOCALAPPDATA", Path.home()))
        if sys.platform == "win32"
        else Path.home() / "Library/Application Support"
    ) / "JasperFixedEgress"
    p.add_argument("--state", type=Path, default=default_root)
    p.add_argument("--verge-dir", type=Path, default=default_verge_dir())
    p.add_argument("--mihomo", type=Path, default=default_mihomo())
    p.add_argument(
        "--source",
        type=Path,
        help="Approved native node cache if automatic matching is ambiguous",
    )
    p.add_argument("--watch", type=Path, action="append", default=[])
    p.add_argument(
        "--card",
        action="append",
        default=[],
        help="Additional profile UID explicitly approved to share the active routing snapshot",
    )
    p.add_argument(
        "--expected-ip", help="Previously approved public IPv4 for this installation"
    )
    p.add_argument("--dns-ip", choices=["1.0.0.1", "1.1.1.1"], default="1.0.0.1")
    p.add_argument("--interface", help="Physical egress interface; required on Windows")
    p.add_argument(
        "--group", help="Optional expected group name for the claude.ai rule"
    )
    p.add_argument(
        "--ordinary-host",
        default="github.com",
        help="Public TLS hostname known to use your ordinary proxy for rehearsal",
    )
    args = p.parse_args()
    require_platform()
    root = args.state.resolve()
    if args.action == "prepare":
        if not args.expected_ip:
            p.error("prepare requires --expected-ip")
        prepare(args)
        return
    plan = read(root / "plan.json")
    if digest(root / "service.json") != plan["serviceHash"]:
        raise ValueError("Prepared service settings changed")
    cfg = read(root / "service.json")
    with exclusive(root):
        if args.action == "rehearse":
            from egress_rehearse import rehearse

            rehearse(root, plan, cfg, args.ordinary_host)
        elif args.action == "start":
            if (root / "stop-request").exists():
                (root / "stop-request").replace(
                    root / f"previous-stop-{time.time_ns()}"
                )
            launch(root, True)
            for _ in range(90):
                try:
                    with socket.create_connection(
                        ("127.0.0.1", cfg["port"]), timeout=0.3
                    ):
                        break
                except OSError:
                    time.sleep(0.15)
            public_probe(cfg, cfg["port"], True)
        elif args.action == "apply":
            apply(root, plan, cfg)
        elif args.action == "verify":
            verify(root, plan, cfg)
        elif args.action == "rollback":
            rollback(root, plan, cfg)
        else:
            print(
                "Last gate observation:",
                read(root / "status.json")
                if (root / "status.json").is_file()
                else "not started",
            )
            print(
                "Installation:",
                read(root / "activation.json")
                if (root / "activation.json").exists()
                else "staged",
            )
            return
    print(args.action, "complete")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        StopIteration,
        subprocess.SubprocessError,
        http.client.HTTPException,
    ) as error:
        # Third-party exceptions and command lines can contain private values.
        print(
            "Fixed-egress action stopped.",
            str(error) if type(error) is ValueError else type(error).__name__,
            file=sys.stderr,
        )
        raise SystemExit(1)
