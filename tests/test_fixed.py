# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Feste Tätigkeiten: fester Stundensatz pro Monat, automatische Buchung am Monatsanfang."""
from datetime import date

from app.fixed import book_fixed
from app.models import Family, FixedAssignment, FixedBooking, FixedTask, WorkEntry, db
from conftest import flashes


def make(app, title="Hausmeister", hours=2, fam=1, start=date(2025, 9, 1), active=True):
    with app.app_context():
        t = FixedTask(title=title, hours_per_month=hours, active=active)
        db.session.add(t)
        db.session.flush()
        db.session.add(FixedAssignment(fixed_task_id=t.id, family_id=fam, start_month=start))
        db.session.commit()
        return t.id


def auto_entries(fam=1):
    return WorkEntry.query.filter_by(family_id=fam, source="auto").order_by(WorkEntry.work_date).all()


def test_books_each_month_once(app):
    make(app)
    with app.app_context():
        assert book_fixed(ref=date(2025, 9, 1)) == 1
        assert book_fixed(ref=date(2025, 9, 20)) == 0                # pro Monat nur einmal
        assert book_fixed(ref=date(2025, 10, 1)) == 1
        es = auto_entries()
        assert [(e.work_date, float(e.hours), e.status) for e in es] == [
            (date(2025, 9, 1), 2.0, "approved"), (date(2025, 10, 1), 2.0, "approved")]
        assert "Hausmeister (feste Tätigkeit, Oktober 2025)" == es[1].description
        # manuell gelöschter Monat wird nicht erneut gebucht
        db.session.delete(es[1])
        db.session.commit()
        assert book_fixed(ref=date(2025, 10, 2)) == 0


def test_catch_up_within_kita_year_only(app):
    make(app, start=date(2025, 5, 1))  # Startmonat im Vorjahr
    with app.app_context():
        assert book_fixed(ref=date(2025, 11, 3)) == 3                # Sep, Okt, Nov – nicht vor Beginn des Kita-Jahres
        assert [e.work_date.month for e in auto_entries()] == [9, 10, 11]


def test_skips_inactive_paused_and_non_members(app):
    make(app, fam=1, active=False)
    make(app, title="Wäsche", fam=2)
    with app.app_context():
        f2 = db.session.get(Family, 2)
        f2.exit_date = date(2025, 9, 30)
        db.session.commit()
        assert book_fixed(ref=date(2025, 10, 1)) == 1                # nur Sep für Familie 2, pausierte Tätigkeit nicht
        assert [e.work_date for e in auto_entries(2)] == [date(2025, 9, 1)]
        assert auto_entries(1) == []
        f2.active = False
        db.session.commit()


def test_admin_create_assign_books_immediately(app, admin):
    r = admin.post("/admin/feste-taetigkeiten/neu", data={"title": "Hausmeister", "hours_per_month": "1,5", "active": "1"})
    assert r.status_code == 302
    with app.app_context():
        t = FixedTask.query.one()
        assert float(t.hours_per_month) == 1.5
        tid = t.id
    month = date.today().strftime("%Y-%m")
    r = admin.post(f"/admin/feste-taetigkeiten/{tid}/zuordnen", data={"family_id": 1, "start_month": month},
                   follow_redirects=True)
    assert any("Müller zugeordnet" in f and "bereits gebucht" in f for f in flashes(r))
    with app.app_context():
        assert len(auto_entries()) == 1 and FixedBooking.query.count() == 1
    h = admin.get(f"/admin/feste-taetigkeiten/{tid}").data.decode()
    assert "Müller" in h and "Letzte Buchungen" in h
    assert "Hausmeister" in admin.get("/admin/familien/1").data.decode()
    assert "Hausmeister" in admin.get("/admin/feste-taetigkeiten").data.decode()
    # doppelte Zuordnung abgelehnt
    r = admin.post(f"/admin/feste-taetigkeiten/{tid}/zuordnen", data={"family_id": 1, "start_month": month},
                   follow_redirects=True)
    assert any("bereits zugeordnet" in f for f in flashes(r))
    # Zuordnung entfernen: gebuchte Stunden bleiben
    with app.app_context():
        aid = FixedAssignment.query.one().id
    admin.post(f"/admin/feste-taetigkeiten/{tid}/zuordnung/{aid}/entfernen")
    with app.app_context():
        assert FixedAssignment.query.count() == 0 and len(auto_entries()) == 1
    admin.post(f"/admin/feste-taetigkeiten/{tid}/loeschen")
    with app.app_context():
        assert FixedTask.query.count() == 0 and len(auto_entries()) == 1


def test_family_app_shows_fixed_tasks(app):
    make(app, start=date.today().replace(day=1))
    with app.app_context():
        tok = db.session.get(Family, 1).token
    fam = app.test_client()
    fam.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.7"
    fam.get(f"/app/login/{tok}")
    h = fam.get("/app/").data.decode()
    assert "Feste Tätigkeiten" in h and "Hausmeister" in h and "am Monatsanfang automatisch" in h


def test_family_delete_removes_assignments(app, admin):
    make(app)
    with app.app_context():
        book_fixed(ref=date(2025, 9, 1))
    admin.post("/admin/familien/1/loeschen", data={"confirm": "Müller"})
    with app.app_context():
        assert FixedAssignment.query.count() == 0 and FixedBooking.query.count() == 0
        assert FixedTask.query.count() == 1


def test_fixed_pages_require_full_admin(app):
    c = app.test_client()
    assert c.get("/admin/feste-taetigkeiten").status_code in (302, 401, 403)


def test_datasheet_lists_fixed_tasks(app, admin):
    import io

    import pypdf
    make(app)
    with app.app_context():
        book_fixed(ref=date(2025, 9, 1))
    pdf = admin.get("/admin/familien/1/daten.pdf").data
    text = " ".join(" ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages).split())
    assert "6. Feste Tätigkeiten (1)" in text and "Hausmeister" in text and "September 2025" in text


def test_entry_form_shows_fixed_tasks_and_auto_bookings(app, admin):
    from datetime import date

    from app.models import Family, FixedAssignment, FixedTask, WorkEntry, db
    with app.app_context():
        t = FixedTask(title="Hausmeisterdienst", hours_per_month=1.5, active=True)
        db.session.add(t)
        db.session.flush()
        db.session.add(FixedAssignment(fixed_task_id=t.id, family_id=1, start_month=date.today().replace(day=1)))
        for i in range(12):
            db.session.add(WorkEntry(family_id=1, work_date=date(2026, 1, 1 + i), hours=1.5, source="auto",
                                     description=f"Hausmeisterdienst <b>{i}</b>", status="approved"))
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=3, source="admin", description="Garten",
                                 status="approved"))
        db.session.commit()
    h = admin.get("/admin/eintraege/neu").data.decode()
    assert 'id="family-fixed"' in h and "entry-form.js" in h and "/admin/familien/0/feste.json" in h
    d = admin.get("/admin/familien/1/feste.json").get_json()
    assert [f["title"] for f in d["fixed"]] == ["Hausmeisterdienst"] and d["fixed"][0]["hours"] == "1,5"
    assert len(d["auto"]) == 5 and d["auto"][0]["date"] == "12.01.2026"         # neueste zuerst, nur automatische
    assert all("Garten" not in a["text"] for a in d["auto"])
    assert [o["text"] for o in d["other"]] == ["Garten"] and d["other"][0]["status_label"] == "freigegeben"
    d = admin.get("/admin/familien/2/feste.json").get_json()
    assert d["fixed"] == [] and d["auto"] == [] and d["other"] == []
    assert admin.get("/admin/familien/999/feste.json").status_code == 404
    c = app.test_client()
    assert c.get("/admin/familien/1/feste.json").status_code == 302              # nur angemeldet


def test_entry_form_other_entries_limited_to_five(app, admin):
    from datetime import date

    from app.models import WorkEntry, db
    with app.app_context():
        for i in range(7):
            db.session.add(WorkEntry(family_id=1, work_date=date(2026, 2, 1 + i), hours=1, source="family",
                                     description=f"Eintrag {i}", status="pending" if i == 6 else "approved"))
        db.session.commit()
    d = admin.get("/admin/familien/1/feste.json").get_json()
    assert [o["text"] for o in d["other"]] == [f"Eintrag {i}" for i in (6, 5, 4, 3, 2)]
    assert d["other"][0]["status"] == "pending" and d["other"][0]["status_label"] == "offen"
