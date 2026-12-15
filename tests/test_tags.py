# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Gruppen/Tags für Familien."""
import re

from app.models import Family, Tag, db
from conftest import flashes


def _edit_family(admin, fid, **extra):
    data = {"name": "Müller", "kita_id": "1", "active": "1", "send_mail": "1", **extra}
    return admin.post(f"/admin/familien/{fid}/bearbeiten", data=data, follow_redirects=True)


def test_create_tags_inline_and_assign(app, admin):
    r = _edit_family(admin, 1, new_tags="Gartengruppe, Vorstand, gartengruppe, ")
    assert "Gespeichert." in flashes(r)
    with app.app_context():
        f = db.session.get(Family, 1)
        assert [t.name for t in f.tags] == ["Gartengruppe", "Vorstand"]  # doppelt (Groß/Klein) nur einmal
        colors = [t.color for t in f.tags]
        assert len(set(colors)) == 2 and all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in colors)


def test_select_existing_and_remove(app, admin):
    with app.app_context():
        db.session.add_all([Tag(name="A", color="#ff0000"), Tag(name="B", color="#00ff00")])
        db.session.commit()
    _edit_family(admin, 1, tags=["1", "2"])
    with app.app_context():
        assert [t.name for t in db.session.get(Family, 1).tags] == ["A", "B"]
    _edit_family(admin, 1, tags=["2"])
    with app.app_context():
        assert [t.name for t in db.session.get(Family, 1).tags] == ["B"]


def test_tags_shown_in_lists_and_filter(app, admin):
    with app.app_context():
        t = Tag(name="Vorstand", color="#1e88e5")
        db.session.add(t)
        fam = db.session.get(Family, 1)
        fam.tags.append(t)
        db.session.commit()
        tid = t.id
    chip = 'class="tag" style="background:#1e88e5;color:#ffffff"'
    for url in ["/admin/familien", "/admin/", "/admin/familien/1", "/admin/familien/1/bearbeiten"]:
        assert chip in admin.get(url).data.decode(), url
    h = admin.get(f"/admin/familien?gruppe={tid}").data.decode()
    assert "Müller" in h and "Schmidt" not in h
    h = admin.get(f"/admin/?gruppe={tid}").data.decode()
    assert "Nach Gruppe" in h and "Vorstand" in h
    csv = admin.get(f"/admin/familien/export.csv?gruppe={tid}").data.decode("utf-8-sig")
    assert "Müller" in csv and "Schmidt" not in csv and ";Vorstand;" in csv
    assert admin.get("/admin/familien?gruppe=999").status_code == 200  # unbekannte Gruppe = kein Filter
    assert "Familie Müller" in admin.get(f"/admin/qr-druck?gruppe={tid}").data.decode()
    assert "Familie Schmidt" not in admin.get(f"/admin/qr-druck?gruppe={tid}").data.decode()


def test_tag_chip_in_approvals_and_mail_log(app, admin):
    from datetime import date
    from app.models import WorkEntry
    with app.app_context():
        t = Tag(name="Garten", color="#43a047")
        f = db.session.get(Family, 1)
        f.tags.append(t)
        db.session.add(WorkEntry(family=f, work_date=date.today(), hours=1, description="x", status="pending"))
        db.session.commit()
    assert ">Garten</span>" in admin.get("/admin/freigaben").data.decode()
    admin.post("/admin/familien/1/mail")
    assert ">Garten</span>" in admin.get("/admin/einstellungen").data.decode()


def test_manage_tags_in_settings(app, admin):
    r = admin.post("/admin/einstellungen", data={"action": "tag_save", "tag_name": "Elternbeirat", "tag_color": "#8E24AA"},
                   follow_redirects=True)
    assert "Gruppe „Elternbeirat“ gespeichert." in flashes(r)
    r = admin.post("/admin/einstellungen", data={"action": "tag_save", "tag_name": "elternbeirat"}, follow_redirects=True)
    assert any("gibt es bereits" in f for f in flashes(r))
    r = admin.post("/admin/einstellungen", data={"action": "tag_save", "tag_name": "x" * 41}, follow_redirects=True)
    assert any("1 bis 40 Zeichen" in f for f in flashes(r))
    with app.app_context():
        t = Tag.query.one()
        assert t.color == "#8e24aa"
        fam = db.session.get(Family, 1)
        fam.tags.append(t)
        db.session.commit()
        tid = t.id
    r = admin.post("/admin/einstellungen", data={"action": "tag_save", "tag_id": tid, "tag_name": "Beirat",
                                                 "tag_color": "not-a-color"}, follow_redirects=True)
    with app.app_context():
        t = db.session.get(Tag, tid)
        assert t.name == "Beirat" and re.fullmatch(r"#[0-9a-f]{6}", t.color)  # ungültige Farbe -> Palettenfarbe
    admin.post("/admin/einstellungen", data={"action": "tag_delete", "tag_id": tid})
    with app.app_context():
        assert Tag.query.count() == 0 and Family.query.count() == 2 and db.session.get(Family, 1).tags == []


def test_tag_xss_and_contrast(app, admin):
    admin.post("/admin/einstellungen", data={"action": "tag_save", "tag_name": "<b>x</b>", "tag_color": "#fdd835"})
    with app.app_context():
        t = Tag.query.one()
        assert t.text_color == "#000000"  # heller Hintergrund -> schwarze Schrift
        fam = db.session.get(Family, 1)
        fam.tags.append(t)
        db.session.commit()
    h = admin.get("/admin/familien").data.decode()
    assert "<b>x</b>" not in h and "&lt;b&gt;x&lt;/b&gt;" in h


def test_family_delete_keeps_tags(app, admin):
    _edit_family(admin, 1, new_tags="Garten")
    admin.post("/admin/familien/1/loeschen", data={"confirm": "Müller"})
    with app.app_context():
        assert Tag.query.count() == 1 and Tag.query.one().families == []


def test_csv_formula_injection(app, admin):
    with app.app_context():
        db.session.get(Family, 2).name = "=HYPERLINK(1)"
        db.session.commit()
    csv = admin.get("/admin/familien/export.csv").data.decode("utf-8-sig")
    assert ";'=HYPERLINK(1);" in csv


def _setup_two_groups(app):
    from datetime import date
    from app.models import WorkEntry
    with app.app_context():
        garten, vorstand = Tag(name="Garten", color="#43a047"), Tag(name="Vorstand", color="#1e88e5")
        mueller, schmidt = db.session.get(Family, 1), db.session.get(Family, 2)
        mueller.tags.append(garten)
        schmidt.tags.append(vorstand)
        db.session.add_all([
            WorkEntry(family=mueller, work_date=date.today(), hours=1, description="Hecke", status="pending"),
            WorkEntry(family=schmidt, work_date=date.today(), hours=2, description="Protokoll", status="pending"),
        ])
        db.session.commit()
        return garten.id, vorstand.id


def test_groups_in_own_column(app, admin):
    # ohne Gruppen keine (leere) Spalte
    assert '<th class="tags-col">Gruppen</th>' not in admin.get("/admin/familien").data.decode()
    _setup_two_groups(app)
    from app.calc import period_for
    with app.app_context():
        last_year = period_for(db.session.get(Family, 1).kita).year - 1
    for url in ["/admin/familien", "/admin/freigaben", f"/admin/?jahr={last_year}"]:  # Vorjahr: Rückstand vorhanden
        h = admin.get(url).data.decode()
        assert '<th class="tags-col">Gruppen</th>' in h, url
        # Chip steht in eigener Zelle, nicht mehr neben dem Namen
        assert re.search(r'<td class="tags-col"><span class="tags"><span class="tag"[^>]*>Garten</span>', h), url
    admin.post("/admin/familien/1/mail")
    assert '<td class="tags-col"><span class="tags">' in admin.get("/admin/einstellungen").data.decode()
    # Familie ohne Gruppe: leere Zelle, damit die Spalten ausgerichtet bleiben
    with app.app_context():
        fam = db.session.get(Family, 2)
        fam.tags = []
        db.session.commit()
    assert '<td class="tags-col"></td>' in admin.get("/admin/familien").data.decode()


def test_approvals_group_filter(app, admin):
    garten, vorstand = _setup_two_groups(app)
    h = admin.get(f"/admin/freigaben?gruppe={garten}").data.decode()
    assert "Hecke" in h and "Protokoll" not in h and "1 von 2 offenen Einträgen" in h
    assert 'name="gruppe"' in h and f'<option value="{garten}" selected' in h
    h = admin.get("/admin/freigaben").data.decode()
    assert "Hecke" in h and "Protokoll" in h


def test_approve_keeps_group_filter(app, admin):
    from app.models import WorkEntry
    garten, _ = _setup_two_groups(app)
    with app.app_context():
        eid = WorkEntry.query.filter_by(description="Hecke").one().id
    back = f"/admin/freigaben?gruppe={garten}"
    r = admin.post(f"/admin/eintraege/{eid}/status", data={"action": "approve", "back": back})
    assert r.headers["Location"] == back
    r = admin.post("/admin/freigaben/sammel", data={"ids": [str(eid)], "action": "approve", "back": back})
    assert r.headers["Location"] == back
    r = admin.post("/admin/freigaben/sammel", data={"ids": ["1"], "action": "approve", "back": "https://evil.example/"})
    assert r.headers["Location"] == "/admin/freigaben"  # kein Open Redirect


def test_group_settings_layout(app, admin):
    """Gruppen-Einstellungen: volle Breite, jedes Feld in eigener Spalte, per form-Attribut der Zeile zugeordnet."""
    with app.app_context():
        db.session.add(Tag(name="Garten", color="#43a047", description="Beete"))
        db.session.commit()
        tid = Tag.query.one().id
    h = admin.get("/admin/einstellungen").data.decode()
    assert 'class="card wide" id="gruppen"' in h
    assert f'<input form="tag-{tid}" type="text" name="tag_name" value="Garten"' in h
    assert f'<input form="tag-{tid}" type="text" name="tag_description" value="Beete"' in h
    assert 'id="tag-new"' in h and '<input form="tag-new" type="text" name="tag_name"' in h


def test_family_picker_data(app, admin):
    """Familienauswahl im Dialog "Stunden erfassen" bekommt Namen, Kinder und Gruppenfarben – sicher kodiert."""
    import json
    import html as _html
    with app.app_context():
        fam = db.session.get(Family, 1)
        fam.children = "Lina"
        fam.tags.append(Tag(name='A"b<c>', color="#43a047"))
        db.session.commit()
    h = admin.get("/admin/eintraege/neu").data.decode()
    assert 'class="family-picker"' in h and "family-picker.js" in h
    m = re.search(r'data-name="Müller" data-sub="Lina" data-tags="([^"]*)"', h)
    assert m, "data-Attribute fehlen"
    tags = json.loads(_html.unescape(m.group(1)))
    assert tags == [{"n": 'A"b<c>', "c": "#43a047", "t": "#ffffff"}]
    assert '<c>' not in m.group(1)  # im HTML maskiert
    # Tätigkeits-Formular: optionale Auswahl mit "keine"
    h = admin.get("/admin/taetigkeiten/neu").data.decode()
    assert '<select id="fam" name="family_id" class="family-picker"' in h and "– keine" in h
