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
    # Speichern ändert immer die eine Kita – eine zweite lässt sich nicht anlegen
    admin.post("/admin/kitas", data={"name": "Zweite", "yearly_hours": "20", "year_start_month": "9",
                                     "entry_days_back": "21"})
    with app.app_context():
        assert [k.name for k in Kita.query.all()] == ["Zweite"]
    # Familienformular ohne Kita-Feld; neue Familie gehört automatisch zur Kita
    h = admin.get("/admin/familien/neu").data.decode()
    assert 'name="kita_id"' not in h
    admin.post("/admin/familien/neu", data={"name": "Neu", "active": "1"})
    with app.app_context():
        assert Family.query.filter_by(name="Neu").one().kita_id == Kita.query.one().id
    # keine Kita-Filter in Listen
    for url in ["/admin/", "/admin/familien", "/admin/taetigkeiten", "/admin/import"]:
        assert "Alle Kitas" not in admin.get(url).data.decode(), url


def test_rename_kita(app, admin):
    r = admin.post("/admin/kitas", data={"name": "Kita Regenbogen", "yearly_hours": "20",
                                         "year_start_month": "9", "entry_days_back": "21"}, follow_redirects=True)
    assert any("gespeichert" in f for f in flashes(r))
    with app.app_context():
        assert Kita.query.one().name == "Kita Regenbogen"


def test_no_multi_kita_leftovers(app, admin):
    """Auch wenn noch ein zweiter Kita-Datensatz existiert (Altbestand): keine Kita-Auswahl, -Spalten oder -Hinweise."""
    with app.app_context():
        db.session.add(Kita(name="Altlast"))
        db.session.commit()
        k2 = Kita.query.filter_by(name="Altlast").one().id
    for url in ["/admin/", "/admin/familien", "/admin/familien/1", "/admin/taetigkeiten", "/admin/taetigkeiten/neu",
                "/admin/familien/neu", "/admin/import", "/admin/kitas", "/admin/freigaben", "/admin/eintraege/neu"]:
        h = admin.get(url).data.decode()
        assert "mehrere Kitas" not in h and "Alle Kitas" not in h and "alle Kitas" not in h, url
        assert 'name="kita_id"' not in h and 'name="kita"' not in h and "Altlast" not in h, url
    head = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig").splitlines()[0].split(";")
    assert head[:2] == ["Kita-Jahr", "Familie"]
    assert admin.post(f"/admin/kitas/{k2}/loeschen").status_code == 404   # Kitas löschen gibt es nicht mehr


def test_tasks_without_kita_are_assigned_at_startup(app):
    from app.cli import init_db
    from app.models import Task
    with app.app_context():
        db.session.add(Task(title="Alt", kita_id=None))
        db.session.commit()
    init_db(app, check_config=False)
    with app.app_context():
        assert Task.query.filter_by(title="Alt").one().kita_id == Kita.query.one().id


def test_entry_form_without_kita_name(app, admin):
    h = admin.get("/admin/eintraege/neu").data.decode()
    assert ">Müller</option>" in h and "– Sonnenschein" not in h


def test_family_list_view_and_csv_without_kita(app, admin):
    assert '<th class="hide-sm">Kita</th>' not in admin.get("/admin/familien").data.decode()
    assert "<tr><th>Kita</th>" not in admin.get("/admin/familien/1").data.decode()
    head = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig").splitlines()[0].split(";")
    assert head[:2] == ["Kita-Jahr", "Familie"] and "Kita" not in head
