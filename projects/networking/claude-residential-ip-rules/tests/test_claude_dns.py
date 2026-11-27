import asyncio
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import claude_dns_proxy as proxy
import claude_dns_setup as setup
import clients


class TestLookup(unittest.TestCase):
    def test_only_answers_for_requested_name_and_valid_ttl(self):
        rows = [{'name':'sample.org.', 'type':5, 'data':'cdn.example.', 'TTL':11},
                {'name':'cdn.example.', 'type':1, 'data':'1.2.3.4', 'TTL':100},
                {'name':'unrelated.net.', 'type':1, 'data':'127.0.0.1', 'TTL':1}]
        self.assertEqual(proxy.answer_addresses({'Status':0, 'Answer':rows}, 'sample.org'), (('1.2.3.4',),11))
        rows[1]['data'] = '127.0.0.1'
        with self.assertRaises(ValueError):
            proxy.answer_addresses({'Status':0, 'Answer':rows}, 'sample.org')

    def test_private_destinations(self):
        for host in ('localhost', 'my-machine.local', 'printer', '127.0.0.1', '10.1.2.3',
                     '198.18.0.1', '224.1.2.3', '[::1]', 'bad.com@internal'):
            with self.subTest(host=host), self.assertRaises(ValueError):
                proxy.authority(host + ':443')
        self.assertEqual(proxy.authority('CDN.EXAMPLE.COM:8443'),('cdn.example.com',8443))


class TestClientSwitch(unittest.TestCase):
    def test_field_level_rollback_and_local_applications(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            lib = home / 'Library/Application Support/Claude-3p/configLibrary'
            setup.save(lib/'_meta.json', {'appliedId':'profile'})
            old = setup.url(4000)
            setup.save(lib/'profile.json', {'egressProxyUrl':old, 'theme':'dark'})
            cli = home/'.claude/settings.json'
            setup.save(cli, {'env':{'HTTPS_PROXY':old,'NO_PROXY':'localhost','OTHER':'yes'}})
            rows = setup.mapping(home, {'upstream':4000,'listen':4001})
            receipt = {'files':rows}
            setup.switch(receipt,True)
            root = setup.directory(home)
            setup.save(root/'config.json', {'upstream':4000, 'listen':4001})
            setup.save(root/'clients.json', {'phase':'active', 'files':rows})
            with patch.object(clients.sys, 'platform', 'darwin'):
                self.assertTrue(clients.check_code({'port':4000}, home))
                env = setup.read(cli)['env']
                setup.save(cli, {'env':{**env,'NO_PROXY':'*'}})
                with self.assertRaises(ValueError):
                    clients.check_code({'port':4000}, home)
                setup.save(cli, {'env':env})
            data = setup.read(cli)
            self.assertEqual(data['env']['http_proxy'],setup.url(4001))
            self.assertEqual(data['env']['no_proxy'],'localhost')
            data['editor']='custom';setup.save(cli,data)
            setup.switch(receipt,False);setup.switch(receipt,False)
            self.assertEqual(setup.read(cli),{'env':{'HTTPS_PROXY':old,'NO_PROXY':'localhost','OTHER':'yes'},'editor':'custom'})
            data['env']['https_proxy']=setup.url(4040);setup.save(cli,data)
            with self.assertRaises(ValueError):
                setup.switch(receipt,True)
            self.assertEqual(setup.read(lib/'profile.json')['egressProxyUrl'],old)


    def test_interrupted_second_client_change_recovers_prior_client(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            library = home / 'Library/Application Support/Claude-3p/configLibrary'
            desktop = library / 'profile.json'
            cli = home / '.claude/settings.json'
            original = setup.url(4000)
            setup.save(library / '_meta.json', {'appliedId':'profile'})
            setup.save(desktop, {'egressProxyUrl':original, 'theme':'dark'})
            setup.save(cli, {'env':{'HTTPS_PROXY':original}, 'editor':'custom'})
            root = setup.directory(home)
            root.mkdir()
            write_original = setup.write

            def fail_cli_write(path, data, mode=0o600):
                if path == cli:
                    raise OSError('Simulated client write failure')
                write_original(path, data, mode)

            with patch.object(setup, 'verify'), patch.object(setup, 'command', return_value=Mock(returncode=1)), \
                 patch.object(setup, 'write', side_effect=fail_cli_write):
                with self.assertRaises(OSError):
                    setup.activate(home, root, {'upstream':4000, 'listen':4001})
            self.assertEqual(setup.read(desktop), {'egressProxyUrl':original, 'theme':'dark'})
            self.assertEqual(setup.read(cli), {'env':{'HTTPS_PROXY':original}, 'editor':'custom'})
            self.assertEqual(setup.read(root / 'clients.json')['phase'], 'restored')


class TestTunnel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.tmp.name)/'runtime.json'
        self.commands = []
        self.payload = bytes(range(256)) * 8192
        self.refuse = False
        self.destination = await asyncio.start_server(self.fake_upstream, '127.0.0.1', 0)
        self.port = self.destination.sockets[0].getsockname()[1]
        self.runtime = {'listeners':[{'type':'http','proxy':'fixed','port':self.port,'listen':'127.0.0.1'}],
                        'proxies':[{'type':'vless','name':'fixed','server':'example.invalid'}]}
        self.cfg.write_text(json.dumps(self.runtime))
        self.service = proxy.Service(dict(runtime=str(self.cfg),upstream=self.port,binding=proxy.read_binding(self.cfg,self.port)))
        self.gateway = await asyncio.start_server(self.service.connect,'127.0.0.1',0)
        self.local = self.gateway.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        for s in (self.gateway,self.destination):
            s.close()
            await s.wait_closed()
        self.tmp.cleanup()

    async def fake_upstream(self, reader, writer):
        try:
            request = await reader.readuntil(b'\r\n\r\n')
            self.commands.append(request.splitlines()[0])
            if self.refuse:
                writer.write(b'HTTP/1.1 502 Refused\r\n\r\n')
            else:
                writer.write(b'HTTP/1.1 200 OK\r\n\r\n')
                await writer.drain()
                if await reader.readexactly(4) == b'ping':
                    writer.write(self.payload)
            await writer.drain()
        finally:
            writer.close()

    async def request(self):
        reader, writer = await asyncio.open_connection('127.0.0.1',self.local)
        try:
            writer.write(b'CONNECT cdn.example.com:443 HTTP/1.1\r\nHost: cdn.example.com:443\r\n\r\nping')
            await writer.drain()
            headers = await reader.readuntil(b'\r\n\r\n')
            data = await reader.read()
            return headers.split()[1], hashlib.sha256(data).digest()
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_stream_without_rewriting_bytes(self):
        with patch.object(proxy,'doh',return_value=(('1.2.3.4',),30)) as lookup:
            replies = await asyncio.gather(self.request(),self.request())
            lookup.assert_called_once_with(self.port,'cdn.example.com')
        self.assertEqual(replies,[(b'200',hashlib.sha256(self.payload).digest())]*2)
        self.assertEqual(self.commands,[b'CONNECT 1.2.3.4:443 HTTP/1.1']*2)

    async def test_dns_or_upstream_failure_closes(self):
        with patch.object(proxy,'doh',side_effect=OSError('offline')):
            self.assertEqual((await self.request())[0],b'502')
        self.assertFalse(self.commands)
        self.refuse = True
        with patch.object(proxy,'doh',return_value=(('1.2.3.4',),30)):
            self.assertEqual((await self.request())[0],b'502')
        self.assertEqual(self.commands,[b'CONNECT 1.2.3.4:443 HTTP/1.1'])
        self.destination.close();await self.destination.wait_closed()
        self.assertEqual((await self.request())[0],b'502')

    async def test_binding_change_prevents_new_dns_or_connection(self):
        await self.service.binding.verify()
        self.runtime['listeners'][0]['proxy']='DIRECT'
        self.cfg.write_text(json.dumps(self.runtime))
        with patch.object(proxy,'doh') as lookup:
            self.assertEqual((await self.request())[0],b'502')
            lookup.assert_not_called()
        self.assertFalse(self.commands)


if __name__ == '__main__':
    unittest.main()
