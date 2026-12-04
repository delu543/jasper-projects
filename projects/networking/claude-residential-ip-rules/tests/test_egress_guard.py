import asyncio
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import egress_setup as setup
from egress_guard import Gate, fingerprint

NODE = {
    "name": "owner label",
    "server": "proxy.invalid",
    "port": 8443,
    "type": "http",
    "password": "synthetic",
}
GROUP = "fixed test"
GATE = {
    "type": "http",
    "server": "127.0.0.1",
    "port": 24235,
    "username": "local",
    "password": "synthetic",
    "_dns_ip": "1.0.0.1",
}
BASE = {
    "mode": "rule",
    "proxies": [NODE],
    "proxy-groups": [{"name": GROUP, "type": "select", "proxies": [NODE["name"]]}],
    "listeners": [
        {
            "name": "dedicated",
            "type": "http",
            "listen": "127.0.0.1",
            "port": 24000,
            "proxy": NODE["name"],
        }
    ],
    "rules": [
        "DOMAIN-SUFFIX,claude.ai," + GROUP,
        "DOMAIN-SUFFIX,local,DIRECT",
        "MATCH,ordinary",
    ],
    "dns": {"enable": True, "nameserver-policy": {"+.local": ["preserve"]}},
    "tun": {"enable": False},
}


class Routing(unittest.TestCase):
    def test_existing_roles(self):
        cfg, node, port, leaf = setup.projection(BASE, GATE)
        self.assertEqual(fingerprint(node), fingerprint(dict(NODE, name="renamed")))
        self.assertNotEqual(
            fingerprint(node), fingerprint(dict(NODE, password="rotated"))
        )
        self.assertEqual(cfg["rules"][1:], BASE["rules"])
        self.assertEqual(
            cfg["rules"][0], "AND,((NETWORK,udp),(DOMAIN-SUFFIX,claude.ai)),REJECT"
        )
        self.assertEqual(cfg["dns"]["nameserver-policy"]["+.local"], ["preserve"])
        self.assertEqual(
            cfg["dns"]["nameserver-policy"]["+.claude.ai"],
            ["https://1.0.0.1/dns-query#" + GROUP],
        )
        self.assertNotIn("_dns_ip", cfg["proxies"][0])
        self.assertEqual((port, leaf, cfg["tun"]), (24000, NODE["name"], BASE["tun"]))

    def test_ordinary_overlap(self):
        base = copy.deepcopy(BASE)
        base["proxy-groups"].append(
            {
                "name": "ordinary",
                "type": "fallback",
                "proxies": [NODE["name"], "DIRECT"],
            }
        )
        with self.assertRaises(ValueError):
            setup.projection(base, GATE)

    def test_earlier_exception_and_dynamic_fixed_group(self):
        base = copy.deepcopy(BASE)
        base["rules"].insert(0, "DOMAIN-SUFFIX,local,DIRECT")
        result = setup.projection(base, GATE)[0]
        self.assertEqual(result["rules"][0], base["rules"][0])
        base["proxy-groups"][0]["include-all-providers"] = True
        with self.assertRaises(ValueError):
            setup.projection(base, GATE)

    def test_interrupted_write_recovers_only_owned_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rows = []
            for i in range(2):
                target = root / f"target{i}"
                for path, data in [
                    (target, "old"),
                    (root / f"before-{i}", "old"),
                    (root / f"after-{i}", "new"),
                ]:
                    setup.save(path, data)
                rows.append(
                    {
                        "path": str(target),
                        "before": setup.digest(target),
                        "after": setup.digest(root / f"after-{i}"),
                    }
                )
            plan = {"files": rows, "inputs": {}, "runtime": rows[1]["path"]}
            real_save = setup.save

            def interrupt(path, data):
                if str(path) == rows[1]["path"]:
                    raise OSError("synthetic write failure")
                real_save(path, data)

            with (
                patch.object(setup, "public_probe"),
                patch.object(setup, "active_ids", return_value=set()),
                patch.object(setup, "api", return_value={"mode": "rule"}),
                patch.object(setup, "save", side_effect=interrupt),
            ):
                with self.assertRaises(OSError):
                    setup.apply(root, plan, {"port": 12345, "controller": {}})
            self.assertTrue(all(setup.digest(r["path"]) == r["before"] for r in rows))
            self.assertEqual(
                setup.read(root / "activation.json")["phase"], "restored-before-reload"
            )

    def test_js_failure_and_upstream_default(self):
        cfg = setup.projection(BASE, GATE)[0]
        for old in (
            'function main() {throw Error("sample")}',
            'function main(c) { c.rules=["MATCH,DIRECT"]; return c }',
            "// intentionally empty",
        ):
            merge, script = setup.protected_overlays(cfg, {"unrelated": 42}, old)
            self.assertEqual(merge["rules"], cfg["rules"])
            self.assertEqual(merge["unrelated"], 42)
            result = subprocess.check_output(
                [
                    "node",
                    "-e",
                    script
                    + '\nconsole.log(JSON.stringify(main({rules:["MATCH,DIRECT"]},"sample")))',
                ]
            )
            result = json.loads(result)
            self.assertEqual(result["proxies"], cfg["proxies"])
            self.assertEqual(result["rules"], cfg["rules"])


class Admission(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_barrier_and_failure(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "source"

            def upload(node):
                replacement = path.with_suffix(".incoming")
                replacement.write_text(json.dumps({"proxies": [node]}))
                replacement.replace(path)

            upload(NODE)
            cfg = {
                "watch": [str(path)],
                "residential": str(path),
                "node_digest": fingerprint(NODE),
                "expected": "192.0.2.1",
                "status": str(Path(d) / "status"),
                "username": "test",
                "password": "test",
                "retry": 20,
                "ttl": 120,
            }
            entered, finish = threading.Event(), threading.Event()

            class Transport:
                address = cfg["expected"]

                async def ensure(self, node):
                    pass

                def egress(self):
                    entered.set()
                    if not finish.wait(1.5):
                        raise TimeoutError()
                    return self.address

            t = Transport()
            g = Gate(cfg, t)
            finish.set()
            self.assertTrue(await g.admit())
            upload(dict(NODE, name="new display"))
            entered.clear()
            finish.clear()
            check = asyncio.create_task(g.admit())
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            self.assertFalse(g.open)
            other = asyncio.create_task(g.admit())
            await asyncio.sleep(0)
            self.assertFalse(other.done())
            t.address = "192.0.2.2"
            finish.set()
            stream = Mock()
            g.streams.add(stream)
            self.assertEqual(await asyncio.gather(check, other), [False, False])
            stream.transport.abort.assert_called_once()
            upload(dict(NODE, password="changed"))
            self.assertFalse(await g.admit())
            self.assertIn("unapproved node", g.last_status)
            t.address = cfg["expected"]
            upload(NODE)
            self.assertTrue(await g.admit())
            with patch.object(t, "egress", side_effect=TimeoutError):
                self.assertFalse(await g.admit(force_check=True))


if __name__ == "__main__":
    unittest.main()
