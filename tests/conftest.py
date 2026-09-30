# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Gemeinsame Test-Fixtures: App mit SQLite im Speicher, SMTP wird abgefangen."""
import re
import smtplib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.cli import init_db  # noqa: E402
from app.config import Config  # noqa: E402
from app.models import Family, Kita, db  # noqa: E402

ADMIN_PW = "richtig-passwort"


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    SECRET_KEY = "t" * 40
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = ADMIN_PW
    SESSION_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = False
    SMTP_HOST = "smtp.test"
    PUBLIC_BASE_URL = "https://stunden.test"
    RATE_LIMIT_PER_MINUTE = 100000
    KITA_NAME = "Sonnenschein"


class FakeSMTP:
    sent = []

    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def starttls(self, **k): pass
    def login(self, *a): pass
    def send_message(self, m): FakeSMTP.sent.append(m)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent = []
    app = create_app(TestConfig)
    init_db(app, check_config=False)
    with app.app_context():
        k = Kita.query.one()  # beim Start automatisch angelegt (eine Instanz = eine Kita)
        k.yearly_hours, k.year_start_month = 24, 9
        db.session.add_all([Family(name="Müller", kita=k, email="m@x.de"), Family(name="Schmidt", kita=k)])
        db.session.commit()
    yield app


@pytest.fixture
def admin(app):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.1"
    r = c.post("/admin/login", data={"username": "admin", "password": ADMIN_PW})
    assert r.status_code == 302
    return c


def flashes(resp):
    return re.findall(r'flash (?:ok|error)">([^<]*)', resp.data.decode())
