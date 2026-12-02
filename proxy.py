"""Read-only Docker Hub gateway for Synology Container Manager. Python 3.12+."""
import base64
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import signal
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

REGISTRY = 'https://registry-1.docker.io'
AUTH = 'https://auth.docker.io/token'
SEARCH = 'https://hub.docker.com/v2/search/repositories/'
# Docker Hub currently allows anonymous search only within the first 200 results.
# Its count/next can still describe a larger set that requires signing in.
ANONYMOUS_SEARCH_LIMIT = 200
SEARCH_PAGE_SIZE = 100
VERSION = Path(__file__).with_name('VERSION').read_text(encoding='utf-8').strip()
REPO = r'[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*'
ROUTE = re.compile(r'^/v2/(' + REPO + r')/(manifests/[\w][\w.:-]{0,255}|blobs/sha256:[a-f0-9]{64}|tags/list)$', re.ASCII)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GatewayError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def number(params, key, default, maximum):
    value = params.get(key, [str(default)])[0]
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= maximum:
        raise GatewayError(400, 'Invalid pagination')
    return int(value)


def registry_path(path):
    # Adapted from hubproxy/src/handlers/docker.go parseRegistryPath (MIT).
    match = ROUTE.fullmatch(path)
    if not match:
        raise GatewayError(404, 'Unsupported registry endpoint')
    repo, endpoint = match.groups()
    if '/' not in repo:
        repo = 'library/' + repo
    return repo, '/v2/' + repo + '/' + endpoint


def normalize_result(item):
    # Adapted from hubproxy search.go normalizeRepository and Repository (MIT).
    name = item['repo_name']
    if item.get('is_official') and '/' not in name:
        name = 'library/' + name
    return dict(name=name, description=item.get('short_description', ''),
                is_official=bool(item.get('is_official')),
                is_automated=bool(item.get('is_automated')),
                star_count=item.get('star_count', 0))


class Gateway:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.networks = [ipaddress.ip_network(v.strip()) for v in
                         env.get('ALLOWED_CLIENTS', '127.0.0.0/8,::1/128').split(',') if v.strip()]
        self.password = env.get('ACCESS_PASSWORD', '')
        self.username = env.get('ACCESS_USERNAME', 'synology')
        self.upstream_user = env.get('DOCKERHUB_USERNAME', '')
        self.upstream_password = env.get('DOCKERHUB_TOKEN', '')
        if bool(self.upstream_user) != bool(self.upstream_password):
            raise ValueError('Both Docker Hub credentials are required')
        self.catalog = sorted(set(v.strip() for v in env.get('CATALOG_REPOSITORIES', '').split(',') if v.strip()))
        self.catalog_mode = env.get('CATALOG_MODE', 'unsupported')
        if self.catalog_mode not in ('configured', 'unsupported'):
            raise ValueError('CATALOG_MODE must be configured or unsupported')
        self.request_log = env.get('REQUEST_LOG', 'false').lower() == 'true'
        if any(not re.fullmatch(REPO, v) for v in self.catalog):
            raise ValueError('Invalid configured repository')
        self.cdn_hosts = set(env.get('CDN_HOSTS', 'production.cloudflare.docker.com,production.cloudfront.docker.com').split(','))
        proxy = env.get('UPSTREAM_HTTP_PROXY', '')
        if proxy:
            p = urlsplit(proxy)
            if p.scheme != 'http' or not p.hostname:
                raise ValueError('UPSTREAM_HTTP_PROXY must be an HTTP proxy URL')
        # Ignore process/global proxy variables, including Windows proxy settings.
        self.opener = build_opener(ProxyHandler({'https': proxy} if proxy else {}), NoRedirect())
        concurrency = int(env.get('MAX_CONCURRENT', '16'))
        if not 1 <= concurrency <= 64:
            raise ValueError('MAX_CONCURRENT must be between 1 and 64')
        self.slots = threading.BoundedSemaphore(concurrency)

    def allowed(self, address):
        ip = ipaddress.ip_address(address)
        if getattr(ip, 'ipv4_mapped', None):
            ip = ip.ipv4_mapped
        return any(ip in net for net in self.networks)

    def valid_destination(self, url):
        p = urlsplit(url)
        return (p.scheme == 'https' and not p.username and not p.password and p.port in (None, 443)
                and (p.hostname in {'registry-1.docker.io', 'auth.docker.io', 'hub.docker.com'}
                     or p.hostname in self.cdn_hosts
                     or (p.hostname or '').endswith('.r2.cloudflarestorage.com')))

    def open(self, url, method='GET', headers=None):
        headers = dict(headers or {})
        headers.update({'User-Agent': 'synology-registry-proxy/' + VERSION, 'Accept-Encoding': 'identity'})
        deadline = time.monotonic() + 45
        for _ in range(6):
            if not self.valid_destination(url):
                raise GatewayError(502, 'Blocked upstream destination')
            for attempt in range(3):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise GatewayError(502, 'Upstream response deadline exceeded')
                try:
                    try:
                        response = self.opener.open(Request(url, headers=headers, method=method),
                                                    timeout=min(15, remaining))
                    except HTTPError as exc:
                        response = exc
                except (URLError, TimeoutError, ConnectionError) as exc:
                    reason = getattr(exc, 'reason', exc)
                    if (isinstance(reason, ssl.SSLCertVerificationError)
                            or method not in ('GET', 'HEAD') or attempt == 2):
                        raise
                else:
                    if (response.code not in (502, 503, 504)
                            or method not in ('GET', 'HEAD') or attempt == 2):
                        break
                    response.close()
                # Retry only before returning headers/body to the caller. Never replay a stream.
                time.sleep(min(0.2 * (attempt + 1), max(0, deadline - time.monotonic())))
            if response.code not in (301, 302, 303, 307, 308):
                return response
            location = response.headers.get('Location')
            response.close()
            if not location:
                raise GatewayError(502, 'Missing redirect destination')
            new_url = urljoin(url, location)
            if urlsplit(new_url).netloc != urlsplit(url).netloc:
                headers.pop('Authorization', None)
            url = new_url
        raise GatewayError(502, 'Too many upstream redirects')

    def read_json(self, response):
        with response:
            if response.code != 200:
                raise GatewayError(response.code if response.code in (401, 403, 404, 429) else 502,
                                   'Upstream metadata request failed')
            data = response.read(8 * 1024 * 1024 + 1)
            if len(data) > 8 * 1024 * 1024:
                raise GatewayError(502, 'Upstream metadata too large')
            return json.loads(data)

    def search(self, params):
        query = params.get('q', ['library/'])[0].strip()
        if len(query) > 256:
            raise GatewayError(400, 'Query too long')
        if query.startswith('library/'):
            query = query[len('library/'):]
        query = query or 'official'
        size, page = number(params, 'n', 50, 100), number(params, 'page', 1, 10000)
        def fetch(upstream_page):
            url = SEARCH + '?' + urlencode(dict(query=query, page_size=SEARCH_PAGE_SIZE, page=upstream_page))
            return self.read_json(self.open(url))

        start = (page - 1) * size
        # Fixed upstream pages avoid exceeding the limit for a partial final page
        # (e.g. client size=70). At most two permitted upstream pages are read.
        upstream_page = start // SEARCH_PAGE_SIZE + 1 if start < ANONYMOUS_SEARCH_LIMIT else 1
        data = fetch(upstream_page)
        upstream_total = int(data['count'])
        if upstream_total < 0:
            raise GatewayError(502, 'Invalid upstream search count')
        count = min(upstream_total, ANONYMOUS_SEARCH_LIMIT)
        end = min(start + size, count)
        selected = []
        if start < count:
            selected = data['results'][start % SEARCH_PAGE_SIZE:start % SEARCH_PAGE_SIZE + end - start]
            boundary = upstream_page * SEARCH_PAGE_SIZE
            if end > boundary:
                selected += fetch(upstream_page + 1)['results'][:end - boundary]
        return dict(query=params.get('q', ['library/'])[0], num_results=count,
                    page=page, page_size=size, num_pages=math.ceil(count / size),
                    upstream_total=upstream_total, search_limit=ANONYMOUS_SEARCH_LIMIT,
                    search_limited=upstream_total > count,
                    results=[normalize_result(item) for item in selected])

    def registry(self, path, query, method, headers):
        repo, path = registry_path(path)
        url = REGISTRY + path + ('?' + query if query else '')
        response = self.open(url, method, headers)
        if response.code != 401:
            return response
        challenge = response.headers.get('WWW-Authenticate', '')
        response.close()
        if not challenge.lower().startswith('bearer '):
            raise GatewayError(502, 'Unsupported upstream authentication')
        fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        if fields.get('realm') != AUTH or fields.get('service') != 'registry.docker.io':
            raise GatewayError(502, 'Blocked authentication realm')
        # Scope comes from the validated path, never from client or challenge.
        auth_headers = {}
        if self.upstream_user:
            raw = (self.upstream_user + ':' + self.upstream_password).encode()
            auth_headers['Authorization'] = 'Basic ' + base64.b64encode(raw).decode()
        token_url = AUTH + '?' + urlencode(dict(service='registry.docker.io', scope='repository:' + repo + ':pull'))
        data = self.read_json(self.open(token_url, headers=auth_headers))
        token = data.get('token') or data.get('access_token')
        if not isinstance(token, str) or not token or '\r' in token or '\n' in token:
            raise GatewayError(502, 'Invalid upstream token')
        return self.open(url, method, dict(headers, Authorization='Bearer ' + token))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, gateway):
        self.gateway = gateway
        self.connections = threading.BoundedSemaphore(64)
        super().__init__(address, Handler)

    def process_request(self, request, address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.connections.release()
            raise

    def process_request_thread(self, request, address):
        try:
            if getattr(self, 'tls_context', None):
                request.settimeout(10)
                try:
                    request = self.tls_context.wrap_socket(request, server_side=True)
                except (OSError, ssl.SSLError):
                    self.shutdown_request(request)
                    return
            super().process_request_thread(request, address)
        finally:
            self.connections.release()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'  # Close-delimited streaming when no Content-Length.
    server_version = 'SynologyRegistryProxy/' + VERSION
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(60)

    def log_message(self, fmt, *args):
        # Do not log queries, Authorization, tokens or signed redirect URLs.
        pass

    def send_response(self, code, message=None):
        if self.server.gateway.request_log:
            path = urlsplit(getattr(self, 'path', '')).path
            if path not in ('/healthz', '/v2', '/v2/', '/v2/_catalog', '/v1/search', '/v1/_ping'):
                match = ROUTE.fullmatch(path)
                path = 'registry/' + match[2].split('/')[0] if match else 'unsupported-endpoint'
            if path != '/healthz':
                logging.info('Request method=%s endpoint=%s status=%s', getattr(self, 'command', None), path, code)
        super().send_response(code, message)

    def json_response(self, status, value, headers=None):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        for key, val in (headers or {}).items():
            self.send_header(key, val)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_GET(self):
        gateway = self.server.gateway
        # Local liveness only: no upstream, repository names or credential data.
        # Docker health checks must work even when only the NAS is allowlisted.
        if self.path == '/healthz' and ipaddress.ip_address(self.client_address[0]).is_loopback:
            return self.json_response(200, {'status': 'ok', 'version': VERSION})
        if not gateway.allowed(self.client_address[0]):
            logging.info('Client denied: %s', self.client_address[0])
            return self.json_response(403, {'error': 'Client denied'})
        if gateway.password:
            expected = 'Basic ' + base64.b64encode((gateway.username + ':' + gateway.password).encode()).decode()
            if not hmac.compare_digest(self.headers.get('Authorization', '').encode(), expected.encode()):
                return self.json_response(401, {'error': 'Authentication required'},
                                          {'WWW-Authenticate': 'Basic realm="registry-proxy"'})
        if not gateway.slots.acquire(blocking=False):
            return self.json_response(503, {'error': 'Busy'}, {'Retry-After': '5'})
        try:
            self.dispatch(gateway)
        except GatewayError as exc:
            self.json_response(exc.status, {'error': exc.message})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            logging.warning('Request failed: %s', type(exc).__name__)
            self.json_response(502, {'error': 'Upstream unavailable or invalid response'})
        finally:
            gateway.slots.release()

    do_HEAD = do_GET

    def dispatch(self, gateway):
        parsed = urlsplit(self.path)
        if parsed.scheme or parsed.netloc or len(self.path) > 4096:
            raise GatewayError(400, 'Origin-form request required')
        path = parsed.path
        try:
            params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=12)
        except ValueError:
            raise GatewayError(400, 'Too many query parameters') from None
        if any(len(v) != 1 for v in params.values()):
            raise GatewayError(400, 'Duplicate query parameter')
        if path in ('/healthz', '/v2', '/v2/', '/v1/_ping'):
            return self.json_response(200, {}, {'Docker-Distribution-Api-Version': 'registry/2.0'})
        if path == '/v1/search':
            if set(params) - {'q', 'n', 'page'}:
                raise GatewayError(400, 'Unsupported search parameter')
            return self.json_response(200, gateway.search(params))
        if path == '/v2/_catalog':
            if gateway.catalog_mode == 'unsupported':
                return self.json_response(404, {'errors': [{'code': 'UNSUPPORTED', 'message': 'Docker Hub has no global catalog; use /v1/search'}]})
            if set(params) - {'n', 'last'}:
                raise GatewayError(400, 'Unsupported catalog parameter')
            size = number(params, 'n', 50, 100)
            last = params.get('last', [''])[0]
            names = [v for v in gateway.catalog if v > last]
            selected = names[:size]
            headers = {'X-Catalog-Scope': 'configured-repositories-only'}
            if len(names) > size:
                headers['Link'] = '</v2/_catalog?' + urlencode(dict(n=size, last=selected[-1])) + '>; rel="next"'
            return self.json_response(200, {'repositories': selected}, headers)
        registry_path(path)
        if set(params) - {'n', 'last'}:
            raise GatewayError(400, 'Unsupported registry parameter')
        if 'n' in params:
            number(params, 'n', 50, 1000)
        forwarded = {key: self.headers[key] for key in
                     ('Accept', 'Range', 'If-Range', 'If-None-Match', 'If-Modified-Since') if key in self.headers}
        with gateway.registry(path, urlencode({k: v[0] for k, v in params.items()}), self.command, forwarded) as response:
            self.send_response(response.code)
            allowed = {'content-type', 'content-length', 'docker-content-digest', 'docker-distribution-api-version',
                       'etag', 'last-modified', 'accept-ranges', 'content-range', 'retry-after',
                       'ratelimit-limit', 'ratelimit-remaining', 'content-encoding'}
            for key, value in response.headers.items():
                if key.lower() in allowed:
                    self.send_header(key, value)
            link = response.headers.get('Link')
            if link:
                match = re.fullmatch(r'<([^>]+)>;\s*rel="next"', link)
                if match:
                    target = urlsplit(urljoin(REGISTRY + path, match[1]))
                    if target.netloc == 'registry-1.docker.io' and target.path.startswith('/v2/'):
                        self.send_header('Link', '<' + target.path + ('?' + target.query if target.query else '') + '>; rel="next"')
            self.end_headers()
            if self.command != 'HEAD':
                try:
                    while chunk := response.read(64 * 1024):
                        self.wfile.write(chunk)
                except Exception:
                    # Headers already sent: terminate, never append a JSON error to image bytes.
                    self.close_connection = True

    def unsupported(self):
        self.json_response(405, {'error': 'Read-only registry'}, {'Allow': 'GET, HEAD'})

    do_POST = do_PUT = do_PATCH = do_DELETE = do_CONNECT = do_OPTIONS = unsupported


def create_server(address, gateway, env=None):
    env = os.environ if env is None else env
    cert, key = env.get('TLS_CERT_FILE', ''), env.get('TLS_KEY_FILE', '')
    if bool(cert) != bool(key):
        raise ValueError('Both TLS_CERT_FILE and TLS_KEY_FILE are required')
    context = None
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
    server = Server(address, gateway)
    if context:
        # Perform handshakes in bounded workers so slow peers cannot block accept.
        server.tls_context = context
    return server


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    server = create_server((os.environ.get('LISTEN_HOST', '127.0.0.1'), int(os.environ.get('PORT', '5080'))), Gateway())
    logging.info('Registry gateway %s listening on %s:%s', VERSION, *server.server_address)
    # shutdown() must run outside the serve_forever thread.
    def stop_server(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop_server)
    signal.signal(signal.SIGINT, stop_server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
