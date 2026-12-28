"""Optional loopback HTTP upstream. Expose only through the configured private HTTPS origin."""

import gzip
import html
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qsl

from web_http_common import BoundedThreadingHTTPServer
from .access import Access, Refusal, require, unique
from .bridge import Bridge, SERVICE_ICONS

ROOT = Path(__file__).parent
COOKIE = "__Host-bkmini"
ROUTE = "/mini/v1/"
STATIC = {
    "/": ("index.html", "text/html"),
    "/mini.css": ("mini.css", "text/css"),
    "/mini.js": ("mini.js", "application/javascript"),
}


def config_at(path):
    require(path.is_file() and not path.is_symlink())
    require(path.stat().st_mode & 0o077 == 0 and path.stat().st_size < 2048)
    config = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)
    require(set(config) == {"origin", "port", "owner", "write", "enabled"})
    require(
        re.fullmatch(
            r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}",
            config["origin"],
        )
    )
    require(type(config["owner"]) is int and 0 <= config["owner"] < 2**53)
    require(type(config["port"]) is int and 1024 <= config["port"] <= 65535)
    require(all(type(config[k]) is bool for k in ["write", "enabled"]))
    require(not config["write"] or config["owner"] > 0)
    return config


class Upstream(BoundedThreadingHTTPServer):
    request_queue_size = 6

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(6)
        return sock, addr

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "Mini"
    sys_version = ""

    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kwargs):
        self.reply(code, {"error": "invalid"})

    def reply(
        self, code, data, content="application/json", cookie=None, compressed=False
    ):
        if not isinstance(data, bytes):
            data = json.dumps(
                data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
            if len(data) > 65536:
                data, code = b'{"error":"limit"}', 413
        self.send_response(code)
        self.send_header(
            "Content-Type",
            content if content.startswith("image/") else content + "; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(data)))
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        if cookie is not None:
            self.send_header(
                "Set-Cookie",
                COOKIE
                + "="
                + cookie
                + "; Path=/; Secure; HttpOnly; SameSite=Strict"
                + ("" if cookie else "; Max-Age=0"),
            )
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        self.close_connection = True

    def do_GET(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Refusal as e:
            self.reply(e.status, {"error": e.code})
        except (ValueError, UnicodeError, RecursionError):
            self.reply(422, {"error": "invalid"})
        except Exception:
            self.reply(503, {"error": "unavailable"})

    do_POST = do_HEAD = do_GET

    def dispatch(self):
        runtime = self.server.runtime
        cfg, auth, api = runtime.config, runtime.access, runtime.api
        require(runtime.available(), 403, "disabled")
        url = urlsplit(self.path)
        get = self.command in ("GET", "HEAD")
        require(not url.scheme and not url.netloc and len(self.path) <= 1536, 400)
        hosts = self.headers.get_all("Host")
        # KeenDNS terminates TLS locally and rewrites Host to the loopback target.
        # Never derive the trusted HTTPS origin from forwarded headers.
        local_proxy = self.client_address[0] == "127.0.0.1" and hosts == ["127.0.0.1"]
        require(local_proxy or hosts == [cfg["origin"][8:]], 403, "origin")
        if url.path.startswith("/icons/") and get:
            name = url.path[len("/icons/") :]
            require(
                name.endswith(".png") and name[:-4] in SERVICE_ICONS, 404, "missing"
            )
            path = Path(runtime.api.b.STATIC_DIR) / "service-icons" / name
            require(
                not path.is_symlink()
                and path.is_file()
                and path.stat().st_size <= 32768,
                404,
                "missing",
            )
            return self.reply(200, path.read_bytes(), "image/png")
        if url.path in STATIC and get:
            filename, mime = STATIC[url.path]
            zipped = "gzip" in self.headers.get("Accept-Encoding", "")
            path = ROOT / (filename + ".gz")
            if path.is_file():
                data = path.read_bytes()
                if not zipped:
                    data = gzip.decompress(data)
            else:
                data, zipped = (ROOT / filename).read_bytes(), False
            return self.reply(200, data, mime, compressed=zipped)
        require(url.path.startswith(ROUTE), 404, "missing")
        op = url.path[len(ROUTE) :]
        require(self.headers.get("X-BK") == "1", 403, "origin")
        if not get:
            # KeenDNS also strips Origin. In that case require a second,
            # non-simple same-origin header (no CORS) before reading a body.
            supplied = self.headers.get_all("Origin")
            claimed = self.headers.get_all("X-BK-Origin")
            expected = [cfg["origin"]]
            require(
                not url.query
                and (
                    (supplied == expected and claimed in (None, expected))
                    or (local_proxy and supplied is None and claimed == expected)
                ),
                403,
                "origin",
            )
            require(
                not self.headers.get("Transfer-Encoding")
                and len(self.headers.get_all("Content-Length", [])) == 1
                and self.headers.get_content_type() == "application/json",
                400,
            )
            size = int(self.headers["Content-Length"])
            require(0 < size <= (10240 if op == "session" else 40960), 413, "limit")
            if op == "session":
                require(auth.owner > 0, 403, "pair")
                payload = json.loads(
                    self.rfile.read(size).decode(), object_pairs_hook=unique
                )
                require(isinstance(payload, dict))
                sid, csrf = auth.exchange(payload.get("initData"))
                return self.reply(
                    200, {"csrf": csrf, "preferences": auth.preferences()}, cookie=sid
                )
        jar = SimpleCookie(self.headers.get("Cookie", ""))
        sid = jar[COOKIE].value if COOKIE in jar else ""
        auth.authenticate(sid, self.headers.get("X-BK-CSRF", ""))
        if get:
            if op.startswith("operations/"):
                return self.reply(200, auth.state(sid, op.split("/", 1)[1]))
            data = unique(parse_qsl(url.query, strict_parsing=True, max_num_fields=8))
            with runtime.read_lock:
                result = api.snapshot(op, data)
            auth.authenticate(sid, self.headers.get("X-BK-CSRF", ""))
            return self.reply(200, result)
        data = json.loads(self.rfile.read(size).decode(), object_pairs_hook=unique)
        require(isinstance(data, dict))
        if op == "logout":
            auth.revoke(sid)
            return self.reply(200, {}, cookie="")
        if op == "revoke":
            with auth.lock:
                for other in list(auth.sessions):
                    if other != sid:
                        auth.revoke(other)
            return self.reply(200, {})
        if op == "dismiss":
            with auth.lock:
                key = data.get("id")
                item = auth.get(sid, key)
                require(item["state"] == "confirm", 409, "busy")
                del auth.pending[key]
            return self.reply(200, {})
        if op == "intents":
            with runtime.read_lock:
                return self.reply(200, api.prepare(sid, data))
        if op == "actions":
            require(runtime.available() and cfg["write"], 403, "readonly")
            require(set(data) <= {"id", "confirmation", "entry", "word"})
            return self.reply(
                200,
                auth.execute(
                    sid,
                    data.get("id"),
                    api.perform,
                    confirmation=data.get("confirmation", ""),
                    entry=data.get("entry"),
                    word=data.get("word", ""),
                ),
            )
        raise Refusal(404, "missing")


class Runtime:
    def __init__(self, bot, path, root=ROOT):
        self.b, self.path = bot, path
        self.config = cfg = config_at(path)
        self.access = Access(bot.token, cfg["owner"])
        self.api = Bridge(bot, self.access, cfg)
        self.read_lock = threading.Lock()
        self.pairing = {}
        self.httpd = None
        self.server_thread = None
        self.menu_lock = threading.Lock()
        self.menu_worker = None
        self.menu_queue = set()
        self.menu_status = "Ожидание привязки"

    def available(self):
        return self.config["enabled"] and self.api.enabled() and self.path.exists()

    def running_for_owner(self):
        """Report local readiness without contacting Telegram or the public URL."""
        server, worker = self.httpd, self.server_thread
        return bool(
            server is not None and worker is not None and worker.is_alive()
            and server.fileno() >= 0 and self.access.owner and self.available()
        )

    def start(self):
        if self.available() and not self.httpd:
            self.httpd = Upstream(
                ("127.0.0.1", self.config["port"]), Handler, max_request_threads=3
            )
            self.httpd.runtime = self
            self.server_thread = threading.Thread(
                target=self.httpd.serve_forever,
                daemon=True,
                name="mini-loopback",
                kwargs={"poll_interval": 2},
            )
            self.server_thread.start()
            try:
                self.queue_menu(self.access.owner)
            except RuntimeError:
                self.menu_status = "Повторите синхронизацию после освобождения памяти."
        return self

    def queue_menu(self, uid):
        if not uid:
            return
        with self.menu_lock:
            self.menu_status = "Выполняется проверка"
            self.menu_queue.add(uid)
            if not self.menu_worker:
                self.menu_worker = threading.Thread(
                    target=self._menus, daemon=True, name="mini-menu"
                )
                self.menu_worker.start()

    def _menus(self):
        # Telegram may be unavailable during startup. Never block HTTP or polling.
        while True:
            with self.menu_lock:
                if not self.menu_queue:
                    self.menu_worker = None
                    return
                uid = self.menu_queue.pop()
            for delay in (0, 4, 15):
                if delay:
                    time.sleep(delay)
                try:
                    with self.access.lock:
                        enable = (
                            self.available()
                            and self.access.owner == uid
                            and self.httpd is not None
                        )
                    result = self.sync_menu(uid, enable)
                    self.menu_status = result or (
                        "Настроена" if enable else "Отключена"
                    )
                    break
                except Exception:
                    self.menu_status = (
                        "Нет подтверждения от Telegram. Повторите проверку."
                    )
                    continue

    def sync_menu(self, uid, enabled):
        from telebot import types

        require(type(uid) is int and uid > 0)
        url = self.config["origin"] + "/"
        client = self.b.bot
        current = client.get_chat_menu_button(chat_id=uid)
        # Some pyTelegramBotAPI versions leave nested WebAppInfo as a dict.
        web_app = getattr(current, "web_app", None)
        current_url = (
            web_app.get("url")
            if isinstance(web_app, dict)
            else getattr(web_app, "url", None)
        )
        ours = (
            current.type == "web_app"
            and current_url == url
            and current.text == "Mini App"
        )
        if enabled:
            if ours:
                return
            if current.type not in ("default", "commands"):
                return "В чате уже есть другая кнопка. Используйте /mini."
            button = types.MenuButtonWebApp(
                type="web_app", text="Mini App", web_app=types.WebAppInfo(url=url)
            )
        else:
            if not ours:
                return
            button = types.MenuButtonDefault()
        require(
            client.set_chat_menu_button(chat_id=uid, menu_button=button),
            503,
            "unavailable",
        )

    def update(self, **changes):
        data = dict(self.config, **changes)
        tmp = self.path.with_name(".mini-" + secrets.token_hex(8))
        try:
            with os.fdopen(
                os.open(tmp, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "w"
            ) as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            config_at(tmp)
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)
        old = self.access.owner
        previous = self.config["enabled"]
        self.config.update(data)
        self.access.owner = data["owner"]
        self.access.revoke()
        self.pairing.clear()
        if old != self.access.owner or previous != self.config["enabled"]:
            for uid in {old, self.access.owner}:
                self.queue_menu(uid)

    def telegram(self, message, explicit=False):
        if not self.available() or not self.httpd or message.chat.type != "private":
            return
        uid = message.from_user.id
        if not uid or uid != message.chat.id:
            return
        if not self.access.owner:
            if not explicit:
                return
            with self.access.lock:
                code = str(secrets.randbelow(90000000) + 10000000)
                self.pairing = dict(
                    uid=uid, code=code, expires=time.monotonic() + 180, tries=0
                )
            self.b.bot.send_message(
                uid,
                "Код привязки на 3 минуты: "
                + code
                + "\nВведите его в домашней панели → Mini App. Никому не сообщайте код.",
                protect_content=True,
            )
        elif uid == self.access.owner:
            if explicit:
                self.queue_menu(uid)
            from telebot import types

            markup = types.InlineKeyboardMarkup()
            markup.add(
                types.InlineKeyboardButton(
                    "Открыть панель",
                    web_app=types.WebAppInfo(url=self.config["origin"] + "/"),
                )
            )
            self.b.bot.send_message(
                uid, "Bypass Keenetic · Mini App", reply_markup=markup
            )

    def admin(self, handler, form=None):
        # Never accept a proxied request as local, even if it originates at the gateway.
        ip = handler.connection.getsockname()[0]
        host = handler.headers.get("Host", "")
        if (
            not handler._request_is_allowed()
            or not handler.web_auth_token_getter()
            or host.split(":", 1)[0] != ip
            or handler.client_address[0] == ip
            or any(
                k.lower().startswith(("x-forwarded-", "forwarded", "x-real-ip"))
                for k in handler.headers
            )
            or form is not None
            and handler.headers.get("Origin") != "http://" + host
        ):
            return handler._send_html(
                "Только локальный доступ по адресу LAN с авторизацией.", status=403
            )
        result = ""
        with self.access.lock:
            self.access.prune()
            if form is not None:
                op = form.get("op", [""])[0]
                row = self.pairing
                if op == "pair" and row and not self.access.owner:
                    row["tries"] += 1
                    submitted = form.get("code", [""])[0]
                    if (
                        row["tries"] <= 4
                        and row["expires"] > time.monotonic()
                        and submitted.isascii()
                        and secrets.compare_digest(row["code"], submitted)
                    ):
                        self.update(owner=row["uid"])
                        result = (
                            "Привязка подтверждена. Отправьте /mini в личный чат бота."
                        )
                    else:
                        result = "Код недействителен. Запросите новый через /mini."
                elif op == "sync" and self.access.owner and self.httpd:
                    self.queue_menu(self.access.owner)
                elif op == "revoke":
                    self.access.revoke()
                elif op == "forget":
                    self.update(owner=0, write=False)
                elif op in ("write", "read") and self.access.owner:
                    self.update(write=op == "write")
                elif op == "disable" and self.httpd:
                    self.update(enabled=False, write=False)
                    self.access.disabled = True
                    self.httpd.shutdown()
                    self.httpd.server_close()
                    self.httpd = None
                    self.server_thread = None
                elif op == "enable" and not self.httpd:
                    self.update(enabled=True, write=False)
                    self.access.disabled = False
                    self.start()
            token = html.escape(handler._get_or_create_csrf_token(), quote=True)

            def button(key, text, fields=""):
                return (
                    '<form method="post"><input type="hidden" name="csrf_token" value="'
                    + token
                    + '">'
                    + fields
                    + '<button name="op" value="'
                    + key
                    + '">'
                    + text
                    + "</button></form>"
                )

            content = (
                '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                "<title>Доступ к Mini App</title><style>body{max-width:540px;margin:24px auto;padding:12px;"
                "background:#101c27;color:#eefafa;font:17px/1.5 system-ui}button,input{padding:12px;"
                "font:inherit;border:0;border-radius:12px;margin:4px}button{background:#77dec7}a{color:#77dec7}"
                'button[value=disable],button[value=forget]{color:white;background:#b52e47}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><a href="/">← Панель</a><h1>Mini App</h1>'
                + "<p>"
                + result
                + "</p>"
            )
            content += (
                "<p>Версия "
                + html.escape(str(getattr(self.b, "APP_VERSION_LABEL", "")))
                + " · Пакет проверен</p>"
            )
            if self.httpd:
                if not self.access.owner:
                    content += "<p>Отправьте /mini вашему боту в личном чате. Введите полученный код здесь.</p>"
                    content += button(
                        "pair",
                        "Привязать",
                        '<input required pattern="[0-9]{8}" name="code" '
                        'autocomplete="off" inputmode="numeric" placeholder="Код из 8 цифр">',
                    )
                else:
                    content += (
                        "<p>Владелец привязан · Сеансов "
                        + str(len(self.access.sessions))
                        + "</p>"
                    )
                    content += (
                        button("read", "Оставить только просмотр")
                        if self.config["write"]
                        else button("write", "Разрешить изменения владельцу")
                    )
                    content += "<p>Смена прав завершает все сеансы. Войдите снова через /mini.</p>"
                    content += (
                        "<p>Кнопка Telegram · "
                        + html.escape(getattr(self, "menu_status", "Ожидается ответ"))
                        + "</p>"
                    )
                    content += button("sync", "Обновить кнопку в Telegram")
                    content += button("revoke", "Завершить все сеансы") + button(
                        "forget", "Отвязать владельца"
                    )
                    content += "<p>Действия владелец подтверждает в Mini App. Здесь можно отозвать право управления.</p>"
                content += button("disable", "Отключить Mini App")
            else:
                content += button("enable", "Включить для просмотра")
        return handler._send_html(content)
