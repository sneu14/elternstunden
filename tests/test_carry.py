# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Übertrag von Mehrstunden, Jahresabschluss und Bereinigen alter Kita-Jahre."""
from datetime import date

import pytest

from app.calc import close_year, closing_for, compute_status, pending_closings, period_for, purge_allowed, purge_year
from app.models import Family, FamilyYear, Kita, KitaClosing, WorkEntry, db
from conftest import flashes


def cur_year(app):
    with app.app_context():
        return period_for(db.session.get(Kita, 1)).year


def label(y):
    return f"{y}/{(y + 1) % 100:02d}"


def add_hours(family_id, year, hours, month=10, status="approved"):
    # Kita-Jahr beginnt im September: Oktober des Startjahres liegt sicher darin
    db.session.add(WorkEntry(family_id=family_id, work_date=date(year, month, 5), hours=hours,
                             description="x", status=status))


def st(app, year, fid=1):
    with app.app_context():
        db.session.expire_all()
        return compute_status(db.session.get(Family, fid), start_year=year)


def close(app, year):
    with app.app_context():
        return close_year(db.session.get(Kita, 1), year, "test")


def test_no_carry_without_closing(app):
    y = cur_year(app) - 1
    with app.app_context():
        add_hours(1, y, 30)  # Jahressoll 24 -> 6 h Mehrstunden
        db.session.commit()
    assert st(app, y).carry_out == 6
    s = st(app, y + 1)
    assert (s.carry_in, s.carry_source) == (0, "none")  # erst nach dem Jahresabschluss


def test_closing_creates_carry_and_chain(app):
    y = cur_year(app) - 2
    with app.app_context():
        add_hours(1, y, 30)       # 6 h Mehrstunden
        add_hours(1, y + 1, 20)   # 20 + 6 = 26 -> 2 h Mehrstunden
        db.session.commit()
    assert close(app, y) == (1, 6)
    s2 = st(app, y + 1)
    assert (s2.carry_in, s2.carry_source, s2.total, s2.carry_out) == (6, "closing", 26, 2)
    assert s2.diff == 2 and s2.amount_to_date == 0
    assert st(app, y + 2).carry_in == 0  # Folgejahr noch nicht abgeschlossen
    close(app, y + 1)
    assert st(app, y + 2).carry_in == 2


def test_reclose_after_correction(app, admin):
    y = cur_year(app) - 1
    with app.app_context():
        add_hours(1, y, 30)
        db.session.commit()
    close(app, y)
    assert st(app, y + 1).carry_in == 6
    with app.app_context():  # Korrektur: 4 h waren zu viel
        e = WorkEntry.query.one()
        e.hours = 26
        db.session.commit()
    assert st(app, y + 1).carry_in == 6  # gespeicherter Wert bleibt bis zum erneuten Abschluss
    r = admin.post(f"/admin/kitas/1/jahre/{y}/abschluss", follow_redirects=True)
    assert any("1 Familien übertragen zusammen 2 h" in f for f in flashes(r))
    assert st(app, y + 1).carry_in == 2
    with app.app_context():  # jetzt gar keine Mehrstunden mehr -> Übertrag entfällt
        WorkEntry.query.one().hours = 20
        db.session.commit()
    close(app, y)
    assert st(app, y + 1).carry_in == 0
    with app.app_context():
        assert FamilyYear.query.count() == 0 and KitaClosing.query.count() == 1


def test_deficit_is_not_carried(app):
    y = cur_year(app) - 1
    with app.app_context():
        add_hours(1, y, 10)
        db.session.commit()
    assert close(app, y) == (0, 0)
    assert st(app, y + 1).carry_in == 0


def test_closing_keeps_manual_carry(app):
    y = cur_year(app) - 1
    with app.app_context():
        db.session.add(FamilyYear(family_id=1, start_year=y + 1, carry_in=9, carry_manual=True))
        add_hours(1, y, 30)
        add_hours(2, y, 30)
        db.session.commit()
    assert close(app, y) == (1, 6)  # nur Familie 2
    assert st(app, y + 1, 1).carry_in == 9 and st(app, y + 1, 2).carry_in == 6


def test_closing_running_year_refused(app, admin):
    y = cur_year(app)
    r = admin.get(f"/admin/kitas/1/jahre/{y}/abschluss", follow_redirects=True)
    assert any("läuft noch" in f for f in flashes(r))
    with app.app_context(), pytest.raises(ValueError):
        close_year(db.session.get(Kita, 1), y)


def test_closing_preview_page(app, admin):
    y = cur_year(app) - 1
    with app.app_context():
        add_hours(1, y, 30)
        add_hours(2, y, 1, status="pending")
        db.session.commit()
    h = admin.get(f"/admin/kitas/1/jahre/{y}/abschluss").data.decode()
    assert "Vorschau: Überträge ins Kita-Jahr" in h and "Müller" in h and "wird gebucht" in h
    assert "1 Einträge aus diesem Kita-Jahr warten noch auf Freigabe" in h
    with app.app_context():
        assert FamilyYear.query.count() == 0  # Vorschau bucht nichts


def test_pending_closing_hint(app, admin):
    y = cur_year(app) - 1
    with app.app_context():
        assert pending_closings() == []   # Anwendung startet im laufenden Kita-Jahr: kein Vorjahr offen
        from app.calc import set_first_year
        set_first_year(y)                 # Vorjahr gehört dazu (z.B. Stunden von dort importiert)
        assert [p.year for _, p in pending_closings()] == [y]
    assert f"Jahresabschluss {label(y)}</b> für Sonnenschein steht noch aus" in admin.get("/admin/").data.decode()
    close(app, y)
    with app.app_context():
        assert pending_closings() == []
    assert "steht noch aus" not in admin.get("/admin/").data.decode()
    assert "abgeschlossen" in admin.get("/admin/kitas").data.decode()


def test_manual_carry_and_reset(app, admin):
    y = cur_year(app)
    r = admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": "7,5", "note": "aus Excel-Liste"},
                   follow_redirects=True)
    assert any("7,5 h (manuell)" in f for f in flashes(r))
    s = st(app, y)
    assert (s.carry_in, s.carry_source, s.total) == (7.5, "manual", 7.5)
    assert "aus Excel-Liste" in admin.get(f"/admin/familien/1?jahr={y}").data.decode()
    admin.post("/admin/familien/1/uebertrag", data={"year": y, "action": "reset"})
    assert (st(app, y).carry_in, st(app, y).carry_source) == (0, "none")
    with app.app_context():
        assert FamilyYear.query.count() == 0


def test_reset_restores_closing_value(app, admin):
    y = cur_year(app) - 1
    with app.app_context():
        add_hours(1, y, 30)
        db.session.commit()
    close(app, y)
    admin.post("/admin/familien/1/uebertrag", data={"year": y + 1, "carry": "1"})
    assert st(app, y + 1).carry_in == 1
    r = admin.post("/admin/familien/1/uebertrag", data={"year": y + 1, "action": "reset"}, follow_redirects=True)
    assert any("es gilt wieder der Jahresabschluss (6 h)" in f for f in flashes(r))
    assert (st(app, y + 1).carry_in, st(app, y + 1).carry_source) == (6, "closing")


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
    for v in ["abc", "-5000", "5000"]:
        r = admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": v}, follow_redirects=True)
        assert any(("Ungültige" in f or "negativ" in f or "höchstens" in f) for f in flashes(r)), v
    assert admin.post("/admin/familien/1/uebertrag", data={"year": "1800", "carry": "1"}).status_code == 400


def test_purge_keeps_current_and_previous_year(app, admin):
    cy = cur_year(app)
    with app.app_context():
        k = db.session.get(Kita, 1)
        for y in (cy - 1, cy - 2):
            db.session.add(KitaClosing(kita_id=1, start_year=y))
        db.session.commit()
        assert "aktuellen und des vorherigen" in purge_allowed(k, cy)
        assert "aktuellen und des vorherigen" in purge_allowed(k, cy - 1)
        assert purge_allowed(k, cy - 2) is None
        assert "Jahresabschluss" in purge_allowed(k, cy - 3)  # noch nicht abgeschlossen
    r = admin.get(f"/admin/kitas/1/jahre/{cy - 1}/bereinigen", follow_redirects=True)
    assert any("aufbewahrt" in f for f in flashes(r))


def test_purge_old_year_keeps_totals(app, admin):
    y = cur_year(app) - 2
    with app.app_context():
        add_hours(1, y, 18)
        add_hours(1, y, 12, month=11)       # 30 h -> 6 h Übertrag
        add_hours(1, y, 3, status="rejected")
        add_hours(1, y + 1, 10)
        db.session.commit()
    close(app, y)
    before = [(s.done, s.carry_in, s.carry_out, s.amount_to_date) for s in (st(app, y), st(app, y + 1))]
    h = admin.get(f"/admin/kitas/1/jahre/{y}/bereinigen").data.decode()
    assert "2 freigegebene Einträge" in h and "1 abgelehnte Einträge" in h
    r = admin.post(f"/admin/kitas/1/jahre/{y}/bereinigen", data={"confirm": "falsch"}, follow_redirects=True)
    assert any("Zur Bestätigung" in f for f in flashes(r))
    r = admin.post(f"/admin/kitas/1/jahre/{y}/bereinigen", data={"confirm": label(y)}, follow_redirects=True)
    assert any("3 Einträge aus dem Kita-Jahr" in f for f in flashes(r))
    after = [(s.done, s.carry_in, s.carry_out, s.amount_to_date) for s in (st(app, y), st(app, y + 1))]
    assert after == before
    assert st(app, y).archived == 30
    with app.app_context():
        assert WorkEntry.query.count() == 1  # Vorjahr (y + 1) bleibt erhalten
        # erneuter Jahresabschluss nach dem Bereinigen verwendet die archivierte Summe
        assert close_year(db.session.get(Kita, 1), y, "test") == (1, 6)
        with pytest.raises(ValueError):
            purge_year(db.session.get(Kita, 1), y + 1)


def test_carry_shown_in_views(app, admin):
    y = cur_year(app)
    with app.app_context():
        add_hours(1, y - 1, 30)
        db.session.commit()
        tok = db.session.get(Family, 1).token
    close(app, y - 1)
    assert "Überträge je Kita-Jahr" in admin.get("/admin/familien/1").data.decode()
    assert "+6" in admin.get("/admin/familien").data.decode()
    assert "Übertrag aus dem Vorjahr" in admin.get("/admin/").data.decode()
    csv = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig")
    assert "Übertrag aus Vorjahr" in csv.splitlines()[0] and ";6,00;" in csv
    fam = app.test_client()
    fam.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.5"
    fam.get(f"/app/login/{tok}")
    assert "6 h Übertrag" in fam.get("/app/").data.decode()
    from conftest import FakeSMTP
    admin.post("/admin/familien/1/mail")
    assert "Übertrag aus Vorjahr:     6 h" in FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    prev = admin.get(f"/admin/familien/1?jahr={y - 1}").data.decode()
    assert "6 h</b> Mehrstunden werden beim Jahresabschluss ins nächste Kita-Jahr übertragen" in prev


def test_family_delete_removes_years(app, admin):
    with app.app_context():
        db.session.add(FamilyYear(family_id=1, start_year=2025, carry_in=1, carry_manual=True))
        db.session.commit()
    admin.post("/admin/familien/1/loeschen", data={"confirm": "Müller"})
    with app.app_context():
        assert FamilyYear.query.count() == 0
        assert closing_for(1, 2025) is None


def _carry_cells(admin, fid=1):
    import re
    h = admin.get(f"/admin/familien/{fid}").data.decode()
    sec = h[h.index("Überträge je Kita-Jahr"):]  # letzter Bereich der Familienansicht
    sec = sec[:sec.index("</table>")]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", sec, re.S)[1:]
    return {re.sub(r"<[^>]+>|\s+", " ", re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)[0]).strip():
            re.sub(r"<[^>]+>|\s+", " ", re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)[2]).strip() for r in rows}


def test_no_misleading_closing_hint(app, admin):
    # Vorjahr abgeschlossen, ohne Mehrstunden: nirgends darf "steht noch aus" erscheinen
    y = cur_year(app)
    close(app, y - 1)
    cells = _carry_cells(admin)
    assert not any("steht noch aus" in v or "ausstehend" in v for v in cells.values()), cells


def test_closing_hint_only_for_real_surplus(app, admin):
    y = cur_year(app)
    with app.app_context():
        add_hours(1, y - 1, 30)  # 6 h Mehrstunden im Vorjahr
        db.session.commit()
    cells = _carry_cells(admin)
    assert "6 h Mehrstunden aus" in cells[label(y)] and "steht noch aus" in cells[label(y)]
    close(app, y - 1)
    cells = _carry_cells(admin)
    assert cells[label(y)] == "aus Jahresabschluss"
    assert not any("steht noch aus" in v for v in cells.values())


# ---- Rückstand bis zu einer Grenze übertragen

def set_limit(app, hours, rate=10):
    from app.models import KitaYear
    with app.app_context():
        k = db.session.get(Kita, 1)
        k.max_carry_deficit = hours
        if not KitaYear.query.count():
            db.session.add(KitaYear(kita_id=1, start_year=2000, hourly_rate=rate))
        db.session.commit()


def test_deficit_carried_up_to_limit(app, admin):
    y = cur_year(app) - 1
    set_limit(app, 5)
    with app.app_context():
        add_hours(1, y, 20)       # 4 h Rückstand -> komplett übertragen
        add_hours(2, y, 14)       # 10 h Rückstand -> 5 h übertragen, 5 h abgerechnet
        db.session.commit()
    # vor dem Abschluss: übertragbarer Rückstand (bis zur Grenze) wird schon vom Betrag abgezogen
    assert st(app, y, 1).amount_to_date == 0 and st(app, y, 2).amount_to_date == 50
    assert not st(app, y, 2).deficit_carry_booked
    set_limit(app, 8)
    assert st(app, y, 2).amount_to_date == 20
    set_limit(app, 5)
    assert (st(app, y, 1).carry_result, st(app, y, 2).carry_result) == (-4, -5)
    r = admin.post(f"/admin/kitas/1/jahre/{y}/abschluss", follow_redirects=True)
    assert any("2 Familien übernehmen zusammen 9 h Rückstand" in f for f in flashes(r))
    a, b = st(app, y + 1, 1), st(app, y + 1, 2)
    assert (a.carry_in, a.carry_source, b.carry_in) == (-4, "closing", -5)
    assert a.net_yearly_target == 28 and a.total == -4
    # Vorjahr: Betrag gekürzt um den gespeicherten Übertrag
    assert st(app, y, 1).amount_to_date == 0 and st(app, y, 2).amount_to_date == 50
    # Grenze später geändert: gespeicherter Übertrag zählt, bis erneut abgeschlossen wird
    set_limit(app, 2)
    assert st(app, y, 2).amount_to_date == 50
    close(app, y)
    assert st(app, y + 1, 2).carry_in == -2 and st(app, y, 2).amount_to_date == 80


def test_no_deficit_carry_without_limit(app):
    y = cur_year(app) - 1
    set_limit(app, None)
    with app.app_context():
        add_hours(1, y, 20)
        db.session.commit()
    assert close(app, y) == (0, 0) and st(app, y + 1).carry_in == 0
    assert st(app, y).amount_to_date == 40


def test_manual_negative_carry(app, admin):
    y = cur_year(app)
    set_limit(app, 2)
    # von Hand auch über die Grenze der Kita hinaus (und ohne Grenze) möglich
    admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": "-8"})
    assert st(app, y).carry_in == -8
    r = admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": "-1001"}, follow_redirects=True)
    assert any("höchstens 1000" in f for f in flashes(r))
    admin.post("/admin/familien/1/uebertrag", data={"year": y, "carry": "-3,5"})
    s = st(app, y)
    assert (s.carry_in, s.carry_source) == (-3.5, "manual")
    assert "-3,5" in admin.get("/admin/familien").data.decode()
    with app.app_context():
        tok = db.session.get(Family, 1).token
    fam = app.test_client()
    fam.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.31"
    fam.get(f"/app/login/{tok}")
    assert "3,5 h Rückstand" in fam.get("/app/").data.decode()
    # Vorjahr: manueller Rückstand im Folgejahr kürzt dessen Betrag
    with app.app_context():
        add_hours(1, y - 1, 20)
        db.session.commit()
    assert st(app, y - 1).deficit_carry == 3.5 and st(app, y - 1).amount_to_date == 5


def test_kita_form_saves_limit(app, admin):
    with app.app_context():
        k = db.session.get(Kita, 1)
        data = {"name": k.name, "yearly_hours": "24", "year_start_month": "9", "entry_days_back": "21",
                "max_carry_deficit": "4,5"}
    admin.post("/admin/kitas", data=data)
    with app.app_context():
        assert db.session.get(Kita, 1).carry_limit == 4.5
    assert 'value="4,5"' in admin.get("/admin/kitas").data.decode()
    admin.post("/admin/kitas", data={**data, "max_carry_deficit": "0"})
    with app.app_context():
        assert db.session.get(Kita, 1).max_carry_deficit is None


def test_no_deficit_carry_for_leaving_family(app, admin):
    y = cur_year(app) - 1
    set_limit(app, 5)
    with app.app_context():
        add_hours(1, y, 20)
        add_hours(2, y, 20)
        p = period_for(db.session.get(Kita, 1), start_year=y)
        db.session.get(Family, 1).exit_date = p.last_day     # scheidet zum Ende des Kita-Jahres aus
        db.session.get(Family, 2).active = False             # inaktiv
        db.session.commit()
    a, b = st(app, y, 1), st(app, y, 2)
    assert not a.stays_next_year and a.carry_result == 0 and a.amount_to_date == 40
    assert b.carry_result == 0 and b.amount_to_date == 40
    close(app, y)
    assert st(app, y + 1, 1).carry_in == 0 and st(app, y + 1, 2).carry_in == 0
    # von Hand: nicht für ein Kita-Jahr, in dem die Familie nicht mehr dabei ist
    r = admin.post("/admin/familien/1/uebertrag", data={"year": y + 1, "carry": "-3"}, follow_redirects=True)
    assert any("nicht (mehr) dabei" in f for f in flashes(r))
    assert st(app, y + 1, 1).carry_in == 0
    # Austritt erst im Folgejahr: Rückstand wird übertragen
    with app.app_context():
        db.session.get(Family, 1).exit_date = p.end + __import__("datetime").timedelta(days=30)
        db.session.commit()
    assert st(app, y, 1).carry_result == -4


def test_running_year_amount_minus_carryable_deficit(app, admin):
    """Laufendes Jahr: übertragbarer Rückstand wird überall abgezogen – nicht bei Familien, die ausscheiden."""
    from conftest import FakeSMTP
    y = cur_year(app)
    set_limit(app, 5)
    with app.app_context():
        from app.models import KitaYear, Setting
        db.session.add(KitaYear(kita_id=1, start_year=y, hourly_rate=10))
        db.session.merge(Setting(key="AMOUNT_FROM", value="0"))                # Betrag für Eltern von Beginn an
        for fid in (1, 2):
            db.session.get(Family, fid).hours_override = 2000         # sicher mehr als 5 h Rückstand
        p = period_for(db.session.get(Kita, 1), start_year=y)
        db.session.get(Family, 2).exit_date = p.last_day              # scheidet zum Ende des Kita-Jahres aus
        db.session.commit()
    a, b = st(app, y, 1), st(app, y, 2)
    assert a.missing_to_date > 5 and a.deficit_carry == 5 and not a.deficit_carry_booked
    assert a.amount_to_date == round((a.missing_to_date - 5) * 10, 2)
    assert b.deficit_carry == 0 and b.amount_to_date == round(b.missing_to_date * 10, 2)
    admin.post("/admin/familien/1/mail")
    text = FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    assert "ohne 5 h, die ins nächste Kita-Jahr übertragen werden können" in text
    assert "übertragen werden kann" in admin.get("/admin/familien/1").data.decode()
