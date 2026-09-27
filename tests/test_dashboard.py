# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
"""Übersichtsseite: Tabelle „Größter Rückstand“ und „Letzte 7 Tage“."""
from datetime import date, timedelta

from app.calc import period_for
from app.models import Family, Kita, Tag, WorkEntry, db


def _entry(fid, days_ago, hours, desc, status="approved"):
    db.session.add(WorkEntry(family_id=fid, work_date=date.today() - timedelta(days=days_ago), hours=hours,
                             description=desc, status=status))


def test_last_7_days(app, admin):
    with app.app_context():
        _entry(1, 0, 2, "Heute gemacht")
        _entry(2, 6, 1.5, "Vor sechs Tagen")
        _entry(1, 7, 3, "Zu alt")
        _entry(2, 1, 1, "Noch offen", status="pending")
        _entry(2, 2, 4, "Abgelehnt", status="rejected")
        db.session.commit()
    h = admin.get("/admin/").data.decode()
    assert "Letzte 7 Tage" in h
    assert "Heute gemacht" in h and "Vor sechs Tagen" in h and "Noch offen" in h
    assert "Zu alt" not in h and "Abgelehnt" not in h
    assert "<b>3,5 h</b> freigegeben" in h and "<b>1 h</b> offen" in h and "2 Familien" in h
    # neueste zuerst
    assert h.index("Heute gemacht") < h.index("Noch offen") < h.index("Vor sechs Tagen")


def test_last_7_days_respects_group_filter(app, admin):
    with app.app_context():
        t = Tag(name="Garten", color="#43a047")
        fam = db.session.get(Family, 1)
        fam.tags.append(t)
        _entry(1, 1, 2, "Hecke schneiden")
        _entry(2, 1, 1, "Protokoll schreiben")
        db.session.commit()
        tid = t.id
    h = admin.get(f"/admin/?gruppe={tid}").data.decode()
    assert "Hecke schneiden" in h and "Protokoll schreiben" not in h


def test_last_7_days_empty(admin):
    assert "In den letzten 7 Tagen wurden keine Stunden eingetragen." in admin.get("/admin/").data.decode()


def test_backlog_table_wide_with_amount(app, admin):
    with app.app_context():
        y = period_for(db.session.get(Kita, 1)).year - 1
        from app.models import KitaYear
        db.session.add(KitaYear(kita_id=1, start_year=y, hourly_rate=10))
        db.session.commit()
    h = admin.get(f"/admin/?jahr={y}").data.decode()  # Vorjahr: volles Soll, niemand hat Stunden
    start = h.index("Größter Rückstand")
    section = h[start:h.index("Familien nach Status")]
    assert 'class="grid grid-wide"' in h
    assert "<th class=\"num\">Betrag</th>" in section and "240,00 €" in section and "Deutlich im Rückstand" in section
    assert "Alle Familien nach Rückstand" in section
