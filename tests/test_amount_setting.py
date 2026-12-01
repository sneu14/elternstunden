# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Einstellung "Betrag für Eltern": aus oder ab einem Monat des Kita-Jahres (Mail, Ausdruck, Eltern-App)."""
from datetime import date

import pytest

from app.calc import compute_status, period_for
from app.models import Family, Kita, KitaYear, Setting, db
from conftest import FakeSMTP, flashes


@pytest.fixture
def behind(app):
    """Familie Müller deutlich im Rückstand, mit Betrag pro Stunde."""
    with app.app_context():
        k = db.session.get(Kita, 1)
        db.session.add(KitaYear(kita_id=1, start_year=period_for(k).year, hourly_rate=10))
        db.session.get(Family, 1).hours_override = 2000
        db.session.commit()
        assert compute_status(db.session.get(Family, 1)).deficit > 1
    return app


def months_since_start(app):
    with app.app_context():
        p = period_for(db.session.get(Kita, 1))
    t = date.today()
    return (t.year - p.start.year) * 12 + t.month - p.start.month


def show(app):
    with app.app_context():
        from flask import g
        g.pop("amount_from", None)
        return compute_status(db.session.get(Family, 1)).show_amount


def test_choices_and_default(app, admin):
    h = admin.get("/admin/einstellungen").data.decode()
    assert 'id="amount_from"' in h and "nicht anzeigen" in h and "von Beginn an (September)" in h
    assert '<option value="6" selected>ab März (Standard: Hälfte des Kita-Jahres)</option>' in h


def test_month_setting_controls_display(behind, admin):
    m = months_since_start(behind)
    admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": "0"})     # von Beginn an
    assert show(behind)
    admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": str(m)})  # ab diesem Monat
    assert show(behind)
    if m < 11:
        admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": str(m + 1)})  # erst nächsten Monat
        assert not show(behind)
    h = admin.get("/admin/einstellungen").data.decode()
    assert f'<option value="{min(m + 1, 11) if m < 11 else m}" selected>' in h


def test_off_hides_amount_in_mail_print_and_app(behind, admin):
    admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": "0"})
    admin.post("/admin/familien/1/mail")
    assert "Betrag nach bisherigem Stand" in FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    r = admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": "off"}, follow_redirects=True)
    assert any("Anzeige der Beträge gespeichert" in f for f in flashes(r))
    assert not show(behind)
    admin.post("/admin/familien/1/mail")
    mail = FakeSMTP.sent[-1]
    assert "Betrag" not in mail.get_body(("plain",)).get_content()
    assert "Betrag nach bisherigem Stand" not in mail.get_body(("html",)).get_content()
    assert "Betrag nach bisherigem Stand" not in admin.get("/admin/familien/1/stand-drucken").data.decode()
    with behind.app_context():
        tok = db.session.get(Family, 1).token
    c = behind.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.4.4.4"
    c.get(f"/app/login/{tok}")
    assert "Betrag nach bisherigem Stand" not in c.get("/app/").data.decode()
    # Admin sieht den Betrag weiterhin
    assert "Betrag nach bisherigem Stand" in admin.get("/admin/familien/1").data.decode()


def test_off_also_hides_final_amount(behind, admin):
    with behind.app_context():
        k = db.session.get(Kita, 1)
        y = period_for(k).year - 1
        db.session.add(KitaYear(kita_id=1, start_year=y, hourly_rate=10))
        db.session.commit()
        from flask import g
        g.pop("amount_from", None)
        assert compute_status(db.session.get(Family, 1), start_year=y).show_amount
    admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": "off"})
    with behind.app_context():
        from flask import g
        g.pop("amount_from", None)
        assert not compute_status(db.session.get(Family, 1), start_year=y).show_amount


def test_invalid_value_rejected(app, admin):
    r = admin.post("/admin/einstellungen", data={"action": "amount", "amount_from": "13"}, follow_redirects=True)
    assert any("Ungültige Auswahl" in f for f in flashes(r))
    with app.app_context():
        assert db.session.get(Setting, "AMOUNT_FROM") is None
