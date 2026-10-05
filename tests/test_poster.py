# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""PDF-Aushang für die ganze Kita."""
import io
from datetime import date, timedelta

import pypdf

from app.calc import period_for
from app.models import Family, Kita, WorkEntry, db


def _pdf_text(data):
    return "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(data)).pages)


def _setup(app):
    with app.app_context():
        k = db.session.get(Kita, 1)
        y = period_for(k).year - 1  # Vorjahr: volles Soll, eindeutige Zahlen
        db.session.add_all([
            WorkEntry(family_id=1, work_date=date(y, 10, 5), hours=30, description="Garten", status="approved"),
            WorkEntry(family_id=2, work_date=date(y, 11, 5), hours=6, description="Kuchen", status="approved"),
        ])
        db.session.commit()
        return y


def test_poster_pdf(app, admin):
    y = _setup(app)
    r = admin.get(f"/admin/aushang.pdf?jahr={y}&hinweis=Gartenaktion am Samstag")
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    assert "inline" in r.headers["Content-Disposition"]
    text = _pdf_text(r.data)
    assert "Sonnenschein" in text and f"Kita-Jahr {y}/{(y + 1) % 100:02d}" in text
    assert "Wir sind 12 Stunden hinter unserem Soll." in text      # 36 von 48 Stunden
    assert "36 von 48 geplanten Stunden" in text and "75 %" in text
    assert "Gartenaktion am Samstag" in text
    assert "keine Angaben zu einzelnen Familien" in text
    # Datenschutz: keine Familiennamen auf dem Aushang
    assert "Müller" not in text and "Schmidt" not in text


def test_poster_ahead_of_plan(app, admin):
    with app.app_context():
        y = period_for(db.session.get(Kita, 1)).year - 1
        for fid in (1, 2):
            db.session.add(WorkEntry(family_id=fid, work_date=date(y, 10, 5), hours=30, description="x", status="approved"))
        db.session.commit()
    text = _pdf_text(admin.get(f"/admin/aushang.pdf?jahr={y}").data)
    assert "Wir sind 12 Stunden vor unserem Soll!" in text


def test_poster_one_page_per_kita(app, admin):
    with app.app_context():
        k2 = Kita(name="Regenbogen")
        db.session.add_all([k2, Family(name="Dritte", kita=k2), Kita(name="Leer")])
        db.session.commit()
        k2_id = k2.id
    r = admin.get("/admin/aushang.pdf")
    reader = pypdf.PdfReader(io.BytesIO(r.data))
    assert len(reader.pages) == 2  # Kita ohne Familien wird ausgelassen
    text = _pdf_text(admin.get(f"/admin/aushang.pdf?kita={k2_id}").data)
    assert "Regenbogen" in text and "Sonnenschein" not in text


def test_poster_with_logo_and_long_note(app, admin):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (400, 160), (30, 120, 200)).save(buf, "PNG")
    admin.post("/admin/einstellungen", data={"action": "logo_upload", "logo": (io.BytesIO(buf.getvalue()), "logo.png")},
               content_type="multipart/form-data")
    r = admin.get("/admin/aushang.pdf?hinweis=" + "Sehr langer Hinweis " * 40)
    assert r.status_code == 200 and b"/Image" in r.data


def test_poster_button_on_dashboard(admin):
    h = admin.get("/admin/").data.decode()
    assert "PDF-Aushang" in h and 'action="/admin/aushang.pdf"' in h


def test_poster_requires_login(app):
    assert app.test_client().get("/admin/aushang.pdf").status_code == 302


def test_poster_at_start_of_year():
    # erster Tag des Kita-Jahres: noch kein Soll -> kein "x von 0 geplanten Stunden"
    from app.poster import _headline, summary_subline
    d = {"soll_bisher": 0, "total": 3, "diff": 3}
    assert _headline(d) == "Toller Start: schon 3 Stunden!" and "von 0 geplanten" not in summary_subline(d)


def test_poster_tasks_independent_of_families_and_explicit_when_none(app, admin):
    from app.models import Task
    # keine offenen Tätigkeiten -> klare Aussage auf Seite 1
    text = _pdf_text(admin.get("/admin/aushang.pdf").data)
    assert "Derzeit sind keine offenen Tätigkeiten ausgeschrieben" in text
    # Tätigkeiten erscheinen auch, wenn im gewählten Kita-Jahr keine Familien vorhanden sind
    with app.app_context():
        db.session.add(Task(title="Sandkasten auffüllen"))
        for f in Family.query.all():
            f.active = False
        db.session.commit()
    r = admin.get("/admin/aushang.pdf")
    reader = pypdf.PdfReader(io.BytesIO(r.data))
    assert "Sandkasten auffüllen" in " ".join(p.extract_text() for p in reader.pages).replace("\n", " ")


def test_poster_form_not_restored_by_browser_and_logged(app, admin, caplog):
    import logging
    assert 'class="card poster-form" autocomplete="off"' in admin.get("/admin/").data.decode()
    with caplog.at_level(logging.INFO):
        admin.get("/admin/aushang.pdf?taetigkeiten=0&taetigkeiten=1")
    assert any("Aushang erstellt" in r.getMessage() and "Tätigkeiten angehängt=True" in r.getMessage() for r in caplog.records)


def test_poster_tasks_as_tear_off_strips(app, admin):
    from app.models import Task
    with app.app_context():
        for i in range(8):  # mehr als auf eine Seite passen -> Seitenumbruch mit eigenen Schnittlinien
            db.session.add(Task(title=f"Aufgabe {i + 1}", estimated_hours=1))
        db.session.commit()
    pdf = admin.get("/admin/aushang.pdf").data
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == 3
    assert reader.pages[0].mediabox.width < reader.pages[0].mediabox.height  # Übersicht bleibt Hochformat
    for page in reader.pages[1:]:
        text = page.extract_text()
        assert page.mediabox.width > page.mediabox.height                   # Querformat, Streifen hängen nach unten
        assert "Streifen abreißen, QR-Code mit dem Handy scannen" in text   # Kopfleiste bleibt am Aushang
        assert "bis zur gepunkteten Linie einschneiden" in text             # Anleitung
        assert text.count("Bitte heute noch scannen!") >= 2                  # Hinweis auf jedem Streifen
        assert "am nächsten Tag wieder ausgehängt" in " ".join(text.split())
        content = page.get_contents().get_data().decode("latin-1")
        assert "[4 3] 0 d" in content and "[1 2.5] 0 d" in content          # gestrichelte / gepunktete Linien
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert all(f"Aufgabe {i + 1}" in text for i in range(8))
    first = " ".join(reader.pages[0].extract_text().split())
    assert "noch am selben Tag scannen" in first                              # auch auf der Übersichtsseite


def test_headline_wording():
    from app.poster import _headline
    assert _headline({"soll_bisher": 10, "total": 8, "diff": -2}) == "Wir sind 2 Stunden hinter unserem Soll."
    assert _headline({"soll_bisher": 10, "total": 11, "diff": 1}) == "Wir sind 1 Stunde vor unserem Soll!"
    assert _headline({"soll_bisher": 10, "total": 10, "diff": 0}) == "Wir sind genau im Soll!"
    assert _headline({"soll_bisher": 10, "total": 7.5, "diff": -2.5}) == "Wir sind 2,5 Stunden hinter unserem Soll."


def test_headline_only_number_bold(app, admin):
    from app.poster import headline_parts
    assert headline_parts("Wir sind 59 Stunden hinter unserem Soll.") == ("Wir sind ", "59", " Stunden hinter unserem Soll.")
    assert headline_parts("Wir sind 2,5 Stunden vor unserem Soll!") == ("Wir sind ", "2,5", " Stunden vor unserem Soll!")
    assert headline_parts("Wir sind 1.234 Stunden vor unserem Soll!")[1] == "1.234"
    assert headline_parts("Wir sind genau im Soll!") == ("Wir sind genau im Soll!", "", "")
    # Info-Dashboard: nur die Zahl in <b>
    import re
    admin.post("/admin/einstellungen", data={"action": "board_new"})
    link = re.search(r'href="(/anzeige/[A-Za-z0-9_-]+)"', admin.get("/admin/einstellungen").data.decode()).group(1)
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.9.0.8"
    head = re.search(r'<div class="board-headline">(.*?)</div>', c.get(link).data.decode()).group(1)
    assert re.fullmatch(r"Wir sind <b>\d+</b> Stunden? (vor|hinter) unserem Soll[.!]|Wir sind genau im Soll!|[^<]*", head), head
    # PDF: Überschrift weiterhin als zusammenhängender Text lesbar
    text = " ".join(_pdf_text(admin.get("/admin/aushang.pdf").data).split())
    assert re.search(r"Wir sind (\d+(,\d)? Stunden? (vor|hinter) unserem Soll|genau im Soll)|Toller Start|Das Kita-Jahr", text)
