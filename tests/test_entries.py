# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Übersicht aller Stunden mit Filtern und CSV-Export."""
from datetime import date, timedelta

from app.calc import period_for
from app.models import Family, Kita, Tag, WorkEntry, db


def seed(app):
    with app.app_context():
        p = period_for(db.session.get(Kita, 1))
        d = max(p.start, date.today() - timedelta(days=3))
        t = Tag(name="Igel", color="#336699")
        db.session.get(Family, 2).tags = [t]
        db.session.add_all([
            WorkEntry(family_id=1, work_date=d, hours=2, description="Garten", status="approved", source="admin"),
            WorkEntry(family_id=1, work_date=d, hours=1.5, description="Kuchen backen", person="Mama",
                      status="pending", source="family"),
            WorkEntry(family_id=2, work_date=d, hours=3, description="=HYPERLINK(\"x\")", status="rejected",
                      source="family", review_note="doppelt"),
            WorkEntry(family_id=2, work_date=p.start - timedelta(days=10), hours=9, description="Vorjahr",
                      status="approved", source="admin"),
        ])
        db.session.commit()
        return t.id


def test_overview_lists_current_year_with_sums(app, admin):
    seed(app)
    h = admin.get("/admin/stunden").data.decode()
    assert "Alle Stunden" in h and "Garten" in h and "Kuchen backen" in h and "Vorjahr" not in h
    assert '<div class="v">3</div><div class="l">Einträge</div>' in h
    assert "2 h</div><div class=\"l\">freigegeben (1)" in h and "1,5 h</div><div class=\"l\">offen (1)" in h
    assert 'href="/admin/stunden"' in admin.get("/admin/").data.decode()   # Menüpunkt


def test_filters(app, admin):
    tid = seed(app)
    assert "Garten" not in admin.get("/admin/stunden?status=pending").data.decode()
    h = admin.get("/admin/stunden?familie=1&herkunft=family").data.decode()
    assert "Kuchen backen" in h and "Garten" not in h
    h = admin.get(f"/admin/stunden?gruppe={tid}").data.decode()
    assert "HYPERLINK" in h and "Garten" not in h
    h = admin.get("/admin/stunden?q=mama").data.decode()
    assert "Kuchen backen" in h and "Garten" not in h
    assert "Keine Einträge" in admin.get("/admin/stunden?q=100%25").data.decode()   # % wird nicht als Platzhalter gewertet


def test_csv_export_uses_filters(app, admin):
    seed(app)
    r = admin.get("/admin/stunden/export.csv")
    assert r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"]
    rows = r.data.decode("utf-8-sig").strip().splitlines()
    assert rows[0].startswith("Datum;Familie;Gruppen;Stunden;Tätigkeit")
    assert len(rows) == 4
    assert any("\"'=HYPERLINK" in l and "abgelehnt" in l and "doppelt" in l for l in rows)   # Formel-Schutz
    assert any(";1,50;Kuchen backen;Mama;offen;Eltern-App;" in l for l in rows)
    rows = admin.get("/admin/stunden/export.csv?status=approved").data.decode("utf-8-sig").strip().splitlines()
    assert len(rows) == 2 and "Garten" in rows[1]


def test_paging(app, admin, monkeypatch):
    seed(app)
    import app.admin_entries as ae
    monkeypatch.setattr(ae, "PER_PAGE", 2)
    h = admin.get("/admin/stunden").data.decode()
    assert "Seite 1 von 2" in h and "seite=2" in h
    assert "Seite 2 von 2" in admin.get("/admin/stunden?seite=2").data.decode()
    # Export enthält trotzdem alle Einträge
    assert len(admin.get("/admin/stunden/export.csv").data.decode("utf-8-sig").strip().splitlines()) == 4


def test_requires_full_admin(app):
    c = app.test_client()
    assert c.get("/admin/stunden").status_code == 302
    assert c.get("/admin/stunden/export.csv").status_code == 302


def test_navigation_simplified(app, admin):
    nav = admin.get("/admin/").data.decode().split("</nav>")[0]
    assert 'href="/admin/stunden"' in nav
    assert 'href="/admin/eintraege/neu"' not in nav and 'href="/admin/import"' not in nav
    h = admin.get("/admin/stunden").data.decode()
    assert 'href="/admin/import"' in h and "/admin/eintraege/neu?back=" in h and "CSV-Export" in h
    # Unterseiten markieren "Stunden" als aktiv und führen zurück
    for url in ("/admin/import", "/admin/eintraege/neu"):
        h = admin.get(url).data.decode()
        assert 'href="/admin/stunden" class="active"' in h, url
