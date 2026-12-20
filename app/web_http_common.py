import base64
import gzip
import ipaddress
import json
import os
import re
import secrets
import threading
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128

    def __init__(
        self,
        server_address,
        request_handler_class,
        bind_and_activate=True,
        *,
        max_request_threads=16,
    ):
        self.max_request_threads = max(1, int(max_request_threads or 1))
        self._request_slots = threading.BoundedSemaphore(self.max_request_threads)
        super().__init__(server_address, request_handler_class, bind_and_activate=bind_and_activate)

    def process_request(self, request, client_address):
        if not self._request_slots.acquire(timeout=2.0):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(12)
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()


def is_local_web_client(address):
    try:
        ip_obj = ipaddress.ip_address((address or '').strip())
    except ValueError:
        return False
    return ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local


def resolve_bind_host(candidate):
    candidate = str(candidate or '').strip()
    if not candidate:
        return ''
    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError:
        return ''
    if ip_obj.is_unspecified:
        return ''
    return candidate


def config_web_auth_token(config_module):
    if bool(getattr(config_module, 'web_auth_disabled', False)):
        return ''
    return str(getattr(config_module, 'web_auth_token', '') or '').strip()


def config_web_auth_user(config_module, default='admin'):
    return str(getattr(config_module, 'web_auth_user', default) or default)


def safe_unexpected_error_message(exc):
    if isinstance(exc, OSError):
        return 'Временная ошибка доступа к хранилищу.'
    return 'Временная ошибка обработки запроса.'


def unexpected_error_log_label(exc):
    label = type(exc).__name__
    errno_value = getattr(exc, 'errno', None)
    if isinstance(errno_value, int):
        label += f' errno={errno_value}'
    return label


class WebRequestMixin:
    csrf_cookie_name = 'bk_csrf_token'
    csrf_token_re = re.compile(r'^[A-Za-z0-9_-]{32,256}$')
    csrf_error_as_json = False
    auth_realm = 'bypass_keenetic web'
    max_post_bytes = 1024 * 1024
    local_client_checker = staticmethod(lambda address: False)
    web_auth_token_getter = staticmethod(lambda: '')
    web_auth_user_getter = staticmethod(lambda: 'admin')
    allow_authenticated_external = False
    flash_message_setter = staticmethod(lambda message: None)
    quiet_log_prefixes = ()
    gzip_min_bytes = 1024
    gzip_compressible_types = (
        'application/json',
        'application/javascript',
        'text/',
    )
    static_asset_body_cache = {}
    static_asset_body_cache_lock = threading.Lock()

    def log_message(self, format, *args):
        path = getattr(self, 'path', '') or ''
        if any(path.startswith(prefix) for prefix in self.quiet_log_prefixes):
            return
        return super().log_message(format, *args)

    def _request_is_allowed(self):
        client_ip = self.client_address[0] if self.client_address else ''
        return bool(self.local_client_checker(client_ip))

    def _ensure_request_allowed(self):
        if not self._request_is_allowed():
            expected_token = str(self.web_auth_token_getter() or '')
            if not self.allow_authenticated_external or not expected_token:
                self._send_html('<h1>403 Forbidden</h1><p>Web UI is available only from the local network.</p>', status=403)
                return False
        return self._ensure_web_auth()

    def _send_unauthorized(self, message=None):
        body = (
            message or
            'Authentication required. Use web_auth_user and web_auth_token from bot_config.py.'
        ).encode('utf-8')
        self.send_response(401)
        self.send_header('WWW-Authenticate', f'Basic realm="{self.auth_realm}"')
        self.send_header('Content-type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Connection', 'close')
        self.end_headers()
        self._write_response_body(body)
        self.close_connection = True

    def _request_host_is_local(self):
        try:
            host_header = str(self.headers.get('Host', '') or '').split(',', 1)[0].strip()
        except Exception:
            host_header = ''
        if not host_header:
            return True
        host = host_header.lower().rstrip('.')
        if host.startswith('['):
            host = host[1:].split(']', 1)[0]
        elif host.count(':') == 1:
            name, _, port = host.rpartition(':')
            if port.isdigit():
                host = name
        if host in ('localhost', 'localhost.localdomain', 'keenetic', 'keenetic.local'):
            return True
        if host.endswith('.local'):
            return True
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            return False
        return ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local

    def _write_response_body(self, body):
        if str(getattr(self, 'command', '') or '').upper() == 'HEAD':
            return True
        try:
            self.wfile.write(body)
            return True
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self.close_connection = True
            return False

    def _client_accepts_gzip(self):
        accept_encoding = str(self.headers.get('Accept-Encoding', '') or '').lower()
        for raw_part in accept_encoding.split(','):
            part = raw_part.strip()
            if not part:
                continue
            token, _, options = part.partition(';')
            token = token.strip()
            if token not in ('gzip', '*'):
                continue
            if re.search(r'(?:^|;)\s*q=0(?:\.0+)?(?:\s*;|$)', ';' + options):
                continue
            return True
        return False

    def _content_type_allows_gzip(self, content_type):
        normalized = str(content_type or '').lower()
        return any(normalized.startswith(prefix) for prefix in self.gzip_compressible_types)

    def _prepare_response_body(self, body, content_type):
        if (
            len(body) < self.gzip_min_bytes
            or not self._content_type_allows_gzip(content_type)
            or not self._client_accepts_gzip()
        ):
            return body, []
        try:
            compressed = gzip.compress(body, compresslevel=5)
        except Exception:
            return body, []
        if len(compressed) >= len(body):
            return body, []
        return compressed, [
            ('Content-Encoding', 'gzip'),
            ('Vary', 'Accept-Encoding'),
        ]

    def _ensure_web_auth(self):
        expected_token = str(self.web_auth_token_getter() or '')
        if not expected_token:
            if not self._request_host_is_local():
                self._send_unauthorized(
                    'Authentication is required for external web access. Set web_auth_token in bot_config.py.'
                )
                return False
            return True
        expected_user = str(self.web_auth_user_getter() or 'admin')
        header = self.headers.get('Authorization', '')
        if header.lower().startswith('basic '):
            try:
                decoded = base64.b64decode(header.split(' ', 1)[1].strip()).decode('utf-8')
                supplied_user, _, supplied_token = decoded.partition(':')
                if (
                    secrets.compare_digest(supplied_user, expected_user) and
                    secrets.compare_digest(supplied_token, expected_token)
                ):
                    return True
            except Exception:
                pass
        self._send_unauthorized()
        return False

    def _csrf_token_from_cookie(self):
        cookie_header = self.headers.get('Cookie', '')
        if not cookie_header:
            return ''
        try:
            cookie = SimpleCookie()
            cookie.load(cookie_header)
            token_value = cookie.get(self.csrf_cookie_name)
            if token_value is None:
                return ''
            value = token_value.value.strip()
            return value if self.csrf_token_re.fullmatch(value) else ''
        except Exception:
            return ''

    def _get_or_create_csrf_token(self):
        token_value = self._csrf_token_from_cookie()
        if not token_value:
            token_value = secrets.token_urlsafe(32)
        self._csrf_cookie_token = token_value
        return token_value

    def _ensure_csrf_allowed(self, data=None):
        supplied = self.headers.get('X-CSRF-Token', '').strip()
        if not supplied and isinstance(data, dict):
            supplied = data.get('csrf_token', [''])[0].strip()
        cookie_token = self._csrf_token_from_cookie()
        if supplied and cookie_token and secrets.compare_digest(supplied, cookie_token):
            return True
        if self.csrf_error_as_json:
            self._send_json({'ok': False, 'error': 'CSRF token is missing or invalid.'}, status=403)
        else:
            self._send_html('<h1>403 Forbidden</h1><p>CSRF token is missing or invalid.</p>', status=403)
        return False

    def _read_post_data(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
        except Exception:
            length = 0
        if length > self.max_post_bytes:
            raise ValueError('POST body is too large.')
        if length < 0 or self.headers.get('Transfer-Encoding'):
            raise ValueError('Invalid body length')
        body = self.rfile.read(length).decode('utf-8', errors='replace')
        return parse_qs(body)

    def _send_html(self, html, status=200):
        content_type = 'text/html; charset=utf-8'
        body, extra_headers = self._prepare_response_body(html.encode('utf-8'), content_type)
        self.send_response(status)
        self.send_header('Content-type', content_type)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        csrf_cookie = getattr(self, '_csrf_cookie_token', '')
        if csrf_cookie:
            self.send_header(
                'Set-Cookie',
                f'{self.csrf_cookie_name}={csrf_cookie}; Path=/; HttpOnly; SameSite=Strict',
            )
        self.send_header('Connection', 'close')
        self.end_headers()
        self._write_response_body(body)
        self.close_connection = True

    def _send_json(self, payload, status=200):
        content_type = 'application/json; charset=utf-8'
        body, extra_headers = self._prepare_response_body(
            json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8'),
            content_type,
        )
        self.send_response(status)
        self.send_header('Content-type', content_type)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        self.send_header('Connection', 'close')
        self.end_headers()
        self._write_response_body(body)
        self.close_connection = True

    def _send_text_asset(self, text, content_type='text/plain; charset=utf-8', cache_seconds=0, asset_cache_key=''):
        cache_key = ''
        if asset_cache_key:
            cache_key = (str(asset_cache_key), bool(self._client_accepts_gzip()))
            with self.static_asset_body_cache_lock:
                cached = self.static_asset_body_cache.get(cache_key)
            if cached is not None:
                body, extra_headers = cached
            else:
                body, extra_headers = self._prepare_response_body((text or '').encode('utf-8'), content_type)
                with self.static_asset_body_cache_lock:
                    self.static_asset_body_cache[cache_key] = (body, extra_headers)
        else:
            body, extra_headers = self._prepare_response_body((text or '').encode('utf-8'), content_type)
        self.send_response(200)
        self.send_header('Content-type', content_type)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        if cache_seconds:
            cache_control = f'public, max-age={int(cache_seconds)}'
            if int(cache_seconds) >= 31536000:
                cache_control += ', immutable'
            self.send_header('Cache-Control', cache_control)
        else:
            self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
        self.send_header('Connection', 'close')
        self.end_headers()
        self._write_response_body(body)
        self.close_connection = True

    def _send_redirect(self, location='/'):
        self.send_response(303)
        self.send_header('Location', location)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True

    def _send_png(self, filepath):
        try:
            with open(filepath, 'rb') as file:
                body = file.read()
            content_type = 'image/png'
            if body.lstrip().startswith(b'<svg'):
                content_type = 'image/svg+xml'
            self.send_response(200)
            self.send_header('Content-type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.send_header('Connection', 'close')
            self.end_headers()
            self._write_response_body(body)
        except Exception:
            body = b'Not Found'
            self.send_response(404)
            self.send_header('Content-type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self._write_response_body(body)
        self.close_connection = True

    def _send_binary_file(self, filepath, content_type='application/octet-stream', cache_control='private, max-age=0, no-cache'):
        try:
            file_size = os.path.getsize(filepath)
            if not os.path.isfile(filepath) or file_size < 1:
                raise OSError('file is unavailable')
            self.send_response(200)
            self.send_header('Content-type', content_type)
            self.send_header('Content-Length', str(file_size))
            self.send_header('Cache-Control', cache_control)
            self.send_header('Connection', 'close')
            self.end_headers()
            if str(getattr(self, 'command', '') or '').upper() != 'HEAD':
                with open(filepath, 'rb') as handle:
                    while True:
                        chunk = handle.read(64 * 1024)
                        if not chunk or not self._write_response_body(chunk):
                            break
        except OSError:
            body = b'Not Found'
            self.send_response(404)
            self.send_header('Content-type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            self._write_response_body(body)
        self.close_connection = True

    def _wants_json(self):
        accept = self.headers.get('Accept', '')
        requested_with = self.headers.get('X-Requested-With', '')
        return 'application/json' in accept or requested_with == 'fetch'

    def _send_action_result(self, result, success=True, extra=None, redirect='/'):
        if self._wants_json():
            payload = {
                'ok': bool(success),
                'result': result or '',
                'status': 'ok' if success else 'error',
            }
            if extra:
                payload.update(extra)
            self._send_json(payload, status=200 if success else 400)
            return
        self.flash_message_setter(result)
        self._send_redirect(redirect)
