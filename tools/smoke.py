"""Real upstream smoke test through a temporary loopback gateway; no image writes."""
import hashlib
import http.client
import json
import os
import sys
import threading
import argparse
import ssl
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proxy import Gateway, Server

ACCEPT = ', '.join(['application/vnd.oci.image.index.v1+json',
                    'application/vnd.docker.distribution.manifest.list.v2+json',
                    'application/vnd.oci.image.manifest.v1+json',
                    'application/vnd.docker.distribution.manifest.v2+json'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, help='Test an existing service at 127.0.0.1 instead of starting one')
    parser.add_argument('--tls-ca', help='Use HTTPS and validate with this certificate file')
    parser.add_argument('--tls', action='store_true', help='Use HTTPS with system trust roots')
    parser.add_argument('--tls-server-name', help='Verify this certificate hostname while connecting to loopback')
    args = parser.parse_args()
    if args.tls_server_name and not (args.port and (args.tls or args.tls_ca)):
        parser.error('--tls-server-name requires --port and HTTPS')
    server, worker = None, None
    if args.port:
        address = ('127.0.0.1', args.port)
    else:
        settings = dict(os.environ)
        settings.update(ALLOWED_CLIENTS='127.0.0.1/32', ACCESS_PASSWORD='')
        server = Server(('127.0.0.1', 0), Gateway(settings))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        address = server.server_address

    def request(path, method='GET', verify_digest=None, expected=(200,)):
        if args.tls or args.tls_ca:
            context = ssl.create_default_context()
            if args.tls_ca:
                context.load_verify_locations(cafile=args.tls_ca)
            class LoopbackHTTPSConnection(http.client.HTTPSConnection):
                def connect(self):
                    http.client.HTTPConnection.connect(self)
                    self.sock = self._context.wrap_socket(
                        self.sock, server_hostname=args.tls_server_name or self.host)
            conn = LoopbackHTTPSConnection(*address, timeout=90, context=context)
        else:
            conn = http.client.HTTPConnection(*address, timeout=90)
        headers = {'Accept': ACCEPT}
        if args.port and os.environ.get('ACCESS_PASSWORD'):
            import base64
            raw = (os.environ.get('ACCESS_USERNAME', 'synology') + ':' + os.environ['ACCESS_PASSWORD']).encode()
            headers['Authorization'] = 'Basic ' + base64.b64encode(raw).decode()
        conn.request(method, path, headers=headers)
        response = conn.getresponse()
        digest = hashlib.sha256()
        total, chunks = 0, []
        while chunk := response.read(64 * 1024):
            digest.update(chunk)
            total += len(chunk)
            if not verify_digest:
                chunks.append(chunk)
        status = response.status
        conn.close()
        if status not in expected:
            raise RuntimeError('HTTP ' + str(status) + ' at ' + path)
        if verify_digest and 'sha256:' + digest.hexdigest() != verify_digest:
            raise RuntimeError('Blob digest mismatch')
        print(method, path, status, 'bytes=' + str(total), flush=True)
        return b''.join(chunks)

    try:
        request('/v2/')
        request('/v2/_catalog', expected=(200, 404))
        search = json.loads(request('/v1/search?q=library/&n=50&page=1'))
        if not search['results']:
            raise RuntimeError('Empty real search results')
        request('/v1/search?q=library/nginx&n=5&page=2')
        request('/v2/library/alpine/tags/list?n=5')
        request('/v2/library/alpine/manifests/latest', 'HEAD')
        index = json.loads(request('/v2/library/alpine/manifests/latest'))
        if 'manifests' in index:
            descriptor = next(m for m in index['manifests'] if m.get('platform', {}).get('architecture') == 'amd64'
                              and m.get('platform', {}).get('os') == 'linux')
            manifest = json.loads(request('/v2/library/alpine/manifests/' + descriptor['digest']))
        else:
            manifest = index
        for blob in [manifest['config'], *manifest['layers']]:
            if blob['size'] > 16 * 1024 * 1024:
                raise RuntimeError('Smoke-test size limit exceeded')
            request('/v2/library/alpine/blobs/' + blob['digest'], 'HEAD')
            request('/v2/library/alpine/blobs/' + blob['digest'], verify_digest=blob['digest'])
        print('PASS: real search, tags, HEAD, manifest, config and layer SHA256', flush=True)
    finally:
        if server:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == '__main__':
    main()
