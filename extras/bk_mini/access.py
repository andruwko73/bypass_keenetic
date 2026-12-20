"""Single-owner Telegram launch and bounded, memory-only operation state."""

import hashlib
import hmac
import json
import math
import secrets
import threading
import time
from urllib.parse import parse_qsl


class Refusal(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def require(value, status=422, code="invalid"):
    if not value:
        raise Refusal(status, code)


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def launch(raw, token, owner, now, earliest):
    require(isinstance(raw, str) and 0 < len(raw) <= 8192, 401, "launch")
    try:
        data = unique(
            parse_qsl(
                raw,
                keep_blank_values=True,
                strict_parsing=True,
                max_num_fields=32,
                errors="strict",
            )
        )
        signature = data.pop("hash")
        require(
            all(
                k.isidentifier() and "\n" not in v and "\r" not in v
                for k, v in data.items()
            )
        )
        message = "\n".join(k + "=" + data[k] for k in sorted(data))
        secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
        expected = hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()
        require(hmac.compare_digest(expected, signature))
        uid = json.loads(data["user"], object_pairs_hook=unique)["id"]
        stamp = int(data["auth_date"])
        require(type(uid) is int and uid == owner and uid > 0)
        require(max(earliest, now - 120) <= stamp <= now + 30)
        return signature
    except (ValueError, KeyError, TypeError, Refusal, RecursionError):
        raise Refusal(401, "launch") from None


def nonce():
    return secrets.token_urlsafe(24)


class Access:
    def __init__(self, token, owner, *, clock=time.time, tick=time.monotonic):
        self.token, self.owner = token, owner
        self.clock, self.tick = clock, tick
        self.earliest = math.ceil(clock())
        self.lock = threading.RLock()
        self.sessions, self.used, self.pending = {}, {}, {}
        self.pepper = secrets.token_bytes(32)
        self.disabled = False
        self.busy = False
        self.failures = []

    def preferences(self):
        return hmac.new(
            self.token.encode(), ("bk-theme:" + str(self.owner)).encode(), "sha256"
        ).hexdigest()[:24]

    def opaque(self, *values):
        blob = json.dumps(
            values, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        return hmac.new(self.pepper, blob.encode(), hashlib.sha256).hexdigest()[:32]

    def prune(self):
        t = self.tick()
        for sid, row in list(self.sessions.items()):
            if t - row["last"] >= 600 or t - row["at"] >= 1800:
                self.sessions.pop(sid)
        for table in (self.used, self.pending):
            for key, row in list(table.items()):
                if row["expires"] <= t or (
                    "sid" in row and row["sid"] not in self.sessions
                ):
                    table.pop(key)

    def exchange(self, raw):
        with self.lock:
            self.prune()
            require(not self.disabled, 403, "disabled")
            t = self.tick()
            self.failures = [v for v in self.failures if t - v < 30]
            require(len(self.failures) < 40, 429, "slow")
            try:
                proof = launch(raw, self.token, self.owner, self.clock(), self.earliest)
                require(proof not in self.used, 401, "replay")
            except Refusal:
                self.failures.append(t)
                raise
            require(len(self.used) < 64, 429, "slow")
            self.used[proof] = dict(expires=t + 155)
            if len(self.sessions) >= 4:
                self.sessions.pop(next(iter(self.sessions)))
            sid, csrf = nonce(), nonce()
            self.sessions[sid] = dict(at=t, last=t, csrf=csrf)
            return sid, csrf

    def authenticate(self, sid, csrf):
        with self.lock:
            self.prune()
            require(not self.disabled and sid in self.sessions, 401, "session")
            session = self.sessions[sid]
            require(
                csrf.isascii() and hmac.compare_digest(csrf, session["csrf"]),
                403,
                "csrf",
            )
            session["last"] = self.tick()

    def revoke(self, sid=None):
        with self.lock:
            if sid is None:
                self.sessions.clear()
            else:
                self.sessions.pop(sid, None)
            self.prune()

    def prepare(self, sid, request, policy, description):
        with self.lock:
            self.prune()
            require(sid in self.sessions, 401, "session")
            require(len(self.pending) < 12, 429, "slow")
            key = nonce()
            self.pending[key] = dict(
                sid=sid,
                request=request,
                policy=policy,
                label=description,
                state="confirm",
                approved=False,
                expires=self.tick() + 90,
            )
            return dict(id=key, level=policy, label=description, seconds=90)

    def get(self, sid, key):
        self.prune()
        item = self.pending.get(key) if isinstance(key, str) else None
        require(item and item["sid"] == sid and sid in self.sessions, 409, "expired")
        return item

    def state(self, sid, key):
        with self.lock:
            item = self.get(sid, key)
            return dict(id=key, state=item["state"], approved=item["approved"])

    def execute(self, sid, key, action):
        with self.lock:
            item = self.get(sid, key)
            if item["state"] != "confirm":
                return self.state(sid, key)
            require(item["policy"] != "H" or item["approved"], 403, "local")
            require(not self.busy, 409, "busy")
            self.busy = True
            item.update(state="running", expires=self.tick() + 600)
        try:

            def worker():
                outcome = "unknown"
                try:
                    with self.lock:
                        self.get(sid, key)
                    outcome = action(item["request"])
                except Refusal as e:
                    outcome = e.code
                except Exception:
                    outcome = "unknown"
                finally:
                    with self.lock:
                        item.update(
                            state=outcome, request={}, expires=self.tick() + 300
                        )
                        self.busy = False

            threading.Thread(target=worker, daemon=True, name="mini-action").start()
        except Exception:
            with self.lock:
                item["state"] = "failed"
                self.busy = False
            raise Refusal(503, "failed") from None
        return self.state(sid, key)
