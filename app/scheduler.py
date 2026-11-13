# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Eigener Prozess (Container 'scheduler') für den monatlichen Mailversand, die Buchung fester Tätigkeiten und
die nächtliche Sicherung ins Dateisystem.

Der Zeitplan (Cron-Ausdrücke) wird in den Einstellungen gepflegt; der Scheduler prüft jede Minute,
ob er sich geändert hat, und übernimmt ihn ohne Neustart.
"""
import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler

from . import create_app
from .mailer import send_monthly

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
app = create_app()
# misfire_grace_time: falls der Container zum Zeitpunkt kurz nicht lief, wird bis 12h später nachgeholt
JOB_OPTS = {"misfire_grace_time": 12 * 3600, "coalesce": True}


def job():
    with app.app_context():
        send_monthly()  # bucht vorher die fälligen festen Tätigkeiten


def fixed_job():
    from .fixed import book_fixed
    with app.app_context():
        book_fixed()


def backup_job():
    from .backup import write_backup
    with app.app_context():
        try:
            path, size, removed = write_backup()
            logging.info("Sicherung geschrieben: %s (%s Bytes, %s alte gelöscht)", path, size, removed)
        except OSError as e:
            logging.error("Sicherung fehlgeschlagen: %s", e)


def cleanup_job():
    from .security import cleanup
    with app.app_context():
        cleanup()


def _schedule():
    from .settings import schedule_config
    with app.app_context():
        return schedule_config()


def _trigger(expr):
    from .settings import cron_trigger
    with app.app_context():
        return cron_trigger(expr)


def apply_schedule(sched, current):
    """Zeitplan aus den Einstellungen übernehmen, falls geändert. Gibt den aktiven Zeitplan zurück."""
    try:
        wanted = _schedule()
    except Exception:  # noqa: BLE001 – z.B. Datenbank kurz nicht erreichbar
        logging.exception("Zeitplan konnte nicht gelesen werden")
        return current
    from .settings import OFF
    for key, func, name in (("mail", job, "Monatsversand"), ("fixed", fixed_job, "Buchung feste Tätigkeiten"),
                            ("backup", backup_job, "Sicherung")):
        if current.get(key) == wanted[key]:
            continue
        if wanted[key] == OFF:
            if sched.get_job(key):
                sched.remove_job(key)
            logging.info("Zeitplan %s: aus", name)
            continue
        try:
            trig = _trigger(wanted[key])
        except ValueError:
            logging.error("Ungültiger Zeitplan für %s: %r – bisheriger bleibt aktiv", name, wanted[key])
            wanted[key] = current.get(key)
            continue
        if sched.get_job(key):
            sched.reschedule_job(key, trigger=trig)
        else:
            sched.add_job(func, trig, id=key, **JOB_OPTS)
        logging.info("Zeitplan %s: '%s' (%s)", name, wanted[key], app.config["TIMEZONE"])
    return wanted


def _catchup_days():
    from .settings import runtime
    with app.app_context():
        return int(runtime("MAIL_CATCHUP_DAYS"))


def mail_due_since(expr, days, now=None):
    """True, wenn nach dem Zeitplan in den letzten `days` Tagen ein Versandtermin lag."""
    trig = _trigger(expr)
    now = now or datetime.now(trig.timezone)
    fire = trig.get_next_fire_time(None, now - timedelta(days=days))
    return bool(fire and fire <= now)


def main():
    from .security import check_production_config
    check_production_config(app)
    sched = BlockingScheduler(timezone=app.config["TIMEZONE"])
    state = {"schedule": apply_schedule(sched, {})}

    def watch():
        state["schedule"] = apply_schedule(sched, state["schedule"])

    sched.add_job(watch, "interval", minutes=1, id="schedule-watch", coalesce=True)
    sched.add_job(cleanup_job, "interval", hours=6, id="rate-cleanup")
    fixed_job()  # nachholen, falls der Container zum Monatswechsel nicht lief
    # Nachholen, falls der Container zum letzten Versandtermin nicht lief (Versand ist pro Monat idempotent)
    if mail_due_since(state["schedule"]["mail"], _catchup_days()):
        job()
    logging.info("Scheduler gestartet")
    sched.start()


if __name__ == "__main__":
    main()
