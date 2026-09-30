# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Eine Instanz verwaltet genau eine Kita."""
from app.models import Family, Kita, db
from conftest import flashes


def test_kita_created_on_first_start(app):
    with app.app_context():
        assert [k.name for k in Kita.query.all()] == ["Sonnenschein"]  # aus KITA_NAME


def test_no_creating_or_choosing_kitas(app, admin):
    h = admin.get("/admin/kitas").data.decode()
    assert "Neue Kita" not in h and "<h1>Kita</h1>" in h and "eigene Instanz" in h
    assert ">Kita</a>" in admin.get("/admin/").data.decode()
    assert admin.post("/admin/kitas", data={"name": "Zweite", "yearly_hours": "20", "year_start_month": "9",
                                            "entry_days_back": "21"}).status_code == 400
    with app.app_context():
        assert Kita.query.count() == 1
    # Familienformular ohne Kita-Auswahl; neue Familie gehört automatisch zur Kita
    h = admin.get("/admin/familien/neu").data.decode()
    assert '<select name="kita_id">' not in h and 'type="hidden" name="kita_id"' in h
    admin.post("/admin/familien/neu", data={"name": "Neu", "active": "1"})
    with app.app_context():
        assert Family.query.filter_by(name="Neu").one().kita_id == Kita.query.one().id
    # keine Kita-Filter in Listen
    for url in ["/admin/", "/admin/familien", "/admin/taetigkeiten", "/admin/import"]:
        assert "Alle Kitas" not in admin.get(url).data.decode(), url


def test_rename_kita(app, admin):
    with app.app_context():
        kid = Kita.query.one().id
    r = admin.post("/admin/kitas", data={"id": kid, "name": "Kita Regenbogen", "yearly_hours": "20",
                                         "year_start_month": "9", "entry_days_back": "21"}, follow_redirects=True)
    assert any("gespeichert" in f for f in flashes(r))
    with app.app_context():
        assert Kita.query.one().name == "Kita Regenbogen"


def test_hint_when_existing_install_has_several_kitas(app, admin):
    assert "mehrere Kitas" not in admin.get("/admin/").data.decode()
    with app.app_context():
        db.session.add(Kita(name="Altlast"))
        db.session.commit()
    h = admin.get("/admin/").data.decode()
    assert "Diese Installation enthält mehrere Kitas" in h


def test_entry_form_without_kita_name(app, admin):
    h = admin.get("/admin/eintraege/neu").data.decode()
    assert ">Müller</option>" in h and "– Sonnenschein" not in h


def test_family_list_hides_kita_column(app, admin):
    h = admin.get("/admin/familien").data.decode()
    assert '<th class="hide-sm">Kita</th>' not in h and "Müller" in h
    with app.app_context():
        from app.models import Kita, db
        db.session.add(Kita(name="Regenbogen"))   # Altbestand mit mehreren Kitas: Spalte bleibt sichtbar
        db.session.commit()
    assert '<th class="hide-sm">Kita</th>' in admin.get("/admin/familien").data.decode()


def test_family_view_and_csv_hide_kita(app, admin):
    assert "<tr><th>Kita</th>" not in admin.get("/admin/familien/1").data.decode()
    head = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig").splitlines()[0].split(";")
    assert head[:2] == ["Kita-Jahr", "Familie"] and "Kita" not in head
    with app.app_context():
        from app.models import Kita, db
        db.session.add(Kita(name="Regenbogen"))
        db.session.commit()
    assert "<tr><th>Kita</th>" in admin.get("/admin/familien/1").data.decode()
    head = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig").splitlines()[0].split(";")
    assert head[:3] == ["Kita-Jahr", "Kita", "Familie"]
