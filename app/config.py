# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
import os
from datetime import timedelta


def _float(name, default):
    return float(os.environ.get(name, default))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "postgresql+psycopg2://kita:kita@db:5432/kita"
    )
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # Uploads (Logo) max. 2 MB

    # Öffentliche Basis-URL (für QR-Codes und Links in E-Mails)
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

    # Session / Cookies (hinter Caddy -> HTTPS)
    SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") == "1"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    FAMILY_COOKIE_DAYS = int(os.environ.get("FAMILY_COOKIE_DAYS", "400"))

    # Erstes Admin-Konto (wird nur angelegt, wenn noch kein Admin existiert)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

    # Mail
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_SECURITY = os.environ.get("SMTP_SECURITY", "starttls")  # starttls | ssl | none
    MAIL_FROM = os.environ.get("MAIL_FROM", "kita@example.org")
    MAIL_REPLY_TO = os.environ.get("MAIL_REPLY_TO", "")
    MAIL_CRON = os.environ.get("MAIL_CRON", "0 7 1 * *")  # am 1. jedes Monats, 07:00
    MAIL_CATCHUP_DAYS = int(os.environ.get("MAIL_CATCHUP_DAYS", "3"))
    TIMEZONE = os.environ.get("TZ", "Europe/Berlin")

    # Rate-Limits
    RATE_LIMIT_PER_MINUTE = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "240"))   # alle Anfragen pro IP
    LOGIN_FAILS_PER_IP = int(os.environ.get("LOGIN_FAILS_PER_IP", "10"))          # Admin-Fehlversuche / 15 min
    LOGIN_FAILS_PER_USER = int(os.environ.get("LOGIN_FAILS_PER_USER", "20"))      # pro Benutzername / Stunde
    TOKEN_FAILS_PER_IP = int(os.environ.get("TOKEN_FAILS_PER_IP", "20"))          # ungültige QR-Codes / Stunde
    FAMILY_SUBMITS_PER_HOUR = int(os.environ.get("FAMILY_SUBMITS_PER_HOUR", "20"))
    FAMILY_MAX_PENDING = int(os.environ.get("FAMILY_MAX_PENDING", "50"))          # offene Einträge pro Familie
    MAIL_ACTIONS_PER_10MIN = int(os.environ.get("MAIL_ACTIONS_PER_10MIN", "10"))  # manuelle Mails pro Admin

    # Ampel-Schwellen (Rückstand in Stunden gegenüber dem Soll)
    THRESHOLD_GREEN = _float("THRESHOLD_GREEN", 2)    # Rückstand < 2   -> grün
    THRESHOLD_YELLOW = _float("THRESHOLD_YELLOW", 5)  # Rückstand > 5   -> gelb
    THRESHOLD_RED = _float("THRESHOLD_RED", 7.5)      # Rückstand > 7,5 -> rot
