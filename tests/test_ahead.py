# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Kennzahl: wie viele Familien wie viele Stunden über ihrem Soll bis heute liegen."""
import io
import re
from datetime import date

import pypdf

from app.calc import ahead_summary, compute_status
from app.models import Family, Kita, WorkEntry, db
from app.poster import ahead_text


def _add(fid, hours):
    db.session.add(WorkEntry(family_id=fid, work_date=date.today(), hours=hours, description="x", status="approved"))


def test_ahead_summary_counts_only_families_above_soll(app):
    with app.app_context():
        k = db.session.get(Kita, 1)
        db.session.add(Family(name="Meyer", kita=k))
        db.session.commit()
        soll = compute_status(db.session.get(Family, 1)).target_to_date
        _add(1, soll + 3)          # 3 h über dem Soll
        _add(2, soll + 1.5)        # 1,5 h über dem Soll
        # Familie 3 ohne Stunden: unter dem Soll
        db.session.commit()
        from app.calc import families_for_year
        a = ahead_summary(families_for_year(1))
        assert a == {"count": 2, "hours": 4.5}
        assert ahead_text(a) == "2 Familien haben schon zusammen 4,5 Stunden mehr geleistet als geplant – vielen Dank!"
        assert ahead_text({"count": 1, "hours": 2}).startswith("1 Familie hat schon zusammen 2 Stunden")
        assert ahead_text({"count": 0, "hours": 0}) == ""


def test_ahead_shown_in_overview_board_and_poster(app, admin):
    with app.app_context():
        soll = compute_status(db.session.get(Family, 1)).target_to_date
        _add(1, soll + 2)
        db.session.commit()
    h = admin.get("/admin/").data.decode()
    kpis = h[h.index('<div class="kpis">'):h.index('<div class="grid grid-2">')]
    assert re.search(r">1</div>\s*<div class=\"l\">Familien über dem Soll, zusammen 2 h", kpis)
    text = " ".join(" ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(admin.get("/admin/aushang.pdf").data)).pages).split())
    assert "1 Familie hat schon zusammen 2 Stunden mehr geleistet als geplant" in text
    admin.post("/admin/einstellungen", data={"action": "board_new"})
    link = re.search(r'href="(/anzeige/[A-Za-z0-9_-]+)"', admin.get("/admin/einstellungen").data.decode()).group(1)
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = "10.9.0.5"
    assert "1 Familie hat schon zusammen 2 Stunden mehr geleistet" in c.get(link).data.decode()


def test_no_ahead_line_for_parents_when_nobody_ahead(app, admin):
    text = " ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(admin.get("/admin/aushang.pdf").data)).pages)
    assert "mehr geleistet als geplant" not in text
    assert "Familien über dem Soll, zusammen 0 h" in admin.get("/admin/").data.decode()  # Übersicht: Kachel immer


def test_series_split_hours_of_families_above_soll(app, admin):
    import json

    from app.calc import families_for_year, monthly_series
    with app.app_context():
        soll = compute_status(db.session.get(Family, 1)).target_to_date
        _add(1, soll + 2)                     # Familie 1 über dem Soll
        _add(2, 0.5)                          # Familie 2 darunter
        db.session.commit()
        s = monthly_series(families_for_year(1), net=True)
        i = s["current"]
        # grün nur der Überschuss (2 h), der Rest blau
        assert s["ist_ahead"][i] == 2 and s["ist"][i] == round(soll + 2.5, 2)
        assert s["ist_ahead_cum"][i] == s["ahead_total"] == 2
        assert s["ahead_total"] == ahead_summary(families_for_year(1))["hours"]   # = Kennzahl
        assert all(v is None for v in s["ist_ahead_cum"][i + 1:])
        assert s["ahead_share"] == round(100 * 2 / (soll + 2.5))
    h = admin.get("/admin/").data.decode()
    assert "davon Stunden über dem Soll" in h and "übrige Stunden" in h and f"({s['ahead_share']} % aller Stunden)" in h
    assert json.loads(re.search(r"const S = (\{.*?\});", h).group(1))["ahead_total"] == s["ahead_total"]


def test_surplus_goes_to_latest_months(app):
    """Überschuss wird den zuletzt geleisteten Stunden zugerechnet."""
    from types import SimpleNamespace

    from app.calc import FamilyStatus, Period, monthly_series
    p = Period(2026, date(2026, 8, 1), date(2027, 8, 1))
    fam = SimpleNamespace(id=999, yearly_hours=24, entry_date=None, exit_date=None)
    s = FamilyStatus(family=fam, period=p, yearly_target=24, target_to_date=0, done=0, pending=0,
                     monthly={"2026-08": 5.0, "2026-09": 3.0})
    s.target_to_date = 4.0             # Soll bis heute 4 h, geleistet 8 h -> 4 h darüber
    s.done = 8.0
    with app.app_context():
        out = monthly_series([s], ref=date(2026, 9, 30), net=True)
    assert out["ist_ahead"][:2] == [1.0, 3.0]          # September ganz, August 1 h
    assert out["ahead_total"] == 4.0


def test_poster_draws_green_band_over_several_months(app, admin):
    from datetime import timedelta
    with app.app_context():
        k = db.session.get(Kita, 1)
        start = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1)  # Kita-Jahr seit Vormonat
        k.year_start_month = start.month
        db.session.add(WorkEntry(family_id=1, work_date=start + timedelta(days=3), hours=20, description="a", status="approved"))
        _add(1, 5)
        db.session.commit()
    text = " ".join(" ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(admin.get("/admin/aushang.pdf").data)).pages).split())
    assert "davon über dem Soll" in text


def test_forecast_for_hours_without_surplus(app):
    from types import SimpleNamespace

    from app.calc import FamilyStatus, Period, monthly_series
    p = Period(2026, date(2026, 8, 1), date(2027, 8, 1))
    fam = SimpleNamespace(id=999, yearly_hours=24, entry_date=None, exit_date=None)
    s = FamilyStatus(family=fam, period=p, yearly_target=24, target_to_date=4.0, done=8.0, pending=0,
                     monthly={"2026-08": 5.0, "2026-09": 3.0})
    with app.app_context():
        out = monthly_series([s], ref=date(2026, 9, 30), net=True)
    i = out["current"]
    assert out["proj_base"][i] == out["ist_base_cum"][i] == 4.0              # startet an der Untergrenze
    assert out["proj_base"][-1] == round(4.0 / 61 * 365, 2)                 # gleiches Tempo bis Jahresende
    assert out["proj"][-1] == out["forecast"] == round(8.0 / 61 * 365, 2)
    assert all(v is None for v in out["proj_base"][:i])
