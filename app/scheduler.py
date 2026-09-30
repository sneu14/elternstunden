# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
"""Eigener Prozess (Container 'scheduler') für den monatlichen Mailversand und die Buchung fester Tätigkeiten."""
import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from . import create_app
from .mailer import send_monthly

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
app = create_app()


def job():
    with app.app_context():
        send_monthly()


def fixed_job():
    from .fixed import book_fixed
    with app.app_context():
        book_fixed()


def cleanup_job():
    from .security import cleanup
    with app.app_context():
        cleanup()


def main():
    from .security import check_production_config
    check_production_config(app)
    cron = app.config["MAIL_CRON"]
    sched = BlockingScheduler(timezone=app.config["TIMEZONE"])
    # misfire_grace_time: falls der Container zum Zeitpunkt kurz nicht lief, wird bis 12h später nachgeholt
    sched.add_job(job, CronTrigger.from_crontab(cron, timezone=app.config["TIMEZONE"]),
                  id="monthly", misfire_grace_time=12 * 3600, coalesce=True)
    sched.add_job(cleanup_job, "interval", hours=6, id="rate-cleanup")
    # Feste Tätigkeiten: täglich kurz nach Mitternacht (pro Monat idempotent) – am 1. also vor dem Mailversand
    sched.add_job(fixed_job, CronTrigger(hour=0, minute=5, timezone=app.config["TIMEZONE"]),
                  id="fixed-tasks", misfire_grace_time=12 * 3600, coalesce=True)
    fixed_job()  # nachholen, falls der Container zum Monatswechsel nicht lief
    # Nachholen, falls der Container am Versandtag nicht lief (Versand ist pro Monat idempotent)
    from datetime import date
    if date.today().day <= int(app.config.get("MAIL_CATCHUP_DAYS", 3)):
        job()
    logging.info("Scheduler gestartet, Monatsversand nach Cron '%s' (%s)", cron, app.config["TIMEZONE"])
    sched.start()


if __name__ == "__main__":
    main()
