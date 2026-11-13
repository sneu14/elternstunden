# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Beispieldaten: drei Kita-Jahre, Familien in allen Varianten, positive und negative Überträge."""
import pytest

from app.calc import available_years, compute_statuses, period_for
from app.demo import DemoError, load_demo
from app.models import Family, FamilyYear, FixedBooking, Task, WorkEntry, db, the_kita


@pytest.fixture
def empty(app):
    """Datenbank ohne Familien (die Test-Fixture legt sonst zwei an)."""
    with app.app_context():
        Family.query.delete()
        db.session.commit()
    return app


def test_demo_data_covers_all_variants(empty):
    with empty.app_context():
        r = load_demo()
        assert r["families"] == 16 and r["groups"] == 5 and r["fixed"] == 3
        cur = period_for(the_kita()).year
        assert set(available_years()) >= {cur - 2, cur - 1, cur}
        # Überträge in beide Richtungen, aus dem Jahresabschluss und von Hand
        rows = FamilyYear.query.filter(FamilyYear.carry_in.isnot(None)).all()
        assert any(r.carry_in > 0 and not r.carry_manual for r in rows)
        assert any(r.carry_in < 0 for r in rows) and all(r.carry_in >= -5 for r in rows)
        assert any(r.carry_manual for r in rows)
        assert r["carry_pos"] > 0 and r["carry_neg"] > 0
        # Stand im laufenden Jahr: deutlich zurück bis weit über dem Soll
        current = compute_statuses(Family.query.all())
        assert {s.status for s in current if s.member_days} >= {"green", "red"}
        assert any(s.diff > 5 for s in current) and any(s.diff < -3 for s in current)
        # vergangene Jahre: Rückstand über der Grenze wird abgerechnet, darunter nicht
        prev = compute_statuses(Family.query.all(), start_year=cur - 1)
        assert any(s.amount_to_date > 0 for s in prev) and any(s.deficit_carry > 0 for s in prev)
        # Ein-/Austritte, inaktive Familie, eigenes Kontingent, Gruppen
        fams = {f.name: f for f in Family.query.all()}
        assert fams["Koch"].entry_date and fams["Richter"].exit_date and not fams["Richter"].active
        assert fams["Becker"].yearly_hours == 10 and len(fams["Schmidt"].tags) == 2
        # Einträge in allen Status und Herkünften, feste Tätigkeiten gebucht, Tätigkeiten in allen Zuständen
        assert {e.status for e in WorkEntry.query} == {"approved", "pending", "rejected"}
        assert {e.source for e in WorkEntry.query} == {"family", "admin", "import", "auto"}
        assert FixedBooking.query.count() > 12
        assert {t.status for t in Task.query} == {"open", "booked", "done"}
        assert any(t.visible_from for t in Task.query) and any(t.tags for t in Task.query)


def test_demo_only_into_empty_database(app):
    with app.app_context(), pytest.raises(DemoError, match="bereits Familien"):
        load_demo()


def test_cli(empty):
    runner = empty.test_cli_runner()
    r = runner.invoke(args=["demo-data"])
    assert r.exit_code == 0 and "Beispieldaten geladen: 16 Familien" in r.output
    r = runner.invoke(args=["demo-data"])
    assert r.exit_code != 0 and "bereits Familien" in r.output
    r = runner.invoke(args=["init-db", "--demo"])
    assert "übersprungen" in r.output


def test_demo_pages_render(empty, admin):
    with empty.app_context():
        load_demo()
        cur = period_for(the_kita()).year
    for url in ["/admin/", "/admin/familien", "/admin/stunden", "/admin/freigaben", "/admin/taetigkeiten",
                "/admin/feste-taetigkeiten", "/admin/kitas", f"/admin/familien?jahr={cur - 2}",
                f"/admin/kitas/1/jahre/{cur - 1}/abschluss", "/admin/aushang.pdf"]:
        assert admin.get(url).status_code == 200, url
