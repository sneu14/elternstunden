# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Autovervollständigung der Tätigkeit beim Erfassen von Stunden."""
import re
from datetime import date

from app.models import Family, WorkEntry, db


def options(html):
    box = html[html.index('<datalist id="activity-suggestions">'):]
    return re.findall(r'<option value="([^"]*)">', box[:box.index("</datalist>")])


def seed(app):
    with app.app_context():
        add = lambda fid, d, **k: db.session.add(WorkEntry(family_id=fid, work_date=date.today(), hours=1,  # noqa: E731
                                                           description=d, status=k.get("status", "approved"),
                                                           source=k.get("source", "admin")))
        add(1, "Gartenaktion"), add(1, "Gartenaktion"), add(1, "Kuchen backen")
        add(2, "Elternabend <Protokoll>"), add(2, "Gartenaktion")
        add(2, "Doppelt", status="rejected")
        add(1, "Hausmeister (feste Tätigkeit, Oktober 2026)", source="auto")
        db.session.commit()


def test_admin_suggests_all_activities(app, admin):
    seed(app)
    opts = options(admin.get("/admin/eintraege/neu").data.decode())
    assert opts[0] == "Gartenaktion"                                   # häufigste zuerst
    assert set(opts) == {"Gartenaktion", "Kuchen backen", "Elternabend &lt;Protokoll&gt;"}  # escaped
    with app.app_context():
        eid = WorkEntry.query.first().id
    assert "Kuchen backen" in options(admin.get(f"/admin/eintraege/{eid}/bearbeiten").data.decode())


def test_family_app_suggests_only_own_activities(app):
    seed(app)
    with app.app_context():
        tok = db.session.get(Family, 1).token
    fam = app.test_client()
    fam.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.8"
    fam.get(f"/app/login/{tok}")
    assert options(fam.get("/app/").data.decode()) == ["Gartenaktion", "Kuchen backen"]
