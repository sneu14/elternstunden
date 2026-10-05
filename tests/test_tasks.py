# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Tätigkeiten: Rollen, Sichtbarkeit, Übernehmen, Erledigen."""
from datetime import date, timedelta

import pytest

from app.models import AdminUser, Family, Kita, Tag, Task, WorkEntry, db
from conftest import flashes


def fam_client(app, fid, ip):
    with app.app_context():
        tok = db.session.get(Family, fid).token
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    assert c.get(f"/app/login/{tok}").status_code == 302
    return c


@pytest.fixture
def worker(app):
    """Benutzer mit der Rolle "nur Tätigkeiten verwalten"."""
    with app.app_context():
        u = AdminUser(username="helfer")
        u.set_password("helfer-passwort")
        u.role = "tasks"
        db.session.add(u)
        db.session.commit()
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.1.1.1"
    r = c.post("/admin/login", data={"username": "helfer", "password": "helfer-passwort"})
    assert r.headers["Location"] == "/admin/taetigkeiten"
    return c


def new_task(client, **data):
    return client.post("/admin/taetigkeiten/neu", data={"title": "Sandkasten auffüllen", **data}, follow_redirects=True)


def test_worker_can_only_manage_tasks(app, worker):
    for url in ["/admin/familien", "/admin/freigaben", "/admin/einstellungen", "/admin/benutzer", "/admin/kitas",
                "/admin/familien/1", "/admin/mail", "/admin/aushang.pdf", "/admin/familien/export.csv"]:
        assert worker.get(url).status_code == 403, url
    assert worker.get("/admin/").headers["Location"] == "/admin/taetigkeiten"
    assert worker.post("/admin/familien/1/token").status_code == 403
    h = worker.get("/admin/taetigkeiten").data.decode()
    assert "Tätigkeiten" in h and "Familien</a>" not in h and "Mein Konto" in h
    assert worker.get("/admin/konto").status_code == 200


def test_worker_create_edit_delete(app, worker):
    r = new_task(worker, description="Sand liegt im Schuppen", estimated_hours="2,5",
                 due_date=(date.today() + timedelta(days=10)).isoformat())
    assert any("angelegt" in f for f in flashes(r))
    with app.app_context():
        t = Task.query.one()
        assert (t.title, float(t.estimated_hours), t.created_by, t.status) == ("Sandkasten auffüllen", 2.5, "helfer", "open")
        tid = t.id
    worker.post(f"/admin/taetigkeiten/{tid}/bearbeiten", data={"title": "Sandkasten auffüllen (neu)"})
    with app.app_context():
        assert db.session.get(Task, tid).title == "Sandkasten auffüllen (neu)"
    r = new_task(worker, title="")
    assert any("Titel" in f for f in flashes(r))
    worker.post(f"/admin/taetigkeiten/{tid}/loeschen")
    with app.app_context():
        assert Task.query.count() == 0


def test_visibility_by_group_and_kita(app, admin):
    with app.app_context():
        garten = Tag(name="Garten", color="#43a047")
        k2 = Kita(name="Regenbogen")
        db.session.add_all([garten, k2])
        f1 = db.session.get(Family, 1)
        f1.tags.append(garten)
        db.session.add(Family(name="Andere Kita", kita=k2))
        db.session.add_all([
            Task(title="Für alle"),
            Task(title="Nur Garten", tags=[garten]),
            Task(title="Nur Kita 1", kita_id=1),
            Task(title="Nur Regenbogen", kita=k2),
        ])
        db.session.commit()
    h1 = fam_client(app, 1, "10.0.0.1").get("/app/taetigkeiten").data.decode()   # Müller: Kita 1, Garten
    h2 = fam_client(app, 2, "10.0.0.2").get("/app/taetigkeiten").data.decode()   # Schmidt: Kita 1, keine Gruppe
    h3 = fam_client(app, 3, "10.0.0.3").get("/app/taetigkeiten").data.decode()   # Kita 2
    assert all(t in h1 for t in ["Für alle", "Nur Garten", "Nur Kita 1"]) and "Nur Regenbogen" not in h1
    assert "Für alle" in h2 and "Nur Kita 1" in h2 and "Nur Garten" not in h2
    assert "Für alle" in h3 and "Nur Regenbogen" in h3 and "Nur Kita 1" not in h3 and "Nur Garten" not in h3


def test_booking_hides_task_from_others_and_is_exclusive(app):
    with app.app_context():
        db.session.add(Task(title="Laternen basteln", estimated_hours=2))
        db.session.commit()
        tid = Task.query.one().id
    a, b = fam_client(app, 1, "10.0.0.1"), fam_client(app, 2, "10.0.0.2")
    assert "Laternen basteln" in b.get("/app/taetigkeiten").data.decode()
    r = a.post(f"/app/taetigkeiten/{tid}/uebernehmen", follow_redirects=True)
    assert any("übernommen" in f for f in flashes(r)) and "Von Ihnen übernommen" in r.data.decode()
    assert "Laternen basteln" not in b.get("/app/taetigkeiten").data.decode()
    r = b.post(f"/app/taetigkeiten/{tid}/uebernehmen", follow_redirects=True)  # zu spät
    assert any("nicht (mehr)" in f or "anderen Familie" in f for f in flashes(r))
    with app.app_context():
        t = db.session.get(Task, tid)
        assert (t.status, t.family_id) == ("booked", 1)


def test_hidden_task_cannot_be_booked(app):
    with app.app_context():
        g = Tag(name="Vorstand", color="#1e88e5")
        db.session.add(Task(title="Geheim", tags=[g]))
        db.session.commit()
        tid = Task.query.one().id
    r = fam_client(app, 2, "10.0.0.2").post(f"/app/taetigkeiten/{tid}/uebernehmen", follow_redirects=True)
    assert any("gibt es nicht" in f for f in flashes(r))
    with app.app_context():
        assert db.session.get(Task, tid).status == "open"


def test_complete_creates_pending_entry_and_hides_task(app, admin, worker):
    with app.app_context():
        db.session.add(Task(title="Hecke schneiden", estimated_hours=3))
        db.session.commit()
        tid = Task.query.one().id
    a = fam_client(app, 1, "10.0.0.1")
    a.post(f"/app/taetigkeiten/{tid}/uebernehmen")
    assert "Familie <b>Müller</b>" in worker.get("/admin/taetigkeiten").data.decode()
    r = a.post(f"/app/taetigkeiten/{tid}/erledigt", data={"work_date": date.today().isoformat(), "hours": "3,5",
                                                           "note": "zu zweit"}, follow_redirects=True)
    assert any("erledigt" in f for f in flashes(r))
    with app.app_context():
        t = db.session.get(Task, tid)
        e = WorkEntry.query.one()
        assert (t.status, t.work_entry_id) == ("done", e.id)
        assert (e.description, float(e.hours), e.status, e.family_id) == ("Hecke schneiden – zu zweit", 3.5, "pending", 1)
    # für Tätigkeiten-Verwaltung nicht mehr sichtbar, für Admin unter "Erledigte"
    assert "Hecke schneiden" not in worker.get("/admin/taetigkeiten").data.decode()
    assert worker.get(f"/admin/taetigkeiten/{tid}/bearbeiten").status_code == 404
    assert "Hecke schneiden" not in worker.get("/admin/taetigkeiten?erledigt=1").data.decode()
    assert "Hecke schneiden" in admin.get("/admin/taetigkeiten?erledigt=1").data.decode()
    assert "Hecke schneiden – zu zweit" in admin.get("/admin/freigaben").data.decode()
    assert "Zuletzt erledigt" in a.get("/app/taetigkeiten").data.decode()


def test_complete_validation(app):
    with app.app_context():
        db.session.add(Task(title="X"))
        db.session.commit()
        tid = Task.query.one().id
    a = fam_client(app, 1, "10.0.0.1")
    a.post(f"/app/taetigkeiten/{tid}/uebernehmen")
    for data, msg in [({"work_date": (date.today() + timedelta(days=5)).isoformat(), "hours": "2"}, "Zukunft"),
                      ({"work_date": date.today().isoformat(), "hours": "abc"}, "Ungültige"),
                      ({"work_date": date.today().isoformat(), "hours": "20"}, "zwischen 0 und 12")]:
        r = a.post(f"/app/taetigkeiten/{tid}/erledigt", data=data, follow_redirects=True)
        assert any(msg in f for f in flashes(r)), msg
    with app.app_context():
        assert db.session.get(Task, tid).status == "booked" and WorkEntry.query.count() == 0
    # andere Familie kann fremde Tätigkeit nicht abschließen
    b = fam_client(app, 2, "10.0.0.2")
    r = b.post(f"/app/taetigkeiten/{tid}/erledigt", data={"work_date": date.today().isoformat(), "hours": "1"},
               follow_redirects=True)
    assert any("nicht (mehr) von Ihnen" in f for f in flashes(r))


def test_release_by_family_and_by_worker(app, worker):
    with app.app_context():
        db.session.add(Task(title="Y"))
        db.session.commit()
        tid = Task.query.one().id
    a = fam_client(app, 1, "10.0.0.1")
    a.post(f"/app/taetigkeiten/{tid}/uebernehmen")
    a.post(f"/app/taetigkeiten/{tid}/zurueckgeben")
    with app.app_context():
        assert (db.session.get(Task, tid).status, db.session.get(Task, tid).family_id) == ("open", None)
    a.post(f"/app/taetigkeiten/{tid}/uebernehmen")
    worker.post(f"/admin/taetigkeiten/{tid}/freigeben")
    with app.app_context():
        assert db.session.get(Task, tid).status == "open"


def test_max_booked(app):
    app.config["TASK_MAX_BOOKED"] = 2
    with app.app_context():
        db.session.add_all([Task(title=f"T{i}") for i in range(3)])
        db.session.commit()
        ids = [t.id for t in Task.query.order_by(Task.id)]
    a = fam_client(app, 1, "10.0.0.1")
    a.post(f"/app/taetigkeiten/{ids[0]}/uebernehmen")
    a.post(f"/app/taetigkeiten/{ids[1]}/uebernehmen")
    r = a.post(f"/app/taetigkeiten/{ids[2]}/uebernehmen", follow_redirects=True)
    assert any("bereits 2 Tätigkeiten" in f for f in flashes(r))


def test_family_delete_reopens_booked_task(app, admin):
    with app.app_context():
        db.session.add(Task(title="Z", status="booked", family_id=1))
        db.session.commit()
    admin.post("/admin/familien/1/loeschen", data={"confirm": "Müller"})
    with app.app_context():
        t = Task.query.one()
        assert (t.status, t.family_id) == ("open", None)


def test_roles_management(app, admin):
    r = admin.post("/admin/benutzer", data={"action": "create", "username": "neu", "password": "neu-passwort-1",
                                            "role": "tasks"}, follow_redirects=True)
    assert any("nur Tätigkeiten verwalten" in f for f in flashes(r))
    with app.app_context():
        u = AdminUser.query.filter_by(username="neu").one()
        assert u.role == "tasks" and not u.is_full_admin
        uid = u.id
    admin.post("/admin/benutzer", data={"action": "role", "id": uid, "role": "admin"})
    with app.app_context():
        assert db.session.get(AdminUser, uid).is_full_admin
    with app.app_context():  # bestehende Konten ohne Rolleneintrag bleiben Voll-Admins
        assert AdminUser.query.filter_by(username="admin").one().is_full_admin


def test_family_tabs_and_datasheet(app, admin):
    with app.app_context():
        db.session.add(Task(title="Sichtbar"))
        db.session.add(Task(title="Erledigt X", status="done", family_id=1))
        db.session.commit()
    h = fam_client(app, 1, "10.0.0.1").get("/app/").data.decode()
    assert 'class="app-tabs"' in h and "Tätigkeiten" in h and '<span class="badge">1</span>' in h
    import io
    import pypdf
    pdf = admin.get("/admin/familien/1/daten.pdf").data
    text = "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    assert "Übernommene Tätigkeiten (1)" in text and "Erledigt X" in text


# ---------------------------------------------------------------- Direkt zuordnen, Aushang, Kennzahl

def test_assign_family_when_creating_and_editing(app, worker):
    r = new_task(worker, title="Zugeordnet", family_id="2")
    assert any("Familie Schmidt zugeordnet" in f for f in flashes(r))
    with app.app_context():
        t = Task.query.one()
        assert (t.status, t.family_id) == ("booked", 2) and t.booked_at
        tid = t.id
    h = fam_client(app, 2, "10.0.0.2").get("/app/taetigkeiten").data.decode()
    assert "Von Ihnen übernommen" in h and "Zugeordnet" in h
    assert "Zugeordnet" not in fam_client(app, 1, "10.0.0.1").get("/app/taetigkeiten").data.decode()
    worker.post(f"/admin/taetigkeiten/{tid}/bearbeiten", data={"title": "Zugeordnet", "family_id": "1"})
    with app.app_context():
        assert db.session.get(Task, tid).family_id == 1
    worker.post(f"/admin/taetigkeiten/{tid}/bearbeiten", data={"title": "Zugeordnet", "family_id": ""})
    with app.app_context():
        t = db.session.get(Task, tid)
        assert (t.status, t.family_id) == ("open", None)


def test_assign_family_of_other_kita_rejected(app, worker):
    with app.app_context():
        k2 = Kita(name="Regenbogen")
        db.session.add_all([k2, Family(name="Fremd", kita=k2)])
        db.session.commit()
    r = new_task(worker, title="X", kita_id="1", family_id="3")
    assert any("gehört nicht zur gewählten Kita" in f for f in flashes(r))
    with app.app_context():
        assert Task.query.count() == 0


def test_free_summary_on_dashboard_and_tasks_page(app, admin):
    with app.app_context():
        g = Tag(name="Garten", color="#43a047")
        db.session.add_all([Task(title="A", estimated_hours=2), Task(title="B", estimated_hours=1.5, tags=[g]),
                            Task(title="C"), Task(title="D", estimated_hours=5, status="booked", family_id=1),
                            Task(title="E", estimated_hours=9, status="done", family_id=1)])
        db.session.commit()
        gid = g.id
    h = admin.get("/admin/").data.decode()
    assert "3 · 3,5 h" in h and "Tätigkeiten / Stunden noch frei" in h and "(1 ohne Schätzung)" in h
    h = admin.get("/admin/taetigkeiten").data.decode()
    assert '<div class="v">3</div><div class="l">Tätigkeiten frei' in h and "3,5 h" in h
    # Gruppenfilter: Tätigkeiten ohne Gruppe + der Gruppe
    assert "3 · 3,5 h" in admin.get(f"/admin/?gruppe={gid}").data.decode()


def test_task_link_direct_and_after_login(app):
    with app.app_context():
        db.session.add(Task(title="Direkt"))
        db.session.commit()
        tid = Task.query.one().id
        tok = db.session.get(Family, 1).token
    a = fam_client(app, 1, "10.0.0.1")
    assert a.get(f"/app/taetigkeiten/{tid}").headers["Location"] == f"/app/taetigkeiten#t{tid}"
    # nicht angemeldet: Hinweis, Ziel wird gemerkt und nach dem Login angesprungen
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.9"
    r = c.get(f"/app/taetigkeiten/{tid}")
    assert r.status_code == 401 and "Bitte zuerst Ihren persönlichen QR-Code scannen" in r.data.decode()
    r = c.get(f"/app/login/{tok}")
    assert r.headers["Location"] == f"/app/taetigkeiten/{tid}"
    assert c.get("/app/login/" + tok).headers["Location"] == "/app/"  # Ziel nur einmal
    # bereits vergeben -> Hinweis
    b = fam_client(app, 2, "10.0.0.2")
    b.post(f"/app/taetigkeiten/{tid}/uebernehmen")
    r = a.get(f"/app/taetigkeiten/{tid}", follow_redirects=True)
    assert "nicht mehr verfügbar" in r.data.decode()


def test_poster_lists_open_tasks_with_qr(app, admin):
    import io
    import pypdf
    with app.app_context():
        g = Tag(name="Garten", color="#43a047")
        db.session.add_all([Task(title="Sandkasten auffüllen", estimated_hours=2, kita_id=1),
                            Task(title="Hecke schneiden", tags=[g]),
                            Task(title="Schon vergeben", status="booked", family_id=1)])
        db.session.commit()
    pdf = admin.get("/admin/aushang.pdf").data
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    text = " ".join(p.extract_text() for p in reader.pages).replace("\n", " ")  # Titel brechen in den Streifen um
    assert len(reader.pages) == 2 and "Offene Tätigkeiten" in text
    assert "Sandkasten auffüllen" in text and "Hecke schneiden" in text and "nur für:" in text and "Garten" in text
    assert "Schon vergeben" not in text and "Es sind noch 2 Tätigkeiten frei" in text
    assert "Müller" not in text  # keine Familiennamen
    pdf = admin.get("/admin/aushang.pdf?taetigkeiten=0").data
    assert len(pypdf.PdfReader(io.BytesIO(pdf)).pages) == 1
    pdf = admin.get("/admin/aushang.pdf?taetigkeiten=0&taetigkeiten=1").data  # Formular mit Häkchen
    assert len(pypdf.PdfReader(io.BytesIO(pdf)).pages) == 2


def test_admin_sets_password_of_other_user(app, admin, worker):
    with app.app_context():
        uid = AdminUser.query.filter_by(username="helfer").one().id
        me = AdminUser.query.filter_by(username="admin").one().id
    assert worker.get("/admin/taetigkeiten").status_code == 200
    r = admin.post("/admin/benutzer", data={"action": "set_password", "id": uid, "new_password": "kurz"}, follow_redirects=True)
    assert any("mind. 10 Zeichen" in f for f in flashes(r))
    r = admin.post("/admin/benutzer", data={"action": "set_password", "id": uid, "new_password": "ganz-neues-passwort"},
                   follow_redirects=True)
    assert any("Neues Passwort für helfer gesetzt" in f for f in flashes(r))
    assert worker.get("/admin/taetigkeiten").status_code == 302  # alte Sitzung ist abgemeldet
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.2.2.2"
    assert c.post("/admin/login", data={"username": "helfer", "password": "ganz-neues-passwort"}).status_code == 302
    # eigenes Passwort nicht über diesen Weg; Tätigkeiten-Benutzer darf gar nicht
    r = admin.post("/admin/benutzer", data={"action": "set_password", "id": me, "new_password": "x" * 12}, follow_redirects=True)
    assert any("eigene Passwort" in f for f in flashes(r))
    assert c.post("/admin/benutzer", data={"action": "set_password", "id": me, "new_password": "x" * 12}).status_code == 403
    assert "Passwort…" in admin.get("/admin/benutzer").data.decode()


def test_same_title_with_same_and_different_groups(app, worker):
    """Regression: gleiche Tätigkeit mehrfach anlegen – auch über die Vorlage mit geänderten Gruppen."""
    with app.app_context():
        db.session.add_all([Tag(name="A", color="#ff0000"), Tag(name="B", color="#00ff00")])
        db.session.commit()
        a, b = [t.id for t in Tag.query.order_by(Tag.name)]
    combos = [[a], [a], [b], [a, b], [], [b]]
    for tags in combos:
        r = worker.post("/admin/taetigkeiten/neu", data={"title": "Sandkasten", "tags": [str(i) for i in tags], "family_id": ""})
        assert r.status_code == 302
    with app.app_context():
        first = Task.query.order_by(Task.id).first().id
    # Vorlage öffnen: Gruppen der Vorlage sind vorausgewählt
    h = worker.get(f"/admin/taetigkeiten/neu?von={first}").data.decode()
    assert f'name="tags" value="{a}" checked' in h and f'name="tags" value="{b}" checked' not in h
    # mit Vorlage speichern und dabei Gruppen ändern (vorher 500)
    for tags in ([b], [], [a, b]):
        r = worker.post(f"/admin/taetigkeiten/neu?von={first}", data={"title": "Sandkasten", "tags": [str(i) for i in tags],
                                                                     "family_id": ""})
        assert r.status_code == 302
    r = worker.post(f"/admin/taetigkeiten/neu?von={first}", data={"title": "Sandkasten", "tags": [str(b)], "family_id": "1",
                                                                 "again": "1"})
    assert r.status_code == 302 and "von=" in r.headers["Location"]
    with app.app_context():
        got = [sorted(tg.name for tg in t.tags) for t in Task.query.order_by(Task.id)]
        assert got == [["A"], ["A"], ["B"], ["A", "B"], [], ["B"], ["B"], [], ["A", "B"], ["B"]]
        assert Task.query.order_by(Task.id.desc()).first().family_id == 1
    # Fehler im Formular: Auswahl bleibt erhalten, keine halbe Tätigkeit gespeichert
    r = worker.post(f"/admin/taetigkeiten/neu?von={first}", data={"title": "", "tags": [str(b)], "family_id": ""})
    assert r.status_code == 200 and f'name="tags" value="{b}" checked' in r.data.decode()
    with app.app_context():
        assert Task.query.count() == 10


def test_poster_task_group_colors(app, admin):
    """Gruppen der Tätigkeiten erscheinen im Aushang farbig (Chip + Streifen) und mit lesbarer Schrift."""
    import io
    import pypdf
    with app.app_context():
        g1, g2 = Tag(name="Garten", color="#43a047"), Tag(name="Beirat", color="#fdd835")
        db.session.add(Task(title="Mit Gruppen", tags=[g1, g2]))
        db.session.commit()
        assert g1.text_color == "#ffffff" and g2.text_color == "#000000"  # volle Hex-Form (ReportLab)
    pdf = admin.get("/admin/aushang.pdf").data
    page = pypdf.PdfReader(io.BytesIO(pdf)).pages[1]
    text = page.extract_text()
    assert "Garten" in text and "Beirat" in text and "nur für:" in text
    content = page.get_contents().get_data().decode("latin-1")
    # Füllfarben der Gruppen kommen im Seiteninhalt vor (RGB 0..1)
    assert ".262745 .627451 .278431 rg" in content  # #43a047
    assert ".992157 .847059 .207843 rg" in content  # #fdd835
    assert "1 1 1 rg" in content  # weiße Schrift auf dem grünen Chip


def test_copy_keeps_all_fields_including_due_date(app, worker):
    due = date.today() + timedelta(days=14)
    with app.app_context():
        g = Tag(name="Garten", color="#43a047")
        db.session.add(Task(title="Vorlage", description="Beschreibung", kita_id=1, estimated_hours=2.5,
                            due_date=due, tags=[g]))
        db.session.commit()
        tid, gid = Task.query.one().id, g.id
    h = worker.get(f"/admin/taetigkeiten/neu?von={tid}").data.decode()
    assert 'value="Vorlage"' in h and "Beschreibung" in h and 'value="2,5"' in h
    assert f'name="due_date" value="{due.isoformat()}"' in h
    assert f'name="tags" value="{gid}" checked' in h
    # "Speichern & ähnliche anlegen" führt zur Vorlage der gerade gespeicherten Tätigkeit – ebenfalls mit Datum
    r = worker.post("/admin/taetigkeiten/neu", data={"title": "Neu", "due_date": due.isoformat(), "family_id": "", "again": "1"})
    h = worker.get(r.headers["Location"]).data.decode()
    assert f'name="due_date" value="{due.isoformat()}"' in h


def test_admin_books_hours_for_booked_task(app, admin, worker):
    with app.app_context():
        db.session.add(Task(title="Hecke schneiden", estimated_hours=3, status="booked", family_id=2))
        db.session.add(Task(title="Noch offen"))
        db.session.commit()
        tid = Task.query.filter_by(title="Hecke schneiden").one().id
        open_id = Task.query.filter_by(title="Noch offen").one().id
    h = admin.get("/admin/taetigkeiten").data.decode()
    assert "⏱ buchen" in h and f'/admin/taetigkeiten/{tid}/buchen' in h and f'/admin/taetigkeiten/{open_id}/buchen' not in h
    assert "⏱ buchen" not in worker.get("/admin/taetigkeiten").data.decode()
    r = admin.post(f"/admin/taetigkeiten/{tid}/buchen", data={"work_date": date.today().isoformat(), "hours": "3,5",
                                                             "note": "mit Nachbarn"}, follow_redirects=True)
    assert any("3,5 h für Familie Schmidt gebucht" in f for f in flashes(r))
    with app.app_context():
        t = db.session.get(Task, tid)
        e = WorkEntry.query.one()
        assert (t.status, t.work_entry_id) == ("done", e.id)
        assert (e.family_id, float(e.hours), e.status, e.source, e.reviewed_by) == (2, 3.5, "approved", "admin", "admin")
        assert e.description == "Hecke schneiden – mit Nachbarn"
    # zweimal buchen oder offene Tätigkeit buchen geht nicht
    for x in (tid, open_id):
        r = admin.post(f"/admin/taetigkeiten/{x}/buchen", data={"work_date": date.today().isoformat(), "hours": "1"},
                       follow_redirects=True)
        assert any("Nur übernommene" in f for f in flashes(r))
    # ungültige Eingaben
    with app.app_context():
        db.session.add(Task(title="Z", status="booked", family_id=1))
        db.session.commit()
        zid = Task.query.filter_by(title="Z").one().id
    r = admin.post(f"/admin/taetigkeiten/{zid}/buchen", data={"work_date": date.today().isoformat(), "hours": "abc"},
                   follow_redirects=True)
    assert any("Ungültige" in f for f in flashes(r))
    with app.app_context():
        assert db.session.get(Task, zid).status == "booked" and WorkEntry.query.count() == 1
    # Rolle "nur Tätigkeiten" darf keine Stunden buchen
    assert worker.post(f"/admin/taetigkeiten/{zid}/buchen", data={"work_date": date.today().isoformat(),
                                                                 "hours": "1"}).status_code == 403



def test_task_qr_without_valid_login_shows_hint(app):
    """Tätigkeits-QR-Code mit ungültig gewordener Anmeldung: Hinweis, Ziel wird gemerkt."""
    with app.app_context():
        db.session.add(Task(title="Direkt"))
        db.session.commit()
        tid = Task.query.one().id
        f = db.session.get(Family, 1)
        f.regenerate_token()
        db.session.commit()
        new_tok = f.token
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.33"
    c.set_cookie("family_token", "B" * 43)  # alter, inzwischen ungültiger Zugang
    r = c.get(f"/app/taetigkeiten/{tid}")
    h = r.data.decode()
    assert r.status_code == 401 and "Bitte zuerst Ihren persönlichen QR-Code scannen" in h
    assert "bisheriger Zugang auf diesem Gerät ist nicht mehr gültig" in h
    assert c.get(f"/app/login/{new_tok}").headers["Location"] == f"/app/taetigkeiten/{tid}"
    # normale App-Seite ohne Anmeldung: kein Tätigkeits-Hinweis
    h = app.test_client().get("/app/").data.decode()
    assert "Bitte anmelden" in h and "persönlichen QR-Code scannen" not in h


def test_visible_from_hides_task_until_date(app, admin):
    import io
    from datetime import timedelta

    import pypdf

    from app.models import Family, Task, db
    from app.tasks import book, free_summary, open_tasks_for, open_tasks_for_poster
    from app.utils import FormError
    tomorrow = date.today() + timedelta(days=1)
    r = admin.post("/admin/taetigkeiten/neu", data={"title": "Laternen basteln", "visible_from": tomorrow.isoformat()})
    assert r.status_code == 302
    admin.post("/admin/taetigkeiten/neu", data={"title": "Sandkasten auffüllen"})
    with app.app_context():
        later = Task.query.filter_by(title="Laternen basteln").one()
        assert later.visible_from == tomorrow and later.scheduled
        fam = db.session.get(Family, 1)
        assert [t.title for t in open_tasks_for(fam)] == ["Sandkasten auffüllen"]
        assert [t.title for t in open_tasks_for_poster(1)] == ["Sandkasten auffüllen"]
        assert free_summary(1, published_only=True)["count"] == 1
        assert free_summary(1) == {**free_summary(1), "count": 2, "scheduled": 1}   # Verwaltung zählt alle
        try:
            book(later.id, fam, 5)
            raise AssertionError("noch nicht sichtbare Tätigkeit darf nicht übernommen werden")
        except FormError:
            pass
        tok, lid = fam.token, later.id
    h = admin.get("/admin/taetigkeiten").data.decode()
    assert f"sichtbar ab <b>{tomorrow.strftime('%d.%m.%Y')}</b>" in h and "davon 1 noch nicht sichtbar" in h
    text = " ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(admin.get("/admin/aushang.pdf").data)).pages)
    assert "Laternen" not in text and "Sandkasten" in text
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.9"
    c.get(f"/app/login/{tok}")
    assert "Laternen basteln" not in c.get("/app/taetigkeiten").data.decode()
    assert "Laternen basteln" not in c.get(f"/app/taetigkeiten/{lid}", follow_redirects=True).data.decode()
    # nach dem Datum sichtbar
    with app.app_context():
        db.session.get(Task, lid).visible_from = date.today()
        db.session.commit()
        assert len(open_tasks_for(db.session.get(Family, 1))) == 2
    # "sichtbar ab" nach "zu erledigen bis" wird abgelehnt
    r = admin.post("/admin/taetigkeiten/neu", data={"title": "X", "visible_from": tomorrow.isoformat(),
                                                    "due_date": date.today().isoformat()}, follow_redirects=True)
    assert "liegt nach dem Datum" in r.data.decode()
