# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
"""Übertrag von Mehrstunden ins nächste Kita-Jahr."""
from datetime import date

from app.calc import compute_status, freeze_all, freeze_carry, period_for, purge_year
from app.models import Family, FamilyYear, Kita, WorkEntry, db
from conftest import flashes


def cur_year(app):
    with app.app_context():
        return period_for(db.session.get(Kita, 1)).year


def add_hours(family_id, year, hours, month=10, status="approved"):
    # Kita-Jahr beginnt im September: Oktober des Startjahres liegt sicher darin
    db.session.add(WorkEntry(family_id=family_id, work_date=date(year, month, 5), hours=hours,
                             description="x", status=status))


def st(app, year, fid=1):
    with app.app_context():
        db.session.expire_all()
        return compute_status(db.session.get(Family, fid), start_year=year)


def test_surplus_carried_to_next_year(app):
    y = cur_year(app) - 2
    with app.app_context():
        add_hours(1, y, 30)          # Jahressoll 24 -> 6 h Überschuss
        add_hours(1, y + 1, 20)      # + 6 Übertrag = 26 -> 2 h Überschuss
        db.session.commit()
    s1, s2, s3 = st(app, y), st(app, y + 1), st(app, y + 2)
    assert (s1.carry_in, s1.carry_out) == (0, 6)
    assert (s2.carry_in, s2.carry_source, s2.total, s2.carry_out) == (6, "auto", 26, 2)
    assert s2.diff == 2 and s2.amount_to_date == 0
    with app.app_context():
        assert s2.status == "green"
    assert (s3.carry_in, s3.carry_source) == (2, "auto")


def test_deficit_is_not_carried(app):
    y = cur_year(app) - 2
    with app.app_context():
        add_hours(1, y, 10)
        db.session.commit()
    assert st(app, y + 1).carry_in == 0


def test_manual_carry_has_priority(app, admin):
    y = cur_year(app)
    r = admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": "7,5", "note": "aus Excel-Liste"},
                   follow_redirects=True)
    assert any("7.50 h (manuell)" in f for f in flashes(r))
    s = st(app, y)
    assert (s.carry_in, s.carry_source, s.total) == (7.5, "manual", 7.5)
    assert "aus Excel-Liste" in admin.get(f"/admin/familien/1?jahr={y}").data.decode()
    # zurücksetzen -> automatisch (keine Daten im Vorjahr -> 0)
    admin.post("/admin/familien/1/uebertrag", data={"year": y, "action": "reset"})
    s = st(app, y)
    assert (s.carry_in, s.carry_source) == (0, "none")
    with app.app_context():
        assert FamilyYear.query.count() == 0


def test_manual_start_carry_propagates(app):
    y = cur_year(app) - 1
    with app.app_context():
        db.session.add(FamilyYear(family_id=1, start_year=y, carry_in=10, carry_manual=True))
        add_hours(1, y, 20)  # 20 + 10 - 24 = 6
        db.session.commit()
    assert st(app, y + 1).carry_in == 6


def test_start_carry_when_creating_family(app, admin):
    y = cur_year(app)
    admin.post("/admin/familien/neu", data={"name": "Neu", "kita_id": "1", "active": "1", "start_carry": "3,5",
                                            "start_carry_year": str(y)})
    with app.app_context():
        f = Family.query.filter_by(name="Neu").one()
        fy = FamilyYear.query.filter_by(family_id=f.id).one()
        assert (float(fy.carry_in), fy.carry_manual, fy.start_year) == (3.5, True, y)
        fid = f.id
    assert st(app, y, fid).carry_in == 3.5


def test_invalid_carry_rejected(app, admin):
    y = cur_year(app)
    for v in ["abc", "-2", "5000"]:
        r = admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": v}, follow_redirects=True)
        assert any(("Ungültige" in f or "negativ" in f or "höchstens" in f) for f in flashes(r)), v
    assert admin.post("/admin/familien/1/uebertrag", data={"year": "1800", "carry": "1"}).status_code == 400


def test_freeze_makes_carry_independent_of_old_entries(app):
    y = cur_year(app) - 1
    with app.app_context():
        add_hours(1, y, 30)
        db.session.commit()
        assert freeze_all() >= 1  # Übertrag ins aktuelle Jahr festschreiben
    s = st(app, y + 1)
    assert (s.carry_in, s.carry_source) == (6, "stored")
    with app.app_context():
        WorkEntry.query.delete()
        db.session.commit()
    assert st(app, y + 1).carry_in == 6  # bleibt erhalten


def test_freeze_is_idempotent_and_keeps_manual(app):
    y = cur_year(app)
    with app.app_context():
        db.session.add(FamilyYear(family_id=1, start_year=y, carry_in=9, carry_manual=True))
        add_hours(2, y - 1, 30)
        db.session.commit()
        assert freeze_carry(db.session.get(Kita, 1), y) == 1   # nur Familie 2
        assert freeze_carry(db.session.get(Kita, 1), y) == 0   # schon gespeichert
    assert st(app, y, 1).carry_in == 9 and st(app, y, 2).carry_in == 6


def test_purge_old_year_keeps_totals(app, admin):
    y = cur_year(app) - 2
    with app.app_context():
        add_hours(1, y, 18)
        add_hours(1, y, 12, month=11)       # 30 h -> 6 h Übertrag
        add_hours(1, y, 3, status="rejected")
        add_hours(1, y + 1, 10)
        db.session.commit()
    before = [(s.done, s.carry_in, s.carry_out, s.amount_to_date) for s in (st(app, y), st(app, y + 1), st(app, y + 2))]
    h = admin.get(f"/admin/kitas/1/jahre/{y}/bereinigen").data.decode()
    assert "2 freigegebene Einträge" in h and "1 abgelehnte Einträge" in h
    r = admin.post(f"/admin/kitas/1/jahre/{y}/bereinigen", data={"confirm": "falsch"}, follow_redirects=True)
    assert any("Zur Bestätigung" in f for f in flashes(r))
    r = admin.post(f"/admin/kitas/1/jahre/{y}/bereinigen",
                   data={"confirm": f"{y}/{(y + 1) % 100:02d}"}, follow_redirects=True)
    assert any("3 Einträge aus dem Kita-Jahr" in f for f in flashes(r))
    after = [(s.done, s.carry_in, s.carry_out, s.amount_to_date) for s in (st(app, y), st(app, y + 1), st(app, y + 2))]
    assert after == before
    s = st(app, y)
    assert s.archived == 30 and s.done == 30
    with app.app_context():
        assert WorkEntry.query.filter(WorkEntry.work_date < date(y + 1, 9, 1)).count() == 0
        assert WorkEntry.query.count() == 1  # Folgejahr unberührt


def test_purge_current_year_refused(app, admin):
    y = cur_year(app)
    r = admin.get(f"/admin/kitas/1/jahre/{y}/bereinigen", follow_redirects=True)
    assert any("Nur abgeschlossene" in f for f in flashes(r))
    with app.app_context():
        import pytest
        with pytest.raises(ValueError):
            purge_year(db.session.get(Kita, 1), y)


def test_carry_shown_in_views(app, admin):
    y = cur_year(app)
    with app.app_context():
        add_hours(1, y - 1, 30)
        db.session.commit()
        tok = db.session.get(Family, 1).token
    assert "Überträge je Kita-Jahr" in admin.get("/admin/familien/1").data.decode()
    assert "+6" in admin.get("/admin/familien").data.decode()
    assert "Übertrag aus Vorjahr" in admin.get("/admin/").data.decode()
    csv = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig")
    assert "Übertrag aus Vorjahr" in csv.splitlines()[0] and ";6,00;" in csv
    fam = app.test_client()
    fam.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.5"
    fam.get(f"/app/login/{tok}")
    assert "6 h Übertrag" in fam.get("/app/").data.decode()
    from conftest import FakeSMTP
    admin.post("/admin/familien/1/mail")
    assert "Übertrag aus Vorjahr:     6 h" in FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    # Vorjahr: Mehrstunden werden übertragen
    fam_prev = admin.get(f"/admin/familien/1?jahr={y - 1}").data.decode()
    assert "6 h</b> Mehrstunden werden ins nächste Kita-Jahr übertragen" in fam_prev


def test_family_delete_removes_years(app, admin):
    with app.app_context():
        db.session.add(FamilyYear(family_id=1, start_year=2025, carry_in=1, carry_manual=True))
        db.session.commit()
    admin.post("/admin/familien/1/loeschen", data={"confirm": "Müller"})
    with app.app_context():
        assert FamilyYear.query.count() == 0
