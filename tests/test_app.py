# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Grundlegende Abläufe: Seiten, Berechnung, Eltern-App, Mail, Sicherheit."""
from datetime import date

import pytest

from app.calc import compute_status, period_for
from app.models import Family, KitaPeriod, WorkEntry, db
from conftest import flashes

ADMIN_PAGES = ["/admin/", "/admin/?jahr=2024", "/admin/familien", "/admin/familien?inaktiv=1", "/admin/familien/1",
               "/admin/familien/1/bearbeiten", "/admin/familien/neu", "/admin/eintraege/neu", "/admin/freigaben",
               "/admin/kitas", "/admin/benutzer", "/admin/einstellungen", "/admin/qr-druck",
               "/admin/familien/1/mail-vorschau", "/admin/familien/export.csv"]


@pytest.mark.parametrize("url", ADMIN_PAGES)
def test_admin_pages(admin, url):
    assert admin.get(url).status_code == 200


def test_soll_standard_and_custom_start(app):
    with app.app_context():
        f = db.session.get(Family, 1)
        s = compute_status(f, ref=date(2025, 10, 1), start_year=2025)
        # tagesgenau: 24 h / 365 Tage × 30 Tage September; am 1.10. genau das Soll für September
        assert (s.target_to_date, s.soll_until, s.yearly_target) == (round(24 * 30 / 365, 2), date(2025, 9, 30), 24.0)
        assert compute_status(f, ref=date(2025, 9, 1), start_year=2025).target_to_date == 0
        assert compute_status(f, ref=date(2025, 9, 2), start_year=2025).target_to_date == round(24 / 365, 2)
        # Ein- und Austritt tagesgenau anteilig (beide Tage zählen mit)
        f.entry_date, f.exit_date = date(2025, 9, 11), date(2025, 9, 20)
        s = compute_status(f, ref=date(2025, 10, 1), start_year=2025)
        assert s.member_days == 10 and s.yearly_target == s.target_to_date == round(24 * 10 / 365, 2)
        f.entry_date = f.exit_date = None
        db.session.add(KitaPeriod(kita=f.kita, start_year=2025, start_date=date(2025, 8, 15)))
        db.session.commit()
        db.session.expire_all()
        p = period_for(db.session.get(Family, 1).kita, start_year=2025)
        assert (p.start, p.last_day, len(p.months)) == (date(2025, 8, 15), date(2026, 8, 31), 13)


def test_family_app_submit_and_approve(app, admin):
    with app.app_context():
        tok = db.session.get(Family, 1).token
    fam = app.test_client()
    fam.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.2"
    assert fam.get(f"/app/login/{tok}").status_code == 302
    r = fam.post("/app/", data={"work_date": date.today().isoformat(), "hours": "2,5", "description": "Garten"},
                 follow_redirects=True)
    assert "eingereicht" in r.data.decode()
    with app.app_context():
        e = WorkEntry.query.one()
        assert e.status == "pending"
    admin.post(f"/admin/eintraege/{e.id}/status", data={"action": "approve"})
    with app.app_context():
        assert compute_status(db.session.get(Family, 1)).done == 2.5


def test_status_mail(app, admin):
    from conftest import FakeSMTP
    r = admin.post("/admin/familien/1/mail", follow_redirects=True)
    assert any("gesendet" in f for f in flashes(r))
    body = FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    assert body.startswith("Liebe Familie Müller") and "https://stunden.test/datenschutz" in body


def test_privacy_page_public(app):
    h = app.test_client().get("/datenschutz").data.decode()
    assert "ausschließlich zur Verwaltung der Elternarbeitsstunden" in h and "niemals an Dritte weitergegeben" in h


def test_login_lockout(app):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.9.9.9"
    for _ in range(10):
        c.post("/admin/login", data={"username": "admin", "password": "falsch"})
    assert c.post("/admin/login", data={"username": "admin", "password": "richtig-passwort"}).status_code == 429


def test_invalid_token_rejected(app):
    assert app.test_client().get("/app/login/" + "A" * 43).status_code == 403


def test_timestamps_shown_in_local_timezone(app, admin):
    from datetime import datetime, timezone
    from app.models import MailLog
    with app.app_context():
        # 12:00 UTC im Sommer = 14:00 in Berlin, im Winter = 13:00
        db.session.add_all([MailLog(family_id=1, recipients="s@x.de", success=True, sent_at=datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)),
                            MailLog(family_id=1, recipients="w@x.de", success=True, sent_at=datetime(2026, 1, 15, 12, 0))])
        db.session.commit()
    h = admin.get("/admin/einstellungen").data.decode()
    assert "01.07.2026 14:00" in h and "15.01.2026 13:00" in h


def test_page_order_family_view_and_settings(admin):
    h = admin.get("/admin/familien/1").data.decode()
    assert h.index("<h2>Einträge") < h.index("Überträge je Kita-Jahr")  # Überträge ganz unten
    s = admin.get("/admin/einstellungen").data.decode()
    order = ("g-darstellung", "colors", "logo", "thresholds", "g-familien", "gruppen", "amount", "g-email", "monatsversand",
             "inhalt", "smtp", "testmail", "protokoll", "g-anzeige", "dashboard", "fotos", "g-betrieb", "schedule",
             "sicherung", "g-sicherheit", "limits", "privacy")
    ids = [s.index(f'id="{i}"') for i in order]
    assert ids == sorted(ids)                                             # gruppiert, in dieser Reihenfolge


def test_settings_grouped_with_jump_links_and_mail_inside(admin):
    s = admin.get("/admin/einstellungen").data.decode()
    nav = s.split('class="settings-nav"')[1].split("</nav>")[0]
    for g in ("darstellung", "familien", "email", "anzeige", "betrieb", "sicherheit"):
        assert f'href="#g-{g}"' in nav
    assert 'href="#smtp"' in s and "Jetzt an alle senden" in s and "Versandprotokoll" in s
    assert ">E-Mail</a>" not in s.split("</nav>")[0]                     # kein eigener Menüpunkt mehr
    r = admin.get("/admin/mail")                                          # alte Adresse leitet weiter
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/einstellungen#g-email")
    r = admin.post("/admin/mail", data={"action": "test", "to": "x@example.org"})
    assert r.headers["Location"].endswith("#testmail")


def test_mail_app_link_can_be_disabled(app, admin):
    from conftest import FakeSMTP
    admin.post("/admin/familien/1/mail")
    msg = FakeSMTP.sent[-1]
    with app.app_context():
        tok = db.session.get(Family, 1).token
    assert f"/app/login/{tok}" in msg.get_body(("plain",)).get_content()
    assert f"/app/login/{tok}" in msg.get_body(("html",)).get_content()
    # ausschalten (verstecktes Feld "0" + nicht angehakte Checkbox)
    r = admin.post("/admin/mail", data={"action": "app_link", "app_link": "0"}, follow_redirects=True)
    assert any("keinen Link zur Eltern-App" in f for f in flashes(r))
    assert "aktuell ohne App-Link" in r.data.decode()
    admin.post("/admin/familien/1/mail")
    plain = FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    html = FakeSMTP.sent[-1].get_body(("html",)).get_content()
    assert "/app/login/" not in plain and "/app/login/" not in html
    assert "Stunden eintragen" not in html and "persönlicher Zugang" not in html
    assert "https://stunden.test/datenschutz" in plain and "/datenschutz" in html   # Datenschutz bleibt
    assert "/app/login/" not in admin.get("/admin/familien/1/mail-vorschau").data.decode()
    # wieder einschalten
    admin.post("/admin/mail", data={"action": "app_link", "app_link": ["0", "1"]})
    admin.post("/admin/familien/1/mail")
    assert f"/app/login/{tok}" in FakeSMTP.sent[-1].get_body(("plain",)).get_content()


def test_green_includes_threshold(app):
    from app.calc import status_for
    from app.settings import save_thresholds
    with app.app_context():
        save_thresholds(2, 5, 7.5)
        assert [status_for(d) for d in (-3, 0, 1.99, 2, 2.01, 5, 5.01, 7.5, 7.51)] == [
            "green", "green", "green", "green", "neutral", "neutral", "yellow", "yellow", "red"]
        save_thresholds(3, 3, 6)          # kein grauer Bereich, auch nicht genau auf der Grenze
        assert [status_for(d) for d in (3, 3.01)] == ["green", "yellow"]


def test_status_mail_hours_one_decimal(app, admin):
    from conftest import FakeSMTP

    from app import fmt_hours
    assert [fmt_hours(v, digits=1) for v in (1.59, 2.25, 2.0, -0.04, 12.349)] == ["1,6", "2,3", "2", "0", "12,3"]
    assert fmt_hours(-1.59, sign=True, digits=1) == "-1,6" and fmt_hours(1.25) == "1,25"   # Standard bleibt 2 Stellen
    with app.app_context():
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=1.25, description="x", status="approved"))
        db.session.commit()
    admin.post("/admin/familien/1/mail")
    msg = FakeSMTP.sent[-1]
    for body in (msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()):
        import re
        hours = re.findall(r"(\d+,\d+) ?h\b", body)
        assert hours and all(len(h.split(",")[1]) == 1 for h in hours), hours


def test_german_sort_order(app, admin):
    from app.models import Kita
    from app.utils import de_key
    names = ["Zander", "Özdemir", "Ahrens", "Übel", "Ärmel", "Müller", "Mueller", "Schulz", "Strauß", "Straub", "äbi"]
    assert sorted(names, key=de_key) == ["äbi", "Ahrens", "Ärmel", "Mueller", "Müller", "Özdemir", "Schulz",
                                         "Straub", "Strauß", "Übel", "Zander"]
    with app.app_context():
        k = db.session.get(Kita, 1)
        for n in ("Zander", "Özdemir", "Übel", "Ahrens"):
            db.session.add(Family(name=n, kita=k))
        db.session.commit()
    h = admin.get("/admin/familien").data.decode()
    order = [n for n in ("Ahrens", "Müller", "Özdemir", "Schmidt", "Übel", "Zander") if n in h]
    assert sorted(order, key=h.index) == ["Ahrens", "Müller", "Özdemir", "Schmidt", "Übel", "Zander"]
    sel = admin.get("/admin/eintraege/neu").data.decode()
    assert sel.index(">Özdemir") < sel.index(">Schmidt") < sel.index(">Übel") < sel.index(">Zander")


def test_family_print_matches_status_mail(app, admin):
    from conftest import FakeSMTP
    h = admin.get("/admin/familien/1").data.decode()
    assert "/admin/familien/1/stand-drucken" in h and "Stand drucken" in h
    r = admin.get("/admin/familien/1/stand-drucken")
    assert r.status_code == 200 and r.mimetype == "text/html"
    page = r.data.decode()
    assert 'class="print-bar"' in page and "window.print()" in page and "@media print{.print-bar{display:none" in page
    admin.post("/admin/familien/1/mail")
    mail = FakeSMTP.sent[-1].get_body(("html",)).get_content()
    import re
    # auf Papier: QR-Code statt Link-Button, sonst gleicher Inhalt wie die Mail
    assert '<span class="print-qr"' in page and "<svg" in page and "QR-Code mit der Handy-Kamera scannen" in page
    assert "/app/login/" not in page and "Der QR-Code oben ist Ihr persönlicher Zugang" in page
    assert "/app/login/" in mail and 'class="print-qr"' not in mail
    noise = re.compile(r'<style>.*?</style>|<div class="print-bar".*?</div>|<p[^>]*>(?:(?!</p>).)*(?:print-qr|QR-Code mit der|Stunden eintragen)(?:(?!</p>).)*</p>|Der (?:QR-Code|Link) oben ist[^.]*[.]', re.S)
    norm = lambda s: " ".join(noise.sub("", s).split())  # noqa: E731
    assert norm(page) == norm(mail)                                      # übriger Inhalt identisch


def test_privacy_url_written_out_in_mail_and_print(app, admin):
    from conftest import FakeSMTP
    admin.post("/admin/familien/1/mail")
    html = FakeSMTP.sent[-1].get_body(("html",)).get_content()
    page = admin.get("/admin/familien/1/stand-drucken").data.decode()
    for doc in (html, page):
        assert 'Datenschutzhinweise: <a href="https://stunden.test/datenschutz"' in doc
        assert ">https://stunden.test/datenschutz</a>" in doc


def test_send_mail_button_only_with_address(app, admin):
    from conftest import FakeSMTP, flashes
    h = admin.get("/admin/familien/1").data.decode()            # Müller: mit Adresse
    assert "Jetzt senden" in h and "Keine E-Mail-Adresse hinterlegt" not in h
    h = admin.get("/admin/familien/2").data.decode()            # Schmidt: ohne Adresse
    assert "Jetzt senden" not in h and "Keine E-Mail-Adresse hinterlegt" in h and "/admin/familien/2/bearbeiten" in h
    n = len(FakeSMTP.sent)
    r = admin.post("/admin/familien/2/mail", follow_redirects=True)
    assert any("keine E-Mail-Adresse" in f for f in flashes(r)) and len(FakeSMTP.sent) == n
