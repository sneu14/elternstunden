# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Zeitplan für Monatsversand und Buchung der festen Tätigkeiten (Einstellungen + Scheduler)."""
import importlib
from datetime import date, datetime

import pytest

from app.models import FixedAssignment, FixedTask, WorkEntry, db
from conftest import flashes


def test_schedule_defaults_and_save(app, admin):
    h = admin.get("/admin/einstellungen").data.decode()
    assert 'id="schedule"' in h and 'value="0 7 1 * *"' in h and 'value="5 0 * * *"' in h and "nächste Termine" in h
    r = admin.post("/admin/einstellungen", data={"action": "schedule", "mail_cron": " 30  6 2 * * ",
                                                 "fixed_cron": "0 1 1 * *"}, follow_redirects=True)
    assert any("Zeitplan gespeichert" in f for f in flashes(r))
    with app.app_context():
        from app.settings import schedule_config
        assert schedule_config() == {"mail": "30 6 2 * *", "fixed": "0 1 1 * *", "backup": "30 2 * * *"}
    assert "<code>30 6 2 * *</code>" in admin.get("/admin/einstellungen").data.decode()


@pytest.mark.parametrize("mail, fixed, msg", [("0 7 32 * *", "5 0 * * *", "Monatsversand: ungültiger"),
                                              ("0 7 1 * *", "5 0 * *", "genau fünf Felder"),
                                              ("jeden Montag", "5 0 * * *", "Monatsversand")])
def test_schedule_rejects_invalid(app, admin, mail, fixed, msg):
    r = admin.post("/admin/einstellungen", data={"action": "schedule", "mail_cron": mail, "fixed_cron": fixed},
                   follow_redirects=True)
    assert any(msg in f for f in flashes(r))
    with app.app_context():
        from app.settings import schedule_config
        assert schedule_config()["mail"] == "0 7 1 * *"          # nichts gespeichert


def test_monthly_mail_books_fixed_tasks_first(app):
    from conftest import FakeSMTP

    from app.mailer import send_monthly
    with app.app_context():
        t = FixedTask(title="Hausmeister", hours_per_month=2, active=True)
        db.session.add(t)
        db.session.flush()
        db.session.add(FixedAssignment(fixed_task_id=t.id, family_id=1, start_month=date.today().replace(day=1)))
        db.session.commit()
        send_monthly()
        assert WorkEntry.query.filter_by(family_id=1, source="auto").count() == 1
    body = FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    assert "Hausmeister (feste Tätigkeit" in body                       # schon in der Mail enthalten


@pytest.fixture
def scheduler_mod(app, monkeypatch):
    """app.scheduler mit der Test-App statt einer eigenen (die Modul-App würde eine eigene DB öffnen)."""
    import app.scheduler as mod
    mod = importlib.reload(mod)
    monkeypatch.setattr(mod, "app", app)
    return mod


class FakeSched:
    def __init__(self):
        self.jobs = {}

    def get_job(self, jid):
        return self.jobs.get(jid)

    def add_job(self, func, trigger, id, **kw):  # noqa: A002
        self.jobs[id] = trigger

    def reschedule_job(self, jid, trigger):
        self.jobs[jid] = trigger

    def remove_job(self, jid):
        del self.jobs[jid]


def test_scheduler_applies_changed_schedule(app, scheduler_mod):
    sched = FakeSched()
    cur = scheduler_mod.apply_schedule(sched, {})
    assert cur == {"mail": "0 7 1 * *", "fixed": "5 0 * * *", "backup": "30 2 * * *"}
    assert set(sched.jobs) == {"mail", "fixed", "backup"}
    first = sched.jobs["mail"]
    with app.app_context():
        from app.models import Setting
        db.session.merge(Setting(key="SCHEDULE_MAIL_CRON", value="15 8 3 * *"))
        db.session.merge(Setting(key="SCHEDULE_FIXED_CRON", value="kaputt"))   # z.B. von Hand in der DB
        db.session.commit()
    cur = scheduler_mod.apply_schedule(sched, cur)
    assert cur == {"mail": "15 8 3 * *", "fixed": "5 0 * * *", "backup": "30 2 * * *"}  # ungültiger bleibt beim alten
    assert sched.jobs["mail"] is not first


def test_mail_catch_up_only_shortly_after_due_date(app, scheduler_mod):
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(app.config["TIMEZONE"])
    due = scheduler_mod.mail_due_since
    assert due("0 7 1 * *", 3, now=datetime(2026, 10, 2, 12, 0, tzinfo=tz))       # 1. um 7 Uhr verpasst
    assert not due("0 7 1 * *", 3, now=datetime(2026, 10, 10, 12, 0, tzinfo=tz))  # zu lange her
    assert not due("0 7 15 * *", 3, now=datetime(2026, 10, 2, 12, 0, tzinfo=tz))  # Versand erst am 15.
    assert not due("0 7 1 * *", 3, now=datetime(2026, 10, 1, 6, 0, tzinfo=tz))    # noch nicht fällig
