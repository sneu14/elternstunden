# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Erstes Kita-Jahr der Anwendung: frühere Jahre werden nicht angezeigt."""
import io
import re

import pypdf

from app.calc import available_years, first_year, pending_closings, period_for, school_year_label
from app.models import Kita, WorkEntry, db


def cur(app):
    with app.app_context():
        return period_for(db.session.get(Kita, 1)).year


def test_fresh_install_shows_no_previous_year(app, admin):
    y = cur(app)
    with app.app_context():
        assert first_year() == y and available_years() == [y + 1, y] and pending_closings() == []
    prev = school_year_label(y - 1)
    for url in ("/admin/", "/admin/familien", "/admin/familien/1", "/admin/kitas"):
        h = re.sub(r'<select id="first_year".*?</select>', "", admin.get(url).data.decode(), flags=re.S)  # Auswahl selbst
        assert prev not in h, url
    pdf = admin.get("/admin/familien/1/daten.pdf").data
    text = " ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    assert school_year_label(y) in text and prev not in text


def test_older_entries_extend_range(app, admin):
    y = cur(app)
    with app.app_context():
        k = db.session.get(Kita, 1)
        old = period_for(k, start_year=y - 2).start
        db.session.add(WorkEntry(family_id=1, work_date=old, hours=1, description="Import", status="approved"))
        db.session.commit()
        assert first_year() == y - 2 and available_years() == [y + 1, y, y - 1, y - 2]
    assert school_year_label(y - 2) in admin.get("/admin/").data.decode()


def test_admin_can_change_first_year(app, admin):
    y = cur(app)
    admin.post("/admin/kitas/1/jahre", data={"first_year": y - 1})
    with app.app_context():
        assert first_year() == y - 1 and y - 1 in available_years()
    assert f'<option value="{y - 1}" selected>' in admin.get("/admin/kitas").data.decode()
    admin.post("/admin/kitas/1/jahre", data={"first_year": y})
    with app.app_context():
        assert first_year() == y
    r = admin.post("/admin/kitas/1/jahre", data={"first_year": y + 5}, follow_redirects=True)
    assert "Ungültiges erstes Kita-Jahr" in r.data.decode()


def test_first_year_is_frozen_at_install(app):
    """Das beim Start festgehaltene Jahr bleibt – im Folgejahr taucht das Startjahr also weiter auf."""
    from app.calc import stored_first_year
    with app.app_context():
        assert stored_first_year() == period_for(db.session.get(Kita, 1)).year
