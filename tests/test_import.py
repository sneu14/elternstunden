# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""CSV-Import von Stunden."""
import io
import re
from datetime import date, timedelta

from app.models import Asset, Family, Kita, WorkEntry, db
from conftest import flashes

D1 = (date.today() - timedelta(days=10)).strftime("%d.%m.%Y")
D2 = (date.today() - timedelta(days=3)).strftime("%d.%m.%Y")
FUTURE = (date.today() + timedelta(days=60)).strftime("%d.%m.%Y")


def upload(admin, content, encoding="utf-8", **form):
    data = content.encode(encoding) if isinstance(content, str) else content
    return admin.post("/admin/import", data={"action": "preview", "file": (io.BytesIO(data), "stunden.csv"), **form},
                      content_type="multipart/form-data")


def confirm(admin, preview_html, **form):
    digest = re.search(r'name="digest" value="([0-9a-f]+)"', preview_html).group(1)
    kita = re.search(r'name="kita_id" value="([^"]*)"', preview_html).group(1)
    approve = re.search(r'name="approve" value="([01])"', preview_html).group(1)
    return admin.post("/admin/import", data={"action": "import", "digest": digest, "kita_id": kita,
                                             "approve": approve, **form}, follow_redirects=True)


def test_upload_page_and_template(admin):
    assert "Aufbau der Datei" in admin.get("/admin/import").data.decode()
    r = admin.get("/admin/import/vorlage.csv")
    assert r.status_code == 200 and "Familienname;Datum;Stunden;Tätigkeit" in r.data.decode("utf-8-sig")


def test_preview_and_import_semicolon_with_header(app, admin):
    csv = f"Familienname;Datum;Stunden;Tätigkeit\nMüller;{D1};2,5;Gartenaktion\nschmidt;{D2};1:30;Kuchen backen\n"
    r = upload(admin, csv)
    h = r.data.decode()
    assert r.status_code == 200 and "2 Einträge importieren" in h and "Kopfzeile übersprungen" in h
    with app.app_context():
        assert WorkEntry.query.count() == 0  # Vorschau speichert noch nichts
    r = confirm(admin, h)
    assert any("2 Einträge importiert und freigegeben" in f for f in flashes(r))
    with app.app_context():
        es = WorkEntry.query.order_by(WorkEntry.id).all()
        assert [(e.family.name, float(e.hours), e.status, e.source) for e in es] == [
            ("Müller", 2.5, "approved", "import"), ("Schmidt", 1.5, "approved", "import")]
        assert es[0].reviewed_by == "admin"
        assert Asset.query.filter(Asset.key.like("import-%")).count() == 0  # Zwischenspeicher gelöscht


def test_excel_cp1252_and_comma_delimiter(app, admin):
    # Excel speichert oft Windows-1252; Komma als Trennzeichen mit unquotiertem "2,5" und Komma in der Tätigkeit
    csv = f"Müller,{D1},2,5,Garten, Hecke schneiden\r\n"
    h = upload(admin, csv, encoding="cp1252").data.decode()
    assert "Windows-1252" in h and "Komma" in h and "1 Einträge importieren" in h
    confirm(admin, h)
    with app.app_context():
        e = WorkEntry.query.one()
        assert (float(e.hours), e.description) == (2.5, "Garten, Hecke schneiden")


def test_errors_are_reported_and_skipped(app, admin):
    csv = "\n".join([
        f"Müller;{D1};2;ok",
        f"Unbekannt;{D1};2;x",
        "Müller;31.02.2026;2;x",
        f"Müller;{FUTURE};2;x",
        f"Müller;{D1};abc;x",
        f"Müller;{D1};30;x",
        f"Müller;{D1};2;",
        "Müller;nur zwei",
    ])
    h = upload(admin, csv).data.decode()
    for msg in ["Familie „Unbekannt“ nicht gefunden", "Ungültiges Datum „31.02.2026“", "Zukunft",
                "Ungültige Stundenangabe", "zwischen 0 und 24", "Tätigkeitsbeschreibung fehlt", "Zu wenige Spalten"]:
        assert msg in h, msg
    assert "1 Einträge importieren" in h
    r = confirm(admin, h)
    assert any("1 Einträge importiert" in f and "7 Zeilen übersprungen" in f for f in flashes(r))


def test_duplicates_in_file_and_existing(app, admin):
    csv = f"Müller;{D1};2;Garten\nMüller;{D1};2,0;garten\n"
    h = upload(admin, csv).data.decode()
    assert "doppelt in der Datei (wie Zeile 1)" in h and "1 Einträge importieren" in h
    confirm(admin, h)
    h = upload(admin, csv).data.decode()  # gleicher Import noch einmal
    assert "bereits vorhanden" in h and "Einträge importieren" not in h
    with app.app_context():
        assert WorkEntry.query.count() == 1


def test_import_as_pending(app, admin):
    r = confirm(admin, upload(admin, f"Müller;{D1};2;Garten\n", approve="0").data.decode())
    assert any("(zur Freigabe)" in f for f in flashes(r))
    with app.app_context():
        assert WorkEntry.query.one().status == "pending"


def test_ambiguous_family_needs_kita(app, admin):
    with app.app_context():
        k2 = Kita(name="Regenbogen")
        db.session.add_all([k2, Family(name="Müller", kita=k2)])
        db.session.commit()
        k2_id = k2.id
    h = upload(admin, f"Müller;{D1};2;Garten\n").data.decode()
    assert "mehrdeutig" in h
    h = upload(admin, f"Müller;{D1};2;Garten\n", kita_id=str(k2_id)).data.decode()
    assert "1 Einträge importieren" in h
    confirm(admin, h)
    with app.app_context():
        assert WorkEntry.query.one().family.kita_id == k2_id


def test_inactive_family_is_ignored_if_active_exists(app, admin):
    with app.app_context():
        k = db.session.get(Kita, 1)
        db.session.add(Family(name="Müller", kita=k, active=False))
        db.session.commit()
    assert "1 Einträge importieren" in upload(admin, f"Müller;{D1};2;Garten\n").data.decode()


def test_stale_preview_rejected(app, admin):
    h = upload(admin, f"Müller;{D1};2;Garten\n").data.decode()
    upload(admin, f"Schmidt;{D1};3;Anderes\n")  # neue Datei überschreibt Zwischenspeicher
    r = confirm(admin, h)
    assert any("nicht mehr aktuell" in f for f in flashes(r))
    with app.app_context():
        assert WorkEntry.query.count() == 0


def _post_file(admin, data):
    return admin.post("/admin/import", data={"action": "preview", "file": (io.BytesIO(data), "x.csv")},
                      content_type="multipart/form-data", follow_redirects=True)


def test_empty_file(admin):
    assert any("leer" in f for f in flashes(_post_file(admin, b" \n")))


def test_too_large_file(admin):
    r = _post_file(admin, "Müller;01.01.2026;1;x\n".encode() * 60000)  # ca. 1,4 MB
    assert r.status_code == 413 or any("zu groß" in f for f in flashes(r))


def test_cleanup_removes_stale_import(app, admin):
    upload(admin, f"Müller;{D1};2;Garten\n")
    with app.app_context():
        from app.security import cleanup
        a = Asset.query.filter(Asset.key.like("import-%")).one()
        a.updated_at = a.updated_at - timedelta(days=2)
        db.session.commit()
        cleanup()
        assert Asset.query.filter(Asset.key.like("import-%")).count() == 0


def test_import_requires_login(app):
    assert app.test_client().get("/admin/import").status_code == 302
