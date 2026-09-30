# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""PDF mit allen gespeicherten Daten einer Familie."""
import io
from datetime import date, timedelta

import pypdf

from app.calc import period_for
from app.models import Family, FamilyYear, Kita, MailLog, Tag, WorkEntry, db


def _text(data):
    return "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(data)).pages)


def test_datasheet_contains_all_data(app, admin):
    with app.app_context():
        f = db.session.get(Family, 1)
        y = period_for(f.kita).year
        f.parents, f.children, f.note = "Anna und Tom Müller", "Lina", "Interne Notiz XYZ"
        f.tags.append(Tag(name="Gartengruppe", color="#43a047"))
        db.session.add_all([
            WorkEntry(family_id=1, work_date=date(y - 1, 10, 5), hours=3, description="Hecke schneiden", person="Tom",
                      status="approved", source="admin", reviewed_by="admin"),
            WorkEntry(family_id=1, work_date=date.today() - timedelta(days=1), hours=1.5, description="Kuchen",
                      status="rejected", review_note="doppelt"),
            FamilyYear(family_id=1, start_year=y, carry_in=4.5, carry_manual=True, note="aus altem System"),
            MailLog(family_id=1, recipients="m@x.de", success=True, period_key="2026-09"),
        ])
        db.session.commit()
        token = f.token
    r = admin.get("/admin/familien/1/daten.pdf")
    assert r.status_code == 200 and r.mimetype == "application/pdf"
    t = _text(r.data)
    for s in ["Datenauskunft Familie Müller", "Anna und Tom Müller", "Lina", "m@x.de", "Sonnenschein", "Gartengruppe",
              "Interne Notiz XYZ", "24 h pro Kita-Jahr", "Hecke schneiden (Tom)", "Kuchen", "abgelehnt", "doppelt",
              "Verwaltung", "Eltern (App)", "aus altem System", "4,5", "2026-09", "gesendet",
              f"{y}/{(y + 1) % 100:02d}", f"{y - 1}/{y % 100:02d}", "Stundeneinträge (2)", "Seite 1"]:
        assert s in t, s
    assert token not in t  # Zugangscode wird nicht abgedruckt
    assert "Schmidt" not in t  # keine Daten anderer Familien


def test_datasheet_many_entries_multiple_pages(app, admin):
    with app.app_context():
        for i in range(120):
            db.session.add(WorkEntry(family_id=2, work_date=date.today() - timedelta(days=i % 300), hours=1,
                                     description=f"Tätigkeit Nummer {i} mit etwas längerer Beschreibung", status="approved"))
        db.session.commit()
    r = admin.get("/admin/familien/2/daten.pdf")
    reader = pypdf.PdfReader(io.BytesIO(r.data))
    assert len(reader.pages) >= 3 and "Stundeneinträge (120)" in _text(r.data)


def test_datasheet_empty_family_and_escaping(app, admin):
    with app.app_context():
        k = db.session.get(Kita, 1)
        db.session.add(Family(name="<b>Test & Co</b>", kita=k))
        db.session.commit()
        fid = Family.query.filter_by(name="<b>Test & Co</b>").one().id
    t = _text(admin.get(f"/admin/familien/{fid}/daten.pdf").data)
    assert "<b>Test & Co</b>" in t and "keine Einträge" in t


def test_datasheet_button_and_login(app, admin):
    assert "Daten als PDF" in admin.get("/admin/familien/1").data.decode()
    assert app.test_client().get("/admin/familien/1/daten.pdf").status_code == 302
    assert admin.get("/admin/familien/999/daten.pdf").status_code == 404
