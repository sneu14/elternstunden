# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Passkeys (WebAuthn) für die Admin-Anmeldung – geprüft mit einem Software-Authenticator."""
import pytest

from app.models import AdminPasskey, AdminUser, db
from conftest import ADMIN_PW, flashes
from soft_authenticator import SoftAuthenticator

ORIGIN, RP = "https://stunden.test", "stunden.test"


def add_passkey(client, auth, name="Laptop", password=ADMIN_PW):
    r = client.post("/admin/passkeys/optionen", data={"name": name, "password": password})
    d = r.get_json()
    if not d["ok"]:
        return r, d
    opts = d["options"]
    assert opts["rp"]["id"] == RP and opts["authenticatorSelection"]["residentKey"] == "required"
    assert opts["authenticatorSelection"]["userVerification"] == "required"
    r = client.post("/admin/passkeys/neu", json={"credential": auth.create(opts)})
    return r, r.get_json()


def passkey_login(client, auth, next=None, **kw):  # noqa: A002
    opts = client.post("/admin/login/passkey/optionen").get_json()["options"]
    assert opts["rpId"] == RP and opts.get("allowCredentials", []) == []      # ohne Benutzernamen (auffindbar)
    return client.post("/admin/login/passkey", json={"credential": auth.get(opts, **kw), "next": next})


@pytest.fixture
def auth():
    return SoftAuthenticator(ORIGIN, RP)


def anon(app, ip="10.3.3.3"):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    return c


def test_register_and_login_with_passkey(app, admin, auth):
    r, d = add_passkey(admin, auth)
    assert d["ok"] and d["redirect"].endswith("/admin/konto#passkeys")
    h = admin.get("/admin/konto").data.decode()
    assert "Laptop" in h and "Passkey hinzufügen" in h
    with app.app_context():
        pk = AdminPasskey.query.one()
        assert pk.user.username == "admin" and pk.name == "Laptop" and pk.transports == "internal"
    c = anon(app)
    r = passkey_login(c, auth)
    assert r.get_json() == {"ok": True, "redirect": "/admin/"}
    assert c.get("/admin/").status_code == 200                                # angemeldet
    with app.app_context():
        pk = AdminPasskey.query.one()
        assert pk.sign_count == 1 and pk.last_used_at
    # sicheres Weiterleitungsziel
    c2 = anon(app, "10.3.3.4")
    assert passkey_login(c2, auth, next="/admin/familien").get_json()["redirect"] == "/admin/familien"
    c3 = anon(app, "10.3.3.5")
    assert passkey_login(c3, auth, next="https://boese.example/").get_json()["redirect"] == "/admin/"


def test_register_needs_password_and_valid_response(app, admin, auth):
    r, d = add_passkey(admin, auth, password="falsch")
    assert r.status_code == 403 and not d["ok"]
    # falsche Herkunft (Phishing-Seite) bzw. ohne Benutzerverifikation -> abgelehnt
    opts = admin.post("/admin/passkeys/optionen", data={"name": "x", "password": ADMIN_PW}).get_json()["options"]
    r = admin.post("/admin/passkeys/neu", json={"credential": auth.create(opts, origin="https://boese.example")})
    assert not r.get_json()["ok"]
    opts = admin.post("/admin/passkeys/optionen", data={"name": "x", "password": ADMIN_PW}).get_json()["options"]
    assert not admin.post("/admin/passkeys/neu", json={"credential": auth.create(opts, uv=False)}).get_json()["ok"]
    # Challenge nur einmal verwendbar
    opts = admin.post("/admin/passkeys/optionen", data={"name": "x", "password": ADMIN_PW}).get_json()["options"]
    cred = auth.create(opts)
    assert admin.post("/admin/passkeys/neu", json={"credential": cred}).get_json()["ok"]
    r = admin.post("/admin/passkeys/neu", json={"credential": cred}).get_json()
    assert not r["ok"] and "abgelaufen" in r["error"]
    with app.app_context():
        assert AdminPasskey.query.count() == 1


def test_login_rejects_forged_responses(app, admin, auth):
    add_passkey(admin, auth)
    other = SoftAuthenticator(ORIGIN, RP)                                     # nicht eingerichtet
    assert passkey_login(anon(app, "10.3.4.1"), other).status_code == 403
    assert passkey_login(anon(app, "10.3.4.2"), auth, origin="https://boese.example").status_code == 403
    assert passkey_login(anon(app, "10.3.4.3"), auth, uv=False).status_code == 403
    # fremder Schlüssel unter der ID des echten Passkeys (gefälschte Signatur)
    assert passkey_login(anon(app, "10.3.4.4"), other, cred_id=auth.cred_id).status_code == 403
    c = anon(app, "10.3.4.5")
    assert c.post("/admin/login/passkey", json={"credential": {}}).status_code == 403   # ohne Challenge
    assert c.get("/admin/").status_code == 302                                # nicht angemeldet


def test_login_rate_limited_per_ip(app, admin, auth):
    other = SoftAuthenticator(ORIGIN, RP)
    c = anon(app, "10.3.5.1")
    for _ in range(app.config["LOGIN_FAILS_PER_IP"]):
        passkey_login(c, other)
    r = c.post("/admin/login/passkey/optionen")
    assert r.status_code == 429 and "Zu viele" in r.get_json()["error"]


def test_restricted_user_passkey_and_deletion(app, admin, auth):
    with app.app_context():
        u = AdminUser(username="helfer")
        u.set_password("helfer-passwort")
        u.role = "tasks"
        db.session.add(u)
        db.session.commit()
    c = anon(app, "10.3.6.1")
    c.post("/admin/login", data={"username": "helfer", "password": "helfer-passwort"})
    assert add_passkey(c, auth, password="helfer-passwort")[1]["ok"]
    c2 = anon(app, "10.3.6.2")
    assert passkey_login(c2, auth).get_json()["redirect"] == "/admin/taetigkeiten"   # Rolle bleibt eingeschränkt
    assert c2.get("/admin/einstellungen").status_code == 403
    with app.app_context():
        pid = AdminPasskey.query.one().id
        uid = AdminUser.query.filter_by(username="helfer").one().id
    assert admin.post(f"/admin/passkeys/{pid}/loeschen").status_code == 404     # nur eigene löschen
    h = admin.get("/admin/benutzer").data.decode()
    assert "1 Passkey" in h and "Passkeys entfernen" in h
    r = admin.post("/admin/benutzer", data={"action": "passkeys_clear", "id": uid}, follow_redirects=True)
    assert any("1 Passkey von helfer entfernt" in f for f in flashes(r))
    assert passkey_login(anon(app, "10.3.6.3"), auth).status_code == 403


def test_delete_own_passkey(app, admin, auth):
    add_passkey(admin, auth)
    with app.app_context():
        pid = AdminPasskey.query.one().id
    r = admin.post(f"/admin/passkeys/{pid}/loeschen", follow_redirects=True)
    assert any("entfernt" in f for f in flashes(r))
    with app.app_context():
        assert AdminPasskey.query.count() == 0


def test_login_page_offers_passkey(app):
    h = anon(app, "10.3.7.1").get("/admin/login").data.decode()
    assert 'id="passkey-login"' in h and "passkeys.js" in h
