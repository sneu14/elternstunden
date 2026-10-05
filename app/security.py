# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Sicherheitsfunktionen: Rate-Limits, sichere Weiterleitungen, Header, Konfigurationsprüfung."""
import hashlib
import hmac
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta

from flask import current_app, request
from werkzeug.exceptions import TooManyRequests

from .models import RateEvent, db, utcnow

# ---------------------------------------------------------------- Rate-Limits (DB, workerübergreifend)


class RateLimited(TooManyRequests):
    def __init__(self, retry_after, message=None):
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))


def client_ip():
    # ProxyFix hat remote_addr bereits aus X-Forwarded-For (von Caddy) übernommen
    return request.remote_addr or "unknown"


def _count(key, window):
    since = utcnow() - timedelta(seconds=window)
    q = RateEvent.query.filter(RateEvent.key == key, RateEvent.ts > since)
    return q.count(), q.order_by(RateEvent.ts).first()


def is_limited(key, limit, window):
    """Liefert Sekunden bis zur Freigabe, falls das Limit erreicht ist, sonst 0."""
    n, oldest = _count(key, window)
    if n < limit:
        return 0
    ts = oldest.ts if oldest.ts.tzinfo else oldest.ts.replace(tzinfo=utcnow().tzinfo)
    return max(1, int((ts + timedelta(seconds=window) - utcnow()).total_seconds()))


def record(key, commit=True):
    db.session.add(RateEvent(key=key))
    if commit:
        db.session.commit()


def check_and_record(key, limit, window, message=None):
    """Zählt ein Ereignis; wirft RateLimited (HTTP 429), wenn das Limit überschritten ist."""
    wait = is_limited(key, limit, window)
    if wait:
        current_app.logger.warning("Rate-Limit erreicht: %s (IP %s)", key, client_ip())
        raise RateLimited(wait, message)
    record(key)


def clear(key):
    RateEvent.query.filter(RateEvent.key == key).delete(synchronize_session=False)
    db.session.commit()


def cleanup(max_age=86400):
    """Alte Ereignisse und nicht abgeschlossene CSV-Importe löschen (wird alle 6 Stunden aufgerufen)."""
    from .models import Asset
    cutoff = utcnow() - timedelta(seconds=max_age)
    RateEvent.query.filter(RateEvent.ts < cutoff).delete(synchronize_session=False)
    Asset.query.filter(Asset.key.like("import-%"), Asset.updated_at < cutoff).delete(synchronize_session=False)
    db.session.commit()


def minutes(seconds):
    m = max(1, round(seconds / 60))
    return f"{m} Minute{'n' if m != 1 else ''}"


# ---------------------------------------------------------------- Allgemeines Limit pro IP (im Speicher)

class MemoryLimiter:
    """Einfaches Sliding-Window pro Prozess – schützt vor Request-Fluten, ohne die DB zu belasten."""

    def __init__(self):
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()
        self.last_gc = time.monotonic()

    def hit(self, key, limit, window):
        now = time.monotonic()
        with self.lock:
            dq = self.hits[key]
            while dq and dq[0] <= now - window:
                dq.popleft()
            if len(dq) >= limit:
                return int(dq[0] + window - now) + 1
            dq.append(now)
            if now - self.last_gc > 300:  # verwaiste Schlüssel aufräumen
                for k in [k for k, v in self.hits.items() if not v or v[-1] <= now - window]:
                    del self.hits[k]
                self.last_gc = now
        return 0


memory_limiter = MemoryLimiter()


def global_rate_limit():
    if request.endpoint in ("static", "healthz") or request.path == "/logo":
        return
    from .settings import runtime
    wait = memory_limiter.hit(client_ip(), runtime("RATE_LIMIT_PER_MINUTE"), 60)
    if wait:
        raise RateLimited(wait)


# ---------------------------------------------------------------- Weiterleitungen

def safe_admin_path(target):
    """Nur relative Pfade innerhalb von /admin zulassen (Schutz vor Open Redirect)."""
    if not target or not isinstance(target, str):
        return None
    if not (target == "/admin" or target.startswith("/admin/") or target.startswith("/admin?")):
        return None
    if "//" in target or "\\" in target or any(ord(ch) < 32 for ch in target):
        return None
    return target


# ---------------------------------------------------------------- Admin-Session-Bindung

def password_fingerprint(user):
    """Ändert sich mit dem Passwort -> alte Sessions werden nach Passwortänderung ungültig."""
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, user.password_hash.encode(), hashlib.sha256).hexdigest()[:32]


# Dummy-Hash für gleichmäßige Laufzeit bei unbekannten Benutzernamen
_DUMMY_HASH = None


def dummy_password_check(pw):
    global _DUMMY_HASH
    from werkzeug.security import check_password_hash, generate_password_hash
    if _DUMMY_HASH is None:
        _DUMMY_HASH = generate_password_hash("dummy-password-for-timing")
    check_password_hash(_DUMMY_HASH, pw or "")


# ---------------------------------------------------------------- HTTP-Header

CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def security_headers(resp):
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "same-origin")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Content-Security-Policy", CSP)
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if current_app.config["SESSION_COOKIE_SECURE"]:
        h.setdefault("Strict-Transport-Security", "max-age=31536000")
    # Seiten mit persönlichen Daten nicht in geteilten Caches ablegen
    if request.path.startswith(("/admin", "/app", "/anzeige")):  # inkl. Manifest (enthält den Zugangscode)
        h.setdefault("Cache-Control", "no-store")
    return resp


# ---------------------------------------------------------------- Konfigurationsprüfung

WEAK_SECRETS = {"", "dev-change-me", "bitte-aendern", "changeme", "secret"}


def check_production_config(app):
    """Bricht den Start ab, wenn sicherheitskritische Einstellungen fehlen."""
    problems = []
    key = app.config.get("SECRET_KEY") or ""
    if key in WEAK_SECRETS or len(key) < 32:
        problems.append("SECRET_KEY fehlt oder ist zu kurz (mind. 32 Zeichen, z.B. `openssl rand -hex 32`).")
    if not app.config["PUBLIC_BASE_URL"].startswith("https://") and app.config["SESSION_COOKIE_SECURE"]:
        problems.append("PUBLIC_BASE_URL muss mit https:// beginnen (oder COOKIE_SECURE=0 für lokale Tests).")
    if problems:
        raise SystemExit("Unsichere Konfiguration:\n  - " + "\n  - ".join(problems))

