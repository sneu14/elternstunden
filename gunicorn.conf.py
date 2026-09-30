# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Gunicorn-Konfiguration (Produktion hinter Caddy)."""
import os
import re

from gunicorn.glogging import Logger

bind = "0.0.0.0:8000"
# Thread-Worker: ein langsamer Request blockiert nicht den ganzen Prozess
worker_class = "gthread"
workers = int(os.environ.get("WEB_WORKERS", "3"))
threads = int(os.environ.get("WEB_THREADS", "4"))
timeout = 30
graceful_timeout = 20
keepalive = 5
# Worker regelmäßig erneuern (begrenzt Speicherlecks)
max_requests = 2000
max_requests_jitter = 200
# Harte Grenzen für HTTP-Anfragen
limit_request_line = 4094
limit_request_fields = 100
limit_request_field_size = 8190
# Caddy (auf localhost bzw. im Docker-Netz) setzt X-Forwarded-*
forwarded_allow_ips = "*"
accesslog = "-"
errorlog = "-"

TOKEN_RE = re.compile(r"(/app/login/|/anzeige/)[A-Za-z0-9_-]+")


class RedactingLogger(Logger):
    """Entfernt QR-Login-Tokens aus dem Zugriffslog."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for k in ("r", "U", "f"):
            if isinstance(atoms.get(k), str):
                atoms[k] = TOKEN_RE.sub(r"\1***", atoms[k])
        return atoms


logger_class = RedactingLogger
