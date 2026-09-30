# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Sicherheit: Jede Familie sieht und ändert nur ihre eigenen Daten; Rollen sind abgeschottet."""
from datetime import date

import pytest

from app.models import AdminUser, Family, Tag, Task, WorkEntry, db
from conftest import flashes


def fam(app, fid, ip):
    with app.app_context():
        tok = db.session.get(Family, fid).token
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    assert c.get(f"/app/login/{tok}").status_code == 302
    return c


@pytest.fixture
def data(app):
    with app.app_context():
        db.session.get(Family, 2).children = "Geheimkind"
        db.session.add_all([
            WorkEntry(family_id=1, work_date=date.today(), hours=1, description="EINTRAG-MUELLER", status="pending"),
            WorkEntry(family_id=2, work_date=date.today(), hours=2, description="EINTRAG-SCHMIDT", status="pending"),
            Task(title="TAETIGKEIT-SCHMIDT", status="booked", family_id=2),
            Task(title="ERLEDIGT-SCHMIDT", status="done", family_id=2),
        ])
        db.session.commit()
        return {"e_schmidt": WorkEntry.query.filter_by(family_id=2).one().id,
                "t_schmidt": Task.query.filter_by(title="TAETIGKEIT-SCHMIDT").one().id}


def test_family_sees_only_own_data(app, data):
    a = fam(app, 1, "10.0.0.1")
    for url in ["/app/", "/app/taetigkeiten"]:
        h = a.get(url).data.decode()
        assert "Schmidt" not in h and "SCHMIDT" not in h and "Geheimkind" not in h, url
    assert "EINTRAG-MUELLER" in a.get("/app/").data.decode()


def test_family_cannot_modify_foreign_data(app, data):
    a = fam(app, 1, "10.0.0.1")
    assert a.post(f"/app/eintrag/{data['e_schmidt']}/loeschen").status_code == 404
    r = a.post(f"/app/taetigkeiten/{data['t_schmidt']}/zurueckgeben", follow_redirects=True)
    assert any("nicht (mehr) von Ihnen" in f for f in flashes(r))
    r = a.post(f"/app/taetigkeiten/{data['t_schmidt']}/erledigt",
               data={"work_date": date.today().isoformat(), "hours": "1"}, follow_redirects=True)
    assert any("nicht (mehr) von Ihnen" in f for f in flashes(r))
    r = a.post(f"/app/taetigkeiten/{data['t_schmidt']}/uebernehmen", follow_redirects=True)
    assert not any("übernommen. Vielen Dank" in f for f in flashes(r))
    r = a.get(f"/app/taetigkeiten/{data['t_schmidt']}", follow_redirects=True)
    assert "nicht mehr verfügbar" in r.data.decode() and "TAETIGKEIT-SCHMIDT" not in r.data.decode()
    with app.app_context():
        assert db.session.get(WorkEntry, data["e_schmidt"]) is not None
        t = db.session.get(Task, data["t_schmidt"])
        assert (t.status, t.family_id) == ("booked", 2)


def test_family_cannot_reach_admin(app, data):
    a = fam(app, 1, "10.0.0.1")
    for url in ["/admin/", "/admin/familien", "/admin/familien/2", "/admin/familien/2/daten.pdf",
                "/admin/taetigkeiten", "/admin/familien/export.csv"]:
        r = a.get(url)
        assert r.status_code == 302 and "/admin/login" in r.headers["Location"], url


def test_no_silent_family_switch(app, data):
    a = fam(app, 1, "10.0.0.1")
    with app.app_context():
        tok2 = db.session.get(Family, 2).token
    r = a.get(f"/app/login/{tok2}")
    assert r.status_code == 200 and "Familie wechseln?" in r.data.decode()
    assert "EINTRAG-MUELLER" in a.get("/app/").data.decode()  # weiterhin Familie Müller
    r = a.post(f"/app/login/{tok2}")  # bewusst bestätigen
    assert r.status_code == 302
    assert "EINTRAG-SCHMIDT" in a.get("/app/").data.decode()


def test_switch_confirmation_requires_csrf(app, data):
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        a = fam(app, 1, "10.0.0.1")
        with app.app_context():
            tok2 = db.session.get(Family, 2).token
        assert a.post(f"/app/login/{tok2}").status_code == 400  # ohne CSRF-Token
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


def test_task_worker_data_minimization(app, data):
    with app.app_context():
        u = AdminUser(username="helfer")
        u.set_password("helfer-passwort")
        u.role = "tasks"
        db.session.add(u)
        db.session.commit()
    w = app.test_client()
    w.environ_base["HTTP_X_FORWARDED_FOR"] = "10.1.1.1"
    w.post("/admin/login", data={"username": "helfer", "password": "helfer-passwort"})
    h = w.get("/admin/taetigkeiten/neu").data.decode()
    assert "Schmidt" in h and "Geheimkind" not in h  # Familienname ja, Kinder nein
    assert "ERLEDIGT-SCHMIDT" not in w.get("/admin/taetigkeiten").data.decode()
    with app.app_context():
        done_id = Task.query.filter_by(title="ERLEDIGT-SCHMIDT").one().id
    assert w.get(f"/admin/taetigkeiten/{done_id}/bearbeiten").status_code == 404
    assert "ERLEDIGT-SCHMIDT" not in w.get(f"/admin/taetigkeiten/neu?von={done_id}").data.decode()
    for url in ["/admin/familien/2", "/admin/familien/2/daten.pdf", "/admin/freigaben", "/admin/benutzer"]:
        assert w.get(url).status_code == 403, url


def test_back_link_xss(admin):
    h = admin.get("/admin/taetigkeiten/neu?back=javascript:alert(document.cookie)").data.decode()
    assert "javascript:" not in h
    h = admin.get("/admin/taetigkeiten/neu?back=/admin/taetigkeiten?status=open").data.decode()
    assert 'href="/admin/taetigkeiten?status=open"' in h


def test_manifest_not_cached(app, data):
    a = fam(app, 1, "10.0.0.1")
    r = a.get("/app/manifest.webmanifest")
    assert r.headers["Cache-Control"] == "no-store"
    with app.app_context():
        assert db.session.get(Family, 1).token in r.json["start_url"]
    anon = app.test_client().get("/app/manifest.webmanifest")
    assert "/login/" not in anon.json["start_url"]  # ohne Anmeldung kein Zugangscode


def test_csv_template_formula_injection(app, admin):
    with app.app_context():
        db.session.get(Family, 1).name = "=CMD()"
        db.session.commit()
    body = admin.get("/admin/import/vorlage.csv").data.decode("utf-8-sig")
    assert "'=CMD()" in body and "\n=CMD()" not in body


def test_tag_filter_does_not_leak_to_families(app, data):
    """Tätigkeiten einer fremden Gruppe tauchen weder in Liste noch Zähler auf."""
    with app.app_context():
        g = Tag(name="Vorstand", color="#1e88e5")
        db.session.add(Task(title="VORSTANDSSACHE", tags=[g]))
        db.session.commit()
    h = fam(app, 1, "10.0.0.1").get("/app/taetigkeiten").data.decode()
    assert "VORSTANDSSACHE" not in h and "Vorstand" not in h
