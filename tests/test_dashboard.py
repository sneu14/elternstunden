# SPDX-License-Identifier: GPL-2.0-or-later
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


def test_charts_exclude_carry(app, admin):
    import json
    import re
    from app.calc import close_year
    with app.app_context():
        k = db.session.get(Kita, 1)
        y = period_for(k).year
        db.session.add(WorkEntry(family_id=1, work_date=date(y - 1, 10, 5), hours=30, description="Vorjahr", status="approved"))
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=2, description="heute", status="approved"))
        db.session.commit()
        close_year(k, y - 1, "test")  # 6 h Übertrag ins aktuelle Jahr
    h = admin.get("/admin/").data.decode()
    series = json.loads(re.search(r"const S = (\{.*?\});", h).group(1))
    assert series["carry_total"] == 0 and not any(series["carry"])  # keine Übertrag-Reihe
    assert max(v for v in series["ist_cum"] if v is not None) == 2  # nur geleistete Stunden
    assert sum(series["ist"]) == 2
    with app.app_context():
        from app.calc import families_for_year
        statuses = families_for_year(1, y)
        gross = sum(s.yearly_target for s in statuses)
    # kumuliertes Soll = Summe der Jahressolls abzüglich 6 h Übertrag, Monats-Soll passend dazu
    assert abs(series["soll_cum"][-1] - (gross - 6)) < 0.05
    assert abs(sum(series["soll"]) - (gross - 6)) < 0.05
    assert "Soll abzgl. 6 h Übertrag" in h and "davon Übertrag aus Vorjahr" not in h
    # ohne net=True zählt der Übertrag weiterhin im ersten Monat zum Ist
    with app.app_context():
        from app.calc import monthly_series
        assert monthly_series(families_for_year(1, y))["carry_total"] == 6


def test_statistics_include_carry(app, admin):
    from app.calc import close_year
    with app.app_context():
        k = db.session.get(Kita, 1)
        y = period_for(k).year
        db.session.add(Kita(name="Regenbogen"))
        t = Tag(name="Garten", color="#43a047")
        fam = db.session.get(Family, 1)
        fam.tags.append(t)
        db.session.add(WorkEntry(family_id=1, work_date=date(y - 1, 10, 5), hours=30, description="Vorjahr", status="approved"))
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=2, description="heute", status="approved"))
        db.session.commit()
        close_year(k, y - 1, "test")  # 6 h Übertrag
        from app.models import Family as F
        db.session.add(F(name="Dritte", kita=db.session.get(Kita, 2)))  # zweite Kita -> Tabelle "Nach Kita"
        db.session.commit()
    h = admin.get("/admin/").data.decode()
    kpis = h[h.index('<div class="kpis">'):h.index('<div class="grid grid-2">')]
    assert '<div class="v">2</div><div class="l">geleistete Stunden</div>' in kpis  # ohne Übertrag
    assert "Jahressoll abzgl. Übertrag" in kpis
    assert '<div class="v">6</div><div class="l">Übertrag aus dem Vorjahr' in kpis   # eigene Kachel
    kita = h[h.index("<h2>Nach Kita</h2>"):]
    assert "Ist inkl. Übertrag" in kita and "davon Übertrag" in kita
    gruppe = h[h.index("<h2>Nach Gruppe</h2>"):]
    assert "davon Übertrag" in gruppe and '<td class="num">8</td>' in gruppe and '<td class="num">6</td>' in gruppe


def test_cumulative_soll_matches_kpi_difference(app, admin):
    """Letzter Ist-Punkt minus Soll-Kurve an derselben Stelle = Differenz der Kennzahlen:
    der laufende Monat zählt erst nach seinem Abschluss zum Soll."""
    import json
    import re
    from datetime import timedelta

    from app.calc import families_for_year, monthly_series
    with app.app_context():
        k = db.session.get(Kita, 1)
        # Kita-Jahr hat vor gut einem Monat begonnen -> ein abgeschlossener Monat plus laufender Monat
        start = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1)
        k.year_start_month = start.month
        db.session.add(WorkEntry(family_id=1, work_date=start + timedelta(days=3), hours=1.5, description="a", status="approved"))
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=1.5, description="b", status="approved"))
        db.session.commit()
        statuses = families_for_year(1)
        soll_bisher = sum(s.net_target_to_date for s in statuses)
        ist = sum(s.done for s in statuses)
        series = monthly_series(statuses, net=True)
    i = series["current"]
    assert i is not None and series["ist_cum"][i] == ist
    assert abs(series["soll_cum"][i] - soll_bisher) < 0.05          # Soll nur abgeschlossener Monate
    assert series["soll_cum"][-1] > series["soll_cum"][i]            # danach der volle Plan
    h = admin.get("/admin/").data.decode()
    assert json.loads(re.search(r"const S = (\{.*?\});", h).group(1))["current"] == i


def test_forecast_extrapolates_to_year_end(app, admin):
    import json
    import re

    from app.calc import FORECAST_MIN_DAYS, compute_statuses, monthly_series
    from app.models import Family
    with app.app_context():
        db.session.add(WorkEntry(family_id=1, work_date=date(2025, 9, 20), hours=6, description="a", status="approved"))
        db.session.commit()
        fams = Family.query.order_by(Family.id).all()
        ref = date(2025, 10, 30)  # 60 Tage seit 1.9. (einschließlich heute)
        s = monthly_series(compute_statuses(fams, ref=ref, start_year=2025), ref=ref, net=True)
        assert s["forecast"] == round(6 / 60 * 365, 2)                      # bisheriges Tempo bis Jahresende
        assert s["forecast_pct"] == round(100 * s["forecast"] / s["soll_cum"][-1])
        i = s["current"]
        assert s["proj"][:i] == [None] * i and s["proj"][i] == s["ist_cum"][i] == 6
        assert s["proj"][-1] == s["forecast"]
        # zu früh im Jahr: keine Hochrechnung
        early = date(2025, 9, FORECAST_MIN_DAYS - 1)
        s = monthly_series(compute_statuses(fams, ref=early, start_year=2025), ref=early, net=True)
        assert s["forecast"] is None and not any(s["proj"])
    h = admin.get("/admin/").data.decode()
    series = json.loads(re.search(r"const S = (\{.*?\});", h).group(1))
    if series["forecast_pct"] is not None:
        assert f'{series["forecast_pct"]} %</div>' in h and "des Jahressolls bis Jahresende erreichbar" in h


def test_daily_cumulative_curve_without_kink(app):
    """Verlauf mit Tageswerten: Soll steigt gleichmäßig (kein Knick im laufenden Monat), Stand heute passt zu
    den Kennzahlen, die Achse wird nur an Monatsanfängen beschriftet."""
    from app.calc import families_for_year, monthly_series, period_for
    with app.app_context():
        k = db.session.get(Kita, 1)
        p = period_for(k)
        db.session.add(WorkEntry(family_id=1, work_date=date.today(), hours=3, description="x", status="approved"))
        db.session.commit()
        statuses = families_for_year(1)
        d = monthly_series(statuses, net=True)["daily"]
    n = (p.end - p.start).days
    assert len(d["soll"]) == len(d["labels"]) == n + 1 and d["soll"][0] == 0
    steps = {round(b - a, 2) for a, b in zip(d["soll"], d["soll"][1:])}
    assert max(steps) - min(steps) <= 0.011                       # gleichmäßige Tagesschritte (nur Rundung)
    t = d["today"]
    assert t == (date.today() - p.start).days
    assert abs(d["soll"][t] - sum(s.net_target_to_date for s in statuses)) < 0.05   # = Soll bis heute
    assert d["ist"][t] == sum(s.done for s in statuses) and d["ist"][t + 1:] == [None] * (n - t)
    assert d["ticks"][0] == [0, d["ticks"][0][1]] and all(
        date.fromordinal(p.start.toordinal() + i).day == 1 for i, _ in d["ticks"][1:])
