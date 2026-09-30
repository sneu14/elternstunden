# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Ablehnen mit Grund: einzeln, gesammelt, Anzeige für Familien."""
from datetime import date

from app.models import Family, WorkEntry, db
from conftest import FakeSMTP, flashes


def _entries(app, n=2):
    with app.app_context():
        for i in range(n):
            db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=1 + i, description=f"Eintrag {i}", status="pending"))
        db.session.commit()
        return [e.id for e in WorkEntry.query.order_by(WorkEntry.id)]


def test_reject_single_with_reason_visible_everywhere(app, admin):
    eid = _entries(app, 1)[0]
    h = admin.get("/admin/freigaben").data.decode()
    assert "Grund der Ablehnung (optional)" in h and 'list="reject-reasons"' in h and "Doppelt eingetragen" in h
    r = admin.post(f"/admin/eintraege/{eid}/status", data={"action": "reject", "note": "Doppelt eingetragen"},
                   follow_redirects=True)
    assert any("abgelehnt – Grund: Doppelt eingetragen" in f for f in flashes(r))
    with app.app_context():
        e = db.session.get(WorkEntry, eid)
        assert (e.status, e.review_note) == ("rejected", "Doppelt eingetragen")
        tok = db.session.get(Family, 1).token
    assert "Grund: Doppelt eingetragen" in admin.get("/admin/freigaben").data.decode()   # zuletzt bearbeitet
    assert "Grund: Doppelt eingetragen" in admin.get("/admin/familien/1").data.decode()
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.7"
    c.get(f"/app/login/{tok}")
    assert "Grund der Ablehnung: Doppelt eingetragen" in c.get("/app/").data.decode()
    admin.post("/admin/familien/1/mail")
    m = FakeSMTP.sent[-1]
    assert "Grund der Ablehnung: Doppelt eingetragen" in m.get_body(("plain",)).get_content()
    assert "Grund der Ablehnung: Doppelt eingetragen" in m.get_body(("html",)).get_content()


def test_reject_bulk_with_reason(app, admin):
    ids = _entries(app, 2)
    assert 'placeholder="Grund für die Ablehnung (optional)"' in admin.get("/admin/freigaben").data.decode()
    r = admin.post("/admin/freigaben/sammel", data={"ids": [str(i) for i in ids], "action": "reject",
                                                     "note": "Bitte Datum prüfen"}, follow_redirects=True)
    assert any("2 Einträge abgelehnt – Grund: Bitte Datum prüfen" in f for f in flashes(r))
    with app.app_context():
        assert {e.review_note for e in WorkEntry.query} == {"Bitte Datum prüfen"}


def test_reason_is_optional_and_cleared_on_approve_or_reset(app, admin):
    eid = _entries(app, 1)[0]
    admin.post(f"/admin/eintraege/{eid}/status", data={"action": "reject"})
    with app.app_context():
        assert db.session.get(WorkEntry, eid).review_note is None
    admin.post(f"/admin/eintraege/{eid}/status", data={"action": "reset"})
    admin.post(f"/admin/eintraege/{eid}/status", data={"action": "reject", "note": "x" * 400})
    with app.app_context():
        assert len(db.session.get(WorkEntry, eid).review_note) == 255
    admin.post(f"/admin/eintraege/{eid}/status", data={"action": "reset"})
    with app.app_context():
        e = db.session.get(WorkEntry, eid)
        assert (e.status, e.review_note) == ("pending", None)
    admin.post(f"/admin/eintraege/{eid}/status", data={"action": "approve", "note": "ignoriert"})
    with app.app_context():
        assert db.session.get(WorkEntry, eid).review_note is None


def test_bulk_approve_ignores_reason(app, admin):
    ids = _entries(app, 2)
    admin.post("/admin/freigaben/sammel", data={"ids": [str(i) for i in ids], "action": "approve", "note": "egal"})
    with app.app_context():
        assert {(e.status, e.review_note) for e in WorkEntry.query} == {("approved", None)}


def test_family_view_reject_with_reason(app, admin):
    _entries(app, 1)
    h = admin.get("/admin/familien/1").data.decode()
    assert "Grund der Ablehnung (optional)" in h and 'id="reject-reasons"' in h


def test_approvals_without_kita_name(app, admin):
    _entries(app, 1)
    assert ">Sonnenschein</div>" not in admin.get("/admin/freigaben").data.decode()
