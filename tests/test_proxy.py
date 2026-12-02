import base64
import hashlib
import http.client
import io
import json
import ssl
import threading
import unittest
from email.message import Message
from urllib.parse import parse_qs, urlsplit
from urllib.error import URLError
from unittest.mock import patch

from proxy import AUTH, Gateway, GatewayError, REGISTRY, Server, VERSION, create_server, registry_path


class Response(io.BytesIO):
    def __init__(self, body=b'', code=200, headers=None):
        super().__init__(body)
        self.code = code
        self.headers = Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v


class FakeOpener:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def open(self, request, timeout):
        self.calls.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


class GatewayTests(unittest.TestCase):
    @patch('proxy.time.sleep')
    def test_transient_failures_retry_before_streaming(self, sleep):
        gateway = Gateway({})
        failed = Response(code=503)
        gateway.opener = FakeOpener([URLError('temporary tunnel failure'), failed, Response(b'bytes')])
        with gateway.open(REGISTRY + '/v2/') as response:
            self.assertEqual(response.read(), b'bytes')
        self.assertEqual(len(gateway.opener.calls), 3)
        self.assertTrue(failed.closed)
        self.assertEqual(sleep.call_count, 2)

    @patch('proxy.time.sleep')
    def test_retry_limit_and_nonretryable_failures(self, sleep):
        gateway = Gateway({})
        gateway.opener = FakeOpener([URLError('offline') for _ in range(3)])
        with self.assertRaises(URLError):
            gateway.open(REGISTRY + '/v2/')
        self.assertEqual(len(gateway.opener.calls), 3)
        for failure in [Response(code=429), Response(code=401), Response(code=404),
                        URLError(ssl.SSLCertVerificationError('invalid certificate'))]:
            gateway.opener = FakeOpener([failure])
            if isinstance(failure, Exception):
                with self.assertRaises(URLError):
                    gateway.open(REGISTRY + '/v2/')
            else:
                self.assertIs(gateway.open(REGISTRY + '/v2/'), failure)
            self.assertEqual(len(gateway.opener.calls), 1)

    @patch('proxy.time.sleep')
    def test_upstream_deadline_bounds_redirects_and_retries(self, sleep):
        gateway = Gateway({})
        gateway.opener = FakeOpener([Response(code=503)])
        with patch('proxy.time.monotonic', side_effect=[0, 0, 46, 46]):
            with self.assertRaises(GatewayError):
                gateway.open(REGISTRY + '/v2/')
        self.assertEqual(len(gateway.opener.calls), 1)

    def test_parse_namespaces_and_invalid_paths(self):
        self.assertEqual(registry_path('/v2/nginx/manifests/latest')[0], 'library/nginx')
        self.assertEqual(registry_path('/v2/linuxserver/calibre/tags/list')[0], 'linuxserver/calibre')
        for path in ['/v2/a/../b/tags/list', '/v2/a/tags/list/evil', '/v2/a%2fb/tags/list', '/https://evil']:
            with self.assertRaises(GatewayError):
                registry_path(path)

    def test_search_pagination_and_library(self):
        gateway = Gateway({})
        for q, expected in [('library/', 'official'), ('library/nginx', 'nginx'), ('linuxserver/calibre', 'linuxserver/calibre')]:
            items = [{'repo_name': 'image' + str(i)} for i in range(50)] + [
                {'repo_name': 'nginx', 'is_official': True, 'star_count': 12},
                {'repo_name': 'linuxserver/calibre'}]
            opener = FakeOpener([Response(json.dumps({'count': 101, 'results': items}).encode())])
            gateway.opener = opener
            result = gateway.search({'q': [q], 'n': ['50'], 'page': ['2']})
            params = parse_qs(urlsplit(opener.calls[0].full_url).query)
            self.assertEqual(params, {'query': [expected], 'page_size': ['100'], 'page': ['1']})
            self.assertEqual(result['num_pages'], 3)
            self.assertEqual(result['results'][0]['name'], 'library/nginx')
            self.assertEqual(result['results'][1]['name'], 'linuxserver/calibre')

    def test_search_advertises_only_accessible_anonymous_pages(self):
        gateway = Gateway({})
        for page in [4, 5, 6, 10000]:
            first = 100 if page == 4 else 0
            gateway.opener = FakeOpener([Response(json.dumps({'count': 13486,
                'results': [{'repo_name': 'image' + str(i)} for i in range(first, first + 100)]}).encode())])
            result = gateway.search({'n': ['50'], 'page': [str(page)]})
            self.assertEqual((result['num_results'], result['num_pages']), (200, 4))
            self.assertEqual(result['upstream_total'], 13486)
            self.assertTrue(result['search_limited'])
            self.assertEqual(result['search_limit'], 200)
            self.assertEqual(len(gateway.opener.calls), 1)
            requested = parse_qs(urlsplit(gateway.opener.calls[0].full_url).query)
            self.assertLessEqual(int(requested['page'][0]), 2)
            self.assertEqual([r['name'] for r in result['results']],
                             ['image' + str(i) for i in range(150, 200)] if page == 4 else [])

    def test_search_crosses_upstream_boundary_without_missing_or_duplicate_rows(self):
        gateway = Gateway({})
        for page, expected in [(2, range(70, 140)), (3, range(140, 200))]:
            pages = (range(0, 100), range(100, 200)) if page == 2 else (range(100, 200),)
            gateway.opener = FakeOpener([Response(json.dumps({'count': 1000,
                'results': [{'repo_name': 'image' + str(i)} for i in rows]}).encode()) for rows in pages])
            result = gateway.search({'n': ['70'], 'page': [str(page)]})
            self.assertEqual(result['num_pages'], 3)
            self.assertEqual([r['name'] for r in result['results']], ['image' + str(i) for i in expected])
            self.assertLessEqual(len(gateway.opener.calls), 2)

    def test_search_small_result_count_is_not_inflated(self):
        gateway = Gateway({})
        gateway.opener = FakeOpener([Response(b'{"count":2,"results":[{"repo_name":"one"},{"repo_name":"two"}]}')])
        result = gateway.search({'n': ['50']})
        self.assertEqual((result['num_results'], result['upstream_total'], result['num_pages']), (2, 2, 1))
        self.assertFalse(result['search_limited'])

    def test_invalid_pagination_and_upstream_status(self):
        gateway = Gateway({})
        for params in [{'n': ['0']}, {'page': ['-1']}, {'n': ['101']}, {'page': ['x']}]:
            with self.assertRaises(GatewayError) as error:
                gateway.search(params)
            self.assertEqual(error.exception.status, 400)
        for status in [403, 404, 429, 500]:
            gateway.opener = FakeOpener([Response(code=status)])
            with self.assertRaises(GatewayError) as error:
                gateway.search({})
            self.assertEqual(error.exception.status, status if status != 500 else 502)

    def test_concurrency_configuration_is_bounded(self):
        for value in ['0', '-1', '65', 'invalid']:
            with self.assertRaises(ValueError):
                Gateway({'MAX_CONCURRENT': value})

    def test_tls_requires_complete_and_loadable_credentials(self):
        for env in [{'TLS_CERT_FILE': 'missing.pem'}, {'TLS_KEY_FILE': 'missing.key'}]:
            with self.assertRaises(ValueError):
                create_server(('127.0.0.1', 0), Gateway({}), env)
        with self.assertRaises(FileNotFoundError):
            create_server(('127.0.0.1', 0), Gateway({}),
                          {'TLS_CERT_FILE': 'missing.pem', 'TLS_KEY_FILE': 'missing.key'})

    def test_auth_scope_credentials_and_redirect_stripping(self):
        gateway = Gateway({'DOCKERHUB_USERNAME': 'user', 'DOCKERHUB_TOKEN': 'secret'})
        opener = FakeOpener([
            Response(code=401, headers={'WWW-Authenticate': 'Bearer realm="' + AUTH + '",service="registry.docker.io",scope="repository:evil:push"'}),
            Response(b'{"token":"registry-secret"}'),
            Response(code=307, headers={'Location': 'https://production.cloudflare.docker.com/data?signature=secret'}),
            Response(b'layer')])
        gateway.opener = opener
        with gateway.registry('/v2/nginx/blobs/sha256:' + 'a' * 64, '', 'HEAD', {'Range': 'bytes=0-4'}) as response:
            self.assertEqual(response.read(), b'layer')
        calls = opener.calls
        self.assertEqual(parse_qs(urlsplit(calls[1].full_url).query)['scope'], ['repository:library/nginx:pull'])
        self.assertTrue(calls[1].get_header('Authorization').startswith('Basic '))
        self.assertEqual(calls[2].get_header('Authorization'), 'Bearer registry-secret')
        self.assertIsNone(calls[3].get_header('Authorization'))
        self.assertEqual(calls[3].method, 'HEAD')
        self.assertEqual(calls[3].get_header('Range'), 'bytes=0-4')

    def test_redirect_and_auth_destination_security(self):
        gateway = Gateway({})
        for destination in ['http://registry-1.docker.io/v2/', 'https://127.0.0.1/',
                            'https://evil.example/', 'https://auth.docker.io:444/',
                            'https://user:pw@auth.docker.io/', 'https://auth.docker.io.evil/']:
            gateway.opener = FakeOpener([Response(code=302, headers={'Location': destination})])
            with self.assertRaises(GatewayError):
                gateway.open(REGISTRY + '/v2/')
            self.assertEqual(len(gateway.opener.calls), 1)
        gateway.opener = FakeOpener([Response(code=401, headers={
            'WWW-Authenticate': 'Bearer realm="https://evil.example/token",service="registry.docker.io"'})])
        with self.assertRaises(GatewayError):
            gateway.registry('/v2/nginx/tags/list', '', 'GET', {})
        self.assertEqual(len(gateway.opener.calls), 1)

    def test_redirect_limit(self):
        gateway = Gateway({})
        gateway.opener = FakeOpener([Response(code=307, headers={'Location': REGISTRY + '/v2/'}) for _ in range(6)])
        with self.assertRaises(GatewayError):
            gateway.open(REGISTRY + '/v2/')
        self.assertEqual(len(gateway.opener.calls), 6)

    def test_environment_proxy_is_not_inherited(self):
        with patch.dict('os.environ', {'HTTPS_PROXY': 'http://evil.example:80'}):
            gateway = Gateway({})
        self.assertFalse(any(getattr(h, 'proxies', {}) for h in gateway.opener.handlers))
        self.assertFalse(gateway.allowed('192.168.50.20'))
        self.assertTrue(gateway.allowed('127.0.0.1'))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Gateway({'CATALOG_MODE': 'configured', 'CATALOG_REPOSITORIES': 'library/nginx,library/alpine'})
        self.server = Server(('127.0.0.1', 0), self.gateway)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, method='GET', headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        conn.request(method, path, headers=headers or {})
        response = conn.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        conn.close()
        return result

    def test_catalog_is_finite_and_paginated(self):
        status, headers, body = self.request('/v2/_catalog?n=1')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['repositories'], ['library/alpine'])
        self.assertEqual(headers['X-Catalog-Scope'], 'configured-repositories-only')
        self.assertIn('last=library%2Falpine', headers['Link'])
        self.gateway.catalog = []
        self.assertEqual(json.loads(self.request('/v2/_catalog')[2]), {'repositories': []})

    def test_catalog_unsupported_mode_preserves_real_search(self):
        self.gateway.catalog_mode = 'unsupported'
        self.assertEqual(self.request('/v2/_catalog')[0], 404)
        self.assertEqual(self.request('/v1/_ping')[0], 200)
        self.gateway.opener = FakeOpener([Response(b'{"count":1,"results":[{"repo_name":"linuxserver/calibre"}]}')])
        status, _, body = self.request('/v1/search?q=linuxserver/calibre&n=50&page=1')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['results'][0]['name'], 'linuxserver/calibre')

    def test_diagnostic_logging_excludes_credentials_and_queries(self):
        self.gateway.request_log = True
        self.gateway.opener = FakeOpener([Response(b'{"count":0,"results":[]}')])
        with self.assertLogs(level='INFO') as logs:
            self.request('/v1/search?q=private-query', headers={'Authorization': 'Bearer private-token'})
        record = '\n'.join(logs.output)
        self.assertIn('endpoint=/v1/search status=200', record)
        self.assertNotIn('private-query', record)
        self.assertNotIn('private-token', record)

    def test_access_and_inbound_credentials_never_forwarded(self):
        self.gateway.networks = []
        self.assertEqual(self.request('/v2/')[0], 403)
        self.gateway = self.server.gateway = Gateway({'ACCESS_PASSWORD': 'local-secret'})
        self.assertEqual(self.request('/v2/')[0], 401)
        credential = 'Basic ' + base64.b64encode(b'synology:local-secret').decode()
        self.gateway.opener = FakeOpener([Response(b'{"tags":["latest"]}')])
        status, _, _ = self.request('/v2/nginx/tags/list', headers={'Authorization': credential, 'Cookie': 'secret', 'X-Forwarded-For': '192.168.50.20'})
        self.assertEqual(status, 200)
        call = self.gateway.opener.calls[0]
        self.assertIsNone(call.get_header('Authorization'))
        self.assertIsNone(call.get_header('Cookie'))

    def test_stream_integrity_head_range_status_and_link(self):
        payload = b'x' * (1024 * 1024 + 7)
        digest = 'sha256:' + hashlib.sha256(payload).hexdigest()
        headers = {'Content-Length': str(len(payload)), 'Docker-Content-Digest': digest,
                   'Set-Cookie': 'secret', 'WWW-Authenticate': 'secret',
                   'Link': '<https://registry-1.docker.io/v2/library/nginx/tags/list?n=1&last=a>; rel="next"'}
        self.gateway.opener = FakeOpener([Response(payload, headers=headers),
                                         Response(b'', headers=headers),
                                         Response(b'xyz', 206, {'Content-Range': 'bytes 0-2/100', 'Content-Length': '3'}),
                                         Response(b'limited', 429, {'Retry-After': '30'})])
        status, result_headers, body = self.request('/v2/nginx/blobs/' + digest)
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(body).hexdigest(), digest[7:])
        self.assertNotIn('Set-Cookie', result_headers)
        self.assertNotIn('WWW-Authenticate', result_headers)
        self.assertTrue(result_headers['Link'].startswith('</v2/'))
        status, result_headers, body = self.request('/v2/nginx/manifests/latest', 'HEAD')
        self.assertEqual(body, b'')
        self.assertEqual(result_headers['Content-Length'], str(len(payload)))
        status, result_headers, body = self.request('/v2/nginx/blobs/' + digest, headers={'Range': 'bytes=0-2'})
        self.assertEqual((status, body, result_headers['Content-Range']), (206, b'xyz', 'bytes 0-2/100'))
        self.assertEqual(self.gateway.opener.calls[2].get_header('Range'), 'bytes=0-2')
        status, headers, _ = self.request('/v2/nginx/tags/list')
        self.assertEqual((status, headers['Retry-After']), (429, '30'))

    def test_read_only_and_not_open_proxy(self):
        for method in ['POST', 'PUT', 'PATCH', 'DELETE', 'CONNECT']:
            self.assertEqual(self.request('/v2/', method)[0], 405)
        for path in ['/https://evil.example/', '/v2/nginx/tags/list?ns=evil.example', '/token?service=evil']:
            self.assertIn(self.request(path)[0], (400, 404))
        self.assertEqual(self.request('/v1/search?n=0')[0], 400)
        self.assertEqual(self.request('/v1/search?' + '&'.join('q' + str(i) + '=x' for i in range(13)))[0], 400)

    def test_stale_search_page_returns_bounded_metadata_instead_of_disconnection(self):
        self.gateway.opener = FakeOpener([Response(b'{"count":13486,"results":[]}')])
        status, _, body = self.request('/v1/search?q=library/&n=50&page=5')
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual((data['num_results'], data['num_pages'], data['results']), (200, 4, []))
        self.assertEqual(data['upstream_total'], 13486)
        self.assertTrue(data['search_limited'])

    def test_local_liveness_does_not_expose_or_require_credentials(self):
        self.server.gateway = Gateway({'ALLOWED_CLIENTS': '192.168.50.20/32', 'ACCESS_PASSWORD': 'secret'})
        status, _, body = self.request('/healthz')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'status': 'ok', 'version': VERSION})
        self.assertNotIn(b'secret', body)
        self.assertEqual(self.request('/v2/')[0], 403)
        self.assertEqual(self.request('/healthz?other=1')[0], 403)

    def test_large_response_reads_are_bounded_and_failure_closes(self):
        class BoundedResponse(Response):
            def read(self, size=-1):
                if not 0 < size <= 64 * 1024:
                    raise AssertionError('Unbounded image read')
                return super().read(size)

        payload = b'z' * (2 * 1024 * 1024 + 19)
        response = BoundedResponse(payload, headers={'Content-Length': str(len(payload))})
        self.gateway.opener = FakeOpener([response])
        status, _, body = self.request('/v2/alpine/blobs/sha256:' + 'a' * 64)
        self.assertEqual((status, body), (200, payload))
        self.assertTrue(response.closed)

        class InterruptedResponse(Response):
            def read(self, size=-1):
                raise OSError('Upstream disconnected')

        response = InterruptedResponse(headers={'Content-Length': '100'})
        self.gateway.opener = FakeOpener([response])
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        conn.request('GET', '/v2/alpine/blobs/sha256:' + 'a' * 64)
        upstream = conn.getresponse()
        self.assertEqual(upstream.status, 200)
        with self.assertRaises(http.client.IncompleteRead) as error:
            upstream.read()
        self.assertEqual(error.exception.partial, b'')
        self.assertTrue(response.closed)
        conn.close()

    def test_registry_error_statuses_are_preserved(self):
        for status in [304, 404, 416]:
            self.gateway.opener = FakeOpener([Response(code=status)])
            self.assertEqual(self.request('/v2/nginx/manifests/latest')[0], status)


if __name__ == '__main__':
    unittest.main()
