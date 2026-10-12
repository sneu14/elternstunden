# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Anzeige für Eltern: Betrag erst ab der Hälfte des Kita-Jahres und mehr als 1 h Rückstand, bisheriges Soll auf volle Stunden aufgerundet."""
from datetime import date

import pytest

from app.calc import Period, ceil_hours, compute_status, period_for
from app.models import Family, Kita, KitaYear, WorkEntry, db


@pytest.fixture
def second_half(monkeypatch):
    """Laufendes Kita-Jahr in der zweiten Hälfte (unabhängig vom Testdatum)."""
    monkeypatch.setattr(Period, "past_half", property(lambda self: True))


def test_ceil_hours():
    assert [ceil_hours(v) for v in (0, 0.01, 1.59, 2.0, 2.0000001, 2.3)] == [0, 1, 2, 2, 2, 3]


@pytest.mark.parametrize("behind, amount_shown", [(0.5, False), (1.0, False), (1.5, True)])
def test_amount_only_when_more_than_one_hour_behind(app, second_half, behind, amount_shown):
    with app.app_context():
        k = db.session.get(Kita, 1)
        db.session.add(KitaYear(kita_id=1, start_year=period_for(k).year, hourly_rate=10))
        f = db.session.get(Family, 1)
        f.hours_override = 365  # 1 h pro Tag -> genug Soll für jeden Rückstand
        s = compute_status(f)                                 # laufendes Kita-Jahr
        assert not s.period.is_over and s.target_to_date >= 2
        s.done = s.target_to_date - behind
        assert s.show_amount is amount_shown and s.amount_to_date > 0
    # abgelaufenes Kita-Jahr: endgültiger Betrag immer sichtbar
    with app.app_context():
        db.session.add(KitaYear(kita_id=1, start_year=2024, hourly_rate=10))
        s = compute_status(db.session.get(Family, 1), start_year=2024)
        assert s.period.is_over
        s.done = s.target_to_date - 0.5
        assert s.show_amount


def test_rounded_soll():
    from types import SimpleNamespace

    from app.calc import FamilyStatus
    s = FamilyStatus(family=SimpleNamespace(), period=SimpleNamespace(), yearly_target=24, target_to_date=4.01,
                     done=3, pending=0)
    assert s.target_rounded == 5 and s.diff_rounded == -2 and s.diff == -1.01


def _family_home(app, fam_id=1):
    with app.app_context():
        tok = db.session.get(Family, fam_id).token
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.0.0.11"
    c.get(f"/app/login/{tok}")
    return c.get("/app/").data.decode()


def test_half_of_year():
    p = Period(2025, date(2025, 9, 1), date(2026, 9, 1))
    assert p.half == date(2026, 3, 1)
    assert Period(2025, date(2025, 8, 15), date(2026, 8, 15)).half == date(2026, 2, 15)
    assert Period(2025, date(2025, 9, 1), date(2026, 8, 1)).half == date(2026, 2, 15)   # 11 Monate


def test_amount_hidden_in_first_half(app, monkeypatch):
    with app.app_context():
        k = db.session.get(Kita, 1)
        db.session.add(KitaYear(kita_id=1, start_year=period_for(k).year, hourly_rate=10))
        f = db.session.get(Family, 1)
        f.hours_override = 365
        s = compute_status(f)
        s.done = s.target_to_date - 1.5
        monkeypatch.setattr(Period, "past_half", property(lambda self: False))
        assert not s.show_amount
        monkeypatch.setattr(Period, "past_half", property(lambda self: True))
        assert s.show_amount


def test_family_app_and_mail_hide_small_amounts(app, admin, second_half):
    from conftest import FakeSMTP
    with app.app_context():
        k = db.session.get(Kita, 1)
        y = period_for(k).year
        db.session.add(KitaYear(kita_id=1, start_year=y, hourly_rate=10))
        s = compute_status(db.session.get(Family, 1))
        # so viele Stunden eintragen, dass höchstens 1 h Rückstand bleibt
        done = max(0.0, round(s.target_to_date - 0.5, 2))
        if done:
            db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=done, description="x", status="approved"))
        db.session.commit()
        s = compute_status(db.session.get(Family, 1))
        assert s.deficit <= 1
    h = _family_home(app)
    assert "Betrag nach bisherigem Stand" not in h and "Fälliger Betrag" not in h
    admin.post("/admin/familien/1/mail")
    assert "Betrag nach bisherigem Stand" not in FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    # mehr als 1 h Rückstand -> Betrag sichtbar (Stunden wieder entfernen, Soll künstlich erhöhen)
    with app.app_context():
        WorkEntry.query.delete()
        db.session.get(Family, 1).hours_override = 2000
        db.session.commit()
        s = compute_status(db.session.get(Family, 1))
    if s.deficit > 1:
        assert "Betrag nach bisherigem Stand" in _family_home(app)
        admin.post("/admin/familien/1/mail")
        assert "Betrag nach bisherigem Stand" in FakeSMTP.sent[-1].get_body(("plain",)).get_content()


def test_family_app_shows_rounded_soll(app):
    with app.app_context():
        s = compute_status(db.session.get(Family, 1))
    h = _family_home(app)
    shown = int(s.target_rounded)
    assert f"<b>{shown}</b><span>Soll bis jetzt</span>" in h


def test_poster_and_board_round_soll_up(app):
    from app.poster import kita_summary
    with app.app_context():
        d = kita_summary(db.session.get(Kita, 1))
        assert d["soll_bisher"] == int(d["soll_bisher"]) and d["diff"] == round(d["total"] - d["soll_bisher"], 2)
