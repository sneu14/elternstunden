# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Benutzer mit eingeschränkter Rolle und zugeordneten Gruppen: Stunden dieser Familien sehen und freigeben."""
from datetime import date

import pytest

from app.models import AdminUser, Family, Tag, WorkEntry, db
from conftest import flashes


@pytest.fixture
def setup(app):
    """Müller in Gruppe Igel, Schmidt in Gruppe Bären; je ein offener Eintrag."""
    with app.app_context():
        igel, baer = Tag(name="Igel", color="#336699"), Tag(name="Bären", color="#993366")
        db.session.get(Family, 1).tags = [igel]
        db.session.get(Family, 2).tags = [baer]
        db.session.add_all([
            WorkEntry(family_id=1, work_date=date.today(), hours=2, description="Igel-Garten", status="pending"),
            WorkEntry(family_id=2, work_date=date.today(), hours=3, description="Bären-Kuchen", status="pending"),
        ])
        u = AdminUser(username="gruppe")
        u.set_password("gruppen-passwort")
        u.role = "tasks"
        db.session.add(u)
        db.session.commit()
        return {"igel": igel.id, "baer": baer.id, "uid": u.id,
                "e_igel": WorkEntry.query.filter_by(family_id=1).one().id,
                "e_baer": WorkEntry.query.filter_by(family_id=2).one().id}


def login(app, ip="10.2.2.2"):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    c.post("/admin/login", data={"username": "gruppe", "password": "gruppen-passwort"})
    return c


def test_admin_assigns_groups(app, admin, setup):
    h = admin.get("/admin/benutzer").data.decode()
    assert 'name="tags"' in h and "Igel" in h
    r = admin.post("/admin/benutzer", data={"action": "tags", "id": setup["uid"], "tags": [setup["igel"]]},
                   follow_redirects=True)
    assert any("Gruppen von gruppe: Igel" in f for f in flashes(r))
    with app.app_context():
        assert [t.name for t in db.session.get(AdminUser, setup["uid"]).tags] == ["Igel"]
    # Neuer Benutzer gleich mit Gruppen
    admin.post("/admin/benutzer", data={"action": "create", "username": "neu", "password": "x" * 12, "role": "tasks",
                                        "tags": [setup["igel"], setup["baer"]]})
    with app.app_context():
        assert len(AdminUser.query.filter_by(username="neu").one().tags) == 2


def test_without_groups_no_access(app, setup):
    c = login(app)
    assert c.get("/admin/freigaben").status_code == 403
    assert c.get("/admin/stunden").status_code == 403
    assert "/admin/freigaben" not in c.get("/admin/taetigkeiten").data.decode()


def test_sees_and_approves_only_own_groups(app, admin, setup):
    admin.post("/admin/benutzer", data={"action": "tags", "id": setup["uid"], "tags": [setup["igel"]]})
    c = login(app)
    nav = c.get("/admin/taetigkeiten").data.decode()
    assert 'href="/admin/freigaben"' in nav and 'href="/admin/stunden"' in nav and 'class="badge">1<' in nav
    h = c.get("/admin/freigaben").data.decode()
    assert "Igel-Garten" in h and "Bären-Kuchen" not in h
    assert "/admin/familien/1" not in h and "bearbeiten" not in h          # keine Familienansicht, kein Bearbeiten
    h = c.get("/admin/stunden").data.decode()
    assert "Igel-Garten" in h and "Bären-Kuchen" not in h and "Schmidt" not in h
    assert "Bären" not in c.get(f"/admin/stunden?gruppe={setup['baer']}").data.decode().split("<table")[1]
    assert "CSV-Export" not in h
    assert c.get("/admin/stunden/export.csv").status_code == 403      # Export nur für die Administration
    # fremde Gruppe: verboten
    assert c.post(f"/admin/eintraege/{setup['e_baer']}/status", data={"action": "approve"}).status_code == 403
    c.post("/admin/freigaben/sammel", data={"ids": [setup["e_igel"], setup["e_baer"]], "action": "approve"})
    with app.app_context():
        assert db.session.get(WorkEntry, setup["e_igel"]).status == "approved"
        assert db.session.get(WorkEntry, setup["e_igel"]).reviewed_by == "gruppe"
        assert db.session.get(WorkEntry, setup["e_baer"]).status == "pending"
    r = c.post(f"/admin/eintraege/{setup['e_igel']}/status", data={"action": "reset"})
    assert r.status_code == 302
    c.post(f"/admin/eintraege/{setup['e_igel']}/status", data={"action": "reject", "note": "doppelt"})
    with app.app_context():
        e = db.session.get(WorkEntry, setup["e_igel"])
        assert (e.status, e.review_note) == ("rejected", "doppelt")
    # weiterhin gesperrt
    for url in ["/admin/familien", "/admin/familien/1", f"/admin/eintraege/{setup['e_igel']}/bearbeiten",
                "/admin/eintraege/neu", "/admin/einstellungen"]:
        assert c.get(url).status_code == 403, url


def test_login_redirect_to_approvals(app, admin, setup):
    admin.post("/admin/benutzer", data={"action": "tags", "id": setup["uid"], "tags": [setup["igel"]]})
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.2.2.3"
    r = c.post("/admin/login?next=/admin/freigaben", data={"username": "gruppe", "password": "gruppen-passwort"})
    assert r.headers["Location"] == "/admin/freigaben"
