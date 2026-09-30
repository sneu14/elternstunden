# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Zeitraum für das Eintragen durch Eltern; Legende statt Status-Spalte."""
from datetime import date, timedelta

from app.models import Family, Kita, Task, WorkEntry, db
from conftest import flashes


def fam(app, fid=1, ip="10.0.0.1"):
    with app.app_context():
        tok = db.session.get(Family, fid).token
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    c.get(f"/app/login/{tok}")
    return c


def submit(c, days_ago, hours="1"):
    d = (date.today() - timedelta(days=days_ago)).isoformat()
    return c.post("/app/", data={"work_date": d, "hours": hours, "description": f"vor {days_ago} Tagen"}, follow_redirects=True)


def test_default_21_days_back_and_no_future(app):
    c = fam(app)
    assert "eingereicht" in submit(c, 21).data.decode()
    r = submit(c, 22)
    assert any("nur für die letzten 21 Tage" in f for f in flashes(r))
    r = submit(c, -1)
    assert any("Zukunft" in f for f in flashes(r))
    h = c.get("/app/").data.decode()
    assert f'min="{(date.today() - timedelta(days=21)).isoformat()}"' in h and "bis 21 Tage rückwirkend" in h
    with app.app_context():
        assert WorkEntry.query.count() == 1


def test_days_back_configurable_per_kita(app, admin):
    r = admin.post("/admin/kitas", data={"id": "1", "name": "Sonnenschein", "yearly_hours": "24", "year_start_month": "9",
                                         "entry_days_back": "7"}, follow_redirects=True)
    assert any("gespeichert" in f for f in flashes(r))
    with app.app_context():
        assert db.session.get(Kita, 1).days_back == 7
    assert 'name="entry_days_back" min="0" max="365" step="1" required\n             value="7"' in admin.get("/admin/kitas").data.decode()
    c = fam(app)
    assert "eingereicht" in submit(c, 7).data.decode()
    assert any("nur für die letzten 7 Tage" in f for f in flashes(submit(c, 8)))
    r = admin.post("/admin/kitas", data={"id": "1", "name": "Sonnenschein", "yearly_hours": "24", "year_start_month": "9",
                                         "entry_days_back": "400"}, follow_redirects=True)
    assert any("0 bis 365" in f for f in flashes(r))


def test_limit_applies_to_task_completion_not_admin(app, admin):
    with app.app_context():
        db.session.add(Task(title="T", status="booked", family_id=1))
        db.session.commit()
        tid = Task.query.one().id
    c = fam(app)
    old = (date.today() - timedelta(days=30)).isoformat()
    r = c.post(f"/app/taetigkeiten/{tid}/erledigt", data={"work_date": old, "hours": "1"}, follow_redirects=True)
    assert any("nur für die letzten 21 Tage" in f for f in flashes(r))
    # Verwaltung darf weiterhin rückwirkend erfassen
    r = admin.post("/admin/eintraege/neu", data={"family_id": "1", "work_date": old, "hours": "1", "description": "nachgetragen"})
    assert r.status_code == 302
    with app.app_context():
        assert WorkEntry.query.filter_by(description="nachgetragen").count() == 1


def test_migration_adds_column_to_existing_db(app):
    from sqlalchemy import inspect, text
    from app.cli import migrate_columns
    with app.app_context():
        # Spalte in einer "alten" Tabelle nachstellen: Tabelle ohne Spalte neu anlegen
        db.session.execute(text("CREATE TABLE kita_old AS SELECT id, name FROM kita"))
        db.session.commit()
        from app import cli
        cli.COLUMN_MIGRATIONS.append(("kita_old", "entry_days_back", "INTEGER"))
        try:
            migrate_columns()
            migrate_columns()  # idempotent
            cols = {c["name"] for c in inspect(db.engine).get_columns("kita_old")}
            assert "entry_days_back" in cols
        finally:
            cli.COLUMN_MIGRATIONS.pop()


def test_status_column_replaced_by_legend(app, admin):
    for url in ["/admin/familien", "/admin/?jahr=2025"]:
        h = admin.get(url).data.decode()
        assert "<th>Status</th>" not in h, url
        assert 'class="legend"' in h and "Im Plan: Rückstand" in h and "Deutlich im Rückstand: &gt;" in h, url
