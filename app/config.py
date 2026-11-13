# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
import os
from datetime import timedelta
from urllib.parse import quote


def _float(name, default):
    return float(os.environ.get(name, default))


SECRETS_DIR = os.environ.get("SECRETS_DIR", "/secrets")


def _secret(env, filename, default=""):
    """Wert aus der Umgebung, sonst aus der vom init-Container erzeugten Datei in /secrets."""
    value = os.environ.get(env, "")
    if value and value != "bitte-aendern":
        return value
    try:
        with open(os.path.join(SECRETS_DIR, filename), encoding="utf-8") as fh:
            return fh.read().strip() or default
    except OSError:
        return default


def _database_url():
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    user = quote(os.environ.get("POSTGRES_USER", "kita"), safe="")
    pw = quote(_secret("POSTGRES_PASSWORD", "db_password", "kita"), safe="")
    host = os.environ.get("POSTGRES_HOST", "db")
    name = os.environ.get("POSTGRES_DB", "kita")
    return f"postgresql+psycopg2://{user}:{pw}@{host}:5432/{name}"


def _public_base_url():
    if os.environ.get("PUBLIC_BASE_URL"):
        return os.environ["PUBLIC_BASE_URL"].rstrip("/")
    domain = os.environ.get("DOMAIN", "").strip().rstrip("/")
    if domain:
        return domain if domain.startswith(("http://", "https://")) else f"https://{domain}"
    return "http://localhost:8000"


class Config:
    SECRET_KEY = _secret("SECRET_KEY", "secret_key", "dev-change-me")
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # Uploads (Logo) max. 2 MB
    BACKUP_MAX_BYTES = 50 * 1024 * 1024   # Datensicherung (JSON) einspielen: max. 50 MB
    # Automatische (nächtliche) Sicherung: Verzeichnis im Container (Docker-Volume "backups")
    BACKUP_DIR = os.environ.get("BACKUP_DIR", "/backups")
    BACKUP_KEEP_DAYS = int(os.environ.get("BACKUP_KEEP_DAYS", "14"))
    SLIDES_MAX_BYTES = 100 * 1024 * 1024  # Fotos für die Diashow hochladen (mehrere auf einmal)

    # Öffentliche Basis-URL (für QR-Codes und Links in E-Mails) – normalerweise aus DOMAIN abgeleitet
    PUBLIC_BASE_URL = _public_base_url()

    # Session / Cookies (hinter Caddy -> HTTPS)
    SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") == "1"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    FAMILY_COOKIE_DAYS = int(os.environ.get("FAMILY_COOKIE_DAYS", "400"))

    # Name der Kita beim ersten Start (später im Admin unter "Kita" änderbar). Eine Instanz = eine Kita.
    KITA_NAME = os.environ.get("KITA_NAME", "Meine Kita").strip() or "Meine Kita"

    # Erstes Admin-Konto (wird nur angelegt, wenn noch kein Admin existiert)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = _secret("ADMIN_PASSWORD", "admin_password")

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
    BOARD_REFRESH_SECONDS = int(os.environ.get("BOARD_REFRESH_SECONDS", "60"))  # Info-Dashboard neu laden
    TASK_MAX_BOOKED = int(os.environ.get("TASK_MAX_BOOKED", "5"))                # gleichzeitig übernommene Tätigkeiten
    TASK_ACTIONS_PER_HOUR = int(os.environ.get("TASK_ACTIONS_PER_HOUR", "30"))  # Übernehmen/Zurückgeben pro Familie
    FAMILY_MAX_PENDING = int(os.environ.get("FAMILY_MAX_PENDING", "50"))          # offene Einträge pro Familie
    MAIL_ACTIONS_PER_10MIN = int(os.environ.get("MAIL_ACTIONS_PER_10MIN", "10"))  # manuelle Mails pro Admin

    # Ampel-Schwellen (Rückstand in Stunden gegenüber dem Soll)
    THRESHOLD_GREEN = _float("THRESHOLD_GREEN", 2)    # Rückstand ≤ 2   -> grün
    THRESHOLD_YELLOW = _float("THRESHOLD_YELLOW", 5)  # Rückstand > 5   -> gelb
    THRESHOLD_RED = _float("THRESHOLD_RED", 7.5)      # Rückstand > 7,5 -> rot
