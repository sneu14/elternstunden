# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Betriebseinstellungen (früher nur .env) in der Adminoberfläche."""
from app.models import Setting, Task, db
from app.settings import runtime, runtime_source
from conftest import flashes

SMTP = {"action": "smtp", "SMTP_HOST": "mail.kita.test", "SMTP_PORT": "465", "SMTP_SECURITY": "ssl",
        "SMTP_USER": "kita@kita.test", "SMTP_PASSWORD": "geheim123", "MAIL_FROM": "Kita <kita@kita.test>",
        "MAIL_REPLY_TO": ""}


def test_falls_back_to_config_until_saved(app, admin):
    with app.app_context():
        assert runtime("SMTP_HOST") == "smtp.test" and runtime_source("SMTP_HOST") == "default"
        assert runtime("TASK_MAX_BOOKED") == app.config["TASK_MAX_BOOKED"]
    h = admin.get("/admin/einstellungen").data.decode()
    assert 'id="smtp"' in h and 'value="smtp.test"' in h and 'name="SMTP_PASSWORD"' in h


def test_env_value_is_marked(app, admin, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "aus-env.test")
    with app.app_context():
        assert runtime_source("SMTP_HOST") == "env"
    assert "aus .env" in admin.get("/admin/einstellungen").data.decode()


def test_save_smtp_and_use_it(app, admin):
    from conftest import FakeSMTP
    r = admin.post("/admin/mail", data=SMTP, follow_redirects=True)
    assert any("E-Mail-Einstellungen gespeichert" in f for f in flashes(r))
    with app.app_context():
        assert runtime("SMTP_HOST") == "mail.kita.test" and runtime("SMTP_PORT") == 465
        assert runtime_source("SMTP_HOST") == "admin"
        assert db.session.get(Setting, "CFG_SMTP_PASSWORD").value == "geheim123"
    h = admin.get("/admin/einstellungen").data.decode()
    assert "geheim123" not in h and "gespeichert – leer lassen zum Beibehalten" in h   # Passwort nie ausgeben
    # leeres Passwortfeld behält das gespeicherte, "entfernen" löscht es
    admin.post("/admin/mail", data={**SMTP, "SMTP_PASSWORD": ""})
    with app.app_context():
        assert runtime("SMTP_PASSWORD") == "geheim123"
    admin.post("/admin/mail", data={**SMTP, "SMTP_PASSWORD": "", "SMTP_PASSWORD_clear": "1"})
    with app.app_context():
        assert runtime("SMTP_PASSWORD") == ""
    # Versand nutzt die gespeicherten Werte (SSL -> SMTP_SSL, hier wie SMTP gefälscht)
    import smtplib
    calls = []

    class FakeSSL(FakeSMTP):
        def __init__(self, host, port, **kw):
            calls.append((host, port))
    orig = smtplib.SMTP_SSL
    smtplib.SMTP_SSL = FakeSSL
    try:
        admin.post("/admin/familien/1/mail")
    finally:
        smtplib.SMTP_SSL = orig
    assert calls == [("mail.kita.test", 465)]
    assert FakeSMTP.sent[-1]["From"] == "Kita <kita@kita.test>"


def test_validation(app, admin):
    for bad, msg in (({"SMTP_PORT": "70000"}, "erlaubt sind 1 bis 65535"), ({"SMTP_SECURITY": "tls13"}, "ungültige Auswahl"),
                     ({"MAIL_FROM": ""}, "Absender: bitte angeben"), ({"SMTP_PORT": "abc"}, "ganze Zahl")):
        r = admin.post("/admin/mail", data={**SMTP, **bad}, follow_redirects=True)
        assert any(msg in f for f in flashes(r)), (bad, flashes(r))
    with app.app_context():
        assert runtime_source("SMTP_HOST") == "default"            # nichts gespeichert


def test_limits_and_board_settings(app, admin):
    h = admin.get("/admin/einstellungen").data.decode()
    assert 'id="limits"' in h and 'name="TASK_MAX_BOOKED"' in h and 'name="BOARD_REFRESH_SECONDS"' in h
    assert 'name="MAIL_CATCHUP_DAYS"' in h
    data = {"action": "runtime_limits", "RATE_LIMIT_PER_MINUTE": "100000", "LOGIN_FAILS_PER_IP": "10",
            "LOGIN_FAILS_PER_USER": "20", "TOKEN_FAILS_PER_IP": "20", "FAMILY_SUBMITS_PER_HOUR": "20",
            "FAMILY_MAX_PENDING": "50", "TASK_MAX_BOOKED": "1", "TASK_ACTIONS_PER_HOUR": "30",
            "MAIL_ACTIONS_PER_10MIN": "10", "FAMILY_COOKIE_DAYS": "100"}
    r = admin.post("/admin/einstellungen", data=data, follow_redirects=True)
    assert any("Einstellungen gespeichert" in f for f in flashes(r))
    r = admin.post("/admin/einstellungen", data={**data, "TASK_MAX_BOOKED": "0"}, follow_redirects=True)
    assert any("erlaubt sind 1 bis 100" in f for f in flashes(r))
    admin.post("/admin/einstellungen", data={"action": "runtime_board", "BOARD_REFRESH_SECONDS": "120"})
    admin.post("/admin/einstellungen", data={"action": "schedule", "mail_cron": "0 7 1 * *", "fixed_cron": "5 0 * * *",
                                             "MAIL_CATCHUP_DAYS": "5"})
    with app.app_context():
        assert runtime("TASK_MAX_BOOKED") == 1 and runtime("BOARD_REFRESH_SECONDS") == 120
        assert runtime("MAIL_CATCHUP_DAYS") == 5 and runtime("FAMILY_COOKIE_DAYS") == 100
        # wirkt: nur noch eine Tätigkeit gleichzeitig
        from app.models import Family
        from app.tasks import book
        from app.utils import FormError
        db.session.add_all([Task(title="A"), Task(title="B")])
        db.session.commit()
        a, b = Task.query.order_by(Task.id).all()
        fam = db.session.get(Family, 1)
        book(a.id, fam, runtime("TASK_MAX_BOOKED"))
        try:
            book(b.id, fam, runtime("TASK_MAX_BOOKED"))
            raise AssertionError("Limit greift nicht")
        except FormError:
            pass
    # Eltern-Anmeldung: Cookie-Laufzeit aus der Einstellung
    with app.app_context():
        tok = db.session.get(Family, 1).token
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.31"
    r = c.get(f"/app/login/{tok}")
    assert any("Max-Age=8640000" in h for h in r.headers.getlist("Set-Cookie")), r.headers.getlist("Set-Cookie")
