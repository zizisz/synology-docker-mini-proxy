"""Build-independent runtime checks; deletes only its own temporary container."""
import argparse
import json
import os
import secrets
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def docker(*args, data=None, check=True):
    return subprocess.run(['docker', *args], input=data, text=True, encoding='utf-8',
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', action='store_true', help='Also test real Docker Hub through the running container')
    args = parser.parse_args()
    version = (ROOT / 'VERSION').read_text().strip()
    name = 'synology-docker-mini-proxy-test-' + secrets.token_hex(5)
    env = dict(os.environ)
    env['ACCESS_PASSWORD'] = secrets.token_urlsafe(24)
    options = ['run', '-d', '--name', name, '--read-only', '--cap-drop', 'ALL',
               '--security-opt', 'no-new-privileges:true', '--pids-limit', '128', '--memory', '192m',
               '--cpus', '1', '-e', 'ALLOWED_CLIENTS=127.0.0.1/32', '-e', 'ACCESS_PASSWORD']
    if os.environ.get('UPSTREAM_HTTP_PROXY'):
        options += ['-e', 'UPSTREAM_HTTP_PROXY']
    options += ['synology-docker-mini-proxy:' + version]
    created = False
    try:
        subprocess.run(['docker', *options], env=env, check=True, stdout=subprocess.DEVNULL)
        created = True
        for _ in range(30):
            result = docker('exec', name, 'python', 'healthcheck.py', check=False)
            if result.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError('Container failed local health check')
        checks = '''
import base64, http.client, json, os
def req(path, method='GET', authorized=False):
    c = http.client.HTTPConnection('127.0.0.1', 5080, timeout=5)
    headers = {}
    if authorized:
        headers['Authorization'] = 'Basic ' + base64.b64encode(('synology:' + os.environ['ACCESS_PASSWORD']).encode()).decode()
    c.request(method, path, headers=headers)
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out
assert os.getuid() == 65532
try:
    open('/app/write-test', 'w')
    raise AssertionError('Image filesystem is writable')
except OSError:
    pass
assert req('/healthz')[0] == 200
assert req('/v2/')[0] == 401
assert req('/v2/', authorized=True)[0] == 200
assert req('/v2/', method='HEAD', authorized=True) == (200, b'')
assert req('/v2/_catalog', authorized=True)[0] == 404
assert req('/v2/', method='POST', authorized=True)[0] == 405
assert req('/v2/nginx/tags/list?ns=evil.example', authorized=True)[0] == 400
print('PASS: non-root, read-only filesystem, health, authentication, HEAD, finite catalog and restricted routes')
'''
        print(docker('exec', '-i', name, 'python', '-', data=checks).stdout.strip(), flush=True)
        if args.upstream:
            script = (ROOT / 'tools' / 'smoke.py').read_text(encoding='utf-8')
            result = docker('exec', '-i', name, 'python', '-', '--port', '5080', data=script, check=False)
            print(result.stdout, end='', flush=True)
            if result.returncode:
                raise RuntimeError('Container upstream verification failed: ' + result.stderr)
        for _ in range(35):
            state = json.loads(docker('inspect', '--format', '{{json .State.Health}}', name).stdout)
            if state['Status'] == 'healthy':
                print('PASS: Docker HEALTHCHECK healthy', flush=True)
                break
            time.sleep(1)
        else:
            raise RuntimeError('Docker health state did not become healthy')
        docker('stop', '--time', '15', name)
        code = docker('inspect', '--format', '{{.State.ExitCode}}', name).stdout.strip()
        if code != '0':
            raise RuntimeError('Container did not stop cleanly: exit ' + code)
        print('PASS: SIGTERM shutdown exit 0', flush=True)
    finally:
        if created:
            docker('rm', '-f', name, check=False)


if __name__ == '__main__':
    main()
