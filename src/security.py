"""
Pairing codes, session tokens, and brute-force protection.

The pairing code is short enough to read off a screen and retype, which means
it is only safe because guessing is rate limited and the code dies with the
process. Every launch starts from a fresh code and an empty session table.

The one thing that does outlive the process is the trusted-device list at the
bottom, which lets a phone you have already approved skip the code.
"""

import hashlib
import json
import os
import secrets
import threading
import time

CODE_DIGITS = 6
MAX_ATTEMPTS = 5            # per address, before a lockout kicks in
BASE_LOCKOUT = 30.0         # seconds; doubles with each repeated lockout
MAX_LOCKOUT = 15 * 60.0
SESSION_IDLE_TTL = 12 * 3600.0


class Session:
    __slots__ = ("token", "address", "agent", "created", "last_seen",
                 "closer", "label")

    def __init__(self, token, address, agent, label):
        now = time.time()
        self.token = token
        self.address = address
        self.agent = agent
        self.label = label
        self.created = now
        self.last_seen = now
        self.closer = None      # set once a WebSocket attaches

    def touch(self):
        self.last_seen = time.time()

    def info(self):
        return {
            "token": self.token,
            "address": self.address,
            "label": self.label,
            "created": self.created,
            "last_seen": self.last_seen,
            "live": self.closer is not None,
        }


def describe_agent(user_agent):
    """Turn a User-Agent into something worth showing in a device list."""
    ua = user_agent or ""
    if "iPhone" in ua:
        name = "iPhone"
    elif "iPad" in ua:
        name = "iPad"
    elif "Android" in ua:
        name = "Android device"
    elif "Macintosh" in ua:
        name = "Mac"
    elif "Windows" in ua:
        name = "Windows PC"
    else:
        name = "Device"
    if "CriOS" in ua:
        return name + " (Chrome)"
    if "Safari" in ua and "Chrome" not in ua:
        return name + " (Safari)"
    if "Chrome" in ua:
        return name + " (Chrome)"
    if "Firefox" in ua:
        return name + " (Firefox)"
    return name


class PairingManager:
    def __init__(self, on_change=None, on_event=None):
        self._lock = threading.RLock()
        self._sessions = {}
        self._failures = {}          # address -> [count, locked_until, strikes]
        self._code = ""
        self.on_change = on_change or (lambda: None)
        self.on_event = on_event or (lambda level, msg: None)
        self.rotate_code()

    # -- pairing code ---------------------------------------------------

    @property
    def code(self):
        with self._lock:
            return self._code

    def formatted_code(self):
        code = self.code
        return code[:3] + " " + code[3:]

    def rotate_code(self):
        """New code, and every existing session dies with the old one."""
        with self._lock:
            self._code = "".join(
                str(secrets.randbelow(10)) for _ in range(CODE_DIGITS))
            self._failures.clear()
            dropped = list(self._sessions.values())
            self._sessions.clear()
        for session in dropped:
            self._close(session)
        if dropped:
            self.on_event("info", "Pairing code changed, %d device(s) dropped"
                          % len(dropped))
        self.on_change()
        return self._code

    # -- lockout --------------------------------------------------------

    def lockout_remaining(self, address):
        with self._lock:
            record = self._failures.get(address)
            if not record:
                return 0.0
            return max(0.0, record[1] - time.time())

    def _register_failure(self, address):
        with self._lock:
            record = self._failures.setdefault(address, [0, 0.0, 0])
            record[0] += 1
            if record[0] >= MAX_ATTEMPTS:
                record[2] += 1
                delay = min(BASE_LOCKOUT * (2 ** (record[2] - 1)), MAX_LOCKOUT)
                record[0] = 0
                record[1] = time.time() + delay
                return delay
            return 0.0

    # -- sessions -------------------------------------------------------

    def try_pair(self, submitted, address, user_agent):
        """
        Returns (token, error, wait_seconds).

        `error` is None on success, otherwise a message safe to show the user.
        """
        wait = self.lockout_remaining(address)
        if wait > 0:
            return None, "Too many wrong codes. Try again shortly.", wait

        submitted = "".join(ch for ch in (submitted or "") if ch.isdigit())
        expected = self.code

        # Constant-time compare so timing cannot leak the code digit by digit.
        ok = (len(submitted) == len(expected)
              and secrets.compare_digest(submitted, expected))

        if not ok:
            delay = self._register_failure(address)
            self.on_event("warn", "Wrong pairing code from %s" % address)
            if delay:
                self.on_event("warn", "%s locked out for %ds"
                              % (address, int(delay)))
                return None, "Too many wrong codes. Try again shortly.", delay
            return None, "That code is not right.", 0.0

        with self._lock:
            self._failures.pop(address, None)
            token = secrets.token_urlsafe(32)
            label = describe_agent(user_agent)
            self._sessions[token] = Session(token, address, user_agent, label)

        self.on_event("good", "%s paired from %s" % (label, address))
        self.on_change()
        return token, None, 0.0

    def create_session(self, address, user_agent, label=None):
        """
        Mint a session directly, bypassing the code.

        Only for callers that have already established identity some other
        way -- today that means a verified trusted-device token.
        """
        with self._lock:
            self._failures.pop(address, None)
            token = secrets.token_urlsafe(32)
            name = label or describe_agent(user_agent)
            self._sessions[token] = Session(token, address, user_agent, name)
        self.on_change()
        return token

    def validate(self, token):
        """Return the live session for a token, or None."""
        if not token:
            return None
        with self._lock:
            session = self._sessions.get(token)
            if not session:
                return None
            if time.time() - session.last_seen > SESSION_IDLE_TTL:
                del self._sessions[token]
                self.on_change()
                return None
            session.touch()
            return session

    def attach(self, token, closer):
        """Bind a live WebSocket so the desktop app can hang up on it."""
        with self._lock:
            session = self._sessions.get(token)
            if session:
                session.closer = closer
        self.on_change()

    def detach(self, token):
        with self._lock:
            session = self._sessions.get(token)
            if session:
                session.closer = None
        self.on_change()

    def revoke(self, token, reason="disconnected"):
        with self._lock:
            session = self._sessions.pop(token, None)
        if session:
            self._close(session)
            self.on_event("info", "%s %s" % (session.label, reason))
            self.on_change()
        return session is not None

    def revoke_all(self, reason="disconnected"):
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            self._close(session)
        if sessions:
            self.on_event("info", "%d device(s) %s" % (len(sessions), reason))
            self.on_change()
        return len(sessions)

    def list_sessions(self):
        with self._lock:
            return [s.info() for s in self._sessions.values()]

    def live_count(self):
        with self._lock:
            return sum(1 for s in self._sessions.values() if s.closer)

    @staticmethod
    def _close(session):
        closer = session.closer
        session.closer = None
        if closer:
            try:
                closer()
            except Exception:
                pass


# ── Trusted devices ─────────────────────────────────────────────────────

class TrustStore:
    """
    Devices allowed to reconnect without retyping the pairing code.

    Only a SHA-256 of each device token is written to disk, so the file is
    useless to anyone who reads it. The tokens carry 256 bits of entropy, so
    a plain digest is enough -- there is nothing to brute force the way there
    would be with a human-chosen password.
    """

    def __init__(self, path, on_change=None):
        self.path = path
        self.on_change = on_change or (lambda: None)
        self._lock = threading.RLock()
        self._devices = self._load()

    # -- persistence ----------------------------------------------------

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return [d for d in data
                    if isinstance(d, dict) and d.get("hash") and d.get("id")]
        except Exception:
            return []

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._devices, fh, indent=2)
            os.replace(tmp, self.path)      # atomic, so a crash cannot truncate
        except Exception:
            pass

    @staticmethod
    def _digest(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    # -- api ------------------------------------------------------------

    def remember(self, label, address):
        """Mint a device token and store only its hash. Returns the token."""
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._devices.append({
                "id": secrets.token_hex(8),
                "label": label,
                "address": address,
                "hash": self._digest(token),
                "created": now,
                "last_seen": now,
            })
            self._save()
        self.on_change()
        return token

    def verify(self, token):
        """Return the device record for a token, or None."""
        if not token:
            return None
        digest = self._digest(token)
        with self._lock:
            for device in self._devices:
                if secrets.compare_digest(device["hash"], digest):
                    device["last_seen"] = time.time()
                    self._save()
                    return dict(device)
        return None

    def forget_token(self, token):
        digest = self._digest(token) if token else None
        if not digest:
            return False
        with self._lock:
            before = len(self._devices)
            self._devices = [d for d in self._devices if d["hash"] != digest]
            changed = len(self._devices) != before
            if changed:
                self._save()
        if changed:
            self.on_change()
        return changed

    def forget(self, device_id):
        with self._lock:
            before = len(self._devices)
            self._devices = [d for d in self._devices if d["id"] != device_id]
            changed = len(self._devices) != before
            if changed:
                self._save()
        if changed:
            self.on_change()
        return changed

    def forget_all(self):
        with self._lock:
            count = len(self._devices)
            self._devices = []
            self._save()
        if count:
            self.on_change()
        return count

    def list_devices(self):
        with self._lock:
            return [{k: v for k, v in d.items() if k != "hash"}
                    for d in self._devices]

    def count(self):
        with self._lock:
            return len(self._devices)
