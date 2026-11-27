"""Stage, test and reversibly enable a macOS Claude-only HTTPS DNS proxy."""
import argparse
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from claude_dns_proxy import LOOPBACK, public_v4, read_binding

LABEL = 'local.claude-residential-dns'
PROXY_KEYS = ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy')
MODULES = ('claude_dns_proxy.py', 'claude_dns_setup.py')


def directory(home):
    return home / 'Library/Application Support/ClaudeResidentialDNS'


def url(port):
    return f'http://{LOOPBACK}:{port}'


def read(path):
    return json.loads(path.read_bytes())


def write(path, data, mode=0o600):
    if path.is_symlink():
        raise ValueError('Refusing a symbolic-link target')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.fchmod(tmp.fileno(), mode)
    os.replace(tmp.name, path)


def save(path, data):
    write(path, (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode())


def client_paths(home):
    library = home / 'Library/Application Support/Claude-3p/configLibrary'
    ident = read(library / '_meta.json')['appliedId']
    if not isinstance(ident, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+', ident):
        raise ValueError('Unrecognized desktop profile')
    return library / (ident + '.json'), home / '.claude/settings.json'


def upstream_port(desktop):
    if desktop.get('egressProxyPacUrl'):
        raise ValueError('An existing desktop PAC requires separate review')
    endpoint = urlsplit(desktop['egressProxyUrl'])
    port = endpoint.port
    if not port or desktop['egressProxyUrl'] != url(port):
        raise ValueError('Desktop must already use an explicit loopback HTTP proxy')
    return port


def mapping(home, config):
    desktop, cli = client_paths(home)
    d = read(desktop)
    if d.get('egressProxyPacUrl'):
        raise ValueError('Desktop has an independent PAC')
    old, new = url(config['upstream']), url(config['listen'])
    env = read(cli).get('env', {})
    if d.get('egressProxyUrl') != old or not any(env.get(k) == old for k in ('HTTPS_PROXY', 'https_proxy')):
        raise ValueError('Both clients must already use the approved upstream')
    if any(env[k] != old for k in PROXY_KEYS if k in env):
        raise ValueError('Existing CLI proxy configuration is mixed')
    bypass = ('NO_PROXY', 'no_proxy')
    for key in bypass:
        entries = [v for v in re.split(r'[,\s]+', env.get(key, '')) if v]
        if any(v.lower() not in ('localhost', '127.0.0.1', '::1', '[::1]') for v in entries):
            raise ValueError('Review CLI proxy bypasses before enabling the dedicated listener')
    default_local = env.get('no_proxy', env.get('NO_PROXY', 'localhost,127.0.0.1,::1,[::1]'))
    new_env = {**dict.fromkeys(PROXY_KEYS, new), **{k:env.get(k, default_local) for k in bypass}}
    return [
        dict(path=str(desktop), nested=False, before={'egressProxyUrl':old}, after={'egressProxyUrl':new}),
        dict(path=str(cli), nested=True, before={k:env[k] for k in new_env if k in env}, after=new_env),
    ]


def prepare(home, root, args):
    runtime = args.runtime.expanduser().resolve(strict=True)
    expected = public_v4(args.expected_ip)
    config_path = root / 'config.json'
    if config_path.exists():
        config = read(config_path)
        if (str(runtime) != config['runtime'] or expected != config['expected']
                or (args.port and args.port != config['listen'])):
            raise ValueError('An existing installation has a different target')
        if config['binding'] != read_binding(runtime, config['upstream']):
            raise ValueError('Stored upstream binding changed')
    else:
        desktop, _ = client_paths(home)
        upstream = upstream_port(read(desktop))
        with socket.socket() as sock:
            sock.bind((LOOPBACK, args.port or 0))
            port = sock.getsockname()[1]
        if port == upstream or port < 1024:
            raise ValueError('Choose a separate unprivileged listener')
        config = dict(runtime=str(runtime), upstream=upstream, listen=port,
                      expected=expected, binding=read_binding(runtime, upstream))
        mapping(home, config)
        save(config_path, config)
    sources = {name: Path(__file__).with_name(name).read_bytes() for name in MODULES}
    changed = [name for name, data in sources.items()
               if (root / name).exists() and (root / name).read_bytes() != data]
    if changed:
        journal = root / 'clients.json'
        if (not args.upgrade or launch_plist(home).exists()
                or (journal.exists() and read(journal)['phase'] != 'restored')):
            raise ValueError('Review the code change, roll back the existing service, then prepare --upgrade')
        revision = Path(tempfile.mkdtemp(prefix='previous-code-', dir=root))
        for name in changed:
            write(revision / name, (root / name).read_bytes())
    for name, data in sources.items():
        if not (root / name).exists() or name in changed:
            write(root / name, data)
    print(f"Prepared loopback {config['listen']} → dedicated {config['upstream']}")


def launch_plist(home):
    return home / 'Library/LaunchAgents' / (LABEL + '.plist')


def command(*parts, check=True):
    return subprocess.run(parts, capture_output=True, text=True, check=check, timeout=15)


def owns_listener(config):
    job = command('/bin/launchctl', 'print', f'gui/{os.getuid()}/{LABEL}', check=False)
    pid = re.search(r'^\s*pid = (\d+)$', job.stdout, re.MULTILINE)
    if job.returncode or not pid:
        return False
    out = command('/usr/sbin/lsof', '-nP', '-a', '-p', pid[1], '-iTCP:' + str(config['listen']),
                  '-sTCP:LISTEN', '-Fn', check=False)
    return ('n' + LOOPBACK + ':' + str(config['listen'])) in out.stdout.splitlines()


def start(home, root, config):
    path = launch_plist(home)
    plist = {'Label': LABEL, 'ProgramArguments': [sys.executable, str(root / MODULES[0]), str(root / 'config.json')],
             'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 8, 'Umask': 0o077,
             'WorkingDirectory': str(root)}
    if path.exists() and plistlib.loads(path.read_bytes()) != plist:
        raise ValueError('Existing LaunchAgent differs')
    if not path.exists():
        write(path, plistlib.dumps(plist))
    if not owns_listener(config):
        key = f'gui/{os.getuid()}'
        if command('/bin/launchctl', 'print', f'{key}/{LABEL}', check=False).returncode:
            command('/bin/launchctl', 'bootstrap', key, str(path))
        for _ in range(35):
            if owns_listener(config):
                break
            time.sleep(.2)
        else:
            raise ValueError('LaunchAgent did not acquire its loopback port')
    print('LaunchAgent listening; use verify before changing clients')


def https(port, host, path):
    c = http.client.HTTPSConnection(LOOPBACK, port, context=ssl.create_default_context(), timeout=22)
    try:
        c.set_tunnel(host, 443)
        c.request('GET', path, headers={'Host': host, 'Connection': 'close'})
        r = c.getresponse()
        if r.status != 200:
            raise ValueError('Test endpoint did not return HTTP 200')
        body = r.read(65537)
        if len(body) > 65536:
            raise ValueError('Test response too large')
        return body
    finally:
        c.close()


def verify(config):
    if read_binding(Path(config['runtime']), config['upstream']) != config['binding'] or not owns_listener(config):
        raise ValueError('Service ownership or fixed binding check failed')
    for port in (config['upstream'], config['listen']):
        trace = https(port, 'www.cloudflare.com', '/cdn-cgi/trace').decode()
        if ('ip=' + config['expected']) not in trace.splitlines():
            raise ValueError('Observed HTTPS exit differs from the approved IP')
    probe = secrets.token_hex(7) + '.dns4.browserleaks.org'
    observed = json.loads(https(config['listen'], probe, '/'))
    orgs = {r[2] for r in observed.values() if isinstance(r, list) and len(r) > 2}
    if orgs != {'Cloudflare'}:
        raise ValueError('Fresh independent DNS check did not establish a Cloudflare-only result')
    print('HTTPS exit matched on both listeners; fresh DNS sample: Cloudflare')


def field_view(data, row):
    record = data['env'] if row['nested'] else data
    return {key:record[key] for key in row['after'] if key in record}


def switch(receipt, forward):
    pending = []
    for row in receipt['files']:
        path = Path(row['path'])
        raw = path.read_bytes()
        data = json.loads(raw)
        old, new = (row['before'], row['after']) if forward else (row['after'], row['before'])
        observed = field_view(data, row)
        if observed == new:
            continue
        if observed != old or (not row['nested'] and forward and data.get('egressProxyPacUrl')):
            raise ValueError('Managed client fields changed independently; refusing to overwrite')
        record = data['env'] if row['nested'] else data
        for key in old.keys() - new.keys():
            record.pop(key)
        record.update(new)
        pending.append((path, raw, data))
    for path, raw, data in pending:
        if path.read_bytes() != raw:
            raise ValueError('Client settings changed during operation')
        write(path, (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode(),
              stat.S_IMODE(path.stat().st_mode))


def activate(home, root, config):
    verify(config)
    journal = root / 'clients.json'
    if journal.exists() and read(journal)['phase'] != 'restored':
        receipt = read(journal)
        paths = list(client_paths(home))
        if (receipt['phase'] == 'active' and len(receipt['files']) == len(paths)
                and all(p == Path(r['path']) and field_view(read(p), r) == r['after']
                        for p, r in zip(paths, receipt['files'])) and not read(paths[0]).get('egressProxyPacUrl')):
            print('Both clients already use the verified listener')
            return
        raise ValueError('Client transaction needs rollback before activation')
    if command('/usr/bin/pgrep', '-x', 'Claude', check=False).returncode == 0:
        raise ValueError('Save and normally quit the running Desktop app before activation')
    rows = mapping(home, config)
    backup = Path(tempfile.mkdtemp(prefix='before-', dir=root))
    receipt = {'phase':'changing', 'files':rows}
    for i, row in enumerate(rows):
        path = Path(row['path'])
        raw = path.read_bytes()
        if field_view(json.loads(raw), row) != row['before']:
            raise ValueError('Client settings changed before backup')
        write(backup / str(i), raw)
        row['backup'] = str(backup / str(i))
    save(journal, receipt)
    try:
        switch(receipt, True)
        receipt['phase'] = 'active'
        save(journal, receipt)
    except BaseException:
        switch(receipt, False)
        receipt['phase'] = 'restored'
        save(journal, receipt)
        raise
    print('Desktop and CLI configured. Existing application sessions may require normal relaunch.')


def rollback(home, root):
    journal = root / 'clients.json'
    if journal.exists():
        receipt = read(journal)
        if receipt['phase'] != 'restored':
            switch(receipt, False)
            receipt['phase'] = 'restored'
            save(journal, receipt)
    path = launch_plist(home)
    if path.exists():
        spec = plistlib.loads(path.read_bytes())
        if spec.get('Label') != LABEL or spec.get('ProgramArguments', [])[1:] != [
                str(root / MODULES[0]), str(root / 'config.json')]:
            raise ValueError('Unexpected LaunchAgent; refusing to unload')
        key = f'gui/{os.getuid()}/{LABEL}'
        if not command('/bin/launchctl','print',key,check=False).returncode:
            command('/bin/launchctl','bootout',key)
        path.replace(root / ('disabled-' + LABEL + '.plist'))
    print('Original client proxy fields restored; service stopped. Backups retained.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='action', required=True)
    p = subs.add_parser('prepare')
    p.add_argument('--runtime', type=Path, required=True)
    p.add_argument('--expected-ip', required=True)
    p.add_argument('--port', type=int, default=0)
    p.add_argument('--upgrade', action='store_true', help='Install reviewed code after offline rollback')
    for action in ('start','verify','activate','status','rollback'):
        subs.add_parser(action)
    args = parser.parse_args()
    if sys.platform != 'darwin' or sys.version_info < (3, 9):
        raise ValueError('This adapter requires macOS and Python 3.9+')
    import fcntl
    os.umask(0o077)
    home = Path.home()
    root = directory(home)
    if args.action == 'prepare':
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == 'prepare':
            return prepare(home, root, args)
        if args.action == 'rollback':
            return rollback(home, root)
        config = read(root / 'config.json')
        if args.action == 'start':
            return start(home, root, config)
        if args.action == 'activate':
            return activate(home, root, config)
        if args.action == 'verify':
            return verify(config)
        receipt = root / 'clients.json'
        print(json.dumps({'port':config['listen'], 'dedicatedUpstream':config['upstream'],
                          'serviceListening':owns_listener(config),
                          'clientTransaction':read(receipt)['phase'] if receipt.exists() else 'staged'}))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        sys.exit('Stopped: ' + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__))
